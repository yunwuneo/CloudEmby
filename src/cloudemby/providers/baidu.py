"""Baidu Netdisk (xpan v2) Device Code OAuth manager and CloudDriveProvider adapter."""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import posixpath
import secrets
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import httpx
import segno
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cloudemby.core.rate_limiter import AsyncTokenBucket, retry_with_backoff
from cloudemby.core.security import CredentialCipher, mask_secret, redact_url
from cloudemby.core.text import (
    is_domain_suffix,
    normalize_drive_path,
    parent_drive_path,
    url_has_query_param,
    validate_public_http_url,
)
from cloudemby.db.base import utcnow
from cloudemby.db.models.drive import DriveAccount
from cloudemby.db.models.library import LibraryMount
from cloudemby.providers.base import (
    CloudDriveProvider,
    ConnectionCheckResult,
    CredentialsLoaderCallback,
    CredentialsUpdatedCallback,
    DirectUrlResult,
    DriveDirRef,
    DriveEntry,
    DriveError,
    DriveFileRef,
)

logger = logging.getLogger(__name__)
# Prevent httpx/httpcore from logging query-string secrets (access_token/client_secret) at INFO.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

BAIDU_OAUTH_BASE = "https://openapi.baidu.com"
BAIDU_PAN_BASE = "https://pan.baidu.com"
BAIDU_PAN_USER_AGENT = "pan.baidu.com"

_DEFAULT_PAGE_LIMIT = 200
_MAX_PAGES_SAFETY = 500
_PROACTIVE_REFRESH_MARGIN_SECONDS = 86400.0
_REFRESH_COOLDOWN_SECONDS = 30.0
_OAUTH_SESSION_TTL_SECONDS = 300
_OAUTH_MAX_SESSIONS_PER_ADMIN = 5
_OAUTH_POLL_TIMEOUT_SECONDS = 10.0
_DEFAULT_POLL_INTERVAL_MS = 3000
_DEFAULT_EXPIRES_IN_SECONDS = 30 * 86400
_MAX_DOWNLOAD_REDIRECTS = 5
_MAX_ERROR_BODY_BYTES = 64 * 1024
_MAX_QR_IMAGE_BYTES = 512 * 1024
_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
_BAIDU_OFFICIAL_DOMAIN_SUFFIXES = ("baidu.com", "baidupcs.com", "baidupcs.cn")
_BAIDU_OAUTH_DOMAIN_SUFFIXES = ("baidu.com",)

_BAIDU_TOKEN_EXPIRED_ERRNOS = frozenset({-6, 110, 111})
_BAIDU_RATE_LIMIT_ERRNOS = frozenset({31034})
_BAIDU_REAUTH_ERRNOS = frozenset({20016})
_BAIDU_OAUTH_REAUTH_ERRORS = frozenset(
    {"invalid_grant", "invalid_client", "unauthorized_client", "access_denied"}
)


class BaiduOAuthError(DriveError):
    """Error raised during Baidu Netdisk device-code OAuth session management."""


class _BaiduAuthExpiredError(DriveError):
    """Internal signal for expired/invalid Baidu access_token (-6 / 110 / 111 / HTTP 401)."""


class _BaiduReauthRequiredError(DriveError):
    """Internal signal for permanently revoked/expired Baidu authorization."""


class _BaiduTransientError(DriveError):
    """Internal signal for retryable Baidu upstream errors (31034 / 429 / 5xx / network)."""


def normalize_baidu_stream_mode(raw: Any) -> Literal["proxy", "redirect"]:
    """Normalize Baidu Netdisk playback stream mode to 'proxy' (default) or 'redirect'."""
    val = str(raw or "proxy").strip().lower()
    if val == "redirect":
        return "redirect"
    return "proxy"


def _parse_datetime_opt(value: Any) -> datetime | None:
    if value is None or value == "" or value == 0:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    if isinstance(value, int | float):
        ts = float(value)
        if ts <= 0:
            return None
        if ts > 1e12:
            ts /= 1000.0
        return datetime.fromtimestamp(ts, tz=UTC)
    if isinstance(value, str):
        text = value.strip()
        if not text or text == "0":
            return None
        try:
            num = float(text)
            if num <= 0:
                return None
            if num > 1e12:
                num /= 1000.0
            return datetime.fromtimestamp(num, tz=UTC)
        except ValueError:
            pass
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
        return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return None


def _fmt_iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    utc_dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def mask_app_key(app_key: str | None) -> str | None:
    """Mask Baidu AppKey keeping short prefix/suffix without revealing full key."""
    cleaned = (app_key or "").strip()
    if not cleaned:
        return None
    if len(cleaned) <= 4:
        return "••••"
    if len(cleaned) <= 8:
        return f"{cleaned[:2]}••••{cleaned[-2:]}"
    return f"{cleaned[:4]}••••{cleaned[-4:]}"


def _is_safe_entry_name(name: str) -> bool:
    if not name or name in {".", ".."}:
        return False
    if "/" in name or "\\" in name or "\x00" in name:
        return False
    return ".." not in posixpath.normpath(name).split("/")


def _append_query_param(url: str, key: str, value: str) -> str:
    parts = urlsplit(url)
    pairs = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != key]
    pairs.append((key, value))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(pairs), parts.fragment))


def _url_has_query_param(url: str, key: str) -> bool:
    return url_has_query_param(url, key)


def _validate_baidu_domain_url(url: str, *, suffixes: tuple[str, ...]) -> str:
    cleaned = validate_public_http_url(url, require_https=True)
    host = urlsplit(cleaned).hostname
    if not is_domain_suffix(host, suffixes):
        raise ValueError(f"URL host is not in allowed Baidu domains: {host!r}")
    return cleaned


def _extract_baidu_error(payload: dict[str, Any]) -> tuple[bool, int | None, str | None, str]:
    """Inspect a Baidu Open Platform / xpan JSON payload -> (ok, errno, oauth_error, msg)."""
    raw_errno = payload.get("errno")
    if raw_errno is None:
        raw_errno = payload.get("error_code")

    errno: int | None = None
    if raw_errno is not None and str(raw_errno).strip() != "":
        try:
            errno = int(raw_errno)
        except (TypeError, ValueError):
            errno = None

    oauth_err_raw = payload.get("error")
    oauth_err = str(oauth_err_raw).strip() if oauth_err_raw else None

    msg = str(
        payload.get("errmsg")
        or payload.get("error_msg")
        or payload.get("error_description")
        or oauth_err
        or ""
    ).strip()

    if oauth_err:
        return False, errno, oauth_err, msg or oauth_err
    if errno is not None and errno != 0:
        return False, errno, None, msg or f"Baidu API errno {errno}"
    return True, 0, None, msg


class _LocalCooldownState:
    __slots__ = (
        "rate_limiter",
        "login_lock",
        "last_refresh_failed_at",
        "refresh_cooldown_until",
        "inflight_refresh_task",
    )

    def __init__(self, qps: float) -> None:
        self.rate_limiter = AsyncTokenBucket(qps=max(0.5, float(qps)))
        self.login_lock = asyncio.Lock()
        self.last_refresh_failed_at: float | None = None
        self.refresh_cooldown_until: float | None = None
        self.inflight_refresh_task: asyncio.Task[dict[str, Any]] | None = None


