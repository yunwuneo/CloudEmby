"""Rate-limited TMDB v3 API client with Bearer/API-key auth, en-US fallback, and safe logging."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

import httpx

from cloudemby.core.rate_limiter import AsyncTokenBucket
from cloudemby.core.security import redact_url
from cloudemby.core.ticks import minutes_to_ticks

logger = logging.getLogger(__name__)

# Prevent httpx/httpcore from logging query-string secrets (?api_key=...) at INFO/DEBUG.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

DEFAULT_TMDB_BASE_URL = "https://api.themoviedb.org/3"
_TMDB_IMAGE_BASE_URL = "https://image.tmdb.org/t/p"
_TMDB_IMAGE_PATH_RE = re.compile(r"^/[A-Za-z0-9_.-]+\.(jpg|jpeg|png|webp)$", re.IGNORECASE)
_ALLOWED_IMAGE_SIZES = frozenset({"w92", "w185", "w342", "w500", "w780", "w1280", "original"})
_MAX_RETRY_AFTER_SECONDS = 5.0
_MAX_429_RETRIES = 2


class TmdbError(RuntimeError):
    """Error raised when communicating with TMDB v3 API."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        is_auth_error: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.is_auth_error = is_auth_error


def validate_tmdb_image_path(path: str | None) -> str | None:
    """Validate a TMDB image path like `/abc123.jpg`; return cleaned path or None."""
    if not path:
        return None
    cleaned = path.strip()
    if not _TMDB_IMAGE_PATH_RE.fullmatch(cleaned):
        return None
    return cleaned


def build_tmdb_image_url(path: str | None, size: str = "w500") -> str | None:
    """Build a safe allowlisted `https://image.tmdb.org/t/p/{size}{path}` URL."""
    clean_path = validate_tmdb_image_path(path)
    if clean_path is None:
        return None
    if size not in _ALLOWED_IMAGE_SIZES:
        raise ValueError(f"Unsupported TMDB image size: {size!r}")
    return f"{_TMDB_IMAGE_BASE_URL}/{size}{clean_path}"


def _parse_tmdb_date(raw: str | None) -> tuple[datetime | None, int | None]:
    if not raw:
        return None, None
    cleaned = raw.strip()
    if len(cleaned) < 4:
        return None, None
    year: int | None = None
    try:
        y = int(cleaned[:4])
        if 1888 <= y <= 2100:
            year = y
    except ValueError:
        pass
    try:
        dt = datetime.strptime(cleaned[:10], "%Y-%m-%d").replace(tzinfo=UTC)
        return dt, year
    except ValueError:
        return None, year


def _extract_people(credits: dict[str, Any] | None, *, limit: int = 15) -> list[dict[str, str]]:
    if not isinstance(credits, dict):
        return []
    people: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    crew = credits.get("crew")
    if isinstance(crew, list):
        for entry in crew:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "").strip()
            job = str(entry.get("job") or "").strip()
            if not name:
                continue
            if job == "Director":
                ptype = "Director"
            elif job in {"Writer", "Screenplay", "Story"}:
                ptype = "Writer"
            else:
                continue
            key = (name, ptype)
            if key in seen:
                continue
            seen.add(key)
            people.append({"Name": name, "Type": ptype, "Role": job})
            if len(people) >= limit:
                return people

    cast = credits.get("cast")
    if isinstance(cast, list):
        sorted_cast = sorted(
            (c for c in cast if isinstance(c, dict)),
            key=lambda c: int(c.get("order") if isinstance(c.get("order"), int) else 9999),
        )
        for entry in sorted_cast:
            name = str(entry.get("name") or "").strip()
            if not name:
                continue
            key = (name, "Actor")
            if key in seen:
                continue
            seen.add(key)
            person: dict[str, str] = {"Name": name, "Type": "Actor"}
            role = str(entry.get("character") or "").strip()
            if role:
                person["Role"] = role[:120]
            people.append(person)
            if len(people) >= limit:
                break

    return people


def _extract_movie_certification(payload: dict[str, Any]) -> str | None:
    rel_dates = payload.get("release_dates")
    if not isinstance(rel_dates, dict):
        return None
    results = rel_dates.get("results")
    if not isinstance(results, list):
        return None

    by_country: dict[str, str] = {}
    for group in results:
        if not isinstance(group, dict):
            continue
        iso = str(group.get("iso_3166_1") or "").upper()
        items = group.get("release_dates")
        if not iso or not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            cert = str(item.get("certification") or "").strip()
            if cert:
                by_country[iso] = cert[:32]
                break
    for country in ("US", "CN", "HK", "TW", "GB"):
        if country in by_country:
            return by_country[country]
    return next(iter(by_country.values()), None)


