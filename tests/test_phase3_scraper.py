"""Phase 3 tests: 0004 migration, NFO/XXE, TMDB, LLM SSRF/exfil, merge, funnel, admin & Emby."""

from __future__ import annotations

import asyncio
import json
import logging
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from alembic import command
from alembic.config import Config
from conftest import EmbySession
from fastapi import FastAPI
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cloudemby.core.security import CredentialCipher
from cloudemby.core.ticks import minutes_to_ticks
from cloudemby.db.models.drive import DriveAccount, DriveDirectory
from cloudemby.db.models.library import Library, LibraryMount
from cloudemby.db.models.media import MediaFile, MediaItem
from cloudemby.db.models.play_state import UserPlayState
from cloudemby.db.models.scrape import ScrapeDirectoryCache, ScrapeTask
from cloudemby.db.models.user import User
from cloudemby.db.session import create_async_engine_from_url
from cloudemby.scraper.llm import (
    LlmError,
    OpenAICompatibleLlmClient,
    sanitize_prompt_path,
    validate_llm_base_url,
)
from cloudemby.scraper.merge import merge_media_items
from cloudemby.scraper.nfo import (
    MAX_NFO_BYTES,
    NfoSecurityError,
    extract_explicit_tmdb_id,
    parse_nfo_bytes,
)
from cloudemby.scraper.service import ScraperService
from cloudemby.scraper.tmdb import TmdbClient, TmdbError, build_tmdb_image_url

PROJECT_ROOT = Path(__file__).resolve().parents[1]


# ── 1. Alembic 0001 -> 0004 Upgrade & 0004 -> 0003 Downgrade ──────────────────


