"""Tests for OpenList v3 adapter (respx mocked), filename parser, and ScannerService."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cloudemby.core.security import CredentialCipher
from cloudemby.db.models import (
    Base,
    DriveAccount,
    Library,
    LibraryMount,
    MediaFile,
    MediaItem,
    MediaSubtitle,
    User,
    UserPlayState,
)
from cloudemby.db.session import create_async_engine_from_url
from cloudemby.providers.base import DriveDirRef, DriveFileRef
from cloudemby.providers.openlist import OpenListDriveProvider
from cloudemby.scanner.parser import (
    match_subtitles_to_video,
    parse_media_path,
    parse_subtitle_name,
)
from cloudemby.scanner.service import ScannerService

# ── OpenList v3 Provider (respx) ──────────────────────────────────────────────


def _assert_no_bearer_prefix(request: httpx.Request) -> None:
    auth = request.headers.get("authorization")
    if auth is not None:
        assert not auth.lower().startswith("bearer "), (
            f"OpenList Authorization header must NOT have 'Bearer ' prefix, got {auth!r}"
        )


@respx.mock
async def test_openlist_static_token_raw_auth_pagination_and_empty_dir() -> None:
    base_url = "http://openlist.internal:5244"
    seen_per_pages: list[int] = []

    def _list_handler(request: httpx.Request) -> httpx.Response:
        _assert_no_bearer_prefix(request)
        assert request.headers["authorization"] == "raw-static-token-123"
        body = json.loads(request.content.decode("utf-8"))
        seen_per_pages.append(body["per_page"])
        assert body["per_page"] == 100

        if body["path"] == "/Empty":
            return httpx.Response(
                200, json={"code": 200, "message": "success", "data": {"content": None, "total": 0}}
            )

        page = body["page"]
        if page == 1:
            items = [
                {"id": f"id-{i}", "name": f"movie_{i}.mkv", "is_dir": False, "size": 1000 + i}
                for i in range(100)
            ]
            return httpx.Response(
                200,
                json={"code": 200, "message": "success", "data": {"content": items, "total": 105}},
            )
        items = [
            {"id": f"id-{i}", "name": f"movie_{i}.mkv", "is_dir": False, "size": 1000 + i}
            for i in range(100, 105)
        ]
        return httpx.Response(
            200, json={"code": 200, "message": "success", "data": {"content": items, "total": 105}}
        )

    respx.post(f"{base_url}/api/fs/list").mock(side_effect=_list_handler)

    provider = OpenListDriveProvider(
        base_url=base_url,
        auth_mode="token",
        token="raw-static-token-123",
        rate_limit_qps=50.0,
    )
    try:
        entries = await provider.list_directory(DriveDirRef("/", "/"))
        assert len(entries) == 105
        assert seen_per_pages == [100, 100]
        assert all(p != 0 for p in seen_per_pages)

        empty_entries = await provider.list_directory(DriveDirRef("/Empty", "/Empty"))
        assert empty_entries == []
    finally:
        await provider.aclose()


@respx.mock
async def test_openlist_password_login_and_singleflight_code_401_relogin() -> None:
    base_url = "http://openlist.internal:5244"
    login_calls = 0
    persisted_tokens: list[str] = []

    async def _on_creds_updated(updated: dict[str, Any]) -> None:
        persisted_tokens.append(str(updated.get("token")))

    def _login_handler(request: httpx.Request) -> httpx.Response:
        nonlocal login_calls
        login_calls += 1
        body = json.loads(request.content.decode("utf-8"))
        assert body == {"username": "admin", "password": "secret"}
        return httpx.Response(
            200,
            json={"code": 200, "message": "success", "data": {"token": "jwt-fresh-999"}},
        )

    def _me_handler(request: httpx.Request) -> httpx.Response:
        _assert_no_bearer_prefix(request)
        if request.headers.get("authorization") != "jwt-fresh-999":
            # OpenList frequently returns HTTP 200 with JSON code == 401
            return httpx.Response(200, json={"code": 401, "message": "token expired", "data": None})
        return httpx.Response(
            200, json={"code": 200, "message": "success", "data": {"username": "admin"}}
        )

    def _list_handler(request: httpx.Request) -> httpx.Response:
        _assert_no_bearer_prefix(request)
        if request.headers.get("authorization") != "jwt-fresh-999":
            return httpx.Response(200, json={"code": 401, "message": "token expired", "data": None})
        return httpx.Response(
            200, json={"code": 200, "message": "success", "data": {"content": [], "total": 0}}
        )

    respx.post(f"{base_url}/api/auth/login").mock(side_effect=_login_handler)
    respx.get(f"{base_url}/api/me").mock(side_effect=_me_handler)
    respx.post(f"{base_url}/api/fs/list").mock(side_effect=_list_handler)

    provider = OpenListDriveProvider(
        base_url=base_url,
        auth_mode="password",
        username="admin",
        password="secret",
        token="jwt-stale-000",
        rate_limit_qps=50.0,
        on_credentials_updated=_on_creds_updated,
    )
    try:
        # Two concurrent requests hit code=401 simultaneously; login MUST run only once
        r1, r2 = await asyncio.gather(
            provider.test_connection(),
            provider.list_directory(DriveDirRef("/", "/")),
        )
        assert r1.ok is True
        assert r2 == []
        assert login_calls == 1
        assert persisted_tokens == ["jwt-fresh-999"]
    finally:
        await provider.aclose()


@respx.mock
async def test_openlist_get_direct_url_ua_passthrough_fallback_rewrite_and_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    internal_base = "http://10.0.0.8:5244"
    public_base = "https://pan.example.com"
    seen_uas: list[str | None] = []

    def _get_handler(request: httpx.Request) -> httpx.Response:
        _assert_no_bearer_prefix(request)
        seen_uas.append(request.headers.get("user-agent"))
        body = json.loads(request.content.decode("utf-8"))
        path = body["path"]
        if path == "/Movies/raw.mkv":
            return httpx.Response(
                200,
                json={
                    "code": 200,
                    "data": {
                        "raw_url": "http://10.0.0.8:5244/p/Movies/raw.mkv?sign=abc123",
                        "header": {"Referer": ["https://upstream.example.com"]},
                    },
                },
            )
        if path == "/Movies/中文 电影.mkv":
            return httpx.Response(
                200,
                json={
                    "code": 200,
                    "data": {
                        "raw_url": "",
                        "sign": "sig:val_1",
                    },
                },
            )
        return httpx.Response(
            200,
            json={"code": 200, "data": {"raw_url": "https://cdn.example.com/direct.mkv"}},
        )

    respx.post(f"{internal_base}/api/fs/get").mock(side_effect=_get_handler)

    provider = OpenListDriveProvider(
        base_url=internal_base,
        public_base_url=public_base,
        auth_mode="token",
        token="raw-tok",
        rate_limit_qps=50.0,
    )
    try:
        with caplog.at_level(logging.WARNING):
            res_raw = await provider.get_direct_url(
                DriveFileRef("f1", "/Movies/raw.mkv"),
                user_agent="Infuse-Direct/8.0.5",
            )
        assert res_raw.url == "https://pan.example.com/p/Movies/raw.mkv?sign=abc123"
        assert res_raw.required_headers == {"Referer": "https://upstream.example.com"}
        assert any("extra upstream headers" in rec.message for rec in caplog.records)

        # Missing UA must send explicit "" rather than python-httpx/...
        res_empty_ua = await provider.get_direct_url(
            DriveFileRef("f2", "/Movies/中文 电影.mkv"),
            user_agent=None,
        )
        assert res_empty_ua.url == (
            "https://pan.example.com/d/Movies/%E4%B8%AD%E6%96%87%20%E7%94%B5%E5%BD%B1.mkv?sign=sig:val_1"
        )

        # External CDN raw_url remains untouched
        res_cdn = await provider.get_direct_url(
            DriveFileRef("f3", "/Movies/cdn.mkv"),
            user_agent="Rex/2.1",
        )
        assert res_cdn.url == "https://cdn.example.com/direct.mkv"

        assert seen_uas == ["Infuse-Direct/8.0.5", "", "Rex/2.1"]
    finally:
        await provider.aclose()


# ── Parser ────────────────────────────────────────────────────────────────────


def test_parser_movies_multi_version_tv_chinese_and_subtitles() -> None:
    m1 = parse_media_path(
        "/Movies/Dune (2021)/Dune.2021.2160p.HEVC.DV.TrueHD.mkv",
        collection_type="movies",
        mount_root="/Movies",
    )
    m2 = parse_media_path(
        "/Movies/Dune (2021)/Dune.2021.1080p.H264.HDR10.mp4",
        collection_type="movies",
        mount_root="/Movies",
    )
    assert m1.item_type == "Movie"
    assert m1.match_key == m2.match_key
    assert m1.resolution == "2160p"
    assert m1.video_codec == "HEVC"
    assert m1.hdr_type == "DoVi"
    assert m2.resolution == "1080p"
    assert m2.video_codec == "H264"
    assert m2.hdr_type == "HDR10"

    ep_en = parse_media_path(
        "/TV/Andor (2022)/Season 1/Andor.S01E02.1080p.x265.mkv",
        collection_type="tvshows",
        mount_root="/TV",
    )
    assert ep_en.item_type == "Episode"
    assert ep_en.series_title == "Andor"
    assert ep_en.season == 1
    assert ep_en.episode == 2
    assert ep_en.video_codec == "HEVC"

    ep_cn = parse_media_path(
        "/剧集/三体/第一季/第01集.mkv",
        collection_type="tvshows",
        mount_root="/剧集",
    )
    assert ep_cn.item_type == "Episode"
    assert ep_cn.series_title == "三体"
    assert ep_cn.season == 1
    assert ep_cn.episode == 1

    ep_ep03 = parse_media_path(
        "/剧集/三体/第一季/EP03.1080p.mkv",
        collection_type="tvshows",
        mount_root="/剧集",
    )
    assert ep_ep03.season == 1
    assert ep_ep03.episode == 3
    assert ep_ep03.match_key == ep_cn.match_key

    sub_chs = parse_subtitle_name("Dune.2021.chs.default.srt")
    assert sub_chs.codec == "srt"
    assert sub_chs.language == "chi"
    assert sub_chs.is_default is True
    assert sub_chs.is_forced is False

    sub_eng = parse_subtitle_name("Dune.2021.eng.forced.ass")
    assert sub_eng.codec == "ass"
    assert sub_eng.language == "eng"
    assert sub_eng.is_default is False
    assert sub_eng.is_forced is True

    matched = match_subtitles_to_video(
        "Dune.2021.2160p.HEVC.mkv",
        ["Dune.2021.chs.default.srt", "Dune.2021.eng.srt", "Other.2020.chs.srt"],
    )
    assert matched == ["Dune.2021.chs.default.srt", "Dune.2021.eng.srt"]


# ── ScannerService End-to-End with respx OpenList Mock ────────────────────────


@respx.mock
async def test_scanner_service_openlist_e2e_soft_unavailable_and_recovery(tmp_path: Path) -> None:
    base_url = "http://openlist.mock:5244"
    state = {"include_1080p": True}

    def _list_handler(request: httpx.Request) -> httpx.Response:
        _assert_no_bearer_prefix(request)
        body = json.loads(request.content.decode("utf-8"))
        path = body["path"]
        if path == "/Movies":
            return httpx.Response(
                200,
                json={
                    "code": 200,
                    "data": {
                        "total": 1,
                        "content": [
                            {"id": "d-dune", "name": "Dune (2021)", "is_dir": True, "size": 0}
                        ],
                    },
                },
            )
        if path == "/Movies/Dune (2021)":
            entries: list[dict[str, Any]] = [
                {
                    "id": "f-dune-4k",
                    "name": "Dune.2021.2160p.HEVC.HDR10.mkv",
                    "is_dir": False,
                    "size": 5000,
                },
                {
                    "id": "s-dune-chs",
                    "name": "Dune.2021.chs.default.srt",
                    "is_dir": False,
                    "size": 256,
                },
            ]
            if state["include_1080p"]:
                entries.append(
                    {
                        "id": "f-dune-1080p",
                        "name": "Dune.2021.1080p.H264.mp4",
                        "is_dir": False,
                        "size": 2000,
                    }
                )
            return httpx.Response(
                200,
                json={"code": 200, "data": {"total": len(entries), "content": entries}},
            )
        return httpx.Response(200, json={"code": 200, "data": {"total": 0, "content": None}})

    respx.post(f"{base_url}/api/fs/list").mock(side_effect=_list_handler)

    db_url = f"sqlite+aiosqlite:///{tmp_path / 'scan.db'}"
    engine = create_async_engine_from_url(db_url)
    cipher = CredentialCipher(secret_key="scanner-test-key")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        session_factory = async_sessionmaker(
            bind=engine, class_=AsyncSession, expire_on_commit=False
        )
        async with session_factory() as session:
            user = User(username="u1", password_hash="x")
            drive = DriveAccount(
                name="OpenList Test",
                provider_type="openlist",
                base_url=base_url,
                encrypted_credentials=cipher.encrypt_json({"auth_mode": "token", "token": "tok1"}),
                rate_limit_qps=50.0,
            )
            lib = Library(name="Movies", collection_type="movies")
            session.add_all([user, drive, lib])
            await session.flush()
            mount = LibraryMount(
                library_id=lib.id,
                drive_account_id=drive.id,
                root_external_id="/Movies",
                root_path="/Movies",
            )
            session.add(mount)
            await session.commit()
            mount_id = mount.id
            user_id = user.id

        scanner = ScannerService(session_factory, cipher)

        # Scan 1: 1 MediaItem, 2 MediaFiles, 2 MediaSubtitle rows (shared across both versions)
        r1 = await scanner.scan_mount(mount_id)
        assert r1.status == "succeeded"
        assert r1.added_files == 2
        assert r1.unavailable_files == 0

        async with session_factory() as session:
            items = (await session.scalars(select(MediaItem))).all()
            files = (await session.scalars(select(MediaFile))).all()
            subs = (await session.scalars(select(MediaSubtitle))).all()
            assert len(items) == 1
            assert len(files) == 2
            assert len(subs) == 2
            item_id = items[0].id
            f1080 = next(f for f in files if f.resolution == "1080p")
            session.add(
                UserPlayState(
                    user_id=user_id,
                    media_item_id=item_id,
                    position_ticks=12_340_000_000,
                    last_media_source_id=f1080.id,
                )
            )
            await session.commit()

        # Scan 2: 1080p file disappears -> soft-marked unavailable, progress preserved
        state["include_1080p"] = False
        r2 = await scanner.scan_mount(mount_id)
        assert r2.status == "succeeded"
        assert r2.unavailable_files == 1

        async with session_factory() as session:
            f1080 = await session.scalar(
                select(MediaFile).where(MediaFile.external_file_id == "f-dune-1080p")
            )
            item = await session.get(MediaItem, item_id)
            ps = await session.scalar(
                select(UserPlayState).where(UserPlayState.media_item_id == item_id)
            )
            assert f1080 is not None and f1080.is_available is False
            assert item is not None and item.is_available is True  # 4K still available
            assert ps is not None and ps.position_ticks == 12_340_000_000

        # Scan 3: 1080p file returns -> restored available, unchanged 4K skipped, progress preserved
        state["include_1080p"] = True
        r3 = await scanner.scan_mount(mount_id)
        assert r3.status == "succeeded"
        assert r3.updated_files == 1

        async with session_factory() as session:
            f1080 = await session.scalar(
                select(MediaFile).where(MediaFile.external_file_id == "f-dune-1080p")
            )
            ps = await session.scalar(
                select(UserPlayState).where(UserPlayState.media_item_id == item_id)
            )
            assert f1080 is not None and f1080.is_available is True
            assert ps is not None and ps.position_ticks == 12_340_000_000
    finally:
        await engine.dispose()