def _extract_tv_certification(payload: dict[str, Any]) -> str | None:
    ratings = payload.get("content_ratings")
    if not isinstance(ratings, dict):
        return None
    results = ratings.get("results")
    if not isinstance(results, list):
        return None

    by_country: dict[str, str] = {}
    for item in results:
        if not isinstance(item, dict):
            continue
        iso = str(item.get("iso_3166_1") or "").upper()
        cert = str(item.get("rating") or "").strip()
        if iso and cert:
            by_country[iso] = cert[:32]
    for country in ("US", "CN", "HK", "TW", "GB"):
        if country in by_country:
            return by_country[country]
    return next(iter(by_country.values()), None)


@dataclass(slots=True, frozen=True)
class TmdbCandidate:
    """Search candidate returned by TMDB movie/tv search or item preview."""

    tmdb_id: int
    media_type: Literal["movie", "tv"]
    title: str
    original_title: str | None = None
    year: int | None = None
    overview: str | None = None
    vote_average: float | None = None
    poster_path: str | None = None
    vote_count: int = 0
    popularity: float = 0.0


@dataclass(slots=True, frozen=True)
class TmdbMovieDetail:
    """Full TMDB v3 movie metadata hydrated for MediaItem."""

    tmdb_id: int
    imdb_id: str | None
    title: str
    original_title: str | None
    overview: str | None
    year: int | None
    premiere_date: datetime | None
    runtime_ticks: int | None
    community_rating: float | None
    official_rating: str | None
    genres: list[str]
    people: list[dict[str, str]]
    poster_url: str | None
    backdrop_url: str | None
    poster_path: str | None
    backdrop_path: str | None


@dataclass(slots=True, frozen=True)
class TmdbSeasonSummary:
    """Season summary nested inside TMDB TV series details."""

    season_number: int
    name: str | None
    overview: str | None
    poster_url: str | None
    air_date: datetime | None


@dataclass(slots=True, frozen=True)
class TmdbSeriesDetail:
    """Full TMDB v3 TV series metadata hydrated for Series MediaItem."""

    tmdb_id: int
    imdb_id: str | None
    title: str
    original_title: str | None
    overview: str | None
    year: int | None
    premiere_date: datetime | None
    runtime_ticks: int | None
    community_rating: float | None
    official_rating: str | None
    genres: list[str]
    people: list[dict[str, str]]
    poster_url: str | None
    backdrop_url: str | None
    poster_path: str | None
    backdrop_path: str | None
    seasons: list[TmdbSeasonSummary] = field(default_factory=list)


@dataclass(slots=True, frozen=True)
class TmdbEpisodeDetail:
    """Single episode metadata from TMDB season batch response."""

    season_number: int
    episode_number: int
    name: str | None
    overview: str | None
    air_date: datetime | None
    runtime_ticks: int | None
    still_url: str | None
    vote_average: float | None


@dataclass(slots=True, frozen=True)
class TmdbSeasonDetail:
    """Batch TMDB season response containing all episodes for a season."""

    season_number: int
    name: str | None
    overview: str | None
    poster_url: str | None
    air_date: datetime | None
    episodes: list[TmdbEpisodeDetail] = field(default_factory=list)


