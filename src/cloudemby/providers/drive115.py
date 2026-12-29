"""115 Open Platform PKCE OAuth manager and CloudDriveProvider adapter."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import logging
import posixpath
import secrets
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import urljoin

import httpx
import segno
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cloudemby import __version__
from cloudemby.core.rate_limiter import AsyncTokenBucket, retry_with_backoff
from cloudemby.core.security import CredentialCipher, mask_secret, redact_url
from cloudemby.core.text import (
    normalize_drive_path,
    parent_drive_path,
    sanitize_user_agent,
    validate_http_url,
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

DRIVE_115_API_BASE = "https://proapi.115.com"
DRIVE_115_PASSPORT_BASE = "https://passportapi.115.com"
DRIVE_115_QRCODE_BASE = "https://qrcodeapi.115.com"

_DEFAULT_PAGE_LIMIT = 200
_MAX_PAGES_SAFETY = 500
_PROACTIVE_REFRESH_MARGIN_SECONDS = 300.0
_REFRESH_COOLDOWN_SECONDS = 30.0
_OAUTH_SESSION_TTL_SECONDS = 300
_OAUTH_MAX_SESSIONS_PER_ADMIN = 5
_OAUTH_POLL_TIMEOUT_SECONDS = 6.0
_OAUTH_POLL_INTERVAL_MS = 2000
_DEFAULT_REFRESH_TOKEN_DAYS = 30
_MAX_DOWNLOAD_REDIRECTS = 5
_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})

_115_ACCESS_TOKEN_EXPIRED_CODES = frozenset({40140125})
_115_REAUTH_REQUIRED_CODES = frozenset({40140116, 40140119, 40140120})
_115_REFRESH_TOO_FREQUENT_CODES = frozenset({40140117})
_115_TRANSIENT_CODES = frozenset({770004})


class Drive115OAuthError(DriveError):
    """Error raised during 115 PKCE OAuth session management."""


class _Drive115AuthExpiredError(DriveError):
    """Internal signal for expired 115 access_token (40140125 / HTTP 401)."""


class _Drive115ReauthRequiredError(DriveError):
    """Internal signal for revoked/expired 115 refresh_token (40140116/40140119/40140120)."""


class _Drive115TransientError(DriveError):
    """Internal signal for retryable 115 upstream failures (770004/429/5xx/network)."""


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


def mask_app_id(app_id: str | None) -> str | None:
    """Mask 115 AppID keeping prefix/suffix without revealing full ID."""
    cleaned = (app_id or "").strip()
    if not cleaned:
        return None
    if len(cleaned) <= 4:
        return "••••"
    if len(cleaned) <= 8:
        return f"{cleaned[:2]}••••{cleaned[-2:]}"
    return f"{cleaned[:4]}••••{cleaned[-4:]}"


def _extract_115_error(payload: dict[str, Any]) -> tuple[bool, int | None, str]:
    """Inspect a 115 API JSON payload and return (ok, error_code, message)."""
    state = payload.get("state")
    raw_code = payload.get("code")
    if raw_code is None:
        raw_code = payload.get("errno")
    if raw_code is None:
        raw_code = payload.get("errNo")

    code: int | None = None
    if raw_code is not None and str(raw_code).strip() != "":
        try:
            code = int(raw_code)
        except (TypeError, ValueError):
            code = None

    msg = str(payload.get("message") or payload.get("error") or payload.get("msg") or "").strip()

    if state is False or state == 0:
        return False, code, msg or "115 API returned failure state"
    if code is not None and code != 0:
        return False, code, msg or f"115 API error code {code}"
    return True, None, msg


def _is_safe_entry_name(name: str) -> bool:
    if not name or name in {".", ".."}:
        return False
    if "/" in name or "\\" in name or "\x00" in name:
        return False
    return ".." not in posixpath.normpath(name).split("/")


def _extract_downurl_from_data(data: Any, *, pick_code: str, external_id: str) -> str:
    if not isinstance(data, dict) or not data:
        raise DriveError("115 /open/ufile/downurl returned empty data")

    def _read_url_obj(node: Any) -> str:
        if isinstance(node, dict):
            url_node = node.get("url")
            if isinstance(url_node, dict):
                return str(url_node.get("url") or "").strip()
            if isinstance(url_node, str):
                return url_node.strip()
        return ""

    direct = _read_url_obj(data)
    if direct:
        return direct

    # Exact match by external_id key or pick_code inside dict values
    if external_id and external_id in data:
        cand = _read_url_obj(data[external_id])
        if cand:
            return cand
    if pick_code and pick_code in data:
        cand = _read_url_obj(data[pick_code])
        if cand:
            return cand

    for val in data.values():
        if isinstance(val, dict) and val.get("pick_code") == pick_code:
            cand = _read_url_obj(val)
            if cand:
                return cand

    for val in data.values():
        cand = _read_url_obj(val)
        if cand:
            return cand

    raise DriveError("115 /open/ufile/downurl response missing url")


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


class Drive115OpenProvider(CloudDriveProvider):
    """115 Open Platform adapter supporting PKCE rolling refresh and UA-scoped direct links."""

    provider_type = "115_open"
    supports_dir_mtime_pruning = True

    def __init__(
        self,
        *,
        drive_account_id: str | None = None,
        client_id: str = "",
        access_token: str = "",
        refresh_token: str = "",
        expires_at: datetime | str | float | int | None = None,
        refresh_expires_at: datetime | str | float | int | None = None,
        auth_status: str = "authorized",
        rate_limit_qps: float = 1.0,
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
        self._client_id = client_id.strip()
        self._access_token = access_token.strip()
        self._refresh_token = refresh_token.strip()
        self._expires_at = _parse_datetime_opt(expires_at)
        self._refresh_expires_at = _parse_datetime_opt(refresh_expires_at)
        self._auth_status = (auth_status or "authorized").strip()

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
        self._close_requested = False

    async def aclose(self) -> None:
        if not self._owns_client:
            return
        self._close_requested = True
        if not self._active_refresh_tasks:
            await self._client.aclose()

    def _build_credentials_payload(
        self,
        *,
        access_token: str,
        refresh_token: str,
        expires_at: datetime | None,
        refresh_expires_at: datetime | None,
        auth_status: str,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "client_id": self._client_id,
            "access_token": access_token,
            "refresh_token": refresh_token,
            "expires_at": _fmt_iso_utc(expires_at),
            "auth_status": auth_status,
        }
        if refresh_expires_at is not None:
            payload["refresh_expires_at"] = _fmt_iso_utc(refresh_expires_at)
        return payload

    def _apply_credentials_dict(self, creds: dict[str, Any]) -> None:
        client_id = str(creds.get("client_id") or "").strip()
        if client_id:
            self._client_id = client_id
        self._access_token = str(creds.get("access_token") or "").strip()
        self._refresh_token = str(creds.get("refresh_token") or "").strip()
        self._expires_at = _parse_datetime_opt(creds.get("expires_at"))
        refresh_exp = _parse_datetime_opt(creds.get("refresh_expires_at"))
        if refresh_exp is not None:
            self._refresh_expires_at = refresh_exp
        self._auth_status = str(creds.get("auth_status") or "authorized").strip()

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
                latest_refresh_exp = _parse_datetime_opt(latest.get("refresh_expires_at"))
                if latest.get("client_id"):
                    self._client_id = str(latest["client_id"]).strip()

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
                    if latest_refresh_exp is not None:
                        self._refresh_expires_at = latest_refresh_exp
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
                    refresh_expires_at=self._refresh_expires_at,
                    auth_status="reauth_required",
                )
                await self._on_credentials_updated(payload)

    async def _refresh_access_token(self, *, stale_token: str) -> str:
        if self._load_credentials is None or self._on_credentials_updated is None:
            raise DriveError(
                "115 驱动缺少凭证加载与持久化回调，禁止执行令牌刷新",
                status_code=401,
            )

        load_credentials = self._load_credentials
        save_credentials = self._on_credentials_updated

        async def _do_refresh_pipeline() -> dict[str, Any]:
            try:
                latest = await load_credentials()
                refresh_token_to_use = self._refresh_token
                client_id_to_use = self._client_id
                refresh_exp_to_use = self._refresh_expires_at
                if isinstance(latest, dict):
                    latest_status = str(latest.get("auth_status") or "authorized").strip()
                    if latest_status == "reauth_required":
                        self._auth_status = "reauth_required"
                        self._access_token = ""
                        self._refresh_token = ""
                        raise DriveError("115 授权已失效，请重新扫码授权", status_code=401)
                    latest_access = str(latest.get("access_token") or "").strip()
                    latest_refresh = str(latest.get("refresh_token") or "").strip()
                    latest_exp = _parse_datetime_opt(latest.get("expires_at"))
                    latest_refresh_exp = _parse_datetime_opt(latest.get("refresh_expires_at"))
                    if latest_refresh_exp is not None:
                        refresh_exp_to_use = latest_refresh_exp
                    if latest.get("client_id"):
                        client_id_to_use = str(latest["client_id"]).strip()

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
                        cached_creds: dict[str, Any] = {
                            "client_id": client_id_to_use,
                            "access_token": latest_access,
                            "refresh_token": latest_refresh or refresh_token_to_use,
                            "expires_at": _fmt_iso_utc(latest_exp),
                            "auth_status": latest_status,
                        }
                        if refresh_exp_to_use is not None:
                            cached_creds["refresh_expires_at"] = _fmt_iso_utc(refresh_exp_to_use)
                        return cached_creds

                    if latest_refresh:
                        refresh_token_to_use = latest_refresh

                cooldown_until = getattr(self._runtime_state, "refresh_cooldown_until", None)
                if cooldown_until is not None and time.monotonic() < cooldown_until:
                    raise DriveError("115 刷新令牌过于频繁，处于冷却期", status_code=429)

                if not refresh_token_to_use:
                    raise DriveError("115 缺少 refresh_token，请重新扫码授权", status_code=401)

                url = f"{DRIVE_115_PASSPORT_BASE}/open/refreshToken"
                try:
                    response = await self._client.post(
                        url,
                        data={"refresh_token": refresh_token_to_use},
                    )
                except httpx.HTTPError as exc:
                    raise DriveError(
                        f"115 refreshToken request failed ({type(exc).__name__})",
                        status_code=502,
                    ) from exc

                if response.status_code == 429 or response.status_code >= 500:
                    raise DriveError(
                        f"115 refreshToken HTTP {response.status_code}",
                        status_code=response.status_code,
                    )
                if response.status_code == 401:
                    await self._mark_reauth_required(failed_refresh_token=refresh_token_to_use)
                    raise DriveError("115 授权已失效，请重新扫码授权", status_code=401)
                if response.status_code != 200:
                    raise DriveError(
                        f"115 refreshToken failed with HTTP {response.status_code}",
                        status_code=response.status_code,
                    )

                try:
                    payload = response.json()
                except ValueError as exc:
                    raise DriveError("115 refreshToken returned invalid JSON") from exc

                if not isinstance(payload, dict):
                    raise DriveError("115 refreshToken returned non-object JSON")

                ok, code, msg = _extract_115_error(payload)
                if not ok:
                    if code in _115_REFRESH_TOO_FREQUENT_CODES:
                        now_mono = time.monotonic()
                        self._runtime_state.last_refresh_failed_at = now_mono
                        self._runtime_state.refresh_cooldown_until = (
                            now_mono + _REFRESH_COOLDOWN_SECONDS
                        )
                        raise DriveError(
                            f"115 令牌刷新过于频繁 ({code}): {msg}",
                            status_code=429,
                        )
                    if code in _115_REAUTH_REQUIRED_CODES:
                        await self._mark_reauth_required(
                            failed_refresh_token=refresh_token_to_use
                        )
                        raise DriveError("115 授权已失效，请重新扫码授权", status_code=401)
                    raise DriveError(
                        f"115 refreshToken error ({code}): {msg}",
                        status_code=401 if code else 502,
                    )

                data = payload.get("data")
                if not isinstance(data, dict):
                    raise DriveError("115 refreshToken returned empty data")
                new_access = str(data.get("access_token") or "").strip()
                new_refresh = str(data.get("refresh_token") or "").strip()
                if not new_access or not new_refresh:
                    raise DriveError("115 refreshToken returned incomplete tokens")

                raw_exp = data.get("expires_in")
                try:
                    expires_in = max(60, int(raw_exp)) if raw_exp is not None else 7200
                except (TypeError, ValueError):
                    expires_in = 7200
                new_expires_at = utcnow() + timedelta(seconds=expires_in)

                raw_refresh_exp = data.get("refresh_expires_in")
                if raw_refresh_exp is not None:
                    try:
                        refresh_days_sec = max(3600, int(raw_refresh_exp))
                        refresh_exp_to_use = utcnow() + timedelta(seconds=refresh_days_sec)
                    except (TypeError, ValueError):
                        pass

                updated_creds: dict[str, Any] = {
                    "client_id": client_id_to_use,
                    "access_token": new_access,
                    "refresh_token": new_refresh,
                    "expires_at": _fmt_iso_utc(new_expires_at),
                    "auth_status": "authorized",
                }
                if refresh_exp_to_use is not None:
                    updated_creds["refresh_expires_at"] = _fmt_iso_utc(refresh_exp_to_use)

                # Persist under _refresh_lock so concurrent _mark_reauth_required cannot interleave
                async with self._refresh_lock:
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
                            logger.warning("Shielded 115 refresh task failed: %s", exc)
                    if (
                        self._owns_client
                        and self._close_requested
                        and not self._active_refresh_tasks
                    ):
                        try:
                            loop = asyncio.get_running_loop()
                            loop.create_task(self._client.aclose())
                        except RuntimeError:
                            pass

                refresh_task.add_done_callback(_on_refresh_done)

        refreshed_creds = await asyncio.shield(refresh_task)
        self._apply_credentials_dict(refreshed_creds)
        return self._access_token

    async def _ensure_valid_access_token(self) -> str:
        if self._auth_status == "reauth_required":
            raise DriveError("115 授权已失效，请重新扫码授权", status_code=401)
        if self._expires_at is not None:
            remaining = (self._expires_at - utcnow()).total_seconds()
            if remaining < _PROACTIVE_REFRESH_MARGIN_SECONDS:
                return await self._refresh_access_token(stale_token=self._access_token)
        if not self._access_token:
            if self._refresh_token and self._load_credentials and self._on_credentials_updated:
                return await self._refresh_access_token(stale_token="")
            raise DriveError("115 缺少有效 access_token，请重新扫码授权", status_code=401)
        return self._access_token

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        user_agent: str | None = None,
        _retried_auth: bool = False,
    ) -> dict[str, Any]:
        token = await self._ensure_valid_access_token()
        url = f"{DRIVE_115_API_BASE}{path}"
        headers: dict[str, str] = {"Authorization": f"Bearer {token}"}
        if user_agent is not None:
            headers["User-Agent"] = user_agent

        async def _do_once() -> dict[str, Any]:
            await self._rate_limiter.acquire()
            try:
                response = await self._client.request(
                    method,
                    url,
                    params=params,
                    data=data,
                    headers=headers,
                )
            except httpx.HTTPError as exc:
                raise _Drive115TransientError(
                    f"115 API network error on {path} ({type(exc).__name__})",
                    status_code=502,
                ) from exc

            if response.status_code == 429 or response.status_code >= 500:
                raise _Drive115TransientError(
                    f"115 API transient HTTP {response.status_code} on {path}",
                    status_code=response.status_code,
                )

            if response.status_code == 401:
                try:
                    err_payload = response.json()
                    if isinstance(err_payload, dict):
                        _, err_code, _ = _extract_115_error(err_payload)
                        if err_code in _115_REAUTH_REQUIRED_CODES:
                            raise _Drive115ReauthRequiredError(
                                "115 授权已失效，请重新扫码授权",
                                status_code=401,
                            )
                except ValueError:
                    pass
                raise _Drive115AuthExpiredError("115 HTTP 401 unauthorized", status_code=401)

            if response.status_code != 200:
                raise DriveError(
                    f"115 API HTTP {response.status_code} on {path}",
                    status_code=response.status_code,
                )

            try:
                payload = response.json()
            except ValueError as exc:
                raise DriveError(f"115 API returned invalid JSON on {path}") from exc

            if not isinstance(payload, dict):
                raise DriveError(f"115 API returned non-object JSON on {path}")

            ok, code, msg = _extract_115_error(payload)
            if not ok:
                if code in _115_ACCESS_TOKEN_EXPIRED_CODES:
                    raise _Drive115AuthExpiredError(
                        f"115 access_token expired ({code}): {msg}",
                        status_code=401,
                    )
                if code in _115_REAUTH_REQUIRED_CODES:
                    raise _Drive115ReauthRequiredError(
                        f"115 授权已失效 ({code}): {msg}",
                        status_code=401,
                    )
                if code in _115_TRANSIENT_CODES:
                    raise _Drive115TransientError(
                        f"115 rate-limited ({code}): {msg}",
                        status_code=429,
                    )
                raise DriveError(
                    f"115 API error on {path} (code={code}): {msg}",
                    status_code=code if isinstance(code, int) else None,
                )
            return payload

        try:
            return await retry_with_backoff(
                _do_once,
                max_attempts=3,
                base_delay=0.4,
                max_delay=4.0,
                retry_on=(_Drive115TransientError,),
            )
        except _Drive115ReauthRequiredError as exc:
            await self._mark_reauth_required(failed_access_token=token)
            raise DriveError("115 授权已失效，请重新扫码授权", status_code=401) from exc
        except _Drive115AuthExpiredError:
            if not _retried_auth:
                await self._refresh_access_token(stale_token=token)
                return await self._request_json(
                    method,
                    path,
                    params=params,
                    data=data,
                    user_agent=user_agent,
                    _retried_auth=True,
                )
            raise

    async def test_connection(self) -> ConnectionCheckResult:
        try:
            payload = await self._request_json("GET", "/open/user/info")
        except DriveError as exc:
            return ConnectionCheckResult(ok=False, message=str(exc))

        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        raw_name = str(data.get("user_name") or data.get("nick_name") or "115 用户").strip()
        masked_user = mask_secret(raw_name, keep=2) if len(raw_name) > 2 else raw_name

        space_summary = ""
        rt_space = data.get("rt_space_info")
        if isinstance(rt_space, dict):
            all_total = rt_space.get("all_total")
            all_used = rt_space.get("all_used")
            if isinstance(all_total, dict) and isinstance(all_used, dict):
                try:
                    total_tb = int(all_total.get("size") or 0) / (1024**4)
                    used_tb = int(all_used.get("size") or 0) / (1024**4)
                    space_summary = f"，空间 {used_tb:.2f} / {total_tb:.2f} TB"
                except (TypeError, ValueError):
                    pass

        return ConnectionCheckResult(
            ok=True,
            message=f"115 开放平台连接成功（用户：{masked_user}{space_summary}）",
            details={"user_hint": masked_user, "space_summary": space_summary.lstrip("，")},
        )

    async def list_directory(self, dir_ref: DriveDirRef) -> list[DriveEntry]:
        cid = (dir_ref.external_id or "0").strip() or "0"
        dir_path = normalize_drive_path(dir_ref.path)
        entries: list[DriveEntry] = []
        offset = 0
        page = 0

        while page < _MAX_PAGES_SAFETY:
            page += 1
            payload = await self._request_json(
                "GET",
                "/open/ufile/files",
                params={
                    "cid": cid,
                    "limit": _DEFAULT_PAGE_LIMIT,
                    "offset": offset,
                    "show_dir": 1,
                    "cur": 1,
                },
            )
            raw_data = payload.get("data")
            if not isinstance(raw_data, list) or not raw_data:
                break

            for raw in raw_data:
                if not isinstance(raw, dict):
                    continue
                name = str(raw.get("fn") or raw.get("name") or raw.get("n") or "").strip()
                if not _is_safe_entry_name(name):
                    logger.warning("Skipping unsafe 115 entry name inside %s", dir_path)
                    continue

                full_path = normalize_drive_path(f"{dir_path}/{name}")
                if parent_drive_path(full_path) != dir_path:
                    logger.warning("Skipping path-escaping 115 entry inside %s", dir_path)
                    continue

                if "is_dir" in raw:
                    is_dir = bool(raw["is_dir"])
                elif "fc" in raw:
                    is_dir = str(raw["fc"]).strip() == "0"
                else:
                    is_dir = raw.get("fid") is None and raw.get("cid") is not None

                raw_id = raw.get("fid") or raw.get("cid") or raw.get("file_id") or raw.get("id")
                external_id = str(raw_id).strip() if raw_id is not None else ""
                if not external_id:
                    continue

                raw_size = raw.get("fs") if raw.get("fs") is not None else raw.get("size")
                try:
                    size = max(0, int(raw_size)) if raw_size is not None else 0
                except (TypeError, ValueError):
                    size = 0

                modified_at = (
                    _parse_datetime_opt(raw.get("upt"))
                    or _parse_datetime_opt(raw.get("uet"))
                    or _parse_datetime_opt(raw.get("modified_at"))
                )
                pc_raw = raw.get("pc") or raw.get("pick_code")
                pick_code = str(pc_raw).strip() if pc_raw else None

                entries.append(
                    DriveEntry(
                        external_id=external_id,
                        path=full_path,
                        name=name,
                        is_dir=is_dir,
                        size=size,
                        modified_at=modified_at,
                        pick_code=pick_code,
                        sign=None,
                    )
                )

            offset += len(raw_data)
            raw_count = payload.get("count")
            try:
                total_count = int(raw_count) if raw_count is not None else None
            except (TypeError, ValueError):
                total_count = None

            if total_count is not None and offset >= total_count:
                break
            if len(raw_data) < _DEFAULT_PAGE_LIMIT:
                break

        return entries

    async def get_direct_url(
        self,
        file_ref: DriveFileRef,
        user_agent: str | None = None,
    ) -> DirectUrlResult:
        pick_code = (file_ref.pick_code or file_ref.external_id or "").strip()
        if not pick_code:
            raise DriveError("115 file missing pick_code for direct URL resolution")

        sanitized_ua = sanitize_user_agent(user_agent)
        payload = await self._request_json(
            "POST",
            "/open/ufile/downurl",
            data={"pick_code": pick_code},
            user_agent=sanitized_ua,
        )
        raw_url = _extract_downurl_from_data(
            payload.get("data"),
            pick_code=pick_code,
            external_id=file_ref.external_id,
        )
        try:
            validated_url = validate_http_url(raw_url)
        except ValueError as exc:
            raise DriveError("115 returned invalid or unsafe direct URL") from exc

        logger.debug(
            "Resolved 115 direct URL for %s -> %s",
            file_ref.path,
            redact_url(validated_url),
        )
        return DirectUrlResult(url=validated_url, expires_in_seconds=1500)

    async def download_file(
        self,
        file_ref: DriveFileRef,
        *,
        max_bytes: int = 10 * 1024 * 1024,
    ) -> bytes:
        ua = f"CloudEmby/{__version__}"
        direct = await self.get_direct_url(file_ref, user_agent=ua)
        try:
            current_url = validate_http_url(direct.url)
        except ValueError as exc:
            raise DriveError("115 download URL is invalid") from exc

        await self._rate_limiter.acquire()
        chunks: list[bytes] = []
        total = 0
        try:
            for hop in range(_MAX_DOWNLOAD_REDIRECTS + 1):
                current_url = validate_http_url(current_url)
                async with self._client.stream(
                    "GET",
                    current_url,
                    headers={"User-Agent": ua},
                    follow_redirects=False,
                    timeout=httpx.Timeout(self._timeout),
                ) as response:
                    if response.status_code in _REDIRECT_STATUS_CODES:
                        if hop >= _MAX_DOWNLOAD_REDIRECTS:
                            raise DriveError(
                                "Too many redirects downloading 115 file", status_code=502
                            )
                        location = response.headers.get("location", "").strip()
                        if not location:
                            raise DriveError(
                                "115 download redirect missing Location", status_code=502
                            )
                        try:
                            current_url = validate_http_url(urljoin(current_url, location))
                        except ValueError as exc:
                            raise DriveError(
                                "115 download redirect URL is unsafe", status_code=502
                            ) from exc
                        continue

                    if response.status_code != 200:
                        raise DriveError(
                            f"115 download failed with HTTP {response.status_code}",
                            status_code=response.status_code,
                        )
                    async for chunk in response.aiter_bytes(chunk_size=65536):
                        total += len(chunk)
                        if total > max_bytes:
                            raise DriveError(f"Downloaded file exceeds max_bytes ({max_bytes})")
                        chunks.append(chunk)
                    break
        except ValueError as exc:
            raise DriveError("115 download URL validation failed") from exc
        except httpx.HTTPError as exc:
            raise DriveError(f"115 download network error ({type(exc).__name__})") from exc

        return b"".join(chunks)


@dataclass(slots=True)
class _OAuthSession:
    session_id: str
    admin_user_id: str
    mode: Literal["create", "reauth"]
    drive_id: str | None
    name: str
    client_id: str
    rate_limit_qps: float
    code_verifier: str
    uid: str
    time_val: str
    sign: str
    status: str
    message: str
    created_at: datetime
    expires_at: datetime
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    cancel_requested: bool = False
    result_drive_dict: dict[str, Any] | None = None

    def wipe_secrets(self) -> None:
        self.code_verifier = ""
        self.uid = ""
        self.sign = ""
        self.time_val = ""


@dataclass(slots=True, frozen=True)
class OAuthStartResult:
    session_id: str
    mode: Literal["create", "reauth"]
    qr_image_data_url: str
    expires_at: datetime
    poll_interval_ms: int


@dataclass(slots=True, frozen=True)
class OAuthPollResult:
    session_id: str
    status: str
    message: str
    expires_at: datetime
    drive_dict: dict[str, Any] | None = None


def build_115_drive_summary(
    account: DriveAccount,
    cipher: CredentialCipher,
    *,
    mount_count: int,
) -> dict[str, Any]:
    """Build masked DriveItem payload dictionary for a 115_open DriveAccount."""
    creds: dict[str, Any] = {}
    if account.encrypted_credentials:
        try:
            creds = cipher.decrypt_json(account.encrypted_credentials)
        except ValueError:
            creds = {}

    client_id = str(creds.get("client_id") or "").strip()
    access_token = str(creds.get("access_token") or "").strip()
    refresh_token = str(creds.get("refresh_token") or "").strip()
    raw_auth_status = str(creds.get("auth_status") or "").strip()
    refresh_exp = _parse_datetime_opt(creds.get("refresh_expires_at"))
    access_exp = _parse_datetime_opt(creds.get("expires_at"))
    display_exp = refresh_exp or access_exp

    if raw_auth_status == "reauth_required" or not (access_token or refresh_token):
        auth_status = "reauth_required"
    elif refresh_exp is not None and (refresh_exp - utcnow()).total_seconds() <= 7 * 86400:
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
        "auth_mode": "pkce_oauth",
        "has_credentials": bool(access_token and refresh_token),
        "credential_mask": mask_secret(token_hint) if token_hint else "",
        "app_id_mask": mask_app_id(client_id),
        "auth_status": auth_status,
        "token_expires_at": _fmt_iso_utc(display_exp),
        "username_hint": None,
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


def _build_pkce_pair() -> tuple[str, str]:
    code_verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(code_verifier.encode("utf-8")).digest()
    code_challenge = base64.urlsafe_b64encode(digest).decode("utf-8").rstrip("=")
    return code_verifier, code_challenge


class Drive115OAuthManager:
    """In-memory bounded PKCE OAuth session manager for 115 QR login."""

    def __init__(self, *, http_client: httpx.AsyncClient | None = None) -> None:
        self._sessions: dict[str, _OAuthSession] = {}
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
        client_id: str,
        drive_id: str | None,
        name: str,
        rate_limit_qps: float,
    ) -> OAuthStartResult:
        now = utcnow()
        self._prune_expired(now)

        active_for_admin = sum(
            1
            for sess in self._sessions.values()
            if sess.admin_user_id == admin_user_id
            and not sess.cancel_requested
            and sess.status in {"waiting", "scanned", "exchanging"}
            and sess.expires_at > now
        )
        pending_for_admin = self._pending_starts.get(admin_user_id, 0)
        if active_for_admin + pending_for_admin >= _OAUTH_MAX_SESSIONS_PER_ADMIN:
            raise Drive115OAuthError(
                "当前并发 115 扫码会话数量已达上限（最多 5 个），请先完成或取消已有会话",
                status_code=429,
            )

        self._pending_starts[admin_user_id] = pending_for_admin + 1
        try:
            code_verifier, code_challenge = _build_pkce_pair()
            url = f"{DRIVE_115_PASSPORT_BASE}/open/authDeviceCode"
            form_data = {
                "client_id": client_id,
                "code_challenge": code_challenge,
                "code_challenge_method": "sha256",
            }

            try:
                if self._http_client is not None:
                    response = await self._http_client.post(
                        url,
                        data=form_data,
                        timeout=httpx.Timeout(15.0),
                    )
                else:
                    async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as client:
                        response = await client.post(url, data=form_data)
            except httpx.HTTPError as exc:
                raise Drive115OAuthError(
                    f"请求 115 授权二维码失败 ({type(exc).__name__})",
                    status_code=502,
                ) from exc

            if response.status_code != 200:
                raise Drive115OAuthError(
                    f"115 authDeviceCode 返回 HTTP {response.status_code}",
                    status_code=502,
                )
            try:
                payload = response.json()
            except ValueError as exc:
                raise Drive115OAuthError(
                    "115 authDeviceCode 返回无效 JSON", status_code=502
                ) from exc

            if not isinstance(payload, dict):
                raise Drive115OAuthError("115 authDeviceCode 响应格式异常", status_code=502)

            ok, code, msg = _extract_115_error(payload)
            if not ok:
                raise Drive115OAuthError(
                    f"115 authDeviceCode 被拒绝 ({code}): {msg}", status_code=502
                )

            data = payload.get("data")
            if not isinstance(data, dict):
                raise Drive115OAuthError("115 authDeviceCode 缺少 data 字段", status_code=502)

            uid = str(data.get("uid") or "").strip()
            time_val = str(data.get("time") or "").strip()
            sign = str(data.get("sign") or "").strip()
            qrcode_content = str(data.get("qrcode") or "").strip()
            if not uid or not time_val or not sign or not qrcode_content:
                raise Drive115OAuthError("115 authDeviceCode 缺少必要二维码参数", status_code=502)

            qr_data_url = _generate_qr_data_url(qrcode_content)
            session_id = secrets.token_hex(16)
            created_at = utcnow()
            expires_at = created_at + timedelta(seconds=_OAUTH_SESSION_TTL_SECONDS)
            mode: Literal["create", "reauth"] = "reauth" if drive_id else "create"

            self._sessions[session_id] = _OAuthSession(
                session_id=session_id,
                admin_user_id=admin_user_id,
                mode=mode,
                drive_id=drive_id,
                name=name,
                client_id=client_id,
                rate_limit_qps=rate_limit_qps,
                code_verifier=code_verifier,
                uid=uid,
                time_val=time_val,
                sign=sign,
                status="waiting",
                message="等待手机 115 App 扫码",
                created_at=created_at,
                expires_at=expires_at,
            )

            return OAuthStartResult(
                session_id=session_id,
                mode=mode,
                qr_image_data_url=qr_data_url,
                expires_at=expires_at,
                poll_interval_ms=_OAUTH_POLL_INTERVAL_MS,
            )
        finally:
            remaining = self._pending_starts.get(admin_user_id, 0) - 1
            if remaining > 0:
                self._pending_starts[admin_user_id] = remaining
            else:
                self._pending_starts.pop(admin_user_id, None)

    def _finalize_canceled_session(self, sess: _OAuthSession, session_id: str) -> OAuthPollResult:
        sess.status = "canceled"
        sess.message = "已取消授权"
        sess.wipe_secrets()
        self._sessions.pop(session_id, None)
        return OAuthPollResult(
            session_id=session_id,
            status="canceled",
            message=sess.message,
            expires_at=sess.expires_at,
        )

    async def poll_status(
        self,
        *,
        session_id: str,
        admin_user_id: str,
        session_factory: async_sessionmaker[AsyncSession],
        cipher: CredentialCipher,
        playback_service: Any,
    ) -> OAuthPollResult:
        from cloudemby.providers.factory import remove_drive_runtime_state

        sess = self._sessions.get(session_id)
        if sess is None or sess.admin_user_id != admin_user_id:
            raise Drive115OAuthError("115 扫码会话不存在或已失效", status_code=404)

        async with sess.lock:
            if sess.cancel_requested:
                return self._finalize_canceled_session(sess, session_id)

            now = utcnow()
            if sess.status == "authorized":
                return OAuthPollResult(
                    session_id=session_id,
                    status="authorized",
                    message=sess.message,
                    expires_at=sess.expires_at,
                    drive_dict=sess.result_drive_dict,
                )
            if sess.status in {"expired", "canceled", "failed"}:
                return OAuthPollResult(
                    session_id=session_id,
                    status=sess.status,
                    message=sess.message,
                    expires_at=sess.expires_at,
                )
            if sess.expires_at <= now:
                sess.status = "expired"
                sess.message = "二维码已过期，请刷新二维码"
                sess.wipe_secrets()
                return OAuthPollResult(
                    session_id=session_id,
                    status="expired",
                    message=sess.message,
                    expires_at=sess.expires_at,
                )

            poll_url = f"{DRIVE_115_QRCODE_BASE}/get/status/"
            poll_params = {"uid": sess.uid, "time": sess.time_val, "sign": sess.sign}
            try:
                if self._http_client is not None:
                    resp = await self._http_client.get(
                        poll_url,
                        params=poll_params,
                        timeout=httpx.Timeout(_OAUTH_POLL_TIMEOUT_SECONDS),
                    )
                else:
                    async with httpx.AsyncClient(
                        timeout=httpx.Timeout(_OAUTH_POLL_TIMEOUT_SECONDS)
                    ) as client:
                        resp = await client.get(poll_url, params=poll_params)
            except httpx.TimeoutException:
                if sess.cancel_requested:
                    return self._finalize_canceled_session(sess, session_id)
                sess.status = "waiting"
                sess.message = "等待手机 115 App 扫码"
                return OAuthPollResult(
                    session_id=session_id,
                    status="waiting",
                    message=sess.message,
                    expires_at=sess.expires_at,
                )
            except httpx.HTTPError as exc:
                if sess.cancel_requested:
                    return self._finalize_canceled_session(sess, session_id)
                sess.status = "failed"
                sess.message = f"查询 115 扫码状态失败 ({type(exc).__name__})"
                sess.wipe_secrets()
                return OAuthPollResult(
                    session_id=session_id,
                    status="failed",
                    message=sess.message,
                    expires_at=sess.expires_at,
                )

            if sess.cancel_requested:
                return self._finalize_canceled_session(sess, session_id)

            if resp.status_code != 200:
                sess.status = "failed"
                sess.message = f"115 扫码状态接口返回 HTTP {resp.status_code}"
                sess.wipe_secrets()
                return OAuthPollResult(
                    session_id=session_id,
                    status="failed",
                    message=sess.message,
                    expires_at=sess.expires_at,
                )

            try:
                payload = resp.json()
            except ValueError:
                sess.status = "failed"
                sess.message = "115 扫码状态接口返回无效 JSON"
                sess.wipe_secrets()
                return OAuthPollResult(
                    session_id=session_id,
                    status="failed",
                    message=sess.message,
                    expires_at=sess.expires_at,
                )

            if not isinstance(payload, dict):
                sess.status = "failed"
                sess.message = "115 扫码状态响应格式异常"
                sess.wipe_secrets()
                return OAuthPollResult(
                    session_id=session_id,
                    status="failed",
                    message=sess.message,
                    expires_at=sess.expires_at,
                )

            state = payload.get("state")
            data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            if state == 0 or state is False:
                sess.status = "expired"
                sess.message = str(payload.get("message") or "二维码已过期，请刷新二维码")
                sess.wipe_secrets()
                return OAuthPollResult(
                    session_id=session_id,
                    status="expired",
                    message=sess.message,
                    expires_at=sess.expires_at,
                )

            raw_status = data.get("status")
            try:
                qr_status = int(raw_status) if raw_status is not None else 0
            except (TypeError, ValueError):
                qr_status = 0

            if qr_status == 0:
                sess.status = "waiting"
                sess.message = "等待手机 115 App 扫码"
                return OAuthPollResult(
                    session_id=session_id,
                    status="waiting",
                    message=sess.message,
                    expires_at=sess.expires_at,
                )
            if qr_status == 1:
                sess.status = "scanned"
                sess.message = "已扫码，请在手机端点击确认"
                return OAuthPollResult(
                    session_id=session_id,
                    status="scanned",
                    message=sess.message,
                    expires_at=sess.expires_at,
                )
            if qr_status == -1:
                sess.status = "expired"
                sess.message = "二维码已过期，请刷新二维码"
                sess.wipe_secrets()
                return OAuthPollResult(
                    session_id=session_id,
                    status="expired",
                    message=sess.message,
                    expires_at=sess.expires_at,
                )
            if qr_status == -2:
                sess.status = "canceled"
                sess.message = "手机端已取消授权"
                sess.wipe_secrets()
                return OAuthPollResult(
                    session_id=session_id,
                    status="canceled",
                    message=sess.message,
                    expires_at=sess.expires_at,
                )
            if qr_status != 2:
                sess.status = "failed"
                sess.message = f"未知 115 扫码状态：{qr_status}"
                sess.wipe_secrets()
                return OAuthPollResult(
                    session_id=session_id,
                    status="failed",
                    message=sess.message,
                    expires_at=sess.expires_at,
                )

            # Confirmed (qr_status == 2): atomically transition & exchange token
            sess.status = "exchanging"
            try:
                uid_for_exchange = sess.uid
                verifier_for_exchange = sess.code_verifier
                sess.wipe_secrets()

                token_url = f"{DRIVE_115_PASSPORT_BASE}/open/deviceCodeToToken"
                token_form = {"uid": uid_for_exchange, "code_verifier": verifier_for_exchange}
                try:
                    if self._http_client is not None:
                        tok_resp = await self._http_client.post(
                            token_url,
                            data=token_form,
                            timeout=httpx.Timeout(15.0),
                        )
                    else:
                        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as client:
                            tok_resp = await client.post(token_url, data=token_form)
                except httpx.HTTPError as exc:
                    if sess.cancel_requested:
                        return self._finalize_canceled_session(sess, session_id)
                    sess.status = "failed"
                    sess.message = f"兑换 115 令牌失败 ({type(exc).__name__})"
                    return OAuthPollResult(
                        session_id=session_id,
                        status="failed",
                        message=sess.message,
                        expires_at=sess.expires_at,
                    )

                if tok_resp.status_code != 200:
                    if sess.cancel_requested:
                        return self._finalize_canceled_session(sess, session_id)
                    sess.status = "failed"
                    sess.message = f"115 deviceCodeToToken 返回 HTTP {tok_resp.status_code}"
                    return OAuthPollResult(
                        session_id=session_id,
                        status="failed",
                        message=sess.message,
                        expires_at=sess.expires_at,
                    )

                try:
                    tok_payload = tok_resp.json()
                except ValueError:
                    sess.status = "failed"
                    sess.message = "115 deviceCodeToToken 返回无效 JSON"
                    return OAuthPollResult(
                        session_id=session_id,
                        status="failed",
                        message=sess.message,
                        expires_at=sess.expires_at,
                    )

                if not isinstance(tok_payload, dict):
                    sess.status = "failed"
                    sess.message = "115 deviceCodeToToken 响应格式异常"
                    return OAuthPollResult(
                        session_id=session_id,
                        status="failed",
                        message=sess.message,
                        expires_at=sess.expires_at,
                    )

                tok_ok, tok_code, tok_msg = _extract_115_error(tok_payload)
                if not tok_ok:
                    if sess.cancel_requested:
                        return self._finalize_canceled_session(sess, session_id)
                    sess.status = "failed"
                    sess.message = f"115 换取令牌失败 ({tok_code}): {tok_msg}"
                    return OAuthPollResult(
                        session_id=session_id,
                        status="failed",
                        message=sess.message,
                        expires_at=sess.expires_at,
                    )

                tok_data = tok_payload.get("data")
                if not isinstance(tok_data, dict):
                    sess.status = "failed"
                    sess.message = "115 deviceCodeToToken 缺少 data 字段"
                    return OAuthPollResult(
                        session_id=session_id,
                        status="failed",
                        message=sess.message,
                        expires_at=sess.expires_at,
                    )

                access_token = str(tok_data.get("access_token") or "").strip()
                refresh_token = str(tok_data.get("refresh_token") or "").strip()
                if not access_token or not refresh_token:
                    sess.status = "failed"
                    sess.message = "115 返回的凭证不完整"
                    return OAuthPollResult(
                        session_id=session_id,
                        status="failed",
                        message=sess.message,
                        expires_at=sess.expires_at,
                    )

                if sess.cancel_requested:
                    return self._finalize_canceled_session(sess, session_id)

                raw_exp = tok_data.get("expires_in")
                try:
                    expires_in = max(60, int(raw_exp)) if raw_exp is not None else 7200
                except (TypeError, ValueError):
                    expires_in = 7200

                now_after = utcnow()
                access_exp = now_after + timedelta(seconds=expires_in)
                raw_refresh_exp = tok_data.get("refresh_expires_in")
                try:
                    refresh_exp_secs = (
                        max(3600, int(raw_refresh_exp))
                        if raw_refresh_exp is not None
                        else _DEFAULT_REFRESH_TOKEN_DAYS * 86400
                    )
                except (TypeError, ValueError):
                    refresh_exp_secs = _DEFAULT_REFRESH_TOKEN_DAYS * 86400
                refresh_exp = now_after + timedelta(seconds=refresh_exp_secs)

                creds_payload = {
                    "client_id": sess.client_id,
                    "access_token": access_token,
                    "refresh_token": refresh_token,
                    "expires_at": _fmt_iso_utc(access_exp),
                    "refresh_expires_at": _fmt_iso_utc(refresh_exp),
                    "auth_status": "authorized",
                }
                encrypted = cipher.encrypt_json(creds_payload)

                async def _persist_115_drive() -> tuple[dict[str, Any] | None, str | None]:
                    async with session_factory() as db_session:
                        if sess.drive_id:
                            account = await db_session.get(DriveAccount, sess.drive_id)
                            if account is None:
                                return None, "目标 115 网盘不存在"
                            account.base_url = DRIVE_115_API_BASE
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
                                provider_type="115_open",
                                base_url=DRIVE_115_API_BASE,
                                encrypted_credentials=encrypted,
                                rate_limit_qps=sess.rate_limit_qps,
                                is_enabled=True,
                            )
                            db_session.add(account)
                            await db_session.commit()
                            await db_session.refresh(account)
                            mount_count = 0

                        return (
                            build_115_drive_summary(
                                account,
                                cipher,
                                mount_count=mount_count,
                            ),
                            None,
                        )

                persist_task = asyncio.create_task(_persist_115_drive())
                self._persist_tasks.add(persist_task)

                def _log_persist_exc(done: asyncio.Task[Any]) -> None:
                    self._persist_tasks.discard(done)
                    if not done.cancelled():
                        exc = done.exception()
                        if exc is not None:
                            logger.warning("Shielded 115 OAuth DB persist failed: %s", exc)

                persist_task.add_done_callback(_log_persist_exc)
                drive_dict, persist_err = await asyncio.shield(persist_task)
                if persist_err is not None or drive_dict is None:
                    sess.status = "failed"
                    sess.message = persist_err or "保存 115 网盘凭证失败"
                    return OAuthPollResult(
                        session_id=session_id,
                        status="failed",
                        message=sess.message,
                        expires_at=sess.expires_at,
                    )

                sess.status = "authorized"
                sess.message = "授权成功，凭证已加密保存"
                sess.result_drive_dict = drive_dict
                self._sessions.pop(session_id, None)
                return OAuthPollResult(
                    session_id=session_id,
                    status="authorized",
                    message=sess.message,
                    expires_at=sess.expires_at,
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