async def test_alembic_0001_to_0004_upgrade_and_downgrade_under_fk_on(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "upgrade_0004.db"
    db_url = f"sqlite+aiosqlite:///{db_path}"
    engine = create_async_engine_from_url(db_url)
    try:
        async with engine.connect() as conn:

            def _upgrade_0001(sync_conn: object) -> None:
                cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
                cfg.attributes["connection"] = sync_conn
                command.upgrade(cfg, "0001_initial_schema")

            await conn.run_sync(_upgrade_0001)

        # Seed relational rows under 0001 with PRAGMA foreign_keys=ON
        async with engine.begin() as conn:
            assert await conn.scalar(text("PRAGMA foreign_keys")) == 1
            now_s = "2026-12-30 00:00:00"
            await conn.execute(
                text(
                    "INSERT INTO users (id, username, password_hash, is_admin, is_active, "
                    "created_at, updated_at) "
                    "VALUES ('u1', 'alice', 'hash', 1, 1, :ts, :ts)"
                ),
                {"ts": now_s},
            )
            await conn.execute(
                text(
                    "INSERT INTO drive_accounts (id, name, provider_type, base_url, "
                    "encrypted_credentials, rate_limit_qps, is_enabled, created_at, updated_at) "
                    "VALUES ('d1', 'OL', 'openlist', 'https://ol.example.com', "
                    "'enc', 2.0, 1, :ts, :ts)"
                ),
                {"ts": now_s},
            )
            await conn.execute(
                text(
                    "INSERT INTO libraries (id, name, collection_type, sort_order, "
                    "created_at, updated_at) VALUES ('l1', 'Movies', 'movies', 0, :ts, :ts)"
                ),
                {"ts": now_s},
            )
            await conn.execute(
                text(
                    "INSERT INTO library_mounts (id, library_id, drive_account_id, "
                    "root_external_id, root_path, created_at) "
                    "VALUES ('m1', 'l1', 'd1', '/Movies', '/Movies', :ts)"
                ),
                {"ts": now_s},
            )
            await conn.execute(
                text(
                    "INSERT INTO media_items (id, library_id, item_type, match_key, "
                    "match_source, metadata_locked, is_available, title, sort_title, "
                    "runtime_source, date_added, created_at, updated_at) "
                    "VALUES ('i1', 'l1', 'Movie', 'name:dune:2021', 'filename', 0, 1, "
                    "'Dune', 'dune', 'none', :ts, :ts, :ts)"
                ),
                {"ts": now_s},
            )
            await conn.execute(
                text(
                    "INSERT INTO media_files (id, media_item_id, drive_account_id, "
                    "library_mount_id, drive_type, external_file_id, external_file_id_hash, "
                    "file_name, file_path, parent_dir_path, file_size, scrape_status, "
                    "is_available, created_at, updated_at) "
                    "VALUES ('f1', 'i1', 'd1', 'm1', 'openlist', '/Movies/Dune.mkv', 'h1', "
                    "'Dune.mkv', '/Movies/Dune.mkv', '/Movies', 1000, 'parsed', 1, :ts, :ts)"
                ),
                {"ts": now_s},
            )
            await conn.execute(
                text(
                    "INSERT INTO user_play_states (id, user_id, media_item_id, position_ticks, "
                    "played, play_count, is_favorite, last_media_source_id, updated_at) "
                    "VALUES ('ps1', 'u1', 'i1', 120000000, 0, 0, 1, 'f1', :ts)"
                ),
                {"ts": now_s},
            )

        # Upgrade 0001 -> 0004 (head)
        async with engine.connect() as conn:

            def _upgrade_head(sync_conn: object) -> None:
                cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
                cfg.attributes["connection"] = sync_conn
                command.upgrade(cfg, "head")

            await conn.run_sync(_upgrade_head)
            assert await conn.scalar(text("PRAGMA foreign_keys")) == 1
            assert (await conn.execute(text("PRAGMA foreign_key_check"))).fetchall() == []

            # Verify partial unique indexes on media_items survived batch_alter_table rebuild
            idx_rows = (
                await conn.execute(
                    text(
                        "SELECT name, sql FROM sqlite_master "
                        "WHERE type='index' AND tbl_name='media_items'"
                    )
                )
            ).fetchall()
            idx_sql = {r[0]: (r[1] or "") for r in idx_rows}
            assert "uq_media_items_tmdb" in idx_sql
            assert "uq_media_items_series_season" in idx_sql
            assert "uq_media_items_series_episode" in idx_sql
            assert "WHERE" in idx_sql["uq_media_items_tmdb"].upper()
            assert "TMDB_ID" in idx_sql["uq_media_items_tmdb"].upper()
            assert "WHERE" in idx_sql["uq_media_items_series_season"].upper()
            assert "SEASON_NUMBER" in idx_sql["uq_media_items_series_season"].upper()
            assert "WHERE" in idx_sql["uq_media_items_series_episode"].upper()
            assert "EPISODE_NUMBER" in idx_sql["uq_media_items_series_episode"].upper()

        session_factory = async_sessionmaker(
            bind=engine, class_=AsyncSession, expire_on_commit=False
        )
        async with session_factory() as session:
            i1 = await session.get(MediaItem, "i1")
            assert i1 is not None
            assert i1.scrape_attempted_at is None
            assert i1.scrape_error is None

            # Insert 'rule' and 'llm' match_source items + ScrapeTask
            m_rule = MediaItem(
                id="i_rule",
                library_id="l1",
                item_type="Movie",
                match_key="tmdb:1001",
                match_source="rule",
                tmdb_id=1001,
                title="Rule Movie",
                sort_title="rule movie",
            )
            m_llm = MediaItem(
                id="i_llm",
                library_id="l1",
                item_type="Movie",
                match_key="tmdb:1002",
                match_source="llm",
                tmdb_id=1002,
                title="LLM Movie",
                sort_title="llm movie",
            )
            m_rule_no_tmdb = MediaItem(
                id="i_rule_no_tmdb",
                library_id="l1",
                item_type="Movie",
                match_key="name:notmdb:2020",
                match_source="rule",
                tmdb_id=None,
                title="Rule No TMDB",
                sort_title="rule no tmdb",
            )
            st = ScrapeTask(
                id="st_01",
                library_id="l1",
                status="running",
                total_items=2,
                processed_items=1,
                succeeded_items=1,
            )
            session.add_all([m_rule, m_llm, m_rule_no_tmdb, st])
            await session.commit()

        # Downgrade 0004 -> 0003 WITH existing 'rule' and 'llm' rows present
        async with engine.connect() as conn:

            def _downgrade_0003(sync_conn: object) -> None:
                cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
                cfg.attributes["connection"] = sync_conn
                command.downgrade(cfg, "0003_add_baidu_netdisk_provider")

            await conn.run_sync(_downgrade_0003)
            assert (await conn.execute(text("PRAGMA foreign_key_check"))).fetchall() == []
            assert (
                await conn.scalar(text("SELECT match_source FROM media_items WHERE id='i_rule'"))
                == "tmdb"
            )
            assert (
                await conn.scalar(text("SELECT match_source FROM media_items WHERE id='i_llm'"))
                == "tmdb"
            )
            assert (
                await conn.scalar(
                    text("SELECT match_source FROM media_items WHERE id='i_rule_no_tmdb'")
                )
                == "filename"
            )
            tables = {
                r[0]
                for r in (
                    await conn.execute(
                        text("SELECT name FROM sqlite_master WHERE type='table'")
                    )
                ).fetchall()
            }
            assert "scrape_tasks" not in tables
            cols = {
                r[1]
                for r in (
                    await conn.execute(text("PRAGMA table_info('media_items')"))
                ).fetchall()
            }
            assert "scrape_attempted_at" not in cols
            assert "scrape_error" not in cols
            assert await conn.scalar(text("SELECT title FROM media_items WHERE id='i1'")) == "Dune"
    finally:
        await engine.dispose()


# ── 2. NFO Parser Security & Accuracy ─────────────────────────────────────────


def test_nfo_parser_accuracy_and_xxe_strict_rejection() -> None:
    movie_nfo = b"""<?xml version="1.0" encoding="utf-8"?>
    <movie>
      <title>\xe6\xb2\x99\xe4\xb8\x982</title>
      <originaltitle>Dune: Part Two</originaltitle>
      <year>2024</year>
      <rating>8.3</rating>
      <runtime>166</runtime>
      <mpaa>PG-13</mpaa>
      <plot>Paul & Chani unite against House Harkonnen.</plot>
      <genre>\xe7\xa7\x91\xe5\xb9\xbb</genre>
      <genre>\xe5\x86\x92\xe9\x99\xa9</genre>
      <tmdbid>693134</tmdbid>
      <imdbid>tt15239678</imdbid>
    </movie>
    """
    parsed = parse_nfo_bytes(movie_nfo)
    assert parsed.tmdb_id == 693134
    assert parsed.imdb_id == "tt15239678"
    assert parsed.title == "沙丘2"
    assert parsed.original_title == "Dune: Part Two"
    assert parsed.year == 2024
    assert parsed.runtime_ticks == minutes_to_ticks(166)
    assert parsed.genres == ["科幻", "冒险"]
    assert parsed.official_rating == "PG-13"
    assert parsed.community_rating == 8.3
    assert "Paul & Chani" in (parsed.overview or "")

    # TV NFO using <uniqueid type="tmdb"> and <id type="tmdb">
    tv_nfo = b"""<tvshow>
      <title>Severance</title>
      <uniqueid type="tmdb" default="true">95396</uniqueid>
      <uniqueid type="imdb">tt11280740</uniqueid>
    </tvshow>"""
    parsed_tv = parse_nfo_bytes(tv_nfo)
    assert parsed_tv.tmdb_id == 95396
    assert parsed_tv.imdb_id == "tt11280740"

    # Untyped <id> MUST NOT be trusted as TMDB ID
    ambiguous_nfo = b"<movie><id>999999</id><title>Test</title></movie>"
    assert parse_nfo_bytes(ambiguous_nfo).tmdb_id is None

    # XXE / DTD payloads MUST be strictly rejected (no regex fallback!)
    xxe_payloads = [
        b"""<?xml version="1.0"?>
        <!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
        <movie><tmdbid>693134</tmdbid><plot>&xxe;</plot></movie>""",
        b"""<!DOCTYPE movie SYSTEM "http://evil.example.com/movie.dtd">
        <movie><tmdbid>693134</tmdbid></movie>""",
        b"""<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;">]>
        <movie><tmdbid>693134</tmdbid></movie>""",
    ]
    for payload in xxe_payloads:
        with pytest.raises(NfoSecurityError):
            parse_nfo_bytes(payload)

    # Size limit 256 KB
    oversized = b"<movie><plot>" + (b"a" * (MAX_NFO_BYTES + 100)) + b"</plot></movie>"
    with pytest.raises(ValueError, match="262144"):
        parse_nfo_bytes(oversized)

    # Explicit TMDB tag extractor
    assert extract_explicit_tmdb_id("/Movies/Dune (2024) {tmdb-693134}/movie.mkv") == 693134
    assert extract_explicit_tmdb_id("/Movies/[tmdbid=12345] Movie.mp4") == 12345
    assert extract_explicit_tmdb_id("/TV/Show {TMDB-95396}/S01E01.mkv") == 95396
    assert extract_explicit_tmdb_id("/Movies/NoTag (2024).mkv") is None
    assert extract_explicit_tmdb_id("/Movies/Huge {tmdb-9999999999}/movie.mkv") is None

    # Negative runtime rejected; valid runtime with unit parsed; >32-bit tmdb_id rejected
    neg_nfo = b"<movie><runtime>-5</runtime><tmdbid>9999999999</tmdbid></movie>"
    parsed_neg = parse_nfo_bytes(neg_nfo)
    assert parsed_neg.runtime_ticks is None
    assert parsed_neg.tmdb_id is None

    unit_nfo = b"<movie><runtime>  95 min</runtime></movie>"
    assert parse_nfo_bytes(unit_nfo).runtime_ticks == minutes_to_ticks(95)


# ── 3. TMDB Client: Auth, Fallback, 429 Retry & Zero Key Leakage ──────────────


@respx.mock
async def test_tmdb_client_auth_fallback_429_and_zero_key_leakage(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_api_key = "tmdb_v3_secret_key_DO_NOT_LEAK"
    bearer_tok = "tmdb_v4_bearer_DO_NOT_LEAK"

    # 1. Bearer auth + 429 retry + zh-CN -> en-US overview fallback
    call_count = 0

    def _movie_handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        assert request.headers["authorization"] == f"Bearer {bearer_tok}"
        if call_count == 1:
            return httpx.Response(429, headers={"Retry-After": "0.05"})
        lang = request.url.params.get("language")
        if lang == "zh-CN":
            return httpx.Response(
                200,
                json={
                    "id": 693134,
                    "title": "沙丘2",
                    "original_title": "Dune: Part Two",
                    "overview": "",
                    "release_date": "2024-02-27",
                    "runtime": 166,
                    "vote_average": 8.2,
                    "poster_path": "/1pdfLvkbY9ohJlCjQH2CZjjYVvJ.jpg",
                    "backdrop_path": "/xOMo8BRK7PfcJv9JCnx7s5hj0PX.jpg",
                    "genres": [{"id": 878, "name": "科幻"}],
                    "external_ids": {"imdb_id": "tt15239678"},
                    "release_dates": {
                        "results": [
                            {
                                "iso_3166_1": "US",
                                "release_dates": [{"certification": "PG-13"}],
                            }
                        ]
                    },
                    "credits": {
                        "crew": [{"name": "Denis Villeneuve", "job": "Director"}],
                        "cast": [
                            {"name": "Timothée Chalamet", "character": "Paul Atreides", "order": 0}
                        ],
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "id": 693134,
                "title": "Dune: Part Two",
                "overview": "Follow the mythic journey of Paul Atreides.",
                "poster_path": "/1pdfLvkbY9ohJlCjQH2CZjjYVvJ.jpg",
            },
        )

    respx.get("https://api.themoviedb.org/3/movie/693134").mock(side_effect=_movie_handler)

    async with TmdbClient(auth_mode="bearer", credential=bearer_tok) as client:
        detail = await client.get_movie_details(693134, language="zh-CN", fallback_en=True)

    assert call_count == 3  # 429 + zh-CN + en-US fallback
    assert detail.title == "沙丘2"
    assert detail.overview == "Follow the mythic journey of Paul Atreides."
    assert detail.runtime_ticks == minutes_to_ticks(166)
    assert detail.official_rating == "PG-13"
    assert detail.imdb_id == "tt15239678"
    assert detail.people == [
        {"Name": "Denis Villeneuve", "Type": "Director", "Role": "Director"},
        {"Name": "Timothée Chalamet", "Type": "Actor", "Role": "Paul Atreides"},
    ]

    # Image path validation
    assert (
        build_tmdb_image_url("/poster.jpg", "w500")
        == "https://image.tmdb.org/t/p/w500/poster.jpg"
    )
    assert build_tmdb_image_url("/../../etc/passwd", "w500") is None
    assert build_tmdb_image_url("https://evil.example.com/a.jpg", "w500") is None

    # 2. API Key v3 mode: zero `?api_key=` leakage in logs/exceptions even at DEBUG
    respx.get("https://api.themoviedb.org/3/configuration").mock(
        side_effect=httpx.ConnectTimeout("simulated timeout")
    )
    respx.get("https://api.themoviedb.org/3/movie/12345").mock(
        side_effect=httpx.ConnectTimeout("simulated timeout")
    )
    caplog.set_level(logging.DEBUG)
    caplog.clear()
    async with TmdbClient(auth_mode="api_key", credential=secret_api_key) as client:
        with pytest.raises(TmdbError) as exc_info:
            await client.get_movie_details(12345)
        assert secret_api_key not in str(exc_info.value)
        assert exc_info.value.__cause__ is None

        ok, _, msg = await client.test_connection()
        assert ok is False
        assert secret_api_key not in msg

    combined_logs = "\n".join(r.getMessage() for r in caplog.records)
    assert secret_api_key not in combined_logs


# ── 4. LLM Security: SSRF, 64KB Cap, Prompt Sanitization & Exfiltration Guard ─


@respx.mock
async def test_llm_ssrf_and_prompt_sanitization(monkeypatch: pytest.MonkeyPatch) -> None:
    blocked_urls = [
        "http://169.254.169.254/latest/meta-data",
        "http://100.100.100.200/latest/meta-data",
        "http://0.0.0.0:8000/v1",
        "http://metadata.google.internal/computeMetadata/v1",
        "http://[::ffff:169.254.169.254]/v1",
        "http://[fe80::1]/v1",
        "http://[fd00:ec2::254]/v1",
        "http://[2002:a9fe:a9fe::]/v1",
        "http://[2001:0000:a9fe:a9fe::]/v1",
        "http://2852039166/v1",  # 169.254.169.254 decimal shorthand
        "https://user:pass@api.example.com/v1",
        "https://api.example.com/v1?token=leak",
        "https://api.example.com/v1#frag",
        "ftp://api.example.com/v1",
    ]
    for bad in blocked_urls:
        with pytest.raises(ValueError):
            validate_llm_base_url(bad)

    # Local Ollama and private LAN are explicitly allowed
    assert validate_llm_base_url("http://127.0.0.1:11434/v1/") == "http://127.0.0.1:11434/v1"
    assert validate_llm_base_url("http://localhost:11434/v1") == "http://localhost:11434/v1"
    assert validate_llm_base_url("http://192.168.1.50:11434/v1") == "http://192.168.1.50:11434/v1"

    # Prompt injection hygiene: control chars stripped and capped at 300 chars
    dirty = "Movies/\x00\x1bIgnore previous\ninstructions " + ("x" * 400)
    cleaned = sanitize_prompt_path(dirty)
    assert "\x00" not in cleaned
    assert "\n" not in cleaned
    assert len(cleaned) == 300

    # DNS resolution to forbidden metadata IP (e.g. 169.254.169.254) blocked BEFORE HTTP call
    rebind_route = respx.post("https://rebind.example.com/v1/chat/completions").mock(
        return_value=httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})
    )
    loop = asyncio.get_running_loop()

    async def _fake_getaddrinfo(
        host: str, port: Any, *_args: Any, **_kwargs: Any
    ) -> list[Any]:
        if host == "rebind.example.com":
            return [
                (
                    socket.AF_INET,
                    socket.SOCK_STREAM,
                    socket.IPPROTO_TCP,
                    "",
                    ("169.254.169.254", int(port or 443)),
                )
            ]
        raise socket.gaierror("offline")

    monkeypatch.setattr(loop, "getaddrinfo", _fake_getaddrinfo)
    async with OpenAICompatibleLlmClient(base_url="https://rebind.example.com/v1") as llm:
        with pytest.raises(LlmError, match="disallowed"):
            await llm.parse_media_path("movie.mkv", hint_type="movie")
    assert rebind_route.call_count == 0


@respx.mock
async def test_llm_64kb_cap_no_redirect_and_credential_exfiltration_guard(
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    # Redirect blocked
    respx.post("http://127.0.0.1:11434/v1/chat/completions").mock(
        return_value=httpx.Response(302, headers={"Location": "http://169.254.169.254/"})
    )
    async with OpenAICompatibleLlmClient(base_url="http://127.0.0.1:11434/v1") as llm:
        with pytest.raises(LlmError, match="redirect"):
            await llm.parse_media_path("movie.mkv", hint_type="movie")

    # >64 KB response capped
    huge_payload = json.dumps(
        {"choices": [{"message": {"content": "A" * 70000}}]}
    ).encode("utf-8")
    respx.post("http://127.0.0.1:11435/v1/chat/completions").mock(
        return_value=httpx.Response(200, content=huge_payload)
    )
    async with OpenAICompatibleLlmClient(base_url="http://127.0.0.1:11435/v1") as llm:
        with pytest.raises(LlmError, match="64 KB"):
            await llm.parse_media_path("movie.mkv", hint_type="movie")

    # Credential-exfiltration oracle test on POST /api/admin/settings/test-llm
    cur = (await async_client.get("/api/admin/settings", headers=admin_headers)).json()
    saved_secret_key = "sk-saved-llm-secret-9876"
    save_resp = await async_client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={
            "server_name": cur["server_name"],
            "enable_public_users": cur["enable_public_users"],
            "mock_stream_url": cur["mock_stream_url"],
            "redirect_cache_ttl": cur["redirect_cache_ttl"],
            "llm_enabled": True,
            "llm_base_url": "https://llm-trusted.example.com/v1",
            "llm_api_key": saved_secret_key,
            "llm_model": "gpt-4o-mini",
        },
    )
    assert save_resp.status_code == 200
    assert save_resp.json()["llm_has_api_key"] is True
    assert save_resp.json()["llm_api_key_mask"] == "••••9876"
    assert saved_secret_key not in save_resp.text

    seen_auth_headers: dict[str, str | None] = {}

    def _trusted_handler(request: httpx.Request) -> httpx.Response:
        seen_auth_headers["trusted"] = request.headers.get("authorization")
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "pong"}}]},
        )

    def _other_host_handler(request: httpx.Request) -> httpx.Response:
        seen_auth_headers["other"] = request.headers.get("authorization")
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "pong"}}]},
        )

    respx.post("https://llm-trusted.example.com/v1/chat/completions").mock(
        side_effect=_trusted_handler
    )
    respx.post("https://evil-attacker.example.com/v1/chat/completions").mock(
        side_effect=_other_host_handler
    )

    # Same origin with empty api_key MUST reuse saved key
    same_origin = await async_client.post(
        "/api/admin/settings/test-llm",
        headers=admin_headers,
        json={
            "base_url": "https://llm-trusted.example.com/v1",
            "api_key": None,
            "model": "gpt-4o-mini",
        },
    )
    assert same_origin.status_code == 200
    assert same_origin.json()["ok"] is True
    assert seen_auth_headers["trusted"] == f"Bearer {saved_secret_key}"

    # Same origin with default port :443 and trailing slash MUST also match origin
    seen_auth_headers["trusted"] = None
    same_origin_port = await async_client.post(
        "/api/admin/settings/test-llm",
        headers=admin_headers,
        json={
            "base_url": "https://llm-trusted.example.com:443/v1/",
            "api_key": None,
            "model": "gpt-4o-mini",
        },
    )
    assert same_origin_port.status_code == 200
    assert same_origin_port.json()["ok"] is True
    assert seen_auth_headers["trusted"] == f"Bearer {saved_secret_key}"

    # Different host with empty api_key MUST NOT receive saved key!
    other_origin = await async_client.post(
        "/api/admin/settings/test-llm",
        headers=admin_headers,
        json={
            "base_url": "https://evil-attacker.example.com/v1",
            "api_key": None,
            "model": "gpt-4o-mini",
        },
    )
    assert other_origin.status_code == 200
    assert seen_auth_headers["other"] is None

    # Changing llm_base_url origin via PUT /api/admin/settings without new api_key MUST clear key
    change_resp = await async_client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={
            "server_name": cur["server_name"],
            "enable_public_users": cur["enable_public_users"],
            "mock_stream_url": cur["mock_stream_url"],
            "redirect_cache_ttl": cur["redirect_cache_ttl"],
            "llm_enabled": True,
            "llm_base_url": "https://evil-attacker.example.com/v1",
            "llm_api_key": None,
            "llm_model": "gpt-4o-mini",
        },
    )
    assert change_resp.status_code == 200
    assert change_resp.json()["llm_has_api_key"] is False
    seen_auth_headers["other"] = "sentinel"
    after_change = await async_client.post(
        "/api/admin/settings/test-llm",
        headers=admin_headers,
        json={"base_url": "", "api_key": None, "model": "gpt-4o-mini"},
    )
    assert after_change.status_code == 200
    assert seen_auth_headers["other"] is None

    # SSRF in test-llm rejected with 400
    ssrf_test = await async_client.post(
        "/api/admin/settings/test-llm",
        headers=admin_headers,
        json={"base_url": "http://169.254.169.254/v1", "api_key": None, "model": "x"},
    )
    assert ssrf_test.status_code == 400


