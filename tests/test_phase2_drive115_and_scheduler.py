"""Phase 2 tests: 115 PKCE OAuth, Drive115OpenProvider, incremental scan, scheduler, 0002."""

from __future__ import annotations

import asyncio
import base64
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cloudemby import __version__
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
from cloudemby.providers.base import (
    ConnectionCheckResult,
    DirectUrlResult,
    DriveDirRef,
    DriveEntry,
    DriveError,
    DriveFileRef,
)
from cloudemby.providers.drive115 import (
    DRIVE_115_API_BASE,
    DRIVE_115_PASSPORT_BASE,
    DRIVE_115_QRCODE_BASE,
    Drive115OAuthError,
    Drive115OAuthManager,
    Drive115OpenProvider,
)
from cloudemby.providers.factory import (
    create_managed_provider,
    remove_drive_runtime_state,
)
from cloudemby.scanner.scheduler import ScanScheduler
from cloudemby.scanner.service import ScannerService

PROJECT_ROOT = Path(__file__).resolve().parents[1]


# ── 1. 115 PKCE OAuth Flow, Concurrency, Reauth, Limits & Cancel ─────────────


@respx.mock
async def test_115_pkce_oauth_lifecycle_concurrency_reauth_and_limits(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    captured_start_forms: list[dict[str, str]] = []
    captured_exchange_forms: list[dict[str, str]] = []
    poll_responses: list[Any] = [
        httpx.ReadTimeout("upstream long-poll timeout"),
        httpx.Response(200, json={"state": 1, "code": 0, "data": {"status": 0}}),
        httpx.Response(200, json={"state": 1, "code": 0, "data": {"status": 1}}),
        httpx.Response(200, json={"state": 1, "code": 0, "data": {"status": 2}}),
    ]

    def _auth_device_handler(request: httpx.Request) -> httpx.Response:
        from urllib.parse import parse_qs

        form = {k: v[0] for k, v in parse_qs(request.content.decode("utf-8")).items()}
        captured_start_forms.append(form)
        return httpx.Response(
            200,
            json={
                "state": 1,
                "code": 0,
                "data": {
                    "uid": "uid_test_115_001",
                    "time": 1735488000,
                    "sign": "sign_secret_xyz",
                    "qrcode": "https://115.com/scan/demo-qr-payload",
                },
            },
        )

    def _qr_status_handler(request: httpx.Request) -> httpx.Response:
        next_item = poll_responses.pop(0)
        if isinstance(next_item, Exception):
            raise next_item
        return next_item

    exchange_started = asyncio.Event()
    allow_exchange = asyncio.Event()

    async def _token_exchange_handler(request: httpx.Request) -> httpx.Response:
        from urllib.parse import parse_qs

        form = {k: v[0] for k, v in parse_qs(request.content.decode("utf-8")).items()}
        captured_exchange_forms.append(form)
        exchange_started.set()
        await allow_exchange.wait()
        return httpx.Response(
            200,
            json={
                "state": 1,
                "code": 0,
                "data": {
                    "access_token": "acc_115_initial_secret",
                    "refresh_token": "ref_115_initial_secret",
                    "expires_in": 7200,
                },
            },
        )

    respx.post(f"{DRIVE_115_PASSPORT_BASE}/open/authDeviceCode").mock(
        side_effect=_auth_device_handler
    )
    respx.get(f"{DRIVE_115_QRCODE_BASE}/get/status/").mock(side_effect=_qr_status_handler)
    exchange_route = respx.post(f"{DRIVE_115_PASSPORT_BASE}/open/deviceCodeToToken").mock(
        side_effect=_token_exchange_handler
    )

    # Start PKCE OAuth
    start_resp = await async_client.post(
        "/api/admin/drives/115/auth/start",
        headers=admin_headers,
        json={"name": "我的 115 主盘", "app_id": "100199994821", "rate_limit_qps": 1.2},
    )
    assert start_resp.status_code == 200, start_resp.text
    start_data = start_resp.json()
    assert start_data["mode"] == "create"
    assert start_data["poll_interval_ms"] == 2000
    assert start_data["qr_image_data_url"].startswith("data:image/png;base64,")
    png_bytes = base64.b64decode(start_data["qr_image_data_url"].split(",", 1)[1])
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    # Never leak PKCE verifier, uid, or sign
    assert "uid_test_115_001" not in start_resp.text
    assert "sign_secret_xyz" not in start_resp.text
    assert "code_verifier" not in start_resp.text

    assert captured_start_forms[0]["client_id"] == "100199994821"
    assert captured_start_forms[0]["code_challenge_method"] == "sha256"
    assert len(captured_start_forms[0]["code_challenge"]) >= 43

    sid = start_data["session_id"]

    # Poll 1: ReadTimeout -> mapped to waiting
    p1 = await async_client.get(
        f"/api/admin/drives/115/auth/sessions/{sid}/status", headers=admin_headers
    )
    assert p1.status_code == 200
    assert p1.json()["status"] == "waiting"

    # Poll 2: status=0 -> waiting
    p2 = await async_client.get(
        f"/api/admin/drives/115/auth/sessions/{sid}/status", headers=admin_headers
    )
    assert p2.status_code == 200
    assert p2.json()["status"] == "waiting"

    # Poll 3: status=1 -> scanned
    p3 = await async_client.get(
        f"/api/admin/drives/115/auth/sessions/{sid}/status", headers=admin_headers
    )
    assert p3.status_code == 200
    assert p3.json()["status"] == "scanned"

    # Poll 4 (concurrent double-poll while exchange is in-flight): exchange MUST happen ONCE
    t_c1 = asyncio.create_task(
        async_client.get(
            f"/api/admin/drives/115/auth/sessions/{sid}/status", headers=admin_headers
        )
    )
    await exchange_started.wait()
    t_c2 = asyncio.create_task(
        async_client.get(
            f"/api/admin/drives/115/auth/sessions/{sid}/status", headers=admin_headers
        )
    )
    await asyncio.sleep(0.02)
    allow_exchange.set()
    c1, c2 = await asyncio.gather(t_c1, t_c2)
    assert c1.status_code == 200 and c2.status_code == 200
    assert c1.json()["status"] == "authorized"
    assert c2.json()["status"] == "authorized"
    assert exchange_route.call_count == 1
    assert "acc_115_initial_secret" not in c1.text
    assert "ref_115_initial_secret" not in c1.text
    assert "100199994821" not in c1.text

    drive_obj = c1.json()["drive"]
    assert drive_obj["provider_type"] == "115_open"
    assert drive_obj["auth_mode"] == "pkce_oauth"
    assert drive_obj["app_id_mask"] == "1001••••4821"
    assert drive_obj["auth_status"] == "authorized"
    assert drive_obj["token_expires_at"] is not None
    drive_id = drive_obj["id"]

    # Session is destroyed after authorized
    after_done = await async_client.get(
        f"/api/admin/drives/115/auth/sessions/{sid}/status", headers=admin_headers
    )
    assert after_done.status_code == 404

    # Reauth mode with app_id omitted MUST reuse stored client_id
    poll_responses.clear()
    poll_responses.append(httpx.Response(200, json={"state": 1, "code": 0, "data": {"status": 2}}))
    allow_exchange.set()
    reauth_start = await async_client.post(
        "/api/admin/drives/115/auth/start",
        headers=admin_headers,
        json={"drive_id": drive_id, "rate_limit_qps": 1.5},
    )
    assert reauth_start.status_code == 200
    assert reauth_start.json()["mode"] == "reauth"
    assert captured_start_forms[-1]["client_id"] == "100199994821"
    reauth_sid = reauth_start.json()["session_id"]

    reauth_poll = await async_client.get(
        f"/api/admin/drives/115/auth/sessions/{reauth_sid}/status", headers=admin_headers
    )
    assert reauth_poll.status_code == 200
    assert reauth_poll.json()["status"] == "authorized"
    assert reauth_poll.json()["drive"]["id"] == drive_id
    assert reauth_poll.json()["drive"]["rate_limit_qps"] == 1.5

    # Concurrent session cap (max 5 per admin -> 6th gets 429) & DELETE cancel frees slot
    sids: list[str] = []
    for i in range(5):
        r = await async_client.post(
            "/api/admin/drives/115/auth/start",
            headers=admin_headers,
            json={"name": f"Cap {i}", "app_id": "100199994821"},
        )
        assert r.status_code == 200
        sids.append(r.json()["session_id"])

    r_limit = await async_client.post(
        "/api/admin/drives/115/auth/start",
        headers=admin_headers,
        json={"name": "Cap Over", "app_id": "100199994821"},
    )
    assert r_limit.status_code == 429

    del_resp = await async_client.delete(
        f"/api/admin/drives/115/auth/sessions/{sids[0]}", headers=admin_headers
    )
    assert del_resp.status_code == 200
    assert (
        await async_client.get(
            f"/api/admin/drives/115/auth/sessions/{sids[0]}/status", headers=admin_headers
        )
    ).status_code == 404

    r_freed = await async_client.post(
        "/api/admin/drives/115/auth/start",
        headers=admin_headers,
        json={"name": "Cap Freed", "app_id": "100199994821"},
    )
    assert r_freed.status_code == 200

    # Cleanup remaining sessions
    for s in [*sids[1:], r_freed.json()["session_id"]]:
        await async_client.delete(f"/api/admin/drives/115/auth/sessions/{s}", headers=admin_headers)


# ── 2. Rolling Refresh Concurrency, Shielded Persist, 40140116 & Cooldown ─────


@respx.mock
async def test_115_concurrent_refresh_shielded_cancel_and_error_handling(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    cipher: CredentialCipher = app.state.cipher
    future_exp = (utcnow() + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    async with app.state.session_factory() as session:
        drive = DriveAccount(
            name="115 Refresh Drive",
            provider_type="115_open",
            base_url=DRIVE_115_API_BASE,
            encrypted_credentials=cipher.encrypt_json(
                {
                    "client_id": "100188887777",
                    "access_token": "stale_acc_1",
                    "refresh_token": "ref_tok_1",
                    "expires_at": future_exp,
                    "auth_status": "authorized",
                }
            ),
            rate_limit_qps=3.0,
            is_enabled=True,
        )
        session.add(drive)
        await session.commit()
        drive_id = drive.id

    try:
        # Provider without callbacks MUST reject refresh
        bare = Drive115OpenProvider(
            client_id="1001",
            access_token="expired",
            refresh_token="ref",
            expires_at=utcnow() - timedelta(minutes=10),
        )
        with pytest.raises(DriveError, match="回调"):
            await bare.list_directory(DriveDirRef("0", "/"))
        await bare.aclose()

        # Two independent provider instances concurrently hit 40140125 -> single /open/refreshToken
        refresh_calls = 0

        def _files_handler(request: httpx.Request) -> httpx.Response:
            auth = request.headers.get("authorization", "")
            if auth == "Bearer stale_acc_1":
                return httpx.Response(
                    200, json={"state": False, "code": 40140125, "message": "token expired"}
                )
            if auth == "Bearer fresh_acc_2":
                return httpx.Response(200, json={"state": True, "code": 0, "count": 0, "data": []})
            return httpx.Response(401, json={"state": False, "code": 40140116})

        def _refresh_handler(request: httpx.Request) -> httpx.Response:
            nonlocal refresh_calls
            refresh_calls += 1
            return httpx.Response(
                200,
                json={
                    "state": True,
                    "code": 0,
                    "data": {
                        "access_token": "fresh_acc_2",
                        "refresh_token": "fresh_ref_2",
                        "expires_in": 7200,
                    },
                },
            )

        respx.get(f"{DRIVE_115_API_BASE}/open/ufile/files").mock(side_effect=_files_handler)
        respx.post(f"{DRIVE_115_PASSPORT_BASE}/open/refreshToken").mock(side_effect=_refresh_handler)

        p1 = await create_managed_provider(app.state.session_factory, cipher, drive_id)
        p2 = await create_managed_provider(app.state.session_factory, cipher, drive_id)
        try:
            r1, r2 = await asyncio.gather(
                p1.list_directory(DriveDirRef("0", "/")),
                p2.list_directory(DriveDirRef("0", "/")),
            )
            assert r1 == [] and r2 == []
            assert refresh_calls == 1
        finally:
            await p1.aclose()
            await p2.aclose()

        async with app.state.session_factory() as session:
            reloaded = await session.get(DriveAccount, drive_id)
            assert reloaded is not None
            creds = cipher.decrypt_json(reloaded.encrypted_credentials)
            assert creds["access_token"] == "fresh_acc_2"
            assert creds["refresh_token"] == "fresh_ref_2"

        # Caller CancelledError during /open/refreshToken MUST NOT lose new refresh_token
        refresh_started = asyncio.Event()
        allow_refresh_return = asyncio.Event()

        def _files_need_refresh3(request: httpx.Request) -> httpx.Response:
            auth = request.headers.get("authorization", "")
            if auth == "Bearer fresh_acc_2":
                return httpx.Response(200, json={"state": False, "code": 40140125})
            return httpx.Response(200, json={"state": True, "code": 0, "count": 0, "data": []})

        async def _slow_refresh(request: httpx.Request) -> httpx.Response:
            refresh_started.set()
            await allow_refresh_return.wait()
            return httpx.Response(
                200,
                json={
                    "state": True,
                    "code": 0,
                    "data": {
                        "access_token": "fresh_acc_3",
                        "refresh_token": "fresh_ref_3",
                        "expires_in": 7200,
                    },
                },
            )

        respx.get(f"{DRIVE_115_API_BASE}/open/ufile/files").mock(side_effect=_files_need_refresh3)
        respx.post(f"{DRIVE_115_PASSPORT_BASE}/open/refreshToken").mock(side_effect=_slow_refresh)

        p3 = await create_managed_provider(app.state.session_factory, cipher, drive_id)
        try:
            task = asyncio.create_task(p3.list_directory(DriveDirRef("0", "/")))
            await refresh_started.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            await p3.aclose()

        allow_refresh_return.set()
        if p3._active_refresh_tasks:
            await asyncio.gather(*list(p3._active_refresh_tasks), return_exceptions=True)
        await asyncio.sleep(0.02)

        async with app.state.session_factory() as session:
            reloaded = await session.get(DriveAccount, drive_id)
            assert reloaded is not None
            creds = cipher.decrypt_json(reloaded.encrypted_credentials)
            assert creds["access_token"] == "fresh_acc_3"
            assert creds["refresh_token"] == "fresh_ref_3"

        # test_drive & browse_drive endpoints MUST also persist refreshed tokens
        def _user_info_handler(request: httpx.Request) -> httpx.Response:
            if request.headers.get("authorization") == "Bearer fresh_acc_3":
                return httpx.Response(200, json={"state": False, "code": 40140125})
            return httpx.Response(
                200, json={"state": True, "code": 0, "data": {"user_name": "Alice115"}}
            )

        respx.get(f"{DRIVE_115_API_BASE}/open/user/info").mock(side_effect=_user_info_handler)
        respx.post(f"{DRIVE_115_PASSPORT_BASE}/open/refreshToken").mock(
            return_value=httpx.Response(
                200,
                json={
                    "state": True,
                    "code": 0,
                    "data": {
                        "access_token": "fresh_acc_4",
                        "refresh_token": "fresh_ref_4",
                        "expires_in": 7200,
                    },
                },
            )
        )
        test_resp = await async_client.post(
            f"/api/admin/drives/{drive_id}/test", headers=admin_headers
        )
        assert test_resp.status_code == 200
        assert test_resp.json()["ok"] is True

        async with app.state.session_factory() as session:
            reloaded = await session.get(DriveAccount, drive_id)
            assert reloaded is not None
            assert (
                cipher.decrypt_json(reloaded.encrypted_credentials)["refresh_token"]
                == "fresh_ref_4"
            )

        # browse_drive triggers refresh -> persists fresh_ref_5
        respx.get(f"{DRIVE_115_API_BASE}/open/ufile/files").mock(
            side_effect=lambda req: (
                httpx.Response(200, json={"state": False, "code": 40140125})
                if req.headers.get("authorization") == "Bearer fresh_acc_4"
                else httpx.Response(200, json={"state": True, "code": 0, "count": 0, "data": []})
            )
        )
        respx.post(f"{DRIVE_115_PASSPORT_BASE}/open/refreshToken").mock(
            return_value=httpx.Response(
                200,
                json={
                    "state": True,
                    "code": 0,
                    "data": {
                        "access_token": "fresh_acc_5",
                        "refresh_token": "fresh_ref_5",
                        "expires_in": 7200,
                    },
                },
            )
        )
        browse_resp = await async_client.get(
            f"/api/admin/drives/{drive_id}/browse", headers=admin_headers
        )
        assert browse_resp.status_code == 200
        async with app.state.session_factory() as session:
            reloaded = await session.get(DriveAccount, drive_id)
            assert reloaded is not None
            assert (
                cipher.decrypt_json(reloaded.encrypted_credentials)["refresh_token"]
                == "fresh_ref_5"
            )

        # 40140117 triggers 30s local cooldown
        respx.get(f"{DRIVE_115_API_BASE}/open/ufile/files").mock(
            return_value=httpx.Response(200, json={"state": False, "code": 40140125})
        )
        cd_route = respx.post(f"{DRIVE_115_PASSPORT_BASE}/open/refreshToken").mock(
            return_value=httpx.Response(
                200, json={"state": False, "code": 40140117, "message": "refresh too often"}
            )
        )
        calls_before_cd = cd_route.call_count
        p4 = await create_managed_provider(app.state.session_factory, cipher, drive_id)
        try:
            with pytest.raises(DriveError, match="频繁"):
                await p4.list_directory(DriveDirRef("0", "/"))
            # Second call hits local 30s cooldown without calling /open/refreshToken again
            with pytest.raises(DriveError, match="冷却"):
                await p4.list_directory(DriveDirRef("0", "/"))
            assert cd_route.call_count - calls_before_cd == 1
        finally:
            await p4.aclose()

        # 40140116 marks reauth_required in DB and never retries
        remove_drive_runtime_state(drive_id)
        reauth_route = respx.get(f"{DRIVE_115_API_BASE}/open/ufile/files").mock(
            return_value=httpx.Response(
                200, json={"state": False, "code": 40140116, "message": "invalid refresh"}
            )
        )
        calls_before_reauth = reauth_route.call_count
        p5 = await create_managed_provider(app.state.session_factory, cipher, drive_id)
        try:
            with pytest.raises(DriveError) as exc_info:
                await p5.list_directory(DriveDirRef("0", "/"))
            assert exc_info.value.status_code == 401
            assert reauth_route.call_count - calls_before_reauth == 1
        finally:
            await p5.aclose()

        drives_list = (await async_client.get("/api/admin/drives", headers=admin_headers)).json()
        item = next(d for d in drives_list["items"] if d["id"] == drive_id)
        assert item["auth_status"] == "reauth_required"
        assert item["has_credentials"] is False
    finally:
        remove_drive_runtime_state(drive_id)


# ── 3. 115 list_directory, get_direct_url (UA + Cache), download_file ─────────


@respx.mock
async def test_115_list_directory_pagination_path_escape_direct_url_and_download(
    app: FastAPI,
) -> None:
    cipher: CredentialCipher = app.state.cipher
    future_exp = (utcnow() + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    provider = Drive115OpenProvider(
        client_id="1001",
        access_token="tok_ok",
        refresh_token="ref_ok",
        expires_at=future_exp,
        rate_limit_qps=50.0,
    )
    try:
        # Page 1 (200 items) + Page 2 (1 item + malformed path escape + null/empty tolerance)
        page1_items = [
            {
                "fid": f"f_{i}",
                "fn": f"Movie.{i}.mp4",
                "fc": "1",
                "fs": 1000 + i,
                "upt": "1735000000",
                "pc": f"pc_{i}",
            }
            for i in range(200)
        ]
        page2_items = [
            {"fid": "d_sub", "fn": "SubDir", "fc": 0, "upt": 1735000100},
            {"fid": "d_evil1", "fn": "../escape", "fc": 0, "upt": 0},
            {"fid": "f_evil2", "fn": "bad/name.mkv", "fc": "1", "uet": "0"},
            {"fid": "f_evil3", "fn": "..", "fc": 1},
            {"fid": "f_last", "fn": "Last.srt", "is_dir": False, "size": "256", "pc": "pc_last"},
        ]

        def _paged_handler(request: httpx.Request) -> httpx.Response:
            offset = int(request.url.params.get("offset", "0"))
            if offset == 0:
                return httpx.Response(
                    200, json={"state": True, "code": 0, "count": 205, "data": page1_items}
                )
            return httpx.Response(
                200, json={"state": True, "code": 0, "count": 205, "data": page2_items}
            )

        respx.get(f"{DRIVE_115_API_BASE}/open/ufile/files").mock(side_effect=_paged_handler)
        entries = await provider.list_directory(DriveDirRef("123", "/Movies"))
        assert len(entries) == 202
        names = {e.name for e in entries}
        assert "../escape" not in names
        assert "bad/name.mkv" not in names
        assert ".." not in names
        sub_entry = next(e for e in entries if e.name == "SubDir")
        assert sub_entry.is_dir is True
        assert sub_entry.path == "/Movies/SubDir"
        assert sub_entry.modified_at == datetime.fromtimestamp(1735000100, tz=UTC)
        last_entry = next(e for e in entries if e.name == "Last.srt")
        assert last_entry.size == 256
        assert last_entry.modified_at is None

        # data: None tolerance
        respx.get(f"{DRIVE_115_API_BASE}/open/ufile/files").mock(
            return_value=httpx.Response(
                200, json={"state": True, "code": 0, "count": 0, "data": None}
            )
        )
        assert await provider.list_directory(DriveDirRef("999", "/Empty")) == []

        # get_direct_url UA passthrough (including explicit "") and dict tolerance
        captured_uas: list[str] = []

        def _downurl_handler(request: httpx.Request) -> httpx.Response:
            captured_uas.append(request.headers.get("user-agent", "<MISSING>"))
            return httpx.Response(
                200,
                json={
                    "state": True,
                    "code": 0,
                    "data": {
                        "987654": {
                            "pick_code": "pc_demo",
                            "url": {"url": "https://cdn115.example.com/file.mkv?k=1"},
                        }
                    },
                },
            )

        respx.post(f"{DRIVE_115_API_BASE}/open/ufile/downurl").mock(side_effect=_downurl_handler)
        res_infuse = await provider.get_direct_url(
            DriveFileRef("f_demo", "/Movies/Demo.mkv", pick_code="pc_demo"),
            user_agent="Infuse-Direct/8.0\r\nEvil",
        )
        assert res_infuse.url == "https://cdn115.example.com/file.mkv?k=1"
        assert res_infuse.expires_in_seconds == 1500
        assert captured_uas[-1] == "Infuse-Direct/8.0 Evil"

        res_empty_ua = await provider.get_direct_url(
            DriveFileRef("f_demo", "/Movies/Demo.mkv", pick_code="pc_demo"),
            user_agent=None,
        )
        assert res_empty_ua.url == "https://cdn115.example.com/file.mkv?k=1"
        assert captured_uas[-1] == ""

        # download_file uses identical non-empty UA for downurl and CDN GET
        dl_uas: list[str] = []
        respx.post(f"{DRIVE_115_API_BASE}/open/ufile/downurl").mock(
            side_effect=lambda req: (
                dl_uas.append(req.headers.get("user-agent", "")),
                httpx.Response(
                    200,
                    json={
                        "state": True,
                        "code": 0,
                        "data": {"f1": {"url": {"url": "https://cdn115.example.com/sub.srt"}}},
                    },
                ),
            )[1]
        )
        respx.get("https://cdn115.example.com/sub.srt").mock(
            side_effect=lambda req: (
                dl_uas.append(req.headers.get("user-agent", "")),
                httpx.Response(200, content=b"1\n00:00:01,000 --> 00:00:02,000\nSub\n"),
            )[1]
        )
        sub_bytes = await provider.download_file(
            DriveFileRef("f1", "/Movies/sub.srt", pick_code="pc_sub")
        )
        assert b"Sub" in sub_bytes
        expected_ua = f"CloudEmby/{__version__}"
        assert dl_uas == [expected_ua, expected_ua]
    finally:
        await provider.aclose()

    # Verify PlaybackService caches 115 URL with (1500 - 60)s TTL (never double-subtracting)
    async with app.state.session_factory() as session:
        lib = await session.scalar(select(Library).where(Library.collection_type == "movies"))
        assert lib is not None
        drive = DriveAccount(
            name="115 Playback",
            provider_type="115_open",
            base_url=DRIVE_115_API_BASE,
            encrypted_credentials=cipher.encrypt_json(
                {
                    "client_id": "1001",
                    "access_token": "tok_pb",
                    "refresh_token": "ref_pb",
                    "expires_at": future_exp,
                    "auth_status": "authorized",
                }
            ),
            rate_limit_qps=5.0,
            is_enabled=True,
        )
        session.add(drive)
        await session.flush()
        movie = MediaItem(
            library_id=lib.id,
            item_type="Movie",
            match_key="115pb:2025",
            title="115 Playback Test",
            sort_title="115 playback test",
            is_available=True,
        )
        session.add(movie)
        await session.flush()
        mf = MediaFile(
            media_item_id=movie.id,
            drive_account_id=drive.id,
            drive_type="115_open",
            external_file_id="f_pb_1",
            external_file_id_hash=sha256_hex("f_pb_1"),
            pick_code="pc_pb_1",
            file_name="PB.2025.mkv",
            file_path="/PB.2025.mkv",
            parent_dir_path="/",
            container="mkv",
            is_available=True,
        )
        session.add(mf)
        await session.commit()
        movie_id, mf_id, d_id = movie.id, mf.id, drive.id

    try:
        downurl_route = respx.post(f"{DRIVE_115_API_BASE}/open/ufile/downurl").mock(
            return_value=httpx.Response(
                200,
                json={
                    "state": True,
                    "code": 0,
                    "data": {"f_pb_1": {"url": {"url": "https://cdn115.example.com/pb.mkv"}}},
                },
            )
        )
        calls_before_pb = downurl_route.call_count
        r1 = await app.state.playback_service.resolve_direct_url(
            item_id=movie_id, media_source_id=mf_id, user_agent="Rex/1.0"
        )
        r2 = await app.state.playback_service.resolve_direct_url(
            item_id=movie_id, media_source_id=mf_id, user_agent="Rex/1.0"
        )
        assert r1.cache_hit is False and r2.cache_hit is True
        assert downurl_route.call_count - calls_before_pb == 1
    finally:
        remove_drive_runtime_state(d_id)


# ── 4. Incremental Scan Pruning, Subtitles, Truncation & Zero Ghost Items ─────


async def test_incremental_pruning_subtitles_truncation_and_zero_ghost_items(
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scanner: ScannerService = app.state.scanner_service
    cipher: CredentialCipher = app.state.cipher

    mtime_leaf = datetime(2026, 12, 1, 10, 0, 0, tzinfo=UTC)
    mtime_parent = datetime(2026, 12, 1, 10, 0, 0, tzinfo=UTC)
    mtime_sub = datetime(2026, 12, 1, 10, 0, 0, tzinfo=UTC)
    mtime_changed = datetime(2026, 12, 1, 10, 0, 0, tzinfo=UTC)

    class _Fake115TreeProvider:
        provider_type = "115_open"
        supports_dir_mtime_pruning = True

        def __init__(self) -> None:
            self.listed_cids: list[str] = []
            self.sub_removed = False
            self.new_ep_added = False

        async def test_connection(self) -> ConnectionCheckResult:
            return ConnectionCheckResult(ok=True, message="ok")

        async def list_directory(self, dir_ref: DriveDirRef) -> list[DriveEntry]:
            self.listed_cids.append(dir_ref.external_id)
            if dir_ref.external_id == "0":
                return [
                    DriveEntry(
                        external_id="cid_leaf",
                        path="/Movies/LeafMovie (2024)",
                        name="LeafMovie (2024)",
                        is_dir=True,
                        modified_at=mtime_leaf,
                    ),
                    DriveEntry(
                        external_id="cid_parent",
                        path="/Movies/ParentWithSub",
                        name="ParentWithSub",
                        is_dir=True,
                        modified_at=mtime_parent,
                    ),
                    DriveEntry(
                        external_id="cid_changed",
                        path="/Movies/ChangedDir (2025)",
                        name="ChangedDir (2025)",
                        is_dir=True,
                        modified_at=mtime_changed,
                    ),
                ]
            if dir_ref.external_id == "cid_leaf":
                return [
                    DriveEntry(
                        external_id="f_leaf_vid",
                        path="/Movies/LeafMovie (2024)/LeafMovie.2024.1080p.mkv",
                        name="LeafMovie.2024.1080p.mkv",
                        is_dir=False,
                        size=5000,
                        modified_at=mtime_leaf,
                        pick_code="pc_leaf",
                    ),
                    DriveEntry(
                        external_id="f_leaf_nfo",
                        path="/Movies/LeafMovie (2024)/movie.nfo",
                        name="movie.nfo",
                        is_dir=False,
                        size=256,
                        modified_at=mtime_leaf,
                    ),
                ]
            if dir_ref.external_id == "cid_parent":
                return [
                    DriveEntry(
                        external_id="cid_sub",
                        path="/Movies/ParentWithSub/NestedDir",
                        name="NestedDir",
                        is_dir=True,
                        modified_at=mtime_sub,
                    )
                ]
            if dir_ref.external_id == "cid_sub":
                items = [
                    DriveEntry(
                        external_id="f_sub_vid",
                        path="/Movies/ParentWithSub/NestedDir/SubFilm.2024.1080p.mkv",
                        name="SubFilm.2024.1080p.mkv",
                        is_dir=False,
                        size=6000,
                        modified_at=mtime_sub,
                        pick_code="pc_sub_vid",
                    )
                ]
                if self.new_ep_added:
                    items.append(
                        DriveEntry(
                            external_id="f_sub_vid2",
                            path="/Movies/ParentWithSub/NestedDir/SubFilm2.2025.1080p.mkv",
                            name="SubFilm2.2025.1080p.mkv",
                            is_dir=False,
                            size=7000,
                            modified_at=mtime_sub,
                            pick_code="pc_sub_vid2",
                        )
                    )
                return items
            if dir_ref.external_id == "cid_changed":
                items = [
                    DriveEntry(
                        external_id="f_chg_vid",
                        path="/Movies/ChangedDir (2025)/Changed.2025.1080p.mkv",
                        name="Changed.2025.1080p.mkv",
                        is_dir=False,
                        size=8000,
                        modified_at=mtime_changed,
                        pick_code="pc_chg",
                    )
                ]
                if not self.sub_removed:
                    items.append(
                        DriveEntry(
                            external_id="f_chg_srt",
                            path="/Movies/ChangedDir (2025)/Changed.2025.chs.srt",
                            name="Changed.2025.chs.srt",
                            is_dir=False,
                            size=120,
                            modified_at=mtime_changed,
                            pick_code="pc_chg_srt",
                        )
                    )
                return items
            return []

        async def get_direct_url(
            self, file_ref: DriveFileRef, user_agent: str | None = None
        ) -> DirectUrlResult:
            raise NotImplementedError

        async def download_file(
            self, file_ref: DriveFileRef, *, max_bytes: int = 10 * 1024 * 1024
        ) -> bytes:
            raise NotImplementedError

        async def aclose(self) -> None:
            return None

    fake_provider = _Fake115TreeProvider()

    async def _mock_managed_provider(*args: Any, **kwargs: Any) -> _Fake115TreeProvider:
        return fake_provider

    monkeypatch.setattr(
        "cloudemby.scanner.service.create_managed_provider", _mock_managed_provider
    )

    async with app.state.session_factory() as session:
        drive = DriveAccount(
            name="Inc 115",
            provider_type="115_open",
            base_url=DRIVE_115_API_BASE,
            encrypted_credentials=cipher.encrypt_json({"client_id": "1001"}),
            is_enabled=True,
        )
        lib = Library(name="Inc Movies", collection_type="movies")
        session.add_all([drive, lib])
        await session.flush()
        mount = LibraryMount(
            library_id=lib.id,
            drive_account_id=drive.id,
            root_external_id="0",
            root_path="/Movies",
            scan_mode="incremental",
            scan_interval_minutes=60,
        )
        session.add(mount)
        await session.commit()
        mount_id, lib_id, drive_id = mount.id, lib.id, drive.id

    # Scan 1 (full): indexes all dirs, NFO metadata, files, and subtitle
    res1 = await scanner.scan_mount(mount_id, scan_mode="full")
    assert res1.status == "succeeded"
    assert res1.added_files == 3
    assert res1.skipped_dirs == 0

    async with app.state.session_factory() as session:
        leaf_dir = await session.scalar(
            select(DriveDirectory).where(
                DriveDirectory.library_mount_id == mount_id,
                DriveDirectory.external_dir_id == "cid_leaf",
            )
        )
        assert leaf_dir is not None
        assert leaf_dir.dir_path_hash == sha256_hex("/Movies/LeafMovie (2024)")
        assert leaf_dir.nfo_files_json is not None and "movie.nfo" in leaf_dir.nfo_files_json

        # Simulate Phase 3 upgrading LeafMovie match_key -> tmdb:123
        leaf_item = await session.scalar(
            select(MediaItem).where(
                MediaItem.library_id == lib_id, MediaItem.title == "LeafMovie"
            )
        )
        assert leaf_item is not None
        leaf_item.match_key = "tmdb:123"
        leaf_item.tmdb_id = 123
        leaf_item.match_source = "tmdb"
        await session.commit()
        leaf_item_id = leaf_item.id

    # Scan 2 (incremental): unchanged leaf dir skipped, parent with subdir NOT skipped,
    # video unchanged with subtitle removed deletes subtitle with updated_files == 0!
    fake_provider.listed_cids.clear()
    fake_provider.sub_removed = True
    fake_provider.new_ep_added = True
    mtime_changed = datetime(2026, 12, 2, 10, 0, 0, tzinfo=UTC)
    mtime_sub = datetime(2026, 12, 2, 10, 0, 0, tzinfo=UTC)

    res2 = await scanner.scan_mount(mount_id, scan_mode="incremental")
    assert res2.status == "succeeded"
    assert "cid_leaf" not in fake_provider.listed_cids  # Leaf dir pruned!
    assert "cid_parent" in fake_provider.listed_cids  # Parent with subdir NOT pruned!
    assert "cid_sub" in fake_provider.listed_cids
    assert res2.skipped_dirs == 1
    assert res2.added_files == 1  # SubFilm2 added inside NestedDir
    assert res2.unavailable_files == 0  # LeafMovie NOT soft-offlined!

    async with app.state.session_factory() as session:
        leaf_mf = await session.scalar(
            select(MediaFile).where(MediaFile.external_file_id == "f_leaf_vid")
        )
        assert leaf_mf is not None and leaf_mf.is_available is True
        # Subtitle in ChangedDir was removed even though video was unchanged
        chg_mf = await session.scalar(
            select(MediaFile).where(MediaFile.external_file_id == "f_chg_vid")
        )
        assert chg_mf is not None
        subs = (
            await session.scalars(
                select(MediaSubtitle).where(MediaSubtitle.media_file_id == chg_mf.id)
            )
        ).all()
        assert subs == []

    # Scan 3 (full): upgraded match_key="tmdb:123" MUST NOT create ghost duplicate item!
    res3 = await scanner.scan_mount(mount_id, scan_mode="full")
    assert res3.status == "succeeded"
    assert res3.updated_files == 0  # All files unchanged -> write-skip!

    async with app.state.session_factory() as session:
        all_movies = (
            await session.scalars(
                select(MediaItem).where(
                    MediaItem.library_id == lib_id,
                    MediaItem.item_type == "Movie",
                )
            )
        ).all()
        leaf_dups = [m for m in all_movies if "leafmovie" in m.title.lower()]
        assert len(leaf_dups) == 1
        assert leaf_dups[0].id == leaf_item_id
        assert leaf_dups[0].match_key == "tmdb:123"

    # Scan 4 (truncated at MAX_SCAN_DIRS=1): MUST NOT soft-offline files!
    monkeypatch.setattr("cloudemby.scanner.service.MAX_SCAN_DIRS", 1)
    res4 = await scanner.scan_mount(mount_id, scan_mode="full")
    assert res4.status == "succeeded"
    assert res4.unavailable_files == 0

    async with app.state.session_factory() as session:
        all_mfs = (
            await session.scalars(select(MediaFile).where(MediaFile.drive_account_id == drive_id))
        ).all()
        assert len(all_mfs) == 4
        assert all(mf.is_available is True for mf in all_mfs)


# ── 5. Alembic 0001 -> 0002 Upgrade with PRAGMA foreign_keys=ON & Data ────────


async def test_alembic_0001_to_0002_upgrade_preserves_relational_data_under_fk_on(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "upgrade_0002.db"
    db_url = f"sqlite+aiosqlite:///{db_path}"
    engine = create_async_engine_from_url(db_url)
    try:
        async with engine.begin() as conn:

            def _upgrade_0001(sync_conn: object) -> None:
                alembic_cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
                alembic_cfg.attributes["connection"] = sync_conn
                command.upgrade(alembic_cfg, "0001_initial_schema")

            await conn.run_sync(_upgrade_0001)

        # Insert full relational tree under 0001 schema with PRAGMA foreign_keys=ON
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
                    "VALUES ('d1', 'OL', 'openlist', 'https://ol.example.com', "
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

        # Upgrade 0001 -> 0002 with foreign_keys=ON
        async with engine.begin() as conn:

            def _upgrade_head(sync_conn: object) -> None:
                alembic_cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
                alembic_cfg.attributes["connection"] = sync_conn
                command.upgrade(alembic_cfg, "head")

            await conn.run_sync(_upgrade_head)

        session_factory = async_sessionmaker(
            bind=engine, class_=AsyncSession, expire_on_commit=False
        )
        async with session_factory() as session:
            m = await session.get(LibraryMount, "m1")
            assert m is not None
            assert m.scan_mode == "full"
            assert m.scan_interval_minutes == 0

            st = await session.get(ScanTask, "st1")
            assert st is not None
            assert st.scan_mode == "full"
            assert st.trigger_source == "manual"
            assert st.skipped_dirs == 0

            dd = await session.get(DriveDirectory, "dd1")
            assert dd is not None
            assert dd.dir_path_hash is None
            assert dd.nfo_files_json is None

            mf = await session.get(MediaFile, "f1")
            assert mf is not None and mf.library_mount_id == "m1"
            sub = await session.get(MediaSubtitle, "s1")
            assert sub is not None
            ps = await session.get(UserPlayState, "ps1")
            assert (
                ps is not None
                and ps.position_ticks == 500_000_000
                and ps.last_media_source_id == "f1"
            )

            idx_rows = (
                await session.execute(text("PRAGMA index_list('drive_directories')"))
            ).all()
            assert any(r[1] == "ix_drive_directories_account_path_hash" for r in idx_rows)
    finally:
        await engine.dispose()


# ── 6. ScanScheduler, PATCH Mount, 115 Browse/Mount & PUT Validation ─────────


@respx.mock
async def test_scan_scheduler_and_phase2_admin_endpoints(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    cipher: CredentialCipher = app.state.cipher
    future_exp = (utcnow() + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")

    # Create a 115 drive directly in DB to test browse, mount validation, PUT, and scheduler
    async with app.state.session_factory() as session:
        d115 = DriveAccount(
            name="Sched 115",
            provider_type="115_open",
            base_url=DRIVE_115_API_BASE,
            encrypted_credentials=cipher.encrypt_json(
                {
                    "client_id": "100199990001",
                    "access_token": "tok_sched",
                    "refresh_token": "ref_sched",
                    "expires_at": future_exp,
                    "auth_status": "authorized",
                }
            ),
            rate_limit_qps=1.0,
            is_enabled=True,
        )
        d_disabled = DriveAccount(
            name="Disabled Mock",
            provider_type="mock",
            base_url="mock://disabled",
            encrypted_credentials=cipher.encrypt_json({}),
            is_enabled=False,
        )
        lib = Library(name="115 Lib", collection_type="movies")
        session.add_all([d115, d_disabled, lib])
        await session.commit()
        d115_id, d_dis_id, lib_id = d115.id, d_disabled.id, lib.id

    try:
        # PUT /drives/{id} validation for 115_open
        bad_ptype = await async_client.put(
            f"/api/admin/drives/{d115_id}",
            headers=admin_headers,
            json={"provider_type": "openlist"},
        )
        assert bad_ptype.status_code == 400

        bad_qps = await async_client.put(
            f"/api/admin/drives/{d115_id}",
            headers=admin_headers,
            json={"rate_limit_qps": 10.0},
        )
        assert bad_qps.status_code == 400

        ok_upd = await async_client.put(
            f"/api/admin/drives/{d115_id}",
            headers=admin_headers,
            json={"name": "Sched 115 Renamed", "rate_limit_qps": 2.0, "is_enabled": True},
        )
        assert ok_upd.status_code == 200
        assert ok_upd.json()["name"] == "Sched 115 Renamed"
        assert ok_upd.json()["rate_limit_qps"] == 2.0

        # Browse 115: non-root without external_id -> 400; root defaults external_id="0"
        bad_browse = await async_client.get(
            f"/api/admin/drives/{d115_id}/browse",
            params={"path": "/Movies"},
            headers=admin_headers,
        )
        assert bad_browse.status_code == 400

        respx.get(f"{DRIVE_115_API_BASE}/open/ufile/files").mock(
            return_value=httpx.Response(
                200,
                json={
                    "state": True,
                    "code": 0,
                    "count": 1,
                    "data": [{"fid": "284910", "fn": "Movies", "fc": "0", "upt": 1735000000}],
                },
            )
        )
        ok_browse = await async_client.get(
            f"/api/admin/drives/{d115_id}/browse",
            params={"path": "/"},
            headers=admin_headers,
        )
        assert ok_browse.status_code == 200
        b_data = ok_browse.json()
        assert b_data["external_id"] == "0"
        assert b_data["parent_external_id"] is None
        assert b_data["entries"][0]["external_id"] == "284910"

        # Mount 115: non-root without cid -> 400
        bad_mount = await async_client.post(
            f"/api/admin/libraries/{lib_id}/mounts",
            headers=admin_headers,
            json={
                "drive_account_id": d115_id,
                "root_external_id": "/",
                "root_path": "/Movies",
                "scan_mode": "incremental",
                "scan_interval_minutes": 60,
            },
        )
        assert bad_mount.status_code == 400

        m_a = await async_client.post(
            f"/api/admin/libraries/{lib_id}/mounts",
            headers=admin_headers,
            json={
                "drive_account_id": d115_id,
                "root_external_id": "284910",
                "root_path": "/Movies",
                "scan_mode": "incremental",
                "scan_interval_minutes": 60,
            },
        )
        assert m_a.status_code == 201
        mount_a_id = m_a.json()["id"]
        assert m_a.json()["scan_mode"] == "incremental"
        assert m_a.json()["scan_interval_minutes"] == 60
        assert m_a.json()["next_scheduled_scan_at"] is not None

        # Duplicate cid on same 115 drive -> 409
        dup_cid = await async_client.post(
            f"/api/admin/libraries/{lib_id}/mounts",
            headers=admin_headers,
            json={
                "drive_account_id": d115_id,
                "root_external_id": "284910",
                "root_path": "/OtherMovies",
            },
        )
        assert dup_cid.status_code == 409

        # Second non-overlapping mount on same 115 drive
        m_b = await async_client.post(
            f"/api/admin/libraries/{lib_id}/mounts",
            headers=admin_headers,
            json={
                "drive_account_id": d115_id,
                "root_external_id": "284999",
                "root_path": "/Anime",
                "scan_mode": "full",
                "scan_interval_minutes": 15,
            },
        )
        assert m_b.status_code == 201
        mount_b_id = m_b.json()["id"]

        # PATCH /api/admin/mounts/{id}
        patch_resp = await async_client.patch(
            f"/api/admin/mounts/{mount_a_id}",
            headers=admin_headers,
            json={"scan_mode": "full", "scan_interval_minutes": 0},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["scan_mode"] == "full"
        assert patch_resp.json()["scan_interval_minutes"] == 0
        assert patch_resp.json()["next_scheduled_scan_at"] is None

        patch_back = await async_client.patch(
            f"/api/admin/mounts/{mount_a_id}",
            headers=admin_headers,
            json={"scan_mode": "incremental", "scan_interval_minutes": 15},
        )
        assert patch_back.status_code == 200
        assert patch_back.json()["next_scheduled_scan_at"] is not None

        # Disabled drive mount must be skipped by scheduler
        async with app.state.session_factory() as session:
            m_dis = LibraryMount(
                library_id=lib_id,
                drive_account_id=d_dis_id,
                root_external_id="/",
                root_path="/",
                scan_mode="incremental",
                scan_interval_minutes=15,
            )
            session.add(m_dis)
            # Mark mount_a as having failed 5 minutes ago -> must wait >= 15 min cooldown!
            ma_row = await session.get(LibraryMount, mount_a_id)
            mb_row = await session.get(LibraryMount, mount_b_id)
            assert ma_row is not None and mb_row is not None
            base_now = utcnow()
            ma_row.last_scanned_at = base_now - timedelta(minutes=20)
            mb_row.last_scanned_at = base_now - timedelta(minutes=20)
            failed_task = ScanTask(
                library_mount_id=mount_a_id,
                status="failed",
                scan_mode="incremental",
                trigger_source="scheduled",
                started_at=base_now - timedelta(minutes=6),
                finished_at=base_now - timedelta(minutes=5),
            )
            session.add(failed_task)
            await session.commit()
            m_dis_id = m_dis.id

        # Mock list_directory for scheduler runs
        respx.get(f"{DRIVE_115_API_BASE}/open/ufile/files").mock(
            return_value=httpx.Response(
                200, json={"state": True, "code": 0, "count": 0, "data": []}
            )
        )
        scheduler = ScanScheduler(
            app.state.session_factory,
            app.state.scanner_service,
            background_tasks=app.state.background_tasks,
        )

        # At base_now: mount_a is in 15m failure cooldown (only 5m since failure),
        # mount_b IS due -> runs mount_b only (and disabled m_dis is skipped).
        tasks_1 = await scheduler.run_once(now=base_now)
        assert len(tasks_1) == 1
        if app.state.background_tasks:
            await asyncio.gather(*list(app.state.background_tasks))

        async with app.state.session_factory() as session:
            t1 = await session.get(ScanTask, tasks_1[0])
            assert t1 is not None
            assert t1.library_mount_id == mount_b_id
            assert t1.trigger_source == "scheduled"
            assert t1.scan_mode == "full"

        # Per-drive concurrency guard: both mounts due at base_now + 20m -> ONLY 1 spawns!
        tasks_2 = await scheduler.run_once(now=base_now + timedelta(minutes=20))
        assert len(tasks_2) == 1
        if app.state.background_tasks:
            await asyncio.gather(*list(app.state.background_tasks))

        # Verify disabled drive mount never got a task
        async with app.state.session_factory() as session:
            dis_task = await session.scalar(
                select(ScanTask).where(ScanTask.library_mount_id == m_dis_id)
            )
            assert dis_task is None

        # Verify scan endpoint accepts optional { "scan_mode": "full" | "incremental" }
        manual_scan = await async_client.post(
            f"/api/admin/mounts/{mount_a_id}/scan",
            headers=admin_headers,
            json={"scan_mode": "full"},
        )
        assert manual_scan.status_code == 200
        assert manual_scan.json()["scan_mode"] == "full"
        assert manual_scan.json()["trigger_source"] == "manual"
        if app.state.background_tasks:
            await asyncio.gather(*list(app.state.background_tasks))
    finally:
        remove_drive_runtime_state(d115_id)


# ── 7. Phase 2 Review Regressions (B1, B2, H1, M1, L1, L2) ───────────────────


@respx.mock
async def test_115_expired_drive_browse_returns_424_and_slash_normalization(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    cipher: CredentialCipher = app.state.cipher
    future_exp = (utcnow() + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    async with app.state.session_factory() as session:
        expired_drive = DriveAccount(
            name="115 Reauth Drive",
            provider_type="115_open",
            base_url=DRIVE_115_API_BASE,
            encrypted_credentials=cipher.encrypt_json(
                {
                    "client_id": "100199990002",
                    "access_token": "",
                    "refresh_token": "",
                    "auth_status": "reauth_required",
                }
            ),
            rate_limit_qps=1.0,
            is_enabled=True,
        )
        ok_drive = DriveAccount(
            name="115 Valid Drive",
            provider_type="115_open",
            base_url=DRIVE_115_API_BASE,
            encrypted_credentials=cipher.encrypt_json(
                {
                    "client_id": "100199990003",
                    "access_token": "tok_ok_norm",
                    "refresh_token": "ref_ok_norm",
                    "expires_at": future_exp,
                    "auth_status": "authorized",
                }
            ),
            rate_limit_qps=2.0,
            is_enabled=True,
        )
        session.add_all([expired_drive, ok_drive])
        await session.commit()
        exp_id, ok_id = expired_drive.id, ok_drive.id

    try:
        resp_424 = await async_client.get(
            f"/api/admin/drives/{exp_id}/browse",
            headers=admin_headers,
        )
        assert resp_424.status_code == 424
        assert "网盘授权已失效" in resp_424.json()["detail"]

        # L2: browse_drive root external_id="/" normalizes to "0"; non-root "/" -> 400
        respx.get(f"{DRIVE_115_API_BASE}/open/ufile/files").mock(
            return_value=httpx.Response(
                200, json={"state": True, "code": 0, "count": 0, "data": []}
            )
        )
        root_slash = await async_client.get(
            f"/api/admin/drives/{ok_id}/browse",
            params={"path": "/", "external_id": "/"},
            headers=admin_headers,
        )
        assert root_slash.status_code == 200
        assert root_slash.json()["external_id"] == "0"

        non_root_slash = await async_client.get(
            f"/api/admin/drives/{ok_id}/browse",
            params={"path": "/Movies", "external_id": "/"},
            headers=admin_headers,
        )
        assert non_root_slash.status_code == 400
    finally:
        remove_drive_runtime_state(exp_id)
        remove_drive_runtime_state(ok_id)


@respx.mock
async def test_115_refresh_caller_a_cancelled_caller_b_reuses_singleflight(
    app: FastAPI,
) -> None:
    cipher: CredentialCipher = app.state.cipher
    past_exp = (utcnow() - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    async with app.state.session_factory() as session:
        drive = DriveAccount(
            name="115 Singleflight Drive",
            provider_type="115_open",
            base_url=DRIVE_115_API_BASE,
            encrypted_credentials=cipher.encrypt_json(
                {
                    "client_id": "100188886666",
                    "access_token": "acc_old_sf",
                    "refresh_token": "ref_old_sf",
                    "expires_at": past_exp,
                    "auth_status": "authorized",
                }
            ),
            rate_limit_qps=5.0,
            is_enabled=True,
        )
        session.add(drive)
        await session.commit()
        drive_id = drive.id

    refresh_started = asyncio.Event()
    allow_refresh_return = asyncio.Event()
    refresh_calls = 0

    async def _slow_refresh(_request: httpx.Request) -> httpx.Response:
        nonlocal refresh_calls
        refresh_calls += 1
        refresh_started.set()
        await allow_refresh_return.wait()
        return httpx.Response(
            200,
            json={
                "state": True,
                "code": 0,
                "data": {
                    "access_token": "acc_new_sf",
                    "refresh_token": "ref_new_sf",
                    "expires_in": 7200,
                },
            },
        )

    def _files_handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization") == "Bearer acc_new_sf":
            return httpx.Response(200, json={"state": True, "code": 0, "count": 0, "data": []})
        return httpx.Response(200, json={"state": False, "code": 40140125})

    respx.post(f"{DRIVE_115_PASSPORT_BASE}/open/refreshToken").mock(side_effect=_slow_refresh)
    respx.get(f"{DRIVE_115_API_BASE}/open/ufile/files").mock(side_effect=_files_handler)

    try:
        p_a = await create_managed_provider(app.state.session_factory, cipher, drive_id)
        p_b = await create_managed_provider(app.state.session_factory, cipher, drive_id)
        try:
            task_a = asyncio.create_task(p_a.list_directory(DriveDirRef("0", "/")))
            await refresh_started.wait()
            task_a.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task_a
        finally:
            await p_a.aclose()

        # Caller B arrives immediately while Caller A's shielded refresh is still in flight
        try:
            task_b = asyncio.create_task(p_b.list_directory(DriveDirRef("0", "/")))
            await asyncio.sleep(0.02)
            assert refresh_calls == 1
            allow_refresh_return.set()
            entries = await task_b
            assert entries == []
            assert refresh_calls == 1
            assert p_b._access_token == "acc_new_sf"  # type: ignore[attr-defined]
        finally:
            await p_b.aclose()

        async with app.state.session_factory() as session:
            reloaded = await session.get(DriveAccount, drive_id)
            assert reloaded is not None
            creds = cipher.decrypt_json(reloaded.encrypted_credentials)
            assert creds["access_token"] == "acc_new_sf"
            assert creds["refresh_token"] == "ref_new_sf"
            assert creds["auth_status"] == "authorized"
    finally:
        remove_drive_runtime_state(drive_id)


@respx.mock
async def test_115_stale_instance_40140116_preserves_newer_db_credentials(
    app: FastAPI,
) -> None:
    cipher: CredentialCipher = app.state.cipher
    future_exp = (utcnow() + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    async with app.state.session_factory() as session:
        drive = DriveAccount(
            name="115 Stale Instance Drive",
            provider_type="115_open",
            base_url=DRIVE_115_API_BASE,
            encrypted_credentials=cipher.encrypt_json(
                {
                    "client_id": "100188885555",
                    "access_token": "acc_stale_inst",
                    "refresh_token": "ref_stale_inst",
                    "expires_at": future_exp,
                    "auth_status": "authorized",
                }
            ),
            rate_limit_qps=5.0,
            is_enabled=True,
        )
        session.add(drive)
        await session.commit()
        drive_id = drive.id

    try:
        p_old = await create_managed_provider(app.state.session_factory, cipher, drive_id)

        # Simulate newer credentials persisted by another worker/reauth
        async with app.state.session_factory() as session:
            acc = await session.get(DriveAccount, drive_id)
            assert acc is not None
            acc.encrypted_credentials = cipher.encrypt_json(
                {
                    "client_id": "100188885555",
                    "access_token": "acc_newer_db",
                    "refresh_token": "ref_newer_db",
                    "expires_at": future_exp,
                    "auth_status": "authorized",
                }
            )
            await session.commit()

        def _files_handler(request: httpx.Request) -> httpx.Response:
            if request.headers.get("authorization") == "Bearer acc_stale_inst":
                return httpx.Response(
                    200, json={"state": False, "code": 40140116, "message": "stale revoked"}
                )
            if request.headers.get("authorization") == "Bearer acc_newer_db":
                return httpx.Response(200, json={"state": True, "code": 0, "count": 0, "data": []})
            return httpx.Response(401, json={"state": False, "code": 40140116})

        respx.get(f"{DRIVE_115_API_BASE}/open/ufile/files").mock(side_effect=_files_handler)

        try:
            with pytest.raises(DriveError) as exc_info:
                await p_old.list_directory(DriveDirRef("0", "/"))
            assert exc_info.value.status_code == 401

            # DB credentials MUST NOT be wiped or overwritten with reauth_required
            async with app.state.session_factory() as session:
                reloaded = await session.get(DriveAccount, drive_id)
                assert reloaded is not None
                creds = cipher.decrypt_json(reloaded.encrypted_credentials)
                assert creds["auth_status"] == "authorized"
                assert creds["access_token"] == "acc_newer_db"
                assert creds["refresh_token"] == "ref_newer_db"

            # Old instance synced newer tokens into memory and succeeds on next call
            assert await p_old.list_directory(DriveDirRef("0", "/")) == []
        finally:
            await p_old.aclose()
    finally:
        remove_drive_runtime_state(drive_id)


@respx.mock
async def test_115_oauth_concurrent_cancel_quota_and_scheduler_skips_reauth(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    cipher: CredentialCipher = app.state.cipher

    # Part A: concurrent cancel_session during poll_status exchange MUST NOT persist DriveAccount
    exchange_started = asyncio.Event()
    allow_exchange = asyncio.Event()

    respx.post(f"{DRIVE_115_PASSPORT_BASE}/open/authDeviceCode").mock(
        return_value=httpx.Response(
            200,
            json={
                "state": 1,
                "code": 0,
                "data": {
                    "uid": "uid_cancel_race",
                    "time": 1735488000,
                    "sign": "sign_cancel_race",
                    "qrcode": "https://115.com/scan/cancel-race",
                },
            },
        )
    )
    respx.get(f"{DRIVE_115_QRCODE_BASE}/get/status/").mock(
        return_value=httpx.Response(200, json={"state": 1, "code": 0, "data": {"status": 2}})
    )

    async def _slow_token_exchange(_request: httpx.Request) -> httpx.Response:
        exchange_started.set()
        await allow_exchange.wait()
        return httpx.Response(
            200,
            json={
                "state": 1,
                "code": 0,
                "data": {
                    "access_token": "acc_should_not_persist",
                    "refresh_token": "ref_should_not_persist",
                    "expires_in": 7200,
                },
            },
        )

    respx.post(f"{DRIVE_115_PASSPORT_BASE}/open/deviceCodeToToken").mock(
        side_effect=_slow_token_exchange
    )

    async with httpx.AsyncClient() as test_http:
        mgr = Drive115OAuthManager(http_client=test_http)
        started = await mgr.start_auth(
            admin_user_id="admin-race",
            client_id="100199990009",
            drive_id=None,
            name="Should Not Persist 115",
            rate_limit_qps=1.0,
        )
        poll_task = asyncio.create_task(
            mgr.poll_status(
                session_id=started.session_id,
                admin_user_id="admin-race",
                session_factory=app.state.session_factory,
                cipher=cipher,
                playback_service=app.state.playback_service,
            )
        )
        await exchange_started.wait()
        assert mgr.cancel_session(session_id=started.session_id, admin_user_id="admin-race") is True
        allow_exchange.set()
        poll_res = await poll_task
        assert poll_res.status == "canceled"
        assert poll_res.drive_dict is None

        async with app.state.session_factory() as session:
            persisted = await session.scalar(
                select(DriveAccount).where(DriveAccount.name == "Should Not Persist 115")
            )
            assert persisted is None

        # Part B: 8 concurrent start_auth calls strictly capped at 5 (3 get 429)
        allow_device_code = asyncio.Event()
        device_code_entered = 0

        async def _gated_device_code(_request: httpx.Request) -> httpx.Response:
            nonlocal device_code_entered
            device_code_entered += 1
            await allow_device_code.wait()
            return httpx.Response(
                200,
                json={
                    "state": 1,
                    "code": 0,
                    "data": {
                        "uid": f"uid_conc_{device_code_entered}",
                        "time": 1735488000,
                        "sign": "sign_conc",
                        "qrcode": "https://115.com/scan/conc",
                    },
                },
            )

        respx.post(f"{DRIVE_115_PASSPORT_BASE}/open/authDeviceCode").mock(
            side_effect=_gated_device_code
        )
        tasks = [
            asyncio.create_task(
                mgr.start_auth(
                    admin_user_id="admin-quota",
                    client_id="100199990009",
                    drive_id=None,
                    name=f"Quota {i}",
                    rate_limit_qps=1.0,
                )
            )
            for i in range(8)
        ]
        await asyncio.sleep(0.02)
        allow_device_code.set()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        succeeded = [r for r in results if not isinstance(r, BaseException)]
        rejected = [r for r in results if isinstance(r, Drive115OAuthError)]
        assert len(succeeded) == 5
        assert len(rejected) == 3
        assert all(exc.status_code == 429 for exc in rejected)

    # Part C: ScanScheduler skips reauth_required 115 mounts, orders by due_at ASC,
    # and delete_mount cleans up ScannerService._mount_locks (L1).
    now = utcnow()
    async with app.state.session_factory() as session:
        d_reauth = DriveAccount(
            name="115 Reauth Sched",
            provider_type="115_open",
            base_url=DRIVE_115_API_BASE,
            encrypted_credentials=cipher.encrypt_json(
                {
                    "client_id": "100199990010",
                    "access_token": "",
                    "refresh_token": "",
                    "auth_status": "reauth_required",
                }
            ),
            rate_limit_qps=1.0,
            is_enabled=True,
        )
        d_mock = DriveAccount(
            name="Mock Fair Sched",
            provider_type="mock",
            base_url="mock://fair",
            encrypted_credentials=cipher.encrypt_json({}),
            is_enabled=True,
        )
        lib = Library(name="Fair Lib", collection_type="movies")
        session.add_all([d_reauth, d_mock, lib])
        await session.flush()

        m_reauth = LibraryMount(
            library_id=lib.id,
            drive_account_id=d_reauth.id,
            root_external_id="0",
            root_path="/",
            scan_mode="incremental",
            scan_interval_minutes=15,
        )
        m_later = LibraryMount(
            library_id=lib.id,
            drive_account_id=d_mock.id,
            root_external_id="/Movies",
            root_path="/Movies",
            scan_mode="full",
            scan_interval_minutes=15,
            last_scanned_at=now - timedelta(minutes=20),  # due at now - 5m
        )
        m_earlier = LibraryMount(
            library_id=lib.id,
            drive_account_id=d_mock.id,
            root_external_id="/Anime",
            root_path="/Anime",
            scan_mode="full",
            scan_interval_minutes=15,
            last_scanned_at=now - timedelta(minutes=40),  # due at now - 25m
        )
        session.add_all([m_reauth, m_later, m_earlier])
        await session.commit()
        m_reauth_id, m_earlier_id, d_reauth_id, d_mock_id = (
            m_reauth.id,
            m_earlier.id,
            d_reauth.id,
            d_mock.id,
        )

    try:
        scheduler = ScanScheduler(
            app.state.session_factory,
            app.state.scanner_service,
            background_tasks=app.state.background_tasks,
        )
        spawned = await scheduler.run_once(now=now)
        if app.state.background_tasks:
            await asyncio.gather(*list(app.state.background_tasks))

        assert len(spawned) == 1
        async with app.state.session_factory() as session:
            reauth_task = await session.scalar(
                select(ScanTask).where(ScanTask.library_mount_id == m_reauth_id)
            )
            assert reauth_task is None
            chosen_task = await session.get(ScanTask, spawned[0])
            assert chosen_task is not None
            assert chosen_task.library_mount_id == m_earlier_id

        # L1: mount lock created during scan is forgotten when mount is deleted
        assert m_earlier_id in app.state.scanner_service._mount_locks
        del_mount = await async_client.delete(
            f"/api/admin/mounts/{m_earlier_id}", headers=admin_headers
        )
        assert del_mount.status_code == 200
        assert m_earlier_id not in app.state.scanner_service._mount_locks
    finally:
        remove_drive_runtime_state(d_reauth_id)
        remove_drive_runtime_state(d_mock_id)
