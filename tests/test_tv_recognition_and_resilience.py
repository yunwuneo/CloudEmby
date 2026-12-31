"""Regression & resilience tests for TV recognition, scanner self-healing,
scraper/LLM, and SQLite locking."""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest
import respx
from fastapi import FastAPI
from PIL import Image
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cloudemby.core.security import CredentialCipher
from cloudemby.core.text import sha256_hex, strip_invisible_chars
from cloudemby.core.ticks import minutes_to_ticks
from cloudemby.db.base import utcnow
from cloudemby.db.models import (
    Base,
    DriveAccount,
    DriveDirectory,
    Library,
    LibraryMount,
    MediaFile,
    MediaItem,
    MediaSubtitle,
    ScrapeDirectoryCache,
    ScrapeTask,
    User,
    UserPlayState,
    UserToken,
)
from cloudemby.db.session import create_async_engine_from_url, run_with_sqlite_retry
from cloudemby.providers.base import (
    CloudDriveProvider,
    DirectUrlResult,
    DriveDirRef,
    DriveEntry,
    DriveFileRef,
)
from cloudemby.scanner.parser import (
    is_edition_or_quality_dir,
    match_subtitles_to_video,
    parse_media_path,
    resolve_movie_root_dir,
    resolve_series_root_dir,
)
from cloudemby.scanner.service import ScannerService
from cloudemby.scraper.config import SCRAPER_SECRETS_KEY, upsert_system_settings
from cloudemby.scraper.llm import (
    LlmError,
    OpenAICompatibleLlmClient,
    _iter_balanced_json_objects,
    sanitize_prompt_path,
)
from cloudemby.scraper.nfo import parse_nfo_bytes
from cloudemby.scraper.service import ScraperService, _select_best_candidate
from cloudemby.scraper.tmdb import TmdbCandidate, TmdbSeriesDetail
from cloudemby.services.assets import AssetProxyService
from cloudemby.services.auth import AuthService
from cloudemby.services.media import MediaQueryService

# ── Helpers & In-Memory Fake Drive ────────────────────────────────────────────


class _FakeTreeProvider(CloudDriveProvider):
    """Minimal in-memory CloudDriveProvider supporting nested dirs, subtitles, and NFO bytes."""

    supports_dir_mtime_pruning = False

    def __init__(
        self,
        dirs: dict[str, list[DriveEntry]],
        file_bytes: dict[str, bytes] | None = None,
    ) -> None:
        self._dirs = dirs
        self._file_bytes = file_bytes or {}

    async def test_connection(self) -> tuple[bool, str]:
        return True, "ok"

    async def list_directory(self, dir_ref: DriveDirRef) -> list[DriveEntry]:
        return list(self._dirs.get(dir_ref.path, []))

    async def get_direct_url(
        self,
        file_ref: DriveFileRef,
        client_user_agent: str | None = None,
    ) -> DirectUrlResult:
        return DirectUrlResult(url=f"https://cdn.example.com{file_ref.path}")

    async def download_file(
        self,
        file_ref: DriveFileRef,
        max_bytes: int = 10 * 1024 * 1024,
    ) -> bytes:
        data = self._file_bytes.get(file_ref.external_id) or self._file_bytes.get(file_ref.path)
        if data is None:
            raise FileNotFoundError(file_ref.path)
        return data[:max_bytes]


def _make_dir(path: str, ext_id: str | None = None, mtime: datetime | None = None) -> DriveEntry:
    name = path.rstrip("/").rsplit("/", 1)[-1] or "/"
    return DriveEntry(
        external_id=ext_id or f"dir:{path}",
        path=path,
        name=name,
        is_dir=True,
        size=0,
        modified_at=mtime,
    )


def _make_file(
    path: str,
    ext_id: str | None = None,
    size: int = 1024 * 1024,
    mtime: datetime | None = None,
) -> DriveEntry:
    name = path.rstrip("/").rsplit("/", 1)[-1]
    return DriveEntry(
        external_id=ext_id or f"file:{path}",
        path=path,
        name=name,
        is_dir=False,
        size=size,
        modified_at=mtime,
    )


def _build_tree(
    root: str,
    files: list[DriveEntry],
    extra_dirs: list[str] | None = None,
) -> dict[str, list[DriveEntry]]:
    """Build directory listing map from a flat list of DriveEntry files."""
    children: dict[str, dict[str, DriveEntry]] = {root: {}}
    norm_root = root.rstrip("/") or "/"

    def _ensure_dir(d_path: str) -> None:
        if d_path not in children:
            children[d_path] = {}
        if d_path == norm_root or d_path == "/":
            return
        parent = d_path.rsplit("/", 1)[0] or "/"
        if parent not in children:
            _ensure_dir(parent)
        children[parent].setdefault(d_path, _make_dir(d_path))

    for d_path in extra_dirs or []:
        _ensure_dir(d_path.rstrip("/") or "/")

    for entry in files:
        parent = entry.path.rsplit("/", 1)[0] or "/"
        _ensure_dir(parent)
        children[parent][entry.path] = entry

    return {k: list(v.values()) for k, v in children.items()}