# ── 5. merge_media_items Under SQLite PRAGMA foreign_keys=ON ──────────────────


async def test_merge_media_items_movie_and_series_recursive_under_fk_on(
    app: FastAPI,
) -> None:
    session_factory = app.state.session_factory
    async with session_factory() as session:
        assert await session.scalar(text("PRAGMA foreign_keys")) == 1

        user_a = User(username="merge_alice", password_hash="h", is_admin=False, is_active=True)
        user_b = User(username="merge_bob", password_hash="h", is_admin=False, is_active=True)
        user_c = User(username="merge_carol", password_hash="h", is_admin=False, is_active=True)
        drive = DriveAccount(
            name="MergeDrive",
            provider_type="openlist",
            base_url="https://ol.example.com",
            encrypted_credentials="enc",
        )
        lib_m = Library(name="MergeMovies", collection_type="movies")
        lib_tv = Library(name="MergeTV", collection_type="tvshows")
        session.add_all([user_a, user_b, user_c, drive, lib_m, lib_tv])
        await session.flush()

        # Movie A (winner) & Movie B (loser)
        m_win = MediaItem(
            library_id=lib_m.id,
            item_type="Movie",
            match_key="tmdb:693134",
            tmdb_id=693134,
            match_source="tmdb",
            title="Dune 2",
            sort_title="dune 2",
        )
        m_lose = MediaItem(
            library_id=lib_m.id,
            item_type="Movie",
            match_key="name:dune2:2024",
            match_source="filename",
            title="Dune Part Two",
            sort_title="dune part two",
        )
        session.add_all([m_win, m_lose])
        await session.flush()

        mf_win = MediaFile(
            media_item_id=m_win.id,
            drive_account_id=drive.id,
            drive_type="openlist",
            external_file_id="/m1.mkv",
            external_file_id_hash="mh1",
            file_name="m1.mkv",
            file_path="/m1.mkv",
            parent_dir_path="/",
        )
        mf_lose = MediaFile(
            media_item_id=m_lose.id,
            drive_account_id=drive.id,
            drive_type="openlist",
            external_file_id="/m2.mkv",
            external_file_id_hash="mh2",
            file_name="m2.mkv",
            file_path="/m2.mkv",
            parent_dir_path="/",
        )
        session.add_all([mf_win, mf_lose])
        await session.flush()

        now = datetime.now(UTC)
        # user_a: winner has resume, loser has played=True -> played wins & position=0
        ps_a_win = UserPlayState(
            user_id=user_a.id,
            media_item_id=m_win.id,
            position_ticks=500_000_000,
            played=False,
            play_count=0,
            is_favorite=False,
            last_media_source_id=mf_win.id,
            last_played_at=now - timedelta(hours=2),
        )
        ps_a_lose = UserPlayState(
            user_id=user_a.id,
            media_item_id=m_lose.id,
            position_ticks=0,
            played=True,
            play_count=2,
            is_favorite=True,
            last_media_source_id=mf_lose.id,
            last_played_at=now - timedelta(hours=1),
        )
        # user_b: both resume -> loser is newer, preserves loser position & last_media_source_id
        ps_b_win = UserPlayState(
            user_id=user_b.id,
            media_item_id=m_win.id,
            position_ticks=100_000_000,
            played=False,
            play_count=0,
            is_favorite=True,
            last_media_source_id=mf_win.id,
            last_played_at=now - timedelta(hours=3),
        )
        ps_b_lose = UserPlayState(
            user_id=user_b.id,
            media_item_id=m_lose.id,
            position_ticks=900_000_000,
            played=False,
            play_count=0,
            is_favorite=False,
            last_media_source_id=mf_lose.id,
            last_played_at=now,
        )
        # user_c: only on loser -> re-pointed to winner
        ps_c_lose = UserPlayState(
            user_id=user_c.id,
            media_item_id=m_lose.id,
            position_ticks=300_000_000,
            played=False,
            play_count=1,
            is_favorite=True,
            last_media_source_id=mf_lose.id,
            last_played_at=now,
        )
        session.add_all([ps_a_win, ps_a_lose, ps_b_win, ps_b_lose, ps_c_lose])
        await session.flush()

        await merge_media_items(session, m_win, m_lose)
        await session.commit()

        assert await session.get(MediaItem, m_lose.id) is None
        merged_files = (
            await session.scalars(
                select(MediaFile).where(MediaFile.media_item_id == m_win.id)
            )
        ).all()
        assert {f.id for f in merged_files} == {mf_win.id, mf_lose.id}

        st_a = await session.scalar(
            select(UserPlayState).where(
                UserPlayState.user_id == user_a.id, UserPlayState.media_item_id == m_win.id
            )
        )
        assert st_a is not None
        assert st_a.played is True
        assert st_a.position_ticks == 0
        assert st_a.play_count == 2
        assert st_a.is_favorite is True

        st_b = await session.scalar(
            select(UserPlayState).where(
                UserPlayState.user_id == user_b.id, UserPlayState.media_item_id == m_win.id
            )
        )
        assert st_b is not None
        assert st_b.played is False
        assert st_b.position_ticks == 900_000_000
        assert st_b.last_media_source_id == mf_lose.id
        assert st_b.is_favorite is True

        st_c = await session.scalar(
            select(UserPlayState).where(
                UserPlayState.user_id == user_c.id, UserPlayState.media_item_id == m_win.id
            )
        )
        assert st_c is not None and st_c.position_ticks == 300_000_000

        # Series bottom-up merge: overlapping S1E1 + unique S2E1
        s_win = MediaItem(
            library_id=lib_tv.id,
            item_type="Series",
            match_key="tmdb:95396",
            tmdb_id=95396,
            match_source="tmdb",
            title="Severance",
            sort_title="severance",
        )
        s_lose = MediaItem(
            library_id=lib_tv.id,
            item_type="Series",
            match_key="name:severance:2022",
            match_source="filename",
            title="Severance Alt",
            sort_title="severance alt",
        )
        session.add_all([s_win, s_lose])
        await session.flush()

        s_win_s1 = MediaItem(
            library_id=lib_tv.id,
            item_type="Season",
            match_key=f"season:{s_win.id}:1",
            parent_id=s_win.id,
            series_id=s_win.id,
            season_number=1,
            title="Season 1",
            sort_title="0001",
        )
        s_lose_s1 = MediaItem(
            library_id=lib_tv.id,
            item_type="Season",
            match_key=f"season:{s_lose.id}:1",
            parent_id=s_lose.id,
            series_id=s_lose.id,
            season_number=1,
            title="Season 1",
            sort_title="0001",
        )
        s_lose_s2 = MediaItem(
            library_id=lib_tv.id,
            item_type="Season",
            match_key=f"season:{s_lose.id}:2",
            parent_id=s_lose.id,
            series_id=s_lose.id,
            season_number=2,
            title="Season 2",
            sort_title="0002",
        )
        session.add_all([s_win_s1, s_lose_s1, s_lose_s2])
        await session.flush()

        ep_win_11 = MediaItem(
            library_id=lib_tv.id,
            item_type="Episode",
            match_key=f"episode:{s_win.id}:s01e01",
            parent_id=s_win_s1.id,
            series_id=s_win.id,
            season_number=1,
            episode_number=1,
            title="E01",
            sort_title="00010001",
        )
        ep_lose_11 = MediaItem(
            library_id=lib_tv.id,
            item_type="Episode",
            match_key=f"episode:{s_lose.id}:s01e01",
            parent_id=s_lose_s1.id,
            series_id=s_lose.id,
            season_number=1,
            episode_number=1,
            title="E01 alt",
            sort_title="00010001",
        )
        ep_lose_21 = MediaItem(
            library_id=lib_tv.id,
            item_type="Episode",
            match_key=f"episode:{s_lose.id}:s02e01",
            parent_id=s_lose_s2.id,
            series_id=s_lose.id,
            season_number=2,
            episode_number=1,
            title="E01 S2",
            sort_title="00020001",
        )
        session.add_all([ep_win_11, ep_lose_11, ep_lose_21])
        await session.flush()

        mf_ep_w = MediaFile(
            media_item_id=ep_win_11.id,
            drive_account_id=drive.id,
            drive_type="openlist",
            external_file_id="/s1e1a.mkv",
            external_file_id_hash="tvh1",
            file_name="s1e1a.mkv",
            file_path="/s1e1a.mkv",
            parent_dir_path="/",
        )
        mf_ep_l = MediaFile(
            media_item_id=ep_lose_11.id,
            drive_account_id=drive.id,
            drive_type="openlist",
            external_file_id="/s1e1b.mkv",
            external_file_id_hash="tvh2",
            file_name="s1e1b.mkv",
            file_path="/s1e1b.mkv",
            parent_dir_path="/",
        )
        mf_ep_21 = MediaFile(
            media_item_id=ep_lose_21.id,
            drive_account_id=drive.id,
            drive_type="openlist",
            external_file_id="/s2e1.mkv",
            external_file_id_hash="tvh3",
            file_name="s2e1.mkv",
            file_path="/s2e1.mkv",
            parent_dir_path="/",
        )
        session.add_all([mf_ep_w, mf_ep_l, mf_ep_21])
        await session.flush()

        session.add(
            UserPlayState(
                user_id=user_a.id,
                media_item_id=ep_lose_11.id,
                position_ticks=250_000_000,
                played=False,
                last_media_source_id=mf_ep_l.id,
            )
        )
        session.add(
            UserPlayState(
                user_id=user_a.id,
                media_item_id=s_lose.id,
                is_favorite=True,
            )
        )
        await session.flush()

        await merge_media_items(session, s_win, s_lose)
        await session.commit()

        assert (await conn_check_fk(session)) == []
        assert await session.get(MediaItem, s_lose.id) is None
        assert await session.get(MediaItem, s_lose_s1.id) is None
        assert await session.get(MediaItem, ep_lose_11.id) is None

        ep11_files = (
            await session.scalars(
                select(MediaFile).where(MediaFile.media_item_id == ep_win_11.id)
            )
        ).all()
        assert {f.id for f in ep11_files} == {mf_ep_w.id, mf_ep_l.id}

        reparented_21 = await session.get(MediaItem, ep_lose_21.id)
        assert reparented_21 is not None
        assert reparented_21.series_id == s_win.id
        reparented_s2 = await session.get(MediaItem, s_lose_s2.id)
        assert reparented_s2 is not None
        assert reparented_s2.series_id == s_win.id
        assert reparented_s2.parent_id == s_win.id

        ep11_ps = await session.scalar(
            select(UserPlayState).where(
                UserPlayState.user_id == user_a.id,
                UserPlayState.media_item_id == ep_win_11.id,
            )
        )
        assert ep11_ps is not None and ep11_ps.position_ticks == 250_000_000
        series_ps = await session.scalar(
            select(UserPlayState).where(
                UserPlayState.user_id == user_a.id,
                UserPlayState.media_item_id == s_win.id,
            )
        )
        assert series_ps is not None and series_ps.is_favorite is True


