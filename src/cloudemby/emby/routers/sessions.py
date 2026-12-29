"""Emby playback session progress reporting, played state, and favorites routes."""

from __future__ import annotations

import contextlib
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from cloudemby.emby.auth import EmbyAuthContext, get_db, require_emby_auth
from cloudemby.emby.mapper import map_user_data
from cloudemby.emby.routers._helpers import (
    ci_get,
    parse_request_payload,
    resolve_authorized_user_id,
)
from cloudemby.emby.routing import CaseInsensitiveAPIRoute, EmbyQueryParams, get_emby_query
from cloudemby.services.media import MediaQueryService

router = APIRouter(route_class=CaseInsensitiveAPIRoute)


def _get_media_service(request: Request) -> MediaQueryService:
    return request.app.state.media_service


def _coerce_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


@router.post("/Sessions/Playing")
async def session_playing_start(
    request: Request,
    query: EmbyQueryParams = Depends(get_emby_query),
    auth: EmbyAuthContext = Depends(require_emby_auth),
    session: AsyncSession = Depends(get_db),
    media_service: MediaQueryService = Depends(_get_media_service),
) -> Response:
    body = await parse_request_payload(request)
    item_id = str(ci_get(body, "ItemId", default=query.get("itemid") or "")).strip()
    if not item_id:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    media_source_id = (
        str(ci_get(body, "MediaSourceId", default=query.get("mediasourceid") or "")).strip() or None
    )
    position_ticks = _coerce_int(
        ci_get(body, "PositionTicks", default=query.get_int("positionticks"))
    )

    with contextlib.suppress(LookupError):
        await media_service.record_playback_start(
            session,
            user_id=auth.user.id,
            item_id=item_id,
            media_source_id=media_source_id,
            position_ticks=position_ticks,
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/Sessions/Playing/Progress")
async def session_playing_progress(
    request: Request,
    query: EmbyQueryParams = Depends(get_emby_query),
    auth: EmbyAuthContext = Depends(require_emby_auth),
    session: AsyncSession = Depends(get_db),
    media_service: MediaQueryService = Depends(_get_media_service),
) -> Response:
    body = await parse_request_payload(request)
    item_id = str(ci_get(body, "ItemId", default=query.get("itemid") or "")).strip()
    if not item_id:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    media_source_id = (
        str(ci_get(body, "MediaSourceId", default=query.get("mediasourceid") or "")).strip() or None
    )
    position_ticks = (
        _coerce_int(ci_get(body, "PositionTicks", default=query.get_int("positionticks"))) or 0
    )

    with contextlib.suppress(LookupError):
        await media_service.record_playback_progress(
            session,
            user_id=auth.user.id,
            item_id=item_id,
            position_ticks=position_ticks,
            media_source_id=media_source_id,
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/Sessions/Playing/Stopped")
async def session_playing_stopped(
    request: Request,
    query: EmbyQueryParams = Depends(get_emby_query),
    auth: EmbyAuthContext = Depends(require_emby_auth),
    session: AsyncSession = Depends(get_db),
    media_service: MediaQueryService = Depends(_get_media_service),
) -> Response:
    body = await parse_request_payload(request)
    item_id = str(ci_get(body, "ItemId", default=query.get("itemid") or "")).strip()
    if not item_id:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    media_source_id = (
        str(ci_get(body, "MediaSourceId", default=query.get("mediasourceid") or "")).strip() or None
    )
    position_ticks = _coerce_int(
        ci_get(body, "PositionTicks", default=query.get_int("positionticks"))
    )

    with contextlib.suppress(LookupError):
        await media_service.record_playback_stopped(
            session,
            user_id=auth.user.id,
            item_id=item_id,
            position_ticks=position_ticks,
            media_source_id=media_source_id,
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/Users/{user_id}/PlayedItems/{item_id}")
async def mark_item_played(
    user_id: str,
    item_id: str,
    auth: EmbyAuthContext = Depends(require_emby_auth),
    session: AsyncSession = Depends(get_db),
    media_service: MediaQueryService = Depends(_get_media_service),
) -> dict[str, Any]:
    effective_user_id = resolve_authorized_user_id(user_id, auth)
    try:
        state = await media_service.set_played(
            session,
            user_id=effective_user_id,
            item_id=item_id,
            played=True,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    item = await media_service.get_item_detail(session, item_id, include_unavailable=True)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found")
    return map_user_data(state, item)


@router.delete("/Users/{user_id}/PlayedItems/{item_id}")
async def mark_item_unplayed(
    user_id: str,
    item_id: str,
    auth: EmbyAuthContext = Depends(require_emby_auth),
    session: AsyncSession = Depends(get_db),
    media_service: MediaQueryService = Depends(_get_media_service),
) -> dict[str, Any]:
    effective_user_id = resolve_authorized_user_id(user_id, auth)
    try:
        state = await media_service.set_played(
            session,
            user_id=effective_user_id,
            item_id=item_id,
            played=False,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    item = await media_service.get_item_detail(session, item_id, include_unavailable=True)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found")
    return map_user_data(state, item)


@router.post("/Users/{user_id}/FavoriteItems/{item_id}")
async def mark_item_favorite(
    user_id: str,
    item_id: str,
    auth: EmbyAuthContext = Depends(require_emby_auth),
    session: AsyncSession = Depends(get_db),
    media_service: MediaQueryService = Depends(_get_media_service),
) -> dict[str, Any]:
    effective_user_id = resolve_authorized_user_id(user_id, auth)
    try:
        state = await media_service.set_favorite(
            session,
            user_id=effective_user_id,
            item_id=item_id,
            is_favorite=True,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    item = await media_service.get_item_detail(session, item_id, include_unavailable=True)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found")
    return map_user_data(state, item)


@router.delete("/Users/{user_id}/FavoriteItems/{item_id}")
async def unmark_item_favorite(
    user_id: str,
    item_id: str,
    auth: EmbyAuthContext = Depends(require_emby_auth),
    session: AsyncSession = Depends(get_db),
    media_service: MediaQueryService = Depends(_get_media_service),
) -> dict[str, Any]:
    effective_user_id = resolve_authorized_user_id(user_id, auth)
    try:
        state = await media_service.set_favorite(
            session,
            user_id=effective_user_id,
            item_id=item_id,
            is_favorite=False,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    item = await media_service.get_item_detail(session, item_id, include_unavailable=True)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found")
    return map_user_data(state, item)