async def _make_isolated_db(
    tmp_path: Path, name: str = "test.db"
) -> tuple[Any, async_sessionmaker[AsyncSession], CredentialCipher]:
    db_path = tmp_path / name
    engine = create_async_engine_from_url(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf: async_sessionmaker[AsyncSession] = async_sessionmaker(engine, expire_on_commit=False)
    cipher = CredentialCipher(key_file=tmp_path / ".secret_key")
    return engine, sf, cipher


async def _configure_tmdb_and_llm(
    sf: async_sessionmaker[AsyncSession],
    cipher: CredentialCipher,
    *,
    tmdb_enabled: bool = True,
    tmdb_credential: str = "tmdb-test-token",
    tmdb_language: str = "zh-CN",
    tmdb_fallback_en: bool = True,
    auto_scrape_on_scan: bool = False,
    llm_enabled: bool = False,
    llm_base_url: str = "https://llm.example.com/v1",
    llm_api_key: str = "llm-test-key",
    llm_model: str = "deepseek-r1-test",
) -> None:
    enc = cipher.encrypt_json(
        {
            "tmdb_credential": tmdb_credential,
            "llm_api_key": llm_api_key,
        }
    )
    async with sf() as session:
        await upsert_system_settings(
            session,
            {
                "tmdb_enabled": "true" if tmdb_enabled else "false",
                "tmdb_auth_mode": "bearer",
                "tmdb_language": tmdb_language,
                "tmdb_fallback_en": "true" if tmdb_fallback_en else "false",
                "auto_scrape_on_scan": "true" if auto_scrape_on_scan else "false",
                "llm_enabled": "true" if llm_enabled else "false",
                "llm_base_url": llm_base_url,
                "llm_model": llm_model,
                SCRAPER_SECRETS_KEY: enc,
            },
        )
        await session.commit()


def _make_solid_png_bytes(color: tuple[int, int, int]) -> bytes:
    from io import BytesIO

    buf = BytesIO()
    Image.new("RGB", (4, 4), color=color).save(buf, format="PNG")
    return buf.getvalue()


def _make_locked_error(msg: str = "database is locked") -> OperationalError:
    return OperationalError(
        "UPDATE user_tokens SET last_used_at=?",
        {},
        sqlite3.OperationalError(msg),
    )


def _patch_provider(provider: CloudDriveProvider):
    async def _factory(*_args: Any, **_kwargs: Any) -> CloudDriveProvider:
        return provider

    return patch("cloudemby.scanner.service.create_managed_provider", side_effect=_factory)


def _patch_scraper_provider(provider: CloudDriveProvider):
    async def _factory(*_args: Any, **_kwargs: Any) -> CloudDriveProvider:
        return provider

    return patch("cloudemby.scraper.service.create_managed_provider", side_effect=_factory)


# ── 1. Complex / Real-World Path Parsing & Subtitle Matching ─────────────────


def test_nested_packaging_dirs_tv_stranger_things_and_study_group() -> None:
    st_s1 = (
        "/影视库/电视剧/怪奇物语 (2016)/Season 01/1080p NF 简繁英字 全8集/"
        "Stranger.Things.S01E01.1080p.NF.WEB-DL.H265.DDP5.1.mkv"
    )
    st_s2 = (
        "/影视库/电视剧/怪奇物语 (2016)/Season 02/1080p NF 简繁英字 全9集/"
        "Stranger.Things.2017.S02E01.V2.1080p.NF.WEB-DL.H265.DDP5.1.mkv"
    )
    p1 = parse_media_path(st_s1, collection_type="tvshows", mount_root="/影视库/电视剧")
    p2 = parse_media_path(st_s2, collection_type="tvshows", mount_root="/影视库/电视剧")

    assert p1.series_title == "怪奇物语"
    assert p1.series_year == 2016
    assert p1.season == 1 and p1.episode == 1
    assert p1.filename_title is not None and "Stranger Things" in p1.filename_title

    # Series root year (2016) must win over single-episode filename year (2017)
    assert p2.series_title == "怪奇物语"
    assert p2.series_year == 2016
    assert p2.season == 2 and p2.episode == 1
    assert p2.filename_title is not None and "Stranger Things" in p2.filename_title
    assert p1.match_key == p2.match_key
    assert (
        resolve_series_root_dir(
            "/影视库/电视剧/怪奇物语 (2016)/Season 02/1080p NF 简繁英字 全9集",
            mount_root="/影视库/电视剧",
        )
        == "/影视库/电视剧/怪奇物语 (2016)"
    )

    sg_1080 = "/影视库/电视剧/流氓读书会 (2025)/Season 01/1080P 内嵌简中字幕/01.mp4"
    sg_4k = (
        "/影视库/电视剧/流氓读书会 (2025)/Season 01/"
        "4K 内封简繁字幕（IQ.WEB-DL.DDP2.0.H265-ZeroTV）/01.mkv"
    )
    ps1 = parse_media_path(sg_1080, collection_type="tvshows", mount_root="/影视库/电视剧")
    ps2 = parse_media_path(sg_4k, collection_type="tvshows", mount_root="/影视库/电视剧")

    assert ps1.series_title == "流氓读书会"
    assert ps2.series_title == "流氓读书会"
    assert ps1.match_key == ps2.match_key
    assert ps1.season == 1 and ps1.episode == 1
    assert ps2.season == 1 and ps2.episode == 1
    assert ps1.resolution == "1080p"
    assert ps2.resolution == "2160p"
    assert ps2.video_codec == "HEVC"
    # DDP is normalized to EAC3 in parser.py
    assert ps2.audio_codec in {"EAC3", "DDP"}


def test_movie_packaging_dirs_and_negative_case_and_douban_prefix() -> None:
    m1_path = "/影视库/电影/孤注一掷 (2023)/4K60帧高码版 杜比/孤注一掷.2023.2160p.WEB-DL.H265.mkv"
    m1 = parse_media_path(m1_path, collection_type="movies", mount_root="/影视库/电影")
    assert m1.title == "孤注一掷"
    assert m1.year == 2023
    assert m1.resolution == "2160p"
    assert m1.hdr_type == "DoVi"
    assert (
        resolve_movie_root_dir(
            "/影视库/电影/孤注一掷 (2023)/4K60帧高码版 杜比", mount_root="/影视库/电影"
        )
        == "/影视库/电影/孤注一掷 (2023)"
    )

    m2_path = "/影视库/电影/流浪地球 (2019)/4K 无字幕版本/The.Wandering.Earth.2019.2160p.mkv"
    m2 = parse_media_path(m2_path, collection_type="movies", mount_root="/影视库/电影")
    assert m2.year == 2019
    assert m2.resolution == "2160p"
    assert (
        resolve_movie_root_dir(
            "/影视库/电影/流浪地球 (2019)/4K 无字幕版本", mount_root="/影视库/电影"
        )
        == "/影视库/电影/流浪地球 (2019)"
    )

    m3_path = "/影视库/电影/复仇者联盟/复仇者联盟2/2015.PROPER.2160p.BluRay.x265.mkv"
    m3 = parse_media_path(m3_path, collection_type="movies", mount_root="/影视库/电影")
    assert m3.title == "复仇者联盟2"
    assert m3.year == 2015
    assert m3.resolution == "2160p"
    assert m3.video_codec == "HEVC"

    odyssey_dir = "The Odyssey (2026) (1080p AMZN WEB-DL x265 10bit EAC3 5.1 Celdra)"
    assert is_edition_or_quality_dir(odyssey_dir) is False
    m4_path = (
        f"/影视库/电影/{odyssey_dir}/"
        "The.Odyssey.2026.1080p.AMZN.WEB-DL.x265.10bit.EAC3.5.1.Celdra.mkv"
    )
    assert (
        resolve_movie_root_dir(f"/影视库/电影/{odyssey_dir}", mount_root="/影视库/电影")
        == f"/影视库/电影/{odyssey_dir}"
    )
    m4 = parse_media_path(m4_path, collection_type="movies", mount_root="/影视库/电影")
    assert "odyssey" in m4.title.lower()
    assert m4.year == 2026

    m5 = parse_media_path(
        "/影视库/电影/豆瓣 Top042.我不是药神.2018.1080p.mkv",
        collection_type="movies",
        mount_root="/影视库/电影",
    )
    assert m5.title == "我不是药神"
    assert m5.year == 2018


def test_cjk_glued_season_episode_title_guards_and_season_range() -> None:
    for ep in range(1, 22):
        p = parse_media_path(
            f"/影视库/电视剧/顶楼 (2020)/顶楼S01E{ep:02d}.mkv",
            collection_type="tvshows",
            mount_root="/影视库/电视剧",
        )
        assert p.series_title == "顶楼"
        assert p.season == 1
        assert p.episode == ep

    k_ep1 = parse_media_path(
        "/影视库/电视剧/幸福伽菜子的快乐杀手生活S2（2026）/"
        "幸福伽菜子的快乐杀手生活S2E1.婚姻与健美字幕组.mp4",
        collection_type="tvshows",
        mount_root="/影视库/电视剧",
    )
    k_num1 = parse_media_path(
        "/影视库/电视剧/幸福伽菜子的快乐杀手生活S2（2026）/1.mp4",
        collection_type="tvshows",
        mount_root="/影视库/电视剧",
    )
    assert k_ep1.series_title == "幸福伽菜子的快乐杀手生活"
    assert k_ep1.series_year == 2026
    assert k_ep1.season == 2 and k_ep1.episode == 1
    assert k_ep1.year_is_season_year is True

    assert k_num1.series_title == "幸福伽菜子的快乐杀手生活"
    assert k_num1.series_year == 2026
    assert k_num1.season == 2 and k_num1.episode == 1
    assert k_num1.year_is_season_year is True
    assert k_ep1.match_key == k_num1.match_key

    # Guard legitimate titles against false season stripping
    w_parsed = parse_media_path(
        "/影视库/电视剧/W-两个世界 (2016)/Season 01/S01E01.mkv",
        collection_type="tvshows",
        mount_root="/影视库/电视剧",
    )
    assert w_parsed.series_title == "W-两个世界"
    assert w_parsed.series_year == 2016

    m_1917 = parse_media_path("/影视库/电影/1917/1917.2019.1080p.mkv", collection_type="movies")
    assert m_1917.title == "1917"
    m_2012 = parse_media_path("/影视库/电影/2012/2012.2009.1080p.mkv", collection_type="movies")
    assert m_2012.title == "2012"
    ps2 = parse_media_path(
        "/影视库/电视剧/PS2 攻略/Season 01/01.mkv",
        collection_type="tvshows",
        mount_root="/影视库/电视剧",
    )
    assert ps2.series_title == "PS2 攻略"
    assert ps2.year_is_season_year is False
    ps2_bare = parse_media_path(
        "/影视库/电视剧/PS2/01.mkv",
        collection_type="tvshows",
        mount_root="/影视库/电视剧",
    )
    assert ps2_bare.series_title == "PS2"
    assert ps2_bare.season == 1

    # Season range should be stripped without pinning a fixed single season
    got = parse_media_path(
        "/影视库/电视剧/权力的游戏 S01-S08 (2011)/Season 01/S01E01.mkv",
        collection_type="tvshows",
        mount_root="/影视库/电视剧",
    )
    assert got.series_title == "权力的游戏"
    assert got.series_year == 2011
    assert got.season == 1 and got.episode == 1
    assert got.year_is_season_year is False

    got_s5 = parse_media_path(
        "/影视库/电视剧/权力的游戏 S01-S08 (2011)/05.mkv",
        collection_type="tvshows",
        mount_root="/影视库/电视剧",
    )
    assert got_s5.series_title == "权力的游戏"
    assert got_s5.season == 1 and got_s5.episode == 5


def test_zero_width_chars_and_leading_numeric_and_zero_episode() -> None:
    dirty = "龙\u200b门\ufeff镖局\u202e\u2060\u00ad\x00测试"
    assert strip_invisible_chars(dirty) == "龙门镖局 测试"

    base_p = parse_media_path(
        "/影视库/电视剧/龙门镖局 (2013)/Season 01/1.mkv",
        collection_type="tvshows",
        mount_root="/影视库/电视剧",
    )
    for num in (1, 10, 40):
        p = parse_media_path(
            f"/影视库/电视剧/龙\u200b门镖局 (2013)/Season 01/{num}.mkv",
            collection_type="tvshows",
            mount_root="/影视库/电视剧",
        )
        assert p.series_title == "龙门镖局"
        assert p.season == 1 and p.episode == num
        assert p.match_key == base_p.match_key

    sleep_ep = parse_media_path(
        "/影视库/电视剧/不眠日 (2025)/Season 01/01-4K.高码率.mkv",
        collection_type="tvshows",
        mount_root="/影视库/电视剧",
    )
    assert sleep_ep.episode == 1
    assert sleep_ep.resolution == "2160p"

    # Negative case: 4K-高码率.mkv must NOT be misparsed as episode 4
    neg_4k = parse_media_path(
        "/影视库/电视剧/不眠日 (2025)/Season 01/4K-高码率.mkv",
        collection_type="tvshows",
        mount_root="/影视库/电视剧",
    )
    assert neg_4k.episode != 4
    assert neg_4k.resolution == "2160p"

    # Episode 0 must be preserved (never swallowed by `0 or 1`)
    ep0_num = parse_media_path(
        "/影视库/电视剧/半泽直树 (2013)/Season 02/00.mkv",
        collection_type="tvshows",
        mount_root="/影视库/电视剧",
    )
    ep0_se = parse_media_path(
        "/影视库/电视剧/半泽直树 (2013)/半泽直树 (2013) S02E00.mkv",
        collection_type="tvshows",
        mount_root="/影视库/电视剧",
    )
    assert ep0_num.season == 2 and ep0_num.episode == 0
    assert ep0_se.season == 2 and ep0_se.episode == 0

    ad_ep = parse_media_path(
        "/影视库/电视剧/测试剧 (2024)/Season 01/E03[更多关注微信公众号：追影助手].mp4",
        collection_type="tvshows",
        mount_root="/影视库/电视剧",
    )
    assert ad_ep.season == 1 and ad_ep.episode == 3


def test_specials_and_inner_dir_priority_and_skip_guessit() -> None:
    sp_in_s1 = parse_media_path(
        "/影视库/电视剧/亢奋 (2019)/Season 01/SP1.mp4",
        collection_type="tvshows",
        mount_root="/影视库/电视剧",
    )
    sp_in_specials = parse_media_path(
        "/影视库/电视剧/亢奋 (2019)/Specials/SP1.mp4",
        collection_type="tvshows",
        mount_root="/影视库/电视剧",
    )
    assert (sp_in_s1.season, sp_in_s1.episode, sp_in_s1.is_special) == (0, 1, True)
    assert (sp_in_specials.season, sp_in_specials.episode, sp_in_specials.is_special) == (
        0,
        1,
        True,
    )

    mid_autumn = parse_media_path(
        "/影视库/电视剧/W-两个世界 (2016)/Specials/中秋特辑-未完成的故事.mkv",
        collection_type="tvshows",
        mount_root="/影视库/电视剧",
    )
    plain_sp = parse_media_path(
        "/影视库/电视剧/W-两个世界 (2016)/Specials/特辑.mkv",
        collection_type="tvshows",
        mount_root="/影视库/电视剧",
    )
    assert (mid_autumn.season, mid_autumn.episode, mid_autumn.is_special) == (0, None, True)
    assert (plain_sp.season, plain_sp.episode, plain_sp.is_special) == (0, None, True)

    inner_top = parse_media_path(
        "/影视库/电视剧/顶楼 (2020)/Season 02/特辑-密室：尚未结束的故事/【tvzongheba】上.mp4",
        collection_type="tvshows",
        mount_root="/影视库/电视剧",
    )
    inner_bot = parse_media_path(
        "/影视库/电视剧/顶楼 (2020)/Season 02/特辑-密室：尚未结束的故事/【tvzongheba】下.mp4",
        collection_type="tvshows",
        mount_root="/影视库/电视剧",
    )
    assert (inner_top.season, inner_top.episode, inner_top.is_special) == (0, None, True)
    assert (inner_bot.season, inner_bot.episode, inner_bot.is_special) == (0, None, True)

    # guessit must be skipped for specials so "540" never becomes episode=540
    sp_540 = parse_media_path(
        "/影视库/电视剧/顶楼 (2020)/Season 02/特辑-540天的故事.mp4",
        collection_type="tvshows",
        mount_root="/影视库/电视剧",
    )
    assert (sp_540.season, sp_540.episode, sp_540.is_special) == (0, None, True)


def test_subtitle_matching_word_boundary() -> None:
    subs = ["1.chs.srt", "1.srt", "10.chs.srt", "19.chs.srt", "顶楼S01E01.chs.srt"]
    assert set(match_subtitles_to_video("1.mkv", subs)) == {"1.chs.srt", "1.srt"}
    assert "1.chs.srt" not in match_subtitles_to_video("10.mkv", subs)
    assert "1.chs.srt" not in match_subtitles_to_video("19.mkv", subs)
    assert match_subtitles_to_video("10.mkv", subs) == ["10.chs.srt"]
    assert match_subtitles_to_video("顶楼S01E01.mkv", subs) == ["顶楼S01E01.chs.srt"]


# ── 2. ScannerService End-to-End Tests ────────────────────────────────────────


async def test_scanner_season0_stable_allocation_and_s02e00(tmp_path: Path) -> None:
    engine, sf, cipher = await _make_isolated_db(tmp_path, "season0.db")
    try:
        async with sf() as session:
            drive = DriveAccount(
                id="d1",
                name="FakeDrive",
                provider_type="openlist",
                base_url="https://ol.example.com",
                encrypted_credentials=cipher.encrypt_json({"token": "t"}),
                is_enabled=True,
            )
            lib = Library(id="tv1", name="TV", collection_type="tvshows")
            mount = LibraryMount(
                id="m1",
                library_id="tv1",
                drive_account_id="d1",
                root_external_id="/TV",
                root_path="/TV",
                scan_mode="full",
            )
            session.add_all([drive, lib, mount])
            await session.commit()

        files = [
            _make_file("/TV/半泽直树 (2013)/Specials/中秋特辑.mkv", ext_id="f-sp-mid"),
            _make_file("/TV/半泽直树 (2013)/Specials/特辑.mkv", ext_id="f-sp-plain"),
            _make_file("/TV/半泽直树 (2013)/Season 01/SP1.mp4", ext_id="f-sp-1"),
            _make_file("/TV/半泽直树 (2013)/Season 01/SP2.mp4", ext_id="f-sp-2"),
            _make_file("/TV/半泽直树 (2013)/半泽直树 (2013) S02E00.mkv", ext_id="f-s02e00"),
        ]
        provider = _FakeTreeProvider(_build_tree("/TV", files))
        scanner = ScannerService(sf, cipher)

        with _patch_provider(provider):
            res1 = await scanner.scan_mount("m1")
            assert res1.status == "succeeded"

        async with sf() as session:
            season0 = await session.scalar(
                select(MediaItem).where(
                    MediaItem.item_type == "Season",
                    MediaItem.season_number == 0,
                )
            )
            assert season0 is not None
            assert season0.title == "特别篇"

            ep_by_ext: dict[str, tuple[int, int]] = {}
            mf_rows = (await session.scalars(select(MediaFile))).all()
            for mf in mf_rows:
                ep = await session.get(MediaItem, mf.media_item_id)
                assert ep is not None
                ep_by_ext[mf.external_file_id] = (ep.season_number or 0, ep.episode_number or 0)

        assert ep_by_ext["f-sp-1"] == (0, 1)
        assert ep_by_ext["f-sp-2"] == (0, 2)
        assert {ep_by_ext["f-sp-mid"], ep_by_ext["f-sp-plain"]} == {(0, 3), (0, 4)}
        assert ep_by_ext["f-s02e00"] == (2, 0)

        # Second scan (incremental + extra regular episode) must keep Season 0 numbers stable
        files.append(_make_file("/TV/半泽直树 (2013)/Season 02/S02E01.mkv", ext_id="f-s02e01"))
        provider2 = _FakeTreeProvider(_build_tree("/TV", files))
        with _patch_provider(provider2):
            res2 = await scanner.scan_mount("m1", scan_mode="incremental")
            assert res2.status == "succeeded"

        async with sf() as session:
            ep_by_ext_2: dict[str, tuple[int, int]] = {}
            mf_rows = (await session.scalars(select(MediaFile))).all()
            for mf in mf_rows:
                ep = await session.get(MediaItem, mf.media_item_id)
                assert ep is not None
                ep_by_ext_2[mf.external_file_id] = (ep.season_number or 0, ep.episode_number or 0)

        for key in ("f-sp-1", "f-sp-2", "f-sp-mid", "f-sp-plain", "f-s02e00"):
            assert ep_by_ext_2[key] == ep_by_ext[key]
        assert ep_by_ext_2["f-s02e01"] == (2, 1)
    finally:
        await engine.dispose()


async def test_scanner_cross_library_move_triggers_auto_scrape_and_skips_when_already_scraped(
    tmp_path: Path,
) -> None:
    engine, sf, cipher = await _make_isolated_db(tmp_path, "cross_lib.db")
    triggered: list[str] = []

    class _SpyScraper:
        async def maybe_trigger_auto_scrape(self, library_id: str) -> bool:
            triggered.append(library_id)
            return True

    try:
        async with sf() as session:
            drive = DriveAccount(
                id="d1",
                name="FakeDrive",
                provider_type="openlist",
                base_url="https://ol.example.com",
                encrypted_credentials=cipher.encrypt_json({"token": "t"}),
                is_enabled=True,
            )
            movie_lib = Library(id="lib-movie", name="Movies", collection_type="movies")
            tv_lib = Library(id="lib-tv", name="TV", collection_type="tvshows")
            m_movie = LibraryMount(
                id="mount-movie",
                library_id="lib-movie",
                drive_account_id="d1",
                root_external_id="/Shared",
                root_path="/Shared",
                scan_mode="full",
            )
            session.add_all([drive, movie_lib, tv_lib, m_movie])
            await session.commit()

        files = [
            _make_file("/Shared/怪奇物语 (2016)/Season 01/S01E01.mkv", ext_id="ext-st-1"),
            _make_file("/Shared/怪奇物语 (2016)/Season 01/S01E02.mkv", ext_id="ext-st-2"),
        ]
        provider = _FakeTreeProvider(_build_tree("/Shared", files))
        scanner = ScannerService(sf, cipher, scraper_service=_SpyScraper())

        with _patch_provider(provider):
            r1 = await scanner.scan_mount("mount-movie")
            assert r1.status == "succeeded" and r1.added_files == 2
        assert triggered == ["lib-movie"]
        triggered.clear()

        # Remove movie mount and remount the exact same files into TV library
        async with sf() as session:
            old_mount = await session.get(LibraryMount, "mount-movie")
            assert old_mount is not None
            await session.delete(old_mount)
            m_tv = LibraryMount(
                id="mount-tv",
                library_id="lib-tv",
                drive_account_id="d1",
                root_external_id="/Shared",
                root_path="/Shared",
                scan_mode="full",
            )
            session.add(m_tv)
            await session.commit()

        with _patch_provider(provider):
            r2 = await scanner.scan_mount("mount-tv")
            assert r2.status == "succeeded"
            assert r2.added_files == 0
            assert r2.updated_files == 2
        assert triggered == ["lib-tv"]
        triggered.clear()

        # Mark the TV series as already scraped (tmdb_id != None) and add a new episode
        async with sf() as session:
            series = await session.scalar(
                select(MediaItem).where(
                    MediaItem.library_id == "lib-tv",
                    MediaItem.item_type == "Series",
                )
            )
            assert series is not None
            series.tmdb_id = 66732
            series.match_key = "tmdb:66732"
            series.match_source = "tmdb"
            await session.commit()

        files.append(_make_file("/Shared/怪奇物语 (2016)/Season 01/S01E03.mkv", ext_id="ext-st-3"))
        provider2 = _FakeTreeProvider(_build_tree("/Shared", files))
        with _patch_provider(provider2):
            r3 = await scanner.scan_mount("mount-tv")
            assert r3.status == "succeeded" and r3.added_files == 1
        assert triggered == []
    finally:
        await engine.dispose()


async def test_scanner_self_heal_wrong_series_and_collapsed_tmdb_episode_preserving_play_state(
    tmp_path: Path,
) -> None:
    engine, sf, cipher = await _make_isolated_db(tmp_path, "self_heal.db")
    try:
        async with sf() as session:
            user = User(
                id="u1", username="viewer", password_hash="x", is_admin=True, is_active=True
            )
            drive = DriveAccount(
                id="d1",
                name="FakeDrive",
                provider_type="openlist",
                base_url="https://ol.example.com",
                encrypted_credentials=cipher.encrypt_json({"token": "t"}),
                is_enabled=True,
            )
            lib = Library(id="tv1", name="TV", collection_type="tvshows")
            mount = LibraryMount(
                id="m1",
                library_id="tv1",
                drive_account_id="d1",
                root_external_id="/TV",
                root_path="/TV",
                scan_mode="full",
            )
            # Case A: Unscraped legacy bogus series created from packaging dir
            bad_series = MediaItem(
                id="s-bad",
                library_id="tv1",
                item_type="Series",
                match_key="name:nf 简繁英字 全8集:0",
                match_source="filename",
                title="NF 简繁英字 全8集",
                sort_title="nf 简繁英字 全8集",
                is_available=True,
            )
            bad_season = MediaItem(
                id="sea-bad",
                library_id="tv1",
                item_type="Season",
                match_key="season:s-bad:1",
                match_source="filename",
                parent_id="s-bad",
                series_id="s-bad",
                season_number=1,
                title="第 1 季",
                sort_title="0001",
                is_available=True,
            )
            bad_ep = MediaItem(
                id="ep-bad",
                library_id="tv1",
                item_type="Episode",
                match_key="episode:s-bad:s01e01",
                match_source="filename",
                parent_id="sea-bad",
                series_id="s-bad",
                season_number=1,
                episode_number=1,
                title="第 1 集",
                sort_title="00010001",
                is_available=True,
            )
            st_path = (
                "/TV/怪奇物语 (2016)/Season 01/1080p NF 简繁英字 全8集/"
                "Stranger.Things.S01E01.1080p.NF.mkv"
            )
            bad_mf = MediaFile(
                id="mf-st",
                media_item_id="ep-bad",
                drive_account_id="d1",
                library_mount_id="m1",
                drive_type="openlist",
                external_file_id="ext-st",
                external_file_id_hash=sha256_hex("ext-st"),
                file_name="Stranger.Things.S01E01.1080p.NF.mkv",
                file_path=st_path,
                parent_dir_path="/TV/怪奇物语 (2016)/Season 01/1080p NF 简繁英字 全8集",
                file_size=1024,
                is_available=True,
            )

            # Case B: Scraped TMDB series where ep2 collapsed onto S01E01
            tmdb_series = MediaItem(
                id="s-tmdb",
                library_id="tv1",
                item_type="Series",
                match_key="tmdb:99900",
                match_source="tmdb",
                tmdb_id=99900,
                title="不眠日",
                sort_title="不眠日",
                is_available=True,
            )
            tmdb_season = MediaItem(
                id="sea-tmdb",
                library_id="tv1",
                item_type="Season",
                match_key="season:s-tmdb:1",
                match_source="tmdb",
                parent_id="s-tmdb",
                series_id="s-tmdb",
                season_number=1,
                title="第 1 季",
                sort_title="0001",
                is_available=True,
            )
            tmdb_ep1 = MediaItem(
                id="ep-tmdb-1",
                library_id="tv1",
                item_type="Episode",
                match_key="episode:s-tmdb:s01e01",
                match_source="tmdb",
                parent_id="sea-tmdb",
                series_id="s-tmdb",
                season_number=1,
                episode_number=1,
                title="第 1 集",
                sort_title="00010001",
                is_available=True,
            )
            mf_ep1 = MediaFile(
                id="mf-b1",
                media_item_id="ep-tmdb-1",
                drive_account_id="d1",
                library_mount_id="m1",
                drive_type="openlist",
                external_file_id="ext-b1",
                external_file_id_hash=sha256_hex("ext-b1"),
                file_name="01-4K.mkv",
                file_path="/TV/不眠日 (2025)/Season 01/01-4K.mkv",
                parent_dir_path="/TV/不眠日 (2025)/Season 01",
                file_size=1024,
                is_available=True,
            )
            mf_ep2_collapsed = MediaFile(
                id="mf-b2",
                media_item_id="ep-tmdb-1",  # wrongly collapsed into S01E01
                drive_account_id="d1",
                library_mount_id="m1",
                drive_type="openlist",
                external_file_id="ext-b2",
                external_file_id_hash=sha256_hex("ext-b2"),
                file_name="02-4K.mkv",
                file_path="/TV/不眠日 (2025)/Season 01/02-4K.mkv",
                parent_dir_path="/TV/不眠日 (2025)/Season 01",
                file_size=1024,
                is_available=True,
            )
            ps = UserPlayState(
                id="ps-b1",
                user_id="u1",
                media_item_id="ep-tmdb-1",
                position_ticks=minutes_to_ticks(12),
                played=False,
                play_count=1,
            )
            session.add_all([user, drive, lib, mount])
            await session.flush()
            session.add_all([bad_series, tmdb_series])
            await session.flush()
            session.add_all([bad_season, tmdb_season])
            await session.flush()
            session.add_all([bad_ep, tmdb_ep1])
            await session.flush()
            session.add_all([bad_mf, mf_ep1, mf_ep2_collapsed, ps])
            await session.commit()

        files = [
            _make_file(st_path, ext_id="ext-st"),
            _make_file("/TV/不眠日 (2025)/Season 01/01-4K.mkv", ext_id="ext-b1"),
            _make_file("/TV/不眠日 (2025)/Season 01/02-4K.mkv", ext_id="ext-b2"),
        ]
        scanner = ScannerService(sf, cipher)
        with _patch_provider(_FakeTreeProvider(_build_tree("/TV", files))):
            res = await scanner.scan_mount("m1")
            assert res.status == "succeeded"

        async with sf() as session:
            # Case A assertions
            old_bad = await session.get(MediaItem, "s-bad")
            assert old_bad is not None and old_bad.is_available is False
            rebound_mf = await session.get(MediaFile, "mf-st")
            assert rebound_mf is not None and rebound_mf.media_item_id != "ep-bad"
            rebound_ep = await session.get(MediaItem, rebound_mf.media_item_id)
            assert rebound_ep is not None
            new_series = await session.get(MediaItem, rebound_ep.series_id)
            assert new_series is not None and new_series.title == "怪奇物语"

            # Case B assertions: no duplicate Series created, S01E02 placed under s-tmdb
            all_series = (
                await session.scalars(
                    select(MediaItem).where(
                        MediaItem.item_type == "Series",
                        MediaItem.is_available.is_(True),
                    )
                )
            ).all()
            assert len(all_series) == 2
            assert {s.id for s in all_series} == {"s-tmdb", new_series.id}

            mf2 = await session.get(MediaFile, "mf-b2")
            assert mf2 is not None
            ep2 = await session.get(MediaItem, mf2.media_item_id)
            assert ep2 is not None
            assert ep2.series_id == "s-tmdb"
            assert ep2.season_number == 1 and ep2.episode_number == 2

            # Play state preserved intact
            ps_after = await session.get(UserPlayState, "ps-b1")
            assert ps_after is not None
            assert ps_after.media_item_id == "ep-tmdb-1"
            assert ps_after.position_ticks == minutes_to_ticks(12)
    finally:
        await engine.dispose()


async def test_admin_delete_mount_cleans_cache_media_hides_ghosts_and_dashboard_subtitles(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    sf = app.state.session_factory
    async with sf() as session:
        drive = DriveAccount(
            id="drv-adm",
            name="AdminDrive",
            provider_type="openlist",
            base_url="https://ol.example.com",
            encrypted_credentials=app.state.cipher.encrypt_json({"token": "tok"}),
            is_enabled=True,
        )
        lib = Library(id="lib-adm", name="AdmTV", collection_type="tvshows")
        mount = LibraryMount(
            id="mnt-adm",
            library_id="lib-adm",
            drive_account_id="drv-adm",
            root_external_id="/AdmTV",
            root_path="/AdmTV",
        )
        # Cache rows: one inside mount, one exact mount root, one sibling prefix NOT inside mount
        c_root = ScrapeDirectoryCache(
            drive_account_id="drv-adm",
            dir_path="/AdmTV",
            dir_path_hash=sha256_hex("/AdmTV"),
            scope_type="mixed_directory",
            source="rule",
        )
        c_inner = ScrapeDirectoryCache(
            drive_account_id="drv-adm",
            dir_path="/AdmTV/ShowA",
            dir_path_hash=sha256_hex("/AdmTV/ShowA"),
            scope_type="series",
            media_type="tv",
            tmdb_id=101,
            source="rule",
        )
        c_other = ScrapeDirectoryCache(
            drive_account_id="drv-adm",
            dir_path="/AdmTV2/ShowB",
            dir_path_hash=sha256_hex("/AdmTV2/ShowB"),
            scope_type="series",
            media_type="tv",
            tmdb_id=202,
            source="rule",
        )
        ghost_series = MediaItem(
            id="ghost-s",
            library_id="lib-adm",
            item_type="Series",
            match_key="name:ghost:0",
            match_source="filename",
            title="Ghost Series",
            sort_title="ghost series",
            is_available=False,
        )
        live_series = MediaItem(
            id="live-s",
            library_id="lib-adm",
            item_type="Series",
            match_key="name:live:2025",
            match_source="filename",
            title="Live Series",
            sort_title="live series",
            is_available=True,
        )
        live_s1 = MediaItem(
            id="live-s1",
            library_id="lib-adm",
            item_type="Season",
            match_key="season:live-s:1",
            match_source="filename",
            parent_id="live-s",
            series_id="live-s",
            season_number=1,
            title="第 1 季",
            sort_title="0001",
            is_available=True,
        )
        ghost_s2 = MediaItem(
            id="ghost-s2",
            library_id="lib-adm",
            item_type="Season",
            match_key="season:live-s:2",
            match_source="filename",
            parent_id="live-s",
            series_id="live-s",
            season_number=2,
            title="第 2 季",
            sort_title="0002",
            is_available=False,
        )
        live_e1 = MediaItem(
            id="live-e1",
            library_id="lib-adm",
            item_type="Episode",
            match_key="episode:live-s:s01e01",
            match_source="filename",
            parent_id="live-s1",
            series_id="live-s",
            season_number=1,
            episode_number=1,
            title="第 1 集",
            sort_title="00010001",
            is_available=True,
        )
        ghost_e2 = MediaItem(
            id="ghost-e2",
            library_id="lib-adm",
            item_type="Episode",
            match_key="episode:live-s:s01e02",
            match_source="filename",
            parent_id="live-s1",
            series_id="live-s",
            season_number=1,
            episode_number=2,
            title="第 2 集",
            sort_title="00010002",
            is_available=False,
        )
        avail_mf = MediaFile(
            id="mf-avail",
            media_item_id="live-e1",
            drive_account_id="drv-adm",
            library_mount_id="mnt-adm",
            drive_type="openlist",
            external_file_id="ext-avail",
            external_file_id_hash=sha256_hex("ext-avail"),
            file_name="e1.mkv",
            file_path="/AdmTV/Live/e1.mkv",
            parent_dir_path="/AdmTV/Live",
            file_size=100,
            is_available=True,
        )
        dead_mf = MediaFile(
            id="mf-dead",
            media_item_id="ghost-e2",
            drive_account_id="drv-adm",
            library_mount_id="mnt-adm",
            drive_type="openlist",
            external_file_id="ext-dead",
            external_file_id_hash=sha256_hex("ext-dead"),
            file_name="e2.mkv",
            file_path="/AdmTV/Live/e2.mkv",
            parent_dir_path="/AdmTV/Live",
            file_size=100,
            is_available=False,
        )
        sub_avail = MediaSubtitle(
            id="sub-a",
            media_file_id="mf-avail",
            drive_account_id="drv-adm",
            external_file_id="ext-sub-a",
            external_file_id_hash=sha256_hex("ext-sub-a"),
            file_name="e1.chs.srt",
            codec="srt",
            language="chi",
            display_title="简体中文",
        )
        sub_dead = MediaSubtitle(
            id="sub-d",
            media_file_id="mf-dead",
            drive_account_id="drv-adm",
            external_file_id="ext-sub-d",
            external_file_id_hash=sha256_hex("ext-sub-d"),
            file_name="e2.chs.srt",
            codec="srt",
            language="chi",
            display_title="简体中文",
        )
        session.add_all([drive, lib, mount])
        await session.flush()
        session.add_all([c_root, c_inner, c_other, ghost_series, live_series])
        await session.flush()
        session.add_all([live_s1, ghost_s2])
        await session.flush()
        session.add_all([live_e1, ghost_e2])
        await session.flush()
        session.add_all([avail_mf, dead_mf])
        await session.flush()
        session.add_all([sub_avail, sub_dead])
        await session.commit()

    # Dashboard counts only subtitles attached to available MediaFiles
    async with sf() as session:
        expected_subs = len(
            (
                await session.scalars(
                    select(MediaSubtitle)
                    .join(MediaFile, MediaFile.id == MediaSubtitle.media_file_id)
                    .where(MediaFile.is_available.is_(True))
                )
            ).all()
        )
    dash = await async_client.get("/api/admin/dashboard", headers=admin_headers)
    assert dash.status_code == 200
    assert dash.json()["counts"]["subtitles"] == expected_subs

    # GET /api/admin/media hides unavailable ghosts by default
    r_default = await async_client.get(
        "/api/admin/media?library_id=lib-adm", headers=admin_headers
    )
    assert r_default.status_code == 200
    assert [i["id"] for i in r_default.json()["items"]] == ["live-s"]

    r_all = await async_client.get(
        "/api/admin/media?library_id=lib-adm&include_unavailable=true", headers=admin_headers
    )
    assert r_all.status_code == 200
    assert {i["id"] for i in r_all.json()["items"]} == {"live-s", "ghost-s"}

    # GET /api/admin/media/{series_id} hides unavailable ghost seasons/episodes by default
    r_detail = await async_client.get("/api/admin/media/live-s", headers=admin_headers)
    assert r_detail.status_code == 200
    detail = r_detail.json()
    assert [s["id"] for s in detail["seasons"]] == ["live-s1"]
    assert [e["id"] for e in detail["seasons"][0]["episodes"]] == ["live-e1"]

    r_detail_all = await async_client.get(
        "/api/admin/media/live-s?include_unavailable=true", headers=admin_headers
    )
    assert r_detail_all.status_code == 200
    assert {s["id"] for s in r_detail_all.json()["seasons"]} == {"live-s1", "ghost-s2"}

    # DELETE /api/admin/mounts/{id} removes matching ScrapeDirectoryCache prefix only
    r_del = await async_client.delete("/api/admin/mounts/mnt-adm", headers=admin_headers)
    assert r_del.status_code == 200
    assert r_del.json()["ok"] is True
    async with sf() as session:
        remaining = (
            await session.scalars(
                select(ScrapeDirectoryCache.dir_path).where(
                    ScrapeDirectoryCache.drive_account_id == "drv-adm"
                )
            )
        ).all()
        assert remaining == ["/AdmTV2/ShowB"]


# ── 3. Scraper, NFO Validation, Confidence Gate, LLM, Assets & NextUp ────────


async def test_nfo_media_type_strict_filtering_in_scraper(tmp_path: Path) -> None:
    # Direct parser check
    tv_nfo = (
        b"<tvshow><tmdbid>555</tmdbid><imdbid>tt1234567</imdbid>"
        b"<title>WrongTV</title><plot>p</plot></tvshow>"
    )
    ep_nfo = b"<episodedetails><tmdbid>666</tmdbid><title>Ep1</title></episodedetails>"
    show_nfo = b"<tvshow><tmdbid>777</tmdbid><title>CorrectShow</title></tvshow>"
    assert parse_nfo_bytes(tv_nfo).media_type == "tv"
    assert parse_nfo_bytes(ep_nfo).media_type == "episode"

    engine, sf, cipher = await _make_isolated_db(tmp_path, "nfo_type.db")
    try:
        async with sf() as session:
            drive = DriveAccount(
                id="d1",
                name="FakeDrive",
                provider_type="openlist",
                base_url="https://ol.example.com",
                encrypted_credentials=cipher.encrypt_json({"token": "t"}),
                is_enabled=True,
            )
            m_lib = Library(id="lib-m", name="Movies", collection_type="movies")
            tv_lib = Library(id="lib-t", name="TV", collection_type="tvshows")
            m_mnt = LibraryMount(
                id="mnt-m",
                library_id="lib-m",
                drive_account_id="d1",
                root_external_id="/Movies",
                root_path="/Movies",
            )
            t_mnt = LibraryMount(
                id="mnt-t",
                library_id="lib-t",
                drive_account_id="d1",
                root_external_id="/TV",
                root_path="/TV",
            )
            movie = MediaItem(
                id="mov-1",
                library_id="lib-m",
                item_type="Movie",
                match_key="name:demo:2020",
                match_source="filename",
                title="Demo",
                sort_title="demo",
                is_available=True,
            )
            mov_file = MediaFile(
                id="mf-m",
                media_item_id="mov-1",
                drive_account_id="d1",
                library_mount_id="mnt-m",
                drive_type="openlist",
                external_file_id="ext-m",
                external_file_id_hash=sha256_hex("ext-m"),
                file_name="Demo.2020.mkv",
                file_path="/Movies/Demo/Demo.2020.mkv",
                parent_dir_path="/Movies/Demo",
                file_size=1024,
                is_available=True,
            )
            mov_dir = DriveDirectory(
                drive_account_id="d1",
                library_mount_id="mnt-m",
                external_dir_id="dir-m",
                external_dir_id_hash=sha256_hex("dir-m"),
                dir_path="/Movies/Demo",
                dir_path_hash=sha256_hex("/Movies/Demo"),
                nfo_files_json=json.dumps(
                    [
                        {
                            "external_id": "nfo-tv",
                            "name": "movie.nfo",
                            "path": "/Movies/Demo/movie.nfo",
                            "size": len(tv_nfo),
                        }
                    ]
                ),
                last_scanned_at=utcnow(),
            )
            series = MediaItem(
                id="ser-1",
                library_id="lib-t",
                item_type="Series",
                match_key="name:show:2021",
                match_source="filename",
                title="Show",
                sort_title="show",
                is_available=True,
            )
            s1 = MediaItem(
                id="ser-1-s1",
                library_id="lib-t",
                item_type="Season",
                match_key="season:ser-1:1",
                match_source="filename",
                parent_id="ser-1",
                series_id="ser-1",
                season_number=1,
                title="第 1 季",
                sort_title="0001",
                is_available=True,
            )
            e1 = MediaItem(
                id="ser-1-e1",
                library_id="lib-t",
                item_type="Episode",
                match_key="episode:ser-1:s01e01",
                match_source="filename",
                parent_id="ser-1-s1",
                series_id="ser-1",
                season_number=1,
                episode_number=1,
                title="第 1 集",
                sort_title="00010001",
                is_available=True,
            )
            ser_file = MediaFile(
                id="mf-t",
                media_item_id="ser-1-e1",
                drive_account_id="d1",
                library_mount_id="mnt-t",
                drive_type="openlist",
                external_file_id="ext-t",
                external_file_id_hash=sha256_hex("ext-t"),
                file_name="S01E01.mkv",
                file_path="/TV/Show/Season 01/S01E01.mkv",
                parent_dir_path="/TV/Show/Season 01",
                file_size=1024,
                is_available=True,
            )
            dir_s1 = DriveDirectory(
                drive_account_id="d1",
                library_mount_id="mnt-t",
                external_dir_id="dir-s1",
                external_dir_id_hash=sha256_hex("dir-s1"),
                dir_path="/TV/Show/Season 01",
                dir_path_hash=sha256_hex("/TV/Show/Season 01"),
                nfo_files_json=json.dumps(
                    [
                        {
                            "external_id": "nfo-ep",
                            "name": "ep.nfo",
                            "path": "/TV/Show/Season 01/ep.nfo",
                            "size": len(ep_nfo),
                        }
                    ]
                ),
                last_scanned_at=utcnow(),
            )
            dir_root = DriveDirectory(
                drive_account_id="d1",
                library_mount_id="mnt-t",
                external_dir_id="dir-root",
                external_dir_id_hash=sha256_hex("dir-root"),
                dir_path="/TV/Show",
                dir_path_hash=sha256_hex("/TV/Show"),
                nfo_files_json=json.dumps(
                    [
                        {
                            "external_id": "nfo-show",
                            "name": "tvshow.nfo",
                            "path": "/TV/Show/tvshow.nfo",
                            "size": len(show_nfo),
                        }
                    ]
                ),
                last_scanned_at=utcnow(),
            )
            session.add_all([drive, m_lib, tv_lib])
            await session.flush()
            session.add_all([m_mnt, t_mnt])
            await session.flush()
            session.add_all([movie, series])
            await session.flush()
            session.add_all([s1])
            await session.flush()
            session.add_all([e1])
            await session.flush()
            session.add_all([mov_file, mov_dir, ser_file, dir_s1, dir_root])
            await session.commit()

        fake_provider = _FakeTreeProvider(
            {},
            file_bytes={
                "nfo-tv": tv_nfo,
                "nfo-ep": ep_nfo,
                "nfo-show": show_nfo,
            },
        )
        scraper = ScraperService(sf, cipher)
        with _patch_scraper_provider(fake_provider):
            async with sf() as session:
                mov_ctx = await scraper._load_item_context(session, "mov-1")
                ser_ctx = await scraper._load_item_context(session, "ser-1")
            assert await scraper._try_read_nfo_from_drive(mov_ctx) is None
            got_show = await scraper._try_read_nfo_from_drive(ser_ctx)
            assert got_show is not None
            assert got_show.media_type == "tv"
            assert got_show.tmdb_id == 777
            assert got_show.title == "CorrectShow"
    finally:
        await engine.dispose()


@respx.mock
async def test_confidence_gate_rejects_garbage_and_falls_through_to_llm(tmp_path: Path) -> None:
    garbage = [
        TmdbCandidate(
            tmdb_id=999999,
            media_type="tv",
            title="Totally Unrelated",
            original_title="Totally Unrelated",
            year=2024,
        )
    ]
    assert _select_best_candidate(garbage, "xyz_garbage", 2024) is None

    engine, sf, cipher = await _make_isolated_db(tmp_path, "gate_llm.db")
    try:
        await _configure_tmdb_and_llm(sf, cipher, llm_enabled=True)
        async with sf() as session:
            drive = DriveAccount(
                id="d1",
                name="Fake",
                provider_type="openlist",
                base_url="https://ol.example.com",
                encrypted_credentials=cipher.encrypt_json({"token": "t"}),
                is_enabled=True,
            )
            lib = Library(id="tv1", name="TV", collection_type="tvshows")
            mnt = LibraryMount(
                id="m1",
                library_id="tv1",
                drive_account_id="d1",
                root_external_id="/TV",
                root_path="/TV",
            )
            series = MediaItem(
                id="ser-g",
                library_id="tv1",
                item_type="Series",
                match_key="name:xyz_garbage:0",
                match_source="filename",
                title="xyz_garbage",
                sort_title="xyz_garbage",
                is_available=True,
            )
            s1 = MediaItem(
                id="ser-g-s1",
                library_id="tv1",
                item_type="Season",
                match_key="season:ser-g:1",
                match_source="filename",
                parent_id="ser-g",
                series_id="ser-g",
                season_number=1,
                title="第 1 季",
                sort_title="0001",
                is_available=True,
            )
            e1 = MediaItem(
                id="ser-g-e1",
                library_id="tv1",
                item_type="Episode",
                match_key="episode:ser-g:s01e01",
                match_source="filename",
                parent_id="ser-g-s1",
                series_id="ser-g",
                season_number=1,
                episode_number=1,
                title="第 1 集",
                sort_title="00010001",
                is_available=True,
            )
            mf = MediaFile(
                id="mf-g",
                media_item_id="ser-g-e1",
                drive_account_id="d1",
                library_mount_id="m1",
                drive_type="openlist",
                external_file_id="ext-g",
                external_file_id_hash=sha256_hex("ext-g"),
                file_name="S01E01.mkv",
                file_path="/TV/xyz_garbage/Season 01/S01E01.mkv",
                parent_dir_path="/TV/xyz_garbage/Season 01",
                file_size=100,
                is_available=True,
            )
            session.add_all([drive, lib, mnt, series, s1, e1, mf])
            await session.commit()

        llm_calls = 0

        def _tmdb_search(request: httpx.Request) -> httpx.Response:
            q = request.url.params.get("query", "")
            if q == "xyz_garbage":
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "id": 999999,
                                "name": "Totally Unrelated",
                                "original_name": "Totally Unrelated",
                                "first_air_date": "2024-01-01",
                            }
                        ]
                    },
                )
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 12345,
                            "name": "鬼怪",
                            "original_name": "쓸쓸하고 찬란하神 - 도깨비",
                            "first_air_date": "2016-12-02",
                        }
                    ]
                },
            )

        def _llm_handler(_request: httpx.Request) -> httpx.Response:
            nonlocal llm_calls
            llm_calls += 1
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "type": "tv",
                                        "title": "鬼怪",
                                        "original_title": "쓸쓸하고 찬란하神 - 도깨비",
                                        "search_queries": ["鬼怪", "Goblin"],
                                        "year": 2016,
                                    }
                                )
                            }
                        }
                    ]
                },
            )

        respx.get("https://api.themoviedb.org/3/search/tv").mock(side_effect=_tmdb_search)
        respx.get("https://api.themoviedb.org/3/tv/12345").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": 12345,
                    "name": "孤单又灿烂的神：鬼怪",
                    "original_name": "쓸쓸하고 찬란하神 - 도깨비",
                    "first_air_date": "2016-12-02",
                    "overview": "demo",
                    "poster_path": "/goblin.jpg",
                    "backdrop_path": "/goblin_bg.jpg",
                    "genres": [],
                },
            )
        )
        respx.get("https://api.themoviedb.org/3/tv/12345/season/1").mock(
            return_value=httpx.Response(
                200, json={"season_number": 1, "name": "第 1 季", "episodes": []}
            )
        )
        respx.post("https://llm.example.com/v1/chat/completions").mock(side_effect=_llm_handler)

        scraper = ScraperService(sf, cipher)
        outcome = await scraper.scrape_item("ser-g")
        assert outcome.succeeded is True
        assert llm_calls == 1

        async with sf() as session:
            updated = await session.get(MediaItem, "ser-g")
            assert updated is not None
            assert updated.tmdb_id == 12345
            assert updated.match_source == "llm"
    finally:
        await engine.dispose()


