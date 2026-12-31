"""Transactional duplicate MediaItem merge preserving MediaFiles and UserPlayStates."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from cloudemby.db.models.media import MediaFile, MediaItem
from cloudemby.db.models.play_state import UserPlayState

_MIN_UTC = datetime.min.replace(tzinfo=UTC)


def _to_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _max_dt(a: datetime | None, b: datetime | None) -> datetime | None:
    ua = _to_utc(a)
    ub = _to_utc(b)
    if ua is None:
        return ub
    if ub is None:
        return ua
    return ua if ua >= ub else ub


def merge_play_state_values(w_state: UserPlayState, l_state: UserPlayState) -> None:
    """Merge loser UserPlayState fields into winner UserPlayState in-place."""
    merged_played = bool(w_state.played or l_state.played)
    merged_fav = bool(w_state.is_favorite or l_state.is_favorite)
    merged_count = max(int(w_state.play_count or 0), int(l_state.play_count or 0))
    w_last = _to_utc(w_state.last_played_at)
    l_last = _to_utc(l_state.last_played_at)
    merged_last = _max_dt(w_last, l_last)

    if merged_played:
        w_state.position_ticks = 0
        if (l_last or _MIN_UTC) > (w_last or _MIN_UTC) and l_state.last_media_source_id:
            w_state.last_media_source_id = l_state.last_media_source_id
    else:
        w_pos = int(w_state.position_ticks or 0)
        l_pos = int(l_state.position_ticks or 0)
        if l_pos > 0 and w_pos <= 0:
            w_state.position_ticks = l_pos
            w_state.last_media_source_id = l_state.last_media_source_id
        elif l_pos > 0 and w_pos > 0:
            w_key = (w_last or _MIN_UTC, w_pos)
            l_key = (l_last or _MIN_UTC, l_pos)
            if l_key > w_key:
                w_state.position_ticks = l_pos
                w_state.last_media_source_id = l_state.last_media_source_id

    w_state.played = merged_played
    w_state.is_favorite = merged_fav
    w_state.play_count = merged_count
    w_state.last_played_at = merged_last


async def _merge_single_node(
    session: AsyncSession,
    winner: MediaItem,
    loser: MediaItem,
) -> None:
    """Re-point MediaFiles, merge UserPlayStates, flush, and delete `loser`."""
    winner_id = winner.id
    loser_id = loser.id

    await session.execute(
        update(MediaFile)
        .where(MediaFile.media_item_id == loser_id)
        .values(media_item_id=winner_id)
    )

    play_rows = (
        await session.scalars(
            select(UserPlayState).where(
                UserPlayState.media_item_id.in_((winner_id, loser_id))
            )
        )
    ).all()

    winner_states: dict[str, UserPlayState] = {}
    loser_states: dict[str, UserPlayState] = {}
    for row in play_rows:
        if row.media_item_id == winner_id:
            winner_states[row.user_id] = row
        elif row.media_item_id == loser_id:
            loser_states[row.user_id] = row

    for user_id, l_state in loser_states.items():
        w_state = winner_states.get(user_id)
        if w_state is None:
            l_state.media_item_id = winner_id
            continue

        merge_play_state_values(w_state, l_state)
        await session.delete(l_state)

    # Flush BEFORE deleting loser because user_play_states.media_item_id is ON DELETE RESTRICT.
    await session.flush()

    if loser in session:
        session.expunge(loser)
    await session.execute(delete(MediaItem).where(MediaItem.id == loser_id))
    await session.flush()
    session.expire(winner, ["files"])


async def _refresh_item_availability(session: AsyncSession, item: MediaItem) -> None:
    if item.item_type in {"Movie", "Episode"}:
        has_file = await session.scalar(
            select(MediaFile.id)
            .where(MediaFile.media_item_id == item.id, MediaFile.is_available.is_(True))
            .limit(1)
        )
        item.is_available = has_file is not None
        return

    if item.item_type == "Series":
        seasons = (
            await session.scalars(
                select(MediaItem).where(
                    MediaItem.series_id == item.id,
                    MediaItem.item_type == "Season",
                )
            )
        ).all()
        episodes = (
            await session.scalars(
                select(MediaItem).where(
                    MediaItem.series_id == item.id,
                    MediaItem.item_type == "Episode",
                )
            )
        ).all()
        if episodes:
            avail_ep_ids = set(
                (
                    await session.scalars(
                        select(MediaFile.media_item_id).where(
                            MediaFile.media_item_id.in_([e.id for e in episodes]),
                            MediaFile.is_available.is_(True),
                        )
                    )
                ).all()
            )
        else:
            avail_ep_ids = set()
        avail_season_ids: set[str] = set()
        for ep in episodes:
            ep.is_available = ep.id in avail_ep_ids
            if ep.is_available and ep.parent_id:
                avail_season_ids.add(ep.parent_id)
        for season in seasons:
            season.is_available = season.id in avail_season_ids
        item.is_available = bool(avail_ep_ids)


async def merge_media_items(
    session: AsyncSession,
    winner: MediaItem,
    loser: MediaItem,
) -> MediaItem:
    """Merge `loser` into `winner` within the active transaction and delete `loser`.

    Supports both Movie (flat) and Series (bottom-up recursive Season/Episode) merges
    safely under SQLite `PRAGMA foreign_keys=ON` and `ON DELETE RESTRICT` play states.
    """
    if winner.id == loser.id:
        raise ValueError("Cannot merge a MediaItem into itself")
    if winner.library_id != loser.library_id:
        raise ValueError("Cannot merge MediaItems across different libraries")
    if winner.item_type != loser.item_type:
        raise ValueError(
            f"Cannot merge mismatched item types: {winner.item_type!r} vs {loser.item_type!r}"
        )

    if winner.item_type == "Series":
        winner_seasons = (
            await session.scalars(
                select(MediaItem).where(
                    MediaItem.series_id == winner.id,
                    MediaItem.item_type == "Season",
                )
            )
        ).all()
        winner_episodes = (
            await session.scalars(
                select(MediaItem).where(
                    MediaItem.series_id == winner.id,
                    MediaItem.item_type == "Episode",
                )
            )
        ).all()
        loser_seasons = (
            await session.scalars(
                select(MediaItem).where(
                    MediaItem.series_id == loser.id,
                    MediaItem.item_type == "Season",
                )
            )
        ).all()
        loser_episodes = (
            await session.scalars(
                select(MediaItem).where(
                    MediaItem.series_id == loser.id,
                    MediaItem.item_type == "Episode",
                )
            )
        ).all()

        existing_match_keys = set(
            (
                await session.scalars(
                    select(MediaItem.match_key).where(MediaItem.library_id == winner.library_id)
                )
            ).all()
        )
        winner_season_by_num = {
            s.season_number: s for s in winner_seasons if s.season_number is not None
        }
        winner_ep_by_se = {
            (e.season_number, e.episode_number): e
            for e in winner_episodes
            if e.season_number is not None and e.episode_number is not None
        }

        # 1. Bottom-up: Episodes first
        for l_ep in loser_episodes:
            se_key = (l_ep.season_number, l_ep.episode_number)
            if (
                l_ep.season_number is not None
                and l_ep.episode_number is not None
                and se_key in winner_ep_by_se
            ):
                w_ep = winner_ep_by_se[se_key]
                await _merge_single_node(session, w_ep, l_ep)
                await _refresh_item_availability(session, w_ep)
            else:
                target_season = (
                    winner_season_by_num.get(l_ep.season_number)
                    if l_ep.season_number is not None
                    else None
                )
                l_ep.series_id = winner.id
                if target_season is not None:
                    l_ep.parent_id = target_season.id
                cand_mk = (
                    f"episode:{winner.id}:s{l_ep.season_number or 0:02d}"
                    f"e{l_ep.episode_number or 0:02d}"
                )
                if cand_mk in existing_match_keys and l_ep.match_key != cand_mk:
                    cand_mk = f"{cand_mk}:{l_ep.id[:8]}"
                existing_match_keys.discard(l_ep.match_key)
                l_ep.match_key = cand_mk
                existing_match_keys.add(cand_mk)
                await session.flush()

        # 2. Seasons next
        for l_season in loser_seasons:
            if (
                l_season.season_number is not None
                and l_season.season_number in winner_season_by_num
            ):
                w_season = winner_season_by_num[l_season.season_number]
                await session.execute(
                    update(MediaItem)
                    .where(MediaItem.parent_id == l_season.id)
                    .values(parent_id=w_season.id)
                )
                await _merge_single_node(session, w_season, l_season)
            else:
                l_season.parent_id = winner.id
                l_season.series_id = winner.id
                season_suffix = (
                    str(l_season.season_number)
                    if l_season.season_number is not None
                    else l_season.id[:8]
                )
                cand_mk = f"season:{winner.id}:{season_suffix}"
                if cand_mk in existing_match_keys and l_season.match_key != cand_mk:
                    cand_mk = f"{cand_mk}:{l_season.id[:8]}"
                existing_match_keys.discard(l_season.match_key)
                l_season.match_key = cand_mk
                existing_match_keys.add(cand_mk)
                await session.flush()

    # 3. Root item (Movie or Series)
    await _merge_single_node(session, winner, loser)
    await _refresh_item_availability(session, winner)
    await session.flush()
    return winner
