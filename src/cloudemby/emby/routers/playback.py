"""Emby PlaybackInfo, 302 direct stream redirect, proxy stream, and download routes."""

from __future__ import annotations

import asyncio
import logging
import mimetypes
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any
from urllib.parse import urljoin

import anyio
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.types import Receive, Scope, Send

from cloudemby.core.security import CredentialCipher, redact_url
from cloudemby.core.text import (
    sanitize_user_agent,
    url_has_query_param,
    validate_public_http_url,
)
from cloudemby.db.base import new_uuid32
from cloudemby.db.models.media import MediaFile
from cloudemby.emby.auth import EmbyAuthContext, get_db, require_emby_auth
from cloudemby.emby.mapper import (
    _sorted_available_files,
    map_media_source,
    resolve_required_headers_by_drive,
)
from cloudemby.emby.routers._helpers import ci_get, parse_request_payload
from cloudemby.emby.routing import CaseInsensitiveAPIRoute, EmbyQueryParams, get_emby_query
from cloudemby.providers.base import DriveError
from cloudemby.services.media import MediaQueryService
from cloudemby.services.playback import PlaybackService, ResolvedStream

logger = logging.getLogger(__name__)
router = APIRouter(route_class=CaseInsensitiveAPIRoute)

_REDIRECT_HEADERS_BASE = {
    "Cache-Control": "no-store, no-cache, must-revalidate",
    "Pragma": "no-cache",
}
_PROXY_STREAM_TIMEOUT = httpx.Timeout(connect=15.0, read=60.0, write=30.0, pool=15.0)
_PROXY_STREAM_CHUNK_SIZE = 64 * 1024
_MAX_PROXY_REDIRECTS = 5
_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
_CONTENT_RANGE_TOTAL_RE = re.compile(r"^bytes\s+\d+-\d+/(\d+)$", re.IGNORECASE)


def _get_media_service(request: Request) -> MediaQueryService:
    return request.app.state.media_service


def _get_playback_service(request: Request) -> PlaybackService:
    return request.app.state.playback_service


async def _resolve_source_required_headers(
    session: AsyncSession,
    cipher: CredentialCipher,
    files: list[MediaFile],
) -> dict[str, dict[str, str]]:
    """Return optional RequiredHttpHeaders per drive_account_id (e.g. Baidu redirect mode)."""
    return await resolve_required_headers_by_drive(session, cipher, files)


