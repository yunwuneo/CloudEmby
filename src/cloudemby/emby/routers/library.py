"""Emby library views, item queries, Latest, Resume, item detail, and search hints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from cloudemby.core.security import CredentialCipher
from cloudemby.db.models.library import Library
from cloudemby.db.models.media import MediaItem
from cloudemby.emby.auth import EmbyAuthContext, get_db, require_emby_auth
from cloudemby.emby.mapper import get_system_settings_map, map_library_view_dto
from cloudemby.emby.routers._helpers import resolve_authorized_user_id, serialize_media_items
from cloudemby.emby.routing import CaseInsensitiveAPIRoute, EmbyQueryParams, get_emby_query
from cloudemby.services.media import MediaQueryService

router = APIRouter(route_class=CaseInsensitiveAPIRoute)

_ITEM_TYPE_CANONICAL: dict[str, str] = {
    "movie": "Movie",
    "series": "Series",
    "season": "Season",
    "episode": "Episode",
}


def _get_media_service(request: Request) -> MediaQueryService:
    return request.app.state.media_service


def _get_cipher(request: Request) -> CredentialCipher:
    return request.app.state.cipher


def _parse_item_types(raw_list: list[str]) -> list[str] | None:
    if not raw_list:
        return None
    mapped: list[str] = []
    for raw in raw_list:
        canonical = _ITEM_TYPE_CANONICAL.get(raw.lower())
        if canonical and canonical not in mapped:
            mapped.append(canonical)
    # If client explicitly asked for unsupported types (e.g., Audio, Photo, BoxSet),
    # return sentinel list so query yields 0 results rather than Movies/Series.
    return mapped if mapped else ["__unsupported__"]


def _parse_filters(query: EmbyQueryParams) -> tuple[bool | None, bool | None, bool]:
    is_played = query.get_bool("isplayed")
    is_favorite = query.get_bool("isfavorite")
    is_resumable = False
    for flt in query.get_list("filters"):
        lowered = flt.lower()
        if lowered == "isplayed":
            is_played = True
        elif lowered == "isunplayed":
            is_played = False
        elif lowered == "isfavorite":
            is_favorite = True
        elif lowered == "isresumable":
            is_resumable = True
    return is_played, is_favorite, is_resumable


@router.get("/Users/{user_id}/Views")
async def get_user_views(
    user_id: str,
    auth: EmbyAuthContext = Depends(require_emby_auth),
    session: AsyncSession = Depends(get_db),
    media_service: MediaQueryService = Depends(_get_media_service),
) -> dict[str, Any]:
    resolve_authorized_user_id(user_id, auth)
    cfg = await get_system_settings_map(session)
    server_id = cfg.get("server_id", "")
    libs = await media_service.get_libraries(session)

    counts_rows = (
        await session.execute(
            select(MediaItem.library_id, func.count(MediaItem.id))
            .where(
                MediaItem.item_type.in_(("Movie", "Series")),
                MediaItem.is_available.is_(True),
            )
            .group_by(MediaItem.library_id)
        )
    ).all()
    counts_by_lib = {lib_id: int(cnt or 0) for lib_id, cnt in counts_rows}

    dtos = [
        map_library_view_dto(lib, server_id, child_count=counts_by_lib.get(lib.id, 0))
        for lib in libs
    ]
    return {"Items": dtos, "TotalRecordCount": len(dtos), "StartIndex": 0}


async def _handle_items_query(
    *,
    effective_user_id: str,
    query: EmbyQueryParams,
    auth: EmbyAuthContext,
    session: AsyncSession,
    media_service: MediaQueryService,
    cipher: CredentialCipher,
) -> dict[str, Any]:
    cfg = await get_system_settings_map(session)
    server_id = cfg.get("server_id", "")

    parent_id = query.get("parentid")
    include_types = _parse_item_types(query.get_list("includeitemtypes"))
    ids = query.get_list("ids") or None
    any_provider_id_equals = query.get_list("anyprovideridequals") or None
    recursive = query.get_bool("recursive", True)
    if recursive is None:
        recursive = True
    search_term = query.get("searchterm")
    sort_by = query.get("sortby", "SortName") or "SortName"
    raw_sort_order = query.get("sortorder")
    if raw_sort_order:
        sort_order = raw_sort_order
    elif sort_by.split(",", 1)[0].strip().lower() == "dateplayed":
        sort_order = "Descending"
    else:
        sort_order = "Ascending"
    start_index = max(0, query.get_int("startindex", 0) or 0)
    limit = query.get_int("limit")
    if limit is not None:
        limit = max(0, min(limit, 500))

    is_played, is_favorite, is_resumable = _parse_filters(query)

    if is_resumable:
        res_items, total = await media_service.query_resume(
            session,
            user_id=effective_user_id,
            parent_id=parent_id,
            include_item_types=include_types,
            start_index=start_index,
            limit=20 if limit is None else limit,
        )
        dtos = await serialize_media_items(
            session,
            media_service,
            res_items,
            user_id=effective_user_id,
            server_id=server_id,
            token=auth.raw_token,
            cipher=cipher,
        )
        return {"Items": dtos, "TotalRecordCount": total, "StartIndex": start_index}

    items, total = await media_service.query_items(
        session,
        user_id=effective_user_id,
        parent_id=parent_id,
        include_item_types=include_types,
        ids=ids,
        any_provider_id_equals=any_provider_id_equals,
        recursive=recursive,
        search_term=search_term,
        is_played=is_played,
        is_favorite=is_favorite,
        sort_by=sort_by,
        sort_order=sort_order,
        start_index=start_index,
        limit=limit,
    )
    dtos = await serialize_media_items(
        session,
        media_service,
        items,
        user_id=effective_user_id,
        server_id=server_id,
        token=auth.raw_token,
        cipher=cipher,
    )
    return {"Items": dtos, "TotalRecordCount": total, "StartIndex": start_index}


@router.get("/Users/{user_id}/Items/Latest")
async def get_latest_items(
    user_id: str,
    query: EmbyQueryParams = Depends(get_emby_query),
    auth: EmbyAuthContext = Depends(require_emby_auth),
    session: AsyncSession = Depends(get_db),
    media_service: MediaQueryService = Depends(_get_media_service),
    cipher: CredentialCipher = Depends(_get_cipher),
) -> list[dict[str, Any]]:
    """Per Emby specification, `/Items/Latest` returns a bare JSON array."""
    effective_user_id = resolve_authorized_user_id(user_id, auth)
    cfg = await get_system_settings_map(session)
    server_id = cfg.get("server_id", "")

    parent_id = query.get("parentid")
    limit = max(1, min(query.get_int("limit", 16) or 16, 100))
    group_items = query.get_bool("groupitems", True)
    if group_items is None:
        group_items = True
    is_played = query.get_bool("isplayed")
    include_types = _parse_item_types(query.get_list("includeitemtypes"))

    if include_types or is_played is not None:
        items, _ = await media_service.query_items(
            session,
            user_id=effective_user_id,
            parent_id=parent_id,
            include_item_types=include_types or (
                ["Movie", "Series"] if group_items else ["Movie", "Episode"]
            ),
            recursive=True,
            is_played=is_played,
            sort_by="DateCreated",
            sort_order="Descending",
            limit=limit,
        )
    else:
        items = await media_service.get_latest(
            session,
            parent_id=parent_id,
            group_items=group_items,
            limit=limit,
        )

    return await serialize_media_items(
        session,
        media_service,
        items,
        user_id=effective_user_id,
        server_id=server_id,
        token=auth.raw_token,
        cipher=cipher,
    )


@router.get("/Users/{user_id}/Items/Resume")
async def get_resume_items(
    user_id: str,
    query: EmbyQueryParams = Depends(get_emby_query),
    auth: EmbyAuthContext = Depends(require_emby_auth),
    session: AsyncSession = Depends(get_db),
    media_service: MediaQueryService = Depends(_get_media_service),
    cipher: CredentialCipher = Depends(_get_cipher),
) -> dict[str, Any]:
    effective_user_id = resolve_authorized_user_id(user_id, auth)
    cfg = await get_system_settings_map(session)
    server_id = cfg.get("server_id", "")

    parent_id = query.get("parentid")
    limit = max(1, min(query.get_int("limit", 12) or 12, 100))
    items = await media_service.get_resume(
        session,
        user_id=effective_user_id,
        parent_id=parent_id,
        limit=limit,
    )
    dtos = await serialize_media_items(
        session,
        media_service,
        items,
        user_id=effective_user_id,
        server_id=server_id,
        token=auth.raw_token,
        cipher=cipher,
    )
    return {"Items": dtos, "TotalRecordCount": len(dtos), "StartIndex": 0}


@router.get("/Users/{user_id}/Items/{item_id}")
async def get_item_detail(
    user_id: str,
    item_id: str,
    auth: EmbyAuthContext = Depends(require_emby_auth),
    session: AsyncSession = Depends(get_db),
    media_service: MediaQueryService = Depends(_get_media_service),
    cipher: CredentialCipher = Depends(_get_cipher),
) -> dict[str, Any]:
    effective_user_id = resolve_authorized_user_id(user_id, auth)
    cfg = await get_system_settings_map(session)
    server_id = cfg.get("server_id", "")

    item = await media_service.get_item_detail(session, item_id)
    if item is not None:
        dtos = await serialize_media_items(
            session,
            media_service,
            [item],
            user_id=effective_user_id,
            server_id=server_id,
            token=auth.raw_token,
            cipher=cipher,
        )
        return dtos[0]

    # Clients like Infuse/Rex occasionally fetch a CollectionFolder by Library ID
    lib = await session.get(Library, item_id)
    if lib is not None:
        return map_library_view_dto(lib, server_id)

    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found")


@router.get("/Users/{user_id}/Items")
async def get_user_items(
    user_id: str,
    query: EmbyQueryParams = Depends(get_emby_query),
    auth: EmbyAuthContext = Depends(require_emby_auth),
    session: AsyncSession = Depends(get_db),
    media_service: MediaQueryService = Depends(_get_media_service),
    cipher: CredentialCipher = Depends(_get_cipher),
) -> dict[str, Any]:
    effective_user_id = resolve_authorized_user_id(user_id, auth)
    return await _handle_items_query(
        effective_user_id=effective_user_id,
        query=query,
        auth=auth,
        session=session,
        media_service=media_service,
        cipher=cipher,
    )


@router.get("/Items")
async def get_items(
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
    return await _handle_items_query(
        effective_user_id=effective_user_id,
        query=query,
        auth=auth,
        session=session,
        media_service=media_service,
        cipher=cipher,
    )


@router.get("/Search/Hints")
async def search_hints(
    query: EmbyQueryParams = Depends(get_emby_query),
    auth: EmbyAuthContext = Depends(require_emby_auth),
    session: AsyncSession = Depends(get_db),
    media_service: MediaQueryService = Depends(_get_media_service),
) -> dict[str, Any]:
    search_term = query.get("searchterm")
    if not search_term:
        return {"SearchHints": [], "TotalRecordCount": 0}
    limit = max(1, min(query.get_int("limit", 20) or 20, 100))
    include_types = _parse_item_types(query.get_list("includeitemtypes"))
    items, total = await media_service.query_items(
        session,
        user_id=auth.user.id,
        include_item_types=include_types,
        recursive=True,
        search_term=search_term,
        limit=limit,
    )
    series_ids = {item.series_id for item in items if item.series_id}
    series_titles: dict[str, str] = {}
    if series_ids:
        rows = (
            await session.execute(
                select(MediaItem.id, MediaItem.title).where(MediaItem.id.in_(series_ids))
            )
        ).all()
        series_titles = {row.id: row.title for row in rows}

    hints: list[dict[str, Any]] = []
    for item in items:
        hint: dict[str, Any] = {
            "ItemId": item.id,
            "Id": item.id,
            "Name": item.title,
            "Type": item.item_type,
            "PrimaryImageTag": item.image_tag or item.id[:12],
        }
        if item.item_type in {"Movie", "Episode"}:
            hint["MediaType"] = "Video"
        if item.year is not None:
            hint["ProductionYear"] = item.year
        if item.runtime_ticks is not None:
            hint["RunTimeTicks"] = int(item.runtime_ticks)
        if item.series_id and item.series_id in series_titles:
            hint["Series"] = series_titles[item.series_id]
        if item.season_number is not None:
            hint["ParentIndexNumber"] = item.season_number
        if item.episode_number is not None:
            hint["IndexNumber"] = item.episode_number
        hints.append(hint)
    return {"SearchHints": hints, "TotalRecordCount": total}