@respx.mock
async def test_season_year_tolerance_and_cross_language_merge_with_season1(tmp_path: Path) -> None:
    engine, sf, cipher = await _make_isolated_db(tmp_path, "season_year_merge.db")
    try:
        await _configure_tmdb_and_llm(sf, cipher, llm_enabled=True)
        async with sf() as session:
            drive = DriveAccount(
                id="d1",
                name="Fake",
                provider_type="openlist",
                base_url="https://ol.example.com",
                encrypted_credentials=cipher.encrypt_json({"token": "t"}),
                is_enabled=True,
            )
            lib = Library(id="tv1", name="TV", collection_type="tvshows")
            mnt = LibraryMount(
                id="m1",
                library_id="tv1",
                drive_account_id="d1",
                root_external_id="/TV",
                root_path="/TV",
            )
            # Existing already-scraped Season 1 series
            s1_root = MediaItem(
                id="kanako-s1-root",
                library_id="tv1",
                item_type="Series",
                match_key="tmdb:270001",
                match_source="tmdb",
                tmdb_id=270001,
                title="幸福伽菜子的快乐杀手生活",
                sort_title="幸福伽菜子的快乐杀手生活",
                year=2025,
                is_available=True,
            )
            s1_sea = MediaItem(
                id="kanako-sea-1",
                library_id="tv1",
                item_type="Season",
                match_key="season:kanako-s1-root:1",
                match_source="tmdb",
                parent_id="kanako-s1-root",
                series_id="kanako-s1-root",
                season_number=1,
                title="第 1 季",
                sort_title="0001",
                is_available=True,
            )
            s1_ep = MediaItem(
                id="kanako-e1",
                library_id="tv1",
                item_type="Episode",
                match_key="episode:kanako-s1-root:s01e01",
                match_source="tmdb",
                parent_id="kanako-sea-1",
                series_id="kanako-s1-root",
                season_number=1,
                episode_number=1,
                title="EP1",
                sort_title="00010001",
                is_available=True,
            )
            mf1 = MediaFile(
                id="mf-k1",
                media_item_id="kanako-e1",
                drive_account_id="d1",
                library_mount_id="m1",
                drive_type="openlist",
                external_file_id="ext-k1",
                external_file_id_hash=sha256_hex("ext-k1"),
                file_name="S01E01.mp4",
                file_path="/TV/幸福伽菜子的快乐杀手生活 (2025)/Season 01/S01E01.mp4",
                parent_dir_path="/TV/幸福伽菜子的快乐杀手生活 (2025)/Season 01",
                file_size=100,
                is_available=True,
            )
            # Newly scanned Season 2 folder with season year 2026
            s2_root = MediaItem(
                id="kanako-s2-root",
                library_id="tv1",
                item_type="Series",
                match_key="name:幸福伽菜子的快乐杀手生活:2026",
                match_source="filename",
                title="幸福伽菜子的快乐杀手生活",
                sort_title="幸福伽菜子的快乐杀手生活",
                year=2026,
                is_available=True,
            )
            s2_sea = MediaItem(
                id="kanako-sea-2",
                library_id="tv1",
                item_type="Season",
                match_key="season:kanako-s2-root:2",
                match_source="filename",
                parent_id="kanako-s2-root",
                series_id="kanako-s2-root",
                season_number=2,
                title="第 2 季",
                sort_title="0002",
                is_available=True,
            )
            s2_ep = MediaItem(
                id="kanako-e2",
                library_id="tv1",
                item_type="Episode",
                match_key="episode:kanako-s2-root:s02e01",
                match_source="filename",
                parent_id="kanako-sea-2",
                series_id="kanako-s2-root",
                season_number=2,
                episode_number=1,
                title="第 1 集",
                sort_title="00020001",
                is_available=True,
            )
            mf2 = MediaFile(
                id="mf-k2",
                media_item_id="kanako-e2",
                drive_account_id="d1",
                library_mount_id="m1",
                drive_type="openlist",
                external_file_id="ext-k2",
                external_file_id_hash=sha256_hex("ext-k2"),
                file_name="幸福伽菜子的快乐杀手生活S2E1.婚姻与健美字幕组.mp4",
                file_path="/TV/幸福伽菜子的快乐杀手生活S2（2026）/幸福伽菜子的快乐杀手生活S2E1.婚姻与健美字幕组.mp4",
                parent_dir_path="/TV/幸福伽菜子的快乐杀手生活S2（2026）",
                file_size=100,
                is_available=True,
            )
            session.add_all(
                [drive, lib, mnt, s1_root, s1_sea, s1_ep, mf1, s2_root, s2_sea, s2_ep, mf2]
            )
            await session.commit()

        seen_year_params: list[str | None] = []

        def _tmdb_search_tv(request: httpx.Request) -> httpx.Response:
            seen_year_params.append(request.url.params.get("first_air_date_year"))
            q = request.url.params.get("query", "")
            # Simulate TMDB only matching via Japanese original_title returned by LLM
            if q == "幸せカナコの殺し屋生活":
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "id": 270001,
                                "name": "幸福伽菜子的快乐杀手生活",
                                "original_name": "幸せカナコの殺し屋生活",
                                "first_air_date": "2025-02-28",
                            }
                        ]
                    },
                )
            return httpx.Response(200, json={"results": []})

        respx.get("https://api.themoviedb.org/3/search/tv").mock(side_effect=_tmdb_search_tv)
        respx.get("https://api.themoviedb.org/3/tv/270001").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": 270001,
                    "name": "幸福伽菜子的快乐杀手生活",
                    "original_name": "幸せカナコの殺し屋生活",
                    "first_air_date": "2025-02-28",
                    "poster_path": "/kanako.jpg",
                    "backdrop_path": "/kanako_bg.jpg",
                    "genres": [],
                },
            )
        )
        respx.get("https://api.themoviedb.org/3/tv/270001/season/1").mock(
            return_value=httpx.Response(
                200, json={"season_number": 1, "name": "第 1 季", "episodes": []}
            )
        )
        respx.get("https://api.themoviedb.org/3/tv/270001/season/2").mock(
            return_value=httpx.Response(
                200, json={"season_number": 2, "name": "第 2 季", "episodes": []}
            )
        )
        respx.post("https://llm.example.com/v1/chat/completions").mock(
            return_value=httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "type": "tv",
                                        "title": "幸福伽菜子的快乐杀手生活",
                                        "original_title": "幸せカナコの殺し屋生活",
                                        "search_queries": [
                                            "幸福伽菜子的快乐杀手生活",
                                            "Happy Kanako's Killer Life",
                                            "幸せカナコの殺し屋生活",
                                        ],
                                        "year": 2025,
                                    }
                                )
                            }
                        }
                    ]
                },
            )
        )

        scraper = ScraperService(sf, cipher)
        outcome = await scraper.scrape_item("kanako-s2-root")
        assert outcome.succeeded is True
        assert outcome.merged is True
        assert outcome.winner_item_id == "kanako-s1-root"
        # Layer 1 must NOT send first_air_date_year=2026 when year_is_season_year=True
        assert "2026" not in seen_year_params

        async with sf() as session:
            series_rows = (
                await session.scalars(select(MediaItem).where(MediaItem.item_type == "Series"))
            ).all()
            assert [r.id for r in series_rows] == ["kanako-s1-root"]
            seasons = sorted(
                (
                    await session.scalars(
                        select(MediaItem.season_number).where(
                            MediaItem.series_id == "kanako-s1-root",
                            MediaItem.item_type == "Season",
                        )
                    )
                ).all()
            )
            assert seasons == [1, 2]
    finally:
        await engine.dispose()


