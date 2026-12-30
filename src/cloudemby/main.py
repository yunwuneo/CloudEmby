"""FastAPI application factory, lifespan bootstrap, and strict 5-layer routing."""

from __future__ import annotations

import asyncio
import logging
import mimetypes
import os
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    StreamingResponse,
)
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cloudemby import __version__
from cloudemby.admin import admin_router
from cloudemby.config import Settings, get_settings
from cloudemby.core.security import CredentialCipher
from cloudemby.db.models import Base, SystemSetting
from cloudemby.db.session import create_async_engine_from_url
from cloudemby.emby.fallback import emby_allowlist_fallback_router, emby_catchall_router
from cloudemby.emby.routers import emby_router
from cloudemby.emby.routing import mount_case_insensitive_routes
from cloudemby.providers.baidu import BaiduOAuthManager
from cloudemby.providers.drive115 import Drive115OAuthManager
from cloudemby.scanner.scheduler import ScanScheduler
from cloudemby.scanner.seed import seed_initial_data
from cloudemby.scanner.service import ScannerService
from cloudemby.scraper.service import ScraperService
from cloudemby.services.assets import AssetProxyService
from cloudemby.services.auth import AuthService
from cloudemby.services.media import MediaQueryService
from cloudemby.services.playback import PlaybackService

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_WEB_DIST_DIR = _PROJECT_ROOT / "web" / "dist"
_SAFE_MOCK_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_MOCK_MEDIA_CONTENT_TYPES: dict[str, str] = {
    ".mp4": "video/mp4",
    ".mkv": "video/x-matroska",
}
_STREAM_CHUNK_SIZE = 64 * 1024


def _resolve_web_dist_dir(explicit: Path | None = None) -> Path:
    if explicit is not None:
        return explicit
    env_dir = os.environ.get("CLOUDEMBY_WEB_DIST_DIR")
    if env_dir:
        return Path(env_dir)
    cwd_dist = Path.cwd() / "web" / "dist"
    if cwd_dist.is_dir():
        return cwd_dist
    return _DEFAULT_WEB_DIST_DIR


def _resolve_alembic_ini() -> Path | None:
    env_ini = os.environ.get("CLOUDEMBY_ALEMBIC_INI")
    if env_ini:
        candidate = Path(env_ini)
        if candidate.is_file():
            return candidate
    cwd_ini = Path.cwd() / "alembic.ini"
    if cwd_ini.is_file():
        return cwd_ini
    source_ini = _PROJECT_ROOT / "alembic.ini"
    if source_ini.is_file():
        return source_ini
    return None
_CONSOLE_PLACEHOLDER_HTML = """<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>CloudEmby 控制台</title></head>
<body style="font-family:system-ui,sans-serif;background:#0f172a;color:#e2e8f0;padding:48px">
  <h1 style="margin-top:0">CloudEmby 管理控制台尚未构建</h1>
  <p>后端 API 运行正常。请在 <code>web/</code> 执行 <code>npm run build</code>。</p>
  <p>
    <a href="/health" style="color:#38bdf8">/health</a> ·
    <a href="/emby/System/Info/Public" style="color:#38bdf8">/emby/System/Info/Public</a>
  </p>
</body>
</html>
"""


def _resolve_static_child(root: Path, relative_path: str) -> Path | None:
    if not relative_path or ".." in Path(relative_path).parts:
        return None
    root_resolved = root.resolve()
    candidate = (root_resolved / relative_path).resolve()
    if not candidate.is_relative_to(root_resolved):
        return None
    if not candidate.is_file():
        return None
    return candidate


def _resolve_mock_video_file(mock_media_dir: Path, filename: str) -> Path | None:
    if not filename or filename in {".", ".."} or not _SAFE_MOCK_FILENAME_RE.match(filename):
        return None
    videos_dir = (mock_media_dir / "videos").resolve()
    candidate = (videos_dir / filename).resolve()
    if not candidate.is_relative_to(videos_dir) or not candidate.is_file():
        return None
    return candidate


