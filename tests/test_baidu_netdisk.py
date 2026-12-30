"""Baidu Netdisk tests: 0003 migration, Device OAuth, provider, proxy/302 playback, scheduler."""

from __future__ import annotations

import asyncio
import base64
import logging
from datetime import timedelta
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
from cloudemby.core.text import sha256_hex
from cloudemby.db.base import utcnow
from cloudemby.db.models import (
    DriveAccount,
    DriveDirectory,
    Library,
    LibraryMount,
    MediaFile,
    MediaItem,
    MediaSubtitle,
    ScanTask,
    UserPlayState,
)
from cloudemby.db.session import create_async_engine_from_url
from cloudemby.providers.baidu import (
    BAIDU_OAUTH_BASE,
    BAIDU_PAN_BASE,
    BAIDU_PAN_USER_AGENT,
    BaiduNetdiskProvider,
)
from cloudemby.providers.base import DriveDirRef, DriveError, DriveFileRef
from cloudemby.providers.factory import create_managed_provider, remove_drive_runtime_state
from cloudemby.scanner.scheduler import ScanScheduler
from cloudemby.scanner.service import ScannerService

PROJECT_ROOT = Path(__file__).resolve().parents[1]


# ── 1. Alembic 0001 -> 0002 -> 0003 Migration with Multi-Table Data & FK Check ─


async def test_alembic_0001_to_0003_sqlite_migration_preserves_data_and_fk_integrity(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "upgrade_0003.db"
    db_url = f"sqlite+aiosqlite:///{db_path}"
    engine = create_async_engine_from_url(db_url)
    try:
        # Upgrade to 0001 using engine.connect() so Alembic owns its transaction
        async with engine.connect() as conn:

            def _upgrade_0001(sync_conn: object) -> None:
                cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
                cfg.attributes["connection"] = sync_conn
                command.upgrade(cfg, "0001_initial_schema")

            await conn.run_sync(_upgrade_0001)

        # Seed complete relational tree under 0001 with PRAGMA foreign_keys=ON
        async with engine.begin() as conn:
            fk = await conn.scalar(text("PRAGMA foreign_keys"))
            assert fk == 1
            now_s = "2026-12-29 10:00:00"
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
                    "VALUES ('d1', 'OpenList', 'openlist', 'https://ol.example.com', "
                    "'enc', 2.0, 1, :ts, :ts)"
                ),
                {"ts": now_s},
            )
            await conn.execute(
                text(
                    "INSERT INTO libraries (id, name, collection_type, sort_order, "
                    "created_at, updated_at) "
                    "VALUES ('l1', 'Movies', 'movies', 0, :ts, :ts)"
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
                    "INSERT INTO media_subtitles (id, media_file_id, drive_account_id, "
                    "external_file_id, external_file_id_hash, file_name, codec, language, "
                    "display_title, is_default, is_forced, created_at) "
                    "VALUES ('s1', 'f1', 'd1', '/Movies/Dune.srt', 'sh1', 'Dune.srt', "
                    "'srt', 'chi', '中文', 1, 0, :ts)"
                ),
                {"ts": now_s},
            )
            await conn.execute(
                text(
                    "INSERT INTO user_play_states (id, user_id, media_item_id, position_ticks, "
                    "played, play_count, is_favorite, last_media_source_id, updated_at) "
                    "VALUES ('ps1', 'u1', 'i1', 500000000, 0, 0, 1, 'f1', :ts)"
                ),
                {"ts": now_s},
            )
            await conn.execute(
                text(
                    "INSERT INTO drive_directories (id, drive_account_id, library_mount_id, "
                    "external_dir_id, external_dir_id_hash, dir_path, last_scanned_at) "
                    "VALUES ('dd1', 'd1', 'm1', '/Movies', 'dh1', '/Movies', :ts)"
                ),
                {"ts": now_s},
            )
            await conn.execute(
                text(
                    "INSERT INTO scan_tasks (id, library_mount_id, status, scanned_dirs, "
                    "added_files, updated_files, unavailable_files, started_at) "
                    "VALUES ('st1', 'm1', 'succeeded', 1, 1, 0, 0, :ts)"
                ),
                {"ts": now_s},
            )

        # Upgrade 0001 -> 0002 -> 0003 via engine.connect()
        async with engine.connect() as conn:

            def _upgrade_head(sync_conn: object) -> None:
                cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
                cfg.attributes["connection"] = sync_conn
                command.upgrade(cfg, "head")

            await conn.run_sync(_upgrade_head)

            fk_after = await conn.scalar(text("PRAGMA foreign_keys"))
            assert fk_after == 1
            violations = (await conn.execute(text("PRAGMA foreign_key_check"))).fetchall()
            assert violations == []

        # Verify 100% row preservation and inserting baidu_netdisk
        session_factory = async_sessionmaker(
            bind=engine, class_=AsyncSession, expire_on_commit=False
        )
        async with session_factory() as session:
            d1 = await session.get(DriveAccount, "d1")
            m1 = await session.get(LibraryMount, "m1")
            i1 = await session.get(MediaItem, "i1")
            f1 = await session.get(MediaFile, "f1")
            s1 = await session.get(MediaSubtitle, "s1")
            ps1 = await session.get(UserPlayState, "ps1")
            dd1 = await session.get(DriveDirectory, "dd1")
            st1 = await session.get(ScanTask, "st1")
            assert d1 is not None
            assert m1 is not None and m1.drive_account_id == "d1"
            assert i1 is not None
            assert f1 is not None and f1.drive_account_id == "d1"
            assert s1 is not None and s1.drive_account_id == "d1"
            assert ps1 is not None and ps1.position_ticks == 500_000_000
            assert dd1 is not None and dd1.drive_account_id == "d1"
            assert st1 is not None and st1.library_mount_id == "m1"

            baidu_acc = DriveAccount(
                id="d_baidu",
                name="我的百度网盘",
                provider_type="baidu_netdisk",
                base_url=BAIDU_PAN_BASE,
                encrypted_credentials="enc_baidu",
                rate_limit_qps=2.0,
                is_enabled=True,
            )
            session.add(baidu_acc)
            await session.commit()

            loaded_baidu = await session.get(DriveAccount, "d_baidu")
            assert loaded_baidu is not None
            assert loaded_baidu.provider_type == "baidu_netdisk"
    finally:
        await engine.dispose()


# ── 2. Baidu Device-Code OAuth Flow, Concurrency, Cancel, Reauth & Limits ────