@respx.mock
async def test_llm_reasoning_model_compatibility_retry_and_sanitize() -> None:
    assert (
        sanitize_prompt_path("剧集/\u200b幸福\ufeff伽菜子\u202e/S02E01.mp4")
        == "剧集/幸福伽菜子/S02E01.mp4"
    )

    think_content = (
        '<think>内部推理含 {tmdb-999} 草稿 {"type":"movie","title":"Wrong"}</think>'
        "```json\n"
        '{"type":"series","title":"无耻之徒：耻辱堂","original_title":"Shameless Hall of Shame",'
        '"search_queries":["无耻之徒：耻辱堂","Shameless Hall of Shame",'
        '"q3","q4","q5","q6_truncated"],'
        '"year":"2020"}\n```'
    )

    # Case 1: think block + alias normalization + truncation + year coercion
    respx.post("https://llm1.example.com/v1/chat/completions").mock(
        return_value=httpx.Response(
            200, json={"choices": [{"message": {"content": think_content}}]}
        )
    )
    async with OpenAICompatibleLlmClient(base_url="https://llm1.example.com/v1") as client:
        r1 = await client.parse_media_path("Shameless/S01E01.mkv", hint_type="tv")
    assert r1.type == "tv"
    assert r1.title == "无耻之徒：耻辱堂"
    assert r1.original_title == "Shameless Hall of Shame"
    assert len(r1.search_queries) == 5
    assert "q6_truncated" not in r1.search_queries
    assert r1.year == 2020

    # Case 2: empty content, JSON inside reasoning_content
    respx.post("https://llm2.example.com/v1/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "",
                            "reasoning_content": (
                                'thinking... {"type":"tv","title":"怪奇物语","year":2016}'
                            ),
                        }
                    }
                ]
            },
        )
    )
    async with OpenAICompatibleLlmClient(base_url="https://llm2.example.com/v1") as client:
        r2 = await client.parse_media_path("ST/S01E01.mkv", hint_type="tv")
    assert r2.type == "tv" and r2.title == "怪奇物语" and r2.year == 2016

    # Case 3: HTTP 400 on response_format triggers single retry without response_format
    seen_payloads: list[dict[str, Any]] = []

    def _retry_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_payloads.append(body)
        if len(seen_payloads) == 1:
            assert "response_format" in body
            return httpx.Response(400, json={"error": "response_format unsupported"})
        assert "response_format" not in body
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": '{"type":"movie","title":"流浪地球","year":2019}'}}
                ]
            },
        )

    respx.post("https://llm3.example.com/v1/chat/completions").mock(side_effect=_retry_handler)
    async with OpenAICompatibleLlmClient(base_url="https://llm3.example.com/v1") as client:
        r3 = await client.parse_media_path("流浪地球/2019.mkv", hint_type="movie")
    assert len(seen_payloads) == 2
    assert r3.type == "movie" and r3.title == "流浪地球" and r3.year == 2019