class BaiduNetdiskProvider(CloudDriveProvider):
    """Baidu Netdisk xpan v2 adapter with rolling OAuth refresh and UA-scoped dlink."""

    provider_type = "baidu_netdisk"
    supports_dir_mtime_pruning = False

    def __init__(
        self,
        *,
        drive_account_id: str | None = None,
        auth_mode: str = "baidu_device_oauth",
        client_id: str = "",
        client_secret: str = "",
        access_token: str = "",
        refresh_token: str = "",
        expires_at: datetime | str | float | int | None = None,
        auth_status: str = "authorized",
        stream_mode: str = "proxy",
        rate_limit_qps: float = 2.0,
        rate_limiter: AsyncTokenBucket | None = None,
        refresh_lock: asyncio.Lock | None = None,
        runtime_state: Any | None = None,
        timeout: float = 20.0,
        http_client: httpx.AsyncClient | None = None,
        load_credentials: CredentialsLoaderCallback | None = None,
        on_credentials_updated: CredentialsUpdatedCallback | None = None,
    ) -> None:
        super().__init__(
            on_credentials_updated=on_credentials_updated,
            load_credentials=load_credentials,
        )
        self._drive_account_id = drive_account_id or ""
        self._auth_mode = (auth_mode or "baidu_device_oauth").strip()
        self._client_id = client_id.strip()
        self._client_secret = client_secret.strip()
        self._access_token = access_token.strip()
        self._refresh_token = refresh_token.strip()
        self._expires_at = _parse_datetime_opt(expires_at)
        self._auth_status = (auth_status or "authorized").strip()
        self._stream_mode: Literal["proxy", "redirect"] = normalize_baidu_stream_mode(stream_mode)

        local_state = _LocalCooldownState(rate_limit_qps)
        self._runtime_state = runtime_state if runtime_state is not None else local_state
        self._rate_limiter = rate_limiter or self._runtime_state.rate_limiter
        self._refresh_lock = refresh_lock or self._runtime_state.login_lock

        self._timeout = timeout
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            follow_redirects=False,
        )
        self._active_refresh_tasks: set[asyncio.Task[Any]] = set()
        self._bg_close_tasks: set[asyncio.Task[Any]] = set()
        self._close_requested = False

    async def aclose(self) -> None:
        if not self._owns_client:
            return
        self._close_requested = True
        if not self._active_refresh_tasks:
            await self._client.aclose()

    def _has_refresh_credentials(
        self,
        *,
        refresh_token: str | None = None,
        client_id: str | None = None,
        client_secret: str | None = None,
    ) -> bool:
        rt = (refresh_token if refresh_token is not None else self._refresh_token).strip()
        cid = (client_id if client_id is not None else self._client_id).strip()
        csec = (client_secret if client_secret is not None else self._client_secret).strip()
        return bool(rt and cid and csec)

    def _build_credentials_payload(
        self,
        *,
        auth_mode: str | None = None,
        client_id: str | None = None,
        client_secret: str | None = None,
        access_token: str,
        refresh_token: str,
        expires_at: datetime | None,
        auth_status: str,
        stream_mode: str | None = None,
    ) -> dict[str, Any]:
        return {
            "auth_mode": (auth_mode or self._auth_mode or "baidu_device_oauth").strip(),
            "client_id": (client_id if client_id is not None else self._client_id).strip(),
            "client_secret": (
                client_secret if client_secret is not None else self._client_secret
            ).strip(),
            "access_token": access_token,
            "refresh_token": refresh_token,
            "expires_at": _fmt_iso_utc(expires_at),
            "auth_status": auth_status,
            "stream_mode": normalize_baidu_stream_mode(
                stream_mode if stream_mode is not None else self._stream_mode
            ),
        }

    def _apply_credentials_dict(self, creds: dict[str, Any]) -> None:
        if creds.get("auth_mode"):
            self._auth_mode = str(creds["auth_mode"]).strip()
        if creds.get("client_id"):
            self._client_id = str(creds["client_id"]).strip()
        if creds.get("client_secret"):
            self._client_secret = str(creds["client_secret"]).strip()
        self._access_token = str(creds.get("access_token") or "").strip()
        self._refresh_token = str(creds.get("refresh_token") or "").strip()
        self._expires_at = _parse_datetime_opt(creds.get("expires_at"))
        self._auth_status = str(creds.get("auth_status") or "authorized").strip()
        if creds.get("stream_mode"):
            self._stream_mode = normalize_baidu_stream_mode(creds.get("stream_mode"))

    async def _mark_reauth_required(
        self,
        *,
        failed_access_token: str | None = None,
        failed_refresh_token: str | None = None,
    ) -> None:
        async with self._refresh_lock:
            latest = (
                await self._load_credentials() if self._load_credentials is not None else None
            )
            if isinstance(latest, dict):
                latest_status = str(latest.get("auth_status") or "authorized").strip()
                latest_access = str(latest.get("access_token") or "").strip()
                latest_refresh = str(latest.get("refresh_token") or "").strip()
                latest_exp = _parse_datetime_opt(latest.get("expires_at"))
                if latest.get("client_id"):
                    self._client_id = str(latest["client_id"]).strip()
                if latest.get("client_secret"):
                    self._client_secret = str(latest["client_secret"]).strip()
                if latest.get("auth_mode"):
                    self._auth_mode = str(latest["auth_mode"]).strip()
                if latest.get("stream_mode"):
                    self._stream_mode = normalize_baidu_stream_mode(latest.get("stream_mode"))

                if latest_status == "reauth_required":
                    self._auth_status = "reauth_required"
                    self._access_token = ""
                    self._refresh_token = ""
                    return

                has_newer_access = (
                    failed_access_token is not None
                    and bool(latest_access)
                    and latest_access != failed_access_token
                )
                has_newer_refresh = (
                    failed_refresh_token is not None
                    and bool(latest_refresh)
                    and latest_refresh != failed_refresh_token
                )
                if has_newer_access or has_newer_refresh:
                    if latest_access:
                        self._access_token = latest_access
                    if latest_refresh:
                        self._refresh_token = latest_refresh
                    self._expires_at = latest_exp
                    self._auth_status = latest_status
                    return

            self._auth_status = "reauth_required"
            self._access_token = ""
            self._refresh_token = ""
            if self._on_credentials_updated is not None:
                payload = self._build_credentials_payload(
                    access_token="",
                    refresh_token="",
                    expires_at=self._expires_at,
                    auth_status="reauth_required",
                )
                await self._on_credentials_updated(payload)

    async def _refresh_access_token(self, *, stale_token: str) -> str:
        if self._load_credentials is None or self._on_credentials_updated is None:
            raise DriveError(
                "百度网盘驱动缺少凭证加载与持久化回调，禁止执行令牌刷新",
                status_code=401,
            )

        load_credentials = self._load_credentials
        save_credentials = self._on_credentials_updated

        async def _do_refresh_pipeline() -> dict[str, Any]:
            try:
                latest = await load_credentials()
                auth_mode_to_use = self._auth_mode
                refresh_token_to_use = self._refresh_token
                client_id_to_use = self._client_id
                client_secret_to_use = self._client_secret
                stream_mode_to_use = self._stream_mode

                if isinstance(latest, dict):
                    latest_status = str(latest.get("auth_status") or "authorized").strip()
                    if latest_status == "reauth_required":
                        self._auth_status = "reauth_required"
                        self._access_token = ""
                        self._refresh_token = ""
                        raise DriveError("百度网盘授权已失效，请重新授权", status_code=401)
                    latest_access = str(latest.get("access_token") or "").strip()
                    latest_refresh = str(latest.get("refresh_token") or "").strip()
                    latest_exp = _parse_datetime_opt(latest.get("expires_at"))
                    if latest.get("auth_mode"):
                        auth_mode_to_use = str(latest["auth_mode"]).strip()
                    if latest.get("client_id"):
                        client_id_to_use = str(latest["client_id"]).strip()
                    if latest.get("client_secret"):
                        client_secret_to_use = str(latest["client_secret"]).strip()
                    if latest.get("stream_mode"):
                        stream_mode_to_use = normalize_baidu_stream_mode(latest.get("stream_mode"))

                    now = utcnow()
                    if (
                        latest_access
                        and latest_access != stale_token
                        and (
                            latest_exp is None
                            or (latest_exp - now).total_seconds()
                            > _PROACTIVE_REFRESH_MARGIN_SECONDS
                        )
                    ):
                        return self._build_credentials_payload(
                            auth_mode=auth_mode_to_use,
                            client_id=client_id_to_use,
                            client_secret=client_secret_to_use,
                            access_token=latest_access,
                            refresh_token=latest_refresh or refresh_token_to_use,
                            expires_at=latest_exp,
                            auth_status=latest_status,
                            stream_mode=stream_mode_to_use,
                        )

                    if latest_refresh:
                        refresh_token_to_use = latest_refresh

                cooldown_until = getattr(self._runtime_state, "refresh_cooldown_until", None)
                if cooldown_until is not None and time.monotonic() < cooldown_until:
                    raise DriveError("百度网盘刷新令牌过于频繁，处于冷却期", status_code=429)

                if not self._has_refresh_credentials(
                    refresh_token=refresh_token_to_use,
                    client_id=client_id_to_use,
                    client_secret=client_secret_to_use,
                ):
                    await self._mark_reauth_required(failed_access_token=stale_token)
                    raise DriveError(
                        "百度网盘缺少 refresh_token / AppKey / SecretKey，请重新授权",
                        status_code=401,
                    )

                url = f"{BAIDU_OAUTH_BASE}/oauth/2.0/token"
                try:
                    response = await self._client.get(
                        url,
                        params={
                            "grant_type": "refresh_token",
                            "refresh_token": refresh_token_to_use,
                            "client_id": client_id_to_use,
                            "client_secret": client_secret_to_use,
                        },
                    )
                except httpx.HTTPError as exc:
                    raise DriveError(
                        f"百度网盘 refresh_token 请求失败 ({type(exc).__name__})",
                        status_code=502,
                    ) from None

                if response.status_code == 429 or response.status_code >= 500:
                    raise DriveError(
                        f"百度网盘 refresh_token HTTP {response.status_code}",
                        status_code=response.status_code,
                    )

                payload: dict[str, Any] | None = None
                try:
                    parsed = response.json()
                    if isinstance(parsed, dict):
                        payload = parsed
                except ValueError:
                    payload = None

                if response.status_code == 401:
                    await self._mark_reauth_required(failed_refresh_token=refresh_token_to_use)
                    raise DriveError("百度网盘授权已失效，请重新授权", status_code=401)

                if payload is None:
                    raise DriveError(
                        f"百度网盘 refresh_token 返回异常响应 (HTTP {response.status_code})",
                        status_code=response.status_code if response.status_code >= 400 else 502,
                    )

                ok, errno, oauth_err, msg = _extract_baidu_error(payload)
                if not ok:
                    if errno in _BAIDU_RATE_LIMIT_ERRNOS:
                        now_mono = time.monotonic()
                        self._runtime_state.last_refresh_failed_at = now_mono
                        self._runtime_state.refresh_cooldown_until = (
                            now_mono + _REFRESH_COOLDOWN_SECONDS
                        )
                        raise DriveError(
                            f"百度网盘令牌刷新受限 ({errno}): {msg}",
                            status_code=429,
                        )
                    if (
                        errno in _BAIDU_REAUTH_ERRNOS
                        or oauth_err in _BAIDU_OAUTH_REAUTH_ERRORS
                    ):
                        await self._mark_reauth_required(
                            failed_refresh_token=refresh_token_to_use
                        )
                        raise DriveError("百度网盘授权已失效，请重新授权", status_code=401)
                    raise DriveError(
                        f"百度网盘 refresh_token 错误 ({oauth_err or errno}): {msg}",
                        status_code=401 if response.status_code == 400 else 502,
                    )

                if response.status_code != 200:
                    raise DriveError(
                        f"百度网盘 refresh_token HTTP {response.status_code}",
                        status_code=response.status_code,
                    )

                new_access = str(payload.get("access_token") or "").strip()
                new_refresh = str(
                    payload.get("refresh_token") or refresh_token_to_use
                ).strip()
                if not new_access or not new_refresh:
                    raise DriveError("百度网盘 refresh_token 返回凭证不完整", status_code=502)

                raw_exp = payload.get("expires_in")
                try:
                    expires_in = (
                        max(60, int(raw_exp))
                        if raw_exp is not None
                        else _DEFAULT_EXPIRES_IN_SECONDS
                    )
                except (TypeError, ValueError):
                    expires_in = _DEFAULT_EXPIRES_IN_SECONDS
                new_expires_at = utcnow() + timedelta(seconds=expires_in)

                updated_creds = self._build_credentials_payload(
                    auth_mode=auth_mode_to_use,
                    client_id=client_id_to_use,
                    client_secret=client_secret_to_use,
                    access_token=new_access,
                    refresh_token=new_refresh,
                    expires_at=new_expires_at,
                    auth_status="authorized",
                    stream_mode=stream_mode_to_use,
                )

                async with self._refresh_lock:
                    current_db = await load_credentials()
                    if isinstance(current_db, dict):
                        current_db_refresh = str(current_db.get("refresh_token") or "").strip()
                        current_db_access = str(current_db.get("access_token") or "").strip()
                        current_db_status = str(
                            current_db.get("auth_status") or "authorized"
                        ).strip()
                        if (
                            current_db_refresh
                            and current_db_refresh != refresh_token_to_use
                            and current_db_refresh != new_refresh
                        ):
                            return self._build_credentials_payload(
                                auth_mode=str(
                                    current_db.get("auth_mode") or auth_mode_to_use
                                ).strip(),
                                client_id=str(
                                    current_db.get("client_id") or client_id_to_use
                                ).strip(),
                                client_secret=str(
                                    current_db.get("client_secret") or client_secret_to_use
                                ).strip(),
                                access_token=current_db_access,
                                refresh_token=current_db_refresh,
                                expires_at=_parse_datetime_opt(current_db.get("expires_at")),
                                auth_status=current_db_status,
                                stream_mode=normalize_baidu_stream_mode(
                                    current_db.get("stream_mode") or stream_mode_to_use
                                ),
                            )
                        if current_db.get("auth_mode"):
                            auth_mode_to_use = str(current_db["auth_mode"]).strip()
                        if current_db.get("client_id"):
                            client_id_to_use = str(current_db["client_id"]).strip()
                        if current_db.get("client_secret"):
                            client_secret_to_use = str(current_db["client_secret"]).strip()
                        if current_db.get("stream_mode"):
                            stream_mode_to_use = normalize_baidu_stream_mode(
                                current_db.get("stream_mode")
                            )
                        updated_creds = self._build_credentials_payload(
                            auth_mode=auth_mode_to_use,
                            client_id=client_id_to_use,
                            client_secret=client_secret_to_use,
                            access_token=new_access,
                            refresh_token=new_refresh,
                            expires_at=new_expires_at,
                            auth_status="authorized",
                            stream_mode=stream_mode_to_use,
                        )
                    await save_credentials(updated_creds)
                    self._runtime_state.last_refresh_failed_at = None
                    self._runtime_state.refresh_cooldown_until = None
                return updated_creds
            finally:
                if (
                    getattr(self._runtime_state, "inflight_refresh_task", None)
                    is asyncio.current_task()
                ):
                    self._runtime_state.inflight_refresh_task = None

        async with self._refresh_lock:
            existing_task = getattr(self._runtime_state, "inflight_refresh_task", None)
            if existing_task is not None and not existing_task.done():
                refresh_task = existing_task
            else:
                refresh_task = asyncio.create_task(_do_refresh_pipeline())
                self._runtime_state.inflight_refresh_task = refresh_task
                self._active_refresh_tasks.add(refresh_task)

                def _on_refresh_done(done_task: asyncio.Task[dict[str, Any]]) -> None:
                    self._active_refresh_tasks.discard(done_task)
                    if getattr(self._runtime_state, "inflight_refresh_task", None) is done_task:
                        self._runtime_state.inflight_refresh_task = None
                    if not done_task.cancelled():
                        exc = done_task.exception()
                        if exc is not None:
                            logger.warning("Shielded Baidu refresh task failed: %s", exc)
                    if (
                        self._owns_client
                        and self._close_requested
                        and not self._active_refresh_tasks
                    ):
                        try:
                            loop = asyncio.get_running_loop()
                            close_task = loop.create_task(self._client.aclose())
                            self._bg_close_tasks.add(close_task)

                            def _on_close_done(done_close: asyncio.Task[Any]) -> None:
                                self._bg_close_tasks.discard(done_close)
                                if not done_close.cancelled():
                                    done_close.exception()

                            close_task.add_done_callback(_on_close_done)
                        except RuntimeError:
                            pass

                refresh_task.add_done_callback(_on_refresh_done)

        refreshed_creds = await asyncio.shield(refresh_task)
        self._apply_credentials_dict(refreshed_creds)
        return self._access_token

    async def _ensure_valid_access_token(self) -> str:
        if self._auth_status == "reauth_required":
            raise DriveError("百度网盘授权已失效，请重新授权", status_code=401)
        can_refresh = (
            self._has_refresh_credentials()
            and self._load_credentials is not None
            and self._on_credentials_updated is not None
        )
        if self._expires_at is not None:
            remaining = (self._expires_at - utcnow()).total_seconds()
            if remaining < _PROACTIVE_REFRESH_MARGIN_SECONDS and can_refresh:
                return await self._refresh_access_token(stale_token=self._access_token)
            if remaining <= 0 and not self._has_refresh_credentials():
                if self._on_credentials_updated is not None:
                    await self._mark_reauth_required(failed_access_token=self._access_token)
                raise DriveError("百度网盘 access_token 已过期，请重新授权", status_code=401)
        if not self._access_token:
            if can_refresh:
                return await self._refresh_access_token(stale_token="")
            raise DriveError("百度网盘缺少有效 access_token，请重新授权", status_code=401)
        return self._access_token

    async def _handle_auth_expired(self, *, stale_token: str) -> bool:
        """Attempt token refresh if callbacks exist; return True if refreshed, else mark & raise."""
        if self._load_credentials is not None and self._on_credentials_updated is not None:
            if self._has_refresh_credentials():
                await self._refresh_access_token(stale_token=stale_token)
                return True
            # Check if another worker already saved refresh_token or newer access_token
            latest = await self._load_credentials()
            if isinstance(latest, dict):
                latest_access = str(latest.get("access_token") or "").strip()
                latest_refresh = str(latest.get("refresh_token") or "").strip()
                latest_cid = str(latest.get("client_id") or "").strip()
                latest_csec = str(latest.get("client_secret") or "").strip()
                latest_status = str(latest.get("auth_status") or "authorized").strip()
                if (
                    latest_status != "reauth_required"
                    and (
                        (latest_access and latest_access != stale_token)
                        or (latest_refresh and latest_cid and latest_csec)
                    )
                ):
                    await self._refresh_access_token(stale_token=stale_token)
                    return True
            await self._mark_reauth_required(failed_access_token=stale_token)
        raise DriveError("百度网盘 access_token 已失效，请重新授权", status_code=401)

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        _retried_auth: bool = False,
    ) -> dict[str, Any]:
        token = await self._ensure_valid_access_token()
        url = f"{BAIDU_PAN_BASE}{path}"
        req_params = dict(params or {})
        req_params["access_token"] = token
        req_headers = dict(headers or {})

        async def _do_once() -> dict[str, Any]:
            await self._rate_limiter.acquire()
            try:
                response = await self._client.request(
                    method,
                    url,
                    params=req_params,
                    headers=req_headers,
                )
            except httpx.HTTPError as exc:
                raise _BaiduTransientError(
                    f"百度网盘 API 网络异常 ({path}: {type(exc).__name__})",
                    status_code=502,
                ) from None

            if response.status_code == 429 or response.status_code >= 500:
                raise _BaiduTransientError(
                    f"百度网盘 API 限流或服务异常 HTTP {response.status_code} ({path})",
                    status_code=response.status_code,
                )

            if response.status_code == 401:
                raise _BaiduAuthExpiredError(
                    f"百度网盘 HTTP 401 未授权 ({path})",
                    status_code=401,
                )

            if response.status_code != 200:
                raise DriveError(
                    f"百度网盘 API HTTP {response.status_code} ({path})",
                    status_code=response.status_code,
                )

            try:
                payload = response.json()
            except ValueError as exc:
                raise DriveError(f"百度网盘 API 返回无效 JSON ({path})") from exc

            if not isinstance(payload, dict):
                raise DriveError(f"百度网盘 API 返回非对象 JSON ({path})")

            ok, errno, oauth_err, msg = _extract_baidu_error(payload)
            if not ok:
                if errno in _BAIDU_TOKEN_EXPIRED_ERRNOS:
                    raise _BaiduAuthExpiredError(
                        f"百度网盘 access_token 失效 ({errno}): {msg}",
                        status_code=401,
                    )
                if errno in _BAIDU_REAUTH_ERRNOS or oauth_err in _BAIDU_OAUTH_REAUTH_ERRORS:
                    raise _BaiduReauthRequiredError(
                        f"百度网盘授权失效 ({errno or oauth_err}): {msg}",
                        status_code=401,
                    )
                if errno in _BAIDU_RATE_LIMIT_ERRNOS:
                    raise _BaiduTransientError(
                        f"百度网盘 API 请求频控 ({errno}): {msg}",
                        status_code=429,
                    )
                raise DriveError(
                    f"百度网盘 API 错误 ({path}, errno={errno}): {msg}",
                    status_code=502,
                )
            return payload

        try:
            return await retry_with_backoff(
                _do_once,
                max_attempts=3,
                base_delay=0.4,
                max_delay=4.0,
                retry_on=(_BaiduTransientError,),
            )
        except _BaiduReauthRequiredError as exc:
            await self._mark_reauth_required(failed_access_token=token)
            raise DriveError("百度网盘授权已失效，请重新授权", status_code=401) from exc
        except _BaiduAuthExpiredError:
            if not _retried_auth and await self._handle_auth_expired(stale_token=token):
                return await self._request_json(
                    method,
                    path,
                    params=params,
                    headers=headers,
                    _retried_auth=True,
                )
            await self._mark_reauth_required(failed_access_token=token)
            raise DriveError("百度网盘授权已失效，请重新授权", status_code=401) from None

    async def test_connection(self) -> ConnectionCheckResult:
        try:
            payload = await self._request_json(
                "GET",
                "/rest/2.0/xpan/nas",
                params={"method": "uinfo"},
            )
        except DriveError as exc:
            return ConnectionCheckResult(ok=False, message=str(exc))

        raw_name = str(
            payload.get("netdisk_name") or payload.get("baidu_name") or "百度网盘用户"
        ).strip()
        masked_user = mask_secret(raw_name, keep=2) if len(raw_name) > 2 else raw_name

        vip_raw = payload.get("vip_type")
        vip_label = ""
        try:
            vip_num = int(vip_raw) if vip_raw is not None else -1
            if vip_num == 2:
                vip_label = "，SVIP 超级会员"
            elif vip_num == 1:
                vip_label = "，VIP 会员"
            elif vip_num == 0:
                vip_label = "，普通用户"
        except (TypeError, ValueError):
            pass

        return ConnectionCheckResult(
            ok=True,
            message=f"百度网盘连接成功（用户：{masked_user}{vip_label}）",
            details={"user_hint": masked_user, "vip_label": vip_label.lstrip("，")},
        )

    async def list_directory(self, dir_ref: DriveDirRef) -> list[DriveEntry]:
        dir_path = normalize_drive_path(dir_ref.path)
        entries: list[DriveEntry] = []
        start = 0
        page = 0

        while page < _MAX_PAGES_SAFETY:
            page += 1
            payload = await self._request_json(
                "GET",
                "/rest/2.0/xpan/file",
                params={
                    "method": "list",
                    "dir": dir_path,
                    "order": "name",
                    "desc": 0,
                    "start": start,
                    "limit": _DEFAULT_PAGE_LIMIT,
                    "web": 0,
                    "folder": 0,
                },
            )
            raw_list = payload.get("list")
            if not isinstance(raw_list, list) or not raw_list:
                break

            for raw in raw_list:
                if not isinstance(raw, dict):
                    continue
                name = str(raw.get("server_filename") or "").strip()
                if not _is_safe_entry_name(name):
                    logger.warning("Skipping unsafe Baidu entry name inside %s", dir_path)
                    continue

                full_path = normalize_drive_path(f"{dir_path}/{name}")
                if parent_drive_path(full_path) != dir_path:
                    logger.warning("Skipping path-escaping Baidu entry inside %s", dir_path)
                    continue

                raw_fs_id = raw.get("fs_id")
                if raw_fs_id is None or str(raw_fs_id).strip() == "":
                    continue
                fs_id_str = str(raw_fs_id).strip()
                if not fs_id_str.isdigit():
                    logger.warning("Skipping non-numeric Baidu fs_id inside %s", dir_path)
                    continue

                is_dir = bool(raw.get("isdir"))
                raw_size = raw.get("size")
                try:
                    size = max(0, int(raw_size)) if raw_size is not None else 0
                except (TypeError, ValueError):
                    size = 0

                modified_at = _parse_datetime_opt(
                    raw.get("server_mtime")
                ) or _parse_datetime_opt(raw.get("local_mtime"))

                entries.append(
                    DriveEntry(
                        external_id=full_path,
                        path=full_path,
                        name=name,
                        is_dir=is_dir,
                        size=size,
                        modified_at=modified_at,
                        pick_code=fs_id_str,
                        sign=None,
                    )
                )

            start += len(raw_list)
            if len(raw_list) < _DEFAULT_PAGE_LIMIT:
                break

        return entries

    async def _resolve_dlink_to_cdn(self, dlink: str, *, _retried_auth: bool = False) -> str:
        try:
            validated_dlink = _validate_baidu_domain_url(
                dlink,
                suffixes=_BAIDU_OFFICIAL_DOMAIN_SUFFIXES,
            )
        except ValueError as exc:
            raise DriveError("百度网盘 dlink 地址非法，拒绝附加凭据", status_code=502) from exc
        token = await self._ensure_valid_access_token()
        dlink_with_token = _append_query_param(validated_dlink, "access_token", token)

        async def _probe_once() -> str:
            await self._rate_limiter.acquire()
            try:
                async with self._client.stream(
                    "GET",
                    dlink_with_token,
                    headers={
                        "User-Agent": BAIDU_PAN_USER_AGENT,
                        "Range": "bytes=0-0",
                    },
                    follow_redirects=False,
                    timeout=httpx.Timeout(self._timeout),
                ) as resp:
                    if resp.status_code in _REDIRECT_STATUS_CODES:
                        location = resp.headers.get("location", "").strip()
                        if not location:
                            raise DriveError("百度网盘 dlink 重定向缺少 Location", status_code=502)
                        try:
                            cdn_url = validate_public_http_url(urljoin(validated_dlink, location))
                        except ValueError as exc:
                            raise DriveError(
                                "百度网盘 dlink 重定向地址非法", status_code=502
                            ) from exc
                        if _url_has_query_param(cdn_url, "access_token"):
                            raise DriveError(
                                "百度网盘直链意外包含 access_token，已拒绝透出",
                                status_code=502,
                            )
                        return cdn_url

                    if resp.status_code == 429 or resp.status_code >= 500:
                        raise _BaiduTransientError(
                            f"百度网盘 dlink 预解析返回 HTTP {resp.status_code}",
                            status_code=resp.status_code,
                        )
                    if resp.status_code == 401:
                        raise _BaiduAuthExpiredError(
                            "百度网盘 dlink 预解析 HTTP 401", status_code=401
                        )

                    # Read bounded body in case Baidu returned JSON error payload (e.g. errno=-6)
                    body_chunks: list[bytes] = []
                    read_total = 0
                    async for chunk in resp.aiter_bytes(chunk_size=8192):
                        read_total += len(chunk)
                        if read_total > _MAX_ERROR_BODY_BYTES:
                            break
                        body_chunks.append(chunk)
                    raw_body = b"".join(body_chunks)

                    try:
                        import json

                        err_obj = json.loads(raw_body.decode("utf-8"))
                    except (ValueError, UnicodeDecodeError):
                        err_obj = None

                    if isinstance(err_obj, dict):
                        ok, errno, oauth_err, msg = _extract_baidu_error(err_obj)
                        if not ok:
                            if errno in _BAIDU_TOKEN_EXPIRED_ERRNOS:
                                raise _BaiduAuthExpiredError(
                                    f"百度网盘 dlink 令牌失效 ({errno}): {msg}",
                                    status_code=401,
                                )
                            if (
                                errno in _BAIDU_REAUTH_ERRNOS
                                or oauth_err in _BAIDU_OAUTH_REAUTH_ERRORS
                            ):
                                raise _BaiduReauthRequiredError(
                                    f"百度网盘 dlink 授权失效 ({errno or oauth_err}): {msg}",
                                    status_code=401,
                                )
                            if errno in _BAIDU_RATE_LIMIT_ERRNOS:
                                raise _BaiduTransientError(
                                    f"百度网盘 dlink 请求频控 ({errno}): {msg}",
                                    status_code=429,
                                )
                            raise DriveError(
                                f"百度网盘 dlink 解析失败 ({errno}): {msg}",
                                status_code=502,
                            )

                    raise DriveError(
                        f"百度网盘 dlink 未返回 302 重定向 (HTTP {resp.status_code})",
                        status_code=502,
                    )
            except httpx.HTTPError as exc:
                raise _BaiduTransientError(
                    f"百度网盘 dlink 预解析网络异常 ({type(exc).__name__})",
                    status_code=502,
                ) from None

        try:
            return await retry_with_backoff(
                _probe_once,
                max_attempts=3,
                base_delay=0.4,
                max_delay=4.0,
                retry_on=(_BaiduTransientError,),
            )
        except _BaiduReauthRequiredError as exc:
            await self._mark_reauth_required(failed_access_token=token)
            raise DriveError("百度网盘授权已失效，请重新授权", status_code=401) from exc
        except _BaiduAuthExpiredError:
            if not _retried_auth and await self._handle_auth_expired(stale_token=token):
                return await self._resolve_dlink_to_cdn(dlink, _retried_auth=True)
            await self._mark_reauth_required(failed_access_token=token)
            raise DriveError("百度网盘授权已失效，请重新授权", status_code=401) from None

    async def get_direct_url(
        self,
        file_ref: DriveFileRef,
        user_agent: str | None = None,
    ) -> DirectUrlResult:
        _ = user_agent  # Baidu CDN enforces pan.baidu.com UA; client UA is ignored for CDN call
        fs_id = (file_ref.pick_code or "").strip()
        if not fs_id:
            raise DriveError("百度网盘文件缺少 fs_id (pick_code)，无法解析直链")
        if not fs_id.isdigit():
            raise DriveError("百度网盘文件 fs_id 格式无效，无法解析直链")

        payload = await self._request_json(
            "GET",
            "/rest/2.0/xpan/multimedia",
            params={
                "method": "filemetas",
                "fsids": f"[{fs_id}]",
                "dlink": 1,
            },
            headers={"User-Agent": BAIDU_PAN_USER_AGENT},
        )
        file_list = payload.get("list")
        if not isinstance(file_list, list) or not file_list or not isinstance(file_list[0], dict):
            raise DriveError("百度网盘 filemetas 未返回文件信息")

        raw_dlink = str(file_list[0].get("dlink") or "").strip()
        if not raw_dlink:
            raise DriveError("百度网盘 filemetas 未返回 dlink")
        try:
            validated_dlink = _validate_baidu_domain_url(
                raw_dlink,
                suffixes=_BAIDU_OFFICIAL_DOMAIN_SUFFIXES,
            )
        except ValueError as exc:
            raise DriveError("百度网盘 filemetas 返回非法 dlink", status_code=502) from exc

        cdn_url = await self._resolve_dlink_to_cdn(validated_dlink)

        logger.debug(
            "Resolved Baidu direct URL for %s -> %s (stream_mode=%s)",
            file_ref.path,
            redact_url(cdn_url),
            self._stream_mode,
        )
        return DirectUrlResult(
            url=cdn_url,
            expires_in_seconds=1800,
            required_headers={"User-Agent": BAIDU_PAN_USER_AGENT},
            proxy_stream=(self._stream_mode == "proxy"),
        )

    async def download_file(
        self,
        file_ref: DriveFileRef,
        *,
        max_bytes: int = 10 * 1024 * 1024,
    ) -> bytes:
        direct = await self.get_direct_url(file_ref, user_agent=BAIDU_PAN_USER_AGENT)
        try:
            current_url = validate_public_http_url(direct.url)
        except ValueError as exc:
            raise DriveError("百度网盘下载链接非法") from exc

        await self._rate_limiter.acquire()
        chunks: list[bytes] = []
        total = 0
        try:
            for hop in range(_MAX_DOWNLOAD_REDIRECTS + 1):
                current_url = validate_public_http_url(current_url)
                async with self._client.stream(
                    "GET",
                    current_url,
                    headers={"User-Agent": BAIDU_PAN_USER_AGENT},
                    follow_redirects=False,
                    timeout=httpx.Timeout(self._timeout),
                ) as response:
                    if response.status_code in _REDIRECT_STATUS_CODES:
                        if hop >= _MAX_DOWNLOAD_REDIRECTS:
                            raise DriveError(
                                "百度网盘下载文件重定向次数过多", status_code=502
                            )
                        location = response.headers.get("location", "").strip()
                        if not location:
                            raise DriveError(
                                "百度网盘下载重定向缺少 Location", status_code=502
                            )
                        try:
                            next_url = validate_public_http_url(urljoin(current_url, location))
                        except ValueError as exc:
                            raise DriveError(
                                "百度网盘下载重定向地址非法", status_code=502
                            ) from exc
                        if _url_has_query_param(next_url, "access_token"):
                            raise DriveError(
                                "百度网盘下载重定向意外包含 access_token", status_code=502
                            )
                        current_url = next_url
                        continue

                    if response.status_code != 200:
                        raise DriveError(
                            f"百度网盘下载文件失败 HTTP {response.status_code}",
                            status_code=response.status_code,
                        )
                    async for chunk in response.aiter_bytes(chunk_size=65536):
                        total += len(chunk)
                        if total > max_bytes:
                            raise DriveError(f"Downloaded file exceeds max_bytes ({max_bytes})")
                        chunks.append(chunk)
                    break
        except ValueError as exc:
            raise DriveError("百度网盘下载 URL 校验失败") from exc
        except httpx.HTTPError as exc:
            raise DriveError(f"百度网盘下载网络异常 ({type(exc).__name__})") from None

        return b"".join(chunks)


