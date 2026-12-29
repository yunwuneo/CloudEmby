"""Shared pytest fixtures creating isolated temp SQLite CloudEmby instances."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from cloudemby.config import Settings, reset_settings_cache
from cloudemby.main import create_app

TEST_ADMIN_USERNAME = "admin"
TEST_ADMIN_PASSWORD = "TestAdminPass123!"
TEST_MOCK_STREAM_URL = "https://cdn.example.com/media/mock-sample.mp4"


@dataclass(slots=True, frozen=True)
class EmbySession:
    """Authenticated Emby client session fixture."""

    token: str
    user_id: str
    server_id: str
    headers: dict[str, str]


@pytest.fixture
def test_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Provide isolated Settings pointing at a tmp_path SQLite DB and cache directory."""
    monkeypatch.setenv("CLOUDEMBY_CONFIG_FILE", str(tmp_path / "nonexistent-config.yaml"))
    reset_settings_cache()
    data_dir = tmp_path / "data"
    db_path = data_dir / "cloudemby.db"
    return Settings(
        server_name="CloudEmby Test",
        data_dir=data_dir,
        database_url=f"sqlite+aiosqlite:///{db_path}",
        enable_public_users=True,
        admin_username=TEST_ADMIN_USERNAME,
        admin_password=TEST_ADMIN_PASSWORD,
        seed_mock=True,
        mock_stream_url=TEST_MOCK_STREAM_URL,
        redirect_cache_ttl=1200,
        cache_max_entries=128,
        asset_cache_max_mb=32,
        enable_scan_scheduler=False,
    )


@pytest.fixture
def fake_web_dist(tmp_path: Path) -> Path:
    """Create a minimal built web console directory for deterministic /console tests."""
    dist = tmp_path / "web_dist"
    assets = dist / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    (dist / "index.html").write_text(
        "<!doctype html><html><head><title>CloudEmby Console</title></head>"
        "<body><div id='root'>console-spa</div></body></html>",
        encoding="utf-8",
    )
    (assets / "main.js").write_text("console.log('cloudemby');", encoding="utf-8")
    (dist / "favicon.svg").write_text(
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'></svg>",
        encoding="utf-8",
    )
    return dist


@pytest_asyncio.fixture
async def app(test_settings: Settings, fake_web_dist: Path) -> AsyncIterator[FastAPI]:
    """Create a full FastAPI app with lifespan executed against isolated storage."""
    application = create_app(
        test_settings,
        run_migrations=True,
        web_dist_dir=fake_web_dist,
    )
    async with application.router.lifespan_context(application):
        yield application


@pytest_asyncio.fixture
async def async_client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """HTTPX AsyncClient connected directly to the ASGI app without following redirects."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://testserver",
        follow_redirects=False,
    ) as client:
        yield client


@pytest_asyncio.fixture
async def admin_token(async_client: httpx.AsyncClient) -> str:
    """Authenticate as bootstrap admin and return raw admin-scoped token."""
    resp = await async_client.post(
        "/api/admin/auth/login",
        json={"username": TEST_ADMIN_USERNAME, "password": TEST_ADMIN_PASSWORD},
    )
    assert resp.status_code == 200, resp.text
    payload: dict[str, Any] = resp.json()
    return str(payload["token"])


@pytest_asyncio.fixture
async def admin_headers(admin_token: str) -> dict[str, str]:
    """Return Bearer Authorization headers for /api/admin/* endpoints."""
    return {"Authorization": f"Bearer {admin_token}"}


@pytest_asyncio.fixture
async def emby_session(async_client: httpx.AsyncClient) -> EmbySession:
    """Authenticate via Emby AuthenticateByName and return token, user_id, and headers."""
    resp = await async_client.post(
        "/emby/Users/AuthenticateByName",
        json={"Username": TEST_ADMIN_USERNAME, "Pw": TEST_ADMIN_PASSWORD},
        headers={
            "X-Emby-Authorization": (
                'MediaBrowser Client="Infuse-Direct", Device="Apple TV", '
                'DeviceId="atv-test-01", Version="8.0.5"'
            )
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    token = str(data["AccessToken"])
    user_id = str(data["User"]["Id"])
    server_id = str(data["ServerId"])
    return EmbySession(
        token=token,
        user_id=user_id,
        server_id=server_id,
        headers={"X-Emby-Token": token},
    )
