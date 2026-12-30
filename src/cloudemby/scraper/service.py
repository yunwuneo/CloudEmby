"""Three-layer metadata scraping orchestrator (NFO/rules -> LLM -> TMDB) & batch worker."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import posixpath
import re
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cloudemby.core.rate_limiter import AsyncTokenBucket
from cloudemby.core.security import CredentialCipher
from cloudemby.core.text import (
    escape_like_pattern,
    normalize_drive_path,
    normalize_match_token,
    parent_drive_path,
    sha256_hex,
)
from cloudemby.db.base import new_uuid32, utcnow
from cloudemby.db.models.drive import DriveAccount, DriveDirectory
from cloudemby.db.models.library import Library, LibraryMount
from cloudemby.db.models.media import MediaFile, MediaItem
from cloudemby.db.models.scrape import ScrapeDirectoryCache, ScrapeTask
from cloudemby.providers.base import DriveError, DriveFileRef
from cloudemby.providers.factory import DriveAccountSnapshot, create_managed_provider
from cloudemby.scanner.parser import parse_media_path
from cloudemby.scraper.config import ScraperRuntimeConfig, load_scraper_config
from cloudemby.scraper.llm import LlmError, OpenAICompatibleLlmClient
from cloudemby.scraper.merge import merge_media_items
from cloudemby.scraper.nfo import (
    MAX_NFO_BYTES,
    NfoSecurityError,
    ParsedNfoData,
    extract_explicit_tmdb_id,
    parse_nfo_bytes,
)
from cloudemby.scraper.tmdb import (
    DEFAULT_TMDB_BASE_URL,
    TmdbCandidate,
    TmdbClient,
    TmdbError,
    TmdbMovieDetail,
    TmdbSeasonDetail,
    TmdbSeriesDetail,
)

logger = logging.getLogger(__name__)

_SEASON_DIR_RE = re.compile(
    r"^(?:specials?|(?:season|s|第)\s*0*(\d{1,2}|[一二三四五六七八九十]{1,3})\s*(?:季)?)$",
    re.IGNORECASE,
)
_AUTH_CIRCUIT_BREAKER_THRESHOLD = 2


class ScraperConfigError(ValueError):
    """Raised when TMDB or scraper configuration is disabled or incomplete."""


class ScraperConflictError(RuntimeError):
    """Raised when a target item is metadata-locked or a library scrape is already active."""


class ScraperNotFoundError(LookupError):
    """Raised when a target MediaItem, Library, or TMDB entry does not exist."""


@dataclass(slots=True, frozen=True)
class ScrapeItemOutcome:
    """Result summary for a single-item scrape or TMDB manual override."""

    item_id: str
    merged: bool
    winner_item_id: str
    merged_from_item_id: str | None = None
    succeeded: bool = True


def compute_scrape_status(item: MediaItem) -> Literal["scraped", "unscraped", "failed"]:
    """Compute standardized Phase 3 scrape_status for a MediaItem."""
    if item.tmdb_id is not None:
        return "scraped"
    if item.scrape_error:
        return "failed"
    return "unscraped"


def _select_best_candidate(
    candidates: list[TmdbCandidate],
    query_title: str,
    target_year: int | None,
) -> TmdbCandidate | None:
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]

    norm_q = normalize_match_token(query_title)
    best: TmdbCandidate = candidates[0]
    best_score: tuple[int, int] = (-10_000, 0)

    for idx, cand in enumerate(candidates):
        score = 0
        norm_title = normalize_match_token(cand.title)
        norm_orig = normalize_match_token(cand.original_title)
        if norm_q and (norm_title == norm_q or norm_orig == norm_q):
            score += 100
        elif norm_q and (
            (norm_title and (norm_q in norm_title or norm_title in norm_q))
            or (norm_orig and (norm_q in norm_orig or norm_orig in norm_q))
        ):
            score += 40

        if target_year is not None and cand.year is not None:
            diff = abs(cand.year - target_year)
            if diff == 0:
                score += 30
            elif diff == 1:
                score += 10
            elif diff > 3:
                score -= 20

        rank = (score, -idx)
        if rank > best_score:
            best_score = rank
            best = cand

    return best


def _to_cache_source(match_source: str) -> Literal["nfo", "rule", "llm", "manual"]:
    if match_source == "nfo":
        return "nfo"
    if match_source == "llm":
        return "llm"
    if match_source == "manual":
        return "manual"
    return "rule"


def _choose_nfo_entry(
    entries: list[dict[str, Any]],
    *,
    item_type: str,
    video_stem: str | None,
) -> list[dict[str, Any]]:
    if not entries:
        return []
    preferred: list[dict[str, Any]] = []
    secondary: list[dict[str, Any]] = []
    stem_lower = (video_stem or "").lower()

    for entry in entries:
        name = str(entry.get("name") or "")
        name_lower = name.lower()
        if item_type == "Movie":
            if stem_lower and name_lower == f"{stem_lower}.nfo":
                preferred.insert(0, entry)
            elif name_lower == "movie.nfo":
                preferred.append(entry)
            else:
                secondary.append(entry)
        else:
            if name_lower == "tvshow.nfo":
                preferred.insert(0, entry)
            elif not re.search(r"s\d{1,2}e\d{1,4}", name_lower):
                secondary.append(entry)
    return preferred + secondary


@dataclass(slots=True)
class _ItemScrapeContext:
    item_id: str
    library_id: str
    item_type: Literal["Movie", "Series"]
    title: str
    year: int | None
    metadata_locked: bool
    drive_account_id: str | None
    file_path: str | None
    item_dir: str | None
    series_dir: str | None
    mount_root: str
    mount_roots: set[str]
    season_numbers: list[int]


class ScraperService:
    """Coordinates 3-layer scraping, TMDB hydration, duplicate merging, and batch tasks."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        cipher: CredentialCipher,
        *,
        background_tasks: set[asyncio.Task[Any]] | None = None,
        mock_stream_url: str | None = None,
        tmdb_base_url: str = DEFAULT_TMDB_BASE_URL,
    ) -> None:
        self._session_factory = session_factory
        self._cipher = cipher
        self._background_tasks: set[asyncio.Task[Any]] = (
            background_tasks if background_tasks is not None else set()
        )
        self._mock_stream_url = mock_stream_url
        self._tmdb_base_url = tmdb_base_url
        self._tmdb_rate_limiter = AsyncTokenBucket(qps=3.0, capacity=6.0)
        self._library_locks: dict[str, asyncio.Lock] = {}
        self._hydration_locks: dict[str, asyncio.Lock] = {}
        self._reserved_libraries: set[str] = set()

    def set_mock_stream_url(self, mock_stream_url: str | None) -> None:
        self._mock_stream_url = mock_stream_url

    def _get_library_lock(self, library_id: str) -> asyncio.Lock:
        lock = self._library_locks.get(library_id)
        if lock is None:
            lock = asyncio.Lock()
            self._library_locks[library_id] = lock
        return lock

    def _get_hydration_lock(self, library_id: str) -> asyncio.Lock:
        lock = self._hydration_locks.get(library_id)
        if lock is None:
            lock = asyncio.Lock()
            self._hydration_locks[library_id] = lock
        return lock

    async def recover_zombie_tasks(self) -> int:
        """Mark leftover pending/running ScrapeTask rows as failed on server startup."""
        async with self._session_factory() as session:
            result = await session.execute(
                update(ScrapeTask)
                .where(ScrapeTask.status.in_(("pending", "running")))
                .values(
                    status="failed",
                    error_message="Server restarted during scrape task",
                    finished_at=utcnow(),
                )
            )
            await session.commit()
            return result.rowcount or 0

    async def _mark_task_failed(self, task_id: str, error_message: str) -> None:
        async with self._session_factory() as session:
            task = await session.get(ScrapeTask, task_id)
            if task is not None and task.status in {"pending", "running"}:
                task.status = "failed"
                task.error_message = error_message[:1000]
                task.finished_at = utcnow()
                await session.commit()

    def create_tmdb_client(self, cfg: ScraperRuntimeConfig) -> TmdbClient:
        return TmdbClient(
            auth_mode=cfg.tmdb_auth_mode,
            credential=cfg.tmdb_credential,
            base_url=self._tmdb_base_url,
            rate_limiter=self._tmdb_rate_limiter,
        )

    async def _load_item_context(
        self,
        session: AsyncSession,
        item_id: str,
    ) -> _ItemScrapeContext:
        item = await session.get(MediaItem, item_id)
        if item is None:
            raise ScraperNotFoundError(f"媒体项不存在: {item_id}")
        if item.item_type not in {"Movie", "Series"}:
            raise ScraperConfigError("仅支持对顶层电影 (Movie) 或剧集 (Series) 执行刮削")

        mount_rows = (
            await session.scalars(
                select(LibraryMount).where(LibraryMount.library_id == item.library_id)
            )
        ).all()
        mount_by_id = {m.id: normalize_drive_path(m.root_path) for m in mount_rows}

        primary_file: MediaFile | None = None
        season_numbers: list[int] = []
        if item.item_type == "Movie":
            primary_file = await session.scalar(
                select(MediaFile)
                .where(MediaFile.media_item_id == item.id)
                .order_by(MediaFile.is_available.desc(), MediaFile.id.asc())
                .limit(1)
            )
        else:
            season_rows = (
                await session.scalars(
                    select(MediaItem).where(
                        MediaItem.series_id == item.id,
                        MediaItem.item_type == "Season",
                    )
                )
            ).all()
            ep_rows = (
                await session.scalars(
                    select(MediaItem)
                    .where(
                        MediaItem.series_id == item.id,
                        MediaItem.item_type == "Episode",
                    )
                    .order_by(MediaItem.season_number.asc(), MediaItem.episode_number.asc())
                )
            ).all()
            s_nums = {
                s.season_number for s in season_rows if s.season_number is not None
            } | {e.season_number for e in ep_rows if e.season_number is not None}
            season_numbers = sorted(s_nums)
            ep_ids = [e.id for e in ep_rows]
            if ep_ids:
                primary_file = await session.scalar(
                    select(MediaFile)
                    .where(MediaFile.media_item_id.in_(ep_ids))
                    .order_by(MediaFile.is_available.desc(), MediaFile.id.asc())
                    .limit(1)
                )

        if primary_file is not None:
            mount_roots = {
                normalize_drive_path(m.root_path)
                for m in mount_rows
                if m.drive_account_id == primary_file.drive_account_id
            }
        else:
            mount_roots = {normalize_drive_path(m.root_path) for m in mount_rows}

        file_path = normalize_drive_path(primary_file.file_path) if primary_file else None
        item_dir = (
            normalize_drive_path(primary_file.parent_dir_path) if primary_file else None
        )
        mount_root = (
            mount_by_id.get(primary_file.library_mount_id, "/")
            if primary_file and primary_file.library_mount_id
            else "/"
        )

        series_dir = item_dir
        if item.item_type == "Series" and item_dir and item_dir != "/":
            base_seg = posixpath.basename(item_dir)
            if _SEASON_DIR_RE.match(base_seg.strip()):
                parent = parent_drive_path(item_dir)
                if parent != item_dir:
                    series_dir = parent

        return _ItemScrapeContext(
            item_id=item.id,
            library_id=item.library_id,
            item_type="Series" if item.item_type == "Series" else "Movie",
            title=item.title,
            year=item.year,
            metadata_locked=bool(item.metadata_locked),
            drive_account_id=primary_file.drive_account_id if primary_file else None,
            file_path=file_path,
            item_dir=item_dir,
            series_dir=series_dir,
            mount_root=mount_root,
            mount_roots=mount_roots,
            season_numbers=season_numbers,
        )

    async def _try_read_nfo_from_drive(
        self,
        ctx: _ItemScrapeContext,
    ) -> ParsedNfoData | None:
        if not ctx.drive_account_id or not ctx.item_dir:
            return None

        dir_candidates = [ctx.item_dir]
        if ctx.item_type == "Series" and ctx.series_dir and ctx.series_dir != ctx.item_dir:
            dir_candidates = [ctx.series_dir, ctx.item_dir]

        account_snapshot: DriveAccountSnapshot | None = None
        selected_entries: list[dict[str, Any]] = []
        async with self._session_factory() as session:
            account = await session.get(DriveAccount, ctx.drive_account_id)
            if account is None or not account.is_enabled:
                return None
            account_snapshot = DriveAccountSnapshot.from_account(account)

            video_stem = (
                posixpath.splitext(posixpath.basename(ctx.file_path))[0]
                if ctx.file_path
                else None
            )
            for cand_dir in dir_candidates:
                dir_row = await session.scalar(
                    select(DriveDirectory)
                    .where(
                        DriveDirectory.drive_account_id == ctx.drive_account_id,
                        DriveDirectory.dir_path_hash == sha256_hex(cand_dir),
                    )
                    .limit(1)
                )
                if dir_row is None or not dir_row.nfo_files_json:
                    continue
                try:
                    raw_list = json.loads(dir_row.nfo_files_json)
                except (TypeError, ValueError):
                    continue
                if not isinstance(raw_list, list):
                    continue
                entries = [e for e in raw_list if isinstance(e, dict)]
                ordered = _choose_nfo_entry(
                    entries,
                    item_type=ctx.item_type,
                    video_stem=video_stem,
                )
                if ordered:
                    selected_entries = ordered
                    break

        if account_snapshot is None or not selected_entries:
            return None

        provider = await create_managed_provider(
            self._session_factory,
            self._cipher,
            account_snapshot,
            mock_stream_url=self._mock_stream_url,
        )
        try:
            for entry in selected_entries[:2]:
                ext_id = str(entry.get("external_id") or "")
                path = str(entry.get("path") or "")
                if not ext_id or not path:
                    continue
                raw_size = entry.get("size")
                if (
                    isinstance(raw_size, int)
                    and not isinstance(raw_size, bool)
                    and raw_size > MAX_NFO_BYTES
                ):
                    logger.debug("Skipping oversized NFO %s (%d bytes)", path, raw_size)
                    continue
                file_ref = DriveFileRef(
                    external_id=ext_id,
                    path=path,
                    pick_code=entry.get("pick_code"),
                )
                try:
                    raw_bytes = await provider.download_file(file_ref, max_bytes=MAX_NFO_BYTES)
                except (DriveError, ValueError) as exc:
                    logger.debug("Skipping unreadable NFO %s: %s", path, exc)
                    continue
                try:
                    return parse_nfo_bytes(raw_bytes)
                except NfoSecurityError as exc:
                    logger.warning("Rejected unsafe NFO XML %s: %s", path, exc)
                    return None
                except ValueError as exc:
                    logger.debug("Skipping malformed NFO %s: %s", path, exc)
                    continue
        finally:
            await provider.aclose()

        return None

    async def _lookup_directory_cache(
        self,
        ctx: _ItemScrapeContext,
    ) -> tuple[int, str] | None:
        if not ctx.drive_account_id or not ctx.item_dir:
            return None
        dir_candidates = [ctx.item_dir]
        if ctx.item_type == "Series" and ctx.series_dir and ctx.series_dir != ctx.item_dir:
            dir_candidates = [ctx.series_dir, ctx.item_dir]

        async with self._session_factory() as session:
            for cand_dir in dir_candidates:
                norm_cand = normalize_drive_path(cand_dir)
                if norm_cand == "/" or norm_cand == ctx.mount_root or norm_cand in ctx.mount_roots:
                    continue
                row = await session.scalar(
                    select(ScrapeDirectoryCache).where(
                        ScrapeDirectoryCache.drive_account_id == ctx.drive_account_id,
                        ScrapeDirectoryCache.dir_path_hash == sha256_hex(norm_cand),
                    )
                )
                if row is None:
                    continue
                if row.scope_type == "mixed_directory" or row.tmdb_id is None:
                    return None
                expected_media_type = "movie" if ctx.item_type == "Movie" else "tv"
                if row.media_type and row.media_type != expected_media_type:
                    continue
                return int(row.tmdb_id), row.source
        return None

    async def _identify_item(
        self,
        ctx: _ItemScrapeContext,
        cfg: ScraperRuntimeConfig,
        tmdb_client: TmdbClient,
        *,
        force: bool = False,
        use_dir_cache: bool = True,
    ) -> tuple[int | None, str, ParsedNfoData | None, str | None]:
        """Run Three-Layer Funnel returning `(tmdb_id, match_source, nfo_data, error_msg)`."""
        # Layer 1a: Explicit {tmdb-12345} / [tmdbid=12345] tag on file/dir path
        if ctx.file_path:
            explicit_id = extract_explicit_tmdb_id(ctx.file_path)
            if explicit_id is not None:
                return explicit_id, "rule", None, None

        # Step 0: Directory-level cache (bypassed when force=True or use_dir_cache=False)
        if use_dir_cache and not force:
            cached = await self._lookup_directory_cache(ctx)
            if cached is not None:
                return cached[0], cached[1], None, None

        # Layer 1b: Sidecar .nfo (via defusedxml)
        nfo_data = await self._try_read_nfo_from_drive(ctx)
        if nfo_data is not None and nfo_data.tmdb_id is not None:
            return nfo_data.tmdb_id, "nfo", nfo_data, None

        # Layer 1c: Filename / directory rules + TMDB search
        query_title = ctx.title
        query_year = ctx.year
        if ctx.file_path:
            ctype = "tvshows" if ctx.item_type == "Series" else "movies"
            parsed = parse_media_path(
                ctx.file_path,
                collection_type=ctype,
                mount_root=ctx.mount_root,
            )
            if ctx.item_type == "Series":
                query_title = parsed.series_title or ctx.title
                query_year = parsed.series_year if parsed.series_year is not None else ctx.year
            else:
                query_title = parsed.title or ctx.title
                query_year = parsed.year if parsed.year is not None else ctx.year

        if nfo_data is not None:
            if nfo_data.title:
                query_title = nfo_data.title
            if nfo_data.year is not None:
                query_year = nfo_data.year

        async def _search_tmdb(title: str, year: int | None) -> TmdbCandidate | None:
            if ctx.item_type == "Movie":
                candidates = await tmdb_client.search_movies(
                    title, year=year, language=cfg.tmdb_language
                )
                if not candidates and year is not None:
                    candidates = await tmdb_client.search_movies(
                        title, year=None, language=cfg.tmdb_language
                    )
            else:
                candidates = await tmdb_client.search_tv(
                    title, year=year, language=cfg.tmdb_language
                )
                if not candidates and year is not None:
                    candidates = await tmdb_client.search_tv(
                        title, year=None, language=cfg.tmdb_language
                    )
            return _select_best_candidate(candidates, title, year)

        if query_title:
            matched = await _search_tmdb(query_title, query_year)
            if matched is not None:
                return matched.tmdb_id, "tmdb", nfo_data, None

        # Layer 2: Optional OpenAI-compatible LLM fallback (ONLY if Layer 1 missed)
        if cfg.is_llm_ready and ctx.file_path:
            rel_path = ctx.file_path
            if ctx.mount_root != "/" and rel_path.startswith(ctx.mount_root + "/"):
                rel_path = rel_path[len(ctx.mount_root) :].lstrip("/")
            else:
                rel_path = rel_path.lstrip("/")
            hint_type: Literal["movie", "tv"] = "tv" if ctx.item_type == "Series" else "movie"
            try:
                async with OpenAICompatibleLlmClient(
                    base_url=cfg.llm_base_url,
                    api_key=cfg.llm_api_key,
                    model=cfg.llm_model,
                ) as llm:
                    llm_res = await llm.parse_media_path(rel_path, hint_type=hint_type)
            except LlmError as exc:
                return None, "filename", nfo_data, f"LLM 辅助解析失败：{exc}"

            llm_match = await _search_tmdb(llm_res.title, llm_res.year)
            if llm_match is not None:
                return llm_match.tmdb_id, "llm", nfo_data, None

        return None, "filename", nfo_data, "未在 TMDB 找到匹配条目"

    async def _upsert_directory_cache(
        self,
        session: AsyncSession,
        *,
        ctx: _ItemScrapeContext,
        tmdb_id: int,
        match_source: str,
        excluded_item_id: str | None = None,
    ) -> None:
        if not ctx.drive_account_id:
            return
        raw_dir = ctx.series_dir if ctx.item_type == "Series" else ctx.item_dir
        if not raw_dir:
            return
        norm_dir = normalize_drive_path(raw_dir)
        dir_hash = sha256_hex(norm_dir)
        cache_source = _to_cache_source(match_source)

        existing = await session.scalar(
            select(ScrapeDirectoryCache).where(
                ScrapeDirectoryCache.drive_account_id == ctx.drive_account_id,
                ScrapeDirectoryCache.dir_path_hash == dir_hash,
            )
        )

        is_root_or_mount = (
            norm_dir == "/"
            or norm_dir == ctx.mount_root
            or norm_dir in ctx.mount_roots
        )
        is_already_mixed = existing is not None and existing.scope_type == "mixed_directory"

        # Detect flat/mixed directories hosting >= 2 distinct Movies or Series
        has_multiple_items = False
        if not is_root_or_mount and not is_already_mixed:
            if ctx.item_type == "Movie":
                distinct_ids = set(
                    (
                        await session.scalars(
                            select(MediaFile.media_item_id)
                            .where(
                                MediaFile.drive_account_id == ctx.drive_account_id,
                                MediaFile.parent_dir_path == norm_dir,
                                MediaFile.media_item_id.is_not(None),
                            )
                            .distinct()
                        )
                    ).all()
                )
            else:
                ep_rows = (
                    await session.execute(
                        select(MediaItem.series_id)
                        .join(MediaFile, MediaFile.media_item_id == MediaItem.id)
                        .where(
                            MediaFile.drive_account_id == ctx.drive_account_id,
                            MediaItem.item_type == "Episode",
                            MediaItem.series_id.is_not(None),
                            (MediaFile.parent_dir_path == norm_dir)
                            | (
                                MediaFile.parent_dir_path.like(
                                    f"{escape_like_pattern(norm_dir)}/%",
                                    escape="\\",
                                )
                            ),
                        )
                        .distinct()
                    )
                ).all()
                distinct_ids = {row[0] for row in ep_rows if row[0]}

            if excluded_item_id:
                distinct_ids.discard(excluded_item_id)
            if len(distinct_ids) >= 2:
                has_multiple_items = True

        if is_root_or_mount or is_already_mixed or has_multiple_items:
            scope_type = "mixed_directory"
            cached_tmdb_id: int | None = None
            cached_media_type: str | None = None
        else:
            scope_type = "single_movie" if ctx.item_type == "Movie" else "series"
            cached_tmdb_id = tmdb_id
            cached_media_type = "movie" if ctx.item_type == "Movie" else "tv"

        if existing is None:
            session.add(
                ScrapeDirectoryCache(
                    drive_account_id=ctx.drive_account_id,
                    dir_path=norm_dir,
                    dir_path_hash=dir_hash,
                    scope_type=scope_type,
                    media_type=cached_media_type,
                    tmdb_id=cached_tmdb_id,
                    source=cache_source,
                )
            )
        else:
            existing.dir_path = norm_dir
            existing.scope_type = scope_type
            existing.media_type = cached_media_type
            existing.tmdb_id = cached_tmdb_id
            existing.source = cache_source
            existing.updated_at = utcnow()

    async def _apply_tmdb_hydration(
        self,
        *,
        ctx: _ItemScrapeContext,
        tmdb_id: int,
        match_source: str,
        movie_detail: TmdbMovieDetail | None,
        series_detail: TmdbSeriesDetail | None,
        season_details: dict[int, TmdbSeasonDetail],
        nfo_data: ParsedNfoData | None,
        lock_metadata: bool | None,
        force: bool = False,
    ) -> ScrapeItemOutcome:
        is_manual = match_source == "manual"
        async with (
            self._get_hydration_lock(ctx.library_id),
            self._session_factory() as session,
        ):
                item = await session.get(MediaItem, ctx.item_id)
                if item is None:
                    raise ScraperNotFoundError(f"媒体项不存在: {ctx.item_id}")

                if not is_manual and not force and item.metadata_locked:
                    raise ScraperConflictError(
                        "该条目已锁定元数据，如需重刮请先解锁或传 force=true"
                    )

                # Check for same-library duplicate holding tmdb_id or match_key=f"tmdb:{tmdb_id}"
                target_mk = f"tmdb:{tmdb_id}"
                existing_winner = await session.scalar(
                    select(MediaItem).where(
                        MediaItem.library_id == item.library_id,
                        MediaItem.item_type == item.item_type,
                        MediaItem.id != item.id,
                        (MediaItem.tmdb_id == tmdb_id) | (MediaItem.match_key == target_mk),
                    )
                )

                merged = False
                merged_from_id: str | None = None
                winner = item
                preserve_locked_winner = False
                if existing_winner is not None:
                    preserve_locked_winner = (not is_manual) and bool(
                        existing_winner.metadata_locked
                    )
                    merged_from_id = item.id
                    winner = await merge_media_items(session, existing_winner, item)
                    merged = True

                if not preserve_locked_winner:
                    winner.tmdb_id = tmdb_id
                    winner.match_key = target_mk
                    winner.match_source = match_source
                    winner.scrape_attempted_at = utcnow()
                    winner.scrape_error = None
                    winner.image_tag = new_uuid32()[:12]
                    if lock_metadata is not None:
                        winner.metadata_locked = lock_metadata

                    if winner.item_type == "Movie" and movie_detail is not None:
                        winner.title = movie_detail.title
                        winner.original_title = movie_detail.original_title
                        winner.sort_title = movie_detail.title.lower()
                        winner.overview = movie_detail.overview or (
                            nfo_data.overview if nfo_data else None
                        )
                        winner.year = movie_detail.year or (nfo_data.year if nfo_data else None)
                        winner.premiere_date = movie_detail.premiere_date
                        if movie_detail.runtime_ticks is not None:
                            winner.runtime_ticks = movie_detail.runtime_ticks
                            winner.runtime_source = "tmdb"
                        elif nfo_data is not None and nfo_data.runtime_ticks is not None:
                            winner.runtime_ticks = nfo_data.runtime_ticks
                            winner.runtime_source = "nfo"
                        winner.community_rating = movie_detail.community_rating
                        winner.official_rating = movie_detail.official_rating or (
                            nfo_data.official_rating if nfo_data else None
                        )
                        genres = movie_detail.genres or (nfo_data.genres if nfo_data else [])
                        winner.genres_json = json.dumps(genres, ensure_ascii=False)
                        winner.people_json = (
                            json.dumps(movie_detail.people, ensure_ascii=False)
                            if movie_detail.people
                            else None
                        )
                        winner.poster_path = movie_detail.poster_url
                        winner.backdrop_path = movie_detail.backdrop_url
                        winner.imdb_id = movie_detail.imdb_id or (
                            nfo_data.imdb_id if nfo_data else winner.imdb_id
                        )
                    elif winner.item_type == "Series" and series_detail is not None:
                        winner.title = series_detail.title
                        winner.original_title = series_detail.original_title
                        winner.sort_title = series_detail.title.lower()
                        winner.overview = series_detail.overview or (
                            nfo_data.overview if nfo_data else None
                        )
                        winner.year = series_detail.year or (nfo_data.year if nfo_data else None)
                        winner.premiere_date = series_detail.premiere_date
                        if series_detail.runtime_ticks is not None:
                            winner.runtime_ticks = series_detail.runtime_ticks
                            winner.runtime_source = "tmdb"
                        elif nfo_data is not None and nfo_data.runtime_ticks is not None:
                            winner.runtime_ticks = nfo_data.runtime_ticks
                            winner.runtime_source = "nfo"
                        winner.community_rating = series_detail.community_rating
                        winner.official_rating = series_detail.official_rating or (
                            nfo_data.official_rating if nfo_data else None
                        )
                        genres = series_detail.genres or (nfo_data.genres if nfo_data else [])
                        winner.genres_json = json.dumps(genres, ensure_ascii=False)
                        winner.people_json = (
                            json.dumps(series_detail.people, ensure_ascii=False)
                            if series_detail.people
                            else None
                        )
                        winner.poster_path = series_detail.poster_url
                        winner.backdrop_path = series_detail.backdrop_url
                        winner.imdb_id = series_detail.imdb_id or (
                            nfo_data.imdb_id if nfo_data else winner.imdb_id
                        )

                        # Hydrate Seasons and Episodes
                        db_seasons = (
                            await session.scalars(
                                select(MediaItem).where(
                                    MediaItem.series_id == winner.id,
                                    MediaItem.item_type == "Season",
                                )
                            )
                        ).all()
                        for s_row in db_seasons:
                            if s_row.season_number is None:
                                continue
                            s_detail = season_details.get(s_row.season_number)
                            if s_detail is None:
                                continue
                            s_row.title = s_detail.name or f"第 {s_row.season_number} 季"
                            s_row.overview = s_detail.overview
                            s_row.poster_path = s_detail.poster_url or series_detail.poster_url
                            s_row.premiere_date = s_detail.air_date
                            s_row.match_source = match_source
                            s_row.image_tag = new_uuid32()[:12]

                        ep_lookup: dict[tuple[int, int], Any] = {}
                        for s_num, s_detail in season_details.items():
                            for ep_d in s_detail.episodes:
                                ep_lookup[(s_num, ep_d.episode_number)] = ep_d

                        db_episodes = (
                            await session.scalars(
                                select(MediaItem).where(
                                    MediaItem.series_id == winner.id,
                                    MediaItem.item_type == "Episode",
                                )
                            )
                        ).all()
                        for ep_row in db_episodes:
                            if ep_row.season_number is None or ep_row.episode_number is None:
                                continue
                            ep_d = ep_lookup.get((ep_row.season_number, ep_row.episode_number))
                            if ep_d is None:
                                continue
                            if ep_d.name:
                                ep_row.title = ep_d.name
                            ep_row.overview = ep_d.overview
                            ep_row.premiere_date = ep_d.air_date
                            rt = ep_d.runtime_ticks or series_detail.runtime_ticks
                            if rt is not None:
                                ep_row.runtime_ticks = rt
                                ep_row.runtime_source = "tmdb"
                            ep_row.still_path = ep_d.still_url
                            ep_row.community_rating = ep_d.vote_average
                            ep_row.match_source = match_source
                            ep_row.image_tag = new_uuid32()[:12]

                await self._upsert_directory_cache(
                    session,
                    ctx=ctx,
                    tmdb_id=tmdb_id,
                    match_source=match_source,
                    excluded_item_id=merged_from_id,
                )

                await session.commit()
                return ScrapeItemOutcome(
                    item_id=winner.id,
                    merged=merged,
                    winner_item_id=winner.id,
                    merged_from_item_id=merged_from_id,
                    succeeded=True,
                )

    async def _fetch_details_and_seasons(
        self,
        *,
        tmdb_client: TmdbClient,
        cfg: ScraperRuntimeConfig,
        item_type: Literal["Movie", "Series"],
        tmdb_id: int,
        season_numbers: list[int],
    ) -> tuple[TmdbMovieDetail | None, TmdbSeriesDetail | None, dict[int, TmdbSeasonDetail]]:
        if item_type == "Movie":
            m_detail = await tmdb_client.get_movie_details(
                tmdb_id,
                language=cfg.tmdb_language,
                fallback_en=cfg.tmdb_fallback_en,
            )
            return m_detail, None, {}

        s_detail = await tmdb_client.get_tv_details(
            tmdb_id,
            language=cfg.tmdb_language,
            fallback_en=cfg.tmdb_fallback_en,
        )
        seasons_map: dict[int, TmdbSeasonDetail] = {}
        for s_num in season_numbers:
            try:
                seasons_map[s_num] = await tmdb_client.get_tv_season_details(
                    tmdb_id,
                    s_num,
                    language=cfg.tmdb_language,
                    fallback_en=cfg.tmdb_fallback_en,
                )
            except TmdbError as exc:
                if exc.status_code == 404:
                    logger.debug(
                        "TMDB season not found for tmdb_id=%d season=%d", tmdb_id, s_num
                    )
                    continue
                raise
        return None, s_detail, seasons_map

    async def _record_scrape_failure(self, item_id: str, error_msg: str) -> None:
        async with self._session_factory() as session:
            item = await session.get(MediaItem, item_id)
            if item is not None:
                item.scrape_attempted_at = utcnow()
                item.scrape_error = error_msg[:500]
                await session.commit()

    async def _load_ready_config(self) -> ScraperRuntimeConfig:
        async with self._session_factory() as session:
            cfg = await load_scraper_config(session, self._cipher)
        if not cfg.tmdb_enabled:
            raise ScraperConfigError("请先在系统设置中启用 TMDB 刮削")
        if not cfg.tmdb_credential:
            raise ScraperConfigError("请先在系统设置中配置 TMDB 凭据")
        return cfg

    async def scrape_item(
        self,
        item_id: str,
        *,
        force: bool = False,
        raise_on_auth_error: bool = False,
        use_dir_cache: bool = True,
        tmdb_client: TmdbClient | None = None,
    ) -> ScrapeItemOutcome:
        """Execute 3-layer funnel scrape for a single top-level Movie or Series."""
        cfg = await self._load_ready_config()

        async with self._session_factory() as session:
            ctx = await self._load_item_context(session, item_id)
            if ctx.metadata_locked and not force:
                raise ScraperConflictError("该条目已锁定元数据，如需重刮请先解锁或传 force=true")
            if ctx.metadata_locked and force:
                item_obj = await session.get(MediaItem, item_id)
                if item_obj is not None:
                    item_obj.metadata_locked = False
                    await session.commit()

        client_cm: Any = (
            contextlib.nullcontext(tmdb_client)
            if tmdb_client is not None
            else self.create_tmdb_client(cfg)
        )
        async with client_cm as active_client:
            try:
                tmdb_id, match_source, nfo_data, err_msg = await self._identify_item(
                    ctx,
                    cfg,
                    active_client,
                    force=force,
                    use_dir_cache=use_dir_cache,
                )
            except TmdbError as exc:
                await self._record_scrape_failure(item_id, str(exc))
                if raise_on_auth_error and exc.is_auth_error:
                    raise
                return ScrapeItemOutcome(
                    item_id=item_id,
                    merged=False,
                    winner_item_id=item_id,
                    merged_from_item_id=None,
                    succeeded=False,
                )

            if tmdb_id is None:
                await self._record_scrape_failure(
                    item_id, err_msg or "未在 TMDB 找到匹配条目"
                )
                return ScrapeItemOutcome(
                    item_id=item_id,
                    merged=False,
                    winner_item_id=item_id,
                    merged_from_item_id=None,
                    succeeded=False,
                )

            # Include any seasons from an existing duplicate Series before fetching season details
            all_season_nums = set(ctx.season_numbers)
            if ctx.item_type == "Series":
                async with self._session_factory() as session:
                    dup_series_id = await session.scalar(
                        select(MediaItem.id).where(
                            MediaItem.library_id == ctx.library_id,
                            MediaItem.item_type == "Series",
                            MediaItem.id != ctx.item_id,
                            (MediaItem.tmdb_id == tmdb_id)
                            | (MediaItem.match_key == f"tmdb:{tmdb_id}"),
                        )
                    )
                    if dup_series_id:
                        dup_seasons = (
                            await session.scalars(
                                select(MediaItem.season_number).where(
                                    MediaItem.series_id == dup_series_id,
                                    MediaItem.item_type.in_(("Season", "Episode")),
                                    MediaItem.season_number.is_not(None),
                                )
                            )
                        ).all()
                        all_season_nums.update(s for s in dup_seasons if s is not None)

            try:
                movie_detail, series_detail, season_details = await self._fetch_details_and_seasons(
                    tmdb_client=active_client,
                    cfg=cfg,
                    item_type=ctx.item_type,
                    tmdb_id=tmdb_id,
                    season_numbers=sorted(all_season_nums),
                )
            except TmdbError as exc:
                await self._record_scrape_failure(item_id, str(exc))
                if raise_on_auth_error and exc.is_auth_error:
                    raise
                return ScrapeItemOutcome(
                    item_id=item_id,
                    merged=False,
                    winner_item_id=item_id,
                    merged_from_item_id=None,
                    succeeded=False,
                )

        return await self._apply_tmdb_hydration(
            ctx=ctx,
            tmdb_id=tmdb_id,
            match_source=match_source,
            movie_detail=movie_detail,
            series_detail=series_detail,
            season_details=season_details,
            nfo_data=nfo_data,
            lock_metadata=False if force else None,
            force=force,
        )

    async def override_tmdb(
        self,
        item_id: str,
        *,
        tmdb_id: int,
        lock_metadata: bool = True,
    ) -> ScrapeItemOutcome:
        """Manually bind a TMDB ID, hydrate metadata, cache dir (`manual`), and merge dupes."""
        if tmdb_id <= 0 or tmdb_id > 2_147_483_647:
            raise ValueError("tmdb_id 必须为正整数且不超过 2147483647")
        cfg = await self._load_ready_config()

        async with self._session_factory() as session:
            ctx = await self._load_item_context(session, item_id)
            all_season_nums = set(ctx.season_numbers)
            if ctx.item_type == "Series":
                dup_series_id = await session.scalar(
                    select(MediaItem.id).where(
                        MediaItem.library_id == ctx.library_id,
                        MediaItem.item_type == "Series",
                        MediaItem.id != ctx.item_id,
                        (MediaItem.tmdb_id == tmdb_id)
                        | (MediaItem.match_key == f"tmdb:{tmdb_id}"),
                    )
                )
                if dup_series_id:
                    dup_seasons = (
                        await session.scalars(
                            select(MediaItem.season_number).where(
                                MediaItem.series_id == dup_series_id,
                                MediaItem.item_type.in_(("Season", "Episode")),
                                MediaItem.season_number.is_not(None),
                            )
                        )
                    ).all()
                    all_season_nums.update(s for s in dup_seasons if s is not None)

        async with self.create_tmdb_client(cfg) as tmdb_client:
            try:
                movie_detail, series_detail, season_details = await self._fetch_details_and_seasons(
                    tmdb_client=tmdb_client,
                    cfg=cfg,
                    item_type=ctx.item_type,
                    tmdb_id=tmdb_id,
                    season_numbers=sorted(all_season_nums),
                )
            except TmdbError as exc:
                if exc.status_code == 404:
                    raise ScraperNotFoundError(f"TMDB 条目不存在: {tmdb_id}") from exc
                raise

        return await self._apply_tmdb_hydration(
            ctx=ctx,
            tmdb_id=tmdb_id,
            match_source="manual",
            movie_detail=movie_detail,
            series_detail=series_detail,
            season_details=season_details,
            nfo_data=None,
            lock_metadata=lock_metadata,
        )

    async def start_library_scrape(
        self,
        library_id: str,
        *,
        force: bool = False,
    ) -> tuple[ScrapeTask, str]:
        """Create a ScrapeTask and launch background batch scraping for `library_id`."""
        await self._load_ready_config()
        lock = self._get_library_lock(library_id)
        if library_id in self._reserved_libraries or lock.locked():
            raise ScraperConflictError("该媒体库已有刮削任务正在运行中")

        self._reserved_libraries.add(library_id)
        try:
            async with self._session_factory() as session:
                lib = await session.get(Library, library_id)
                if lib is None:
                    raise ScraperNotFoundError(f"媒体库不存在: {library_id}")
                active = await session.scalar(
                    select(ScrapeTask)
                    .where(
                        ScrapeTask.library_id == library_id,
                        ScrapeTask.status.in_(("pending", "running")),
                    )
                    .limit(1)
                )
                if active is not None:
                    raise ScraperConflictError("该媒体库已有刮削任务正在运行中")

                task = ScrapeTask(
                    library_id=library_id,
                    status="pending",
                    total_items=0,
                    processed_items=0,
                    succeeded_items=0,
                    failed_items=0,
                    skipped_locked_items=0,
                    started_at=utcnow(),
                )
                session.add(task)
                await session.commit()
                await session.refresh(task)
                task_id = task.id
                lib_name = lib.name
        except BaseException:
            self._reserved_libraries.discard(library_id)
            raise

        async def _runner() -> None:
            try:
                async with lock:
                    await self._run_library_scrape(library_id, task_id, force=force)
            except asyncio.CancelledError:
                await asyncio.shield(
                    self._mark_task_failed(task_id, "Scrape task cancelled")
                )
                raise
            except BaseException as exc:
                logger.exception("Library scrape task %s failed", task_id)
                await self._mark_task_failed(task_id, str(exc))
            finally:
                self._reserved_libraries.discard(library_id)

        try:
            bg_task = asyncio.create_task(_runner())
        except BaseException:
            self._reserved_libraries.discard(library_id)
            await self._mark_task_failed(task_id, "Failed to schedule background scrape task")
            raise

        self._background_tasks.add(bg_task)
        bg_task.add_done_callback(self._background_tasks.discard)
        return task, lib_name

    async def maybe_trigger_auto_scrape(self, library_id: str) -> bool:
        """Trigger a library scrape after scan if `auto_scrape_on_scan` & TMDB are enabled."""
        async with self._session_factory() as session:
            cfg = await load_scraper_config(session, self._cipher)
        if not (cfg.auto_scrape_on_scan and cfg.is_tmdb_ready):
            return False
        try:
            await self.start_library_scrape(library_id, force=False)
            return True
        except (ScraperConfigError, ScraperConflictError, ScraperNotFoundError):
            return False

    async def _run_library_scrape(
        self,
        library_id: str,
        task_id: str,
        *,
        force: bool,
    ) -> None:
        async with self._session_factory() as session:
            task = await session.get(ScrapeTask, task_id)
            if task is None:
                return
            all_items = (
                await session.scalars(
                    select(MediaItem)
                    .where(
                        MediaItem.library_id == library_id,
                        MediaItem.item_type.in_(("Movie", "Series")),
                    )
                    .order_by(MediaItem.date_added.asc(), MediaItem.id.asc())
                )
            ).all()

            if force:
                skipped_locked = 0
                targets = [item.id for item in all_items]
            else:
                skipped_locked = sum(1 for item in all_items if item.metadata_locked)
                targets = [
                    item.id
                    for item in all_items
                    if not item.metadata_locked and item.tmdb_id is None
                ]

            task.status = "running"
            task.total_items = len(targets)
            task.skipped_locked_items = skipped_locked
            task.started_at = utcnow()
            await session.commit()

        processed = 0
        succeeded = 0
        failed = 0
        consecutive_auth_errors = 0
        aborted_msg: str | None = None

        cfg = await self._load_ready_config()
        async with self.create_tmdb_client(cfg) as shared_client:
            for target_id in targets:
                async with self._session_factory() as session:
                    exists = await session.get(MediaItem, target_id)
                    if exists is None:
                        # Previously merged away during this batch
                        processed += 1
                        task = await session.get(ScrapeTask, task_id)
                        if task is not None:
                            task.processed_items = processed
                            await session.commit()
                        continue

                try:
                    outcome = await self.scrape_item(
                        target_id,
                        force=force,
                        raise_on_auth_error=True,
                        tmdb_client=shared_client,
                    )
                    consecutive_auth_errors = 0
                    if outcome.succeeded:
                        succeeded += 1
                    else:
                        failed += 1
                except ScraperConflictError:
                    skipped_locked += 1
                    consecutive_auth_errors = 0
                except TmdbError as exc:
                    failed += 1
                    if exc.is_auth_error:
                        consecutive_auth_errors += 1
                    else:
                        consecutive_auth_errors = 0
                except Exception as exc:
                    logger.warning("Unexpected error scraping item %s: %s", target_id, exc)
                    await self._record_scrape_failure(target_id, str(exc))
                    failed += 1
                    consecutive_auth_errors = 0

                processed += 1
                if consecutive_auth_errors >= _AUTH_CIRCUIT_BREAKER_THRESHOLD:
                    aborted_msg = "TMDB 凭据鉴权连续失败（401/403），已触发熔断停止批量刮削"

                async with self._session_factory() as session:
                    task = await session.get(ScrapeTask, task_id)
                    if task is not None:
                        task.processed_items = processed
                        task.succeeded_items = succeeded
                        task.failed_items = failed
                        task.skipped_locked_items = skipped_locked
                        if aborted_msg:
                            task.status = "failed"
                            task.error_message = aborted_msg
                            task.finished_at = utcnow()
                        await session.commit()

                if aborted_msg:
                    return

        async with self._session_factory() as session:
            task = await session.get(ScrapeTask, task_id)
            if task is not None and task.status in {"pending", "running"}:
                task.status = "succeeded"
                task.processed_items = processed
                task.succeeded_items = succeeded
                task.failed_items = failed
                task.skipped_locked_items = skipped_locked
                task.finished_at = utcnow()
                await session.commit()