@dataclass(slots=True)
class _BaiduOAuthSession:
    session_id: str
    admin_user_id: str
    mode: Literal["create", "reauth"]
    drive_id: str | None
    name: str
    app_key: str
    secret_key: str
    rate_limit_qps: float
    stream_mode: Literal["proxy", "redirect"]
    device_code: str
    user_code: str
    verification_url: str
    poll_interval_ms: int
    status: str
    message: str
    created_at: datetime
    expires_at: datetime
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    cancel_requested: bool = False
    result_drive_dict: dict[str, Any] | None = None

    def wipe_secrets(self) -> None:
        self.device_code = ""
        self.secret_key = ""


@dataclass(slots=True, frozen=True)
class BaiduOAuthStartResult:
    session_id: str
    mode: Literal["create", "reauth"]
    qr_image_data_url: str
    user_code: str
    verification_url: str
    expires_at: datetime
    poll_interval_ms: int


@dataclass(slots=True, frozen=True)
class BaiduOAuthPollResult:
    session_id: str
    status: str
    message: str
    expires_at: datetime
    poll_interval_ms: int
    drive_dict: dict[str, Any] | None = None


def build_baidu_drive_summary(
    account: DriveAccount,
    cipher: CredentialCipher,
    *,
    mount_count: int,
) -> dict[str, Any]:
    """Build masked DriveItem payload dictionary for a baidu_netdisk DriveAccount."""
    creds: dict[str, Any] = {}
    if account.encrypted_credentials:
        try:
            creds = cipher.decrypt_json(account.encrypted_credentials)
        except ValueError:
            creds = {}

    auth_mode = str(creds.get("auth_mode") or "baidu_device_oauth").strip()
    client_id = str(creds.get("client_id") or "").strip()
    access_token = str(creds.get("access_token") or "").strip()
    refresh_token = str(creds.get("refresh_token") or "").strip()
    raw_auth_status = str(creds.get("auth_status") or "").strip()
    access_exp = _parse_datetime_opt(creds.get("expires_at"))
    stream_mode = normalize_baidu_stream_mode(creds.get("stream_mode"))

    if raw_auth_status == "reauth_required" or not (access_token or refresh_token):
        auth_status = "reauth_required"
    elif (
        not refresh_token
        and access_exp is not None
        and (access_exp - utcnow()).total_seconds() <= 3 * 86400
    ):
        auth_status = "expiring_soon"
    else:
        auth_status = "authorized"

    token_hint = refresh_token or access_token
    created_at = _fmt_iso_utc(account.created_at) or _fmt_iso_utc(utcnow())
    updated_at = _fmt_iso_utc(account.updated_at) or _fmt_iso_utc(utcnow())
    return {
        "id": account.id,
        "name": account.name,
        "provider_type": account.provider_type,
        "base_url": account.base_url,
        "public_base_url": account.public_base_url,
        "auth_mode": auth_mode,
        "has_credentials": bool(access_token or refresh_token),
        "credential_mask": mask_secret(token_hint) if token_hint else "",
        "app_id_mask": mask_app_key(client_id),
        "auth_status": auth_status,
        "token_expires_at": _fmt_iso_utc(access_exp),
        "username_hint": None,
        "stream_mode": stream_mode,
        "rate_limit_qps": account.rate_limit_qps,
        "is_enabled": account.is_enabled,
        "mount_count": mount_count,
        "created_at": created_at,
        "updated_at": updated_at,
    }


