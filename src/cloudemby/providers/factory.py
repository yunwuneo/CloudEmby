"""Factory for constructing managed CloudDriveProvider instances from DriveAccount records."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cloudemby.core.rate_limiter import AsyncTokenBucket
from cloudemby.core.security import CredentialCipher
from cloudemby.db.models.drive import DriveAccount
from cloudemby.providers.baidu import BaiduNetdiskProvider, normalize_baidu_stream_mode
from cloudemby.providers.base import (
    CloudDriveProvider,
    CredentialsLoaderCallback,
    CredentialsUpdatedCallback,
    DriveError,
)
from cloudemby.providers.drive115 import Drive115OpenProvider
from cloudemby.providers.mock import MockDriveProvider
from cloudemby.providers.openlist import OpenListDriveProvider


@dataclass(slots=True, frozen=True)
class DriveAccountSnapshot:
    """Immutable snapshot of DriveAccount fields for safe cross-task provider creation."""

    id: str
    provider_type: str
    base_url: str
    public_base_url: str | None
    encrypted_credentials: str
    rate_limit_qps: float

    @classmethod
    def from_account(cls, account: DriveAccount) -> DriveAccountSnapshot:
        return cls(
            id=account.id,
            provider_type=account.provider_type,
            base_url=account.base_url,
            public_base_url=account.public_base_url,
            encrypted_credentials=account.encrypted_credentials,
            rate_limit_qps=account.rate_limit_qps,
        )


class _DriveRuntimeState:
    __slots__ = (
        "rate_limiter",
        "login_lock",
        "loop",
        "last_refresh_failed_at",
        "refresh_cooldown_until",
        "inflight_refresh_task",
    )

    def __init__(self, qps: float, loop: asyncio.AbstractEventLoop | None) -> None:
        self.rate_limiter = AsyncTokenBucket(qps=max(0.5, float(qps)))
        self.login_lock = asyncio.Lock()
        self.loop = loop
        self.last_refresh_failed_at: float | None = None
        self.refresh_cooldown_until: float | None = None
        self.inflight_refresh_task: asyncio.Task[dict[str, Any]] | None = None


_RUNTIME_REGISTRY: dict[str, _DriveRuntimeState] = {}


def _current_loop() -> asyncio.AbstractEventLoop | None:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def get_drive_runtime_entry(
    drive_account_id: str,
    *,
    rate_limit_qps: float,
) -> _DriveRuntimeState:
    """Return shared runtime state (rate limiter, refresh lock, cooldown) for a drive account."""
    qps = max(0.5, float(rate_limit_qps))
    loop = _current_loop()
    state = _RUNTIME_REGISTRY.get(drive_account_id)
    if state is None or (loop is not None and state.loop is not loop):
        state = _DriveRuntimeState(qps, loop)
        _RUNTIME_REGISTRY[drive_account_id] = state
    elif state.rate_limiter.qps != qps:
        state.rate_limiter.update_rate(qps)
    return state


def get_drive_runtime_state(
    drive_account_id: str,
    *,
    rate_limit_qps: float,
) -> tuple[AsyncTokenBucket, asyncio.Lock]:
    """Return shared rate limiter and 401 re-login/refresh lock for a drive account."""
    state = get_drive_runtime_entry(drive_account_id, rate_limit_qps=rate_limit_qps)
    return state.rate_limiter, state.login_lock


def refresh_drive_runtime_state(
    drive_account_id: str,
    *,
    rate_limit_qps: float | None = None,
) -> None:
    """Refresh cached rate limit after drive update."""
    state = _RUNTIME_REGISTRY.get(drive_account_id)
    if state is None:
        return
    if rate_limit_qps is not None:
        state.rate_limiter.update_rate(max(0.5, float(rate_limit_qps)))


def remove_drive_runtime_state(drive_account_id: str) -> None:
    """Remove shared runtime primitives when a drive account is deleted or re-authorized."""
    _RUNTIME_REGISTRY.pop(drive_account_id, None)


def create_provider(
    account: DriveAccount | DriveAccountSnapshot,
    cipher: CredentialCipher,
    *,
    mock_stream_url: str | None = None,
    load_credentials: CredentialsLoaderCallback | None = None,
    on_credentials_updated: CredentialsUpdatedCallback | None = None,
) -> CloudDriveProvider:
    """Instantiate the appropriate CloudDriveProvider for a DriveAccount or snapshot."""
    creds: dict[str, Any] = {}
    if account.encrypted_credentials:
        creds = cipher.decrypt_json(account.encrypted_credentials)

    ptype = account.provider_type.lower()
    if ptype == "mock":
        effective_mock_url = (
            creds["mock_stream_url"]
            if creds.get("mock_stream_url") is not None
            else mock_stream_url
        )
        return MockDriveProvider(
            mock_stream_url=effective_mock_url,
            stream_urls=creds.get("stream_urls"),
            on_credentials_updated=on_credentials_updated,
        )
    if ptype == "openlist":
        auth_mode = str(creds.get("auth_mode") or "token").lower()
        rate_limiter: AsyncTokenBucket | None = None
        login_lock: asyncio.Lock | None = None
        if account.id:
            rate_limiter, login_lock = get_drive_runtime_state(
                account.id,
                rate_limit_qps=account.rate_limit_qps,
            )
        return OpenListDriveProvider(
            base_url=account.base_url,
            public_base_url=account.public_base_url,
            auth_mode=auth_mode,
            token=creds.get("token"),
            username=creds.get("username"),
            password=creds.get("password"),
            rate_limit_qps=account.rate_limit_qps,
            rate_limiter=rate_limiter,
            login_lock=login_lock,
            on_credentials_updated=on_credentials_updated,
        )
    if ptype == "115_open":
        runtime_entry: _DriveRuntimeState | None = None
        if account.id:
            runtime_entry = get_drive_runtime_entry(
                account.id,
                rate_limit_qps=account.rate_limit_qps,
            )
        return Drive115OpenProvider(
            drive_account_id=account.id or None,
            client_id=str(creds.get("client_id") or ""),
            access_token=str(creds.get("access_token") or ""),
            refresh_token=str(creds.get("refresh_token") or ""),
            expires_at=creds.get("expires_at"),
            refresh_expires_at=creds.get("refresh_expires_at"),
            auth_status=str(creds.get("auth_status") or "authorized"),
            rate_limit_qps=account.rate_limit_qps,
            rate_limiter=runtime_entry.rate_limiter if runtime_entry is not None else None,
            refresh_lock=runtime_entry.login_lock if runtime_entry is not None else None,
            runtime_state=runtime_entry,
            load_credentials=load_credentials,
            on_credentials_updated=on_credentials_updated,
        )
    if ptype == "baidu_netdisk":
        baidu_runtime: _DriveRuntimeState | None = None
        if account.id:
            baidu_runtime = get_drive_runtime_entry(
                account.id,
                rate_limit_qps=account.rate_limit_qps,
            )
        return BaiduNetdiskProvider(
            drive_account_id=account.id or None,
            auth_mode=str(creds.get("auth_mode") or "baidu_device_oauth"),
            client_id=str(creds.get("client_id") or ""),
            client_secret=str(creds.get("client_secret") or ""),
            access_token=str(creds.get("access_token") or ""),
            refresh_token=str(creds.get("refresh_token") or ""),
            expires_at=creds.get("expires_at"),
            auth_status=str(creds.get("auth_status") or "authorized"),
            stream_mode=normalize_baidu_stream_mode(creds.get("stream_mode")),
            rate_limit_qps=account.rate_limit_qps,
            rate_limiter=baidu_runtime.rate_limiter if baidu_runtime is not None else None,
            refresh_lock=baidu_runtime.login_lock if baidu_runtime is not None else None,
            runtime_state=baidu_runtime,
            load_credentials=load_credentials,
            on_credentials_updated=on_credentials_updated,
        )
    raise ValueError(f"Unsupported cloud drive provider_type: {account.provider_type!r}")


async def create_managed_provider(
    session_factory: async_sessionmaker[AsyncSession],
    cipher: CredentialCipher,
    drive_account: DriveAccount | DriveAccountSnapshot | str,
    *,
    mock_stream_url: str | None = None,
    _provider_builder: Callable[..., CloudDriveProvider] | None = None,
) -> CloudDriveProvider:
    """Create a provider with mandatory DB load_credentials & on_credentials_updated callbacks."""
    if isinstance(drive_account, str):
        async with session_factory() as session:
            loaded = await session.get(DriveAccount, drive_account)
            if loaded is None:
                raise LookupError(f"DriveAccount not found: {drive_account}")
            snapshot = DriveAccountSnapshot.from_account(loaded)
    elif isinstance(drive_account, DriveAccount):
        snapshot = DriveAccountSnapshot.from_account(drive_account)
    else:
        snapshot = drive_account

    account_id = snapshot.id

    async def _load_credentials() -> dict[str, Any] | None:
        if not account_id:
            return None
        async with session_factory() as cred_session:
            acc = await cred_session.get(DriveAccount, account_id)
            if acc is None or not acc.encrypted_credentials:
                return None
            return cipher.decrypt_json(acc.encrypted_credentials)

    async def _on_credentials_updated(updated: dict[str, Any]) -> None:
        if not account_id:
            raise DriveError("Cannot persist credentials without drive_account_id")
        async with session_factory() as cred_session:
            acc = await cred_session.get(DriveAccount, account_id)
            if acc is None:
                raise DriveError(
                    f"DriveAccount not found while persisting credentials: {account_id}"
                )
            acc.encrypted_credentials = cipher.encrypt_json(updated)
            await cred_session.commit()

    builder = _provider_builder or create_provider
    return builder(
        snapshot,
        cipher,
        mock_stream_url=mock_stream_url,
        load_credentials=_load_credentials,
        on_credentials_updated=_on_credentials_updated,
    )