@respx.mock
async def test_batch_scrape_skips_ghosts_reuses_llm_client_and_heals_mixed_cache(
    tmp_path: Path,
) -> None:
    engine, sf, cipher = await _make_isolated_db(tmp_path, "batch_heal.db")
    try:
        await _configure_tmdb_and_llm(sf, cipher, llm_enabled=True)
        async with sf() as session:
            drive = DriveAccount(
                id="d1",
                name="Fake",
                provider_type="openlist",
                base_url="https://ol.example.com",
                encrypted_credentials=cipher.encrypt_json({"token": "t"}),
                is_enabled=True,
            )
            lib = Library(id="tv1", name="TV", collection_type="tvshows")
            mnt = LibraryMount(
                id="m1",
                library_id="tv1",
                drive_account_id="d1",
                root_external_id="/TV",
                root_path="/TV",
            )
            ghost = MediaItem(
                id="ghost-item",
                library_id="tv1",
                item_type="Series",
                match_key="name:ghost_xyz:0",
                match_source="filename",
                title="ghost_xyz",
                sort_title="ghost_xyz",
                is_available=False,
            )
            s_a = MediaItem(
                id="ser-a",
                library_id="tv1",
                item_type="Series",
                match_key="name:unmatched_a:0",
                match_source="filename",
                title="unmatched_a",
                sort_title="unmatched_a",
                is_available=True,
            )
            sa_s1 = MediaItem(
                id="ser-a-s1",
                library_id="tv1",
                item_type="Season",
                match_key="season:ser-a:1",
                match_source="filename",
                parent_id="ser-a",
                series_id="ser-a",
                season_number=1,
                title="第 1 季",
                sort_title="0001",
                is_available=True,
            )
            sa_e1 = MediaItem(
                id="ser-a-e1",
                library_id="tv1",
                item_type="Episode",
                match_key="episode:ser-a:s01e01",
                match_source="filename",
                parent_id="ser-a-s1",
                series_id="ser-a",
                season_number=1,
                episode_number=1,
                title="第 1 集",
                sort_title="00010001",
                is_available=True,
            )
            mf_a = MediaFile(
                id="mf-a",
                media_item_id="ser-a-e1",
                drive_account_id="d1",
                library_mount_id="m1",
                drive_type="openlist",
                external_file_id="ext-a",
                external_file_id_hash=sha256_hex("ext-a"),
                file_name="S01E01.mkv",
                file_path="/TV/MyShow/Season 01/S01E01.mkv",
                parent_dir_path="/TV/MyShow/Season 01",
                file_size=100,
                is_available=True,
            )
            # Stale mixed_directory cache for non-root /TV/MyShow
            stale_cache = ScrapeDirectoryCache(
                drive_account_id="d1",
                dir_path="/TV/MyShow",
                dir_path_hash=sha256_hex("/TV/MyShow"),
                scope_type="mixed_directory",
                source="rule",
            )
            task = ScrapeTask(id="task-1", library_id="tv1", status="pending")
            session.add_all([drive, lib, mnt, ghost, s_a, sa_s1, sa_e1, mf_a, stale_cache, task])
            await session.commit()

        respx.get("https://api.themoviedb.org/3/search/tv").mock(
            side_effect=lambda req: httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 88888,
                            "name": "真剧名",
                            "original_name": "RealShow",
                            "first_air_date": "2023-01-01",
                        }
                    ]
                    if req.url.params.get("query") == "真剧名"
                    else []
                },
            )
        )
        respx.get("https://api.themoviedb.org/3/tv/88888").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": 88888,
                    "name": "真剧名",
                    "original_name": "RealShow",
                    "first_air_date": "2023-01-01",
                    "poster_path": "/real.jpg",
                    "backdrop_path": "/real_bg.jpg",
                    "genres": [],
                },
            )
        )
        respx.get("https://api.themoviedb.org/3/tv/88888/season/1").mock(
            return_value=httpx.Response(
                200, json={"season_number": 1, "name": "第 1 季", "episodes": []}
            )
        )
        respx.post("https://llm.example.com/v1/chat/completions").mock(
            return_value=httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"content": '{"type":"tv","title":"真剧名","year":2023}'}}
                    ]
                },
            )
        )

        created_llm_clients = 0
        scraper = ScraperService(sf, cipher)
        orig_create_llm = scraper.create_llm_client

        def _spy_create_llm(cfg: Any) -> OpenAICompatibleLlmClient:
            nonlocal created_llm_clients
            created_llm_clients += 1
            return orig_create_llm(cfg)

        with patch.object(scraper, "create_llm_client", side_effect=_spy_create_llm):
            await scraper._run_library_scrape("tv1", "task-1", force=False)

        assert created_llm_clients == 1
        async with sf() as session:
            done_task = await session.get(ScrapeTask, "task-1")
            assert done_task is not None
            assert done_task.status == "succeeded"
            assert done_task.total_items == 1  # ghost skipped
            assert done_task.succeeded_items == 1

            healed = await session.scalar(
                select(ScrapeDirectoryCache).where(ScrapeDirectoryCache.dir_path == "/TV/MyShow")
            )
            assert healed is not None
            assert healed.scope_type == "series"
            assert healed.media_type == "tv"
            assert healed.tmdb_id == 88888
    finally:
        await engine.dispose()