def _generate_qr_data_url(content: str) -> str:
    qr = segno.make(content, error="m")
    buf = io.BytesIO()
    qr.save(buf, kind="png", scale=6, border=2)
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


class BaiduOAuthManager:
    """In-memory bounded Device-Code OAuth session manager for Baidu Netdisk."""

    def __init__(self, *, http_client: httpx.AsyncClient | None = None) -> None:
        self._sessions: dict[str, _BaiduOAuthSession] = {}
        self._pending_starts: dict[str, int] = {}
        self._persist_tasks: set[asyncio.Task[Any]] = set()
        self._http_client = http_client

    def _prune_expired(self, now: datetime) -> None:
        expired_ids = [
            sid
            for sid, sess in self._sessions.items()
            if not sess.lock.locked()
            and (
                sess.expires_at <= now
                or sess.status in {"authorized", "expired", "canceled", "failed"}
            )
        ]
        for sid in expired_ids:
            sess = self._sessions.pop(sid, None)
            if sess is not None:
                sess.wipe_secrets()

    async def start_auth(
        self,
        *,
        admin_user_id: str,
        app_key: str,
        secret_key: str,
        drive_id: str | None,
        name: str,
        rate_limit_qps: float,
        stream_mode: Literal["proxy", "redirect"] = "proxy",
    ) -> BaiduOAuthStartResult:
        now = utcnow()
        self._prune_expired(now)

        active_for_admin = sum(
            1
            for sess in self._sessions.values()
            if sess.admin_user_id == admin_user_id
            and not sess.cancel_requested
            and sess.status in {"waiting", "exchanging"}
            and sess.expires_at > now
        )
        pending_for_admin = self._pending_starts.get(admin_user_id, 0)
        if active_for_admin + pending_for_admin >= _OAUTH_MAX_SESSIONS_PER_ADMIN:
            raise BaiduOAuthError(
                "当前并发百度网盘授权会话数量已达上限（最多 5 个），请先完成或取消已有会话",
                status_code=429,
            )

        self._pending_starts[admin_user_id] = pending_for_admin + 1
        try:
            url = f"{BAIDU_OAUTH_BASE}/oauth/2.0/device/code"
            params = {
                "response_type": "device_code",
                "client_id": app_key,
                "scope": "basic,netdisk",
            }
            try:
                if self._http_client is not None:
                    response = await self._http_client.get(
                        url,
                        params=params,
                        timeout=httpx.Timeout(15.0),
                    )
                else:
                    async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as client:
                        response = await client.get(url, params=params)
            except httpx.HTTPError as exc:
                raise BaiduOAuthError(
                    f"请求百度网盘设备码失败 ({type(exc).__name__})",
                    status_code=502,
                ) from None

            try:
                payload = response.json()
            except ValueError as exc:
                raise BaiduOAuthError(
                    f"百度网盘 device/code 返回无效 JSON (HTTP {response.status_code})",
                    status_code=502,
                ) from exc

            if not isinstance(payload, dict):
                raise BaiduOAuthError("百度网盘 device/code 响应格式异常", status_code=502)

            if response.status_code != 200 or payload.get("error"):
                err_code = payload.get("error") or response.status_code
                err_desc = payload.get("error_description") or "请求被拒绝"
                raise BaiduOAuthError(
                    f"百度网盘 device/code 被拒绝 ({err_code}): {err_desc}",
                    status_code=502,
                )

            device_code = str(payload.get("device_code") or "").strip()
            user_code = str(payload.get("user_code") or "").strip()
            raw_qrcode_url = str(payload.get("qrcode_url") or "").strip()
            raw_verification_url = str(payload.get("verification_url") or "").strip()

            validated_qrcode_url = ""
            if raw_qrcode_url:
                try:
                    validated_qrcode_url = _validate_baidu_domain_url(
                        raw_qrcode_url,
                        suffixes=_BAIDU_OAUTH_DOMAIN_SUFFIXES,
                    )
                except ValueError as exc:
                    raise BaiduOAuthError(
                        "百度网盘 device/code 返回非法的 qrcode_url",
                        status_code=502,
                    ) from exc

            validated_verification_url = ""
            if raw_verification_url:
                try:
                    validated_verification_url = _validate_baidu_domain_url(
                        raw_verification_url,
                        suffixes=_BAIDU_OAUTH_DOMAIN_SUFFIXES,
                    )
                except ValueError as exc:
                    raise BaiduOAuthError(
                        "百度网盘 device/code 返回非法的 verification_url",
                        status_code=502,
                    ) from exc

            verification_url = validated_verification_url or validated_qrcode_url
            qrcode_url = validated_qrcode_url
            qr_content = verification_url or qrcode_url

            if not device_code or not qr_content:
                raise BaiduOAuthError(
                    "百度网盘 device/code 缺少必要参数 (device_code / qrcode_url)",
                    status_code=502,
                )

            raw_interval = payload.get("interval")
            try:
                interval_sec = int(raw_interval) if raw_interval is not None else 3
            except (TypeError, ValueError):
                interval_sec = 3
            poll_interval_ms = max(_DEFAULT_POLL_INTERVAL_MS, interval_sec * 1000)

            raw_exp = payload.get("expires_in")
            try:
                ttl_sec = (
                    min(_OAUTH_SESSION_TTL_SECONDS, max(60, int(raw_exp)))
                    if raw_exp is not None
                    else _OAUTH_SESSION_TTL_SECONDS
                )
            except (TypeError, ValueError):
                ttl_sec = _OAUTH_SESSION_TTL_SECONDS

            qr_data_url = (
                await self._fetch_qr_image_data_url(qrcode_url)
                if qrcode_url
                else None
            )
            if qr_data_url is None:
                qr_data_url = _generate_qr_data_url(qr_content)
            session_id = secrets.token_hex(16)
            created_at = utcnow()
            expires_at = created_at + timedelta(seconds=ttl_sec)
            mode: Literal["create", "reauth"] = "reauth" if drive_id else "create"
            norm_stream_mode = normalize_baidu_stream_mode(stream_mode)

            self._sessions[session_id] = _BaiduOAuthSession(
                session_id=session_id,
                admin_user_id=admin_user_id,
                mode=mode,
                drive_id=drive_id,
                name=name,
                app_key=app_key,
                secret_key=secret_key,
                rate_limit_qps=rate_limit_qps,
                stream_mode=norm_stream_mode,
                device_code=device_code,
                user_code=user_code,
                verification_url=verification_url,
                poll_interval_ms=poll_interval_ms,
                status="waiting",
                message="请使用手机百度网盘 App 扫码，或在验证页面输入用户码确认授权",
                created_at=created_at,
                expires_at=expires_at,
            )

            return BaiduOAuthStartResult(
                session_id=session_id,
                mode=mode,
                qr_image_data_url=qr_data_url,
                user_code=user_code,
                verification_url=verification_url,
                expires_at=expires_at,
                poll_interval_ms=poll_interval_ms,
            )
        finally:
            remaining = self._pending_starts.get(admin_user_id, 0) - 1
            if remaining > 0:
                self._pending_starts[admin_user_id] = remaining
            else:
                self._pending_starts.pop(admin_user_id, None)

    def _finalize_canceled_session(
        self,
        sess: _BaiduOAuthSession,
        session_id: str,
    ) -> BaiduOAuthPollResult:
        sess.status = "canceled"
        sess.message = "已取消百度网盘授权"
        sess.wipe_secrets()
        self._sessions.pop(session_id, None)
        return BaiduOAuthPollResult(
            session_id=session_id,
            status="canceled",
            message=sess.message,
            expires_at=sess.expires_at,
            poll_interval_ms=sess.poll_interval_ms,
        )

    async def poll_status(
        self,
        *,
        session_id: str,
        admin_user_id: str,
        session_factory: async_sessionmaker[AsyncSession],
        cipher: CredentialCipher,
        playback_service: Any,
    ) -> BaiduOAuthPollResult:
        from cloudemby.providers.factory import remove_drive_runtime_state

        sess = self._sessions.get(session_id)
        if sess is None or sess.admin_user_id != admin_user_id:
            raise BaiduOAuthError("百度网盘扫码会话不存在或已失效", status_code=404)

        async with sess.lock:
            if sess.cancel_requested:
                return self._finalize_canceled_session(sess, session_id)

            now = utcnow()
            if sess.status == "authorized":
                return BaiduOAuthPollResult(
                    session_id=session_id,
                    status="authorized",
                    message=sess.message,
                    expires_at=sess.expires_at,
                    poll_interval_ms=sess.poll_interval_ms,
                    drive_dict=sess.result_drive_dict,
                )
            if sess.status in {"expired", "canceled", "failed"}:
                return BaiduOAuthPollResult(
                    session_id=session_id,
                    status=sess.status,
                    message=sess.message,
                    expires_at=sess.expires_at,
                    poll_interval_ms=sess.poll_interval_ms,
                )
            if sess.expires_at <= now:
                sess.status = "expired"
                sess.message = "授权会话已过期，请刷新二维码"
                sess.wipe_secrets()
                return BaiduOAuthPollResult(
                    session_id=session_id,
                    status="expired",
                    message=sess.message,
                    expires_at=sess.expires_at,
                    poll_interval_ms=sess.poll_interval_ms,
                )

            token_url = f"{BAIDU_OAUTH_BASE}/oauth/2.0/token"
            token_params = {
                "grant_type": "device_token",
                "code": sess.device_code,
                "client_id": sess.app_key,
                "client_secret": sess.secret_key,
            }
            try:
                if self._http_client is not None:
                    resp = await self._http_client.get(
                        token_url,
                        params=token_params,
                        timeout=httpx.Timeout(_OAUTH_POLL_TIMEOUT_SECONDS),
                    )
                else:
                    async with httpx.AsyncClient(
                        timeout=httpx.Timeout(_OAUTH_POLL_TIMEOUT_SECONDS)
                    ) as client:
                        resp = await client.get(token_url, params=token_params)
            except httpx.TimeoutException:
                if sess.cancel_requested:
                    return self._finalize_canceled_session(sess, session_id)
                sess.status = "waiting"
                sess.message = "等待用户在百度网盘 App 或网页确认授权"
                return BaiduOAuthPollResult(
                    session_id=session_id,
                    status="waiting",
                    message=sess.message,
                    expires_at=sess.expires_at,
                    poll_interval_ms=sess.poll_interval_ms,
                )
            except httpx.HTTPError as exc:
                if sess.cancel_requested:
                    return self._finalize_canceled_session(sess, session_id)
                sess.status = "failed"
                sess.message = f"查询百度网盘授权状态失败 ({type(exc).__name__})"
                sess.wipe_secrets()
                return BaiduOAuthPollResult(
                    session_id=session_id,
                    status="failed",
                    message=sess.message,
                    expires_at=sess.expires_at,
                    poll_interval_ms=sess.poll_interval_ms,
                )

            if sess.cancel_requested:
                return self._finalize_canceled_session(sess, session_id)

            try:
                payload = resp.json()
            except ValueError:
                sess.status = "failed"
                sess.message = f"百度网盘 token 接口返回无效 JSON (HTTP {resp.status_code})"
                sess.wipe_secrets()
                return BaiduOAuthPollResult(
                    session_id=session_id,
                    status="failed",
                    message=sess.message,
                    expires_at=sess.expires_at,
                    poll_interval_ms=sess.poll_interval_ms,
                )

            if not isinstance(payload, dict):
                sess.status = "failed"
                sess.message = "百度网盘 token 响应格式异常"
                sess.wipe_secrets()
                return BaiduOAuthPollResult(
                    session_id=session_id,
                    status="failed",
                    message=sess.message,
                    expires_at=sess.expires_at,
                    poll_interval_ms=sess.poll_interval_ms,
                )

            err_code = str(payload.get("error") or "").strip()
            if err_code:
                if err_code == "authorization_pending":
                    sess.status = "waiting"
                    sess.message = "等待用户在百度网盘 App 或网页确认授权"
                    return BaiduOAuthPollResult(
                        session_id=session_id,
                        status="waiting",
                        message=sess.message,
                        expires_at=sess.expires_at,
                        poll_interval_ms=sess.poll_interval_ms,
                    )
                if err_code == "slow_down":
                    sess.poll_interval_ms += 5000
                    sess.status = "waiting"
                    sess.message = "轮询过快，已自动增大轮询间隔"
                    return BaiduOAuthPollResult(
                        session_id=session_id,
                        status="waiting",
                        message=sess.message,
                        expires_at=sess.expires_at,
                        poll_interval_ms=sess.poll_interval_ms,
                    )
                if err_code == "expired_token":
                    sess.status = "expired"
                    sess.message = "授权码已过期，请重新发起授权"
                    sess.wipe_secrets()
                    return BaiduOAuthPollResult(
                        session_id=session_id,
                        status="expired",
                        message=sess.message,
                        expires_at=sess.expires_at,
                        poll_interval_ms=sess.poll_interval_ms,
                    )
                if err_code in {"authorization_declined", "access_denied"}:
                    sess.status = "canceled"
                    sess.message = "用户已拒绝或取消授权"
                    sess.wipe_secrets()
                    return BaiduOAuthPollResult(
                        session_id=session_id,
                        status="canceled",
                        message=sess.message,
                        expires_at=sess.expires_at,
                        poll_interval_ms=sess.poll_interval_ms,
                    )
                sess.status = "failed"
                err_desc = str(payload.get("error_description") or "").strip()
                sess.message = (
                    f"百度网盘授权失败 ({err_code}): {err_desc}"
                    if err_desc
                    else f"百度网盘授权失败 ({err_code})"
                )
                sess.wipe_secrets()
                return BaiduOAuthPollResult(
                    session_id=session_id,
                    status="failed",
                    message=sess.message,
                    expires_at=sess.expires_at,
                    poll_interval_ms=sess.poll_interval_ms,
                )

            if resp.status_code != 200:
                sess.status = "failed"
                sess.message = f"百度网盘 token 接口返回 HTTP {resp.status_code}"
                sess.wipe_secrets()
                return BaiduOAuthPollResult(
                    session_id=session_id,
                    status="failed",
                    message=sess.message,
                    expires_at=sess.expires_at,
                    poll_interval_ms=sess.poll_interval_ms,
                )

            access_token = str(payload.get("access_token") or "").strip()
            refresh_token = str(payload.get("refresh_token") or "").strip()
            if not access_token or not refresh_token:
                sess.status = "failed"
                sess.message = "百度网盘返回的凭证不完整"
                sess.wipe_secrets()
                return BaiduOAuthPollResult(
                    session_id=session_id,
                    status="failed",
                    message=sess.message,
                    expires_at=sess.expires_at,
                    poll_interval_ms=sess.poll_interval_ms,
                )

            if sess.cancel_requested:
                return self._finalize_canceled_session(sess, session_id)

            raw_exp = payload.get("expires_in")
            try:
                expires_in = (
                    max(60, int(raw_exp))
                    if raw_exp is not None
                    else _DEFAULT_EXPIRES_IN_SECONDS
                )
            except (TypeError, ValueError):
                expires_in = _DEFAULT_EXPIRES_IN_SECONDS

            access_exp = utcnow() + timedelta(seconds=expires_in)
            creds_payload = {
                "auth_mode": "baidu_device_oauth",
                "client_id": sess.app_key,
                "client_secret": sess.secret_key,
                "access_token": access_token,
                "refresh_token": refresh_token,
                "expires_at": _fmt_iso_utc(access_exp),
                "auth_status": "authorized",
                "stream_mode": sess.stream_mode,
            }
            encrypted = cipher.encrypt_json(creds_payload)

            sess.status = "exchanging"
            try:

                async def _persist_baidu_drive() -> tuple[dict[str, Any] | None, str | None]:
                    async with session_factory() as db_session:
                        if sess.drive_id:
                            account = await db_session.get(DriveAccount, sess.drive_id)
                            if account is None:
                                return None, "目标百度网盘不存在"
                            account.base_url = BAIDU_PAN_BASE
                            account.encrypted_credentials = encrypted
                            account.rate_limit_qps = sess.rate_limit_qps
                            if sess.name:
                                account.name = sess.name
                            await db_session.commit()
                            await db_session.refresh(account)
                            mount_count = int(
                                await db_session.scalar(
                                    select(func.count(LibraryMount.id)).where(
                                        LibraryMount.drive_account_id == account.id
                                    )
                                )
                                or 0
                            )
                            remove_drive_runtime_state(account.id)
                            if playback_service is not None:
                                playback_service.invalidate_drive_account(account.id)
                        else:
                            account = DriveAccount(
                                name=sess.name,
                                provider_type="baidu_netdisk",
                                base_url=BAIDU_PAN_BASE,
                                encrypted_credentials=encrypted,
                                rate_limit_qps=sess.rate_limit_qps,
                                is_enabled=True,
                            )
                            db_session.add(account)
                            await db_session.commit()
                            await db_session.refresh(account)
                            mount_count = 0

                        return (
                            build_baidu_drive_summary(
                                account,
                                cipher,
                                mount_count=mount_count,
                            ),
                            None,
                        )

                persist_task = asyncio.create_task(_persist_baidu_drive())
                self._persist_tasks.add(persist_task)

                def _log_persist_exc(done: asyncio.Task[Any]) -> None:
                    self._persist_tasks.discard(done)
                    if not done.cancelled():
                        exc = done.exception()
                        if exc is not None:
                            logger.warning("Shielded Baidu OAuth DB persist failed: %s", exc)

                persist_task.add_done_callback(_log_persist_exc)
                drive_dict, persist_err = await asyncio.shield(persist_task)
                sess.wipe_secrets()

                if persist_err is not None or drive_dict is None:
                    sess.status = "failed"
                    sess.message = persist_err or "保存百度网盘凭证失败"
                    return BaiduOAuthPollResult(
                        session_id=session_id,
                        status="failed",
                        message=sess.message,
                        expires_at=sess.expires_at,
                        poll_interval_ms=sess.poll_interval_ms,
                    )

                sess.status = "authorized"
                sess.message = "百度网盘授权成功，凭证已加密保存"
                sess.result_drive_dict = drive_dict
                self._sessions.pop(session_id, None)
                return BaiduOAuthPollResult(
                    session_id=session_id,
                    status="authorized",
                    message=sess.message,
                    expires_at=sess.expires_at,
                    poll_interval_ms=sess.poll_interval_ms,
                    drive_dict=drive_dict,
                )
            except BaseException:
                sess.wipe_secrets()
                sess.status = "failed"
                self._sessions.pop(session_id, None)
                raise

    def cancel_session(self, *, session_id: str, admin_user_id: str) -> bool:
        sess = self._sessions.get(session_id)
        if sess is None or sess.admin_user_id != admin_user_id:
            return False
        sess.cancel_requested = True
        self._sessions.pop(session_id, None)
        if not sess.lock.locked():
            sess.wipe_secrets()
            sess.status = "canceled"
        return True

    async def _fetch_qr_image_data_url(self, qrcode_url: str) -> str | None:
        """Proxy-fetch Baidu QR image (<=512KB, image/*, no redirects); return None on failure."""
        try:
            async def _read_from_client(client: httpx.AsyncClient) -> str | None:
                async with client.stream(
                    "GET",
                    qrcode_url,
                    follow_redirects=False,
                    timeout=httpx.Timeout(10.0),
                ) as resp:
                    if resp.status_code != 200:
                        return None
                    raw_ct = (
                        (resp.headers.get("content-type") or "")
                        .split(";", 1)[0]
                        .strip()
                        .lower()
                    )
                    if raw_ct not in {
                        "image/png",
                        "image/jpeg",
                        "image/jpg",
                        "image/webp",
                        "image/gif",
                    }:
                        return None
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in resp.aiter_bytes(chunk_size=16384):
                        if not chunk:
                            continue
                        total += len(chunk)
                        if total > _MAX_QR_IMAGE_BYTES:
                            return None
                        chunks.append(chunk)
                    data = b"".join(chunks)
                    if not data:
                        return None
                    encoded = base64.b64encode(data).decode("ascii")
                    return f"data:{raw_ct};base64,{encoded}"

            if self._http_client is not None:
                return await _read_from_client(self._http_client)
            async with httpx.AsyncClient(
                follow_redirects=False,
                timeout=httpx.Timeout(10.0),
            ) as client:
                return await _read_from_client(client)
        except Exception as exc:
            logger.debug(
                "Falling back to segno QR generation for Baidu OAuth (%s)",
                type(exc).__name__,
            )
            return None