def _parse_byte_range(range_header: str, total_size: int) -> tuple[int, int] | None:
    """Parse a single RFC 7233 `Range: bytes=...` header; return None if unsatisfiable."""
    if total_size <= 0:
        return None
    cleaned = range_header.strip()
    if not cleaned.lower().startswith("bytes="):
        return None
    spec = cleaned[6:].strip()
    if not spec or "," in spec or "-" not in spec:
        return None
    start_str, end_str = spec.split("-", 1)
    start_str = start_str.strip()
    end_str = end_str.strip()
    try:
        if not start_str:
            # Suffix range: bytes=-suffix
            if not end_str:
                return None
            suffix = int(end_str)
            if suffix <= 0:
                return None
            start = max(0, total_size - suffix)
            end = total_size - 1
            return start, end
        start = int(start_str)
        if start < 0 or start >= total_size:
            return None
        if not end_str:
            return start, total_size - 1
        end = int(end_str)
        if end < start:
            return None
        return start, min(end, total_size - 1)
    except ValueError:
        return None


def _iter_file_range(path: Path, start: int, end: int) -> Any:
    remaining = end - start + 1
    with path.open("rb") as fh:
        fh.seek(start)
        while remaining > 0:
            chunk = fh.read(min(_STREAM_CHUNK_SIZE, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def _ensure_schema_sync(connection: Any) -> None:
    """Ensure DB schema exists cleanly (prefer Alembic head when alembic.ini exists)."""
    alembic_ini = _resolve_alembic_ini()
    if alembic_ini is not None:
        try:
            from alembic import command
            from alembic.config import Config

            alembic_cfg = Config(str(alembic_ini))
            alembic_cfg.attributes["connection"] = connection
            command.upgrade(alembic_cfg, "head")
            return
        except Exception:
            logger.warning(
                "Alembic upgrade failed inside lifespan; falling back to metadata.create_all",
                exc_info=True,
            )
            if connection.in_transaction():
                connection.rollback()
    Base.metadata.create_all(connection)
    if connection.in_transaction():
        connection.commit()


def create_app(
    settings: Settings | None = None,
    *,
    run_migrations: bool = True,
    web_dist_dir: Path | None = None,
) -> FastAPI:
    """Create and configure the CloudEmby FastAPI application."""
    runtime_settings = settings or get_settings()
    dist_dir = _resolve_web_dist_dir(web_dist_dir)
    mock_media_dir = runtime_settings.resolve_mock_media_dir()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        runtime_settings.ensure_data_dirs()
        cipher = CredentialCipher(
            runtime_settings.secret_key,
            key_file=runtime_settings.secret_key_path,
        )
        engine = create_async_engine_from_url(runtime_settings.database_url)
        session_factory = async_sessionmaker(
            bind=engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )

        if run_migrations:
            async with engine.connect() as conn:
                await conn.run_sync(_ensure_schema_sync)

        auth_service = AuthService()
        media_service = MediaQueryService()
        playback_service = PlaybackService(
            session_factory,
            cipher,
            redirect_cache_ttl=runtime_settings.redirect_cache_ttl,
            cache_max_entries=runtime_settings.cache_max_entries,
            mock_stream_url=runtime_settings.mock_stream_url,
        )
        asset_service = AssetProxyService(
            session_factory,
            cipher,
            poster_cache_dir=runtime_settings.poster_cache_dir,
            subtitle_cache_dir=runtime_settings.subtitle_cache_dir,
            asset_cache_max_mb=runtime_settings.asset_cache_max_mb,
            mock_stream_url=runtime_settings.mock_stream_url,
            mock_media_dir=mock_media_dir,
        )
        scanner_service = ScannerService(
            session_factory,
            cipher,
            mock_stream_url=runtime_settings.mock_stream_url,
        )
        oauth_115_manager = Drive115OAuthManager()
        oauth_baidu_manager = BaiduOAuthManager()
        proxy_http_client = httpx.AsyncClient(
            follow_redirects=False,
            timeout=httpx.Timeout(connect=15.0, read=60.0, write=30.0, pool=15.0),
        )

        app.state.settings = runtime_settings
        app.state.cipher = cipher
        app.state.engine = engine
        app.state.session_factory = session_factory
        app.state.auth_service = auth_service
        app.state.media_service = media_service
        app.state.playback_service = playback_service
        app.state.asset_service = asset_service
        app.state.scanner_service = scanner_service
        app.state.oauth_115_manager = oauth_115_manager
        app.state.oauth_baidu_manager = oauth_baidu_manager
        app.state.proxy_http_client = proxy_http_client
        app.state.background_tasks: set[asyncio.Task[Any]] = set()
        scraper_service = ScraperService(
            session_factory,
            cipher,
            background_tasks=app.state.background_tasks,
            mock_stream_url=runtime_settings.mock_stream_url,
        )
        scanner_service.set_scraper_service(scraper_service)
        app.state.scraper_service = scraper_service
        scan_scheduler = ScanScheduler(
            session_factory,
            scanner_service,
            background_tasks=app.state.background_tasks,
        )
        app.state.scan_scheduler = scan_scheduler

        recovered = await scanner_service.recover_stale_scan_tasks()
        if recovered:
            logger.warning("Recovered %d stale scan task(s) from previous run.", recovered)
        recovered_scrapes = await scraper_service.recover_zombie_tasks()
        if recovered_scrapes:
            logger.warning(
                "Recovered %d stale scrape task(s) from previous run.", recovered_scrapes
            )

        async with session_factory() as session:
            await seed_initial_data(session, runtime_settings, cipher)
            rows = (await session.scalars(select(SystemSetting))).all()
            cfg = {row.key: row.value for row in rows}
            persisted_ttl_raw = cfg.get("redirect_cache_ttl")
            persisted_ttl: int | None = None
            if persisted_ttl_raw:
                try:
                    val = int(persisted_ttl_raw)
                    if 900 <= val <= 1800:
                        persisted_ttl = val
                except ValueError:
                    pass
            persisted_mock_url = cfg.get("mock_stream_url")
            playback_service.update_runtime_config(
                redirect_cache_ttl=persisted_ttl,
                mock_stream_url=persisted_mock_url,
            )
            if persisted_mock_url is not None:
                asset_service.set_mock_stream_url(persisted_mock_url)
                scraper_service.set_mock_stream_url(persisted_mock_url)

        if runtime_settings.enable_scan_scheduler:
            scan_scheduler.start()

        try:
            yield
        finally:
            await scan_scheduler.stop()
            pending = list(app.state.background_tasks)
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            await proxy_http_client.aclose()
            await engine.dispose()

    app = FastAPI(
        title="CloudEmby",
        version=__version__,
        redirect_slashes=False,
        lifespan=lifespan,
    )
    app.state.settings = runtime_settings

    # ── Layer 1: System health, Admin REST API, and root negotiation ──────────
    @app.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        return {
            "status": "ok",
            "version": __version__,
            "db_backend": make_url(runtime_settings.database_url).get_backend_name(),
        }

    app.include_router(admin_router)

    @app.get("/", include_in_schema=False)
    async def root_entry(request: Request) -> Response:
        accept = (request.headers.get("accept") or "").lower()
        if "text/html" in accept:
            return RedirectResponse(url="/console/", status_code=status.HTTP_302_FOUND)
        return JSONResponse(
            {
                "status": "ok",
                "name": runtime_settings.server_name,
                "version": __version__,
                "console_url": "/console/",
            }
        )

    @app.api_route("/mock-media/{filename}", methods=["GET", "HEAD"], include_in_schema=False)
    async def serve_mock_media(filename: str, request: Request) -> Response:
        video_path = _resolve_mock_video_file(mock_media_dir, filename)
        if video_path is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Mock media file not found",
            )

        st = video_path.stat()
        file_size = st.st_size
        suffix = video_path.suffix.lower()
        content_type = _MOCK_MEDIA_CONTENT_TYPES.get(
            suffix,
            mimetypes.guess_type(video_path.name)[0] or "application/octet-stream",
        )
        etag = f'"{st.st_mtime_ns:x}-{file_size:x}"'
        base_headers = {
            "Accept-Ranges": "bytes",
            "ETag": etag,
            "Cache-Control": "public, max-age=3600",
        }

        range_header = request.headers.get("range")
        if range_header is not None:
            parsed_range = _parse_byte_range(range_header, file_size)
            if parsed_range is None:
                return Response(
                    status_code=status.HTTP_416_RANGE_NOT_SATISFIABLE,
                    headers={**base_headers, "Content-Range": f"bytes */{file_size}"},
                )
            start, end = parsed_range
            length = end - start + 1
            headers = {
                **base_headers,
                "Content-Range": f"bytes {start}-{end}/{file_size}",
                "Content-Length": str(length),
            }
            if request.method == "HEAD":
                return Response(
                    status_code=status.HTTP_206_PARTIAL_CONTENT,
                    media_type=content_type,
                    headers=headers,
                )
            return StreamingResponse(
                _iter_file_range(video_path, start, end),
                status_code=status.HTTP_206_PARTIAL_CONTENT,
                media_type=content_type,
                headers=headers,
            )

        headers = {**base_headers, "Content-Length": str(file_size)}
        if request.method == "HEAD":
            return Response(
                status_code=status.HTTP_200_OK,
                media_type=content_type,
                headers=headers,
            )
        return StreamingResponse(
            _iter_file_range(video_path, 0, file_size - 1) if file_size > 0 else iter(()),
            status_code=status.HTTP_200_OK,
            media_type=content_type,
            headers=headers,
        )

    # ── Layer 2: Web Console SPA (`/console`) ─────────────────────────────────
    @app.get("/console", include_in_schema=False)
    async def console_redirect() -> RedirectResponse:
        return RedirectResponse(url="/console/", status_code=status.HTTP_302_FOUND)

    @app.get("/console/assets/{asset_path:path}", include_in_schema=False)
    async def console_assets(asset_path: str) -> Response:
        target = _resolve_static_child(dist_dir / "assets", asset_path)
        if target is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found")
        media_type, _ = mimetypes.guess_type(target.name)
        return FileResponse(
            target,
            media_type=media_type or "application/octet-stream",
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    def _serve_console_index() -> Response:
        index_file = dist_dir / "index.html"
        if index_file.is_file():
            return FileResponse(
                index_file,
                media_type="text/html; charset=utf-8",
                headers={"Cache-Control": "no-cache"},
            )
        return HTMLResponse(
            content=_CONSOLE_PLACEHOLDER_HTML,
            status_code=status.HTTP_200_OK,
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/console/", include_in_schema=False)
    async def console_index() -> Response:
        return _serve_console_index()

    @app.get("/console/{spa_path:path}", include_in_schema=False)
    async def console_spa(spa_path: str) -> Response:
        # Allow direct serving of root-level built assets like favicon.svg
        static_file = _resolve_static_child(dist_dir, spa_path)
        if static_file is not None and static_file.name != "index.html":
            media_type, _ = mimetypes.guess_type(static_file.name)
            return FileResponse(
                static_file,
                media_type=media_type or "application/octet-stream",
            )
        return _serve_console_index()

    # ── Layer 3: Emby core protocol routes (dual-mounted, case-insensitive) ───
    mount_case_insensitive_routes(app, emby_router, prefix="/emby")
    mount_case_insensitive_routes(app, emby_router, prefix="")

    # ── Layer 4: Emby allowlisted edge fallbacks (dual-mounted) ───────────────
    mount_case_insensitive_routes(app, emby_allowlist_fallback_router, prefix="/emby")
    mount_case_insensitive_routes(app, emby_allowlist_fallback_router, prefix="")

    # ── Layer 5: Emby catch-all (ONLY under /emby/, NEVER at root) ────────────
    mount_case_insensitive_routes(app, emby_catchall_router, prefix="/emby")

    return app


app = create_app()
