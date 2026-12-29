"""OpenList / AList v3 cloud drive provider adapter.

Strictly implements ARCHITECTURE.md Section 6:
- Raw `Authorization: <token_or_jwt>` header (NO `Bearer ` prefix).
- Supports `auth_mode="token"` and `auth_mode="password"` with Singleflight 401 re-login.
- Validates BOTH HTTP status == 200 AND JSON payload["code"] == 200.
- Explicit pagination (`per_page=100`, never `0`) with token bucket & exponential backoff.
- Exact `User-Agent` passthrough on `/api/fs/get` (explicit `""` when missing).
- `/d{quoted_path}` fallback, `public_base_url` rewriting, and http/https scheme validation.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

import httpx

from cloudemby.core.rate_limiter import AsyncTokenBucket, retry_with_backoff
from cloudemby.core.security import redact_url
from cloudemby.core.text import (
    normalize_drive_path,
    sanitize_user_agent,
    validate_http_url,
)
from cloudemby.providers.base import (
    CloudDriveProvider,
    ConnectionCheckResult,
    CredentialsUpdatedCallback,
    DirectUrlResult,
    DriveDirRef,
    DriveEntry,
    DriveError,
    DriveFileRef,
)

logger = logging.getLogger(__name__)

_DEFAULT_PER_PAGE = 100
_MAX_PAGES_SAFETY = 500


class _OpenListAuthError(DriveError):
    """Internal signal for HTTP 401 or JSON code == 401."""


class _OpenListTransientError(DriveError):
    """Internal signal for retryable upstream failures (429/5xx/network)."""


def _parse_iso_datetime(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _validate_http_url(url: str) -> str:
    try:
        return validate_http_url(url)
    except ValueError as exc:
        raise DriveError("Rejected unsafe or invalid redirect URL") from exc


def _rewrite_base_url(
    url: str,
    *,
    internal_base_url: str,
    public_base_url: str | None,
    prefer_internal: bool = False,
) -> str:
    """Resolve relative raw_url and rewrite between internal and public base URLs."""
    trimmed = url.strip()
    internal_clean = internal_base_url.rstrip("/")
    public_clean = public_base_url.rstrip("/") if public_base_url else None
    target_base = internal_clean if prefer_internal else (public_clean or internal_clean)

    if trimmed.startswith("/"):
        return _validate_http_url(f"{target_base}{trimmed}")

    parts = urlsplit(trimmed)
    if not parts.scheme:
        return _validate_http_url(f"{target_base}/{trimmed.lstrip('/')}")

    if public_clean:
        internal_parts = urlsplit(internal_clean)
        pub_parts = urlsplit(public_clean)
        if prefer_internal:
            if (
                parts.scheme.lower() == pub_parts.scheme.lower()
                and parts.netloc.lower() == pub_parts.netloc.lower()
            ):
                rewritten = urlunsplit(
                    (
                        internal_parts.scheme,
                        internal_parts.netloc,
                        parts.path,
                        parts.query,
                        parts.fragment,
                    )
                )
                return _validate_http_url(rewritten)
        elif (
            parts.scheme.lower() == internal_parts.scheme.lower()
            and parts.netloc.lower() == internal_parts.netloc.lower()
        ):
            rewritten = urlunsplit(
                (pub_parts.scheme, pub_parts.netloc, parts.path, parts.query, parts.fragment)
            )
            return _validate_http_url(rewritten)

    return _validate_http_url(trimmed)


def _parse_extra_headers(raw_header: Any) -> dict[str, str] | None:
    if not raw_header:
        return None
    parsed: Any = raw_header
    if isinstance(raw_header, str):
        text = raw_header.strip()
        if not text:
            return None
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return {"raw": text}
    if not isinstance(parsed, dict) or not parsed:
        return None
    result: dict[str, str] = {}
    for k, v in parsed.items():
        if isinstance(v, list):
            result[str(k)] = ", ".join(str(x) for x in v)
        else:
            result[str(k)] = str(v)
    return result or None


class OpenListDriveProvider(CloudDriveProvider):
    """OpenList / AList v3 HTTP API adapter."""

    provider_type = "openlist"

    def __init__(
        self,
        *,
        base_url: str,
        public_base_url: str | None = None,
        auth_mode: str = "token",
        token: str | None = None,
        username: str | None = None,
        password: str | None = None,
        rate_limit_qps: float = 5.0,
        rate_limiter: AsyncTokenBucket | None = None,
        login_lock: asyncio.Lock | None = None,
        timeout: float = 20.0,
        http_client: httpx.AsyncClient | None = None,
        on_credentials_updated: CredentialsUpdatedCallback | None = None,
    ) -> None:
        super().__init__(on_credentials_updated=on_credentials_updated)
        validated_base = validate_http_url(base_url).rstrip("/")
        if not validated_base:
            raise ValueError("OpenList base_url is required")
        self._base_url = validated_base
        self._public_base_url = (
            validate_http_url(public_base_url).rstrip("/") if public_base_url else None
        )
        self._auth_mode = auth_mode.lower()
        if self._auth_mode not in {"token", "password"}:
            raise ValueError(f"Unsupported OpenList auth_mode: {auth_mode!r}")
        self._token = (token or "").strip()
        self._username = (username or "").strip()
        self._password = password or ""
        self._rate_limiter = rate_limiter or AsyncTokenBucket(qps=max(0.5, float(rate_limit_qps)))
        self._timeout = timeout
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            follow_redirects=True,
            max_redirects=5,
        )
        self._login_lock = login_lock or asyncio.Lock()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def _build_auth_headers(
        self,
        *,
        token: str | None,
        user_agent: str | None = None,
    ) -> dict[str, str]:
        headers: dict[str, str] = {}
        if token:
            # OpenList/AList expects raw token or JWT with NO "Bearer " prefix
            headers["Authorization"] = token
        if user_agent is not None:
            # Explicitly override httpx's default User-Agent header (even when "")
            headers["User-Agent"] = user_agent
        return headers

    async def _login(self, *, stale_token: str | None) -> str:
        """Singleflight password login; skips redundant login if another coroutine refreshed."""
        if self._auth_mode != "password":
            raise DriveError(
                "OpenList authentication failed (invalid static token)",
                status_code=401,
            )
        if not self._username or not self._password:
            raise DriveError("OpenList password auth requires username and password")

        async with self._login_lock:
            if self._token and self._token != stale_token:
                return self._token

            url = f"{self._base_url}/api/auth/login"
            try:
                response = await self._client.post(
                    url,
                    json={"username": self._username, "password": self._password},
                )
            except httpx.HTTPError as exc:
                raise DriveError(f"OpenList login request failed ({type(exc).__name__})") from exc

            if response.status_code != 200:
                raise DriveError(
                    f"OpenList login failed with HTTP {response.status_code}",
                    status_code=response.status_code,
                )
            try:
                payload = response.json()
            except ValueError as exc:
                raise DriveError("OpenList login returned invalid JSON") from exc

            if not isinstance(payload, dict) or payload.get("code") != 200:
                msg = payload.get("message") if isinstance(payload, dict) else "unknown error"
                code = payload.get("code") if isinstance(payload, dict) else None
                raise DriveError(
                    f"OpenList login rejected: {msg}",
                    status_code=code if isinstance(code, int) else None,
                )

            data = payload.get("data") or {}
            new_token = str(data.get("token") or "").strip() if isinstance(data, dict) else ""
            if not new_token:
                raise DriveError("OpenList login succeeded but returned empty token")

            self._token = new_token
            if self._on_credentials_updated is not None:
                try:
                    await self._on_credentials_updated(
                        {
                            "auth_mode": self._auth_mode,
                            "username": self._username,
                            "password": self._password,
                            "token": new_token,
                        }
                    )
                except Exception:
                    logger.warning("Failed to persist refreshed OpenList token", exc_info=True)
            return new_token

    async def _ensure_token(self) -> str:
        if self._token:
            return self._token
        if self._auth_mode == "password":
            return await self._login(stale_token=None)
        return ""

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        user_agent: str | None = None,
        _retried_auth: bool = False,
    ) -> dict[str, Any]:
        token = await self._ensure_token()
        url = f"{self._base_url}{path}"
        headers = self._build_auth_headers(token=token, user_agent=user_agent)

        async def _do_once() -> dict[str, Any]:
            await self._rate_limiter.acquire()
            try:
                response = await self._client.request(
                    method,
                    url,
                    json=json_body,
                    headers=headers,
                )
            except httpx.HTTPError as exc:
                raise _OpenListTransientError(
                    f"OpenList network error on {path} ({type(exc).__name__})"
                ) from exc

            if response.status_code == 401:
                raise _OpenListAuthError("OpenList HTTP 401 unauthorized", status_code=401)
            if response.status_code == 429 or response.status_code >= 500:
                raise _OpenListTransientError(
                    f"OpenList transient HTTP {response.status_code} on {path}",
                    status_code=response.status_code,
                )
            if response.status_code != 200:
                raise DriveError(
                    f"OpenList HTTP {response.status_code} on {path}",
                    status_code=response.status_code,
                )

            try:
                payload = response.json()
            except ValueError as exc:
                raise DriveError(f"OpenList returned invalid JSON on {path}") from exc

            if not isinstance(payload, dict):
                raise DriveError(f"OpenList returned non-object JSON on {path}")

            code = payload.get("code")
            if code == 401:
                raise _OpenListAuthError(
                    str(payload.get("message") or "OpenList code 401 unauthorized"),
                    status_code=401,
                )
            if code == 429 or (isinstance(code, int) and code >= 500):
                raise _OpenListTransientError(
                    f"OpenList transient code {code}: {payload.get('message')}",
                    status_code=code,
                )
            if code != 200:
                raise DriveError(
                    f"OpenList API error on {path} (code={code}): {payload.get('message')}",
                    status_code=code if isinstance(code, int) else None,
                )
            return payload

        try:
            return await retry_with_backoff(
                _do_once,
                max_attempts=3,
                base_delay=0.4,
                max_delay=4.0,
                retry_on=(_OpenListTransientError,),
            )
        except _OpenListAuthError:
            if not _retried_auth and self._auth_mode == "password":
                logger.info("OpenList returned 401 on %s; refreshing JWT via password login", path)
                await self._login(stale_token=token)
                return await self._request_json(
                    method,
                    path,
                    json_body=json_body,
                    user_agent=user_agent,
                    _retried_auth=True,
                )
            raise

    async def test_connection(self) -> ConnectionCheckResult:
        try:
            me_payload = await self._request_json("GET", "/api/me")
            list_payload = await self._request_json(
                "POST",
                "/api/fs/list",
                json_body={"path": "/", "page": 1, "per_page": 1, "refresh": False},
            )
        except DriveError as exc:
            return ConnectionCheckResult(ok=False, message=str(exc))

        me_data = me_payload.get("data") if isinstance(me_payload.get("data"), dict) else {}
        list_data = list_payload.get("data") if isinstance(list_payload.get("data"), dict) else {}
        username = me_data.get("username") or "unknown"
        total = list_data.get("total", 0)
        return ConnectionCheckResult(
            ok=True,
            message=f"OpenList 连接成功（用户：{username}，根目录条目：{total}）",
            details={"username": username, "root_total": total},
        )

    async def list_directory(self, dir_ref: DriveDirRef) -> list[DriveEntry]:
        dir_path = normalize_drive_path(dir_ref.path)
        entries: list[DriveEntry] = []
        page = 1
        fetched = 0

        while page <= _MAX_PAGES_SAFETY:
            payload = await self._request_json(
                "POST",
                "/api/fs/list",
                json_body={
                    "path": dir_path,
                    "page": page,
                    "per_page": _DEFAULT_PER_PAGE,
                    "refresh": False,
                },
            )
            data = payload.get("data")
            if not isinstance(data, dict):
                break
            content = data.get("content") or []
            if not isinstance(content, list) or not content:
                break

            for raw in content:
                if not isinstance(raw, dict):
                    continue
                name = str(raw.get("name") or "").strip()
                if not name:
                    continue
                full_path = normalize_drive_path(f"{dir_path}/{name}")
                is_dir = bool(raw.get("is_dir", False))
                raw_size = raw.get("size")
                try:
                    size = max(0, int(raw_size)) if raw_size is not None else 0
                except (TypeError, ValueError):
                    size = 0
                modified_at = _parse_iso_datetime(raw.get("modified"))
                sign_raw = raw.get("sign")
                sign = str(sign_raw) if sign_raw else None
                raw_id = raw.get("id")
                external_id = str(raw_id) if raw_id else full_path
                entries.append(
                    DriveEntry(
                        external_id=external_id,
                        path=full_path,
                        name=name,
                        is_dir=is_dir,
                        size=size,
                        modified_at=modified_at,
                        pick_code=None,
                        sign=sign,
                    )
                )

            fetched += len(content)
            total_raw = data.get("total")
            try:
                total = int(total_raw) if total_raw is not None else fetched
            except (TypeError, ValueError):
                total = fetched

            if total > 0 and fetched >= total:
                break
            if len(content) < _DEFAULT_PER_PAGE and total <= 0:
                break
            page += 1

        return entries

    async def get_direct_url(
        self,
        file_ref: DriveFileRef,
        user_agent: str | None = None,
        *,
        prefer_internal: bool = False,
    ) -> DirectUrlResult:
        sanitized_ua = sanitize_user_agent(user_agent)
        norm_path = normalize_drive_path(file_ref.path)
        payload = await self._request_json(
            "POST",
            "/api/fs/get",
            json_body={"path": norm_path},
            user_agent=sanitized_ua,
        )
        data = payload.get("data")
        if not isinstance(data, dict):
            raise DriveError(f"OpenList /api/fs/get returned empty data for {norm_path}")

        extra_headers = _parse_extra_headers(data.get("header"))
        if extra_headers:
            logger.warning(
                "OpenList returned extra upstream headers (%s) for %s; "
                "pure 302 redirect cannot forward custom headers to player",
                list(extra_headers.keys()),
                norm_path,
            )

        raw_url = str(data.get("raw_url") or "").strip()
        if raw_url:
            resolved_url = _rewrite_base_url(
                raw_url,
                internal_base_url=self._base_url,
                public_base_url=self._public_base_url,
                prefer_internal=prefer_internal,
            )
        else:
            fallback_base = (
                self._base_url if prefer_internal else (self._public_base_url or self._base_url)
            )
            quoted_path = quote(norm_path, safe="/")
            sign = str(data.get("sign") or file_ref.sign or "").strip()
            resolved_url = f"{fallback_base}/d{quoted_path}"
            if sign:
                resolved_url = f"{resolved_url}?sign={quote(sign, safe=':=_-')}"
            resolved_url = _validate_http_url(resolved_url)

        logger.debug(
            "Resolved OpenList direct URL for %s -> %s",
            norm_path,
            redact_url(resolved_url),
        )
        return DirectUrlResult(
            url=resolved_url,
            expires_in_seconds=None,
            required_headers=extra_headers,
        )

    async def download_file(
        self,
        file_ref: DriveFileRef,
        *,
        max_bytes: int = 10 * 1024 * 1024,
    ) -> bytes:
        direct = await self.get_direct_url(file_ref, user_agent="", prefer_internal=True)
        _validate_http_url(direct.url)
        await self._rate_limiter.acquire()

        headers: dict[str, str] = {}
        if direct.required_headers and "raw" not in direct.required_headers:
            headers.update(direct.required_headers)

        chunks: list[bytes] = []
        total = 0
        try:
            async with self._client.stream(
                "GET",
                direct.url,
                headers=headers,
                follow_redirects=True,
                timeout=httpx.Timeout(self._timeout),
            ) as response:
                if response.status_code != 200:
                    raise DriveError(
                        f"OpenList download failed with HTTP {response.status_code}",
                        status_code=response.status_code,
                    )
                async for chunk in response.aiter_bytes(chunk_size=65536):
                    total += len(chunk)
                    if total > max_bytes:
                        raise DriveError(f"Downloaded file exceeds max_bytes ({max_bytes})")
                    chunks.append(chunk)
        except httpx.HTTPError as exc:
            raise DriveError(f"OpenList download network error ({type(exc).__name__})") from exc

        return b"".join(chunks)