@router.get("/Items/{item_id}/PlaybackInfo")
@router.post("/Items/{item_id}/PlaybackInfo")
async def get_playback_info(
    item_id: str,
    request: Request,
    query: EmbyQueryParams = Depends(get_emby_query),
    auth: EmbyAuthContext = Depends(require_emby_auth),
    session: AsyncSession = Depends(get_db),
    media_service: MediaQueryService = Depends(_get_media_service),
) -> dict[str, Any]:
    """Return direct-play MediaSources WITHOUT pre-resolving cloud drive URLs."""
    item = await media_service.get_item_detail(session, item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found")

    body = await parse_request_payload(request) if request.method == "POST" else {}
    requested_source_id = (
        query.get("mediasourceid")
        or str(ci_get(body, "MediaSourceId", default="") or "").strip()
        or None
    )

    files = _sorted_available_files(item)
    if requested_source_id:
        matching = [mf for mf in files if mf.id == requested_source_id]
        if matching:
            others = [mf for mf in files if mf.id != requested_source_id]
            files = matching + others

    cipher: CredentialCipher = request.app.state.cipher
    headers_by_drive = await _resolve_source_required_headers(session, cipher, files)
    sources = [
        map_media_source(
            item,
            mf,
            token=auth.raw_token,
            required_headers=headers_by_drive.get(mf.drive_account_id),
        )
        for mf in files
    ]
    return {
        "MediaSources": sources,
        "PlaySessionId": new_uuid32(),
    }


def _guess_content_type(upstream_ct: str | None, container: str | None) -> str:
    if upstream_ct and upstream_ct.strip():
        return upstream_ct.strip()
    if container:
        guessed, _ = mimetypes.guess_type(f"media.{container.lstrip('.')}")
        if guessed:
            return guessed
    return "application/octet-stream"


class _UpstreamStreamingResponse(StreamingResponse):
    """StreamingResponse ensuring body iterator & upstream response close on any disconnect."""

    def __init__(
        self,
        content: Any,
        *,
        close_callback: Callable[[], Awaitable[None]],
        **kwargs: Any,
    ) -> None:
        super().__init__(content, **kwargs)
        self._close_callback = close_callback

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                try:
                    aclose_iter = getattr(self.body_iterator, "aclose", None)
                    if callable(aclose_iter):
                        await aclose_iter()
                finally:
                    await self._close_callback()


def _validate_proxy_target_url(url: str) -> str:
    cleaned = validate_public_http_url(url)
    if url_has_query_param(cleaned, "access_token"):
        raise ValueError("Target URL must not contain access_token")
    return cleaned


def _build_416_headers(resp_headers: dict[str, str]) -> dict[str, str]:
    headers_416 = {
        "Accept-Ranges": resp_headers.get("Accept-Ranges", "bytes"),
        "Cache-Control": resp_headers.get("Cache-Control", "no-store"),
    }
    if "Content-Range" in resp_headers:
        headers_416["Content-Range"] = resp_headers["Content-Range"]
    return headers_416


async def _proxy_upstream_stream(
    *,
    item_id: str,
    request: Request,
    resolved: ResolvedStream,
    playback_service: PlaybackService,
) -> Response:
    try:
        current_url = _validate_proxy_target_url(resolved.url)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Unsafe upstream media stream URL",
        ) from exc

    upstream_headers: dict[str, str] = {}
    client_range = request.headers.get("range")
    if client_range:
        upstream_headers["Range"] = client_range
    elif request.method == "HEAD":
        # Probe with 1-byte Range GET instead of HEAD (some CDN nodes return 405 on HEAD)
        upstream_headers["Range"] = "bytes=0-0"

    if resolved.required_headers:
        for k, v in resolved.required_headers.items():
            upstream_headers[k] = v
    upstream_headers["Accept-Encoding"] = "identity"

    shared_client = getattr(request.app.state, "proxy_http_client", None)
    owns_client = shared_client is None
    client = shared_client or httpx.AsyncClient(
        follow_redirects=False,
        timeout=_PROXY_STREAM_TIMEOUT,
    )
    upstream_resp: httpx.Response | None = None
    resp_closed = False
    client_closed = False

    async def _close_upstream() -> None:
        nonlocal resp_closed, client_closed
        with anyio.CancelScope(shield=True):
            try:
                if upstream_resp is not None and not resp_closed:
                    await upstream_resp.aclose()
                    resp_closed = True
            finally:
                if owns_client and not client_closed:
                    await client.aclose()
                    client_closed = True

    try:
        for hop in range(_MAX_PROXY_REDIRECTS + 1):
            upstream_req = client.build_request("GET", current_url, headers=upstream_headers)
            upstream_resp = await client.send(upstream_req, stream=True)
            resp_closed = False

            if upstream_resp.status_code in _REDIRECT_STATUS_CODES:
                location = (upstream_resp.headers.get("location") or "").strip()
                with anyio.CancelScope(shield=True):
                    await upstream_resp.aclose()
                    resp_closed = True
                    upstream_resp = None

                if hop >= _MAX_PROXY_REDIRECTS:
                    await _close_upstream()
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail="Upstream media stream exceeded maximum redirects",
                    )
                if not location:
                    await _close_upstream()
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail="Upstream media stream redirect missing Location",
                    )
                try:
                    current_url = _validate_proxy_target_url(urljoin(current_url, location))
                except ValueError as exc:
                    await _close_upstream()
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail="Upstream media stream redirected to unsafe URL",
                    ) from exc
                continue
            break
    except HTTPException:
        raise
    except httpx.HTTPError as exc:
        await _close_upstream()
        logger.warning(
            "Proxy stream upstream connection error item=%s source=%s target=%s err=%s",
            item_id,
            resolved.media_source_id,
            redact_url(current_url),
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to connect to upstream media stream",
        ) from exc
    except BaseException:
        await _close_upstream()
        raise

    assert upstream_resp is not None
    upstream_status = upstream_resp.status_code
    resp_headers: dict[str, str] = {
        "Accept-Ranges": upstream_resp.headers.get("accept-ranges") or "bytes",
        "Cache-Control": "no-store",
    }
    content_type = _guess_content_type(
        upstream_resp.headers.get("content-type"),
        resolved.container,
    )
    resp_headers["Content-Type"] = content_type
    if "content-length" in upstream_resp.headers:
        resp_headers["Content-Length"] = upstream_resp.headers["content-length"]
    if "content-range" in upstream_resp.headers:
        resp_headers["Content-Range"] = upstream_resp.headers["content-range"]

    if request.method == "HEAD":
        await _close_upstream()
        if upstream_status == 416:
            return Response(
                status_code=status.HTTP_416_RANGE_NOT_SATISFIABLE,
                headers=_build_416_headers(resp_headers),
            )
        if upstream_status >= 400:
            if upstream_status in {401, 403, 404, 410}:
                playback_service.invalidate_drive_account(resolved.drive_account_id)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Upstream media stream returned HTTP {upstream_status}",
            )
        if not client_range and upstream_status == 206:
            # Translate 1-byte probe back into a 200 HEAD response with full Content-Length
            cr = resp_headers.pop("Content-Range", "")
            match = _CONTENT_RANGE_TOTAL_RE.match(cr.strip())
            if match:
                resp_headers["Content-Length"] = match.group(1)
            elif resolved.file_size is not None and resolved.file_size > 0:
                resp_headers["Content-Length"] = str(resolved.file_size)
            else:
                resp_headers.pop("Content-Length", None)
            return Response(status_code=status.HTTP_200_OK, headers=resp_headers)
        if (
            upstream_status == 200
            and "Content-Length" not in resp_headers
            and resolved.file_size is not None
            and resolved.file_size > 0
        ):
            resp_headers["Content-Length"] = str(resolved.file_size)
        return Response(status_code=upstream_status, headers=resp_headers)

    if upstream_status == 416:
        await _close_upstream()
        return Response(
            status_code=status.HTTP_416_RANGE_NOT_SATISFIABLE,
            headers=_build_416_headers(resp_headers),
        )

    if upstream_status not in {200, 206}:
        await _close_upstream()
        if upstream_status in {401, 403, 404, 410}:
            playback_service.invalidate_drive_account(resolved.drive_account_id)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Upstream media stream returned HTTP {upstream_status}",
        )

    logger.info(
        "Emby proxy stream item=%s source=%s hit=%s status=%d target=%s",
        item_id,
        resolved.media_source_id,
        resolved.cache_hit,
        upstream_status,
        redact_url(current_url),
    )

    async def _iter_upstream_bytes() -> AsyncIterator[bytes]:
        try:
            assert upstream_resp is not None
            async for chunk in upstream_resp.aiter_bytes(chunk_size=_PROXY_STREAM_CHUNK_SIZE):
                if chunk:
                    yield chunk
        except (httpx.HTTPError, asyncio.CancelledError):
            raise
        finally:
            await _close_upstream()

    return _UpstreamStreamingResponse(
        _iter_upstream_bytes(),
        close_callback=_close_upstream,
        status_code=upstream_status,
        media_type=content_type,
        headers=resp_headers,
    )


