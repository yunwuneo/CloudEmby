"""Shared enrichment and parameter helpers for Emby routers."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from fastapi import HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from cloudemby.core.security import CredentialCipher
from cloudemby.db.models.media import MediaFile, MediaItem
from cloudemby.emby.auth import EmbyAuthContext
from cloudemby.emby.mapper import map_base_item_dto, resolve_required_headers_by_drive
from cloudemby.services.media import MediaQueryService


def resolve_authorized_user_id(user_id: str, auth: EmbyAuthContext) -> str:
    """Resolve `user_id` (supporting `Me`) and enforce per-user access isolation."""
    if user_id.lower() == "me" or user_id.lower() == auth.user.id.lower():
        return auth.user.id
    if auth.user.is_admin:
        return user_id
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Access to another user's data is forbidden",
    )


async def parse_request_payload(request: Request) -> dict[str, Any]:
    """Parse JSON or form-encoded body into a dict with original keys preserved."""
    raw = await request.body()
    if not raw or not raw.strip():
        return {}
    content_type = (request.headers.get("content-type") or "").lower()
    if "application/x-www-form-urlencoded" in content_type or "multipart/form-data" in content_type:
        form = await request.form()
        return {str(k): str(v) for k, v in form.items()}
    try:
        parsed = await request.json()
    except ValueError:
        # Some Emby clients omit Content-Type on form bodies; try urlencoded fallback
        try:
            form = await request.form()
            return {str(k): str(v) for k, v in form.items()}
        except Exception:
            return {}
    return parsed if isinstance(parsed, dict) else {}


def ci_get(data: dict[str, Any], *names: str, default: Any = None) -> Any:
    """Case-insensitive lookup across candidate keys in a parsed payload dict."""
    if not data:
        return default
    lowered = {str(k).lower(): v for k, v in data.items()}
    for name in names:
        key = name.lower()
        if key in lowered and lowered[key] is not None:
            return lowered[key]
    return default


async def serialize_media_items(
    session: AsyncSession,
    media_service: MediaQueryService,
    items: list[MediaItem],
    *,
    user_id: str,
    server_id: str,
    token: str | None,
    include_media_sources: bool = True,
    cipher: CredentialCipher | None = None,
) -> list[dict[str, Any]]:
    """Batch-enrich MediaItems with play states, parent names, and unplayed counts."""
    if not items:
        return []

    item_ids = [item.id for item in items]
    state_map = await media_service.get_play_state_map(session, user_id, item_ids)

    series_ids = {
        item.series_id
        for item in items
        if item.series_id and item.item_type in {"Season", "Episode"}
    }
    own_series_ids = [item.id for item in items if item.item_type == "Series"]
    own_season_ids = [item.id for item in items if item.item_type == "Season"]
    season_parent_ids = {
        item.parent_id for item in items if item.parent_id and item.item_type == "Episode"
    }

    series_map: dict[str, MediaItem] = {}
    if series_ids:
        rows = (
            await session.scalars(select(MediaItem).where(MediaItem.id.in_(series_ids)))
        ).all()
        series_map = {row.id: row for row in rows}

    season_map: dict[str, MediaItem] = {}
    if season_parent_ids:
        rows = (
            await session.scalars(select(MediaItem).where(MediaItem.id.in_(season_parent_ids)))
        ).all()
        season_map = {row.id: row for row in rows}

    series_progress = (
        await media_service.get_series_progress_map(session, user_id, own_series_ids)
        if own_series_ids
        else {}
    )
    season_progress = (
        await media_service.get_season_progress_map(session, user_id, own_season_ids)
        if own_season_ids
        else {}
    )

    series_child_counts: dict[str, int] = defaultdict(int)
    if own_series_ids:
        counts = (
            await session.execute(
                select(MediaItem.series_id, func.count(MediaItem.id))
                .where(
                    MediaItem.series_id.in_(own_series_ids),
                    MediaItem.item_type == "Season",
                    MediaItem.is_available.is_(True),
                )
                .group_by(MediaItem.series_id)
            )
        ).all()
        for s_id, cnt in counts:
            if s_id:
                series_child_counts[s_id] = int(cnt or 0)

    required_headers_by_drive: dict[str, dict[str, str]] = {}
    if include_media_sources and cipher is not None:
        all_files: list[MediaFile] = []
        for item in items:
            if item.item_type in {"Movie", "Episode"}:
                all_files.extend(mf for mf in item.files if mf.is_available)
        if all_files:
            required_headers_by_drive = await resolve_required_headers_by_drive(
                session, cipher, all_files
            )

    results: list[dict[str, Any]] = []
    for item in items:
        unplayed: int | None = None
        child_count: int | None = None
        played_override: bool | None = None

        if item.item_type == "Series":
            prog = series_progress.get(item.id)
            if prog is not None:
                unplayed = prog.unplayed_count
                played_override = prog.played if prog.total_episodes > 0 else None
            child_count = series_child_counts.get(item.id, 0)
        elif item.item_type == "Season":
            prog = season_progress.get(item.id)
            if prog is not None:
                unplayed = prog.unplayed_count
                child_count = prog.total_episodes
                played_override = prog.played if prog.total_episodes > 0 else None

        results.append(
            map_base_item_dto(
                item,
                server_id=server_id,
                play_state=state_map.get(item.id),
                token=token,
                include_media_sources=include_media_sources,
                series_map=series_map,
                season_map=season_map,
                unplayed_item_count=unplayed,
                child_count=child_count,
                played_override=played_override,
                required_headers_by_drive=required_headers_by_drive,
            )
        )
    return results