@respx.mock
async def test_cover_fallback_season0_404_placeholder_badge_and_next_up(tmp_path: Path) -> None:
    engine, sf, cipher = await _make_isolated_db(tmp_path, "covers_nextup.db")
    try:
        await _configure_tmdb_and_llm(sf, cipher, llm_enabled=False)
        async with sf() as session:
            user = User(id="u1", username="u", password_hash="x", is_admin=False, is_active=True)
            lib = Library(id="tv1", name="TV", collection_type="tvshows")
            series = MediaItem(
                id="ser-c",
                library_id="tv1",
                item_type="Series",
                match_key="name:demo:2024",
                match_source="filename",
                title="Demo Show",
                sort_title="demo show",
                is_available=True,
            )
            s0 = MediaItem(
                id="ser-c-s0",
                library_id="tv1",
                item_type="Season",
                match_key="season:ser-c:0",
                match_source="filename",
                parent_id="ser-c",
                series_id="ser-c",
                season_number=0,
                title="第 0 季",
                sort_title="0000",
                image_tag="old-s0-tag",
                is_available=True,
            )
            e01 = MediaItem(
                id="ser-c-s0e1",
                library_id="tv1",
                item_type="Episode",
                match_key="episode:ser-c:s00e01",
                match_source="filename",
                parent_id="ser-c-s0",
                series_id="ser-c",
                season_number=0,
                episode_number=1,
                title="SP1",
                sort_title="00000001",
                image_tag="old-e01-tag",
                is_available=True,
            )
            s2 = MediaItem(
                id="ser-c-s2",
                library_id="tv1",
                item_type="Season",
                match_key="season:ser-c:2",
                match_source="filename",
                parent_id="ser-c",
                series_id="ser-c",
                season_number=2,
                title="第 2 季",
                sort_title="0002",
                is_available=True,
            )
            e20 = MediaItem(
                id="ser-c-s2e0",
                library_id="tv1",
                item_type="Episode",
                match_key="episode:ser-c:s02e00",
                match_source="filename",
                parent_id="ser-c-s2",
                series_id="ser-c",
                season_number=2,
                episode_number=0,
                title="EP0",
                sort_title="00020000",
                is_available=True,
            )
            e21 = MediaItem(
                id="ser-c-s2e1",
                library_id="tv1",
                item_type="Episode",
                match_key="episode:ser-c:s02e01",
                match_source="filename",
                parent_id="ser-c-s2",
                series_id="ser-c",
                season_number=2,
                episode_number=1,
                title="EP1",
                sort_title="00020001",
                is_available=True,
            )
            session.add_all([user, lib, series, s0, e01, s2, e20, e21])
            await session.commit()

        # Scrape override: Season 0 returns 404, Season 2 returns empty episodes
        respx.get("https://api.themoviedb.org/3/tv/33333").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": 33333,
                    "name": "Demo Show",
                    "original_name": "Demo Show",
                    "first_air_date": "2024-01-01",
                    "poster_path": "/series_poster.jpg",
                    "backdrop_path": "/series_backdrop.jpg",
                    "genres": [],
                },
            )
        )
        respx.get("https://api.themoviedb.org/3/tv/33333/season/0").mock(
            return_value=httpx.Response(404, json={"status_message": "Not found"})
        )
        respx.get("https://api.themoviedb.org/3/tv/33333/season/2").mock(
            return_value=httpx.Response(
                200, json={"season_number": 2, "name": "第 2 季", "episodes": []}
            )
        )

        scraper = ScraperService(sf, cipher)
        res = await scraper.override_tmdb("ser-c", tmdb_id=33333, lock_metadata=False)
        assert res.succeeded is True

        async with sf() as session:
            s0_db = await session.get(MediaItem, "ser-c-s0")
            e01_db = await session.get(MediaItem, "ser-c-s0e1")
            assert s0_db is not None
            assert s0_db.title == "特别篇"
            assert s0_db.poster_path == "https://image.tmdb.org/t/p/w500/series_poster.jpg"
            assert s0_db.image_tag != "old-s0-tag"
            assert e01_db is not None
            assert e01_db.image_tag != "old-e01-tag"

        # AssetProxyService fallback: Episode without still_path uses parent series backdrop/poster
        png_poster = _make_solid_png_bytes((30, 80, 160))
        png_backdrop = _make_solid_png_bytes((160, 40, 80))
        async with sf() as session:
            ser_db = await session.get(MediaItem, "ser-c")
            assert ser_db is not None
            expected_poster_url = ser_db.poster_path
            expected_bg_url = ser_db.backdrop_path
            assert expected_poster_url is not None
            assert expected_bg_url is not None

        poster_route = respx.get(expected_poster_url).mock(
            return_value=httpx.Response(
                200, content=png_poster, headers={"Content-Type": "image/png"}
            )
        )
        bg_route = respx.get(expected_bg_url).mock(
            return_value=httpx.Response(
                200, content=png_backdrop, headers={"Content-Type": "image/png"}
            )
        )

        assets = AssetProxyService(
            session_factory=sf,
            cipher=cipher,
            poster_cache_dir=tmp_path / "poster_cache",
            subtitle_cache_dir=tmp_path / "sub_cache",
            asset_cache_max_mb=16,
            mock_media_dir=tmp_path / "mock",
        )
        ep_primary = await assets.get_item_image("ser-c-s0e1", "Primary")
        assert ep_primary.data == png_poster
        assert poster_route.called
        ep_backdrop = await assets.get_item_image("ser-c-s0e1", "Backdrop")
        assert ep_backdrop.data == png_backdrop
        assert bg_route.called

        # Season without its own poster_path falls back to parent series poster
        async with sf() as session:
            s2_db = await session.get(MediaItem, "ser-c-s2")
            assert s2_db is not None
            s2_db.poster_path = None
            await session.commit()
        s2_primary = await assets.get_item_image("ser-c-s2", "Primary")
        assert s2_primary.data == png_poster

        # Placeholder badge rendering must preserve 0 (S00E01 and S02E00)
        badges: list[str] = []
        orig_render = assets._get_mock_or_placeholder_poster
        with patch("cloudemby.services.assets._render_placeholder_png") as mock_render:
            mock_render.return_value = png_poster
            orig_render(
                item_id="x1",
                raw_ref=None,
                image_type="Primary",
                title="SP1",
                year=2024,
                item_type="Episode",
                season_no=0,
                ep_no=1,
            )
            badges.append(mock_render.call_args.kwargs["badge"])
            orig_render(
                item_id="x2",
                raw_ref=None,
                image_type="Primary",
                title="EP0",
                year=2024,
                item_type="Episode",
                season_no=2,
                ep_no=0,
            )
            badges.append(mock_render.call_args.kwargs["badge"])
        assert badges == ["S00E01", "S02E00"]

        # get_next_up must NOT place Season 0 specials ahead of regular episodes
        mq = MediaQueryService()
        async with sf() as session:
            next_up = await mq.get_next_up(session, user_id="u1", series_id="ser-c")
            assert len(next_up) == 1
            assert next_up[0].season_number == 2
            assert next_up[0].episode_number == 0
    finally:
        await engine.dispose()


# ── 4. SQLite Concurrency, Pragmas, Retry & verify_token Resilience ───────────


async def test_sqlite_pragmas_and_run_with_sqlite_retry(tmp_path: Path) -> None:
    engine, _sf, _cipher = await _make_isolated_db(tmp_path, "pragmas.db")
    try:
        async with engine.connect() as conn:
            busy_timeout = await conn.scalar(text("PRAGMA busy_timeout"))
            foreign_keys = await conn.scalar(text("PRAGMA foreign_keys"))
            journal_mode = await conn.scalar(text("PRAGMA journal_mode"))
            assert int(busy_timeout) >= 30000
            assert int(foreign_keys) == 1
            assert str(journal_mode).lower() == "wal"
    finally:
        await engine.dispose()

    # Transient SQLite lock retries and succeeds
    attempts = 0

    async def _flaky() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise _make_locked_error("database is locked")
        return "ok"

    assert (
        await run_with_sqlite_retry(_flaky, max_attempts=5, base_delay=0.005, max_delay=0.01)
        == "ok"
    )
    assert attempts == 3

    # IntegrityError MUST fail immediately without retry
    int_attempts = 0

    async def _integrity_boom() -> None:
        nonlocal int_attempts
        int_attempts += 1
        raise IntegrityError("INSERT ...", {}, Exception("UNIQUE constraint failed"))

    with pytest.raises(IntegrityError):
        await run_with_sqlite_retry(_integrity_boom, max_attempts=5, base_delay=0.005)
    assert int_attempts == 1