async def _redirect_to_direct_url(
    *,
    item_id: str,
    request: Request,
    query: EmbyQueryParams,
    auth: EmbyAuthContext,
    playback_service: PlaybackService,
) -> Response:
    media_source_id = query.get("mediasourceid")
    raw_ua = request.headers.get("user-agent")
    try:
        resolved = await playback_service.resolve_direct_url(
            item_id=item_id,
            user_id=auth.user.id,
            media_source_id=media_source_id,
            user_agent=raw_ua,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found") from exc
    except DriveError as exc:
        logger.warning(
            "DriveError resolving 302 stream item=%s status=%s detail=%s",
            item_id,
            exc.status_code,
            exc,
        )
        if exc.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Drive account is unavailable",
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to resolve upstream media stream",
        ) from exc

    if resolved.proxy_stream:
        return await _proxy_upstream_stream(
            item_id=item_id,
            request=request,
            resolved=resolved,
            playback_service=playback_service,
        )

    target_url = resolved.url
    if target_url.startswith("/mock-media/"):
        fwd_proto = (request.headers.get("x-forwarded-proto") or "").split(",", 1)[0].strip()
        fwd_host = (request.headers.get("x-forwarded-host") or "").split(",", 1)[0].strip()
        if fwd_host:
            scheme = fwd_proto or request.url.scheme
            target_url = f"{scheme}://{fwd_host}{target_url}"
        elif fwd_proto:
            target_url = f"{fwd_proto}://{request.url.netloc}{target_url}"
        else:
            base = str(request.base_url).rstrip("/")
            target_url = f"{base}{target_url}"

    logger.info(
        "Emby 302 redirect item=%s source=%s hit=%s ua=%r target=%s",
        item_id,
        resolved.media_source_id,
        resolved.cache_hit,
        sanitize_user_agent(raw_ua, max_bytes=128),
        redact_url(target_url),
    )
    headers = dict(_REDIRECT_HEADERS_BASE)
    headers["Location"] = target_url
    return Response(status_code=status.HTTP_302_FOUND, headers=headers)


@router.api_route("/Videos/{item_id}/stream", methods=["GET", "HEAD"])
@router.api_route("/Videos/{item_id}/stream.{container}", methods=["GET", "HEAD"])
@router.api_route("/Videos/{item_id}/original.{container}", methods=["GET", "HEAD"])
@router.api_route("/Items/{item_id}/Download", methods=["GET", "HEAD"])
async def stream_or_download_video(
    item_id: str,
    request: Request,
    query: EmbyQueryParams = Depends(get_emby_query),
    auth: EmbyAuthContext = Depends(require_emby_auth),
    playback_service: PlaybackService = Depends(_get_playback_service),
) -> Response:
    return await _redirect_to_direct_url(
        item_id=item_id,
        request=request,
        query=query,
        auth=auth,
        playback_service=playback_service,
    )
