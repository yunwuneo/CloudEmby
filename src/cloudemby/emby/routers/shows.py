"""Emby TV shows routes: NextUp, Seasons, and Episodes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from cloudemby.core.security import CredentialCipher
from cloudemby.emby.auth import EmbyAuthContext, get_db, require_emby_auth
from cloudemby.emby.mapper import get_system_settings_map
from cloudemby.emby.routers._helpers import resolve_authorized_user_id, serialize_media_items
from cloudemby.emby.routing import CaseInsensitiveAPIRoute, EmbyQueryParams, get_emby_query
from cloudemby.services.media import MediaQueryService

router = APIRouter(route_class=CaseInsensitiveAPIRoute)


def _get_media_service(request: Request) -> MediaQueryService:
    return request.app.state.media_service


def _get_cipher(request: Request) -> CredentialCipher:
    return request.app.state.cipher


@router.get("/Shows/NextUp")
async def shows_next_up(
    query: EmbyQueryParams = Depends(get_emby_query),
    auth: EmbyAuthContext = Depends(require_emby_auth),
    session: AsyncSession = Depends(get_db),
    media_service: MediaQueryService = Depends(_get_media_service),
    cipher: CredentialCipher = Depends(_get_cipher),
) -> dict[str, Any]:
    user_id_param = query.get("userid")
    effective_user_id = (
        resolve_authorized_user_id(user_id_param, auth) if user_id_param else auth.user.id
    )
    parent_id = query.get("parentid")
    series_id = query.get("seriesid")
    limit = max(1, min(query.get_int("limit", 20) or 20, 100))

    items = await media_service.get_next_up(
        session,
        user_id=effective_user_id,
        parent_id=parent_id,
        series_id=series_id,
        limit=limit,
    )
    cfg = await get_system_settings_map(session)
    dtos = await serialize_media_items(
        session,
        media_service,
        items,
        user_id=effective_user_id,
        server_id=cfg.get("server_id", ""),
        token=auth.raw_token,
        cipher=cipher,
    )
    return {"Items": dtos, "TotalRecordCount": len(dtos), "StartIndex": 0}


@router.get("/Users/{user_id}/Sections/nextup/Items")
async def user_section_next_up(
    user_id: str,
    query: EmbyQueryParams = Depends(get_emby_query),
    auth: EmbyAuthContext = Depends(require_emby_auth),
    session: AsyncSession = Depends(get_db),
    media_service: MediaQueryService = Depends(_get_media_service),
    cipher: CredentialCipher = Depends(_get_cipher),
) -> dict[str, Any]:
    effective_user_id = resolve_authorized_user_id(user_id, auth)
    parent_id = query.get("parentid")
    limit = max(1, min(query.get_int("limit", 20) or 20, 100))
    items = await media_service.get_next_up(
        session,
        user_id=effective_user_id,
        parent_id=parent_id,
        limit=limit,
    )
    cfg = await get_system_settings_map(session)
    dtos = await serialize_media_items(
        session,
        media_service,
        items,
        user_id=effective_user_id,
        server_id=cfg.get("server_id", ""),
        token=auth.raw_token,
        cipher=cipher,
    )
    return {"Items": dtos, "TotalRecordCount": len(dtos), "StartIndex": 0}


@router.get("/Shows/{series_id}/Seasons")
async def show_seasons(
    series_id: str,
    query: EmbyQueryParams = Depends(get_emby_query),
    auth: EmbyAuthContext = Depends(require_emby_auth),
    session: AsyncSession = Depends(get_db),
    media_service: MediaQueryService = Depends(_get_media_service),
) -> dict[str, Any]:
    user_id_param = query.get("userid")
    effective_user_id = (
        resolve_authorized_user_id(user_id_param, auth) if user_id_param else auth.user.id
    )
    seasons = await media_service.get_seasons(session, series_id)
    cfg = await get_system_settings_map(session)
    dtos = await serialize_media_items(
        session,
        media_service,
        seasons,
        user_id=effective_user_id,
        server_id=cfg.get("server_id", ""),
        token=auth.raw_token,
        include_media_sources=False,
    )
    return {"Items": dtos, "TotalRecordCount": len(dtos), "StartIndex": 0}


@router.get("/Shows/{series_id}/Episodes")
async def show_episodes(
    series_id: str,
    query: EmbyQueryParams = Depends(get_emby_query),
    auth: EmbyAuthContext = Depends(require_emby_auth),
    session: AsyncSession = Depends(get_db),
    media_service: MediaQueryService = Depends(_get_media_service),
    cipher: CredentialCipher = Depends(_get_cipher),
) -> dict[str, Any]:
    user_id_param = query.get("userid")
    effective_user_id = (
        resolve_authorized_user_id(user_id_param, auth) if user_id_param else auth.user.id
    )
    season_id = query.get("seasonid")
    season_num = query.get_int("season")
    start_index = max(0, query.get_int("startindex", 0) or 0)
    limit = query.get_int("limit")

    episodes = await media_service.get_episodes(
        session,
        series_id,
        season_id=season_id,
        season_number=season_num,
    )
    total = len(episodes)
    if start_index > 0:
        episodes = episodes[start_index:]
    if limit is not None and limit > 0:
        episodes = episodes[:limit]

    cfg = await get_system_settings_map(session)
    dtos = await serialize_media_items(
        session,
        media_service,
        episodes,
        user_id=effective_user_id,
        server_id=cfg.get("server_id", ""),
        token=auth.raw_token,
        cipher=cipher,
    )
    return {"Items": dtos, "TotalRecordCount": total, "StartIndex": start_index}