async def test_verify_token_skips_frequent_writes_and_survives_sqlite_lock(
    tmp_path: Path,
) -> None:
    engine, sf, _cipher = await _make_isolated_db(tmp_path, "auth_lock.db")
    auth = AuthService()
    try:
        async with sf() as session:
            user = User(
                id="u-auth",
                username="alice",
                password_hash="x",
                is_admin=True,
                is_active=True,
            )
            session.add(user)
            await session.commit()
            issued = await auth.issue_token(session, user, token_scope="emby")
            raw_token = issued.token
            token_id = issued.token_id

        # 1. Within 60s window: must NOT execute UPDATE on UserToken
        async with sf() as session:
            orig_execute = session.execute
            update_calls = 0

            async def _spy_execute(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                nonlocal update_calls
                if str(stmt).lstrip().upper().startswith("UPDATE "):
                    update_calls += 1
                return await orig_execute(stmt, *args, **kwargs)

            with patch.object(session, "execute", side_effect=_spy_execute):
                verified = await auth.verify_token(session, raw_token, required_scope="emby")
            assert verified is not None
            assert update_calls == 0

        # 2. Age last_used_at past 60s, then inject SQLite locked error on UPDATE
        old_ts = datetime.now(UTC) - timedelta(seconds=120)
        async with sf() as session:
            tok = await session.get(UserToken, token_id)
            assert tok is not None
            tok.last_used_at = old_ts
            await session.commit()

        async with sf() as session:
            orig_execute = session.execute

            async def _lock_on_update(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                if str(stmt).lstrip().upper().startswith("UPDATE "):
                    raise _make_locked_error("database is locked")
                return await orig_execute(stmt, *args, **kwargs)

            with patch.object(session, "execute", side_effect=_lock_on_update):
                verified_after = await auth.verify_token(session, raw_token, required_scope="emby")

        # Session is closed; reading scalar fields must not raise DetachedInstanceError
        # or MissingGreenlet.
        assert verified_after is not None
        v_user, v_token = verified_after
        assert v_user.id == "u-auth"
        assert v_user.username == "alice"
        assert v_token.id == token_id
        assert v_token.token_scope == "emby"
    finally:
        await engine.dispose()


# ── 5. Review Fix Regressions (B1, H1-H4, M1-M4, Low #1-#3) ──────────────────


@respx.mock
async def test_b1_llm_json_scanner_never_hangs_on_braces_outside_think() -> None:
    t0 = time.monotonic()
    noisy_ok = (
        'Result uses {tmdb-999} and {edition-4K} tags; draft {bad json} -> '
        '{"type":"tv","title":"怪奇物语","year":2016}'
    )
    objs = _iter_balanced_json_objects(noisy_ok)
    assert objs == [{"type": "tv", "title": "怪奇物语", "year": 2016}]

    many_open = "{{" * 5000
    assert _iter_balanced_json_objects(many_open) == []
    deeply_nested = '{"a":' * 13000
    assert _iter_balanced_json_objects(deeply_nested) == []
    assert _iter_balanced_json_objects(deeply_nested + "}") == []
    elapsed = time.monotonic() - t0
    assert elapsed < 1.0

    # End-to-end client check with braces outside <think> and pathological "{{" * 5000
    respx.post("https://llm-b1-ok.example.com/v1/chat/completions").mock(
        return_value=httpx.Response(
            200, json={"choices": [{"message": {"content": noisy_ok}}]}
        )
    )
    async with OpenAICompatibleLlmClient(base_url="https://llm-b1-ok.example.com/v1") as client:
        parsed = await client.parse_media_path("ST/S01E01.mkv", hint_type="tv")
    assert parsed.type == "tv" and parsed.title == "怪奇物语" and parsed.year == 2016

    respx.post("https://llm-b1-bad.example.com/v1/chat/completions").mock(
        return_value=httpx.Response(
            200, json={"choices": [{"message": {"content": many_open}}]}
        )
    )
    async with OpenAICompatibleLlmClient(base_url="https://llm-b1-bad.example.com/v1") as client:
        with pytest.raises(LlmError):
            await client.parse_media_path("ST/S01E01.mkv", hint_type="tv")


async def test_h1_scanner_deduplicates_duplicate_external_ids(tmp_path: Path) -> None:
    engine, sf, cipher = await _make_isolated_db(tmp_path, "dup_ext.db")
    try:
        async with sf() as session:
            drive = DriveAccount(
                id="d1",
                name="DupDrive",
                provider_type="openlist",
                base_url="https://ol.example.com",
                encrypted_credentials=cipher.encrypt_json({"token": "t"}),
                is_enabled=True,
            )
            lib = Library(id="tv1", name="TV", collection_type="tvshows")
            mount = LibraryMount(
                id="m1",
                library_id="tv1",
                drive_account_id="d1",
                root_external_id="/TV",
                root_path="/TV",
                scan_mode="full",
            )
            session.add_all([drive, lib, mount])
            await session.commit()

        # Simulate flaky remote pagination returning the same external_id twice
        dup1 = _make_file("/TV/Show (2024)/Season 01/S01E01.mkv", ext_id="dup-ext-1")
        dup2 = _make_file("/TV/Show (2024)/Season 01/S01E01.copy.mkv", ext_id="dup-ext-1")
        unique = _make_file("/TV/Show (2024)/Season 01/S01E02.mkv", ext_id="uniq-ext-2")
        tree = {
            "/TV": [_make_dir("/TV/Show (2024)")],
            "/TV/Show (2024)": [_make_dir("/TV/Show (2024)/Season 01")],
            "/TV/Show (2024)/Season 01": [dup1, dup2, unique],
        }
        scanner = ScannerService(sf, cipher)
        with _patch_provider(_FakeTreeProvider(tree)):
            res = await scanner.scan_mount("m1")
        assert res.status == "succeeded"
        assert res.added_files == 2

        async with sf() as session:
            files = (await session.scalars(select(MediaFile))).all()
            assert len(files) == 2
            assert {f.external_file_id for f in files} == {"dup-ext-1", "uniq-ext-2"}
    finally:
        await engine.dispose()


def test_h3_h4_m1_low3_parser_boundaries_and_special_title_cleaning() -> None:
    # H3: filename_title only when substantive text precedes season/episode marker
    assert (
        parse_media_path(
            "/TV/Show/Season 01/S01E01.Pilot.mkv",
            collection_type="tvshows",
            mount_root="/TV",
        ).filename_title
        is None
    )
    assert (
        parse_media_path(
            "/TV/Show/Season 01/S01E01 - 序幕.mkv",
            collection_type="tvshows",
            mount_root="/TV",
        ).filename_title
        is None
    )
    assert (
        parse_media_path(
            "/TV/开端 (2022)/Season 01/01.开端.mkv",
            collection_type="tvshows",
            mount_root="/TV",
        ).filename_title
        is None
    )
    assert (
        parse_media_path(
            "/TV/Show/Season 01/E03[更多关注微信公众号：追影助手].mp4",
            collection_type="tvshows",
            mount_root="/TV",
        ).filename_title
        is None
    )
    assert (
        parse_media_path(
            "/TV/Show/Season 01/[1080p] S01E01.Pilot.mkv",
            collection_type="tvshows",
            mount_root="/TV",
        ).filename_title
        is None
    )
    st = parse_media_path(
        "/TV/怪奇物语 (2016)/Season 01/Stranger.Things.S01E01.mkv",
        collection_type="tvshows",
        mount_root="/TV",
    )
    assert st.filename_title == "Stranger Things"

    # H4: Regular season dirs with leading episode numbers or series title keywords
    p_bts = parse_media_path(
        "/TV/幕后之王 (2019)/Season 01/01.幕后之王.mkv",
        collection_type="tvshows",
        mount_root="/TV",
    )
    assert (p_bts.season, p_bts.episode, p_bts.is_special) == (1, 1, False)

    p_kb = parse_media_path(
        "/TV/狂飙 (2023)/Season 01/05.幕后黑手.mkv",
        collection_type="tvshows",
        mount_root="/TV",
    )
    assert (p_kb.season, p_kb.episode, p_kb.is_special) == (1, 5, False)

    p_bb = parse_media_path(
        "/TV/Breaking Bad (2008)/Season 01/03.Special.Delivery.mkv",
        collection_type="tvshows",
        mount_root="/TV",
    )
    assert (p_bb.season, p_bb.episode, p_bb.is_special) == (1, 3, False)

    p_bts_bare = parse_media_path(
        "/TV/幕后之王 (2019)/Season 01/幕后之王.mkv",
        collection_type="tvshows",
        mount_root="/TV",
    )
    assert p_bts_bare.season == 1 and p_bts_bare.is_special is False

    # Genuine unnumbered specials remain Season 0
    for sp_path in (
        "/TV/顶楼 (2020)/Season 01/特辑.mkv",
        "/TV/顶楼 (2020)/Season 03/特辑-540天的故事.mp4",
        "/TV/顶楼 (2020)/Season 03/特辑.mp4",
        "/TV/W-两个世界 (2016)/Specials/中秋特辑-未完成的故事.mkv",
    ):
        sp = parse_media_path(sp_path, collection_type="tvshows", mount_root="/TV")
        assert (sp.season, sp.episode, sp.is_special) == (0, None, True)

    # M1: _EP_RE, _LEADING_NUM_RE, _NUM_UNIT_TAIL_RE, match_key <= 255
    plan_e = parse_media_path(
        "/TV/Plan E/Season 01/Plan.E.2024.1080p.mkv",
        collection_type="tvshows",
        mount_root="/TV",
    )
    assert plan_e.episode != 2024

    ep02_cjk = parse_media_path(
        "/TV/开端 (2022)/Season 01/EP02开端.mkv",
        collection_type="tvshows",
        mount_root="/TV",
    )
    assert (ep02_cjk.season, ep02_cjk.episode) == (1, 2)

    for fname, expected_ep in (
        ("01 天道.mkv", 1),
        ("02 年华.mkv", 2),
        ("03 月光.mkv", 3),
        ("01 I Am Here.mkv", 1),
        ("[01]天道.mkv", 1),
    ):
        parsed_ep = parse_media_path(
            f"/TV/Demo (2024)/Season 01/{fname}",
            collection_type="tvshows",
            mount_root="/TV",
        )
        assert (parsed_ep.season, parsed_ep.episode) == (1, expected_ep)

    # Filename year must never override explicit Season 01 via guessit season=2022/2024
    for y_path, exp_s, exp_e in (
        ("/TV/Demo/Season 01/开端.2022.EP02.1080p.mkv", 1, 2),
        ("/TV/Demo/Season 01/Show.2024.E01.1080p.mkv", 1, 1),
        ("/TV/Plan E/Season 01/Plan.E.2024.E01.1080p.mkv", 1, 1),
    ):
        py = parse_media_path(y_path, collection_type="tvshows", mount_root="/TV")
        assert (py.season, py.episode) == (exp_s, exp_e)

    s_1899 = parse_media_path(
        "/TV/1899 (2022)/Season 01/1899.The.Ship.mkv",
        collection_type="tvshows",
        mount_root="/TV",
    )
    assert s_1899.episode != 1899

    s_911 = parse_media_path(
        "/TV/9-1-1 (2018)/Season 01/9-1-1.Pilot.mkv",
        collection_type="tvshows",
        mount_root="/TV",
    )
    assert s_911.episode != 9

    long_title = "超长剧集标题" * 60
    p_long_1 = parse_media_path(
        f"/TV/{long_title} (2024)/Season 01/S01E01.mkv",
        collection_type="tvshows",
        mount_root="/TV",
    )
    p_long_2 = parse_media_path(
        f"/TV/{long_title} (2024)/Season 01/S01E02.mkv",
        collection_type="tvshows",
        mount_root="/TV",
    )
    assert len(p_long_1.match_key) <= 255
    assert p_long_1.match_key == p_long_2.match_key

    # Low #3: special title cleaning preserves `版` in words and strips leading fansub brackets
    pub_sp = parse_media_path(
        "/TV/Demo (2024)/Specials/出版背后的故事.mkv",
        collection_type="tvshows",
        mount_root="/TV",
    )
    assert pub_sp.is_special is True
    assert pub_sp.title == "出版背后的故事"

    inner_top = parse_media_path(
        "/TV/顶楼 (2020)/Season 02/特辑-密室：尚未结束的故事/【tvzongheba】上.mp4",
        collection_type="tvshows",
        mount_root="/TV",
    )
    assert inner_top.is_special is True
    assert inner_top.title == "特辑-密室：尚未结束的故事 - 上"


async def test_m3_self_heal_rebind_migrates_unscraped_play_state(tmp_path: Path) -> None:
    engine, sf, cipher = await _make_isolated_db(tmp_path, "m3_playstate.db")
    try:
        async with sf() as session:
            user = User(
                id="u1", username="viewer", password_hash="x", is_admin=True, is_active=True
            )
            drive = DriveAccount(
                id="d1",
                name="FakeDrive",
                provider_type="openlist",
                base_url="https://ol.example.com",
                encrypted_credentials=cipher.encrypt_json({"token": "t"}),
                is_enabled=True,
            )
            tv_lib = Library(id="tv1", name="TV", collection_type="tvshows")
            tv_mnt = LibraryMount(
                id="m-tv",
                library_id="tv1",
                drive_account_id="d1",
                root_external_id="/TV",
                root_path="/TV",
                scan_mode="full",
            )
            bad_series = MediaItem(
                id="s-bad",
                library_id="tv1",
                item_type="Series",
                match_key="name:nf 简繁英字:0",
                match_source="filename",
                title="NF 简繁英字",
                sort_title="nf 简繁英字",
                is_available=True,
            )
            bad_season = MediaItem(
                id="sea-bad",
                library_id="tv1",
                item_type="Season",
                match_key="season:s-bad:1",
                match_source="filename",
                parent_id="s-bad",
                series_id="s-bad",
                season_number=1,
                title="第 1 季",
                sort_title="0001",
                is_available=True,
            )
            bad_ep = MediaItem(
                id="ep-bad",
                library_id="tv1",
                item_type="Episode",
                match_key="episode:s-bad:s01e01",
                match_source="filename",
                parent_id="sea-bad",
                series_id="s-bad",
                season_number=1,
                episode_number=1,
                title="第 1 集",
                sort_title="00010001",
                is_available=True,
            )
            st_path = (
                "/TV/怪奇物语 (2016)/Season 01/1080p NF 简繁英字 全8集/"
                "Stranger.Things.S01E01.mkv"
            )
            bad_mf = MediaFile(
                id="mf-st",
                media_item_id="ep-bad",
                drive_account_id="d1",
                library_mount_id="m-tv",
                drive_type="openlist",
                external_file_id="ext-st",
                external_file_id_hash=sha256_hex("ext-st"),
                file_name="Stranger.Things.S01E01.mkv",
                file_path=st_path,
                parent_dir_path="/TV/怪奇物语 (2016)/Season 01/1080p NF 简繁英字 全8集",
                file_size=1024,
                is_available=True,
            )
            ps_ep = UserPlayState(
                id="ps-ep-bad",
                user_id="u1",
                media_item_id="ep-bad",
                position_ticks=minutes_to_ticks(18),
                played=False,
                play_count=1,
                is_favorite=True,
            )
            ps_series = UserPlayState(
                id="ps-ser-bad",
                user_id="u1",
                media_item_id="s-bad",
                position_ticks=0,
                played=False,
                play_count=0,
                is_favorite=True,
            )
            # Also verify unscraped Movie rebind migrates play state
            mov_lib = Library(id="mov1", name="Movies", collection_type="movies")
            mov_mnt = LibraryMount(
                id="m-mov",
                library_id="mov1",
                drive_account_id="d1",
                root_external_id="/Movies",
                root_path="/Movies",
                scan_mode="full",
            )
            old_mov = MediaItem(
                id="mov-old",
                library_id="mov1",
                item_type="Movie",
                match_key="name:wrong movie name:0",
                match_source="filename",
                title="Wrong Movie Name",
                sort_title="wrong movie name",
                is_available=True,
            )
            mov_path = "/Movies/流浪地球 (2019)/The.Wandering.Earth.2019.2160p.mkv"
            mov_mf = MediaFile(
                id="mf-mov",
                media_item_id="mov-old",
                drive_account_id="d1",
                library_mount_id="m-mov",
                drive_type="openlist",
                external_file_id="ext-mov",
                external_file_id_hash=sha256_hex("ext-mov"),
                file_name="The.Wandering.Earth.2019.2160p.mkv",
                file_path=mov_path,
                parent_dir_path="/Movies/流浪地球 (2019)",
                file_size=2048,
                is_available=True,
            )
            ps_mov = UserPlayState(
                id="ps-mov-old",
                user_id="u1",
                media_item_id="mov-old",
                position_ticks=minutes_to_ticks(42),
                played=False,
                play_count=1,
            )
            session.add_all([user, drive, tv_lib, mov_lib])
            await session.flush()
            session.add_all([tv_mnt, mov_mnt, bad_series, old_mov])
            await session.flush()
            session.add_all([bad_season])
            await session.flush()
            session.add_all([bad_ep])
            await session.flush()
            session.add_all([bad_mf, mov_mf, ps_ep, ps_series, ps_mov])
            await session.commit()

        scanner = ScannerService(sf, cipher)
        with _patch_provider(
            _FakeTreeProvider(_build_tree("/TV", [_make_file(st_path, "ext-st")]))
        ):
            r_tv = await scanner.scan_mount("m-tv")
        assert r_tv.status == "succeeded"

        with _patch_provider(
            _FakeTreeProvider(_build_tree("/Movies", [_make_file(mov_path, "ext-mov")]))
        ):
            r_mov = await scanner.scan_mount("m-mov")
        assert r_mov.status == "succeeded"

        async with sf() as session:
            rebound_mf = await session.get(MediaFile, "mf-st")
            assert rebound_mf is not None and rebound_mf.media_item_id != "ep-bad"
            new_ep = await session.get(MediaItem, rebound_mf.media_item_id)
            assert new_ep is not None and new_ep.series_id is not None

            ps_ep_after = await session.get(UserPlayState, "ps-ep-bad")
            assert ps_ep_after is not None
            assert ps_ep_after.media_item_id == new_ep.id
            assert ps_ep_after.position_ticks == minutes_to_ticks(18)
            assert ps_ep_after.is_favorite is True

            ps_ser_after = await session.get(UserPlayState, "ps-ser-bad")
            assert ps_ser_after is not None
            assert ps_ser_after.media_item_id == new_ep.series_id
            assert ps_ser_after.is_favorite is True

            rebound_mov_mf = await session.get(MediaFile, "mf-mov")
            assert rebound_mov_mf is not None and rebound_mov_mf.media_item_id != "mov-old"
            ps_mov_after = await session.get(UserPlayState, "ps-mov-old")
            assert ps_mov_after is not None
            assert ps_mov_after.media_item_id == rebound_mov_mf.media_item_id
            assert ps_mov_after.position_ticks == minutes_to_ticks(42)
    finally:
        await engine.dispose()


@respx.mock
async def test_m2_no_llm_alias_recall_and_deduped_tmdb_searches(tmp_path: Path) -> None:
    engine, sf, cipher = await _make_isolated_db(tmp_path, "m2_alias.db")
    try:
        # 1. No-LLM mode: exact-year unique alias hit accepted for valid query
        await _configure_tmdb_and_llm(sf, cipher, llm_enabled=False)
        async with sf() as session:
            drive = DriveAccount(
                id="d1",
                name="Fake",
                provider_type="openlist",
                base_url="https://ol.example.com",
                encrypted_credentials=cipher.encrypt_json({"token": "t"}),
                is_enabled=True,
            )
            lib = Library(id="tv1", name="TV", collection_type="tvshows")
            mnt = LibraryMount(
                id="m1",
                library_id="tv1",
                drive_account_id="d1",
                root_external_id="/TV",
                root_path="/TV",
            )
            series = MediaItem(
                id="ser-alias",
                library_id="tv1",
                item_type="Series",
                match_key="name:goblin:2016",
                match_source="filename",
                title="Goblin",
                year=2016,
                sort_title="goblin",
                is_available=True,
            )
            s1 = MediaItem(
                id="ser-alias-s1",
                library_id="tv1",
                item_type="Season",
                match_key="season:ser-alias:1",
                match_source="filename",
                parent_id="ser-alias",
                series_id="ser-alias",
                season_number=1,
                title="第 1 季",
                sort_title="0001",
                is_available=True,
            )
            e1 = MediaItem(
                id="ser-alias-e1",
                library_id="tv1",
                item_type="Episode",
                match_key="episode:ser-alias:s01e01",
                match_source="filename",
                parent_id="ser-alias-s1",
                series_id="ser-alias",
                season_number=1,
                episode_number=1,
                title="第 1 集",
                sort_title="00010001",
                is_available=True,
            )
            mf = MediaFile(
                id="mf-alias",
                media_item_id="ser-alias-e1",
                drive_account_id="d1",
                library_mount_id="m1",
                drive_type="openlist",
                external_file_id="ext-alias",
                external_file_id_hash=sha256_hex("ext-alias"),
                file_name="S01E01.mkv",
                file_path="/TV/Goblin (2016)/Season 01/S01E01.mkv",
                parent_dir_path="/TV/Goblin (2016)/Season 01",
                file_size=100,
                is_available=True,
            )
            session.add_all([drive, lib, mnt, series, s1, e1, mf])
            await session.commit()

        seen_calls: list[tuple[str, str | None, str | None]] = []

        def _tmdb_alias_search(request: httpx.Request) -> httpx.Response:
            q = request.url.params.get("query", "")
            yr = request.url.params.get("first_air_date_year")
            lang = request.url.params.get("language")
            seen_calls.append((q, yr, lang))
            if q == "Goblin" and yr == "2016":
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "id": 67915,
                                "name": "孤单又灿烂的神：鬼怪",
                                "original_name": "쓸쓸하고 찬란하神 - 도깨비",
                                "first_air_date": "2016-12-02",
                            }
                        ]
                    },
                )
            return httpx.Response(200, json={"results": []})

        respx.get("https://api.themoviedb.org/3/search/tv").mock(side_effect=_tmdb_alias_search)
        respx.get("https://api.themoviedb.org/3/tv/67915").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": 67915,
                    "name": "孤单又灿烂的神：鬼怪",
                    "original_name": "쓸쓸하고 찬란하神 - 도깨비",
                    "first_air_date": "2016-12-02",
                    "poster_path": "/goblin.jpg",
                    "backdrop_path": "/goblin_bg.jpg",
                    "genres": [],
                },
            )
        )
        respx.get("https://api.themoviedb.org/3/tv/67915/season/1").mock(
            return_value=httpx.Response(
                200, json={"season_number": 1, "name": "第 1 季", "episodes": []}
            )
        )

        scraper = ScraperService(sf, cipher)
        outcome = await scraper.scrape_item("ser-alias")
        assert outcome.succeeded is True
        async with sf() as session:
            updated = await session.get(MediaItem, "ser-alias")
            assert updated is not None and updated.tmdb_id == 67915

        # 2. LLM mode: Layer 2 must not re-issue the exact same (query, year, lang) as Layer 1
        await _configure_tmdb_and_llm(sf, cipher, llm_enabled=True)
        seen_calls.clear()
        async with sf() as session:
            s_row = await session.get(MediaItem, "ser-alias")
            assert s_row is not None
            s_row.tmdb_id = None
            s_row.match_key = "name:goblin:2016"
            s_row.match_source = "filename"
            await session.commit()

        def _tmdb_dedup_search(request: httpx.Request) -> httpx.Response:
            q = request.url.params.get("query", "")
            yr = request.url.params.get("first_air_date_year")
            lang = request.url.params.get("language")
            seen_calls.append((q, yr, lang))
            if q == "Guardian: The Lonely and Great God" and lang == "en-US":
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "id": 67915,
                                "name": "Guardian: The Lonely and Great God",
                                "original_name": "쓸쓸하고 찬란하神 - 도깨비",
                                "first_air_date": "2016-12-02",
                            }
                        ]
                    },
                )
            return httpx.Response(200, json={"results": []})

        respx.get("https://api.themoviedb.org/3/search/tv").mock(side_effect=_tmdb_dedup_search)
        respx.post("https://llm.example.com/v1/chat/completions").mock(
            return_value=httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "type": "tv",
                                        "title": "Goblin",
                                        "original_title": "Guardian: The Lonely and Great God",
                                        "search_queries": ["Goblin"],
                                        "year": 2016,
                                    }
                                )
                            }
                        }
                    ]
                },
            )
        )
        outcome2 = await scraper.scrape_item("ser-alias", use_dir_cache=False)
        assert outcome2.succeeded is True
        # No duplicate (query, year, lang) call should have been issued
        assert len(seen_calls) == len(set(seen_calls))
    finally:
        await engine.dispose()


