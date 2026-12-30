"""Admin REST API contract, security isolation, console static routing, and TS alignment tests."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import respx
from conftest import EmbySession
from fastapi import FastAPI

PROJECT_ROOT = Path(__file__).resolve().parents[1]


async def test_admin_security_isolation(
    async_client: httpx.AsyncClient,
    admin_token: str,
    emby_session: EmbySession,
) -> None:
    # Emby-scoped token MUST be rejected by /api/admin/*
    r_emby_bearer = await async_client.get(
        "/api/admin/dashboard",
        headers={"Authorization": f"Bearer {emby_session.token}"},
    )
    assert r_emby_bearer.status_code in (401, 403)

    # Admin token passed via query ?api_key= MUST be rejected
    r_query_key = await async_client.get(
        "/api/admin/dashboard",
        params={"api_key": admin_token},
    )
    assert r_query_key.status_code in (401, 403)

    # Non-admin user cannot login to or access admin console
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    create_resp = await async_client.post(
        "/api/admin/users",
        headers=admin_headers,
        json={"username": "regular", "password": "RegularUser123!", "is_admin": False},
    )
    assert create_resp.status_code == 201

    login_resp = await async_client.post(
        "/api/admin/auth/login",
        json={"username": "regular", "password": "RegularUser123!"},
    )
    assert login_resp.status_code in (401, 403)


@respx.mock
async def test_admin_full_contract_crud_drives_libraries_media_users_settings(
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    # Health & Auth info/me
    health = await async_client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["db_backend"] == "sqlite"

    auth_info = await async_client.get("/api/admin/auth/info")
    assert auth_info.status_code == 200
    assert "server_id" in auth_info.json()

    me = await async_client.get("/api/admin/auth/me", headers=admin_headers)
    assert me.status_code == 200
    assert me.json()["is_admin"] is True

    # Dashboard (initially hit_rate is null when hits + misses == 0)
    dash = (await async_client.get("/api/admin/dashboard", headers=admin_headers)).json()
    assert dash["counts"]["movies"] == 1
    assert dash["counts"]["series"] == 1
    assert dash["cache"]["hit_rate"] is None

    # Mock OpenList upstream for unsaved test & browse
    ol_base = "http://ol-admin.example.local:5244"
    respx.get(f"{ol_base}/api/me").mock(
        return_value=httpx.Response(200, json={"code": 200, "data": {"username": "tester"}})
    )
    def _ol_list_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if body.get("path") == "/":
            return httpx.Response(
                200,
                json={
                    "code": 200,
                    "data": {
                        "total": 1,
                        "content": [{"id": "d1", "name": "Movies", "is_dir": True, "size": 0}],
                    },
                },
            )
        return httpx.Response(
            200,
            json={"code": 200, "data": {"total": 0, "content": None}},
        )

    respx.post(f"{ol_base}/api/fs/list").mock(side_effect=_ol_list_handler)

    # Unsaved drive connection test
    unsaved_test = await async_client.post(
        "/api/admin/drives/test",
        headers=admin_headers,
        json={
            "provider_type": "openlist",
            "base_url": ol_base,
            "auth_mode": "token",
            "token": "secret-tok-9f2a",
        },
    )
    assert unsaved_test.status_code == 200
    assert unsaved_test.json()["ok"] is True

    # Create drive -> credentials masked, plaintext never returned
    create_drive = await async_client.post(
        "/api/admin/drives",
        headers=admin_headers,
        json={
            "name": "My OpenList",
            "provider_type": "openlist",
            "base_url": ol_base,
            "public_base_url": "https://pan.example.com",
            "auth_mode": "token",
            "token": "secret-tok-9f2a",
            "rate_limit_qps": 3.0,
            "is_enabled": True,
        },
    )
    assert create_drive.status_code == 201
    drive = create_drive.json()
    drive_id = drive["id"]
    assert drive["has_credentials"] is True
    assert drive["credential_mask"] == "••••9f2a"
    assert "secret-tok-9f2a" not in create_drive.text

    # Update drive leaving token blank preserves ciphertext; explicit null clears public_base_url
    upd_drive = await async_client.put(
        f"/api/admin/drives/{drive_id}",
        headers=admin_headers,
        json={"name": "My OpenList Renamed", "public_base_url": None},
    )
    assert upd_drive.status_code == 200
    assert upd_drive.json()["name"] == "My OpenList Renamed"
    assert upd_drive.json()["has_credentials"] is True
    assert upd_drive.json()["credential_mask"] == "••••9f2a"
    assert upd_drive.json()["public_base_url"] is None

    # Test saved drive & browse remote directory
    saved_test = await async_client.post(
        f"/api/admin/drives/{drive_id}/test", headers=admin_headers
    )
    assert saved_test.status_code == 200
    assert saved_test.json()["ok"] is True

    browse = await async_client.get(
        f"/api/admin/drives/{drive_id}/browse",
        params={"path": "/"},
        headers=admin_headers,
    )
    assert browse.status_code == 200
    assert browse.json()["entries"][0]["name"] == "Movies"

    # Libraries & Mounts: overlapping path must return 409 Conflict
    lib_resp = await async_client.post(
        "/api/admin/libraries",
        headers=admin_headers,
        json={"name": "OL Movies", "collection_type": "movies", "sort_order": 5},
    )
    assert lib_resp.status_code == 201
    lib_id = lib_resp.json()["id"]

    m1 = await async_client.post(
        f"/api/admin/libraries/{lib_id}/mounts",
        headers=admin_headers,
        json={"drive_account_id": drive_id, "root_external_id": "/Movies", "root_path": "/Movies"},
    )
    assert m1.status_code == 201
    mount_id = m1.json()["id"]

    m_overlap = await async_client.post(
        f"/api/admin/libraries/{lib_id}/mounts",
        headers=admin_headers,
        json={
            "drive_account_id": drive_id,
            "root_external_id": "/Movies/4K",
            "root_path": "/Movies/4K",
        },
    )
    assert m_overlap.status_code == 409

    # Trigger mount scan and poll task until terminal state
    scan_resp = await async_client.post(f"/api/admin/mounts/{mount_id}/scan", headers=admin_headers)
    assert scan_resp.status_code == 200
    task_id = scan_resp.json()["id"]

    final_task: dict[str, Any] = {}
    for _ in range(30):
        poll = await async_client.get(f"/api/admin/scan-tasks/{task_id}", headers=admin_headers)
        assert poll.status_code == 200
        final_task = poll.json()
        if final_task["status"] in ("succeeded", "failed"):
            break
        await asyncio.sleep(0.05)
    assert final_task["status"] == "succeeded"

    # Cleanup mount, library, and drive
    assert (
        await async_client.delete(f"/api/admin/mounts/{mount_id}", headers=admin_headers)
    ).status_code == 200
    assert (
        await async_client.delete(f"/api/admin/libraries/{lib_id}", headers=admin_headers)
    ).status_code == 200
    assert (
        await async_client.delete(f"/api/admin/drives/{drive_id}", headers=admin_headers)
    ).status_code == 200

    # Media list & multi-source detail
    media_list = await async_client.get(
        "/api/admin/media",
        params={"multi_source_only": "true"},
        headers=admin_headers,
    )
    assert media_list.status_code == 200
    assert media_list.json()["total"] == 1
    bbb_id = media_list.json()["items"][0]["id"]

    media_detail = await async_client.get(f"/api/admin/media/{bbb_id}", headers=admin_headers)
    assert media_detail.status_code == 200
    assert len(media_detail.json()["media_files"]) == 2

    # Users & Sessions self-protection + last admin protection
    users = (await async_client.get("/api/admin/users", headers=admin_headers)).json()["items"]
    admin_user_id = me.json()["id"]
    assert len(users) == 1
    assert (
        await async_client.patch(
            f"/api/admin/users/{admin_user_id}",
            headers=admin_headers,
            json={"is_active": False},
        )
    ).status_code == 400
    assert (
        await async_client.delete(f"/api/admin/users/{admin_user_id}", headers=admin_headers)
    ).status_code == 400

    sessions = (await async_client.get("/api/admin/sessions", headers=admin_headers)).json()[
        "items"
    ]
    current_sess = next(s for s in sessions if s["is_current"])
    assert (
        await async_client.delete(
            f"/api/admin/sessions/{current_sess['id']}",
            headers=admin_headers,
        )
    ).status_code == 400

    # Settings TTL validation (422 out of 900..1800) & hot reload of TTL + mock_stream_url
    bad_ttl = await async_client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={
            "server_name": "Bad",
            "enable_public_users": True,
            "mock_stream_url": "https://cdn.example.com/new.mp4",
            "redirect_cache_ttl": 60,
        },
    )
    assert bad_ttl.status_code == 422

    new_mock_url = "https://cdn.example.com/hot-reloaded.mp4"
    good_settings = await async_client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={
            "server_name": "Hot CloudEmby",
            "enable_public_users": True,
            "mock_stream_url": new_mock_url,
            "redirect_cache_ttl": 1500,
        },
    )
    assert good_settings.status_code == 200
    assert good_settings.json()["redirect_cache_ttl"] == 1500

    # Verify new mock_stream_url takes effect immediately on Emby 302 redirect
    emby_login = (
        await async_client.post(
            "/emby/Users/AuthenticateByName",
            json={"Username": "admin", "Pw": "TestAdminPass123!"},
        )
    ).json()
    redir = await async_client.get(
        f"/emby/Videos/{bbb_id}/stream.mkv",
        headers={"X-Emby-Token": emby_login["AccessToken"]},
    )
    assert redir.status_code == 302
    assert redir.headers["location"] == new_mock_url

    # Dashboard reflects hot-reloaded TTL
    dash2 = (await async_client.get("/api/admin/dashboard", headers=admin_headers)).json()
    assert dash2["cache"]["ttl_seconds"] == 1500

    # Logout revokes current admin token
    logout = await async_client.post("/api/admin/auth/logout", headers=admin_headers)
    assert logout.status_code == 200
    assert (await async_client.get("/api/admin/auth/me", headers=admin_headers)).status_code == 401


async def test_console_static_spa_routing_and_missing_asset_404(
    async_client: httpx.AsyncClient,
) -> None:
    r_redir = await async_client.get("/console")
    assert r_redir.status_code == 302
    assert r_redir.headers["location"] == "/console/"

    r_idx = await async_client.get("/console/")
    assert r_idx.status_code == 200
    assert "text/html" in r_idx.headers["content-type"]
    assert r_idx.headers["cache-control"] == "no-cache"
    assert "console-spa" in r_idx.text

    r_spa = await async_client.get("/console/drives")
    assert r_spa.status_code == 200
    assert "text/html" in r_spa.headers["content-type"]
    assert "console-spa" in r_spa.text

    r_asset = await async_client.get("/console/assets/main.js")
    assert r_asset.status_code == 200
    assert "javascript" in r_asset.headers["content-type"]

    r_missing = await async_client.get("/console/assets/nonexistent.js")
    assert r_missing.status_code == 404


def test_frontend_types_match_backend_openapi_contract(app: FastAPI) -> None:
    """Lock down key frontend TypeScript literal enums & nullability vs backend schemas."""
    ts_types = (PROJECT_ROOT / "web" / "src" / "types" / "admin.ts").read_text(encoding="utf-8")
    assert (
        "export type DriveProviderType = 'mock' | 'openlist' | '115_open' | 'baidu_netdisk';"
        in ts_types
    )
    assert "'baidu_device_oauth'" in ts_types
    assert "'baidu_token'" in ts_types
    assert "library_mount_id: string | null;" in ts_types
    assert "client_name: string | null;" in ts_types
    assert "device_name: string | null;" in ts_types
    assert "device_id: string | null;" in ts_types

    openapi = app.openapi()
    paths = set(openapi["paths"].keys())
    expected_admin_paths = {
        "/health",
        "/api/admin/auth/info",
        "/api/admin/auth/login",
        "/api/admin/auth/me",
        "/api/admin/auth/logout",
        "/api/admin/dashboard",
        "/api/admin/drives",
        "/api/admin/drives/{drive_id}",
        "/api/admin/drives/test",
        "/api/admin/drives/{drive_id}/test",
        "/api/admin/drives/{drive_id}/browse",
        "/api/admin/drives/115/auth/start",
        "/api/admin/drives/115/auth/sessions/{session_id}/status",
        "/api/admin/drives/115/auth/sessions/{session_id}",
        "/api/admin/drives/baidu/auth/start",
        "/api/admin/drives/baidu/auth/sessions/{session_id}/status",
        "/api/admin/drives/baidu/auth/sessions/{session_id}",
        "/api/admin/libraries",
        "/api/admin/libraries/{library_id}",
        "/api/admin/libraries/{library_id}/mounts",
        "/api/admin/mounts/{mount_id}",
        "/api/admin/mounts/{mount_id}/scan",
        "/api/admin/libraries/{library_id}/scan",
        "/api/admin/scan-tasks",
        "/api/admin/scan-tasks/{task_id}",
        "/api/admin/media",
        "/api/admin/media/{item_id}",
        "/api/admin/users",
        "/api/admin/users/{user_id}",
        "/api/admin/users/{user_id}/reset-password",
        "/api/admin/sessions",
        "/api/admin/sessions/{token_id}",
        "/api/admin/settings",
    }
    missing = expected_admin_paths - paths
    assert not missing, f"Missing expected admin API paths in OpenAPI schema: {sorted(missing)}"