class TmdbClient:
    """Async TMDB v3 client supporting Bearer token and API key v3 authentication."""

    def __init__(
        self,
        *,
        auth_mode: str = "bearer",
        credential: str = "",
        base_url: str = DEFAULT_TMDB_BASE_URL,
        http_client: httpx.AsyncClient | None = None,
        rate_limiter: AsyncTokenBucket | None = None,
    ) -> None:
        self._auth_mode = "api_key" if str(auth_mode).lower() == "api_key" else "bearer"
        self._credential = credential.strip()
        self._base_url = base_url.rstrip("/")
        self._rate_limiter = rate_limiter or AsyncTokenBucket(qps=3.0, capacity=6.0)
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10.0, read=15.0, write=10.0, pool=10.0),
            follow_redirects=False,
        )

    async def __aenter__(self) -> TmdbClient:
        return self

    async def __aexit__(self, *_args: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _get_json(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not self._credential:
            raise TmdbError("TMDB credential is not configured", status_code=400)

        url = f"{self._base_url}{path}"
        headers: dict[str, str] = {"Accept": "application/json"}
        req_params: dict[str, Any] = dict(params or {})
        if self._auth_mode == "bearer":
            headers["Authorization"] = f"Bearer {self._credential}"
        else:
            req_params["api_key"] = self._credential

        for attempt in range(_MAX_429_RETRIES + 1):
            await self._rate_limiter.acquire()
            try:
                resp = await self._client.get(url, params=req_params, headers=headers)
            except httpx.HTTPError as exc:
                safe_url = redact_url(url)
                logger.warning(
                    "TMDB request error on %s: %s",
                    safe_url,
                    type(exc).__name__,
                )
                raise TmdbError(
                    f"TMDB network error ({type(exc).__name__})",
                    status_code=502,
                ) from None

            if resp.status_code == 429 and attempt < _MAX_429_RETRIES:
                retry_after_raw = resp.headers.get("Retry-After", "").strip()
                delay = 0.5 * (2**attempt)
                if retry_after_raw:
                    with contextlib.suppress(ValueError):
                        delay = min(
                            _MAX_RETRY_AFTER_SECONDS,
                            max(0.05, float(retry_after_raw)),
                        )
                await asyncio.sleep(min(_MAX_RETRY_AFTER_SECONDS, delay))
                continue

            if resp.status_code in {401, 402, 403}:
                raise TmdbError(
                    f"TMDB authentication failed (HTTP {resp.status_code})",
                    status_code=resp.status_code,
                    is_auth_error=True,
                )
            if resp.status_code == 404:
                raise TmdbError(
                    "TMDB resource not found",
                    status_code=404,
                )
            if resp.status_code >= 400:
                raise TmdbError(
                    f"TMDB request failed (HTTP {resp.status_code})",
                    status_code=resp.status_code,
                )

            try:
                data = resp.json()
            except ValueError:
                raise TmdbError("TMDB returned invalid JSON", status_code=502) from None
            if not isinstance(data, dict):
                raise TmdbError("TMDB returned non-object JSON", status_code=502)
            return data

        raise TmdbError("TMDB rate limit exceeded after retries", status_code=429)

    async def test_connection(self, *, language: str = "zh-CN") -> tuple[bool, int, str]:
        """Verify TMDB v3 credentials against `GET /configuration`."""
        t0 = time.monotonic()
        try:
            data = await self._get_json("/configuration")
            latency = int((time.monotonic() - t0) * 1000)
            images = data.get("images")
            if not isinstance(images, dict):
                return False, latency, "TMDB 返回格式异常"
            return True, latency, f"TMDB v3 配置接口校验通过（语言 {language}）"
        except TmdbError as exc:
            latency = int((time.monotonic() - t0) * 1000)
            if exc.is_auth_error:
                return False, latency, f"TMDB 凭据鉴权失败（HTTP {exc.status_code}）"
            return False, latency, f"TMDB 连接校验失败：{exc}"

    async def search_movies(
        self,
        query: str,
        *,
        year: int | None = None,
        language: str = "zh-CN",
    ) -> list[TmdbCandidate]:
        cleaned = query.strip()
        if not cleaned:
            return []
        params: dict[str, Any] = {
            "query": cleaned,
            "language": language,
            "include_adult": "false",
        }
        if year is not None and 1888 <= year <= 2100:
            params["year"] = year
        data = await self._get_json("/search/movie", params=params)
        results = data.get("results")
        if not isinstance(results, list):
            return []
        candidates: list[TmdbCandidate] = []
        for entry in results[:20]:
            if not isinstance(entry, dict):
                continue
            tid = entry.get("id")
            if not isinstance(tid, int) or tid <= 0:
                continue
            _, parsed_year = _parse_tmdb_date(entry.get("release_date"))
            raw_vote = entry.get("vote_average")
            vote = round(float(raw_vote), 2) if isinstance(raw_vote, (int, float)) else None
            raw_vc = entry.get("vote_count")
            vc = (
                int(raw_vc)
                if isinstance(raw_vc, int) and not isinstance(raw_vc, bool) and raw_vc > 0
                else 0
            )
            raw_pop = entry.get("popularity")
            pop = (
                float(raw_pop)
                if isinstance(raw_pop, (int, float))
                and not isinstance(raw_pop, bool)
                and raw_pop > 0
                else 0.0
            )
            candidates.append(
                TmdbCandidate(
                    tmdb_id=tid,
                    media_type="movie",
                    title=str(entry.get("title") or entry.get("original_title") or "").strip(),
                    original_title=str(entry.get("original_title") or "").strip() or None,
                    year=parsed_year,
                    overview=str(entry.get("overview") or "").strip() or None,
                    vote_average=vote,
                    poster_path=validate_tmdb_image_path(entry.get("poster_path")),
                    vote_count=vc,
                    popularity=pop,
                )
            )
        return candidates

    async def search_tv(
        self,
        query: str,
        *,
        year: int | None = None,
        language: str = "zh-CN",
    ) -> list[TmdbCandidate]:
        cleaned = query.strip()
        if not cleaned:
            return []
        params: dict[str, Any] = {
            "query": cleaned,
            "language": language,
            "include_adult": "false",
        }
        if year is not None and 1888 <= year <= 2100:
            params["first_air_date_year"] = year
        data = await self._get_json("/search/tv", params=params)
        results = data.get("results")
        if not isinstance(results, list):
            return []
        candidates: list[TmdbCandidate] = []
        for entry in results[:20]:
            if not isinstance(entry, dict):
                continue
            tid = entry.get("id")
            if not isinstance(tid, int) or tid <= 0:
                continue
            _, parsed_year = _parse_tmdb_date(entry.get("first_air_date"))
            raw_vote = entry.get("vote_average")
            vote = round(float(raw_vote), 2) if isinstance(raw_vote, (int, float)) else None
            raw_vc = entry.get("vote_count")
            vc = (
                int(raw_vc)
                if isinstance(raw_vc, int) and not isinstance(raw_vc, bool) and raw_vc > 0
                else 0
            )
            raw_pop = entry.get("popularity")
            pop = (
                float(raw_pop)
                if isinstance(raw_pop, (int, float))
                and not isinstance(raw_pop, bool)
                and raw_pop > 0
                else 0.0
            )
            candidates.append(
                TmdbCandidate(
                    tmdb_id=tid,
                    media_type="tv",
                    title=str(entry.get("name") or entry.get("original_name") or "").strip(),
                    original_title=str(entry.get("original_name") or "").strip() or None,
                    year=parsed_year,
                    overview=str(entry.get("overview") or "").strip() or None,
                    vote_average=vote,
                    poster_path=validate_tmdb_image_path(entry.get("poster_path")),
                    vote_count=vc,
                    popularity=pop,
                )
            )
        return candidates

    async def get_movie_details(
        self,
        tmdb_id: int,
        *,
        language: str = "zh-CN",
        fallback_en: bool = True,
    ) -> TmdbMovieDetail:
        data = await self._get_json(
            f"/movie/{tmdb_id}",
            params={
                "language": language,
                "append_to_response": "credits,external_ids,release_dates",
            },
        )
        overview = str(data.get("overview") or "").strip() or None
        poster_path = validate_tmdb_image_path(data.get("poster_path"))
        backdrop_path = validate_tmdb_image_path(data.get("backdrop_path"))
        title = str(data.get("title") or "").strip()

        if (
            fallback_en
            and language != "en-US"
            and (not overview or not poster_path or not backdrop_path)
        ):
            en_data = await self._get_json(
                f"/movie/{tmdb_id}",
                params={"language": "en-US"},
            )
            if not overview:
                overview = str(en_data.get("overview") or "").strip() or None
            if not poster_path:
                poster_path = validate_tmdb_image_path(en_data.get("poster_path"))
            if not backdrop_path:
                backdrop_path = validate_tmdb_image_path(en_data.get("backdrop_path"))
            if not title:
                title = str(en_data.get("title") or "").strip()

        original_title = str(data.get("original_title") or "").strip() or None
        if not title:
            title = original_title or f"TMDB {tmdb_id}"

        premiere_dt, parsed_year = _parse_tmdb_date(data.get("release_date"))

        runtime_ticks: int | None = None
        raw_runtime = data.get("runtime")
        if isinstance(raw_runtime, (int, float)) and 1 <= raw_runtime <= 1440:
            runtime_ticks = minutes_to_ticks(raw_runtime)

        ext_ids = data.get("external_ids")
        imdb_id: str | None = None
        if isinstance(ext_ids, dict):
            raw_imdb = str(ext_ids.get("imdb_id") or "").strip()
            if re.fullmatch(r"tt\d{5,}", raw_imdb):
                imdb_id = raw_imdb
        elif isinstance(data.get("imdb_id"), str):
            raw_imdb = data["imdb_id"].strip()
            if re.fullmatch(r"tt\d{5,}", raw_imdb):
                imdb_id = raw_imdb

        raw_genres = data.get("genres")
        genres: list[str] = []
        if isinstance(raw_genres, list):
            for g in raw_genres:
                if isinstance(g, dict) and g.get("name"):
                    genres.append(str(g["name"]).strip())

        raw_vote = data.get("vote_average")
        community_rating = (
            round(float(raw_vote), 2) if isinstance(raw_vote, (int, float)) else None
        )

        return TmdbMovieDetail(
            tmdb_id=tmdb_id,
            imdb_id=imdb_id,
            title=title,
            original_title=original_title,
            overview=overview,
            year=parsed_year,
            premiere_date=premiere_dt,
            runtime_ticks=runtime_ticks,
            community_rating=community_rating,
            official_rating=_extract_movie_certification(data),
            genres=genres,
            people=_extract_people(data.get("credits")),
            poster_url=build_tmdb_image_url(poster_path, "w500"),
            backdrop_url=build_tmdb_image_url(backdrop_path, "w1280"),
            poster_path=poster_path,
            backdrop_path=backdrop_path,
        )

    async def get_tv_details(
        self,
        tmdb_id: int,
        *,
        language: str = "zh-CN",
        fallback_en: bool = True,
    ) -> TmdbSeriesDetail:
        data = await self._get_json(
            f"/tv/{tmdb_id}",
            params={
                "language": language,
                "append_to_response": "credits,external_ids,content_ratings",
            },
        )
        overview = str(data.get("overview") or "").strip() or None
        poster_path = validate_tmdb_image_path(data.get("poster_path"))
        backdrop_path = validate_tmdb_image_path(data.get("backdrop_path"))
        title = str(data.get("name") or "").strip()

        if (
            fallback_en
            and language != "en-US"
            and (not overview or not poster_path or not backdrop_path)
        ):
            en_data = await self._get_json(
                f"/tv/{tmdb_id}",
                params={"language": "en-US"},
            )
            if not overview:
                overview = str(en_data.get("overview") or "").strip() or None
            if not poster_path:
                poster_path = validate_tmdb_image_path(en_data.get("poster_path"))
            if not backdrop_path:
                backdrop_path = validate_tmdb_image_path(en_data.get("backdrop_path"))
            if not title:
                title = str(en_data.get("name") or "").strip()

        original_title = str(data.get("original_name") or "").strip() or None
        if not title:
            title = original_title or f"TMDB {tmdb_id}"

        premiere_dt, parsed_year = _parse_tmdb_date(data.get("first_air_date"))

        runtime_ticks: int | None = None
        ep_runtimes = data.get("episode_run_time")
        if isinstance(ep_runtimes, list) and ep_runtimes:
            first_rt = ep_runtimes[0]
            if isinstance(first_rt, (int, float)) and 1 <= first_rt <= 1440:
                runtime_ticks = minutes_to_ticks(first_rt)

        ext_ids = data.get("external_ids")
        imdb_id: str | None = None
        if isinstance(ext_ids, dict):
            raw_imdb = str(ext_ids.get("imdb_id") or "").strip()
            if re.fullmatch(r"tt\d{5,}", raw_imdb):
                imdb_id = raw_imdb

        raw_genres = data.get("genres")
        genres: list[str] = []
        if isinstance(raw_genres, list):
            for g in raw_genres:
                if isinstance(g, dict) and g.get("name"):
                    genres.append(str(g["name"]).strip())

        raw_vote = data.get("vote_average")
        community_rating = (
            round(float(raw_vote), 2) if isinstance(raw_vote, (int, float)) else None
        )

        seasons: list[TmdbSeasonSummary] = []
        raw_seasons = data.get("seasons")
        if isinstance(raw_seasons, list):
            for s in raw_seasons:
                if not isinstance(s, dict):
                    continue
                s_num = s.get("season_number")
                if not isinstance(s_num, int):
                    continue
                s_air, _ = _parse_tmdb_date(s.get("air_date"))
                seasons.append(
                    TmdbSeasonSummary(
                        season_number=s_num,
                        name=str(s.get("name") or "").strip() or None,
                        overview=str(s.get("overview") or "").strip() or None,
                        poster_url=build_tmdb_image_url(s.get("poster_path"), "w500"),
                        air_date=s_air,
                    )
                )

        return TmdbSeriesDetail(
            tmdb_id=tmdb_id,
            imdb_id=imdb_id,
            title=title,
            original_title=original_title,
            overview=overview,
            year=parsed_year,
            premiere_date=premiere_dt,
            runtime_ticks=runtime_ticks,
            community_rating=community_rating,
            official_rating=_extract_tv_certification(data),
            genres=genres,
            people=_extract_people(data.get("credits")),
            poster_url=build_tmdb_image_url(poster_path, "w500"),
            backdrop_url=build_tmdb_image_url(backdrop_path, "w1280"),
            poster_path=poster_path,
            backdrop_path=backdrop_path,
            seasons=seasons,
        )

    async def get_tv_season_details(
        self,
        tmdb_id: int,
        season_number: int,
        *,
        language: str = "zh-CN",
        fallback_en: bool = True,
    ) -> TmdbSeasonDetail:
        data = await self._get_json(
            f"/tv/{tmdb_id}/season/{season_number}",
            params={"language": language},
        )
        season_overview = str(data.get("overview") or "").strip() or None
        season_poster = validate_tmdb_image_path(data.get("poster_path"))
        season_name = str(data.get("name") or "").strip() or None
        season_air, _ = _parse_tmdb_date(data.get("air_date"))

        raw_eps = data.get("episodes")
        ep_list = raw_eps if isinstance(raw_eps, list) else []

        needs_ep_fallback = any(
            isinstance(e, dict) and not str(e.get("overview") or "").strip()
            for e in ep_list
        )
        en_ep_by_num: dict[int, dict[str, Any]] = {}
        if (
            fallback_en
            and language != "en-US"
            and (not season_overview or not season_poster or needs_ep_fallback)
        ):
            en_data = await self._get_json(
                f"/tv/{tmdb_id}/season/{season_number}",
                params={"language": "en-US"},
            )
            if not season_overview:
                season_overview = str(en_data.get("overview") or "").strip() or None
            if not season_poster:
                season_poster = validate_tmdb_image_path(en_data.get("poster_path"))
            if not season_name:
                season_name = str(en_data.get("name") or "").strip() or None
            en_eps = en_data.get("episodes")
            if isinstance(en_eps, list):
                for e in en_eps:
                    if isinstance(e, dict) and isinstance(e.get("episode_number"), int):
                        en_ep_by_num[e["episode_number"]] = e

        episodes: list[TmdbEpisodeDetail] = []
        for e in ep_list:
            if not isinstance(e, dict):
                continue
            ep_num = e.get("episode_number")
            if not isinstance(ep_num, int):
                continue
            en_ep = en_ep_by_num.get(ep_num, {})
            ep_name = str(e.get("name") or "").strip() or str(en_ep.get("name") or "").strip()
            ep_overview = (
                str(e.get("overview") or "").strip()
                or str(en_ep.get("overview") or "").strip()
                or None
            )
            ep_air, _ = _parse_tmdb_date(e.get("air_date"))
            raw_rt = e.get("runtime")
            ep_rt: int | None = None
            if isinstance(raw_rt, (int, float)) and 1 <= raw_rt <= 1440:
                ep_rt = minutes_to_ticks(raw_rt)
            still_path = validate_tmdb_image_path(e.get("still_path")) or validate_tmdb_image_path(
                en_ep.get("still_path")
            )
            raw_vote = e.get("vote_average")
            vote = round(float(raw_vote), 2) if isinstance(raw_vote, (int, float)) else None
            episodes.append(
                TmdbEpisodeDetail(
                    season_number=season_number,
                    episode_number=ep_num,
                    name=ep_name or None,
                    overview=ep_overview,
                    air_date=ep_air,
                    runtime_ticks=ep_rt,
                    still_url=build_tmdb_image_url(still_path, "w780"),
                    vote_average=vote,
                )
            )

        return TmdbSeasonDetail(
            season_number=season_number,
            name=season_name,
            overview=season_overview,
            poster_url=build_tmdb_image_url(season_poster, "w500"),
            air_date=season_air,
            episodes=episodes,
        )