async def test_m4_low1_nfo_discards_episode_and_season_then_hits_tvshow(tmp_path: Path) -> None:
    ep_nfo = b"<episodedetails><tmdbid>111</tmdbid><title>Ep1</title></episodedetails>"
    season_nfo = b"<season><tmdbid>222</tmdbid><title>Season 1</title></season>"
    show_nfo = b"<tvshow><tmdbid>777</tmdbid><title>ValidShow</title></tvshow>"
    assert parse_nfo_bytes(season_nfo).media_type == "season"

    engine, sf, cipher = await _make_isolated_db(tmp_path, "m4_nfo_season.db")
    try:
        async with sf() as session:
            drive = DriveAccount(
                id="d1",
                name="FakeDrive",
                provider_type="openlist",
                base_url="https://ol.example.com",
                encrypted_credentials=cipher.encrypt_json({"token": "t"}),
                is_enabled=True,
            )
            lib = Library(id="tv1", name="TV", collection_type="tvshows")
            mnt = LibraryMount(
                id="m1",
                library_id="tv1",
                drive_account_id="d1",
                root_external_id="/TV",
                root_path="/TV",
            )
            series = MediaItem(
                id="ser-nfo",
                library_id="tv1",
                item_type="Series",
                match_key="name:show:2024",
                match_source="filename",
                title="Show",
                sort_title="show",
                is_available=True,
            )
            s1 = MediaItem(
                id="ser-nfo-s1",
                library_id="tv1",
                item_type="Season",
                match_key="season:ser-nfo:1",
                match_source="filename",
                parent_id="ser-nfo",
                series_id="ser-nfo",
                season_number=1,
                title="第 1 季",
                sort_title="0001",
                is_available=True,
            )
            e1 = MediaItem(
                id="ser-nfo-e1",
                library_id="tv1",
                item_type="Episode",
                match_key="episode:ser-nfo:s01e01",
                match_source="filename",
                parent_id="ser-nfo-s1",
                series_id="ser-nfo",
                season_number=1,
                episode_number=1,
                title="第 1 集",
                sort_title="00010001",
                is_available=True,
            )
            mf = MediaFile(
                id="mf-nfo",
                media_item_id="ser-nfo-e1",
                drive_account_id="d1",
                library_mount_id="m1",
                drive_type="openlist",
                external_file_id="ext-nfo",
                external_file_id_hash=sha256_hex("ext-nfo"),
                file_name="S01E01.mkv",
                file_path="/TV/Show/Season 01/S01E01.mkv",
                parent_dir_path="/TV/Show/Season 01",
                file_size=1024,
                is_available=True,
            )
            # Put episode.nfo and season.nfo in Season 01 (traversed after Show root? No,
            # _build_dir_candidates orders root -> Season 01, so put episode.nfo and season.nfo
            # in Show root ahead of tvshow.nfo, and verify both are discarded before hitting tvshow)
            dir_root = DriveDirectory(
                drive_account_id="d1",
                library_mount_id="m1",
                external_dir_id="dir-root",
                external_dir_id_hash=sha256_hex("dir-root"),
                dir_path="/TV/Show",
                dir_path_hash=sha256_hex("/TV/Show"),
                nfo_files_json=json.dumps(
                    [
                        {
                            "external_id": "nfo-ep",
                            "name": "extra.nfo",
                            "path": "/TV/Show/extra.nfo",
                            "size": len(ep_nfo),
                        },
                        {
                            "external_id": "nfo-season",
                            "name": "season.nfo",
                            "path": "/TV/Show/season.nfo",
                            "size": len(season_nfo),
                        },
                    ]
                ),
                last_scanned_at=utcnow(),
            )
            dir_s1 = DriveDirectory(
                drive_account_id="d1",
                library_mount_id="m1",
                external_dir_id="dir-s1",
                external_dir_id_hash=sha256_hex("dir-s1"),
                dir_path="/TV/Show/Season 01",
                dir_path_hash=sha256_hex("/TV/Show/Season 01"),
                nfo_files_json=json.dumps(
                    [
                        {
                            "external_id": "nfo-show",
                            "name": "tvshow.nfo",
                            "path": "/TV/Show/Season 01/tvshow.nfo",
                            "size": len(show_nfo),
                        }
                    ]
                ),
                last_scanned_at=utcnow(),
            )
            session.add_all([drive, lib, mnt, series])
            await session.flush()
            session.add_all([s1])
            await session.flush()
            session.add_all([e1])
            await session.flush()
            session.add_all([mf, dir_root, dir_s1])
            await session.commit()

        fake = _FakeTreeProvider(
            {},
            file_bytes={
                "nfo-ep": ep_nfo,
                "nfo-season": season_nfo,
                "nfo-show": show_nfo,
            },
        )
        scraper = ScraperService(sf, cipher)
        with _patch_scraper_provider(fake):
            async with sf() as session:
                ctx = await scraper._load_item_context(session, "ser-nfo")
            result = await scraper._try_read_nfo_from_drive(ctx)
        assert result is not None
        assert result.media_type == "tv"
        assert result.tmdb_id == 777
        assert result.title == "ValidShow"
    finally:
        await engine.dispose()


async def test_m4_delete_mount_root_and_like_wildcards(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    sf = app.state.session_factory
    async with sf() as session:
        drive_w = DriveAccount(
            id="drv-wc",
            name="WildcardDrive",
            provider_type="openlist",
            base_url="https://ol.example.com",
            encrypted_credentials=app.state.cipher.encrypt_json({"token": "tok"}),
            is_enabled=True,
        )
        drive_r = DriveAccount(
            id="drv-rt",
            name="RootDrive",
            provider_type="openlist",
            base_url="https://ol2.example.com",
            encrypted_credentials=app.state.cipher.encrypt_json({"token": "tok"}),
            is_enabled=True,
        )
        lib = Library(id="lib-wc", name="WCTV", collection_type="tvshows")
        mnt_wc = LibraryMount(
            id="mnt-wc",
            library_id="lib-wc",
            drive_account_id="drv-wc",
            root_external_id="/TV_100%",
            root_path="/TV_100%",
        )
        mnt_rt = LibraryMount(
            id="mnt-rt",
            library_id="lib-wc",
            drive_account_id="drv-rt",
            root_external_id="/",
            root_path="/",
        )
        session.add_all(
            [
                drive_w,
                drive_r,
                lib,
                mnt_wc,
                mnt_rt,
                ScrapeDirectoryCache(
                    drive_account_id="drv-wc",
                    dir_path="/TV_100%/ShowA",
                    dir_path_hash=sha256_hex("/TV_100%/ShowA"),
                    scope_type="series",
                    source="rule",
                ),
                ScrapeDirectoryCache(
                    drive_account_id="drv-wc",
                    dir_path="/TVX100abc/ShowB",
                    dir_path_hash=sha256_hex("/TVX100abc/ShowB"),
                    scope_type="series",
                    source="rule",
                ),
                ScrapeDirectoryCache(
                    drive_account_id="drv-rt",
                    dir_path="/Any/Dir",
                    dir_path_hash=sha256_hex("/Any/Dir"),
                    scope_type="series",
                    source="rule",
                ),
            ]
        )
        await session.commit()

    r1 = await async_client.delete("/api/admin/mounts/mnt-wc", headers=admin_headers)
    assert r1.status_code == 200
    r2 = await async_client.delete("/api/admin/mounts/mnt-rt", headers=admin_headers)
    assert r2.status_code == 200

    async with sf() as session:
        wc_left = (
            await session.scalars(
                select(ScrapeDirectoryCache.dir_path).where(
                    ScrapeDirectoryCache.drive_account_id == "drv-wc"
                )
            )
        ).all()
        rt_left = (
            await session.scalars(
                select(ScrapeDirectoryCache.dir_path).where(
                    ScrapeDirectoryCache.drive_account_id == "drv-rt"
                )
            )
        ).all()
        assert wc_left == ["/TVX100abc/ShowB"]
        assert rt_left == []


@respx.mock
async def test_m4_low2_hydration_retry_on_sqlite_lock_and_clears_stale_art(tmp_path: Path) -> None:
    engine, sf, cipher = await _make_isolated_db(tmp_path, "m4_hydrate.db")
    try:
        await _configure_tmdb_and_llm(sf, cipher, llm_enabled=False)
        async with sf() as session:
            lib = Library(id="tv1", name="TV", collection_type="tvshows")
            series = MediaItem(
                id="ser-fix",
                library_id="tv1",
                item_type="Series",
                match_key="tmdb:11111",
                match_source="tmdb",
                tmdb_id=11111,
                title="Old Wrong Show",
                sort_title="old wrong show",
                poster_path="https://image.tmdb.org/t/p/w500/old_series.jpg",
                is_available=True,
            )
            s1 = MediaItem(
                id="ser-fix-s1",
                library_id="tv1",
                item_type="Season",
                match_key="season:ser-fix:1",
                match_source="tmdb",
                parent_id="ser-fix",
                series_id="ser-fix",
                season_number=1,
                title="第 1 季",
                sort_title="0001",
                poster_path="https://image.tmdb.org/t/p/w500/old_s1.jpg",
                is_available=True,
            )
            e1 = MediaItem(
                id="ser-fix-e1",
                library_id="tv1",
                item_type="Episode",
                match_key="episode:ser-fix:s01e01",
                match_source="tmdb",
                parent_id="ser-fix-s1",
                series_id="ser-fix",
                season_number=1,
                episode_number=1,
                title="EP1",
                sort_title="00010001",
                still_path="https://image.tmdb.org/t/p/w500/old_still.jpg",
                is_available=True,
            )
            session.add_all([lib, series])
            await session.flush()
            session.add_all([s1])
            await session.flush()
            session.add_all([e1])
            await session.commit()

        scraper = ScraperService(sf, cipher)
        async with sf() as session:
            ctx = await scraper._load_item_context(session, "ser-fix")

        # Inject a single transient SQLite lock on first _apply_tmdb_hydration attempt
        orig_sf = scraper._session_factory
        attempts = 0

        class _FlakySessionCtx:
            def __init__(self, inner: Any) -> None:
                self._inner = inner

            async def __aenter__(self) -> AsyncSession:
                nonlocal attempts
                attempts += 1
                if attempts == 1:
                    raise _make_locked_error("database is locked")
                return await self._inner.__aenter__()

            async def __aexit__(self, *args: Any) -> Any:
                return await self._inner.__aexit__(*args)

        scraper._session_factory = lambda: _FlakySessionCtx(orig_sf())  # type: ignore[assignment]

        new_series_detail = TmdbSeriesDetail(
            tmdb_id=22222,
            title="Correct Show",
            original_title="Correct Show",
            overview="fixed",
            year=2025,
            premiere_date=datetime(2025, 1, 1, tzinfo=UTC),
            runtime_ticks=None,
            community_rating=8.5,
            official_rating=None,
            genres=[],
            people=[],
            poster_url="https://image.tmdb.org/t/p/w500/new_series.jpg",
            backdrop_url="https://image.tmdb.org/t/p/w1280/new_bg.jpg",
            poster_path="/new_series.jpg",
            backdrop_path="/new_bg.jpg",
            imdb_id=None,
        )
        outcome = await scraper._apply_tmdb_hydration(
            ctx=ctx,
            tmdb_id=22222,
            match_source="manual",
            movie_detail=None,
            series_detail=new_series_detail,
            season_details={},  # simulate season 404 / episode missing
            nfo_data=None,
            lock_metadata=True,
        )
        assert outcome.succeeded is True
        assert attempts == 2

        scraper._session_factory = orig_sf
        async with sf() as session:
            s1_after = await session.get(MediaItem, "ser-fix-s1")
            e1_after = await session.get(MediaItem, "ser-fix-e1")
            assert s1_after is not None
            assert s1_after.poster_path == "https://image.tmdb.org/t/p/w500/new_series.jpg"
            assert e1_after is not None
            assert e1_after.still_path is None
    finally:
        await engine.dispose()


def test_tmdb_candidate_authority_and_same_original_title_dedup() -> None:
    # 1) Same-work TMDB duplicate entry (2 votes) vs canonical entry (19,895 votes)
    money_heist_cands = [
        TmdbCandidate(
            tmdb_id=345514,
            media_type="tv",
            title="纸钞屋",
            original_title="La casa de papel",
            year=2017,
            vote_count=2,
            popularity=7.36,
        ),
        TmdbCandidate(
            tmdb_id=71446,
            media_type="tv",
            title="纸房子",
            original_title="La casa de papel",
            year=2017,
            vote_count=19895,
            popularity=30.12,
        ),
    ]
    best_mh = _select_best_candidate(money_heist_cands, "纸钞屋", 2017)
    assert best_mh is not None and best_mh.tmdb_id == 71446

    # 2) Subtitle-segment match + popularity authority: `鬼怪` picks 孤单又灿烂的神：鬼怪
    goblin_cands = [
        TmdbCandidate(
            tmdb_id=67915,
            media_type="tv",
            title="孤单又灿烂的神：鬼怪",
            original_title="쓸쓸하고 찬란하神-도깨비",
            year=2016,
            vote_count=3160,
            popularity=35.9,
        ),
        TmdbCandidate(
            tmdb_id=311965,
            media_type="tv",
            title="酒馆鬼怪",
            original_title="호텔 도깨비",
            year=2026,
            vote_count=0,
            popularity=4.4,
        ),
    ]
    best_goblin = _select_best_candidate(goblin_cands, "鬼怪", None)
    assert best_goblin is not None and best_goblin.tmdb_id == 67915

    # 3) Zero-overlap high-popularity unrelated show MUST still be rejected by the title gate
    unrelated_popular = [
        TmdbCandidate(
            tmdb_id=1399,
            media_type="tv",
            title="权力的游戏",
            original_title="Game of Thrones",
            year=2011,
            vote_count=25000,
            popularity=120.0,
        )
    ]
    assert _select_best_candidate(unrelated_popular, "完全无关的乱码测试", None) is None