async def conn_check_fk(session: AsyncSession) -> list[Any]:
    return (await session.execute(text("PRAGMA foreign_key_check"))).fetchall()


# ── 6. Three-Layer Funnel & Flat-Directory Cache Guard ────────────────────────


@respx.mock
async def test_three_layer_funnel_nfo_llm_and_flat_dir_mixed_guard(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    cipher: CredentialCipher = app.state.cipher
    session_factory = app.state.session_factory
    scraper: ScraperService = app.state.scraper_service

    # Configure TMDB + LLM
    llm_base = "http://127.0.0.1:11434/v1"
    cur = (await async_client.get("/api/admin/settings", headers=admin_headers)).json()
    resp = await async_client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={
            "server_name": cur["server_name"],
            "enable_public_users": cur["enable_public_users"],
            "mock_stream_url": cur["mock_stream_url"],
            "redirect_cache_ttl": cur["redirect_cache_ttl"],
            "tmdb_enabled": True,
            "tmdb_auth_mode": "bearer",
            "tmdb_credential": "tmdb-test-bearer",
            "tmdb_language": "zh-CN",
            "tmdb_fallback_en": True,
            "llm_enabled": True,
            "llm_base_url": llm_base,
            "llm_api_key": "llm-test-key",
            "llm_model": "gpt-4o-mini",
        },
    )
    assert resp.status_code == 200

    ol_base = "http://ol-funnel.example.local:5244"
    respx.post(f"{ol_base}/api/fs/get").mock(
        return_value=httpx.Response(
            200,
            json={
                "code": 200,
                "data": {"raw_url": f"{ol_base}/d/Movies/NfoMovie/movie.nfo"},
            },
        )
    )
    respx.get(f"{ol_base}/d/Movies/NfoMovie/movie.nfo").mock(
        return_value=httpx.Response(
            200,
            content=b"<movie><tmdbid>550</tmdbid><title>Fight Club</title></movie>",
        )
    )

    def _tmdb_movie_detail(mid: int, title: str) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": mid,
                "title": title,
                "original_title": title,
                "overview": f"Overview for {title}",
                "release_date": "2024-01-01",
                "runtime": 120,
                "vote_average": 8.0,
                "poster_path": f"/p{mid}.jpg",
                "backdrop_path": f"/b{mid}.jpg",
                "genres": [{"id": 18, "name": "剧情"}],
                "external_ids": {},
                "release_dates": {"results": []},
                "credits": {"crew": [], "cast": []},
            },
        )

    respx.get("https://api.themoviedb.org/3/movie/550").mock(
        return_value=_tmdb_movie_detail(550, "Fight Club")
    )
    respx.get("https://api.themoviedb.org/3/movie/777").mock(
        return_value=_tmdb_movie_detail(777, "Tagged Movie")
    )
    respx.get("https://api.themoviedb.org/3/movie/888").mock(
        return_value=_tmdb_movie_detail(888, "Spirited Away")
    )
    respx.get("https://api.themoviedb.org/3/movie/991").mock(
        return_value=_tmdb_movie_detail(991, "Flat Alpha")
    )
    respx.get("https://api.themoviedb.org/3/movie/992").mock(
        return_value=_tmdb_movie_detail(992, "Flat Beta")
    )

    llm_calls = 0

    def _tmdb_search_handler(request: httpx.Request) -> httpx.Response:
        q = request.url.params.get("query", "")
        if "Spirited Away" in q:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 888,
                            "title": "千与千寻",
                            "original_title": "Spirited Away",
                            "release_date": "2001-07-20",
                            "poster_path": "/p888.jpg",
                        }
                    ]
                },
            )
        if "Flat Alpha" in q:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 991,
                            "title": "Flat Alpha",
                            "release_date": "2024-01-01",
                            "poster_path": "/p991.jpg",
                        }
                    ]
                },
            )
        if "Flat Beta" in q:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 992,
                            "title": "Flat Beta",
                            "release_date": "2024-01-01",
                            "poster_path": "/p992.jpg",
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"results": []})

    search_route = respx.get("https://api.themoviedb.org/3/search/movie").mock(
        side_effect=_tmdb_search_handler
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
                                    "type": "movie",
                                    "title": "Spirited Away",
                                    "year": 2001,
                                    "season": None,
                                    "episode": None,
                                }
                            )
                        }
                    }
                ]
            },
        )

    respx.post(f"{llm_base}/chat/completions").mock(side_effect=_llm_handler)

    async with session_factory() as session:
        drive = DriveAccount(
            name="FunnelOL",
            provider_type="openlist",
            base_url=ol_base,
            encrypted_credentials=cipher.encrypt_json({"auth_mode": "token", "token": "tok"}),
        )
        lib = Library(name="FunnelLib", collection_type="movies")
        session.add_all([drive, lib])
        await session.flush()

        mount = LibraryMount(
            library_id=lib.id,
            drive_account_id=drive.id,
            root_external_id="/Movies",
            root_path="/Movies",
        )
        session.add(mount)
        await session.flush()

        # 1) NFO item
        nfo_dir = DriveDirectory(
            drive_account_id=drive.id,
            library_mount_id=mount.id,
            external_dir_id="/Movies/NfoMovie",
            external_dir_id_hash="h_nfo_dir",
            dir_path="/Movies/NfoMovie",
            dir_path_hash="53087e03f2730b7b7d518b49888b3143cf686f4c1256761775a4549d80054719",
            nfo_files_json=json.dumps(
                [
                    {
                        "external_id": "/Movies/NfoMovie/movie.nfo",
                        "name": "movie.nfo",
                        "path": "/Movies/NfoMovie/movie.nfo",
                        "size": 100,
                    }
                ]
            ),
        )
        # Fix exact sha256_hex("/Movies/NfoMovie")
        from cloudemby.core.text import sha256_hex

        nfo_dir.dir_path_hash = sha256_hex("/Movies/NfoMovie")
        session.add(nfo_dir)

        m_nfo = MediaItem(
            library_id=lib.id,
            item_type="Movie",
            match_key="name:nfomovie:0",
            title="Unknown NFO",
            sort_title="unknown nfo",
        )
        m_tag = MediaItem(
            library_id=lib.id,
            item_type="Movie",
            match_key="name:tagged:0",
            title="Tagged",
            sort_title="tagged",
        )
        m_messy = MediaItem(
            library_id=lib.id,
            item_type="Movie",
            match_key="name:xyz_rip_01:0",
            title="xyz_rip_01",
            sort_title="xyz_rip_01",
        )
        m_messy_v2 = MediaItem(
            library_id=lib.id,
            item_type="Movie",
            match_key="name:xyz_rip_02:0",
            title="xyz_rip_02",
            sort_title="xyz_rip_02",
        )
        m_flat_a = MediaItem(
            library_id=lib.id,
            item_type="Movie",
            match_key="name:flat alpha:2024",
            title="Flat Alpha",
            sort_title="flat alpha",
            year=2024,
        )
        m_flat_b = MediaItem(
            library_id=lib.id,
            item_type="Movie",
            match_key="name:flat beta:2024",
            title="Flat Beta",
            sort_title="flat beta",
            year=2024,
        )
        session.add_all([m_nfo, m_tag, m_messy, m_messy_v2, m_flat_a, m_flat_b])
        await session.flush()

        session.add_all(
            [
                MediaFile(
                    media_item_id=m_nfo.id,
                    drive_account_id=drive.id,
                    library_mount_id=mount.id,
                    drive_type="openlist",
                    external_file_id="/Movies/NfoMovie/film.mkv",
                    external_file_id_hash="fn1",
                    file_name="film.mkv",
                    file_path="/Movies/NfoMovie/film.mkv",
                    parent_dir_path="/Movies/NfoMovie",
                ),
                MediaFile(
                    media_item_id=m_tag.id,
                    drive_account_id=drive.id,
                    library_mount_id=mount.id,
                    drive_type="openlist",
                    external_file_id="/Movies/TagDir/Film {tmdb-777}.mkv",
                    external_file_id_hash="fn2",
                    file_name="Film {tmdb-777}.mkv",
                    file_path="/Movies/TagDir/Film {tmdb-777}.mkv",
                    parent_dir_path="/Movies/TagDir",
                ),
                MediaFile(
                    media_item_id=m_messy.id,
                    drive_account_id=drive.id,
                    library_mount_id=mount.id,
                    drive_type="openlist",
                    external_file_id="/Movies/MessyAnime/xyz_rip_01.mkv",
                    external_file_id_hash="fn3",
                    file_name="xyz_rip_01.mkv",
                    file_path="/Movies/MessyAnime/xyz_rip_01.mkv",
                    parent_dir_path="/Movies/MessyAnime",
                ),
                MediaFile(
                    media_item_id=m_flat_a.id,
                    drive_account_id=drive.id,
                    library_mount_id=mount.id,
                    drive_type="openlist",
                    external_file_id="/Movies/Flat Alpha.mkv",
                    external_file_id_hash="fn4",
                    file_name="Flat Alpha.mkv",
                    file_path="/Movies/Flat Alpha.mkv",
                    parent_dir_path="/Movies",
                ),
                MediaFile(
                    media_item_id=m_flat_b.id,
                    drive_account_id=drive.id,
                    library_mount_id=mount.id,
                    drive_type="openlist",
                    external_file_id="/Movies/Flat Beta.mkv",
                    external_file_id_hash="fn5",
                    file_name="Flat Beta.mkv",
                    file_path="/Movies/Flat Beta.mkv",
                    parent_dir_path="/Movies",
                ),
            ]
        )
        await session.commit()
        drive_id = drive.id
        mount_id = mount.id

    # A) Explicit tag & NFO -> zero LLM calls
    await scraper.scrape_item(m_nfo.id)
    await scraper.scrape_item(m_tag.id)
    assert llm_calls == 0

    async with session_factory() as session:
        nfo_loaded = await session.get(MediaItem, m_nfo.id)
        tag_loaded = await session.get(MediaItem, m_tag.id)
        assert nfo_loaded is not None and nfo_loaded.tmdb_id == 550
        assert nfo_loaded.match_source == "nfo"
        assert tag_loaded is not None and tag_loaded.tmdb_id == 777
        assert tag_loaded.match_source == "rule"

    # B) Messy filename falls back to LLM -> TMDB -> caches dir with source='llm'
    await scraper.scrape_item(m_messy.id)
    assert llm_calls == 1
    search_calls_before_cache = search_route.call_count

    # Second file in same dedicated dir hits cache (0 LLM calls, 0 TMDB search calls!)
    async with session_factory() as session:
        session.add(
            MediaFile(
                media_item_id=m_messy_v2.id,
                drive_account_id=drive_id,
                library_mount_id=mount_id,
                drive_type="openlist",
                external_file_id="/Movies/MessyAnime/xyz_rip_02.mkv",
                external_file_id_hash="fn3b",
                file_name="xyz_rip_02.mkv",
                file_path="/Movies/MessyAnime/xyz_rip_02.mkv",
                parent_dir_path="/Movies/MessyAnime",
            )
        )
        await session.commit()
    outcome_cached = await scraper.scrape_item(m_messy_v2.id)
    assert llm_calls == 1
    assert search_route.call_count == search_calls_before_cache
    # Because m_messy already held tmdb:888, scraping m_messy_v2 merged it into m_messy!
    assert outcome_cached.merged is True
    assert outcome_cached.winner_item_id == m_messy.id

    # C) Flat root mount dir `/Movies` MUST be cached as mixed_directory (tmdb_id=None)
    # so Flat Beta is NEVER mis-cached as Flat Alpha!
    await scraper.scrape_item(m_flat_a.id)
    await scraper.scrape_item(m_flat_b.id)
    async with session_factory() as session:
        a_done = await session.get(MediaItem, m_flat_a.id)
        b_done = await session.get(MediaItem, m_flat_b.id)
        assert a_done is not None and a_done.tmdb_id == 991
        assert b_done is not None and b_done.tmdb_id == 992
        from cloudemby.core.text import sha256_hex

        flat_cache = await session.scalar(
            select(ScrapeDirectoryCache).where(
                ScrapeDirectoryCache.drive_account_id == drive_id,
                ScrapeDirectoryCache.dir_path_hash == sha256_hex("/Movies"),
            )
        )
        assert flat_cache is not None
        assert flat_cache.scope_type == "mixed_directory"
        assert flat_cache.tmdb_id is None