@respx.mock
async def test_baidu_device_oauth_lifecycle_slowdown_cancel_limits_and_reauth(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    token_calls: list[dict[str, str]] = []
    poll_responses: list[Any] = [
        httpx.Response(
            400,
            json={"error": "authorization_pending", "error_description": "waiting"},
        ),
        httpx.Response(
            400,
            json={"error": "slow_down", "error_description": "polling too fast"},
        ),
        httpx.Response(
            200,
            json={
                "access_token": "baidu_acc_tok_initial_001",
                "refresh_token": "baidu_ref_tok_initial_001",
                "expires_in": 2592000,
            },
        ),
    ]

    respx.get(f"{BAIDU_OAUTH_BASE}/oauth/2.0/device/code").mock(
        return_value=httpx.Response(
            200,
            json={
                "device_code": "dev_code_secret_xyz",
                "user_code": "ABCD-1234",
                "verification_url": "https://openapi.baidu.com/device",
                "qrcode_url": "https://openapi.baidu.com/device?code=ABCD-1234",
                "expires_in": 300,
                "interval": 2,
            },
        )
    )

    def _token_handler(request: httpx.Request) -> httpx.Response:
        token_calls.append(dict(request.url.params))
        return poll_responses.pop(0)

    respx.get(f"{BAIDU_OAUTH_BASE}/oauth/2.0/token").mock(side_effect=_token_handler)

    start_resp = await async_client.post(
        "/api/admin/drives/baidu/auth/start",
        headers=admin_headers,
        json={
            "name": "我的百度主盘",
            "app_key": "baidu_app_key_001",
            "secret_key": "baidu_secret_key_secret_001",
            "rate_limit_qps": 2.0,
            "stream_mode": "proxy",
        },
    )
    assert start_resp.status_code == 200, start_resp.text
    start_data = start_resp.json()
    assert start_data["mode"] == "create"
    assert start_data["user_code"] == "ABCD-1234"
    assert start_data["verification_url"] == "https://openapi.baidu.com/device"
    assert start_data["poll_interval_ms"] == 3000  # max(3000, 2 * 1000)
    assert start_data["qr_image_data_url"].startswith("data:image/png;base64,")
    png_bytes = base64.b64decode(start_data["qr_image_data_url"].split(",", 1)[1])
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    # Never leak device_code or secret_key
    assert "dev_code_secret_xyz" not in start_resp.text
    assert "baidu_secret_key_secret_001" not in start_resp.text

    sid = start_data["session_id"]

    # Poll 1: authorization_pending -> waiting
    p1 = await async_client.get(
        f"/api/admin/drives/baidu/auth/sessions/{sid}/status",
        headers=admin_headers,
    )
    assert p1.status_code == 200
    assert p1.json()["status"] == "waiting"

    # Poll 2: slow_down -> waiting with poll_interval_ms += 5000 (8000)
    p2 = await async_client.get(
        f"/api/admin/drives/baidu/auth/sessions/{sid}/status",
        headers=admin_headers,
    )
    assert p2.status_code == 200
    assert p2.json()["status"] == "waiting"
    assert p2.json()["poll_interval_ms"] == 8000

    # Poll 3: authorized -> persisted encrypted in DB and secrets wiped from session
    p3 = await async_client.get(
        f"/api/admin/drives/baidu/auth/sessions/{sid}/status",
        headers=admin_headers,
    )
    assert p3.status_code == 200, p3.text
    p3_data = p3.json()
    assert p3_data["status"] == "authorized"
    drive_item = p3_data["drive"]
    assert drive_item is not None
    assert drive_item["provider_type"] == "baidu_netdisk"
    assert drive_item["auth_mode"] == "baidu_device_oauth"
    assert drive_item["auth_status"] == "authorized"
    assert drive_item["stream_mode"] == "proxy"
    assert "baidu_acc_tok_initial_001" not in p3.text
    assert "baidu_ref_tok_initial_001" not in p3.text
    assert "baidu_secret_key_secret_001" not in p3.text
    drive_id = drive_item["id"]

    # Verify DB encrypted credentials
    cipher: CredentialCipher = app.state.cipher
    async with app.state.session_factory() as session:
        acc = await session.get(DriveAccount, drive_id)
        assert acc is not None
        assert acc.base_url == BAIDU_PAN_BASE
        decrypted = cipher.decrypt_json(acc.encrypted_credentials)
        assert decrypted["auth_mode"] == "baidu_device_oauth"
        assert decrypted["client_id"] == "baidu_app_key_001"
        assert decrypted["client_secret"] == "baidu_secret_key_secret_001"
        assert decrypted["access_token"] == "baidu_acc_tok_initial_001"
        assert decrypted["refresh_token"] == "baidu_ref_tok_initial_001"
        assert decrypted["stream_mode"] == "proxy"

    # Reauth mode with blank app_key / secret_key reuses stored encrypted keys
    poll_responses.clear()
    poll_responses.append(
        httpx.Response(
            200,
            json={
                "access_token": "baidu_acc_tok_renewed_002",
                "refresh_token": "baidu_ref_tok_renewed_002",
                "expires_in": 2592000,
            },
        )
    )
    reauth_start = await async_client.post(
        "/api/admin/drives/baidu/auth/start",
        headers=admin_headers,
        json={"drive_id": drive_id},
    )
    assert reauth_start.status_code == 200, reauth_start.text
    assert reauth_start.json()["mode"] == "reauth"
    reauth_sid = reauth_start.json()["session_id"]

    reauth_poll = await async_client.get(
        f"/api/admin/drives/baidu/auth/sessions/{reauth_sid}/status",
        headers=admin_headers,
    )
    assert reauth_poll.status_code == 200
    assert reauth_poll.json()["status"] == "authorized"
    assert token_calls[-1]["client_id"] == "baidu_app_key_001"
    assert token_calls[-1]["client_secret"] == "baidu_secret_key_secret_001"

    # Verify declined and expired flows
    for err_code, expected_status in [
        ("authorization_declined", "canceled"),
        ("expired_token", "expired"),
    ]:
        poll_responses.clear()
        poll_responses.append(httpx.Response(400, json={"error": err_code}))
        s_resp = await async_client.post(
            "/api/admin/drives/baidu/auth/start",
            headers=admin_headers,
            json={
                "name": f"Test-{err_code}",
                "app_key": "baidu_app_key_001",
                "secret_key": "baidu_secret_key_secret_001",
            },
        )
        assert s_resp.status_code == 200
        st_resp = await async_client.get(
            f"/api/admin/drives/baidu/auth/sessions/{s_resp.json()['session_id']}/status",
            headers=admin_headers,
        )
        assert st_resp.status_code == 200
        assert st_resp.json()["status"] == expected_status

    # Concurrent cancel during in-flight poll_status must NOT persist DriveAccount
    poll_started = asyncio.Event()
    allow_poll_finish = asyncio.Event()

    async def _slow_token_handler(request: httpx.Request) -> httpx.Response:
        poll_started.set()
        await allow_poll_finish.wait()
        return httpx.Response(
            200,
            json={
                "access_token": "should_never_persist",
                "refresh_token": "should_never_persist_ref",
                "expires_in": 2592000,
            },
        )

    respx.get(f"{BAIDU_OAUTH_BASE}/oauth/2.0/token").mock(side_effect=_slow_token_handler)
    cancel_start = await async_client.post(
        "/api/admin/drives/baidu/auth/start",
        headers=admin_headers,
        json={
            "name": "CanceledBaiduDrive",
            "app_key": "baidu_app_key_001",
            "secret_key": "baidu_secret_key_secret_001",
        },
    )
    assert cancel_start.status_code == 200
    cancel_sid = cancel_start.json()["session_id"]

    poll_task = asyncio.create_task(
        async_client.get(
            f"/api/admin/drives/baidu/auth/sessions/{cancel_sid}/status",
            headers=admin_headers,
        )
    )
    await poll_started.wait()
    del_resp = await async_client.delete(
        f"/api/admin/drives/baidu/auth/sessions/{cancel_sid}",
        headers=admin_headers,
    )
    assert del_resp.status_code == 200
    allow_poll_finish.set()
    poll_res = await poll_task
    assert poll_res.status_code == 200
    assert poll_res.json()["status"] == "canceled"

    async with app.state.session_factory() as session:
        should_not_exist = await session.scalar(
            select(DriveAccount).where(DriveAccount.name == "CanceledBaiduDrive")
        )
        assert should_not_exist is None

    # 8 concurrent start_auth requests capped at 5 sessions (3 get 429)
    respx.get(f"{BAIDU_OAUTH_BASE}/oauth/2.0/device/code").mock(
        return_value=httpx.Response(
            200,
            json={
                "device_code": "dev_code_conc",
                "user_code": "CONC-0001",
                "verification_url": "https://openapi.baidu.com/device",
                "qrcode_url": "https://openapi.baidu.com/device?code=CONC-0001",
                "expires_in": 300,
                "interval": 3,
            },
        )
    )
    conc_resps = await asyncio.gather(
        *[
            async_client.post(
                "/api/admin/drives/baidu/auth/start",
                headers=admin_headers,
                json={
                    "name": f"Conc-{i}",
                    "app_key": "baidu_app_key_001",
                    "secret_key": "baidu_secret_key_secret_001",
                },
            )
            for i in range(8)
        ]
    )
    codes = sorted(r.status_code for r in conc_resps)
    assert codes == [200, 200, 200, 200, 200, 429, 429, 429]


# ── 3. Admin Direct CRUD, Provider Listing, Singleflight Refresh & Backoff ─────


@respx.mock
async def test_baidu_admin_crud_uinfo_pagination_safety_and_singleflight_refresh(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)

    # Create direct baidu_token drive
    create_resp = await async_client.post(
        "/api/admin/drives",
        headers=admin_headers,
        json={
            "name": "百度直连盘",
            "provider_type": "baidu_netdisk",
            "auth_mode": "baidu_token",
            "access_token": "baidu_direct_secret_access_001",
            "refresh_token": "baidu_direct_secret_refresh_001",
            "app_key": "baidu_ak_001",
            "secret_key": "baidu_sk_secret_001",
            "stream_mode": "proxy",
            "rate_limit_qps": 3.0,
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    created = create_resp.json()
    drive_id = created["id"]
    assert created["provider_type"] == "baidu_netdisk"
    assert created["auth_mode"] == "baidu_token"
    assert created["stream_mode"] == "proxy"
    assert "baidu_direct_secret_access_001" not in create_resp.text
    assert "baidu_direct_secret_refresh_001" not in create_resp.text
    assert "baidu_sk_secret_001" not in create_resp.text

    # Dashboard includes stream_mode and masked app_id
    dash_resp = await async_client.get("/api/admin/dashboard", headers=admin_headers)
    assert dash_resp.status_code == 200
    baidu_dash = next(d for d in dash_resp.json()["drives"] if d["id"] == drive_id)
    assert baidu_dash["stream_mode"] == "proxy"
    assert baidu_dash["auth_status"] == "authorized"
    assert baidu_dash["app_id_mask"] is not None

    # Disallow changing provider_type
    bad_update = await async_client.put(
        f"/api/admin/drives/{drive_id}",
        headers=admin_headers,
        json={"provider_type": "openlist"},
    )
    assert bad_update.status_code == 400

    # Update stream_mode leaving tokens blank preserves existing ciphertext
    upd_resp = await async_client.put(
        f"/api/admin/drives/{drive_id}",
        headers=admin_headers,
        json={"name": "百度主盘-已改名", "stream_mode": "redirect", "rate_limit_qps": 4.0},
    )
    assert upd_resp.status_code == 200, upd_resp.text
    assert upd_resp.json()["name"] == "百度主盘-已改名"
    assert upd_resp.json()["stream_mode"] == "redirect"
    assert upd_resp.json()["rate_limit_qps"] == 4.0

    cipher: CredentialCipher = app.state.cipher
    async with app.state.session_factory() as session:
        acc = await session.get(DriveAccount, drive_id)
        assert acc is not None
        creds = cipher.decrypt_json(acc.encrypted_credentials)
        assert creds["access_token"] == "baidu_direct_secret_access_001"
        assert creds["refresh_token"] == "baidu_direct_secret_refresh_001"
        assert creds["stream_mode"] == "redirect"

    # Test connection (uinfo)
    respx.get(f"{BAIDU_PAN_BASE}/rest/2.0/xpan/nas").mock(
        return_value=httpx.Response(
            200,
            json={"errno": 0, "baidu_name": "CloudEmbyTester", "vip_type": 2},
        )
    )
    test_resp = await async_client.post(
        f"/api/admin/drives/{drive_id}/test",
        headers=admin_headers,
    )
    assert test_resp.status_code == 200
    assert test_resp.json()["ok"] is True
    assert "SVIP" in test_resp.json()["message"]

    # List directory: 200 items page 1 + 2 items page 2 + unsafe entry filtering + 64-bit fs_id
    page1_items = [
        {
            "fs_id": 9007199254740993000 + i,
            "server_filename": f"Movie_{i:03d}.mkv",
            "isdir": 0,
            "size": 1024 * (i + 1),
            "server_mtime": 1735400000 + i,
        }
        for i in range(200)
    ]
    page2_items = [
        {
            "fs_id": 9007199254740999001,
            "server_filename": "ValidSubDir",
            "isdir": 1,
            "size": 0,
            "server_mtime": 1735400500,
        },
        {
            "fs_id": 9007199254740999002,
            "server_filename": "../escape.mkv",
            "isdir": 0,
            "size": 100,
            "server_mtime": 1735400501,
        },
        {
            "fs_id": 9007199254740999003,
            "server_filename": "bad\\slash.mkv",
            "isdir": 0,
            "size": 100,
            "server_mtime": 1735400502,
        },
        {
            "fs_id": 9007199254740999004,
            "server_filename": "Final.mkv",
            "isdir": 0,
            "size": 4096,
            "server_mtime": 1735400503,
        },
    ]

    list_calls: list[int] = []

    def _list_handler(request: httpx.Request) -> httpx.Response:
        start = int(request.url.params["start"])
        list_calls.append(start)
        if start == 0:
            return httpx.Response(200, json={"errno": 0, "list": page1_items})
        if start == 200:
            return httpx.Response(200, json={"errno": 0, "list": page2_items})
        return httpx.Response(200, json={"errno": 0, "list": []})

    respx.get(f"{BAIDU_PAN_BASE}/rest/2.0/xpan/file").mock(side_effect=_list_handler)

    prov = await create_managed_provider(app.state.session_factory, cipher, drive_id)
    try:
        entries = await prov.list_directory(DriveDirRef(external_id="/Movies", path="/Movies"))
    finally:
        await prov.aclose()

    assert list_calls == [0, 200]
    assert len(entries) == 202  # 200 + ValidSubDir + Final.mkv (2 unsafe skipped)
    assert entries[0].pick_code == str(9007199254740993000)
    assert entries[0].external_id == "/Movies/Movie_000.mkv"
    assert entries[200].is_dir is True
    assert entries[201].name == "Final.mkv"
    assert entries[201].pick_code == "9007199254740999004"

    # Empty directory stops after 1 call
    list_calls.clear()
    respx.get(f"{BAIDU_PAN_BASE}/rest/2.0/xpan/file").mock(
        return_value=httpx.Response(200, json={"errno": 0, "list": []})
    )
    prov_empty = await create_managed_provider(app.state.session_factory, cipher, drive_id)
    try:
        empty_entries = await prov_empty.list_directory(
            DriveDirRef(external_id="/Empty", path="/Empty")
        )
    finally:
        await prov_empty.aclose()
    assert empty_entries == []

    # errno=31034 backoff retry succeeds on 3rd attempt
    attempt_counter = 0

    def _rate_limit_then_ok(request: httpx.Request) -> httpx.Response:
        nonlocal attempt_counter
        attempt_counter += 1
        if attempt_counter < 3:
            return httpx.Response(200, json={"errno": 31034, "errmsg": "hit frequency limit"})
        return httpx.Response(200, json={"errno": 0, "baidu_name": "RetryUser"})

    respx.get(f"{BAIDU_PAN_BASE}/rest/2.0/xpan/nas").mock(side_effect=_rate_limit_then_ok)
    prov_retry = await create_managed_provider(app.state.session_factory, cipher, drive_id)
    try:
        check = await prov_retry.test_connection()
    finally:
        await prov_retry.aclose()
    assert check.ok is True
    assert attempt_counter == 3

    # Dual-instance concurrent errno=111 Singleflight rolling refresh + CancelledError safety
    refresh_started = asyncio.Event()
    allow_refresh_finish = asyncio.Event()
    refresh_http_count = 0

    async def _refresh_handler(request: httpx.Request) -> httpx.Response:
        nonlocal refresh_http_count
        refresh_http_count += 1
        refresh_started.set()
        await allow_refresh_finish.wait()
        return httpx.Response(
            200,
            json={
                "access_token": "baidu_rolled_access_002",
                "refresh_token": "baidu_rolled_refresh_002",
                "expires_in": 2592000,
            },
        )

    def _uinfo_token_gate(request: httpx.Request) -> httpx.Response:
        tok = request.url.params.get("access_token")
        if tok == "baidu_direct_secret_access_001":
            return httpx.Response(200, json={"errno": 111, "errmsg": "access token expired"})
        if tok == "baidu_rolled_access_002":
            return httpx.Response(200, json={"errno": 0, "baidu_name": "RolledUser"})
        return httpx.Response(200, json={"errno": -6, "errmsg": "unexpected token"})

    respx.get(f"{BAIDU_OAUTH_BASE}/oauth/2.0/token").mock(side_effect=_refresh_handler)
    respx.get(f"{BAIDU_PAN_BASE}/rest/2.0/xpan/nas").mock(side_effect=_uinfo_token_gate)

    p_a = await create_managed_provider(app.state.session_factory, cipher, drive_id)
    p_b = await create_managed_provider(app.state.session_factory, cipher, drive_id)
    try:
        t_a = asyncio.create_task(p_a.test_connection())
        t_b = asyncio.create_task(p_b.test_connection())
        await refresh_started.wait()
        # Cancel caller A mid-refresh; shielded task must still persist for B!
        t_a.cancel()
        allow_refresh_finish.set()
        res_a, res_b = await asyncio.gather(t_a, t_b, return_exceptions=True)
        assert isinstance(res_a, asyncio.CancelledError)
        assert not isinstance(res_b, BaseException)
        assert res_b.ok is True
        assert refresh_http_count == 1
    finally:
        await p_a.aclose()
        await p_b.aclose()

    # Proactive refresh when expires_at < 86400s (1 day)
    async with app.state.session_factory() as session:
        acc = await session.get(DriveAccount, drive_id)
        assert acc is not None
        cur_creds = cipher.decrypt_json(acc.encrypted_credentials)
        assert cur_creds["access_token"] == "baidu_rolled_access_002"
        assert cur_creds["refresh_token"] == "baidu_rolled_refresh_002"
        cur_creds["expires_at"] = (utcnow() + timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
        acc.encrypted_credentials = cipher.encrypt_json(cur_creds)
        await session.commit()

    remove_drive_runtime_state(drive_id)
    respx.get(f"{BAIDU_OAUTH_BASE}/oauth/2.0/token").mock(
        return_value=httpx.Response(
            200,
            json={
                "access_token": "baidu_proactive_access_003",
                "refresh_token": "baidu_proactive_refresh_003",
                "expires_in": 2592000,
            },
        )
    )
    respx.get(f"{BAIDU_PAN_BASE}/rest/2.0/xpan/nas").mock(
        return_value=httpx.Response(200, json={"errno": 0, "baidu_name": "ProactiveOk"})
    )
    p_proactive = await create_managed_provider(app.state.session_factory, cipher, drive_id)
    try:
        pro_res = await p_proactive.test_connection()
        assert pro_res.ok is True
    finally:
        await p_proactive.aclose()

    async with app.state.session_factory() as session:
        acc = await session.get(DriveAccount, drive_id)
        assert acc is not None
        after_pro = cipher.decrypt_json(acc.encrypted_credentials)
        assert after_pro["access_token"] == "baidu_proactive_access_003"
        assert after_pro["refresh_token"] == "baidu_proactive_refresh_003"

    # Stale instance failure must NOT overwrite newer credentials in DB
    stale_provider = BaiduNetdiskProvider(
        drive_account_id=drive_id,
        client_id="baidu_ak_001",
        client_secret="baidu_sk_secret_001",
        access_token="stale_old_access_000",
        refresh_token="stale_old_refresh_000",
        load_credentials=lambda: _load_creds(app.state.session_factory, cipher, drive_id),
        on_credentials_updated=lambda u: _save_creds(
            app.state.session_factory, cipher, drive_id, u
        ),
    )
    try:
        await stale_provider._mark_reauth_required(
            failed_access_token="stale_old_access_000",
            failed_refresh_token="stale_old_refresh_000",
        )
    finally:
        await stale_provider.aclose()

    async with app.state.session_factory() as session:
        acc = await session.get(DriveAccount, drive_id)
        assert acc is not None
        intact = cipher.decrypt_json(acc.encrypted_credentials)
        assert intact["auth_status"] == "authorized"
        assert intact["access_token"] == "baidu_proactive_access_003"

    # Verify zero secret leakage in logs
    log_text = caplog.text
    for secret_str in (
        "baidu_direct_secret_access_001",
        "baidu_direct_secret_refresh_001",
        "baidu_sk_secret_001",
        "baidu_rolled_access_002",
        "baidu_proactive_access_003",
    ):
        assert secret_str not in log_text


async def _load_creds(
    session_factory: async_sessionmaker[AsyncSession],
    cipher: CredentialCipher,
    drive_id: str,
) -> dict[str, Any] | None:
    async with session_factory() as session:
        acc = await session.get(DriveAccount, drive_id)
        if acc is None or not acc.encrypted_credentials:
            return None
        return cipher.decrypt_json(acc.encrypted_credentials)


async def _save_creds(
    session_factory: async_sessionmaker[AsyncSession],
    cipher: CredentialCipher,
    drive_id: str,
    updated: dict[str, Any],
) -> None:
    async with session_factory() as session:
        acc = await session.get(DriveAccount, drive_id)
        if acc is not None:
            acc.encrypted_credentials = cipher.encrypt_json(updated)
            await session.commit()


# ── 4. dlink Pre-resolution, Proxy Stream Range/HEAD, Redirect Mode & Subtitles


@respx.mock
async def test_baidu_dlink_proxy_stream_redirect_mode_and_subtitle_download(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    emby_session: EmbySession,
) -> None:
    cipher: CredentialCipher = app.state.cipher
    # Seed Baidu drive (default proxy mode), library, movie MediaItem, MediaFile, MediaSubtitle
    async with app.state.session_factory() as session:
        drive = DriveAccount(
            id="baidu_play_drv",
            name="百度播放测试盘",
            provider_type="baidu_netdisk",
            base_url=BAIDU_PAN_BASE,
            encrypted_credentials=cipher.encrypt_json(
                {
                    "auth_mode": "baidu_token",
                    "client_id": "ak_play",
                    "client_secret": "sk_play",
                    "access_token": "baidu_play_tok_xyz",
                    "refresh_token": "",
                    "auth_status": "authorized",
                    "stream_mode": "proxy",
                }
            ),
            rate_limit_qps=5.0,
            is_enabled=True,
        )
        lib = Library(
            id="baidu_lib_1",
            name="百度电影库",
            collection_type="movies",
            sort_order=10,
        )
        mount = LibraryMount(
            id="baidu_mnt_1",
            library_id=lib.id,
            drive_account_id=drive.id,
            root_external_id="/Movies",
            root_path="/Movies",
        )
        item = MediaItem(
            id="baidumediamovie00000000000000001",
            library_id=lib.id,
            item_type="Movie",
            match_key="tmdb:12345",
            match_source="tmdb",
            title="Baidu Test Movie",
            sort_title="baidu test movie",
            year=2025,
            runtime_ticks=36_000_000_000,
            runtime_source="tmdb",
            is_available=True,
        )
        mf = MediaFile(
            id="baidumediamfile00000000000000001",
            media_item_id=item.id,
            drive_account_id=drive.id,
            library_mount_id=mount.id,
            drive_type="baidu_netdisk",
            external_file_id="/Movies/BaiduTest.mkv",
            external_file_id_hash=sha256_hex("/Movies/BaiduTest.mkv"),
            pick_code="9876543210123456",
            file_name="BaiduTest.mkv",
            file_path="/Movies/BaiduTest.mkv",
            parent_dir_path="/Movies",
            file_size=64,
            container="mkv",
            resolution="1080p",
            video_codec="h264",
            audio_codec="aac",
            is_available=True,
        )
        sub = MediaSubtitle(
            id="baidumediasub0000000000000000001",
            media_file_id=mf.id,
            drive_account_id=drive.id,
            external_file_id="/Movies/BaiduTest.srt",
            external_file_id_hash=sha256_hex("/Movies/BaiduTest.srt"),
            pick_code="9876543210999999",
            file_name="BaiduTest.srt",
            codec="srt",
            language="chi",
            display_title="简体中文 (SRT)",
            is_default=True,
            is_forced=False,
        )
        session.add_all([drive, lib, mount, item, mf, sub])
        await session.commit()

    # PlaybackInfo in proxy mode: direct play enabled, transcoding disabled, empty RequiredHeaders
    pb_info = await async_client.get(
        f"/emby/Items/{item.id}/PlaybackInfo",
        headers=emby_session.headers,
    )
    assert pb_info.status_code == 200
    ms = pb_info.json()["MediaSources"][0]
    assert ms["SupportsDirectPlay"] is True
    assert ms["SupportsDirectStream"] is True
    assert ms["SupportsTranscoding"] is False
    assert ms["RequiredHttpHeaders"] == {}

    # Mock Baidu filemetas, dlink pre-resolution, and CDN Range/full GET
    dlink_methods: list[str] = []
    dlink_headers: list[dict[str, str]] = []
    cdn_methods: list[str] = []
    cdn_headers: list[dict[str, str]] = []
    filemetas_uas: list[str] = []

    video_payload = b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz!?"
    assert len(video_payload) == 64

    def _filemetas_handler(request: httpx.Request) -> httpx.Response:
        filemetas_uas.append(request.headers.get("user-agent", ""))
        fsids = request.url.params.get("fsids", "")
        if "9876543210999999" in fsids:
            return httpx.Response(
                200,
                json={
                    "errno": 0,
                    "list": [
                        {
                            "fs_id": 9876543210999999,
                            "dlink": "https://d.pcs.baidu.com/file/sub123?fid=987",
                        }
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "errno": 0,
                "list": [
                    {
                        "fs_id": 9876543210123456,
                        "dlink": "https://d.pcs.baidu.com/file/vid123?fid=123",
                    }
                ],
            },
        )

    def _dlink_handler(request: httpx.Request) -> httpx.Response:
        dlink_methods.append(request.method)
        dlink_headers.append(
            {
                "ua": request.headers.get("user-agent", ""),
                "range": request.headers.get("range", ""),
            }
        )
        assert request.url.params.get("access_token") == "baidu_play_tok_xyz"
        if "sub123" in str(request.url):
            return httpx.Response(
                302,
                headers={
                    "Location": "https://yqall01.baidupcs.com/file/sub_cdn.srt?fin=BaiduTest.srt"
                },
            )
        return httpx.Response(
            302,
            headers={"Location": "https://yqall01.baidupcs.com/file/vid_cdn.mkv?fin=BaiduTest.mkv"},
        )

    def _cdn_video_handler(request: httpx.Request) -> httpx.Response:
        cdn_methods.append(request.method)
        cdn_headers.append(
            {
                "ua": request.headers.get("user-agent", ""),
                "range": request.headers.get("range", ""),
            }
        )
        rng = request.headers.get("range", "")
        if rng == "bytes=0-15":
            part = video_payload[0:16]
            return httpx.Response(
                206,
                content=part,
                headers={
                    "Content-Type": "video/x-matroska",
                    "Content-Range": f"bytes 0-15/{len(video_payload)}",
                    "Content-Length": str(len(part)),
                    "Accept-Ranges": "bytes",
                },
            )
        if rng == "bytes=0-0":
            part = video_payload[0:1]
            return httpx.Response(
                206,
                content=part,
                headers={
                    "Content-Type": "video/x-matroska",
                    "Content-Range": f"bytes 0-0/{len(video_payload)}",
                    "Content-Length": "1",
                    "Accept-Ranges": "bytes",
                },
            )
        return httpx.Response(
            200,
            content=video_payload,
            headers={
                "Content-Type": "video/x-matroska",
                "Content-Length": str(len(video_payload)),
                "Accept-Ranges": "bytes",
            },
        )

    respx.get(f"{BAIDU_PAN_BASE}/rest/2.0/xpan/multimedia").mock(side_effect=_filemetas_handler)
    respx.get("https://d.pcs.baidu.com/file/vid123").mock(side_effect=_dlink_handler)
    respx.get("https://d.pcs.baidu.com/file/sub123").mock(side_effect=_dlink_handler)
    respx.get("https://yqall01.baidupcs.com/file/vid_cdn.mkv").mock(
        side_effect=_cdn_video_handler
    )

    # 4a. Proxy mode GET with Range: bytes=0-15 -> 206 Partial Content
    stream_resp = await async_client.get(
        f"/emby/Videos/{item.id}/stream.mkv",
        headers={**emby_session.headers, "User-Agent": "Infuse-Direct/8.0", "Range": "bytes=0-15"},
    )
    assert stream_resp.status_code == 206, stream_resp.text
    assert stream_resp.content == video_payload[0:16]
    assert stream_resp.headers["content-range"] == f"bytes 0-15/{len(video_payload)}"
    assert stream_resp.headers["content-length"] == "16"
    assert stream_resp.headers["accept-ranges"] == "bytes"
    assert stream_resp.headers["cache-control"] == "no-store"

    # Assert filemetas & dlink pre-resolution used pan.baidu.com & GET Range: bytes=0-0 (never HEAD)
    assert filemetas_uas == [BAIDU_PAN_USER_AGENT]
    assert dlink_methods == ["GET"]
    assert dlink_headers == [{"ua": BAIDU_PAN_USER_AGENT, "range": "bytes=0-0"}]
    # Assert CDN request received forced pan.baidu.com UA & forwarded Range
    assert cdn_methods == ["GET"]
    assert cdn_headers[0] == {"ua": BAIDU_PAN_USER_AGENT, "range": "bytes=0-15"}

    # Verify cached URL does NOT contain access_token
    resolved = await app.state.playback_service.resolve_direct_url(
        item_id=item.id,
        user_id=emby_session.user_id,
        user_agent="Infuse-Direct/8.0",
    )
    assert resolved.cache_hit is True
    assert resolved.proxy_stream is True
    assert "access_token" not in resolved.url
    assert resolved.url.startswith("https://yqall01.baidupcs.com/")

    # 4b. Proxy mode HEAD (without Range and with Range) -> upstream uses GET, never HEAD!
    head_full = await async_client.head(
        f"/emby/Videos/{item.id}/stream.mkv",
        headers={**emby_session.headers, "User-Agent": "Infuse-Direct/8.0"},
    )
    assert head_full.status_code == 200
    assert head_full.headers["content-length"] == str(len(video_payload))
    assert head_full.headers["accept-ranges"] == "bytes"
    assert head_full.content == b""

    head_range = await async_client.head(
        f"/emby/Videos/{item.id}/stream.mkv",
        headers={**emby_session.headers, "User-Agent": "Infuse-Direct/8.0", "Range": "bytes=0-15"},
    )
    assert head_range.status_code == 206
    assert head_range.headers["content-length"] == "16"
    assert head_range.headers["content-range"] == f"bytes 0-15/{len(video_payload)}"
    assert head_range.content == b""
    assert all(m == "GET" for m in cdn_methods)

    # 4c. Switch drive to redirect mode -> returns 302 Found pointing to baidupcs.com
    upd_redirect = await async_client.put(
        f"/api/admin/drives/{drive.id}",
        headers=admin_headers,
        json={"stream_mode": "redirect"},
    )
    assert upd_redirect.status_code == 200

    pb_info_redir = await async_client.get(
        f"/emby/Items/{item.id}/PlaybackInfo",
        headers=emby_session.headers,
    )
    assert pb_info_redir.status_code == 200
    assert pb_info_redir.json()["MediaSources"][0]["RequiredHttpHeaders"] == {
        "User-Agent": BAIDU_PAN_USER_AGENT
    }

    item_detail_redir = await async_client.get(
        f"/emby/Users/{emby_session.user_id}/Items/{item.id}",
        headers=emby_session.headers,
    )
    assert item_detail_redir.status_code == 200
    assert item_detail_redir.json()["MediaSources"][0]["RequiredHttpHeaders"] == {
        "User-Agent": BAIDU_PAN_USER_AGENT
    }

    redir_resp = await async_client.get(
        f"/emby/Videos/{item.id}/stream.mkv",
        headers={**emby_session.headers, "User-Agent": "Rex-Player/1.0"},
    )
    assert redir_resp.status_code == 302
    loc = redir_resp.headers["location"]
    assert loc == "https://yqall01.baidupcs.com/file/vid_cdn.mkv?fin=BaiduTest.mkv"
    assert "access_token" not in loc

    # 4d. Subtitle download via AssetProxyService / Emby subtitle route (GB18030 -> UTF-8)
    sub_uas: list[str] = []
    gb_srt = "1\n00:00:01,000 --> 00:00:03,000\n百度字幕测试\n".encode("gb18030")

    def _cdn_sub_handler(request: httpx.Request) -> httpx.Response:
        sub_uas.append(request.headers.get("user-agent", ""))
        return httpx.Response(200, content=gb_srt)

    respx.get("https://yqall01.baidupcs.com/file/sub_cdn.srt").mock(side_effect=_cdn_sub_handler)

    sub_resp = await async_client.get(
        f"/emby/Videos/{item.id}/{mf.id}/Subtitles/2/Stream.srt",
        headers=emby_session.headers,
    )
    assert sub_resp.status_code == 200
    assert "百度字幕测试" in sub_resp.content.decode("utf-8")
    assert sub_uas == [BAIDU_PAN_USER_AGENT]


# ── 5. Expired Baidu Drive: browse -> 424 & Scheduler skips reauth_required ──


async def test_baidu_reauth_required_browse_returns_424_and_scheduler_skips(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    cipher: CredentialCipher = app.state.cipher
    async with app.state.session_factory() as session:
        expired_drive = DriveAccount(
            id="baidu_expired_drv",
            name="已失效百度盘",
            provider_type="baidu_netdisk",
            base_url=BAIDU_PAN_BASE,
            encrypted_credentials=cipher.encrypt_json(
                {
                    "auth_mode": "baidu_device_oauth",
                    "client_id": "ak_exp",
                    "client_secret": "sk_exp",
                    "access_token": "",
                    "refresh_token": "",
                    "auth_status": "reauth_required",
                    "stream_mode": "proxy",
                }
            ),
            rate_limit_qps=2.0,
            is_enabled=True,
        )
        lib = Library(
            id="baidu_exp_lib",
            name="百度失效库",
            collection_type="movies",
            sort_order=20,
        )
        mount = LibraryMount(
            id="baidu_exp_mnt",
            library_id=lib.id,
            drive_account_id=expired_drive.id,
            root_external_id="/Movies",
            root_path="/Movies",
            scan_mode="incremental",
            scan_interval_minutes=15,
        )
        session.add_all([expired_drive, lib, mount])
        await session.commit()

    # browse on reauth_required drive returns 424 Failed Dependency (NEVER 401!)
    browse_resp = await async_client.get(
        f"/api/admin/drives/{expired_drive.id}/browse",
        params={"path": "/Movies"},
        headers=admin_headers,
    )
    assert browse_resp.status_code == 424, browse_resp.text

    # ScanScheduler.run_once() skips baidu_netdisk mount with reauth_required
    scanner: ScannerService = app.state.scanner_service
    scheduler = ScanScheduler(
        app.state.session_factory,
        scanner,
        cipher=cipher,
    )
    spawned = await scheduler.run_once()
    assert spawned == []

    # Direct provider check raises 401 DriveError
    provider = await create_managed_provider(app.state.session_factory, cipher, expired_drive.id)
    try:
        with pytest.raises(DriveError) as exc_info:
            await provider.list_directory(DriveDirRef(external_id="/", path="/"))
        assert exc_info.value.status_code == 401
    finally:
        await provider.aclose()


async def test_baidu_provider_rejects_access_token_leaking_cdn_redirect(
    tmp_path: Path,
) -> None:
    """Verify dlink pre-resolution rejects redirect URLs containing access_token."""
    with respx.mock as mock:
        mock.get(f"{BAIDU_PAN_BASE}/rest/2.0/xpan/multimedia").mock(
            return_value=httpx.Response(
                200,
                json={
                    "errno": 0,
                    "list": [{"fs_id": 123456, "dlink": "https://d.pcs.baidu.com/file/abc"}],
                },
            )
        )
        mock.get("https://d.pcs.baidu.com/file/abc").mock(
            return_value=httpx.Response(
                302,
                headers={
                    "Location": "https://yqall01.baidupcs.com/file/abc?access_token=LEAKED"
                },
            )
        )
        prov = BaiduNetdiskProvider(access_token="secret_tok_999")
        try:
            with pytest.raises(DriveError, match="access_token"):
                await prov.get_direct_url(
                    DriveFileRef(
                        external_id="/Movies/test.mkv",
                        path="/Movies/test.mkv",
                        pick_code="123456",
                    )
                )
        finally:
            await prov.aclose()


# ── 6. Security & Lifecycle Regressions (B1, H1-H4, M2, M5, L1-L2) ──────────


@respx.mock
async def test_proxy_stream_closes_upstream_on_early_disconnect_and_asgi_cancel(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    emby_session: EmbySession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[B1] Upstream response aclose() runs 100% on client early close and ASGI disconnect."""
    cipher: CredentialCipher = app.state.cipher
    async with app.state.session_factory() as session:
        drive = DriveAccount(
            id="baidu_b1_drv",
            name="B1断连测试盘",
            provider_type="baidu_netdisk",
            base_url=BAIDU_PAN_BASE,
            encrypted_credentials=cipher.encrypt_json(
                {
                    "auth_mode": "baidu_token",
                    "client_id": "ak_b1",
                    "client_secret": "sk_b1",
                    "access_token": "tok_b1",
                    "refresh_token": "",
                    "auth_status": "authorized",
                    "stream_mode": "proxy",
                }
            ),
            rate_limit_qps=5.0,
            is_enabled=True,
        )
        lib = Library(
            id="baidu_b1_lib",
            name="B1电影库",
            collection_type="movies",
            sort_order=30,
        )
        mount = LibraryMount(
            id="baidu_b1_mnt",
            library_id=lib.id,
            drive_account_id=drive.id,
            root_external_id="/Movies",
            root_path="/Movies",
        )
        item = MediaItem(
            id="baidub1movie00000000000000000001",
            library_id=lib.id,
            item_type="Movie",
            match_key="tmdb:99101",
            match_source="tmdb",
            title="B1 Disconnect Movie",
            sort_title="b1 disconnect movie",
            year=2025,
            is_available=True,
        )
        mf = MediaFile(
            id="baidub1mfile00000000000000000001",
            media_item_id=item.id,
            drive_account_id=drive.id,
            library_mount_id=mount.id,
            drive_type="baidu_netdisk",
            external_file_id="/Movies/B1.mkv",
            external_file_id_hash=sha256_hex("/Movies/B1.mkv"),
            pick_code="555000111",
            file_name="B1.mkv",
            file_path="/Movies/B1.mkv",
            parent_dir_path="/Movies",
            file_size=1024 * 256,
            container="mkv",
            is_available=True,
        )
        session.add_all([drive, lib, mount, item, mf])
        await session.commit()

    respx.get(f"{BAIDU_PAN_BASE}/rest/2.0/xpan/multimedia").mock(
        return_value=httpx.Response(
            200,
            json={
                "errno": 0,
                "list": [{"fs_id": 555000111, "dlink": "https://d.pcs.baidu.com/file/b1"}],
            },
        )
    )
    respx.get("https://d.pcs.baidu.com/file/b1").mock(
        return_value=httpx.Response(
            302,
            headers={"Location": "https://bjbgp01.baidupcs.com/file/b1_cdn.mkv"},
        )
    )

    class _SlowByteStream(httpx.AsyncByteStream):
        def __init__(self, first_chunk: bytes, hold_event: asyncio.Event | None = None) -> None:
            self._first = first_chunk
            self._hold = hold_event

        async def __aiter__(self):
            yield self._first
            if self._hold is not None:
                await self._hold.wait()
            yield b"B" * (64 * 1024)

    hold_event = asyncio.Event()
    respx.get("https://bjbgp01.baidupcs.com/file/b1_cdn.mkv").mock(
        side_effect=lambda _req: httpx.Response(
            200,
            headers={
                "Content-Type": "video/x-matroska",
                "Content-Length": str(128 * 1024),
                "Accept-Ranges": "bytes",
            },
            stream=_SlowByteStream(b"A" * (64 * 1024), hold_event),
        )
    )

    created_resps: list[httpx.Response] = []
    closed_resp_ids: set[int] = set()
    orig_send = app.state.proxy_http_client.send

    async def _spied_send(request: httpx.Request, *, stream: bool = False, **kwargs: Any):
        resp = await orig_send(request, stream=stream, **kwargs)
        created_resps.append(resp)
        orig_aclose = resp.aclose

        async def _tracked_aclose() -> None:
            closed_resp_ids.add(id(resp))
            await orig_aclose()

        resp.aclose = _tracked_aclose  # type: ignore[method-assign]
        return resp

    monkeypatch.setattr(app.state.proxy_http_client, "send", _spied_send)

    # 1) Normal streaming completion closes upstream response
    hold_event.set()
    async with async_client.stream(
        "GET",
        f"/emby/Videos/{item.id}/stream.mkv",
        headers=emby_session.headers,
    ) as stream_resp:
        assert stream_resp.status_code == 200
        received = bytearray()
        async for chunk in stream_resp.aiter_bytes():
            received.extend(chunk)
        assert len(received) == 128 * 1024
    assert len(created_resps) == 1
    assert id(created_resps[0]) in closed_resp_ids
    assert created_resps[0].is_closed

    # 2) Raw ASGI 2.3 http.disconnect while stream is suspended mid-transfer
    hold_event.clear()
    sent_messages: list[dict[str, Any]] = []
    first_body_sent = asyncio.Event()
    disconnect_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    async def _asgi_receive() -> dict[str, Any]:
        return await disconnect_queue.get()

    async def _asgi_send(message: dict[str, Any]) -> None:
        sent_messages.append(message)
        if message["type"] == "http.response.body" and message.get("body"):
            first_body_sent.set()

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": f"/emby/Videos/{item.id}/stream.mkv",
        "raw_path": f"/emby/Videos/{item.id}/stream.mkv".encode("ascii"),
        "query_string": b"",
        "headers": [(b"x-emby-token", emby_session.token.encode("ascii"))],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "app": app,
    }
    asgi_task = asyncio.create_task(app(scope, _asgi_receive, _asgi_send))
    await asyncio.wait_for(first_body_sent.wait(), timeout=5.0)
    await disconnect_queue.put({"type": "http.disconnect"})
    await asyncio.wait_for(asgi_task, timeout=5.0)
    assert len(created_resps) == 2
    assert id(created_resps[1]) in closed_resp_ids
    assert created_resps[1].is_closed

    # 3) Abrupt ASGI task cancellation mid-stream (e.g. server shutdown / client socket reset)
    cancel_first_body = asyncio.Event()
    cancel_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    async def _asgi_receive_cancel() -> dict[str, Any]:
        return await cancel_queue.get()

    async def _asgi_send_cancel(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.body" and message.get("body"):
            cancel_first_body.set()

    cancel_task = asyncio.create_task(app(scope, _asgi_receive_cancel, _asgi_send_cancel))
    await asyncio.wait_for(cancel_first_body.wait(), timeout=5.0)
    cancel_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(cancel_task, timeout=5.0)
    assert len(created_resps) == 3
    assert id(created_resps[2]) in closed_resp_ids
    assert created_resps[2].is_closed


@respx.mock
async def test_proxy_stream_redirect_ssrf_416_framing_head_fallback_and_identity(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    emby_session: EmbySession,
) -> None:
    """[H1/H2/M4] Reject unsafe CDN redirects; strip 416 length/type; HEAD fallback & identity."""
    cipher: CredentialCipher = app.state.cipher
    async with app.state.session_factory() as session:
        drive = DriveAccount(
            id="baidu_h1_drv",
            name="H1安全测试盘",
            provider_type="baidu_netdisk",
            base_url=BAIDU_PAN_BASE,
            encrypted_credentials=cipher.encrypt_json(
                {
                    "auth_mode": "baidu_token",
                    "client_id": "ak_h1",
                    "client_secret": "sk_h1",
                    "access_token": "tok_h1",
                    "refresh_token": "",
                    "auth_status": "authorized",
                    "stream_mode": "proxy",
                }
            ),
            rate_limit_qps=5.0,
            is_enabled=True,
        )
        lib = Library(id="baidu_h1_lib", name="H1库", collection_type="movies", sort_order=31)
        mount = LibraryMount(
            id="baidu_h1_mnt",
            library_id=lib.id,
            drive_account_id=drive.id,
            root_external_id="/Movies",
            root_path="/Movies",
        )
        item = MediaItem(
            id="baiduh1movie00000000000000000001",
            library_id=lib.id,
            item_type="Movie",
            match_key="tmdb:99102",
            match_source="tmdb",
            title="H1 Security Movie",
            sort_title="h1 security movie",
            year=2025,
            is_available=True,
        )
        mf = MediaFile(
            id="baiduh1mfile00000000000000000001",
            media_item_id=item.id,
            drive_account_id=drive.id,
            library_mount_id=mount.id,
            drive_type="baidu_netdisk",
            external_file_id="/Movies/H1.mkv",
            external_file_id_hash=sha256_hex("/Movies/H1.mkv"),
            pick_code="555000222",
            file_name="H1.mkv",
            file_path="/Movies/H1.mkv",
            parent_dir_path="/Movies",
            file_size=4096,
            container="mkv",
            is_available=True,
        )
        session.add_all([drive, lib, mount, item, mf])
        await session.commit()

    respx.get(f"{BAIDU_PAN_BASE}/rest/2.0/xpan/multimedia").mock(
        return_value=httpx.Response(
            200,
            json={
                "errno": 0,
                "list": [{"fs_id": 555000222, "dlink": "https://d.pcs.baidu.com/file/h1"}],
            },
        )
    )
    respx.get("https://d.pcs.baidu.com/file/h1").mock(
        return_value=httpx.Response(
            302,
            headers={"Location": "https://yqall01.baidupcs.com/file/h1_cdn.mkv"},
        )
    )

    loopback_route = respx.get("http://127.0.0.1/secret").mock(
        return_value=httpx.Response(200, content=b"LEAK")
    )
    meta_route = respx.get("http://169.254.169.254/latest/meta-data/").mock(
        return_value=httpx.Response(200, content=b"META-LEAK")
    )

    for bad_location in (
        "file:///etc/passwd",
        "http://127.0.0.1/secret",
        "http://169.254.169.254/latest/meta-data/",
        "https://bjbgp01.baidupcs.com/file/h1_hop.mkv?access_token=SHOULD_NOT_PASS",
    ):
        respx.get("https://yqall01.baidupcs.com/file/h1_cdn.mkv").mock(
            return_value=httpx.Response(302, headers={"Location": bad_location})
        )
        bad_resp = await async_client.get(
            f"/emby/Videos/{item.id}/stream.mkv",
            headers=emby_session.headers,
        )
        assert bad_resp.status_code == 502

    assert loopback_route.call_count == 0
    assert meta_route.call_count == 0

    # 416 with non-empty upstream body strips Content-Type and non-zero Content-Length
    seen_accept_encodings: list[str] = []

    def _cdn_416_or_probe(request: httpx.Request) -> httpx.Response:
        seen_accept_encodings.append(request.headers.get("accept-encoding", ""))
        rng = request.headers.get("range", "")
        if rng == "bytes=99999-":
            return httpx.Response(
                416,
                content=b"Range Not Satisfiable Body",
                headers={
                    "Content-Type": "text/html",
                    "Content-Length": "26",
                    "Content-Range": "bytes */4096",
                    "Accept-Ranges": "bytes",
                },
            )
        # 206 probe with wildcard total (*) triggers resolved.file_size fallback for HEAD
        return httpx.Response(
            206,
            content=b"X",
            headers={
                "Content-Type": "video/x-matroska",
                "Content-Length": "1",
                "Content-Range": "bytes 0-0/*",
                "Accept-Ranges": "bytes",
            },
        )

    respx.get("https://yqall01.baidupcs.com/file/h1_cdn.mkv").mock(
        side_effect=_cdn_416_or_probe
    )

    resp_416_get = await async_client.get(
        f"/emby/Videos/{item.id}/stream.mkv",
        headers={**emby_session.headers, "Range": "bytes=99999-"},
    )
    assert resp_416_get.status_code == 416
    assert "content-type" not in resp_416_get.headers
    assert int(resp_416_get.headers.get("content-length", "0")) == 0
    assert resp_416_get.headers.get("content-range") == "bytes */4096"

    resp_416_head = await async_client.head(
        f"/emby/Videos/{item.id}/stream.mkv",
        headers={**emby_session.headers, "Range": "bytes=99999-"},
    )
    assert resp_416_head.status_code == 416
    assert "content-type" not in resp_416_head.headers
    assert int(resp_416_head.headers.get("content-length", "0")) == 0

    head_fallback = await async_client.head(
        f"/emby/Videos/{item.id}/stream.mkv",
        headers=emby_session.headers,
    )
    assert head_fallback.status_code == 200
    assert head_fallback.headers["content-length"] == "4096"
    assert all(ae == "identity" for ae in seen_accept_encodings)


async def test_baidu_reauth_required_allows_disable_and_stream_mode_update(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    """[H4] Drives in reauth_required state can still toggle is_enabled or stream_mode."""
    cipher: CredentialCipher = app.state.cipher
    async with app.state.session_factory() as session:
        drv = DriveAccount(
            id="baidu_h4_drv",
            name="H4失效可编辑盘",
            provider_type="baidu_netdisk",
            base_url=BAIDU_PAN_BASE,
            encrypted_credentials=cipher.encrypt_json(
                {
                    "auth_mode": "baidu_device_oauth",
                    "client_id": "ak_h4",
                    "client_secret": "sk_h4",
                    "access_token": "",
                    "refresh_token": "",
                    "auth_status": "reauth_required",
                    "stream_mode": "proxy",
                }
            ),
            rate_limit_qps=2.0,
            is_enabled=True,
        )
        session.add(drv)
        await session.commit()

    disable_resp = await async_client.put(
        f"/api/admin/drives/{drv.id}",
        headers=admin_headers,
        json={"is_enabled": False},
    )
    assert disable_resp.status_code == 200, disable_resp.text
    assert disable_resp.json()["is_enabled"] is False
    assert disable_resp.json()["auth_status"] == "reauth_required"

    mode_resp = await async_client.put(
        f"/api/admin/drives/{drv.id}",
        headers=admin_headers,
        json={"stream_mode": "redirect"},
    )
    assert mode_resp.status_code == 200, mode_resp.text
    assert mode_resp.json()["stream_mode"] == "redirect"
    assert mode_resp.json()["auth_status"] == "reauth_required"


@respx.mock
async def test_baidu_oauth_qr_proxy_fallback_url_validation_and_unsaved_refresh_test(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    """[H3/M2/L2] QR image proxy + segno fallback, URL check, unsaved refresh test & 502 errno."""
    # 1) qrcode_url returns real PNG -> encoded directly as data:image/png;base64,...
    fake_png = b"\x89PNG\r\n\x1a\nFAKE_BAIDU_QR_PNG_BYTES"
    respx.get(f"{BAIDU_OAUTH_BASE}/oauth/2.0/device/code").mock(
        return_value=httpx.Response(
            200,
            json={
                "device_code": "dev_qr_1",
                "user_code": "QR-0001",
                "verification_url": "https://openapi.baidu.com/device",
                "qrcode_url": "https://openapi.baidu.com/qr_img.png",
                "expires_in": 300,
                "interval": 3,
            },
        )
    )
    respx.get("https://openapi.baidu.com/qr_img.png").mock(
        return_value=httpx.Response(
            200,
            content=fake_png,
            headers={"Content-Type": "image/png"},
        )
    )

    resp_png = await async_client.post(
        "/api/admin/drives/baidu/auth/start",
        headers=admin_headers,
        json={
            "name": "QR代理测试",
            "app_key": "ak_qr_001",
            "secret_key": "sk_qr_001",
        },
    )
    assert resp_png.status_code == 200, resp_png.text
    expected_b64 = base64.b64encode(fake_png).decode("ascii")
    assert resp_png.json()["qr_image_data_url"] == f"data:image/png;base64,{expected_b64}"

    # 2) qrcode_url returns non-image HTML -> smoothly falls back to segno(verification_url)
    respx.get("https://openapi.baidu.com/qr_img.png").mock(
        return_value=httpx.Response(
            200,
            text="<html>login page</html>",
            headers={"Content-Type": "text/html; charset=utf-8"},
        )
    )
    resp_fallback = await async_client.post(
        "/api/admin/drives/baidu/auth/start",
        headers=admin_headers,
        json={
            "name": "QR降级测试",
            "app_key": "ak_qr_002",
            "secret_key": "sk_qr_002",
        },
    )
    assert resp_fallback.status_code == 200, resp_fallback.text
    fb_data_url = resp_fallback.json()["qr_image_data_url"]
    assert fb_data_url.startswith("data:image/png;base64,")
    assert fb_data_url != f"data:image/png;base64,{expected_b64}"
    assert base64.b64decode(fb_data_url.split(",", 1)[1]).startswith(b"\x89PNG\r\n\x1a\n")

    # 3) Reject non-HTTPS / non-Baidu verification_url schemes
    for bad_verif_url in (
        "javascript:alert(1)",
        "http://openapi.baidu.com/device",
        "https://evil.example.com/p",
    ):
        respx.get(f"{BAIDU_OAUTH_BASE}/oauth/2.0/device/code").mock(
            return_value=httpx.Response(
                200,
                json={
                    "device_code": "dev_bad_url",
                    "user_code": "BAD-0001",
                    "verification_url": bad_verif_url,
                    "qrcode_url": "https://openapi.baidu.com/qr_img.png",
                    "expires_in": 300,
                },
            )
        )
        bad_start = await async_client.post(
            "/api/admin/drives/baidu/auth/start",
            headers=admin_headers,
            json={
                "name": "非法URL测试",
                "app_key": "ak_qr_003",
                "secret_key": "sk_qr_003",
            },
        )
        assert bad_start.status_code == 502

    # 4) Unsaved POST /api/admin/drives/test with refresh_token + app_key + secret_key only
    respx.get(f"{BAIDU_OAUTH_BASE}/oauth/2.0/token").mock(
        return_value=httpx.Response(
            200,
            json={
                "access_token": "unsaved_refreshed_access_001",
                "refresh_token": "unsaved_refreshed_refresh_001",
                "expires_in": 2592000,
            },
        )
    )
    respx.get(f"{BAIDU_PAN_BASE}/rest/2.0/xpan/nas").mock(
        return_value=httpx.Response(
            200,
            json={"errno": 0, "baidu_name": "UnsavedRefreshTester", "vip_type": 1},
        )
    )
    test_unsaved = await async_client.post(
        "/api/admin/drives/test",
        headers=admin_headers,
        json={
            "provider_type": "baidu_netdisk",
            "auth_mode": "baidu_token",
            "refresh_token": "raw_ref_only_001",
            "app_key": "ak_unsaved_001",
            "secret_key": "sk_unsaved_001",
            "stream_mode": "proxy",
        },
    )
    assert test_unsaved.status_code == 200, test_unsaved.text
    assert test_unsaved.json()["ok"] is True
    assert "VIP" in test_unsaved.json()["message"]

    # 5) L2: BaiduNetdiskProvider._request_json maps non-401/429 errno to status_code=502
    respx.get(f"{BAIDU_PAN_BASE}/rest/2.0/xpan/file").mock(
        return_value=httpx.Response(200, json={"errno": -9, "errmsg": "file not found"})
    )
    prov = BaiduNetdiskProvider(access_token="tok_l2")
    try:
        with pytest.raises(DriveError) as exc_info:
            await prov.list_directory(DriveDirRef(external_id="/Missing", path="/Missing"))
        assert exc_info.value.status_code == 502
    finally:
        await prov.aclose()
