"""Factory for constructing CloudDriveProvider instances from DriveAccount records."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from cloudemby.core.rate_limiter import AsyncTokenBucket
from cloudemby.core.security import CredentialCipher
from cloudemby.db.models.drive import DriveAccount
from cloudemby.providers.base import CloudDriveProvider, CredentialsUpdatedCallback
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
    __slots__ = ("rate_limiter", "login_lock", "loop")

    def __init__(self, qps: float, loop: asyncio.AbstractEventLoop | None) -> None:
        self.rate_limiter = AsyncTokenBucket(qps=max(0.5, float(qps)))
        self.login_lock = asyncio.Lock()
        self.loop = loop


_RUNTIME_REGISTRY: dict[str, _DriveRuntimeState] = {}


def _current_loop() -> asyncio.AbstractEventLoop | None:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def get_drive_runtime_state(
    drive_account_id: str,
    *,
    rate_limit_qps: float,
) -> tuple[AsyncTokenBucket, asyncio.Lock]:
    """Return shared rate limiter and 401 re-login lock for a drive account."""
    qps = max(0.5, float(rate_limit_qps))
    loop = _current_loop()
    state = _RUNTIME_REGISTRY.get(drive_account_id)
    if state is None or (loop is not None and state.loop is not loop):
        state = _DriveRuntimeState(qps, loop)
        _RUNTIME_REGISTRY[drive_account_id] = state
    elif state.rate_limiter.qps != qps:
        state.rate_limiter.update_rate(qps)
    return state.rate_limiter, state.login_lock


def refresh_drive_runtime_state(
    drive_account_id: str,
    *,
    rate_limit_qps: float | None = None,
) -> None:
    """Refresh cached rate limit (and drop stale locks if needed) after drive update."""
    state = _RUNTIME_REGISTRY.get(drive_account_id)
    if state is None:
        return
    if rate_limit_qps is not None:
        state.rate_limiter.update_rate(max(0.5, float(rate_limit_qps)))


def remove_drive_runtime_state(drive_account_id: str) -> None:
    """Remove shared runtime primitives when a drive account is deleted."""
    _RUNTIME_REGISTRY.pop(drive_account_id, None)


def create_provider(
    account: DriveAccount | DriveAccountSnapshot,
    cipher: CredentialCipher,
    *,
    mock_stream_url: str | None = None,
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
        raise NotImplementedError("115 开放平台适配器将在 Phase 2 提供")
    raise ValueError(f"Unsupported cloud drive provider_type: {account.provider_type!r}")