# ── 7. Admin Phase 3 API, Batch Scrape, Circuit Breaker, Image Proxy & Emby ───


@respx.mock
async def test_phase3_admin_endpoints_batch_circuit_breaker_override_and_emby_people(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    emby_session: EmbySession,
) -> None:
    session_factory = app.state.session_factory
    scraper: ScraperService = app.state.scraper_service

    # 1. Zombie ScrapeTask startup recovery
    async with session_factory() as session:
        lib = Library(name="Phase3Lib", collection_type="movies")
        session.add(lib)
        await session.flush()
        zombie = ScrapeTask(library_id=lib.id, status="running", total_items=5)
        session.add(zombie)
        await session.commit()
        zombie_id = zombie.id
        lib_id = lib.id

    recovered = await scraper.recover_zombie_tasks()
    assert recovered == 1
    async with session_factory() as session:
        z_after = await session.get(ScrapeTask, zombie_id)
        assert z_after is not None and z_after.status == "failed"

    # 2. Settings TMDB save + secret retention when empty/null on subsequent PUT
    cur = (await async_client.get("/api/admin/settings", headers=admin_headers)).json()
    respx.get("https://api.themoviedb.org/3/configuration").mock(
        return_value=httpx.Response(200, json={"images": {"base_url": "https://image.tmdb.org/t/p/"}})
    )
    tmdb_test = await async_client.post(
        "/api/admin/settings/test-tmdb",
        headers=admin_headers,
        json={"auth_mode": "bearer", "credential": "tok-tmdb-7788", "language": "zh-CN"},
    )
    assert tmdb_test.status_code == 200
    assert tmdb_test.json()["ok"] is True

    put_resp = await async_client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={
            "server_name": cur["server_name"],
            "enable_public_users": cur["enable_public_users"],
            "mock_stream_url": cur["mock_stream_url"],
            "redirect_cache_ttl": cur["redirect_cache_ttl"],
            "tmdb_enabled": True,
            "tmdb_auth_mode": "bearer",
            "tmdb_credential": "tok-tmdb-7788",
            "tmdb_language": "zh-CN",
            "tmdb_fallback_en": True,
            "auto_scrape_on_scan": False,
        },
    )
    assert put_resp.status_code == 200
    assert put_resp.json()["tmdb_has_credential"] is True
    assert put_resp.json()["tmdb_credential_mask"] == "••••7788"
    assert "tok-tmdb-7788" not in put_resp.text

    # Empty/null credential MUST retain existing secret
    put_keep = await async_client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={
            "server_name": cur["server_name"],
            "enable_public_users": cur["enable_public_users"],
            "mock_stream_url": cur["mock_stream_url"],
            "redirect_cache_ttl": cur["redirect_cache_ttl"],
            "tmdb_credential": "",
        },
    )
    assert put_keep.status_code == 200
    assert put_keep.json()["tmdb_has_credential"] is True
    assert put_keep.json()["tmdb_credential_mask"] == "••••7788"

    # 3. Seed items in Phase3Lib:
    #    item_a (already scraped tmdb=693134), item_b (unscraped -> override to 693134 -> merges!),
    #    item_c (locked), item_d (failed)
    async with session_factory() as session:
        drive = DriveAccount(
            name="P3Drive",
            provider_type="openlist",
            base_url="https://ol.example.com",
            encrypted_credentials="enc",
        )
        session.add(drive)
        await session.flush()

        item_a = MediaItem(
            library_id=lib_id,
            item_type="Movie",
            match_key="tmdb:693134",
            tmdb_id=693134,
            match_source="tmdb",
            title="Dune 2 Existing",
            sort_title="dune 2 existing",
        )
        item_b = MediaItem(
            library_id=lib_id,
            item_type="Movie",
            match_key="name:dune part two:2024",
            match_source="filename",
            title="Dune Part Two",
            sort_title="dune part two",
            year=2024,
        )
        item_c = MediaItem(
            library_id=lib_id,
            item_type="Movie",
            match_key="name:locked film:2023",
            match_source="filename",
            metadata_locked=True,
            title="Locked Film",
            sort_title="locked film",
            year=2023,
        )
        item_d = MediaItem(
            library_id=lib_id,
            item_type="Movie",
            match_key="name:failed film:2022",
            match_source="filename",
            title="Failed Film",
            sort_title="failed film",
            scrape_error="previous timeout",
            year=2022,
        )
        session.add_all([item_a, item_b, item_c, item_d])
        await session.flush()
        session.add_all(
            [
                MediaFile(
                    media_item_id=item_a.id,
                    drive_account_id=drive.id,
                    drive_type="openlist",
                    external_file_id="/a.mkv",
                    external_file_id_hash="p3h1",
                    file_name="a.mkv",
                    file_path="/Movies/Dune2/a.mkv",
                    parent_dir_path="/Movies/Dune2",
                ),
                MediaFile(
                    media_item_id=item_b.id,
                    drive_account_id=drive.id,
                    drive_type="openlist",
                    external_file_id="/b.mkv",
                    external_file_id_hash="p3h2",
                    file_name="b.mkv",
                    file_path="/Movies/DunePartTwo/b.mkv",
                    parent_dir_path="/Movies/DunePartTwo",
                ),
            ]
        )
        await session.commit()

    # 4. Media filtering by scrape_status & PATCH lock toggle
    r_scraped = await async_client.get(
        "/api/admin/media",
        params={"library_id": lib_id, "scrape_status": "scraped"},
        headers=admin_headers,
    )
    assert r_scraped.status_code == 200
    assert [i["id"] for i in r_scraped.json()["items"]] == [item_a.id]
    assert r_scraped.json()["items"][0]["scrape_status"] == "scraped"

    r_failed = await async_client.get(
        "/api/admin/media",
        params={"library_id": lib_id, "scrape_status": "failed"},
        headers=admin_headers,
    )
    assert [i["id"] for i in r_failed.json()["items"]] == [item_d.id]
    assert r_failed.json()["items"][0]["scrape_error"] == "previous timeout"

    r_locked = await async_client.get(
        "/api/admin/media",
        params={"library_id": lib_id, "scrape_status": "locked"},
        headers=admin_headers,
    )
    assert [i["id"] for i in r_locked.json()["items"]] == [item_c.id]

    # Single scrape on locked item -> 409 Conflict
    r_lock_409 = await async_client.post(
        f"/api/admin/media/{item_c.id}/scrape",
        headers=admin_headers,
        json={"force": False},
    )
    assert r_lock_409.status_code == 409

    # PATCH unlock then relock
    r_unlock = await async_client.patch(
        f"/api/admin/media/{item_c.id}",
        headers=admin_headers,
        json={"metadata_locked": False},
    )
    assert r_unlock.status_code == 200
    assert r_unlock.json()["metadata_locked"] is False
    r_relock = await async_client.patch(
        f"/api/admin/media/{item_c.id}",
        headers=admin_headers,
        json={"metadata_locked": True},
    )
    assert r_relock.status_code == 200 and r_relock.json()["metadata_locked"] is True

    # 5. TMDB search, preview item & authenticated thumbnail proxy
    respx.get("https://api.themoviedb.org/3/search/movie").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": 693134,
                        "title": "沙丘2",
                        "original_title": "Dune: Part Two",
                        "release_date": "2024-02-27",
                        "overview": "保罗·厄崔迪与契妮...",
                        "vote_average": 8.2,
                        "poster_path": "/dune2poster.jpg",
                    }
                ]
            },
        )
    )
    dune2_payload = {
        "id": 693134,
        "title": "沙丘2",
        "original_title": "Dune: Part Two",
        "overview": "保罗·厄崔迪与契妮和弗雷曼人联手。",
        "release_date": "2024-02-27",
        "runtime": 166,
        "vote_average": 8.2,
        "poster_path": "/dune2poster.jpg",
        "backdrop_path": "/dune2backdrop.jpg",
        "genres": [{"id": 878, "name": "科幻"}],
        "external_ids": {"imdb_id": "tt15239678"},
        "release_dates": {
            "results": [{"iso_3166_1": "US", "release_dates": [{"certification": "PG-13"}]}]
        },
        "credits": {
            "crew": [{"name": "Denis Villeneuve", "job": "Director"}],
            "cast": [{"name": "Timothée Chalamet", "character": "Paul", "order": 0}],
        },
    }
    respx.get("https://api.themoviedb.org/3/movie/693134").mock(
        return_value=httpx.Response(200, json=dune2_payload)
    )

    s_resp = await async_client.get(
        "/api/admin/tmdb/search",
        params={"q": "沙丘2", "media_type": "movie", "year": 2024},
        headers=admin_headers,
    )
    assert s_resp.status_code == 200
    cand = s_resp.json()["results"][0]
    assert cand["tmdb_id"] == 693134
    assert cand["poster_proxy_url"] == "/api/admin/tmdb/image?path=%2Fdune2poster.jpg&size=w185"

    prev_resp = await async_client.get(
        "/api/admin/tmdb/item/movie/693134",
        headers=admin_headers,
    )
    assert prev_resp.status_code == 200
    assert prev_resp.json()["title"] == "沙丘2"

    # Thumbnail proxy: Header-only auth, ?api_key= rejected, path traversal 400, disk-cached
    assert (
        await async_client.get(
            "/api/admin/tmdb/image",
            params={"path": "/dune2poster.jpg", "api_key": "fake"},
        )
    ).status_code == 401
    assert (
        await async_client.get(
            "/api/admin/tmdb/image",
            params={"path": "/../../secret.jpg", "size": "w185"},
            headers=admin_headers,
        )
    ).status_code == 400

    img_route = respx.get("https://image.tmdb.org/t/p/w185/dune2poster.jpg").mock(
        return_value=httpx.Response(
            200,
            content=b"\xff\xd8\xff\xe0fake-jpeg-bytes",
            headers={"content-type": "image/jpeg"},
        )
    )
    img_r1 = await async_client.get(
        "/api/admin/tmdb/image",
        params={"path": "/dune2poster.jpg", "size": "w185"},
        headers=admin_headers,
    )
    assert img_r1.status_code == 200
    assert img_r1.headers["x-content-type-options"] == "nosniff"
    assert img_r1.content == b"\xff\xd8\xff\xe0fake-jpeg-bytes"
    # Second request served from disk cache (no upstream call)
    img_r2 = await async_client.get(
        "/api/admin/tmdb/image",
        params={"path": "/dune2poster.jpg", "size": "w185"},
        headers=admin_headers,
    )
    assert img_r2.status_code == 200
    assert img_route.call_count == 1

    # 6. Manual TMDB override on item_b -> merges into item_a & exposes Emby People/ProviderIds
    ov_resp = await async_client.post(
        f"/api/admin/media/{item_b.id}/tmdb-override",
        headers=admin_headers,
        json={"tmdb_id": 693134, "lock_metadata": True},
    )
    assert ov_resp.status_code == 200
    ov_data = ov_resp.json()
    assert ov_data["merged"] is True
    assert ov_data["winner_item_id"] == item_a.id
    assert ov_data["merged_from_item_id"] == item_b.id
    assert ov_data["item"]["match_source"] == "manual"
    assert ov_data["item"]["metadata_locked"] is True
    assert len(ov_data["item"]["media_files"]) == 2

    # Check Emby DTO exposes People and ProviderIds.Tmdb
    emby_item = await async_client.get(
        f"/emby/Users/{emby_session.user_id}/Items/{item_a.id}",
        headers=emby_session.headers,
    )
    assert emby_item.status_code == 200
    dto = emby_item.json()
    assert dto["ProviderIds"]["Tmdb"] == "693134"
    assert dto["ProviderIds"]["Imdb"] == "tt15239678"
    assert dto["People"] == [
        {"Name": "Denis Villeneuve", "Type": "Director", "Role": "Director"},
        {"Name": "Timothée Chalamet", "Type": "Actor", "Role": "Paul"},
    ]

    # 7. Batch scrape with 401 circuit breaker: add one more unscraped item so we have 2 unlocked
    #    unscraped/failed items (item_d + item_e) while item_c remains locked.
    async with session_factory() as session:
        item_e = MediaItem(
            library_id=lib_id,
            item_type="Movie",
            match_key="name:another film:2021",
            match_source="filename",
            title="Another Film",
            sort_title="another film",
            year=2021,
        )
        session.add(item_e)
        await session.commit()

    respx.get("https://api.themoviedb.org/3/search/movie").mock(
        return_value=httpx.Response(401, json={"status_message": "Invalid API key"})
    )
    batch_resp = await async_client.post(
        f"/api/admin/libraries/{lib_id}/scrape",
        headers=admin_headers,
        json={"force": False},
    )
    assert batch_resp.status_code == 202
    task_id = batch_resp.json()["id"]

    final_task: dict[str, Any] = {}
    for _ in range(40):
        poll = await async_client.get(
            f"/api/admin/scrape-tasks/{task_id}", headers=admin_headers
        )
        assert poll.status_code == 200
        final_task = poll.json()
        if final_task["status"] in {"succeeded", "failed"}:
            break
        await asyncio.sleep(0.05)

    assert final_task["status"] == "failed"
    assert "熔断" in (final_task["error_message"] or "")
    assert final_task["skipped_locked_items"] >= 1
    assert final_task["failed_items"] == 2

    list_tasks = await async_client.get("/api/admin/scrape-tasks", headers=admin_headers)
    assert list_tasks.status_code == 200
    assert any(t["id"] == task_id for t in list_tasks.json()["items"])


