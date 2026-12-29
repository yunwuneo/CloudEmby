"""Emby PlaybackInfo, 302 direct stream redirect, and download routes."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from cloudemby.core.security import redact_url
from cloudemby.core.text import sanitize_user_agent
from cloudemby.db.base import new_uuid32
from cloudemby.emby.auth import EmbyAuthContext, get_db, require_emby_auth
from cloudemby.emby.mapper import _sorted_available_files, map_media_source
from cloudemby.emby.routers._helpers import ci_get, parse_request_payload
from cloudemby.emby.routing import CaseInsensitiveAPIRoute, EmbyQueryParams, get_emby_query
from cloudemby.providers.base import DriveError
from cloudemby.services.media import MediaQueryService
from cloudemby.services.playback import PlaybackService

logger = logging.getLogger(__name__)
router = APIRouter(route_class=CaseInsensitiveAPIRoute)

_REDIRECT_HEADERS_BASE = {
    "Cache-Control": "no-store, no-cache, must-revalidate",
    "Pragma": "no-cache",
}


def _get_media_service(request: Request) -> MediaQueryService:
    return request.app.state.media_service


def _get_playback_service(request: Request) -> PlaybackService:
    return request.app.state.playback_service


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

    sources = [map_media_source(item, mf, token=auth.raw_token) for mf in files]
    return {
        "MediaSources": sources,
        "PlaySessionId": new_uuid32(),
    }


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
