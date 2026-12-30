"""Three-layer metadata scraping orchestrator (NFO/rules -> LLM -> TMDB) & batch worker."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import posixpath
import re
from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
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
from cloudemby.db.session import run_with_sqlite_retry
from cloudemby.providers.base import DriveError, DriveFileRef
from cloudemby.providers.factory import DriveAccountSnapshot, create_managed_provider
from cloudemby.scanner.parser import (
    parse_media_path,
    resolve_movie_root_dir,
    resolve_series_root_dir,
)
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

_AUTH_CIRCUIT_BREAKER_THRESHOLD = 2
_MAX_TMDB_SEARCHES_PER_ITEM = 6
_MAX_NFO_PER_DIR = 2
_MAX_NFO_TOTAL_DOWNLOADS = 3
_MAX_SAMPLE_PATHS = 5
_CJK_CHAR_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_LATIN_ALNUM_RE = re.compile(r"[a-z0-9]")
_LATIN_ALPHA_RE = re.compile(r"[A-Za-z]")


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


def _compact_token(norm: str) -> str:
    return norm.replace(" ", "")


def _meets_min_substantive_length(norm: str) -> bool:
    compact = _compact_token(norm)
    if not compact:
        return False
    if len(_CJK_CHAR_RE.findall(compact)) >= 2:
        return True
    return len(_LATIN_ALNUM_RE.findall(compact)) >= 4


def _bigram_dice(a: str, b: str) -> float:
    if len(a) < 2 or len(b) < 2:
        return 0.0
    a_bg: dict[str, int] = {}
    for i in range(len(a) - 1):
        bg = a[i : i + 2]
        a_bg[bg] = a_bg.get(bg, 0) + 1
    b_bg: dict[str, int] = {}
    for i in range(len(b) - 1):
        bg = b[i : i + 2]
        b_bg[bg] = b_bg.get(bg, 0) + 1
    overlap = sum(min(cnt, b_bg.get(bg, 0)) for bg, cnt in a_bg.items())
    total = (len(a) - 1) + (len(b) - 1)
    return (2.0 * overlap / total) if total > 0 else 0.0


def _token_jaccard(a_norm: str, b_norm: str) -> float:
    a_toks = set(a_norm.split())
    b_toks = set(b_norm.split())
    if not a_toks or not b_toks:
        return 0.0
    return len(a_toks & b_toks) / len(a_toks | b_toks)


_SUBTITLE_SEGMENT_SPLIT_RE = re.compile(r"[：:·—]|(?:\s+-\s+)")


def _pair_title_score(ref_raw: str, cand_raw: str | None) -> int:
    if not cand_raw:
        return 0
    ref_norm = normalize_match_token(ref_raw)
    cand_norm = normalize_match_token(cand_raw)
    if not ref_norm or not cand_norm:
        return 0
    ref_compact = _compact_token(ref_norm)
    cand_compact = _compact_token(cand_norm)
    if ref_norm == cand_norm or (ref_compact and ref_compact == cand_compact):
        return 100

    best = 0
    # Exact match against a subtitle segment (e.g. `鬼怪` in `孤单又灿烂的神：鬼怪`)
    if _meets_min_substantive_length(ref_norm) and _SUBTITLE_SEGMENT_SPLIT_RE.search(cand_raw):
        for seg in _SUBTITLE_SEGMENT_SPLIT_RE.split(cand_raw):
            seg_compact = _compact_token(normalize_match_token(seg))
            if seg_compact and seg_compact == ref_compact:
                best = max(best, 75)
                break

    if ref_compact and cand_compact:
        if len(ref_compact) <= len(cand_compact):
            shorter_c, longer_c, shorter_n = ref_compact, cand_compact, ref_norm
        else:
            shorter_c, longer_c, shorter_n = cand_compact, ref_compact, cand_norm
        if _meets_min_substantive_length(shorter_n) and shorter_c in longer_c:
            ratio = len(shorter_c) / len(longer_c)
            best = max(best, max(45, min(80, int(round(45 + ratio * 35)))))

    if best > 0:
        return best

    if not (_meets_min_substantive_length(ref_norm) and _meets_min_substantive_length(cand_norm)):
        return 0
    sim = max(
        _bigram_dice(ref_compact, cand_compact),
        _token_jaccard(ref_norm, cand_norm),
        SequenceMatcher(None, ref_compact, cand_compact).ratio(),
    )
    if sim >= 0.45:
        return int(sim * 75)
    return 0


def _is_primarily_latin(text: str) -> bool:
    if not text:
        return False
    return len(_CJK_CHAR_RE.findall(text)) == 0 and len(_LATIN_ALPHA_RE.findall(text)) >= 2


def _extract_middle_dot_prefix(title: str) -> str | None:
    if "·" not in title:
        return None
    head, tail = title.split("·", 1)
    head = head.strip()
    tail = tail.strip()
    if len(_CJK_CHAR_RE.findall(head)) >= 2 and len(_CJK_CHAR_RE.findall(tail)) >= 2:
        return head
    return None


def _dedupe_titles(titles: Sequence[str | None]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in titles:
        if not raw:
            continue
        cleaned = raw.strip()
        if not cleaned:
            continue
        key = normalize_match_token(cleaned) or cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
    return result


def _score_best_candidate(
    candidates: list[TmdbCandidate],
    query_title: str,
    target_year: int | None,
    *,
    reference_titles: Sequence[str] | None = None,
    year_is_season_year: bool = False,
    min_title_score: int = 35,
    exact_year_min_title_score: int | None = None,
) -> tuple[TmdbCandidate, int, int] | None:
    if not candidates:
        return None

    refs = _dedupe_titles([query_title, *(reference_titles or ())])
    if not refs:
        return None

    raw_title_scores: list[int] = []
    orig_norms: list[str] = []
    for cand in candidates:
        t_score = 0
        for ref in refs:
            s_title = _pair_title_score(ref, cand.title)
            s_orig = _pair_title_score(ref, cand.original_title)
            t_score = max(t_score, s_title, s_orig)
        raw_title_scores.append(t_score)
        orig_norms.append(normalize_match_token(cand.original_title or ""))

    # Same-work TMDB duplicate protection: if two candidates share the exact same
    # original_title and year (±1), propagate the highest title_score across the group
    # so a 2-vote duplicate under an alternate translation never beats the canonical entry.
    effective_title_scores = list(raw_title_scores)
    for i, orig_i in enumerate(orig_norms):
        if not orig_i:
            continue
        yi = candidates[i].year
        for j, orig_j in enumerate(orig_norms):
            if i == j or orig_j != orig_i:
                continue
            yj = candidates[j].year
            if yi is not None and yj is not None and abs(yi - yj) > 1:
                continue
            if raw_title_scores[j] > effective_title_scores[i]:
                effective_title_scores[i] = raw_title_scores[j]

    best_cand: TmdbCandidate | None = None
    best_title_score = -1
    best_total_score = -10_000
    best_rank: tuple[int, int, int] = (-10_000, -1, -10_000)

    for idx, cand in enumerate(candidates):
        title_score = effective_title_scores[idx]

        year_score = 0
        exact_year_hit = False
        if target_year is not None and cand.year is not None:
            if year_is_season_year:
                if cand.year == target_year:
                    year_score = 20
                    exact_year_hit = True
                elif cand.year < target_year and (target_year - cand.year) <= 6:
                    year_score = 10
                elif cand.year > target_year + 1:
                    year_score = -30
            else:
                diff = abs(cand.year - target_year)
                if diff == 0:
                    year_score = 30
                    exact_year_hit = True
                elif diff == 1:
                    year_score = 15
                elif diff == 2:
                    year_score = 0
                elif diff > 3:
                    year_score = -30

        required_title = (
            exact_year_min_title_score
            if (exact_year_hit and exact_year_min_title_score is not None)
            else min_title_score
        )
        base_score = title_score + year_score
        if title_score < required_title or base_score <= 0:
            continue

        # Authority bonus (bounded log scale) only after clearing the title confidence gate
        vote_bonus = (
            min(25, int(math.log10(cand.vote_count + 1) * 7)) if cand.vote_count > 0 else 0
        )
        pop_bonus = (
            min(10, int(math.log10(cand.popularity + 1.0) * 6)) if cand.popularity > 0 else 0
        )
        total_score = base_score + vote_bonus + pop_bonus

        rank = (total_score, title_score, -idx)
        if rank > best_rank:
            best_rank = rank
            best_cand = cand
            best_title_score = title_score
            best_total_score = total_score

    if best_cand is None:
        return None
    return best_cand, best_title_score, best_total_score


def _select_best_candidate(
    candidates: list[TmdbCandidate],
    query_title: str,
    target_year: int | None,
    *,
    reference_titles: Sequence[str] | None = None,
    year_is_season_year: bool = False,
    min_title_score: int = 35,
) -> TmdbCandidate | None:
    scored = _score_best_candidate(
        candidates,
        query_title,
        target_year,
        reference_titles=reference_titles,
        year_is_season_year=year_is_season_year,
        min_title_score=min_title_score,
    )
    return scored[0] if scored is not None else None


_NOISE_ALIAS_QUERY_RE = re.compile(
    r"^(?:sample|test|temp|tmp|unknown|untitled|video|movie|show|tv|series|episode|"
    r"disc\s*\d+|cd\s*\d+|part\s*\d+|测试|新建文件夹|未命名)$",
    re.IGNORECASE,
)


def _is_valid_alias_query(query: str) -> bool:
    norm = normalize_match_token(query)
    if not _meets_min_substantive_length(norm):
        return False
    compact = _compact_token(norm)
    if compact.isdigit():
        return False
    return not _NOISE_ALIAS_QUERY_RE.fullmatch(norm)


def _pick_exact_year_alias_candidate(
    candidates: list[TmdbCandidate],
    query: str,
    target_year: int | None,
) -> TmdbCandidate | None:
    if target_year is None or not candidates or not _is_valid_alias_query(query):
        return None
    if len(candidates) <= 3 and candidates[0].year == target_year:
        exact_year_matches = [c for c in candidates if c.year == target_year]
        if len(exact_year_matches) == 1:
            return candidates[0]
    return None


class _SearchBudget:
    __slots__ = ("remaining",)

    def __init__(self, remaining: int = _MAX_TMDB_SEARCHES_PER_ITEM) -> None:
        self.remaining = remaining

    def consume(self) -> bool:
        if self.remaining <= 0:
            return False
        self.remaining -= 1
        return True


def _pick_sample_paths(
    rows: Sequence[tuple[str, str, bool]],
    mount_root: str,
    *,
    limit: int = _MAX_SAMPLE_PATHS,
) -> list[str]:
    if not rows:
        return []
    available_rows = [r for r in rows if r[2]]
    pool = available_rows if available_rows else list(rows)
    norm_root = normalize_drive_path(mount_root)

    def _to_rel(raw_path: str) -> str:
        norm = normalize_drive_path(raw_path)
        if norm_root != "/" and norm.startswith(norm_root + "/"):
            return norm[len(norm_root) :].lstrip("/")
        return norm.lstrip("/")

    selected: list[str] = []
    seen_dirs: set[str] = set()
    seen_paths: set[str] = set()

    # Pass 1: one representative file per distinct parent_dir_path
    for f_path, p_dir, _avail in pool:
        norm_dir = normalize_drive_path(p_dir)
        rel = _to_rel(f_path)
        if not rel or norm_dir in seen_dirs or rel in seen_paths:
            continue
        seen_dirs.add(norm_dir)
        seen_paths.add(rel)
        selected.append(rel)
        if len(selected) >= limit:
            return selected

    # Pass 2: fill remaining slots with additional distinct paths
    for f_path, _p_dir, _avail in pool:
        rel = _to_rel(f_path)
        if not rel or rel in seen_paths:
            continue
        seen_paths.add(rel)
        selected.append(rel)
        if len(selected) >= limit:
            break
    return selected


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
    movie_root_dir: str | None
    mount_root: str
    mount_roots: set[str]
    season_numbers: list[int]
    sample_paths: list[str]
    was_previously_scraped: bool = False


def _build_dir_candidates(ctx: _ItemScrapeContext) -> list[str]:
    """Build deduplicated dirs from logical root down to item_dir, strictly below mount_root."""
    if not ctx.item_dir:
        return []
    norm_item = normalize_drive_path(ctx.item_dir)
    raw_root = ctx.series_dir if ctx.item_type == "Series" else ctx.movie_root_dir
    norm_root = normalize_drive_path(raw_root) if raw_root else norm_item

    if norm_item == norm_root:
        chain = [norm_root]
    elif norm_root != "/" and norm_item.startswith(norm_root + "/"):
        chain = []
        cur = norm_item
        for _ in range(16):
            chain.append(cur)
            if cur == norm_root:
                break
            parent = parent_drive_path(cur)
            if parent == cur:
                break
            cur = parent
        chain.reverse()
    else:
        chain = [norm_root, norm_item]

    result: list[str] = []
    seen: set[str] = set()
    for cand in chain:
        norm = normalize_drive_path(cand)
        if norm == "/" or norm == ctx.mount_root or norm in ctx.mount_roots:
            continue
        if norm not in seen:
            seen.add(norm)
            result.append(norm)
    return result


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
        async def _do_write() -> None:
            async with self._session_factory() as session:
                task = await session.get(ScrapeTask, task_id)
                if task is not None and task.status in {"pending", "running"}:
                    task.status = "failed"
                    task.error_message = error_message[:1000]
                    task.finished_at = utcnow()
                    await session.commit()

        await run_with_sqlite_retry(_do_write)

    def create_tmdb_client(self, cfg: ScraperRuntimeConfig) -> TmdbClient:
        return TmdbClient(
            auth_mode=cfg.tmdb_auth_mode,
            credential=cfg.tmdb_credential,
            base_url=self._tmdb_base_url,
            rate_limiter=self._tmdb_rate_limiter,
        )

    def create_llm_client(self, cfg: ScraperRuntimeConfig) -> OpenAICompatibleLlmClient:
        return OpenAICompatibleLlmClient(
            base_url=cfg.llm_base_url,
            api_key=cfg.llm_api_key,
            model=cfg.llm_model,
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
        sample_rows: list[tuple[str, str, bool]] = []
        if item.item_type == "Movie":
            primary_file = await session.scalar(
                select(MediaFile)
                .where(MediaFile.media_item_id == item.id)
                .order_by(MediaFile.is_available.desc(), MediaFile.id.asc())
                .limit(1)
            )
            m_sample_rows = (
                await session.execute(
                    select(
                        MediaFile.file_path,
                        MediaFile.parent_dir_path,
                        MediaFile.is_available,
                    )
                    .where(MediaFile.media_item_id == item.id)
                    .order_by(MediaFile.is_available.desc(), MediaFile.id.asc())
                    .limit(20)
                )
            ).all()
            sample_rows = [(r[0], r[1], bool(r[2])) for r in m_sample_rows]
        else:
            season_nums_a = (
                await session.scalars(
                    select(MediaItem.season_number).where(
                        MediaItem.series_id == item.id,
                        MediaItem.item_type == "Season",
                        MediaItem.season_number.is_not(None),
                    )
                )
            ).all()
            season_nums_b = (
                await session.scalars(
                    select(MediaItem.season_number).where(
                        MediaItem.series_id == item.id,
                        MediaItem.item_type == "Episode",
                        MediaItem.season_number.is_not(None),
                    )
                )
            ).all()
            season_numbers = sorted(
                {s for s in season_nums_a if s is not None}
                | {s for s in season_nums_b if s is not None}
            )
            primary_file = await session.scalar(
                select(MediaFile)
                .join(MediaItem, MediaFile.media_item_id == MediaItem.id)
                .where(
                    MediaItem.series_id == item.id,
                    MediaItem.item_type == "Episode",
                )
                .order_by(MediaFile.is_available.desc(), MediaFile.id.asc())
                .limit(1)
            )
            s_sample_rows = (
                await session.execute(
                    select(
                        MediaFile.file_path,
                        MediaFile.parent_dir_path,
                        MediaFile.is_available,
                    )
                    .join(MediaItem, MediaFile.media_item_id == MediaItem.id)
                    .where(
                        MediaItem.series_id == item.id,
                        MediaItem.item_type == "Episode",
                    )
                    .order_by(
                        MediaFile.is_available.desc(),
                        MediaItem.season_number.asc(),
                        MediaFile.id.asc(),
                    )
                )
            ).all()
            sample_rows = [(r[0], r[1], bool(r[2])) for r in s_sample_rows]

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
        movie_root_dir = item_dir
        if item.item_type == "Series" and item_dir and item_dir != "/":
            series_dir = resolve_series_root_dir(item_dir, mount_root)
        elif item.item_type == "Movie" and item_dir and item_dir != "/":
            movie_root_dir = resolve_movie_root_dir(item_dir, mount_root)

        sample_paths = _pick_sample_paths(sample_rows, mount_root)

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
            movie_root_dir=movie_root_dir,
            mount_root=mount_root,
            mount_roots=mount_roots,
            season_numbers=season_numbers,
            sample_paths=sample_paths,
            was_previously_scraped=item.tmdb_id is not None,
        )

    async def _try_read_nfo_from_drive(
        self,
        ctx: _ItemScrapeContext,
    ) -> ParsedNfoData | None:
        if not ctx.drive_account_id or not ctx.item_dir:
            return None

        dir_candidates = _build_dir_candidates(ctx)
        if not dir_candidates:
            return None

        account_snapshot: DriveAccountSnapshot | None = None
        selected_entries: list[dict[str, Any]] = []
        seen_entry_paths: set[str] = set()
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
                dir_kept = 0
                for entry in ordered:
                    ext_id = str(entry.get("external_id") or "")
                    path = str(entry.get("path") or "")
                    if not ext_id or not path or path in seen_entry_paths:
                        continue
                    raw_size = entry.get("size")
                    if (
                        isinstance(raw_size, int)
                        and not isinstance(raw_size, bool)
                        and raw_size > MAX_NFO_BYTES
                    ):
                        logger.debug("Skipping oversized NFO %s (%d bytes)", path, raw_size)
                        continue
                    seen_entry_paths.add(path)
                    selected_entries.append(entry)
                    dir_kept += 1
                    if dir_kept >= _MAX_NFO_PER_DIR:
                        break

        if account_snapshot is None or not selected_entries:
            return None

        accepted_types: set[str | None] = (
            {"movie", None} if ctx.item_type == "Movie" else {"tv", None}
        )
        provider = await create_managed_provider(
            self._session_factory,
            self._cipher,
            account_snapshot,
            mock_stream_url=self._mock_stream_url,
        )
        try:
            downloads_attempted = 0
            for entry in selected_entries:
                if downloads_attempted >= _MAX_NFO_TOTAL_DOWNLOADS:
                    break
                ext_id = str(entry.get("external_id") or "")
                path = str(entry.get("path") or "")
                if not ext_id or not path:
                    continue
                file_ref = DriveFileRef(
                    external_id=ext_id,
                    path=path,
                    pick_code=entry.get("pick_code"),
                )
                downloads_attempted += 1
                try:
                    raw_bytes = await provider.download_file(file_ref, max_bytes=MAX_NFO_BYTES)
                except (DriveError, ValueError) as exc:
                    logger.debug("Skipping unreadable NFO %s: %s", path, exc)
                    continue
                try:
                    parsed = parse_nfo_bytes(raw_bytes)
                except NfoSecurityError as exc:
                    logger.warning("Rejected unsafe NFO XML %s: %s", path, exc)
                    return None
                except ValueError as exc:
                    logger.debug("Skipping malformed NFO %s: %s", path, exc)
                    continue
                if parsed.media_type not in accepted_types:
                    logger.debug(
                        "Discarding mismatched NFO %s (media_type=%r, expected for %s)",
                        path,
                        parsed.media_type,
                        ctx.item_type,
                    )
                    continue
                return parsed
        finally:
            await provider.aclose()

        return None

    async def _lookup_directory_cache(
        self,
        ctx: _ItemScrapeContext,
    ) -> tuple[int, str] | None:
        if not ctx.drive_account_id or not ctx.item_dir:
            return None
        dir_candidates = _build_dir_candidates(ctx)
        if not dir_candidates:
            return None

        async with self._session_factory() as session:
            for cand_dir in dir_candidates:
                row = await session.scalar(
                    select(ScrapeDirectoryCache).where(
                        ScrapeDirectoryCache.drive_account_id == ctx.drive_account_id,
                        ScrapeDirectoryCache.dir_path_hash == sha256_hex(cand_dir),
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
        llm_client: OpenAICompatibleLlmClient | None = None,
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

        # Layer 1b: Sidecar .nfo (via defusedxml, media_type validated)
        nfo_data = await self._try_read_nfo_from_drive(ctx)
        if nfo_data is not None and nfo_data.tmdb_id is not None:
            return nfo_data.tmdb_id, "nfo", nfo_data, None

        # Layer 1c: Filename / directory rules + TMDB confidence-gated search
        query_title = ctx.title
        query_year = ctx.year
        year_is_season_year = False
        filename_title: str | None = None
        if ctx.file_path:
            ctype = "tvshows" if ctx.item_type == "Series" else "movies"
            parsed = parse_media_path(
                ctx.file_path,
                collection_type=ctype,
                mount_root=ctx.mount_root,
            )
            if ctx.item_type == "Series":
                query_title = parsed.series_title or ctx.title
                query_year = (
                    parsed.series_year
                    if (
                        parsed.series_year is not None
                        or (force and ctx.was_previously_scraped)
                    )
                    else ctx.year
                )
                year_is_season_year = bool(parsed.year_is_season_year)
                filename_title = parsed.filename_title
            else:
                query_title = parsed.title or ctx.title
                query_year = (
                    parsed.year
                    if (parsed.year is not None or (force and ctx.was_previously_scraped))
                    else ctx.year
                )

        if nfo_data is not None:
            if nfo_data.title:
                query_title = nfo_data.title
            if nfo_data.year is not None:
                query_year = nfo_data.year
                year_is_season_year = False

        attempted_searches: set[tuple[str, int | None, str]] = set()
        search_results_cache: dict[tuple[str, int | None, str], list[TmdbCandidate]] = {}

        async def _call_tmdb_search(
            title: str,
            year: int | None,
            language: str,
            budget: _SearchBudget,
        ) -> list[TmdbCandidate] | None:
            key = (normalize_match_token(title) or title.casefold(), year, language)
            if key in attempted_searches:
                return search_results_cache.get(key, [])
            if not budget.consume():
                return None
            if ctx.item_type == "Movie":
                results = await tmdb_client.search_movies(title, year=year, language=language)
            else:
                results = await tmdb_client.search_tv(title, year=year, language=language)
            attempted_searches.add(key)
            search_results_cache[key] = results
            return results

        async def _search_tmdb_with_fallback(
            queries: Sequence[str],
            year: int | None,
            *,
            season_year: bool,
            reference_titles: Sequence[str],
            budget: _SearchBudget,
            allow_en_fallback: bool = False,
            min_title_score: int = 35,
            exact_year_min_title_score: int | None = None,
            allow_exact_year_alias_recall: bool = False,
        ) -> TmdbCandidate | None:
            alias_fallback: TmdbCandidate | None = None
            for q in queries:
                if budget.remaining <= 0:
                    break
                if year is not None and not season_year:
                    candidates = await _call_tmdb_search(q, year, cfg.tmdb_language, budget)
                    if candidates is None:
                        break
                    hit = _score_best_candidate(
                        candidates,
                        q,
                        year,
                        reference_titles=reference_titles,
                        year_is_season_year=False,
                        min_title_score=min_title_score,
                        exact_year_min_title_score=exact_year_min_title_score,
                    )
                    if hit is not None:
                        return hit[0]
                    if allow_exact_year_alias_recall and alias_fallback is None:
                        alias_fallback = _pick_exact_year_alias_candidate(candidates, q, year)

                    candidates_no_yr = await _call_tmdb_search(q, None, cfg.tmdb_language, budget)
                    if candidates_no_yr is None:
                        break
                    hit = _score_best_candidate(
                        candidates_no_yr,
                        q,
                        year,
                        reference_titles=reference_titles,
                        year_is_season_year=False,
                        min_title_score=min_title_score,
                        exact_year_min_title_score=exact_year_min_title_score,
                    )
                    if hit is not None:
                        return hit[0]
                else:
                    candidates = await _call_tmdb_search(q, None, cfg.tmdb_language, budget)
                    if candidates is None:
                        break
                    hit = _score_best_candidate(
                        candidates,
                        q,
                        year,
                        reference_titles=reference_titles,
                        year_is_season_year=season_year,
                        min_title_score=min_title_score,
                        exact_year_min_title_score=exact_year_min_title_score,
                    )
                    if hit is not None:
                        return hit[0]

                if (
                    allow_en_fallback
                    and cfg.tmdb_language != "en-US"
                    and _is_primarily_latin(q)
                    and budget.remaining > 0
                ):
                    en_cands = await _call_tmdb_search(q, None, "en-US", budget)
                    if en_cands is None:
                        break
                    hit = _score_best_candidate(
                        en_cands,
                        q,
                        year,
                        reference_titles=reference_titles,
                        year_is_season_year=season_year,
                        min_title_score=min_title_score,
                        exact_year_min_title_score=exact_year_min_title_score,
                    )
                    if hit is not None:
                        return hit[0]
            return alias_fallback

        total_budget = _SearchBudget(_MAX_TMDB_SEARCHES_PER_ITEM)
        layer1_raw_queries: list[str | None] = [query_title]
        if ctx.item_type == "Series" and filename_title:
            layer1_raw_queries.append(filename_title)
        if query_title and not cfg.is_llm_ready:
            dot_prefix = _extract_middle_dot_prefix(query_title)
            if dot_prefix:
                layer1_raw_queries.append(dot_prefix)
        layer1_queries = _dedupe_titles(layer1_raw_queries)
        layer1_refs = _dedupe_titles(
            [
                *layer1_queries,
                nfo_data.original_title if nfo_data else None,
                filename_title,
            ]
        )

        # When LLM is configured, reserve at least 3 search slots for Layer 2
        if cfg.is_llm_ready:
            l1_budget = _SearchBudget(min(3, total_budget.remaining))
        else:
            l1_budget = _SearchBudget(total_budget.remaining)
        l1_initial = l1_budget.remaining

        if layer1_queries:
            matched = await _search_tmdb_with_fallback(
                layer1_queries,
                query_year,
                season_year=year_is_season_year,
                reference_titles=layer1_refs,
                budget=l1_budget,
                allow_en_fallback=False,
                allow_exact_year_alias_recall=not cfg.is_llm_ready,
            )
            total_budget.remaining -= l1_initial - l1_budget.remaining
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
                llm_cm: Any = (
                    contextlib.nullcontext(llm_client)
                    if llm_client is not None
                    else self.create_llm_client(cfg)
                )
                async with llm_cm as llm:
                    llm_res = await llm.parse_media_path(
                        rel_path,
                        hint_type=hint_type,
                        sample_paths=ctx.sample_paths or None,
                        season_numbers=ctx.season_numbers if ctx.item_type == "Series" else None,
                    )
            except (LlmError, ValueError) as exc:
                return None, "filename", nfo_data, f"LLM 辅助解析失败：{exc}"

            llm_queries = _dedupe_titles(
                [llm_res.title, llm_res.original_title, *llm_res.search_queries]
            )[:5]
            llm_refs = _dedupe_titles(
                [
                    *llm_queries,
                    query_title,
                    nfo_data.original_title if nfo_data else None,
                    filename_title,
                ]
            )
            llm_match = await _search_tmdb_with_fallback(
                llm_queries,
                llm_res.year,
                season_year=False,
                reference_titles=llm_refs,
                budget=total_budget,
                allow_en_fallback=True,
                min_title_score=35,
                exact_year_min_title_score=25,
                allow_exact_year_alias_recall=True,
            )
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
        if ctx.item_type == "Series":
            raw_dir = ctx.series_dir
        else:
            cand_root = ctx.movie_root_dir
            if cand_root:
                norm_cand_root = normalize_drive_path(cand_root)
                if (
                    norm_cand_root != "/"
                    and norm_cand_root != ctx.mount_root
                    and norm_cand_root not in ctx.mount_roots
                ):
                    raw_dir = cand_root
                else:
                    raw_dir = ctx.item_dir
            else:
                raw_dir = ctx.item_dir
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

        # Detect flat/mixed directories hosting >= 2 distinct active Movies or Series,
        # while allowing stale mixed_directory rows to self-heal when only 1 active item remains.
        has_multiple_items = False
        if not is_root_or_mount:
            if ctx.item_type == "Movie":
                movie_rows = (
                    await session.execute(
                        select(MediaFile.media_item_id)
                        .join(MediaItem, MediaFile.media_item_id == MediaItem.id)
                        .where(
                            MediaFile.drive_account_id == ctx.drive_account_id,
                            MediaFile.is_available.is_(True),
                            MediaItem.library_id == ctx.library_id,
                            MediaItem.is_available.is_(True),
                            MediaFile.media_item_id.is_not(None),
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
                distinct_ids = {row[0] for row in movie_rows if row[0]}
            else:
                ep_rows = (
                    await session.execute(
                        select(MediaItem.series_id)
                        .join(MediaFile, MediaFile.media_item_id == MediaItem.id)
                        .where(
                            MediaFile.drive_account_id == ctx.drive_account_id,
                            MediaFile.is_available.is_(True),
                            MediaItem.library_id == ctx.library_id,
                            MediaItem.is_available.is_(True),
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
            if len(distinct_ids) == 0 and existing is not None:
                return
            if len(distinct_ids) >= 2:
                has_multiple_items = True

        if is_root_or_mount or has_multiple_items:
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

        async def _do_hydrate() -> ScrapeItemOutcome:
            async with self._session_factory() as session:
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
                    replace_stale_art = winner.tmdb_id != tmdb_id or is_manual or force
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
                                if s_row.season_number == 0 and (
                                    not s_row.title
                                    or s_row.title.strip() in {"第 0 季", "Season 0"}
                                ):
                                    s_row.title = "特别篇"
                                if replace_stale_art:
                                    s_row.poster_path = series_detail.poster_url
                                else:
                                    s_row.poster_path = (
                                        s_row.poster_path or series_detail.poster_url
                                    )
                                s_row.match_source = match_source
                                s_row.image_tag = new_uuid32()[:12]
                                continue
                            if s_row.season_number == 0 and not s_detail.name:
                                s_row.title = "特别篇"
                            else:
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
                                if replace_stale_art:
                                    ep_row.still_path = None
                                if (
                                    ep_row.runtime_ticks is None
                                    and series_detail.runtime_ticks is not None
                                ):
                                    ep_row.runtime_ticks = series_detail.runtime_ticks
                                    ep_row.runtime_source = "tmdb"
                                ep_row.image_tag = new_uuid32()[:12]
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

        async with self._get_hydration_lock(ctx.library_id):
            return await run_with_sqlite_retry(_do_hydrate)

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
        async def _do_write() -> None:
            async with self._session_factory() as session:
                item = await session.get(MediaItem, item_id)
                if item is not None:
                    item.scrape_attempted_at = utcnow()
                    item.scrape_error = error_msg[:500]
                    await session.commit()

        await run_with_sqlite_retry(_do_write)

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
        llm_client: OpenAICompatibleLlmClient | None = None,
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
                    llm_client=llm_client,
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
        async def _init_task() -> tuple[list[str], int] | None:
            async with self._session_factory() as session:
                task = await session.get(ScrapeTask, task_id)
                if task is None:
                    return None
                all_items = (
                    await session.scalars(
                        select(MediaItem)
                        .where(
                            MediaItem.library_id == library_id,
                            MediaItem.item_type.in_(("Movie", "Series")),
                            MediaItem.is_available.is_(True),
                        )
                        .order_by(MediaItem.date_added.asc(), MediaItem.id.asc())
                    )
                ).all()

                if force:
                    skipped = 0
                    item_ids = [item.id for item in all_items]
                else:
                    skipped = sum(1 for item in all_items if item.metadata_locked)
                    item_ids = [
                        item.id
                        for item in all_items
                        if not item.metadata_locked and item.tmdb_id is None
                    ]

                task.status = "running"
                task.total_items = len(item_ids)
                task.skipped_locked_items = skipped
                task.started_at = utcnow()
                await session.commit()
                return item_ids, skipped

        init_res = await run_with_sqlite_retry(_init_task)
        if init_res is None:
            return
        targets, skipped_locked = init_res

        processed = 0
        succeeded = 0
        failed = 0
        consecutive_auth_errors = 0
        aborted_msg: str | None = None

        async def _update_task_progress(
            *,
            status: str | None = None,
            error_message: str | None = None,
            mark_finished: bool = False,
            only_if_active: bool = False,
        ) -> None:
            async def _do_update() -> None:
                async with self._session_factory() as session:
                    task = await session.get(ScrapeTask, task_id)
                    if task is None:
                        return
                    if only_if_active and task.status not in {"pending", "running"}:
                        return
                    task.processed_items = processed
                    task.succeeded_items = succeeded
                    task.failed_items = failed
                    task.skipped_locked_items = skipped_locked
                    if status is not None:
                        task.status = status
                    if error_message is not None:
                        task.error_message = error_message
                    if mark_finished:
                        task.finished_at = utcnow()
                    await session.commit()

            await run_with_sqlite_retry(_do_update)

        cfg = await self._load_ready_config()
        shared_llm_client: OpenAICompatibleLlmClient | None = None
        if cfg.is_llm_ready:
            try:
                shared_llm_client = self.create_llm_client(cfg)
            except ValueError as exc:
                logger.warning(
                    "Skipping invalid LLM config for batch scrape %s: %s",
                    task_id,
                    exc,
                )

        async with contextlib.AsyncExitStack() as stack:
            shared_client = await stack.enter_async_context(self.create_tmdb_client(cfg))
            if shared_llm_client is not None:
                shared_llm_client = await stack.enter_async_context(shared_llm_client)

            for target_id in targets:
                async with self._session_factory() as session:
                    exists = await session.get(MediaItem, target_id)
                    is_active = exists is not None and bool(exists.is_available)
                if not is_active:
                    # Previously merged away or marked unavailable during this batch
                    processed += 1
                    await _update_task_progress()
                    continue

                try:
                    outcome = await self.scrape_item(
                        target_id,
                        force=force,
                        raise_on_auth_error=True,
                        tmdb_client=shared_client,
                        llm_client=shared_llm_client,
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
                    try:
                        await self._record_scrape_failure(target_id, str(exc))
                    except Exception as rec_exc:
                        logger.warning(
                            "Failed to record scrape error for item %s: %s",
                            target_id,
                            rec_exc,
                        )
                    failed += 1
                    consecutive_auth_errors = 0

                processed += 1
                if consecutive_auth_errors >= _AUTH_CIRCUIT_BREAKER_THRESHOLD:
                    aborted_msg = "TMDB 凭据鉴权连续失败（401/403），已触发熔断停止批量刮削"

                await _update_task_progress(
                    status="failed" if aborted_msg else None,
                    error_message=aborted_msg,
                    mark_finished=bool(aborted_msg),
                )

                if aborted_msg:
                    return

        await _update_task_progress(
            status="succeeded",
            mark_finished=True,
            only_if_active=True,
        )