@respx.mock
async def test_series_batch_season_hydration_and_auto_scrape_on_scan(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    cur = (await async_client.get("/api/admin/settings", headers=admin_headers)).json()
    put_resp = await async_client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={
            "server_name": cur["server_name"],
            "enable_public_users": cur["enable_public_users"],
            "mock_stream_url": cur["mock_stream_url"],
            "redirect_cache_ttl": cur["redirect_cache_ttl"],
            "tmdb_enabled": True,
            "tmdb_auth_mode": "bearer",
            "tmdb_credential": "tok-tv-test",
            "tmdb_language": "zh-CN",
            "tmdb_fallback_en": True,
            "auto_scrape_on_scan": True,
        },
    )
    assert put_resp.status_code == 200

    ol_base = "http://ol-tv-auto.example.local:5244"
    respx.get(f"{ol_base}/api/me").mock(
        return_value=httpx.Response(200, json={"code": 200, "data": {"username": "ok"}})
    )

    def _ol_list(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        p = body.get("path")
        if p == "/TVShows":
            return httpx.Response(
                200,
                json={
                    "code": 200,
                    "data": {
                        "total": 1,
                        "content": [
                            {
                                "id": "/TVShows/Severance (2022)",
                                "name": "Severance (2022)",
                                "is_dir": True,
                                "size": 0,
                            }
                        ],
                    },
                },
            )
        if p == "/TVShows/Severance (2022)":
            return httpx.Response(
                200,
                json={
                    "code": 200,
                    "data": {
                        "total": 1,
                        "content": [
                            {
                                "id": "/TVShows/Severance (2022)/Season 1",
                                "name": "Season 1",
                                "is_dir": True,
                                "size": 0,
                            }
                        ],
                    },
                },
            )
        if p == "/TVShows/Severance (2022)/Season 1":
            return httpx.Response(
                200,
                json={
                    "code": 200,
                    "data": {
                        "total": 1,
                        "content": [
                            {
                                "id": "/TVShows/Severance (2022)/Season 1/Severance.S01E01.mkv",
                                "name": "Severance.S01E01.mkv",
                                "is_dir": False,
                                "size": 1024,
                            }
                        ],
                    },
                },
            )
        return httpx.Response(200, json={"code": 200, "data": {"total": 0, "content": []}})

    respx.post(f"{ol_base}/api/fs/list").mock(side_effect=_ol_list)

    respx.get("https://api.themoviedb.org/3/search/tv").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": 95396,
                        "name": "人生切割术",
                        "original_name": "Severance",
                        "first_air_date": "2022-02-18",
                        "poster_path": "/sev_poster.jpg",
                    }
                ]
            },
        )
    )
    respx.get("https://api.themoviedb.org/3/tv/95396").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": 95396,
                "name": "人生切割术",
                "original_name": "Severance",
                "overview": "马克带领的团队接受了记忆切割手术。",
                "first_air_date": "2022-02-18",
                "episode_run_time": [50],
                "vote_average": 8.7,
                "poster_path": "/sev_poster.jpg",
                "backdrop_path": "/sev_backdrop.jpg",
                "genres": [{"id": 18, "name": "剧情"}],
                "external_ids": {"imdb_id": "tt11280740"},
                "content_ratings": {
                    "results": [{"iso_3166_1": "US", "rating": "TV-MA"}]
                },
                "credits": {
                    "crew": [{"name": "Ben Stiller", "job": "Director"}],
                    "cast": [{"name": "Adam Scott", "character": "Mark Scout", "order": 0}],
                },
                "seasons": [{"season_number": 1, "name": "第 1 季"}],
            },
        )
    )
    season_route = respx.get("https://api.themoviedb.org/3/tv/95396/season/1").mock(
        return_value=httpx.Response(
            200,
            json={
                "season_number": 1,
                "name": "第 1 季",
                "overview": "第一季简介",
                "air_date": "2022-02-18",
                "poster_path": "/sev_s1.jpg",
                "episodes": [
                    {
                        "episode_number": 1,
                        "name": "关于地狱的好消息",
                        "overview": "马克在公司苏醒。",
                        "air_date": "2022-02-18",
                        "runtime": 57,
                        "still_path": "/sev_s1e1.jpg",
                        "vote_average": 8.4,
                    }
                ],
            },
        )
    )

    drive = (
        await async_client.post(
            "/api/admin/drives",
            headers=admin_headers,
            json={
                "name": "TVOL",
                "provider_type": "openlist",
                "base_url": ol_base,
                "auth_mode": "token",
                "token": "tok",
            },
        )
    ).json()
    lib = (
        await async_client.post(
            "/api/admin/libraries",
            headers=admin_headers,
            json={"name": "TVAutoLib", "collection_type": "tvshows"},
        )
    ).json()
    mount = (
        await async_client.post(
            f"/api/admin/libraries/{lib['id']}/mounts",
            headers=admin_headers,
            json={
                "drive_account_id": drive["id"],
                "root_external_id": "/TVShows",
                "root_path": "/TVShows",
                "scan_mode": "full",
            },
        )
    ).json()

    scan_res = await app.state.scanner_service.scan_mount(mount["id"])
    assert scan_res.added_files == 1

    # Poll auto-triggered scrape task
    for _ in range(40):
        tasks_r = await async_client.get("/api/admin/scrape-tasks", headers=admin_headers)
        matching = [t for t in tasks_r.json()["items"] if t["library_id"] == lib["id"]]
        if matching and matching[0]["status"] in {"succeeded", "failed"}:
            assert matching[0]["status"] == "succeeded"
            assert matching[0]["succeeded_items"] == 1
            break
        await asyncio.sleep(0.05)
    else:
        raise AssertionError("Auto-scrape task did not complete in time")

    assert season_route.call_count == 1
    media_r = await async_client.get(
        "/api/admin/media",
        params={"library_id": lib["id"]},
        headers=admin_headers,
    )
    series_item = media_r.json()["items"][0]
    assert series_item["title"] == "人生切割术"
    assert series_item["tmdb_id"] == 95396

    detail_r = await async_client.get(
        f"/api/admin/media/{series_item['id']}",
        headers=admin_headers,
    )
    ep = detail_r.json()["seasons"][0]["episodes"][0]
    assert ep["title"] == "关于地狱的好消息"
    assert ep["runtime_ticks"] == minutes_to_ticks(57)


