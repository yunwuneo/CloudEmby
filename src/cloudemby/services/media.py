"""Emby media query, per-user progress rollups, NextUp, and playback state service."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.sql.elements import ColumnElement

from cloudemby.core.text import escape_like_pattern
from cloudemby.db.base import utcnow
from cloudemby.db.models.library import Library
from cloudemby.db.models.media import MediaFile, MediaItem
from cloudemby.db.models.play_state import UserPlayState

_TRUSTED_RUNTIME_SOURCES = frozenset({"mock", "tmdb", "nfo", "probe"})
_COMPLETION_RATIO = 0.9


@dataclass(slots=True, frozen=True)
class SeriesProgressSummary:
    """Per-user rollup for a Series or Season."""

    total_episodes: int
    played_episodes: int
    unplayed_count: int
    played: bool


def _should_auto_mark_played(item: MediaItem, position_ticks: int) -> bool:
    return (
        item.runtime_source in _TRUSTED_RUNTIME_SOURCES
        and item.runtime_ticks is not None
        and item.runtime_ticks > 0
        and position_ticks >= 0
        and (position_ticks / item.runtime_ticks) >= _COMPLETION_RATIO
    )


class MediaQueryService:
    """Domain queries and playback state mutations for Emby protocol routers."""

    async def get_libraries(self, session: AsyncSession) -> list[Library]:
        return list(
            (
                await session.scalars(
                    select(Library).order_by(Library.sort_order.asc(), Library.name.asc())
                )
            ).all()
        )

    async def get_item_detail(
        self,
        session: AsyncSession,
        item_id: str,
        *,
        include_unavailable: bool = False,
    ) -> MediaItem | None:
        stmt = (
            select(MediaItem)
            .where(MediaItem.id == item_id)
            .options(selectinload(MediaItem.files).selectinload(MediaFile.subtitles))
        )
        if not include_unavailable:
            stmt = stmt.where(MediaItem.is_available.is_(True))
        return await session.scalar(stmt)

    async def query_items(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        parent_id: str | None = None,
        include_item_types: list[str] | None = None,
        ids: list[str] | None = None,
        any_provider_id_equals: list[str] | None = None,
        recursive: bool = True,
        search_term: str | None = None,
        is_played: bool | None = None,
        is_favorite: bool | None = None,
        sort_by: str = "SortName",
        sort_order: str = "Ascending",
        start_index: int = 0,
        limit: int | None = 50,
    ) -> tuple[list[MediaItem], int]:
        stmt = select(MediaItem).where(MediaItem.is_available.is_(True))

        if ids is not None:
            cleaned_ids = [item_id.strip() for item_id in ids if item_id and item_id.strip()]
            if not cleaned_ids:
                return [], 0
            stmt = stmt.where(MediaItem.id.in_(cleaned_ids))

        if any_provider_id_equals is not None:
            provider_clauses: list[ColumnElement[bool]] = []
            for raw_pair in any_provider_id_equals:
                prov_name, sep, prov_val = raw_pair.strip().partition(".")
                if not sep:
                    continue
                key = prov_name.strip().lower()
                val = prov_val.strip()
                if not val:
                    continue
                if key == "tmdb":
                    try:
                        tmdb_int = int(val)
                    except ValueError:
                        continue
                    provider_clauses.append(MediaItem.tmdb_id == tmdb_int)
                elif key == "imdb":
                    provider_clauses.append(func.lower(MediaItem.imdb_id) == val.lower())
            if not provider_clauses:
                return [], 0
            stmt = stmt.where(or_(*provider_clauses))

        if parent_id:
            if recursive:
                # parent_id may be a Library id, Series id, or Season id
                lib = await session.get(Library, parent_id)
                if lib is not None:
                    stmt = stmt.where(MediaItem.library_id == parent_id)
                else:
                    stmt = stmt.where(
                        (MediaItem.parent_id == parent_id) | (MediaItem.series_id == parent_id)
                    )
            else:
                lib = await session.get(Library, parent_id)
                if lib is not None:
                    stmt = stmt.where(
                        MediaItem.library_id == parent_id,
                        MediaItem.item_type.in_(("Movie", "Series")),
                    )
                else:
                    stmt = stmt.where(MediaItem.parent_id == parent_id)
        elif (
            not include_item_types
            and not search_term
            and ids is None
            and any_provider_id_equals is None
        ):
            stmt = stmt.where(MediaItem.item_type.in_(("Movie", "Series")))

        if include_item_types:
            stmt = stmt.where(MediaItem.item_type.in_(include_item_types))

        if search_term:
            escaped = escape_like_pattern(search_term.strip())
            pattern = f"%{escaped}%"
            stmt = stmt.where(
                MediaItem.title.ilike(pattern, escape="\\")
                | MediaItem.original_title.ilike(pattern, escape="\\")
            )

        joined_play_state = False
        if is_played is not None or is_favorite is not None:
            stmt = stmt.outerjoin(
                UserPlayState,
                (UserPlayState.media_item_id == MediaItem.id)
                & (UserPlayState.user_id == user_id),
            )
            joined_play_state = True
            if is_played is True:
                stmt = stmt.where(UserPlayState.played.is_(True))
            elif is_played is False:
                stmt = stmt.where(
                    UserPlayState.played.is_(False) | UserPlayState.id.is_(None)
                )
            if is_favorite is True:
                stmt = stmt.where(UserPlayState.is_favorite.is_(True))
            elif is_favorite is False:
                stmt = stmt.where(
                    UserPlayState.is_favorite.is_(False) | UserPlayState.id.is_(None)
                )

        count_stmt = select(func.count()).select_from(stmt.subquery())
        total = int(await session.scalar(count_stmt) or 0)

        primary_sort = sort_by.split(",", 1)[0].strip().lower()
        desc = sort_order.strip().lower() == "descending"
        if primary_sort in {"datecreated", "dateadded", "datelastcontentadded"}:
            order_col: Any = MediaItem.date_added
        elif primary_sort == "dateplayed":
            if not joined_play_state:
                stmt = stmt.outerjoin(
                    UserPlayState,
                    (UserPlayState.media_item_id == MediaItem.id)
                    & (UserPlayState.user_id == user_id),
                )
            order_col = UserPlayState.last_played_at
        elif primary_sort in {"premieredate", "productionyear", "year"}:
            order_col = MediaItem.year
        elif primary_sort in {"communityrating"}:
            order_col = MediaItem.community_rating
        elif primary_sort in {"indexnumber"}:
            order_col = MediaItem.episode_number
        else:
            order_col = MediaItem.sort_title

        if limit == 0:
            return [], total
        stmt = stmt.order_by(
            order_col.desc().nulls_last() if desc else order_col.asc().nulls_last(),
            MediaItem.id.asc(),
        )
        if start_index > 0:
            stmt = stmt.offset(start_index)
        if limit is not None and limit > 0:
            stmt = stmt.limit(limit)

        stmt = stmt.options(selectinload(MediaItem.files).selectinload(MediaFile.subtitles))
        items = list((await session.scalars(stmt)).all())
        return items, total

    async def get_latest(
        self,
        session: AsyncSession,
        *,
        parent_id: str | None = None,
        group_items: bool = True,
        limit: int = 16,
    ) -> list[MediaItem]:
        stmt = select(MediaItem).where(MediaItem.is_available.is_(True))
        if parent_id:
            stmt = stmt.where(MediaItem.library_id == parent_id)

        if group_items:
            stmt = stmt.where(MediaItem.item_type.in_(("Movie", "Series")))
        else:
            stmt = stmt.where(MediaItem.item_type.in_(("Movie", "Episode")))

        stmt = (
            stmt.order_by(MediaItem.date_added.desc(), MediaItem.id.asc())
            .limit(max(1, limit))
            .options(selectinload(MediaItem.files).selectinload(MediaFile.subtitles))
        )
        return list((await session.scalars(stmt)).all())

    async def get_resume(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        parent_id: str | None = None,
        include_item_types: list[str] | None = None,
        start_index: int = 0,
        limit: int | None = 12,
    ) -> list[MediaItem]:
        items, _ = await self.query_resume(
            session,
            user_id=user_id,
            parent_id=parent_id,
            include_item_types=include_item_types,
            start_index=start_index,
            limit=limit,
        )
        return items

    async def query_resume(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        parent_id: str | None = None,
        include_item_types: list[str] | None = None,
        start_index: int = 0,
        limit: int | None = 12,
    ) -> tuple[list[MediaItem], int]:
        stmt = (
            select(MediaItem)
            .join(
                UserPlayState,
                (UserPlayState.media_item_id == MediaItem.id)
                & (UserPlayState.user_id == user_id),
            )
            .where(
                MediaItem.is_available.is_(True),
                MediaItem.item_type.in_(("Movie", "Episode")),
                UserPlayState.played.is_(False),
                UserPlayState.position_ticks > 0,
            )
        )
        if include_item_types:
            stmt = stmt.where(MediaItem.item_type.in_(include_item_types))
        if parent_id:
            stmt = stmt.where(MediaItem.library_id == parent_id)

        count_stmt = select(func.count()).select_from(stmt.subquery())
        total = int(await session.scalar(count_stmt) or 0)
        if limit == 0:
            return [], total

        stmt = stmt.order_by(
            UserPlayState.last_played_at.desc().nulls_last(),
            UserPlayState.updated_at.desc(),
        )
        if start_index > 0:
            stmt = stmt.offset(start_index)
        if limit is not None and limit > 0:
            stmt = stmt.limit(limit)
        stmt = stmt.options(selectinload(MediaItem.files).selectinload(MediaFile.subtitles))
        return list((await session.scalars(stmt)).all()), total

    async def get_seasons(self, session: AsyncSession, series_id: str) -> list[MediaItem]:
        return list(
            (
                await session.scalars(
                    select(MediaItem)
                    .where(
                        MediaItem.series_id == series_id,
                        MediaItem.item_type == "Season",
                        MediaItem.is_available.is_(True),
                    )
                    .order_by(MediaItem.season_number.asc(), MediaItem.id.asc())
                )
            ).all()
        )

    async def get_episodes(
        self,
        session: AsyncSession,
        series_id: str,
        *,
        season_id: str | None = None,
        season_number: int | None = None,
    ) -> list[MediaItem]:
        stmt = (
            select(MediaItem)
            .where(
                MediaItem.series_id == series_id,
                MediaItem.item_type == "Episode",
                MediaItem.is_available.is_(True),
            )
            .options(selectinload(MediaItem.files).selectinload(MediaFile.subtitles))
        )
        if season_id:
            stmt = stmt.where(MediaItem.parent_id == season_id)
        if season_number is not None:
            stmt = stmt.where(MediaItem.season_number == season_number)
        stmt = stmt.order_by(
            MediaItem.season_number.asc(),
            MediaItem.episode_number.asc(),
            MediaItem.id.asc(),
        )
        return list((await session.scalars(stmt)).all())

    async def get_next_up(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        parent_id: str | None = None,
        series_id: str | None = None,
        limit: int = 20,
    ) -> list[MediaItem]:
        """Compute per-user NextUp episodes across watched/in-progress series."""
        ep_stmt = (
            select(MediaItem)
            .where(
                MediaItem.item_type == "Episode",
                MediaItem.is_available.is_(True),
                MediaItem.series_id.is_not(None),
                MediaItem.season_number > 0,
            )
            .options(selectinload(MediaItem.files).selectinload(MediaFile.subtitles))
            .order_by(
                MediaItem.series_id.asc(),
                MediaItem.season_number.asc(),
                MediaItem.episode_number.asc(),
            )
        )
        if parent_id:
            ep_stmt = ep_stmt.where(MediaItem.library_id == parent_id)
        if series_id:
            ep_stmt = ep_stmt.where(MediaItem.series_id == series_id)

        all_eps = list((await session.scalars(ep_stmt)).all())
        if not all_eps:
            return []

        eps_by_series: dict[str, list[MediaItem]] = defaultdict(list)
        ep_ids: list[str] = []
        for ep in all_eps:
            if ep.series_id:
                eps_by_series[ep.series_id].append(ep)
                ep_ids.append(ep.id)

        state_map = await self.get_play_state_map(session, user_id, ep_ids)

        candidates: list[tuple[float, MediaItem]] = []
        for s_id, eps in eps_by_series.items():
            # Only consider series where user has interacted with at least one episode,
            # unless explicitly querying a specific series_id.
            last_played_ts = 0.0
            has_progress = False
            last_played_idx = -1
            for idx, ep in enumerate(eps):
                st = state_map.get(ep.id)
                if st is None:
                    continue
                if st.played or st.position_ticks > 0:
                    has_progress = True
                    ts = (st.last_played_at or st.updated_at).timestamp()
                    if ts >= last_played_ts:
                        last_played_ts = ts
                        last_played_idx = idx

            if not has_progress and series_id != s_id:
                continue

            chosen: MediaItem | None = None
            start_search = max(0, last_played_idx)
            for ep in eps[start_search:]:
                st = state_map.get(ep.id)
                if st is None or not st.played:
                    chosen = ep
                    break
            if chosen is None:
                for ep in eps:
                    st = state_map.get(ep.id)
                    if st is None or not st.played:
                        chosen = ep
                        break
            if chosen is not None:
                candidates.append((last_played_ts, chosen))

        candidates.sort(key=lambda pair: (-pair[0], pair[1].sort_title))
        return [ep for _, ep in candidates[: max(1, limit)]]

    async def get_play_state_map(
        self,
        session: AsyncSession,
        user_id: str,
        item_ids: list[str],
    ) -> dict[str, UserPlayState]:
        if not item_ids:
            return {}
        rows = (
            await session.scalars(
                select(UserPlayState).where(
                    UserPlayState.user_id == user_id,
                    UserPlayState.media_item_id.in_(item_ids),
                )
            )
        ).all()
        return {row.media_item_id: row for row in rows}

    async def get_series_progress_map(
        self,
        session: AsyncSession,
        user_id: str,
        series_ids: list[str],
    ) -> dict[str, SeriesProgressSummary]:
        if not series_ids:
            return {}
        eps = (
            await session.execute(
                select(MediaItem.id, MediaItem.series_id).where(
                    MediaItem.item_type == "Episode",
                    MediaItem.is_available.is_(True),
                    MediaItem.series_id.in_(series_ids),
                )
            )
        ).all()
        ep_ids = [row.id for row in eps]
        state_map = await self.get_play_state_map(session, user_id, ep_ids)

        totals: dict[str, int] = defaultdict(int)
        played: dict[str, int] = defaultdict(int)
        for ep_id, s_id in eps:
            if not s_id:
                continue
            totals[s_id] += 1
            st = state_map.get(ep_id)
            if st is not None and st.played:
                played[s_id] += 1

        result: dict[str, SeriesProgressSummary] = {}
        for s_id in series_ids:
            t = totals.get(s_id, 0)
            p = played.get(s_id, 0)
            unplayed = max(0, t - p)
            result[s_id] = SeriesProgressSummary(
                total_episodes=t,
                played_episodes=p,
                unplayed_count=unplayed,
                played=(t > 0 and unplayed == 0),
            )
        return result

    async def get_season_progress_map(
        self,
        session: AsyncSession,
        user_id: str,
        season_ids: list[str],
    ) -> dict[str, SeriesProgressSummary]:
        if not season_ids:
            return {}
        eps = (
            await session.execute(
                select(MediaItem.id, MediaItem.parent_id).where(
                    MediaItem.item_type == "Episode",
                    MediaItem.is_available.is_(True),
                    MediaItem.parent_id.in_(season_ids),
                )
            )
        ).all()
        ep_ids = [row.id for row in eps]
        state_map = await self.get_play_state_map(session, user_id, ep_ids)

        totals: dict[str, int] = defaultdict(int)
        played: dict[str, int] = defaultdict(int)
        for ep_id, p_id in eps:
            if not p_id:
                continue
            totals[p_id] += 1
            st = state_map.get(ep_id)
            if st is not None and st.played:
                played[p_id] += 1

        result: dict[str, SeriesProgressSummary] = {}
        for season_id in season_ids:
            t = totals.get(season_id, 0)
            p = played.get(season_id, 0)
            unplayed = max(0, t - p)
            result[season_id] = SeriesProgressSummary(
                total_episodes=t,
                played_episodes=p,
                unplayed_count=unplayed,
                played=(t > 0 and unplayed == 0),
            )
        return result

    async def _get_or_create_play_state(
        self,
        session: AsyncSession,
        user_id: str,
        item_id: str,
    ) -> UserPlayState:
        state = await session.scalar(
            select(UserPlayState).where(
                UserPlayState.user_id == user_id,
                UserPlayState.media_item_id == item_id,
            )
        )
        if state is None:
            state = UserPlayState(
                user_id=user_id,
                media_item_id=item_id,
                position_ticks=0,
                played=False,
                play_count=0,
                is_favorite=False,
            )
            session.add(state)
            await session.flush()
        return state

    async def _validate_media_source_id(
        self,
        session: AsyncSession,
        item_id: str,
        media_source_id: str | None,
    ) -> str | None:
        if not media_source_id:
            return None
        exists = await session.scalar(
            select(MediaFile.id).where(
                MediaFile.id == media_source_id,
                MediaFile.media_item_id == item_id,
            )
        )
        return exists

    async def record_playback_start(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        item_id: str,
        media_source_id: str | None = None,
        position_ticks: int | None = None,
    ) -> UserPlayState:
        item = await session.get(MediaItem, item_id)
        if item is None:
            raise LookupError(f"MediaItem not found: {item_id}")

        state = await self._get_or_create_play_state(session, user_id, item_id)
        valid_source = await self._validate_media_source_id(session, item_id, media_source_id)
        if valid_source:
            state.last_media_source_id = valid_source
        if position_ticks is not None and position_ticks >= 0:
            state.position_ticks = int(position_ticks)
        state.last_played_at = utcnow()
        await session.commit()
        await session.refresh(state)
        return state

    async def record_playback_progress(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        item_id: str,
        position_ticks: int,
        media_source_id: str | None = None,
    ) -> UserPlayState:
        item = await session.get(MediaItem, item_id)
        if item is None:
            raise LookupError(f"MediaItem not found: {item_id}")

        state = await self._get_or_create_play_state(session, user_id, item_id)
        valid_source = await self._validate_media_source_id(session, item_id, media_source_id)
        if valid_source:
            state.last_media_source_id = valid_source

        pos = max(0, int(position_ticks))
        if _should_auto_mark_played(item, pos):
            if not state.played:
                state.play_count += 1
            state.played = True
            state.position_ticks = 0
        else:
            state.position_ticks = pos

        state.last_played_at = utcnow()
        await session.commit()
        await session.refresh(state)
        return state

    async def record_playback_stopped(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        item_id: str,
        position_ticks: int | None = None,
        media_source_id: str | None = None,
    ) -> UserPlayState:
        item = await session.get(MediaItem, item_id)
        if item is None:
            raise LookupError(f"MediaItem not found: {item_id}")

        state = await self._get_or_create_play_state(session, user_id, item_id)
        valid_source = await self._validate_media_source_id(session, item_id, media_source_id)
        if valid_source:
            state.last_media_source_id = valid_source

        if position_ticks is not None:
            pos = max(0, int(position_ticks))
            if _should_auto_mark_played(item, pos):
                if not state.played:
                    state.play_count += 1
                state.played = True
                state.position_ticks = 0
            else:
                state.position_ticks = pos

        state.last_played_at = utcnow()
        await session.commit()
        await session.refresh(state)
        return state

    async def set_played(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        item_id: str,
        played: bool,
    ) -> UserPlayState:
        item = await session.get(MediaItem, item_id)
        if item is None:
            raise LookupError(f"MediaItem not found: {item_id}")

        now = utcnow()
        state = await self._get_or_create_play_state(session, user_id, item_id)
        if played:
            if not state.played:
                state.play_count += 1
            state.played = True
            state.position_ticks = 0
            state.last_played_at = now
        else:
            state.played = False
            state.position_ticks = 0

        # Cascade played/unplayed toggle to all available Episodes for Series/Season
        if item.item_type in {"Series", "Season"}:
            ep_filter = (
                MediaItem.series_id == item.id
                if item.item_type == "Series"
                else MediaItem.parent_id == item.id
            )
            ep_ids = list(
                (
                    await session.scalars(
                        select(MediaItem.id).where(
                            ep_filter,
                            MediaItem.item_type == "Episode",
                            MediaItem.is_available.is_(True),
                        )
                    )
                ).all()
            )
            if ep_ids:
                existing_ep_states = await self.get_play_state_map(session, user_id, ep_ids)
                for ep_id in ep_ids:
                    ep_state = existing_ep_states.get(ep_id)
                    if ep_state is None:
                        ep_state = UserPlayState(
                            user_id=user_id,
                            media_item_id=ep_id,
                            position_ticks=0,
                            played=False,
                            play_count=0,
                            is_favorite=False,
                        )
                        session.add(ep_state)
                    if played:
                        if not ep_state.played:
                            ep_state.play_count += 1
                        ep_state.played = True
                        ep_state.position_ticks = 0
                        ep_state.last_played_at = now
                    else:
                        ep_state.played = False
                        ep_state.position_ticks = 0

        await session.commit()
        await session.refresh(state)
        return state

    async def set_favorite(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        item_id: str,
        is_favorite: bool,
    ) -> UserPlayState:
        item = await session.get(MediaItem, item_id)
        if item is None:
            raise LookupError(f"MediaItem not found: {item_id}")

        state = await self._get_or_create_play_state(session, user_id, item_id)
        state.is_favorite = is_favorite
        await session.commit()
        await session.refresh(state)
        return state