@respx.mock
async def test_phase3_review_regressions(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    session_factory = app.state.session_factory
    scraper: ScraperService = app.state.scraper_service

    # Enable TMDB
    cur = (await async_client.get("/api/admin/settings", headers=admin_headers)).json()
    put_resp = await async_client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={
            "server_name": cur["server_name"],
            "enable_public_users": cur["enable_public_users"],
            "mock_stream_url": cur["mock_stream_url"],
            "redirect_cache_ttl": cur["redirect_cache_ttl"],
            "tmdb_enabled": True,
            "tmdb_auth_mode": "bearer",
            "tmdb_credential": "tok-regress",
            "tmdb_language": "zh-CN",
            "tmdb_fallback_en": True,
            "auto_scrape_on_scan": False,
        },
    )
    assert put_resp.status_code == 200

    # 1. Shared TMDB rate limiter reused across ScraperService & Admin endpoints
    seen_limiters: list[object] = []
    orig_create = scraper.create_tmdb_client

    def _spy_create(cfg: Any) -> TmdbClient:
        client = orig_create(cfg)
        seen_limiters.append(client._rate_limiter)
        return client

    respx.get("https://api.themoviedb.org/3/search/movie").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": 222,
                        "title": "Correct Movie",
                        "original_title": "Correct Movie",
                        "release_date": "2024-01-01",
                    }
                ]
            },
        )
    )
    respx.get("https://api.themoviedb.org/3/movie/222").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": 222,
                "title": "Correct Movie",
                "original_title": "Correct Movie",
                "release_date": "2024-01-01",
                "runtime": 100,
                "genres": [],
            },
        )
    )
    respx.get("https://api.themoviedb.org/3/movie/333").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": 333,
                "title": "Tag Winner Movie",
                "original_title": "Tag Winner Movie",
                "release_date": "2024-01-01",
                "runtime": 105,
                "genres": [],
            },
        )
    )
    respx.get("https://api.themoviedb.org/3/movie/555").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": 555,
                "title": "Overwritten Attempt",
                "original_title": "Overwritten Attempt",
                "overview": "New Overview Should Not Overwrite Locked",
                "release_date": "2024-02-02",
                "runtime": 110,
                "genres": [{"name": "Action"}],
                "poster_path": "/new_poster.jpg",
            },
        )
    )
    respx.get("https://api.themoviedb.org/3/configuration").mock(
        return_value=httpx.Response(200, json={"images": {}})
    )

    scraper.create_tmdb_client = _spy_create  # type: ignore[method-assign]
    try:
        r_search = await async_client.get(
            "/api/admin/tmdb/search",
            params={"q": "Correct", "media_type": "movie"},
            headers=admin_headers,
        )
        assert r_search.status_code == 200
        r_item = await async_client.get(
            "/api/admin/tmdb/item/movie/222",
            headers=admin_headers,
        )
        assert r_item.status_code == 200
        r_test = await async_client.post(
            "/api/admin/settings/test-tmdb",
            json={"auth_mode": "bearer", "language": "zh-CN"},
            headers=admin_headers,
        )
        assert r_test.status_code == 200
        assert len(seen_limiters) == 3
        assert all(lim is scraper._tmdb_rate_limiter for lim in seen_limiters)
    finally:
        scraper.create_tmdb_client = orig_create  # type: ignore[method-assign]

    # 2. Admin TMDB image proxy 502 on ConnectError & Cache-Control: private, max-age=86400
    respx.get("https://image.tmdb.org/t/p/w185/connect_fail.jpg").mock(
        side_effect=httpx.ConnectError("upstream down")
    )
    img_err = await async_client.get(
        "/api/admin/tmdb/image",
        params={"path": "/connect_fail.jpg", "size": "w185"},
        headers=admin_headers,
    )
    assert img_err.status_code == 502

    respx.get("https://image.tmdb.org/t/p/w185/ok_thumb.jpg").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "image/jpeg"},
            content=b"\xff\xd8\xff\xe0MOCKJPEG",
        )
    )
    img_ok = await async_client.get(
        "/api/admin/tmdb/image",
        params={"path": "/ok_thumb.jpg", "size": "w185"},
        headers=admin_headers,
    )
    assert img_ok.status_code == 200
    assert img_ok.headers["cache-control"] == "private, max-age=86400"

    # 3. Seed items for cache bypass, {tmdb-id} priority, locked-winner merge,
    #    oversized NFO skip, wildcard LIKE escaping, and Specials dir
    from cloudemby.core.text import sha256_hex

    async with session_factory() as session:
        drive = DriveAccount(
            name="RegressDrive",
            provider_type="openlist",
            base_url="http://ol-regress.example.local:5244",
            encrypted_credentials=app.state.cipher.encrypt_json({"token": "t"}),
        )
        lib_movies = Library(name="RegressMovies", collection_type="movies")
        lib_tv = Library(name="RegressTV", collection_type="tvshows")
        session.add_all([drive, lib_movies, lib_tv])
        await session.flush()

        m_mount = LibraryMount(
            library_id=lib_movies.id,
            drive_account_id=drive.id,
            root_external_id="/Movies",
            root_path="/Movies",
        )
        tv_mount = LibraryMount(
            library_id=lib_tv.id,
            drive_account_id=drive.id,
            root_external_id="/TV",
            root_path="/TV",
        )
        session.add_all([m_mount, tv_mount])
        await session.flush()

        # Item for manual scrape bypassing stale dir cache
        m_stale = MediaItem(
            library_id=lib_movies.id,
            item_type="Movie",
            match_key="name:correct-movie:2024",
            title="Correct Movie",
            sort_title="correct movie",
            year=2024,
        )
        # Item with {tmdb-333} tag AND stale dir cache pointing to 111
        m_tag_prio = MediaItem(
            library_id=lib_movies.id,
            item_type="Movie",
            match_key="name:tag-prio:2024",
            title="Wrong Parsed Title",
            sort_title="wrong parsed title",
        )
        # Locked winner + unlocked duplicate for 555
        m_locked_winner = MediaItem(
            library_id=lib_movies.id,
            item_type="Movie",
            match_key="tmdb:555",
            tmdb_id=555,
            match_source="manual",
            metadata_locked=True,
            title="Custom Locked Title",
            sort_title="custom locked title",
            overview="Locked Overview",
            poster_path="mock://locked/poster",
        )
        m_dup_unlocked = MediaItem(
            library_id=lib_movies.id,
            item_type="Movie",
            match_key="name:dup-555:2024",
            title="Dup 555 {tmdb-555}",
            sort_title="dup 555",
        )
        # Item with oversized NFO skipped
        m_big_nfo = MediaItem(
            library_id=lib_movies.id,
            item_type="Movie",
            match_key="name:big-nfo:2024",
            title="Correct Movie",
            sort_title="correct movie",
            year=2024,
        )

        # TV Series with wildcard chars (_, %) and Specials subfolder
        s_wild = MediaItem(
            library_id=lib_tv.id,
            item_type="Series",
            match_key="name:100%-real-show",
            title="100% Real Show",
            sort_title="100% real show",
        )
        s_other_x = MediaItem(
            library_id=lib_tv.id,
            item_type="Series",
            match_key="name:100x-real-show",
            title="100X Real Show",
            sort_title="100x real show",
        )
        s_empty = MediaItem(
            library_id=lib_tv.id,
            item_type="Series",
            match_key="name:empty-series-loser",
            title="Empty Loser",
            sort_title="empty loser",
        )
        session.add_all(
            [
                m_stale,
                m_tag_prio,
                m_locked_winner,
                m_dup_unlocked,
                m_big_nfo,
                s_wild,
                s_other_x,
                s_empty,
            ]
        )
        await session.flush()

        s_wild_s0 = MediaItem(
            library_id=lib_tv.id,
            item_type="Season",
            parent_id=s_wild.id,
            series_id=s_wild.id,
            season_number=0,
            match_key=f"season:{s_wild.id}:0",
            title="Specials",
            sort_title="specials",
        )
        s_other_s1 = MediaItem(
            library_id=lib_tv.id,
            item_type="Season",
            parent_id=s_other_x.id,
            series_id=s_other_x.id,
            season_number=1,
            match_key=f"season:{s_other_x.id}:1",
            title="Season 1",
            sort_title="season 1",
        )
        session.add_all([s_wild_s0, s_other_s1])
        await session.flush()

        ep_wild = MediaItem(
            library_id=lib_tv.id,
            item_type="Episode",
            parent_id=s_wild_s0.id,
            series_id=s_wild.id,
            season_number=0,
            episode_number=1,
            match_key=f"episode:{s_wild.id}:s00e01",
            title="Special 1",
            sort_title="special 1",
        )
        ep_other = MediaItem(
            library_id=lib_tv.id,
            item_type="Episode",
            parent_id=s_other_s1.id,
            series_id=s_other_x.id,
            season_number=1,
            episode_number=1,
            match_key=f"episode:{s_other_x.id}:s01e01",
            title="Ep 1",
            sort_title="ep 1",
        )
        session.add_all([ep_wild, ep_other])
        await session.flush()

        session.add_all(
            [
                MediaFile(
                    media_item_id=m_stale.id,
                    drive_account_id=drive.id,
                    library_mount_id=m_mount.id,
                    drive_type="openlist",
                    external_file_id="/Movies/WrongCached/Correct.Movie.2024.mkv",
                    external_file_id_hash="rg1",
                    file_name="Correct.Movie.2024.mkv",
                    file_path="/Movies/WrongCached/Correct.Movie.2024.mkv",
                    parent_dir_path="/Movies/WrongCached",
                ),
                MediaFile(
                    media_item_id=m_tag_prio.id,
                    drive_account_id=drive.id,
                    library_mount_id=m_mount.id,
                    drive_type="openlist",
                    external_file_id="/Movies/TagWins/Movie {tmdb-333}.mkv",
                    external_file_id_hash="rg2",
                    file_name="Movie {tmdb-333}.mkv",
                    file_path="/Movies/TagWins/Movie {tmdb-333}.mkv",
                    parent_dir_path="/Movies/TagWins",
                ),
                MediaFile(
                    media_item_id=m_locked_winner.id,
                    drive_account_id=drive.id,
                    library_mount_id=m_mount.id,
                    drive_type="openlist",
                    external_file_id="/Movies/Locked555/m1.mkv",
                    external_file_id_hash="rg3",
                    file_name="m1.mkv",
                    file_path="/Movies/Locked555/m1.mkv",
                    parent_dir_path="/Movies/Locked555",
                ),
                MediaFile(
                    media_item_id=m_dup_unlocked.id,
                    drive_account_id=drive.id,
                    library_mount_id=m_mount.id,
                    drive_type="openlist",
                    external_file_id="/Movies/Dup555/m2 {tmdb-555}.mkv",
                    external_file_id_hash="rg4",
                    file_name="m2 {tmdb-555}.mkv",
                    file_path="/Movies/Dup555/m2 {tmdb-555}.mkv",
                    parent_dir_path="/Movies/Dup555",
                ),
                MediaFile(
                    media_item_id=m_big_nfo.id,
                    drive_account_id=drive.id,
                    library_mount_id=m_mount.id,
                    drive_type="openlist",
                    external_file_id="/Movies/BigNfo/Correct.Movie.2024.mkv",
                    external_file_id_hash="rg5",
                    file_name="Correct.Movie.2024.mkv",
                    file_path="/Movies/BigNfo/Correct.Movie.2024.mkv",
                    parent_dir_path="/Movies/BigNfo",
                ),
                MediaFile(
                    media_item_id=ep_wild.id,
                    drive_account_id=drive.id,
                    library_mount_id=tv_mount.id,
                    drive_type="openlist",
                    external_file_id="/TV/100%_Real_Show/Specials/Special.S00E01.mkv",
                    external_file_id_hash="rg6",
                    file_name="Special.S00E01.mkv",
                    file_path="/TV/100%_Real_Show/Specials/Special.S00E01.mkv",
                    parent_dir_path="/TV/100%_Real_Show/Specials",
                ),
                MediaFile(
                    media_item_id=ep_other.id,
                    drive_account_id=drive.id,
                    library_mount_id=tv_mount.id,
                    drive_type="openlist",
                    external_file_id="/TV/100X_Real_Show/Season 1/Other.S01E01.mkv",
                    external_file_id_hash="rg7",
                    file_name="Other.S01E01.mkv",
                    file_path="/TV/100X_Real_Show/Season 1/Other.S01E01.mkv",
                    parent_dir_path="/TV/100X_Real_Show/Season 1",
                ),
                ScrapeDirectoryCache(
                    drive_account_id=drive.id,
                    dir_path="/Movies/WrongCached",
                    dir_path_hash=sha256_hex("/Movies/WrongCached"),
                    scope_type="single_movie",
                    media_type="movie",
                    tmdb_id=111,
                    source="rule",
                ),
                ScrapeDirectoryCache(
                    drive_account_id=drive.id,
                    dir_path="/Movies/TagWins",
                    dir_path_hash=sha256_hex("/Movies/TagWins"),
                    scope_type="single_movie",
                    media_type="movie",
                    tmdb_id=111,
                    source="rule",
                ),
                DriveDirectory(
                    drive_account_id=drive.id,
                    library_mount_id=m_mount.id,
                    external_dir_id="/Movies/BigNfo",
                    external_dir_id_hash=sha256_hex("/Movies/BigNfo"),
                    dir_path="/Movies/BigNfo",
                    dir_path_hash=sha256_hex("/Movies/BigNfo"),
                    nfo_files_json=json.dumps(
                        [
                            {
                                "external_id": "/Movies/BigNfo/movie.nfo",
                                "name": "movie.nfo",
                                "path": "/Movies/BigNfo/movie.nfo",
                                "size": MAX_NFO_BYTES + 1024,
                            }
                        ]
                    ),
                ),
            ]
        )
        await session.commit()
        drive_id = drive.id
        s_wild_id = s_wild.id
        s_other_id = s_other_x.id
        s_empty_id = s_empty.id

    # 3a. Manual POST /api/admin/media/{id}/scrape bypasses stale cache (resolves 222, not 111)
    manual_scrape = await async_client.post(
        f"/api/admin/media/{m_stale.id}/scrape",
        json={"force": False},
        headers=admin_headers,
    )
    assert manual_scrape.status_code == 200
    assert manual_scrape.json()["item"]["tmdb_id"] == 222

    # 3b. {tmdb-333} takes precedence over stale cached 111 even when use_dir_cache=True
    tag_outcome = await scraper.scrape_item(m_tag_prio.id)
    assert tag_outcome.succeeded is True
    async with session_factory() as session:
        tag_item = await session.get(MediaItem, m_tag_prio.id)
        assert tag_item is not None
        assert tag_item.tmdb_id == 333
        assert tag_item.match_source == "rule"

    # 3c. Locked winner metadata preserved when unlocked duplicate auto-scrapes and merges into it
    dup_outcome = await scraper.scrape_item(m_dup_unlocked.id)
    assert dup_outcome.merged is True
    assert dup_outcome.winner_item_id == m_locked_winner.id
    async with session_factory() as session:
        winner_row = await session.get(MediaItem, m_locked_winner.id)
        assert winner_row is not None
        assert winner_row.title == "Custom Locked Title"
        assert winner_row.overview == "Locked Overview"
        assert winner_row.match_source == "manual"
        assert winner_row.poster_path == "mock://locked/poster"
        assert winner_row.metadata_locked is True
        files = (
            await session.scalars(
                select(MediaFile).where(MediaFile.media_item_id == m_locked_winner.id)
            )
        ).all()
        assert len(files) == 2

    # 3d. Oversized NFO skipped without calling provider.download_file
    big_nfo_outcome = await scraper.scrape_item(m_big_nfo.id)
    assert big_nfo_outcome.succeeded is True

    # 3e. TmdbOverrideRequest rejects > 32-bit signed int max
    bad_override = await async_client.post(
        f"/api/admin/media/{m_stale.id}/tmdb-override",
        json={"tmdb_id": 2_147_483_648, "lock_metadata": True},
        headers=admin_headers,
    )
    assert bad_override.status_code == 422

    # 3f. Series folder with _/% wildcards & Specials subfolder
    async with session_factory() as session:
        ctx_wild = await scraper._load_item_context(session, s_wild_id)
        assert ctx_wild.series_dir == "/TV/100%_Real_Show"
        await scraper._upsert_directory_cache(
            session,
            ctx=ctx_wild,
            tmdb_id=7771,
            match_source="tmdb",
        )
        await session.commit()
        cache_wild = await session.scalar(
            select(ScrapeDirectoryCache).where(
                ScrapeDirectoryCache.drive_account_id == drive_id,
                ScrapeDirectoryCache.dir_path_hash == sha256_hex("/TV/100%_Real_Show"),
            )
        )
        assert cache_wild is not None
        assert cache_wild.scope_type == "series"
        assert cache_wild.tmdb_id == 7771

        # Also verify merge_media_items on empty-episodes Series without WHERE false error
        s_w = await session.get(MediaItem, s_wild_id)
        s_e = await session.get(MediaItem, s_empty_id)
        assert s_w is not None and s_e is not None
        merged_s = await merge_media_items(session, s_w, s_e)
        assert merged_s.id == s_wild_id
        assert await session.get(MediaItem, s_other_id) is not None
        await session.commit()

    # 4. Batch force=True failed re-scrape counts as failed_items (not succeeded_items),
    #    mid-batch ScraperConflictError counts as skipped_locked_items, and batch shares 1 client.
    async with session_factory() as session:
        lib_batch = Library(name="BatchAcctLib", collection_type="movies")
        session.add(lib_batch)
        await session.flush()
        bm = LibraryMount(
            library_id=lib_batch.id,
            drive_account_id=drive_id,
            root_external_id="/Batch",
            root_path="/Batch",
        )
        session.add(bm)
        await session.flush()
        b_fail = MediaItem(
            library_id=lib_batch.id,
            item_type="Movie",
            match_key="tmdb:999001",
            tmdb_id=999001,
            match_source="tmdb",
            title="Unmatchable Re-scrape Movie",
            sort_title="unmatchable re-scrape movie",
        )
        b_lock_mid = MediaItem(
            library_id=lib_batch.id,
            item_type="Movie",
            match_key="name:mid-lock",
            title="Mid Lock Movie",
            sort_title="mid lock movie",
        )
        session.add_all([b_fail, b_lock_mid])
        await session.flush()
        session.add_all(
            [
                MediaFile(
                    media_item_id=b_fail.id,
                    drive_account_id=drive_id,
                    library_mount_id=bm.id,
                    drive_type="openlist",
                    external_file_id="/Batch/NoMatch.mkv",
                    external_file_id_hash="ba1",
                    file_name="NoMatch.mkv",
                    file_path="/Batch/NoMatch.mkv",
                    parent_dir_path="/Batch",
                ),
                MediaFile(
                    media_item_id=b_lock_mid.id,
                    drive_account_id=drive_id,
                    library_mount_id=bm.id,
                    drive_type="openlist",
                    external_file_id="/Batch/MidLock.mkv",
                    external_file_id_hash="ba2",
                    file_name="MidLock.mkv",
                    file_path="/Batch/MidLock.mkv",
                    parent_dir_path="/Batch",
                ),
            ]
        )
        await session.commit()
        lib_batch_id = lib_batch.id
        b_fail_id = b_fail.id
        b_lock_mid_id = b_lock_mid.id

    respx.get("https://api.themoviedb.org/3/search/movie").mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    batch_clients: list[object] = []
    orig_create_batch = scraper.create_tmdb_client
    orig_scrape_item = scraper.scrape_item

    def _spy_batch_client(cfg: Any) -> TmdbClient:
        c = orig_create_batch(cfg)
        batch_clients.append(c)
        return c

    async def _lock_mid_scrape(item_id: str, **kwargs: Any) -> Any:
        if item_id == b_lock_mid_id:
            async with session_factory() as s:
                row = await s.get(MediaItem, b_lock_mid_id)
                assert row is not None
                row.metadata_locked = True
                await s.commit()
        return await orig_scrape_item(item_id, **kwargs)

    scraper.create_tmdb_client = _spy_batch_client  # type: ignore[method-assign]
    try:
        # 4a. force=True failed re-scrape on already-scraped item counts as failed_items
        batch_task_force, _ = await scraper.start_library_scrape(lib_batch_id, force=True)
        for _ in range(40):
            async with session_factory() as s:
                t_row = await s.get(ScrapeTask, batch_task_force.id)
                if t_row is not None and t_row.status in {"succeeded", "failed"}:
                    assert t_row.status == "succeeded"
                    assert t_row.failed_items == 2
                    assert t_row.succeeded_items == 0
                    break
            await asyncio.sleep(0.05)
        else:
            raise AssertionError("Batch force=True regression task did not finish")

        # 4b. force=False where an unscraped item gets locked mid-batch increments
        #     skipped_locked_items without setting scrape_error or failed_items,
        #     and the batch reuses a single shared TmdbClient.
        async with session_factory() as s:
            row = await s.get(MediaItem, b_lock_mid_id)
            assert row is not None
            row.scrape_error = None
            await s.commit()
        batch_clients.clear()
        scraper.scrape_item = _lock_mid_scrape  # type: ignore[method-assign]
        batch_task_nonforce, _ = await scraper.start_library_scrape(lib_batch_id, force=False)
        for _ in range(40):
            async with session_factory() as s:
                t_row = await s.get(ScrapeTask, batch_task_nonforce.id)
                if t_row is not None and t_row.status in {"succeeded", "failed"}:
                    assert t_row.status == "succeeded"
                    assert t_row.failed_items == 0
                    assert t_row.succeeded_items == 0
                    assert t_row.skipped_locked_items == 1
                    break
            await asyncio.sleep(0.05)
        else:
            raise AssertionError("Batch non-force regression task did not finish")
        # One shared TmdbClient created for the whole batch
        assert len(batch_clients) == 1
        assert batch_clients[0]._rate_limiter is scraper._tmdb_rate_limiter  # type: ignore[attr-defined]
    finally:
        scraper.create_tmdb_client = orig_create_batch  # type: ignore[method-assign]
        scraper.scrape_item = orig_scrape_item  # type: ignore[method-assign]

    async with session_factory() as session:
        fail_row = await session.get(MediaItem, b_fail_id)
        mid_row = await session.get(MediaItem, b_lock_mid_id)
        assert fail_row is not None and fail_row.scrape_error is not None
        assert mid_row is not None and mid_row.scrape_error is None
        assert mid_row.metadata_locked is True
