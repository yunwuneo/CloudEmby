"""Complete `/api/admin/*` REST API router strictly matching docs/ADMIN_API_CONTRACT.md."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, Literal, cast
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, HTTPException, Path, Query, Request, Response, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from cloudemby import __version__
from cloudemby.admin.deps import (
    AdminAuthContext,
    get_admin_auth_service,
    get_admin_db,
    require_admin,
)
from cloudemby.admin.schemas import (
    AdminLoginRequest,
    AdminLoginResponse,
    AuthInfoResponse,
    AuthUserSummary,
    BaiduAuthStartRequest,
    BaiduAuthStartResponse,
    BaiduAuthStatusResponse,
    BaiduStreamMode,
    BrowseEntry,
    DashboardCache,
    DashboardCounts,
    DashboardDriveItem,
    DashboardResponse,
    Drive115AuthStartRequest,
    Drive115AuthStartResponse,
    Drive115AuthStatusResponse,
    DriveBrowseResponse,
    DriveCreateRequest,
    DriveItem,
    DriveListResponse,
    DriveTestRequest,
    DriveTestResponse,
    DriveUpdateRequest,
    EpisodeDetail,
    LibraryCreateRequest,
    LibraryItem,
    LibraryListResponse,
    LibraryScanResponse,
    LibraryScrapeRequest,
    LibraryUpdateRequest,
    LlmTestRequest,
    MediaDetailResponse,
    MediaFileDetail,
    MediaListItem,
    MediaListResponse,
    MediaPatchRequest,
    MediaScrapeRequest,
    MediaScrapeResponse,
    MediaSubtitleItem,
    MountCreateRequest,
    MountItem,
    MountUpdateRequest,
    OkResponse,
    PlayStateDetail,
    ResetPasswordRequest,
    ScanTaskItem,
    ScanTaskListResponse,
    ScanTriggerRequest,
    ScraperTestResponse,
    ScrapeTaskItem,
    ScrapeTaskListResponse,
    SeasonDetail,
    SessionItem,
    SessionListResponse,
    SettingsResponse,
    SettingsUpdateRequest,
    TmdbCandidateItem,
    TmdbOverrideRequest,
    TmdbSearchResponse,
    TmdbTestRequest,
    UserCreateRequest,
    UserItem,
    UserListResponse,
    UserPatchRequest,
)
from cloudemby.config import Settings
from cloudemby.core.security import (
    CredentialCipher,
    hash_password,
    mask_secret,
)
from cloudemby.core.text import (
    escape_like_pattern,
    normalize_drive_path,
    parent_drive_path,
    validate_http_url,
)
from cloudemby.db.base import utcnow
from cloudemby.db.models.drive import DriveAccount, DriveDirectory
from cloudemby.db.models.library import Library, LibraryMount
from cloudemby.db.models.media import MediaFile, MediaItem, MediaSubtitle
from cloudemby.db.models.play_state import UserPlayState
from cloudemby.db.models.scan import ScanTask
from cloudemby.db.models.scrape import ScrapeDirectoryCache, ScrapeTask
from cloudemby.db.models.system import SystemSetting
from cloudemby.db.models.user import User, UserToken
from cloudemby.providers.baidu import (
    BAIDU_PAN_BASE,
    BaiduNetdiskProvider,
    BaiduOAuthError,
    BaiduOAuthManager,
    build_baidu_drive_summary,
    normalize_baidu_stream_mode,
)
from cloudemby.providers.base import CloudDriveProvider, DriveDirRef, DriveError
from cloudemby.providers.drive115 import (
    Drive115OAuthError,
    Drive115OAuthManager,
    build_115_drive_summary,
)
from cloudemby.providers.factory import (
    DriveAccountSnapshot,
    create_managed_provider,
    refresh_drive_runtime_state,
    remove_drive_runtime_state,
)
from cloudemby.providers.mock import MockDriveProvider
from cloudemby.providers.openlist import OpenListDriveProvider
from cloudemby.scanner.scheduler import compute_next_scheduled_scan_at
from cloudemby.scanner.service import ScannerService
from cloudemby.scraper.config import (
    SCRAPER_SECRETS_KEY,
    load_scraper_config,
    load_scraper_config_from_map,
    normalize_url_origin,
    upsert_system_settings,
)
from cloudemby.scraper.llm import OpenAICompatibleLlmClient, validate_llm_base_url
from cloudemby.scraper.service import (
    ScraperConfigError,
    ScraperConflictError,
    ScraperNotFoundError,
    ScraperService,
    compute_scrape_status,
)
from cloudemby.scraper.tmdb import TmdbError
from cloudemby.services.assets import AssetProxyService
from cloudemby.services.auth import AuthError, AuthService
from cloudemby.services.playback import PlaybackService

logger = logging.getLogger(__name__)
admin_router = APIRouter(prefix="/api/admin", tags=["admin"])

_115_APP_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_VALID_SCAN_INTERVALS = frozenset({0, 15, 30, 60, 360, 1440})

_RESOLUTION_RANK = {
    "2160p": 400,
    "4k": 400,
    "1440p": 300,
    "1080p": 200,
    "720p": 100,
    "480p": 50,
}


def _fmt_dt(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    utc_dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _fmt_dt_req(dt: datetime | None) -> str:
    return _fmt_dt(dt) or utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


def _db_backend_name(database_url: str) -> str:
    return make_url(database_url).get_backend_name()


def _safe_database_location(database_url: str) -> str:
    url = make_url(database_url)
    if url.get_backend_name() == "sqlite":
        return str(url.database or ":memory:")
    return url.render_as_string(hide_password=True)


def _validate_http_url(raw: str, *, field_name: str) -> str:
    try:
        return validate_http_url(raw)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{field_name} 必须是有效的 http:// 或 https:// 地址",
        ) from exc


def _paths_overlap(a: str, b: str) -> bool:
    norm_a = normalize_drive_path(a)
    norm_b = normalize_drive_path(b)
    if norm_a == norm_b or norm_a == "/" or norm_b == "/":
        return True
    return norm_a.startswith(norm_b + "/") or norm_b.startswith(norm_a + "/")


def _normalize_115_external_id(
    norm_path: str,
    raw_external_id: str | None,
    *,
    missing_detail: str,
) -> str:
    cleaned_ext = (raw_external_id or "").strip()
    if norm_path == "/":
        return "0" if cleaned_ext in {"", "/"} else cleaned_ext
    if cleaned_ext in {"", "/"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=missing_detail,
        )
    return cleaned_ext


async def _load_settings_map(session: AsyncSession) -> dict[str, str]:
    rows = (await session.scalars(select(SystemSetting))).all()
    return {row.key: row.value for row in rows}


def _parse_genres(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return [str(x) for x in parsed] if isinstance(parsed, list) else []


def _decrypt_creds_safe(cipher: CredentialCipher, encrypted: str) -> dict[str, Any]:
    if not encrypted:
        return {}
    try:
        return cipher.decrypt_json(encrypted)
    except ValueError:
        logger.warning("Failed to decrypt stored credentials while building masked summary")
        return {}


def _serialize_drive(
    account: DriveAccount,
    cipher: CredentialCipher,
    *,
    mount_count: int,
) -> DriveItem:
    ptype = account.provider_type.lower()
    if ptype == "115_open":
        summary = build_115_drive_summary(account, cipher, mount_count=mount_count)
        return DriveItem(**summary)
    if ptype == "baidu_netdisk":
        summary = build_baidu_drive_summary(account, cipher, mount_count=mount_count)
        return DriveItem(**summary)

    creds = _decrypt_creds_safe(cipher, account.encrypted_credentials)
    if ptype == "mock":
        auth_mode = "mock"
        has_creds = True
        mask = "内置演示"
        username_hint = None
    else:
        auth_mode = str(creds.get("auth_mode") or "token").lower()
        token = str(creds.get("token") or "").strip()
        username = str(creds.get("username") or "").strip()
        password = str(creds.get("password") or "")
        if auth_mode == "password":
            has_creds = bool(username and password)
            mask = "••••••••" if password else ""
            username_hint = username or None
        else:
            has_creds = bool(token)
            mask = mask_secret(token) if token else ""
            username_hint = None

    return DriveItem(
        id=account.id,
        name=account.name,
        provider_type=account.provider_type,
        base_url=account.base_url,
        public_base_url=account.public_base_url,
        auth_mode=auth_mode,
        has_credentials=has_creds,
        credential_mask=mask,
        app_id_mask=None,
        auth_status=None,
        token_expires_at=None,
        username_hint=username_hint,
        rate_limit_qps=account.rate_limit_qps,
        is_enabled=account.is_enabled,
        mount_count=mount_count,
        created_at=_fmt_dt_req(account.created_at),
        updated_at=_fmt_dt_req(account.updated_at),
    )


def _serialize_scan_task(
    task: ScanTask,
    *,
    mount_meta: dict[str, tuple[str, str]] | None = None,
) -> ScanTaskItem:
    lib_name: str | None = None
    mount_path: str | None = None
    if mount_meta and task.library_mount_id and task.library_mount_id in mount_meta:
        lib_name, mount_path = mount_meta[task.library_mount_id]
    return ScanTaskItem(
        id=task.id,
        library_mount_id=task.library_mount_id,
        library_name=lib_name,
        mount_path=mount_path,
        status=task.status,
        scan_mode=task.scan_mode,
        trigger_source=task.trigger_source,
        scanned_dirs=task.scanned_dirs,
        skipped_dirs=task.skipped_dirs,
        added_files=task.added_files,
        updated_files=task.updated_files,
        unavailable_files=task.unavailable_files,
        error_message=task.error_message,
        started_at=_fmt_dt(task.started_at),
        finished_at=_fmt_dt(task.finished_at),
    )


async def _load_mount_meta_map(
    session: AsyncSession,
    mount_ids: set[str],
) -> dict[str, tuple[str, str]]:
    if not mount_ids:
        return {}
    rows = (
        await session.execute(
            select(LibraryMount.id, Library.name, LibraryMount.root_path)
            .join(Library, Library.id == LibraryMount.library_id)
            .where(LibraryMount.id.in_(mount_ids))
        )
    ).all()
    return {row.id: (row.name, row.root_path) for row in rows}


async def _recompute_media_availability(
    session: AsyncSession,
    *,
    affected_item_ids: set[str],
) -> None:
    """Recompute is_available bottom-up for affected MediaItems, Seasons, and Series."""
    if not affected_item_ids:
        return
    affected_items = (
        await session.scalars(select(MediaItem).where(MediaItem.id.in_(affected_item_ids)))
    ).all()
    affected_lib_ids = {item.library_id for item in affected_items}
    if not affected_lib_ids:
        return

    avail_item_ids = set(
        (
            await session.scalars(
                select(MediaFile.media_item_id).where(
                    MediaFile.is_available.is_(True),
                    MediaFile.media_item_id.is_not(None),
                )
            )
        ).all()
    )
    lib_items = (
        await session.scalars(
            select(MediaItem).where(MediaItem.library_id.in_(affected_lib_ids))
        )
    ).all()
    for item in lib_items:
        if item.item_type in {"Movie", "Episode"}:
            item.is_available = item.id in avail_item_ids

    avail_season_ids = {
        item.parent_id
        for item in lib_items
        if item.item_type == "Episode" and item.is_available and item.parent_id
    }
    avail_series_ids = {
        item.series_id
        for item in lib_items
        if item.item_type == "Episode" and item.is_available and item.series_id
    }
    for item in lib_items:
        if item.item_type == "Season":
            item.is_available = item.id in avail_season_ids
        elif item.item_type == "Series":
            item.is_available = item.id in avail_series_ids


# ── 1. Auth ───────────────────────────────────────────────────────────────────


@admin_router.get("/auth/info", response_model=AuthInfoResponse)
async def auth_info(session: AsyncSession = Depends(get_admin_db)) -> AuthInfoResponse:
    cfg = await _load_settings_map(session)
    return AuthInfoResponse(
        server_id=cfg.get("server_id", ""),
        server_name=cfg.get("server_name", "CloudEmby"),
        version=__version__,
    )


@admin_router.post("/auth/login", response_model=AdminLoginResponse)
async def admin_login(
    payload: AdminLoginRequest,
    request: Request,
    session: AsyncSession = Depends(get_admin_db),
    auth_service: AuthService = Depends(get_admin_auth_service),
) -> AdminLoginResponse:
    ua = (request.headers.get("user-agent") or "Web Console")[:128]
    try:
        issued = await auth_service.login(
            session,
            payload.username,
            payload.password,
            token_scope="admin",
            client_name="CloudEmby Web Console",
            device_name=ua,
            device_id="web-console",
            app_version=__version__,
        )
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    token_row = await session.get(UserToken, issued.token_id)
    return AdminLoginResponse(
        token=issued.token,
        expires_at=_fmt_dt(token_row.expires_at if token_row else None),
        user=AuthUserSummary(
            id=issued.user.id,
            username=issued.user.username,
            is_admin=issued.user.is_admin,
            is_active=issued.user.is_active,
        ),
    )


@admin_router.get("/auth/me", response_model=AuthUserSummary)
async def admin_me(admin_ctx: AdminAuthContext = Depends(require_admin)) -> AuthUserSummary:
    return AuthUserSummary(
        id=admin_ctx.user.id,
        username=admin_ctx.user.username,
        is_admin=admin_ctx.user.is_admin,
        is_active=admin_ctx.user.is_active,
    )


@admin_router.post("/auth/logout", response_model=OkResponse)
async def admin_logout(
    admin_ctx: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
    auth_service: AuthService = Depends(get_admin_auth_service),
) -> OkResponse:
    await auth_service.revoke_token(session, admin_ctx.raw_token)
    return OkResponse(ok=True)


# ── 2. Dashboard ──────────────────────────────────────────────────────────────


@admin_router.get("/dashboard", response_model=DashboardResponse)
async def get_dashboard(
    request: Request,
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> DashboardResponse:
    settings: Settings = request.app.state.settings
    playback_service: PlaybackService = request.app.state.playback_service
    cfg = await _load_settings_map(session)

    libraries_count = int(await session.scalar(select(func.count(Library.id))) or 0)
    media_items_count = int(
        await session.scalar(
            select(func.count(MediaItem.id)).where(MediaItem.is_available.is_(True))
        )
        or 0
    )
    movies_count = int(
        await session.scalar(
            select(func.count(MediaItem.id)).where(
                MediaItem.item_type == "Movie",
                MediaItem.is_available.is_(True),
            )
        )
        or 0
    )
    series_count = int(
        await session.scalar(
            select(func.count(MediaItem.id)).where(
                MediaItem.item_type == "Series",
                MediaItem.is_available.is_(True),
            )
        )
        or 0
    )
    episodes_count = int(
        await session.scalar(
            select(func.count(MediaItem.id)).where(
                MediaItem.item_type == "Episode",
                MediaItem.is_available.is_(True),
            )
        )
        or 0
    )
    media_files_count = int(
        await session.scalar(
            select(func.count(MediaFile.id)).where(MediaFile.is_available.is_(True))
        )
        or 0
    )
    subtitles_count = int(
        await session.scalar(
            select(func.count(MediaSubtitle.id))
            .join(MediaFile, MediaFile.id == MediaSubtitle.media_file_id)
            .where(MediaFile.is_available.is_(True))
        )
        or 0
    )
    users_count = int(await session.scalar(select(func.count(User.id))) or 0)

    drives = (
        await session.scalars(select(DriveAccount).order_by(DriveAccount.created_at.asc()))
    ).all()
    mount_counts_rows = (
        await session.execute(
            select(LibraryMount.drive_account_id, func.count(LibraryMount.id)).group_by(
                LibraryMount.drive_account_id
            )
        )
    ).all()
    mount_counts = {d_id: int(cnt or 0) for d_id, cnt in mount_counts_rows}

    cipher: CredentialCipher = request.app.state.cipher
    drive_items: list[DashboardDriveItem] = []
    for d in drives:
        app_id_mask: str | None = None
        auth_status: Any = None
        stream_mode: BaiduStreamMode | None = None
        if d.provider_type.lower() == "115_open":
            summary = build_115_drive_summary(d, cipher, mount_count=mount_counts.get(d.id, 0))
            app_id_mask = summary["app_id_mask"]
            auth_status = summary["auth_status"]
        elif d.provider_type.lower() == "baidu_netdisk":
            summary = build_baidu_drive_summary(d, cipher, mount_count=mount_counts.get(d.id, 0))
            app_id_mask = summary["app_id_mask"]
            auth_status = summary["auth_status"]
            stream_mode = summary["stream_mode"]
        drive_items.append(
            DashboardDriveItem(
                id=d.id,
                name=d.name,
                provider_type=d.provider_type,
                base_url=d.base_url,
                app_id_mask=app_id_mask,
                auth_status=auth_status,
                stream_mode=stream_mode,
                is_enabled=d.is_enabled,
                rate_limit_qps=d.rate_limit_qps,
                mount_count=mount_counts.get(d.id, 0),
            )
        )

    raw_cache = playback_service.cache_stats()
    hits = int(raw_cache.get("hits", 0))
    misses = int(raw_cache.get("misses", 0))
    hit_rate: float | None = float(raw_cache["hit_rate"]) if (hits + misses) > 0 else None

    recent_tasks = (
        await session.scalars(
            select(ScanTask)
            .order_by(ScanTask.started_at.desc().nulls_last(), ScanTask.id.desc())
            .limit(10)
        )
    ).all()
    mount_meta = await _load_mount_meta_map(
        session,
        {t.library_mount_id for t in recent_tasks if t.library_mount_id},
    )

    return DashboardResponse(
        server_id=cfg.get("server_id", ""),
        server_name=cfg.get("server_name", "CloudEmby"),
        version=__version__,
        db_backend=_db_backend_name(settings.database_url),
        counts=DashboardCounts(
            libraries=libraries_count,
            media_items=media_items_count,
            movies=movies_count,
            series=series_count,
            episodes=episodes_count,
            media_files=media_files_count,
            subtitles=subtitles_count,
            drives_total=len(drives),
            drives_enabled=sum(1 for d in drives if d.is_enabled),
            users_total=users_count,
        ),
        cache=DashboardCache(
            entries=int(raw_cache.get("size", 0)),
            maxsize=int(raw_cache.get("maxsize", 4096)),
            hits=hits,
            misses=misses,
            hit_rate=hit_rate,
            ttl_seconds=int(raw_cache.get("default_ttl", 1200)),
        ),
        drives=drive_items,
        recent_scans=[_serialize_scan_task(t, mount_meta=mount_meta) for t in recent_tasks],
    )


# ── 3. Drives ─────────────────────────────────────────────────────────────────


@admin_router.get("/drives", response_model=DriveListResponse)
async def list_drives(
    request: Request,
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> DriveListResponse:
    cipher: CredentialCipher = request.app.state.cipher
    drives = (
        await session.scalars(select(DriveAccount).order_by(DriveAccount.created_at.asc()))
    ).all()
    mount_counts_rows = (
        await session.execute(
            select(LibraryMount.drive_account_id, func.count(LibraryMount.id)).group_by(
                LibraryMount.drive_account_id
            )
        )
    ).all()
    mount_counts = {d_id: int(cnt or 0) for d_id, cnt in mount_counts_rows}
    return DriveListResponse(
        items=[
            _serialize_drive(d, cipher, mount_count=mount_counts.get(d.id, 0)) for d in drives
        ]
    )


@admin_router.post("/drives", response_model=DriveItem, status_code=status.HTTP_201_CREATED)
async def create_drive(
    payload: DriveCreateRequest,
    request: Request,
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> DriveItem:
    cipher: CredentialCipher = request.app.state.cipher
    settings: Settings = request.app.state.settings
    cfg = await _load_settings_map(session)
    mock_url = cfg.get("mock_stream_url", settings.mock_stream_url)

    ptype = payload.provider_type.lower()
    base_url = payload.base_url.strip()
    public_base_url = payload.public_base_url.strip() if payload.public_base_url else None

    if ptype == "openlist":
        base_url = _validate_http_url(base_url, field_name="base_url")
        if public_base_url:
            public_base_url = _validate_http_url(public_base_url, field_name="public_base_url")
        if payload.auth_mode == "password":
            if not (payload.username and payload.password):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="账密模式下必须提供 username 和 password",
                )
            creds: dict[str, Any] = {
                "auth_mode": "password",
                "username": payload.username.strip(),
                "password": payload.password,
            }
        else:
            if not (payload.token and payload.token.strip()):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Token 模式下必须提供 token",
                )
            creds = {"auth_mode": "token", "token": payload.token.strip()}
    elif ptype == "mock":
        base_url = base_url or "mock://local"
        creds = {"mock_stream_url": mock_url}
    elif ptype == "baidu_netdisk":
        if not (0.5 <= payload.rate_limit_qps <= 5.0):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="百度网盘限流阈值必须在 0.5–5.0 QPS 之间",
            )
        if payload.auth_mode == "baidu_device_oauth":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="百度网盘扫码授权请通过 /api/admin/drives/baidu/auth/start 创建",
            )
        if payload.auth_mode not in {"baidu_token", "token"}:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="百度网盘直连模式仅支持 auth_mode='baidu_token'",
            )
        access_token = (payload.access_token or payload.token or "").strip()
        refresh_token = (payload.refresh_token or "").strip()
        app_key = (payload.app_key or "").strip()
        secret_key = (payload.secret_key or "").strip()
        if app_key and not _115_APP_ID_RE.fullmatch(app_key):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="百度网盘 AppKey 仅允许字母、数字、下划线与短横线（1–128 位）",
            )
        if refresh_token and (not app_key or not secret_key):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="使用 refresh_token 时必须同时提供 app_key 与 secret_key",
            )
        if not access_token and not (refresh_token and app_key and secret_key):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "百度网盘直连模式必须提供 access_token，"
                    "或同时提供 refresh_token、app_key 与 secret_key"
                ),
            )
        base_url = BAIDU_PAN_BASE
        public_base_url = None
        creds = {
            "auth_mode": "baidu_token",
            "client_id": app_key,
            "client_secret": secret_key,
            "access_token": access_token,
            "refresh_token": refresh_token,
            "expires_at": None,
            "auth_status": "authorized",
            "stream_mode": normalize_baidu_stream_mode(payload.stream_mode),
        }
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="115 开放平台请通过扫码授权接口（/api/admin/drives/115/auth/start）创建",
        )

    account = DriveAccount(
        name=payload.name.strip(),
        provider_type=ptype,
        base_url=base_url.rstrip("/") if ptype == "openlist" else base_url,
        public_base_url=public_base_url.rstrip("/") if public_base_url else None,
        encrypted_credentials=cipher.encrypt_json(creds),
        rate_limit_qps=payload.rate_limit_qps,
        is_enabled=payload.is_enabled,
    )
    session.add(account)
    await session.commit()
    await session.refresh(account)
    return _serialize_drive(account, cipher, mount_count=0)


@admin_router.put("/drives/{drive_id}", response_model=DriveItem)
async def update_drive(
    drive_id: str,
    payload: DriveUpdateRequest,
    request: Request,
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> DriveItem:
    cipher: CredentialCipher = request.app.state.cipher
    playback_service: PlaybackService = request.app.state.playback_service
    account = await session.get(DriveAccount, drive_id)
    if account is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="网盘不存在")

    existing_creds = _decrypt_creds_safe(cipher, account.encrypted_credentials)
    current_ptype = account.provider_type.lower()
    if payload.provider_type is not None and payload.provider_type.lower() != current_ptype:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="禁止修改已有网盘的 provider_type",
        )
    target_ptype = current_ptype

    if target_ptype == "115_open":
        if payload.name is not None:
            cleaned_name = payload.name.strip()
            if not cleaned_name:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="网盘名称不能为空",
                )
            account.name = cleaned_name
        if payload.rate_limit_qps is not None:
            if not (0.5 <= payload.rate_limit_qps <= 3.0):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="115 开放平台限流阈值必须在 0.5–3.0 QPS 之间",
                )
            account.rate_limit_qps = payload.rate_limit_qps
        if payload.is_enabled is not None:
            account.is_enabled = payload.is_enabled
        await session.commit()
        await session.refresh(account)
        refresh_drive_runtime_state(drive_id, rate_limit_qps=account.rate_limit_qps)
        playback_service.invalidate_drive_account(drive_id)
        mount_count = int(
            await session.scalar(
                select(func.count(LibraryMount.id)).where(
                    LibraryMount.drive_account_id == drive_id
                )
            )
            or 0
        )
        return _serialize_drive(account, cipher, mount_count=mount_count)

    if target_ptype == "baidu_netdisk":
        if payload.name is not None:
            cleaned_name = payload.name.strip()
            if not cleaned_name:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="网盘名称不能为空",
                )
            account.name = cleaned_name
        if payload.rate_limit_qps is not None:
            if not (0.5 <= payload.rate_limit_qps <= 5.0):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="百度网盘限流阈值必须在 0.5–5.0 QPS 之间",
                )
            account.rate_limit_qps = payload.rate_limit_qps
        if payload.is_enabled is not None:
            account.is_enabled = payload.is_enabled

        raw_app_key = (payload.app_key or "").strip()
        if raw_app_key and not _115_APP_ID_RE.fullmatch(raw_app_key):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="百度网盘 AppKey 仅允许字母、数字、下划线与短横线（1–128 位）",
            )
        raw_secret_key = (payload.secret_key or "").strip()
        new_app_key = raw_app_key or str(existing_creds.get("client_id") or "").strip()
        new_secret_key = raw_secret_key or str(existing_creds.get("client_secret") or "").strip()
        raw_access = (payload.access_token or payload.token or "").strip()
        raw_refresh = (payload.refresh_token or "").strip()
        has_token_update = bool(raw_access or raw_refresh)
        has_cred_update = bool(raw_access or raw_refresh or raw_app_key or raw_secret_key)
        existing_has_tokens = bool(
            str(existing_creds.get("access_token") or "").strip()
            or str(existing_creds.get("refresh_token") or "").strip()
        )
        is_reauth_required = (
            str(existing_creds.get("auth_status") or "").strip() == "reauth_required"
            or not existing_has_tokens
        )

        if is_reauth_required and not has_token_update:
            new_access = ""
            new_refresh = ""
            new_auth_status = "reauth_required"
            new_expires_at = existing_creds.get("expires_at")
        else:
            new_access = raw_access or str(existing_creds.get("access_token") or "").strip()
            new_refresh = raw_refresh or str(existing_creds.get("refresh_token") or "").strip()
            if new_refresh and (not new_app_key or not new_secret_key):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="使用 refresh_token 时必须同时提供 app_key 与 secret_key",
                )
            if not new_access and not new_refresh:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="百度网盘凭证不能为空",
                )
            if has_token_update:
                new_auth_status = "authorized"
                new_expires_at = (
                    None if (raw_access or not new_access) else existing_creds.get("expires_at")
                )
            else:
                new_auth_status = str(existing_creds.get("auth_status") or "authorized")
                new_expires_at = existing_creds.get("expires_at")

        new_stream_mode = normalize_baidu_stream_mode(
            payload.stream_mode
            if payload.stream_mode is not None
            else existing_creds.get("stream_mode")
        )
        new_auth_mode = (
            payload.auth_mode
            if payload.auth_mode in {"baidu_token", "baidu_device_oauth"}
            else str(existing_creds.get("auth_mode") or "baidu_device_oauth")
        )

        updated_baidu_creds = {
            "auth_mode": new_auth_mode,
            "client_id": new_app_key,
            "client_secret": new_secret_key,
            "access_token": new_access,
            "refresh_token": new_refresh,
            "expires_at": new_expires_at,
            "auth_status": new_auth_status,
            "stream_mode": new_stream_mode,
        }
        account.encrypted_credentials = cipher.encrypt_json(updated_baidu_creds)
        await session.commit()
        await session.refresh(account)
        if has_cred_update:
            remove_drive_runtime_state(drive_id)
        else:
            refresh_drive_runtime_state(drive_id, rate_limit_qps=account.rate_limit_qps)
        playback_service.invalidate_drive_account(drive_id)
        mount_count = int(
            await session.scalar(
                select(func.count(LibraryMount.id)).where(
                    LibraryMount.drive_account_id == drive_id
                )
            )
            or 0
        )
        return _serialize_drive(account, cipher, mount_count=mount_count)

    if payload.name is not None:
        account.name = payload.name.strip()
    if payload.base_url is not None:
        cleaned = payload.base_url.strip()
        if target_ptype == "openlist":
            cleaned = _validate_http_url(cleaned, field_name="base_url").rstrip("/")
        account.base_url = cleaned
    if "public_base_url" in payload.model_fields_set:
        cleaned_pub = (payload.public_base_url or "").strip()
        if cleaned_pub:
            account.public_base_url = _validate_http_url(
                cleaned_pub,
                field_name="public_base_url",
            ).rstrip("/")
        else:
            account.public_base_url = None
    if payload.rate_limit_qps is not None:
        account.rate_limit_qps = payload.rate_limit_qps
    if payload.is_enabled is not None:
        account.is_enabled = payload.is_enabled

    if target_ptype == "openlist":
        account.base_url = _validate_http_url(account.base_url, field_name="base_url").rstrip("/")
        auth_mode = (
            payload.auth_mode
            or str(existing_creds.get("auth_mode") or "token")
        ).lower()
        new_creds: dict[str, Any] = {"auth_mode": auth_mode}
        if auth_mode == "password":
            username = (
                payload.username.strip()
                if payload.username and payload.username.strip()
                else str(existing_creds.get("username") or "").strip()
            )
            password = (
                payload.password
                if payload.password
                else str(existing_creds.get("password") or "")
            )
            if not username or not password:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="账密模式下必须提供 username 和 password",
                )
            new_creds["username"] = username
            new_creds["password"] = password
            # Preserve cached JWT only if username/password unchanged
            if (
                not payload.password
                and username == existing_creds.get("username")
                and existing_creds.get("token")
            ):
                new_creds["token"] = existing_creds["token"]
        else:
            token = (
                payload.token.strip()
                if payload.token and payload.token.strip()
                else str(existing_creds.get("token") or "").strip()
            )
            if not token:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Token 模式下必须提供 token",
                )
            new_creds["token"] = token
        account.encrypted_credentials = cipher.encrypt_json(new_creds)

    await session.commit()
    await session.refresh(account)
    refresh_drive_runtime_state(drive_id, rate_limit_qps=account.rate_limit_qps)
    playback_service.invalidate_drive_account(drive_id)

    mount_count = int(
        await session.scalar(
            select(func.count(LibraryMount.id)).where(LibraryMount.drive_account_id == drive_id)
        )
        or 0
    )
    return _serialize_drive(account, cipher, mount_count=mount_count)


@admin_router.delete("/drives/{drive_id}", response_model=OkResponse)
async def delete_drive(
    drive_id: str,
    request: Request,
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> OkResponse:
    """Delete a drive account while preserving logical MediaItems & UserPlayState."""
    playback_service: PlaybackService = request.app.state.playback_service
    scanner: ScannerService = request.app.state.scanner_service
    account = await session.get(DriveAccount, drive_id)
    if account is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="网盘不存在")

    mount_ids = (
        await session.scalars(
            select(LibraryMount.id).where(LibraryMount.drive_account_id == drive_id)
        )
    ).all()

    # Identify affected logical MediaItems before removing physical files
    affected_item_ids = set(
        (
            await session.scalars(
                select(MediaFile.media_item_id).where(
                    MediaFile.drive_account_id == drive_id,
                    MediaFile.media_item_id.is_not(None),
                )
            )
        ).all()
    )

    # Remove mounts & directories belonging to this drive
    await session.execute(delete(DriveDirectory).where(DriveDirectory.drive_account_id == drive_id))
    await session.execute(delete(LibraryMount).where(LibraryMount.drive_account_id == drive_id))

    # Detach/remove physical files and subtitles (ON DELETE SET NULL protects UserPlayState)
    await session.execute(delete(MediaSubtitle).where(MediaSubtitle.drive_account_id == drive_id))
    await session.execute(delete(MediaFile).where(MediaFile.drive_account_id == drive_id))
    await session.flush()

    # Soft-mark affected MediaItems unavailable if no other available MediaFile remains
    await _recompute_media_availability(session, affected_item_ids=affected_item_ids)

    await session.delete(account)
    await session.commit()
    for mid in mount_ids:
        scanner.forget_mount(mid)
    remove_drive_runtime_state(drive_id)
    playback_service.invalidate_drive_account(drive_id)
    return OkResponse(ok=True)


async def _run_provider_test(provider: CloudDriveProvider) -> DriveTestResponse:
    t0 = time.monotonic()
    try:
        result = await provider.test_connection()
        latency_ms = int((time.monotonic() - t0) * 1000)
        return DriveTestResponse(ok=result.ok, latency_ms=latency_ms, message=result.message)
    except Exception as exc:
        latency_ms = int((time.monotonic() - t0) * 1000)
        return DriveTestResponse(ok=False, latency_ms=latency_ms, message=str(exc))
    finally:
        await provider.aclose()


@admin_router.post("/drives/115/auth/start", response_model=Drive115AuthStartResponse)
async def start_115_oauth(
    payload: Drive115AuthStartRequest,
    request: Request,
    admin_ctx: AdminAuthContext = Depends(require_admin),
) -> Drive115AuthStartResponse:
    cipher: CredentialCipher = request.app.state.cipher
    oauth_mgr: Drive115OAuthManager = request.app.state.oauth_115_manager
    drive_id = payload.drive_id.strip() if payload.drive_id else None

    if drive_id:
        async with request.app.state.session_factory() as session:
            account = await session.get(DriveAccount, drive_id)
            if account is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="目标 115 网盘不存在",
                )
            if account.provider_type.lower() != "115_open":
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="仅支持对 115_open 网盘执行扫码续期",
                )
            existing_creds = _decrypt_creds_safe(cipher, account.encrypted_credentials)
            client_id = (
                (payload.app_id or "").strip()
                or str(existing_creds.get("client_id") or "").strip()
            )
            effective_name = (payload.name or "").strip() or account.name
            effective_qps = (
                payload.rate_limit_qps
                if payload.rate_limit_qps is not None
                else min(3.0, max(0.5, float(account.rate_limit_qps)))
            )
        if not client_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="缺少 115 开放平台 AppID (client_id)",
            )
    else:
        effective_name = (payload.name or "").strip()
        if not effective_name:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="新建 115 网盘时必须提供账号名称",
            )
        client_id = (payload.app_id or "").strip()
        if not client_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="新建 115 网盘时必须提供 AppID (client_id)",
            )
        effective_qps = payload.rate_limit_qps if payload.rate_limit_qps is not None else 1.0

    if not _115_APP_ID_RE.fullmatch(client_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="115 AppID 仅允许字母、数字、下划线与短横线",
        )

    try:
        started = await oauth_mgr.start_auth(
            admin_user_id=admin_ctx.user.id,
            client_id=client_id,
            drive_id=drive_id,
            name=effective_name,
            rate_limit_qps=effective_qps,
        )
    except Drive115OAuthError as exc:
        raise HTTPException(
            status_code=exc.status_code or status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    return Drive115AuthStartResponse(
        session_id=started.session_id,
        mode=started.mode,
        qr_image_data_url=started.qr_image_data_url,
        expires_at=_fmt_dt_req(started.expires_at),
        poll_interval_ms=started.poll_interval_ms,
    )


@admin_router.get(
    "/drives/115/auth/sessions/{session_id}/status",
    response_model=Drive115AuthStatusResponse,
)
async def poll_115_oauth_status(
    session_id: str,
    request: Request,
    admin_ctx: AdminAuthContext = Depends(require_admin),
) -> Drive115AuthStatusResponse:
    oauth_mgr: Drive115OAuthManager = request.app.state.oauth_115_manager
    cipher: CredentialCipher = request.app.state.cipher
    playback_service: PlaybackService = request.app.state.playback_service
    try:
        result = await oauth_mgr.poll_status(
            session_id=session_id,
            admin_user_id=admin_ctx.user.id,
            session_factory=request.app.state.session_factory,
            cipher=cipher,
            playback_service=playback_service,
        )
    except Drive115OAuthError as exc:
        raise HTTPException(
            status_code=exc.status_code or status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    return Drive115AuthStatusResponse(
        session_id=result.session_id,
        status=cast(Any, result.status),
        message=result.message,
        expires_at=_fmt_dt_req(result.expires_at),
        drive=DriveItem(**result.drive_dict) if result.drive_dict is not None else None,
    )


@admin_router.delete("/drives/115/auth/sessions/{session_id}", response_model=OkResponse)
async def cancel_115_oauth_session(
    session_id: str,
    request: Request,
    admin_ctx: AdminAuthContext = Depends(require_admin),
) -> OkResponse:
    oauth_mgr: Drive115OAuthManager = request.app.state.oauth_115_manager
    oauth_mgr.cancel_session(session_id=session_id, admin_user_id=admin_ctx.user.id)
    return OkResponse(ok=True)


@admin_router.post("/drives/baidu/auth/start", response_model=BaiduAuthStartResponse)
async def start_baidu_oauth(
    payload: BaiduAuthStartRequest,
    request: Request,
    admin_ctx: AdminAuthContext = Depends(require_admin),
) -> BaiduAuthStartResponse:
    cipher: CredentialCipher = request.app.state.cipher
    oauth_mgr: BaiduOAuthManager = request.app.state.oauth_baidu_manager
    drive_id = payload.drive_id.strip() if payload.drive_id else None

    if drive_id:
        async with request.app.state.session_factory() as session:
            account = await session.get(DriveAccount, drive_id)
            if account is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="目标百度网盘不存在",
                )
            if account.provider_type.lower() != "baidu_netdisk":
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="仅支持对 baidu_netdisk 网盘执行扫码续期",
                )
            existing_creds = _decrypt_creds_safe(cipher, account.encrypted_credentials)
            app_key = (
                (payload.app_key or "").strip()
                or str(existing_creds.get("client_id") or "").strip()
            )
            secret_key = (
                (payload.secret_key or "").strip()
                or str(existing_creds.get("client_secret") or "").strip()
            )
            effective_name = (payload.name or "").strip() or account.name
            effective_qps = (
                payload.rate_limit_qps
                if payload.rate_limit_qps is not None
                else min(5.0, max(0.5, float(account.rate_limit_qps)))
            )
            effective_stream_mode = normalize_baidu_stream_mode(
                payload.stream_mode
                if payload.stream_mode is not None
                else existing_creds.get("stream_mode")
            )
        if not app_key or not secret_key:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="缺少百度网盘 AppKey 或 SecretKey",
            )
    else:
        effective_name = (payload.name or "").strip()
        if not effective_name:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="新建百度网盘时必须提供账号名称",
            )
        app_key = (payload.app_key or "").strip()
        secret_key = (payload.secret_key or "").strip()
        if not app_key or not secret_key:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="新建百度网盘时必须提供 AppKey 与 SecretKey",
            )
        effective_qps = payload.rate_limit_qps if payload.rate_limit_qps is not None else 2.0
        effective_stream_mode = normalize_baidu_stream_mode(payload.stream_mode)

    if not _115_APP_ID_RE.fullmatch(app_key):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="百度网盘 AppKey 仅允许字母、数字、下划线与短横线",
        )

    try:
        started = await oauth_mgr.start_auth(
            admin_user_id=admin_ctx.user.id,
            app_key=app_key,
            secret_key=secret_key,
            drive_id=drive_id,
            name=effective_name,
            rate_limit_qps=effective_qps,
            stream_mode=effective_stream_mode,
        )
    except BaiduOAuthError as exc:
        raise HTTPException(
            status_code=exc.status_code or status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    return BaiduAuthStartResponse(
        session_id=started.session_id,
        mode=started.mode,
        qr_image_data_url=started.qr_image_data_url,
        user_code=started.user_code,
        verification_url=started.verification_url,
        expires_at=_fmt_dt_req(started.expires_at),
        poll_interval_ms=started.poll_interval_ms,
    )


@admin_router.get(
    "/drives/baidu/auth/sessions/{session_id}/status",
    response_model=BaiduAuthStatusResponse,
)
async def poll_baidu_oauth_status(
    session_id: str,
    request: Request,
    admin_ctx: AdminAuthContext = Depends(require_admin),
) -> BaiduAuthStatusResponse:
    oauth_mgr: BaiduOAuthManager = request.app.state.oauth_baidu_manager
    cipher: CredentialCipher = request.app.state.cipher
    playback_service: PlaybackService = request.app.state.playback_service
    try:
        result = await oauth_mgr.poll_status(
            session_id=session_id,
            admin_user_id=admin_ctx.user.id,
            session_factory=request.app.state.session_factory,
            cipher=cipher,
            playback_service=playback_service,
        )
    except BaiduOAuthError as exc:
        raise HTTPException(
            status_code=exc.status_code or status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    return BaiduAuthStatusResponse(
        session_id=result.session_id,
        status=cast(Any, result.status),
        message=result.message,
        expires_at=_fmt_dt_req(result.expires_at),
        poll_interval_ms=result.poll_interval_ms,
        drive=DriveItem(**result.drive_dict) if result.drive_dict is not None else None,
    )


@admin_router.delete("/drives/baidu/auth/sessions/{session_id}", response_model=OkResponse)
async def cancel_baidu_oauth_session(
    session_id: str,
    request: Request,
    admin_ctx: AdminAuthContext = Depends(require_admin),
) -> OkResponse:
    oauth_mgr: BaiduOAuthManager = request.app.state.oauth_baidu_manager
    oauth_mgr.cancel_session(session_id=session_id, admin_user_id=admin_ctx.user.id)
    return OkResponse(ok=True)


@admin_router.post("/drives/test", response_model=DriveTestResponse)
async def test_drive_connection_unsaved(
    payload: DriveTestRequest,
    request: Request,
    _admin: AdminAuthContext = Depends(require_admin),
) -> DriveTestResponse:
    cipher: CredentialCipher = request.app.state.cipher
    settings: Settings = request.app.state.settings

    # Short DB session closed strictly BEFORE any remote HTTP call
    existing_ptype = ""
    existing_base_url = ""
    existing_pub_url: str | None = None
    existing_qps = 5.0
    existing_creds: dict[str, Any] = {}
    existing_snapshot: DriveAccountSnapshot | None = None
    async with request.app.state.session_factory() as session:
        cfg = await _load_settings_map(session)
        mock_url = cfg.get("mock_stream_url", settings.mock_stream_url)
        if payload.drive_id:
            existing_account = await session.get(DriveAccount, payload.drive_id)
            if existing_account is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="指定的网盘不存在",
                )
            existing_ptype = existing_account.provider_type
            existing_base_url = existing_account.base_url
            existing_pub_url = existing_account.public_base_url
            existing_qps = existing_account.rate_limit_qps
            existing_creds = _decrypt_creds_safe(cipher, existing_account.encrypted_credentials)
            existing_snapshot = DriveAccountSnapshot.from_account(existing_account)

    ptype = (payload.provider_type or existing_ptype).lower()
    if ptype == "mock":
        return await _run_provider_test(MockDriveProvider(mock_stream_url=mock_url))
    if ptype == "115_open":
        if existing_snapshot is None:
            return DriveTestResponse(
                ok=False,
                latency_ms=0,
                message="请先通过扫码授权绑定 115 开放平台",
            )
        provider = await create_managed_provider(
            request.app.state.session_factory,
            cipher,
            existing_snapshot,
            mock_stream_url=mock_url,
        )
        return await _run_provider_test(provider)
    if ptype == "baidu_netdisk":
        raw_access = (payload.access_token or payload.token or "").strip()
        raw_refresh = (payload.refresh_token or "").strip()
        raw_app_key = (payload.app_key or "").strip()
        raw_secret_key = (payload.secret_key or "").strip()
        has_unsaved_override = bool(raw_access or raw_refresh or raw_app_key or raw_secret_key)
        if existing_snapshot is not None and not has_unsaved_override:
            provider = await create_managed_provider(
                request.app.state.session_factory,
                cipher,
                existing_snapshot,
                mock_stream_url=mock_url,
            )
            return await _run_provider_test(provider)
        if raw_app_key and not _115_APP_ID_RE.fullmatch(raw_app_key):
            return DriveTestResponse(
                ok=False,
                latency_ms=0,
                message="百度网盘 AppKey 仅允许字母、数字、下划线与短横线（1–128 位）",
            )
        access_token = raw_access or (
            "" if raw_refresh else str(existing_creds.get("access_token") or "").strip()
        )
        refresh_token = raw_refresh or str(existing_creds.get("refresh_token") or "").strip()
        app_key = raw_app_key or str(existing_creds.get("client_id") or "").strip()
        secret_key = raw_secret_key or str(existing_creds.get("client_secret") or "").strip()
        if not access_token and not (refresh_token and app_key and secret_key):
            return DriveTestResponse(
                ok=False,
                latency_ms=0,
                message=(
                    "请填写百度网盘 access_token，"
                    "或同时提供 refresh_token、app_key 与 secret_key"
                ),
            )
        effective_stream_mode = normalize_baidu_stream_mode(
            payload.stream_mode or existing_creds.get("stream_mode")
        )
        temp_creds: dict[str, Any] = {
            "auth_mode": "baidu_token",
            "client_id": app_key,
            "client_secret": secret_key,
            "access_token": access_token,
            "refresh_token": refresh_token,
            "expires_at": None,
            "auth_status": "authorized",
            "stream_mode": effective_stream_mode,
        }

        async def _load_temp_baidu_creds() -> dict[str, Any]:
            return dict(temp_creds)

        async def _save_temp_baidu_creds(updated: dict[str, Any]) -> None:
            temp_creds.clear()
            temp_creds.update(updated)

        return await _run_provider_test(
            BaiduNetdiskProvider(
                auth_mode="baidu_token",
                client_id=app_key,
                client_secret=secret_key,
                access_token=access_token,
                refresh_token=refresh_token,
                stream_mode=effective_stream_mode,
                rate_limit_qps=existing_qps,
                load_credentials=_load_temp_baidu_creds,
                on_credentials_updated=_save_temp_baidu_creds,
            )
        )
    if ptype != "openlist":
        return DriveTestResponse(
            ok=False,
            latency_ms=0,
            message=f"暂不支持测试该网盘类型：{ptype or 'unknown'}",
        )

    raw_base_url = (
        payload.base_url
        if payload.base_url is not None and payload.base_url.strip()
        else existing_base_url
    )
    try:
        base_url = _validate_http_url(raw_base_url, field_name="base_url").rstrip("/")
    except HTTPException as exc:
        return DriveTestResponse(ok=False, latency_ms=0, message=str(exc.detail))

    raw_pub = (
        payload.public_base_url.strip()
        if payload.public_base_url is not None and payload.public_base_url.strip()
        else existing_pub_url
    )
    public_base_url: str | None = None
    if raw_pub:
        try:
            public_base_url = _validate_http_url(raw_pub, field_name="public_base_url").rstrip("/")
        except HTTPException as exc:
            return DriveTestResponse(ok=False, latency_ms=0, message=str(exc.detail))

    auth_mode = (
        payload.auth_mode
        or str(existing_creds.get("auth_mode") or "token")
    ).lower()
    token = (
        payload.token.strip()
        if payload.token and payload.token.strip()
        else str(existing_creds.get("token") or "").strip()
    )
    username = (
        payload.username.strip()
        if payload.username and payload.username.strip()
        else str(existing_creds.get("username") or "").strip()
    )
    password = (
        payload.password
        if payload.password
        else str(existing_creds.get("password") or "")
    )

    if auth_mode == "password" and (not username or not password):
        return DriveTestResponse(ok=False, latency_ms=0, message="请填写用户名与密码")
    if auth_mode == "token" and not token:
        return DriveTestResponse(ok=False, latency_ms=0, message="请填写 OpenList Token")

    provider = OpenListDriveProvider(
        base_url=base_url,
        public_base_url=public_base_url,
        auth_mode=auth_mode,
        token=token if auth_mode == "token" else None,
        username=username if auth_mode == "password" else None,
        password=password if auth_mode == "password" else None,
        rate_limit_qps=existing_qps,
    )
    return await _run_provider_test(provider)


@admin_router.post("/drives/{drive_id}/test", response_model=DriveTestResponse)
async def test_drive_connection(
    drive_id: str,
    request: Request,
    _admin: AdminAuthContext = Depends(require_admin),
) -> DriveTestResponse:
    cipher: CredentialCipher = request.app.state.cipher
    settings: Settings = request.app.state.settings
    # Short DB session closed strictly BEFORE any remote HTTP call
    async with request.app.state.session_factory() as session:
        account = await session.get(DriveAccount, drive_id)
        if account is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="网盘不存在")
        cfg = await _load_settings_map(session)
        mock_url = cfg.get("mock_stream_url", settings.mock_stream_url)
        snapshot = DriveAccountSnapshot.from_account(account)
    try:
        provider = await create_managed_provider(
            request.app.state.session_factory,
            cipher,
            snapshot,
            mock_stream_url=mock_url,
        )
    except (ValueError, NotImplementedError) as exc:
        return DriveTestResponse(ok=False, latency_ms=0, message=str(exc))
    return await _run_provider_test(provider)


@admin_router.get("/drives/{drive_id}/browse", response_model=DriveBrowseResponse)
async def browse_drive(
    drive_id: str,
    request: Request,
    path: str = Query(default="/"),
    external_id: str | None = Query(default=None),
    _admin: AdminAuthContext = Depends(require_admin),
) -> DriveBrowseResponse:
    cipher: CredentialCipher = request.app.state.cipher
    settings: Settings = request.app.state.settings
    # Short DB session closed strictly BEFORE any remote HTTP call
    async with request.app.state.session_factory() as session:
        account = await session.get(DriveAccount, drive_id)
        if account is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="网盘不存在")
        cfg = await _load_settings_map(session)
        mock_url = cfg.get("mock_stream_url", settings.mock_stream_url)
        snapshot = DriveAccountSnapshot.from_account(account)

    norm_path = normalize_drive_path(path)
    parent = None if norm_path == "/" else parent_drive_path(norm_path)
    ptype = snapshot.provider_type.lower()

    if ptype == "115_open":
        effective_ext_id = _normalize_115_external_id(
            norm_path,
            external_id,
            missing_detail="浏览 115 非根目录时必须提供 external_id (cid)",
        )
        parent_ext_id: str | None = (
            None if norm_path == "/" else ("0" if parent == "/" else None)
        )
    else:
        effective_ext_id = (external_id or "").strip() or norm_path
        parent_ext_id = parent

    try:
        provider = await create_managed_provider(
            request.app.state.session_factory,
            cipher,
            snapshot,
            mock_stream_url=mock_url,
        )
    except (ValueError, NotImplementedError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    try:
        entries = await provider.list_directory(
            DriveDirRef(external_id=effective_ext_id, path=norm_path)
        )
    except DriveError as exc:
        if exc.status_code == 401:
            raise HTTPException(
                status_code=status.HTTP_424_FAILED_DEPENDENCY,
                detail=f"网盘授权已失效：{exc}",
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"浏览网盘目录失败：{exc}",
        ) from exc
    finally:
        await provider.aclose()

    entries.sort(key=lambda e: (not e.is_dir, e.name.lower()))
    return DriveBrowseResponse(
        path=norm_path,
        parent_path=parent,
        external_id=effective_ext_id,
        parent_external_id=parent_ext_id,
        entries=[
            BrowseEntry(
                name=e.name,
                path=normalize_drive_path(e.path),
                external_id=e.external_id,
                is_dir=e.is_dir,
                size=e.size,
                modified_at=_fmt_dt(e.modified_at),
            )
            for e in entries
        ],
    )


# ── 4. Libraries, Mounts & Scans ──────────────────────────────────────────────


def _serialize_mount_item(
    mount: LibraryMount,
    *,
    drive: DriveAccount | None,
    library_name: str,
    latest_scan: ScanTask | None,
) -> MountItem:
    scan_mode = mount.scan_mode if mount.scan_mode in {"full", "incremental"} else "full"
    next_scan = compute_next_scheduled_scan_at(mount, latest_scan)
    return MountItem(
        id=mount.id,
        library_id=mount.library_id,
        drive_account_id=mount.drive_account_id,
        drive_name=drive.name if drive else "已删除网盘",
        drive_type=drive.provider_type if drive else "unknown",
        root_external_id=mount.root_external_id,
        root_path=mount.root_path,
        scan_mode=cast(Any, scan_mode),
        scan_interval_minutes=int(mount.scan_interval_minutes or 0),
        next_scheduled_scan_at=_fmt_dt(next_scan),
        last_scanned_at=_fmt_dt(mount.last_scanned_at),
        latest_scan=(
            _serialize_scan_task(
                latest_scan,
                mount_meta={mount.id: (library_name, mount.root_path)},
            )
            if latest_scan is not None
            else None
        ),
    )


async def _build_library_item(session: AsyncSession, library: Library) -> LibraryItem:
    mounts = (
        await session.scalars(
            select(LibraryMount)
            .where(LibraryMount.library_id == library.id)
            .order_by(LibraryMount.created_at.asc())
        )
    ).all()
    drive_ids = {m.drive_account_id for m in mounts}
    drives_map: dict[str, DriveAccount] = {}
    if drive_ids:
        rows = (
            await session.scalars(select(DriveAccount).where(DriveAccount.id.in_(drive_ids)))
        ).all()
        drives_map = {d.id: d for d in rows}

    mount_items: list[MountItem] = []
    for m in mounts:
        drive = drives_map.get(m.drive_account_id)
        latest = await session.scalar(
            select(ScanTask)
            .where(ScanTask.library_mount_id == m.id)
            .order_by(ScanTask.started_at.desc().nulls_last(), ScanTask.id.desc())
            .limit(1)
        )
        mount_items.append(
            _serialize_mount_item(
                m,
                drive=drive,
                library_name=library.name,
                latest_scan=latest,
            )
        )

    item_count = int(
        await session.scalar(
            select(func.count(MediaItem.id)).where(
                MediaItem.library_id == library.id,
                MediaItem.item_type.in_(("Movie", "Series")),
                MediaItem.is_available.is_(True),
            )
        )
        or 0
    )
    file_count = int(
        await session.scalar(
            select(func.count(MediaFile.id))
            .join(MediaItem, MediaItem.id == MediaFile.media_item_id)
            .where(
                MediaItem.library_id == library.id,
                MediaFile.is_available.is_(True),
            )
        )
        or 0
    )

    return LibraryItem(
        id=library.id,
        name=library.name,
        collection_type=library.collection_type,
        sort_order=library.sort_order,
        item_count=item_count,
        file_count=file_count,
        mounts=mount_items,
        created_at=_fmt_dt_req(library.created_at),
        updated_at=_fmt_dt_req(library.updated_at),
    )


@admin_router.get("/libraries", response_model=LibraryListResponse)
async def list_libraries(
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> LibraryListResponse:
    libs = (
        await session.scalars(
            select(Library).order_by(Library.sort_order.asc(), Library.name.asc())
        )
    ).all()
    items = [await _build_library_item(session, lib) for lib in libs]
    return LibraryListResponse(items=items)


@admin_router.post("/libraries", response_model=LibraryItem, status_code=status.HTTP_201_CREATED)
async def create_library(
    payload: LibraryCreateRequest,
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> LibraryItem:
    lib = Library(
        name=payload.name.strip(),
        collection_type=payload.collection_type,
        sort_order=payload.sort_order,
    )
    session.add(lib)
    await session.commit()
    await session.refresh(lib)
    return await _build_library_item(session, lib)


@admin_router.put("/libraries/{library_id}", response_model=LibraryItem)
async def update_library(
    library_id: str,
    payload: LibraryUpdateRequest,
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> LibraryItem:
    lib = await session.get(Library, library_id)
    if lib is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="媒体库不存在")
    if payload.name is not None:
        lib.name = payload.name.strip()
    if payload.sort_order is not None:
        lib.sort_order = payload.sort_order
    await session.commit()
    await session.refresh(lib)
    return await _build_library_item(session, lib)


@admin_router.delete("/libraries/{library_id}", response_model=OkResponse)
async def delete_library(
    library_id: str,
    request: Request,
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> OkResponse:
    scanner: ScannerService = request.app.state.scanner_service
    lib = await session.get(Library, library_id)
    if lib is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="媒体库不存在")
    mount_ids = (
        await session.scalars(select(LibraryMount.id).where(LibraryMount.library_id == library_id))
    ).all()
    try:
        # Mark associated MediaFiles unavailable before deleting the library so Dashboard
        # counts never stay inflated by orphan available files.
        lib_item_ids_subq = select(MediaItem.id).where(MediaItem.library_id == library_id)
        await session.execute(
            update(MediaFile)
            .where(MediaFile.media_item_id.in_(lib_item_ids_subq))
            .values(is_available=False)
        )
        await session.delete(lib)
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该媒体库下存在用户播放记录，无法直接删除（请先移除挂载以保留历史进度）",
        ) from exc
    for mid in mount_ids:
        scanner.forget_mount(mid)
    return OkResponse(ok=True)


@admin_router.post(
    "/libraries/{library_id}/mounts",
    response_model=MountItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_mount(
    library_id: str,
    payload: MountCreateRequest,
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> MountItem:
    lib = await session.get(Library, library_id)
    if lib is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="媒体库不存在")
    drive = await session.get(DriveAccount, payload.drive_account_id)
    if drive is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="网盘不存在")

    norm_path = normalize_drive_path(payload.root_path)
    raw_ext = (payload.root_external_id or "").strip()
    if drive.provider_type.lower() == "115_open":
        root_ext_id = _normalize_115_external_id(
            norm_path,
            raw_ext,
            missing_detail=(
                "115 开放平台挂载非根目录时必须提供有效的目录 cid (root_external_id)"
            ),
        )
    else:
        root_ext_id = raw_ext or norm_path

    existing_mounts = (
        await session.scalars(
            select(LibraryMount).where(LibraryMount.drive_account_id == payload.drive_account_id)
        )
    ).all()
    for existing in existing_mounts:
        if _paths_overlap(existing.root_path, norm_path) or (
            drive.provider_type.lower() == "115_open"
            and existing.root_external_id == root_ext_id
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"挂载路径 {norm_path!r} 与现有挂载 {existing.root_path!r} "
                    "存在重叠或嵌套冲突"
                ),
            )

    mount = LibraryMount(
        library_id=library_id,
        drive_account_id=drive.id,
        root_external_id=root_ext_id,
        root_path=norm_path,
        scan_mode=payload.scan_mode,
        scan_interval_minutes=payload.scan_interval_minutes,
    )
    session.add(mount)
    await session.commit()
    await session.refresh(mount)
    return _serialize_mount_item(
        mount,
        drive=drive,
        library_name=lib.name,
        latest_scan=None,
    )


@admin_router.patch("/mounts/{mount_id}", response_model=MountItem)
async def update_mount_policy(
    mount_id: str,
    payload: MountUpdateRequest,
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> MountItem:
    mount = await session.get(LibraryMount, mount_id)
    if mount is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="挂载目录不存在")

    if payload.scan_mode is not None:
        mount.scan_mode = payload.scan_mode
    if payload.scan_interval_minutes is not None:
        if payload.scan_interval_minutes not in _VALID_SCAN_INTERVALS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="不支持的定时扫描周期",
            )
        mount.scan_interval_minutes = payload.scan_interval_minutes

    await session.commit()
    await session.refresh(mount)

    lib = await session.get(Library, mount.library_id)
    drive = await session.get(DriveAccount, mount.drive_account_id)
    latest = await session.scalar(
        select(ScanTask)
        .where(ScanTask.library_mount_id == mount.id)
        .order_by(ScanTask.started_at.desc().nulls_last(), ScanTask.id.desc())
        .limit(1)
    )
    return _serialize_mount_item(
        mount,
        drive=drive,
        library_name=lib.name if lib else "",
        latest_scan=latest,
    )


@admin_router.delete("/mounts/{mount_id}", response_model=OkResponse)
async def delete_mount(
    mount_id: str,
    request: Request,
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> OkResponse:
    scanner: ScannerService = request.app.state.scanner_service
    mount = await session.get(LibraryMount, mount_id)
    if mount is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="挂载目录不存在")

    mount_drive_id = mount.drive_account_id
    mount_root = normalize_drive_path(mount.root_path)

    affected_files = (
        await session.scalars(select(MediaFile).where(MediaFile.library_mount_id == mount_id))
    ).all()
    affected_item_ids: set[str] = set()
    for mf in affected_files:
        mf.is_available = False
        mf.library_mount_id = None
        if mf.media_item_id:
            affected_item_ids.add(mf.media_item_id)

    await session.delete(mount)
    if mount_root == "/":
        await session.execute(
            delete(ScrapeDirectoryCache).where(
                ScrapeDirectoryCache.drive_account_id == mount_drive_id
            )
        )
    else:
        escaped_prefix = escape_like_pattern(mount_root)
        await session.execute(
            delete(ScrapeDirectoryCache).where(
                ScrapeDirectoryCache.drive_account_id == mount_drive_id,
                (ScrapeDirectoryCache.dir_path == mount_root)
                | ScrapeDirectoryCache.dir_path.like(f"{escaped_prefix}/%", escape="\\"),
            )
        )
    await session.flush()
    await _recompute_media_availability(session, affected_item_ids=affected_item_ids)
    await session.commit()
    scanner.forget_mount(mount_id)
    return OkResponse(ok=True)


async def _spawn_mount_scan(
    request: Request,
    session: AsyncSession,
    mount: LibraryMount,
    library_name: str,
    *,
    scan_mode_override: str | None = None,
) -> ScanTaskItem:
    scanner: ScannerService = request.app.state.scanner_service
    bg_tasks: set[asyncio.Task[Any]] = request.app.state.background_tasks

    if not scanner.try_reserve_mount(mount.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"挂载目录 {mount.root_path!r} 正在扫描中，请勿重复触发",
        )

    effective_mode = scan_mode_override or (
        mount.scan_mode if mount.scan_mode in {"full", "incremental"} else "full"
    )

    try:
        drive = await session.get(DriveAccount, mount.drive_account_id)
        if drive is None or not drive.is_enabled:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="关联的网盘不存在或已被禁用",
            )

        task_row = ScanTask(
            library_mount_id=mount.id,
            status="pending",
            scan_mode=effective_mode,
            trigger_source="manual",
            skipped_dirs=0,
            started_at=utcnow(),
        )
        session.add(task_row)
        await session.commit()
        await session.refresh(task_row)
        task_id = task_row.id
        mount_id = mount.id
        mount_root = mount.root_path
    except BaseException:
        scanner.release_mount_reservation(mount.id)
        raise

    async def _run() -> None:
        try:
            await scanner.scan_mount(
                mount_id,
                existing_task_id=task_id,
                scan_mode=effective_mode,
                trigger_source="manual",
                _reserved=True,
            )
        except asyncio.CancelledError:
            try:
                await asyncio.shield(scanner.mark_task_failed(task_id, "Scan cancelled"))
            except BaseException:
                logger.warning("Failed to mark cancelled scan task failed task_id=%s", task_id)
            raise
        except BaseException as exc:
            logger.exception(
                "Background scan task failed task_id=%s mount_id=%s",
                task_id,
                mount_id,
            )
            try:
                await scanner.mark_task_failed(task_id, str(exc))
            except Exception:
                logger.warning("Failed to mark scan task failed task_id=%s", task_id, exc_info=True)
        finally:
            scanner.release_mount_reservation(mount_id)

    try:
        bg_task = asyncio.create_task(_run())
    except BaseException:
        scanner.release_mount_reservation(mount_id)
        await scanner.mark_task_failed(task_id, "Failed to schedule background scan task")
        raise

    bg_tasks.add(bg_task)
    bg_task.add_done_callback(bg_tasks.discard)

    return _serialize_scan_task(
        task_row,
        mount_meta={mount_id: (library_name, mount_root)},
    )


@admin_router.post("/mounts/{mount_id}/scan", response_model=ScanTaskItem)
async def scan_mount_endpoint(
    mount_id: str,
    request: Request,
    payload: ScanTriggerRequest | None = Body(default=None),
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> ScanTaskItem:
    mount = await session.get(LibraryMount, mount_id)
    if mount is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="挂载目录不存在")
    lib = await session.get(Library, mount.library_id)
    return await _spawn_mount_scan(
        request,
        session,
        mount,
        lib.name if lib else "",
        scan_mode_override=payload.scan_mode if payload is not None else None,
    )


@admin_router.post("/libraries/{library_id}/scan", response_model=LibraryScanResponse)
async def scan_library_endpoint(
    library_id: str,
    request: Request,
    payload: ScanTriggerRequest | None = Body(default=None),
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> LibraryScanResponse:
    lib = await session.get(Library, library_id)
    if lib is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="媒体库不存在")
    mounts = (
        await session.scalars(select(LibraryMount).where(LibraryMount.library_id == library_id))
    ).all()
    tasks: list[ScanTaskItem] = []
    mode_override = payload.scan_mode if payload is not None else None
    for mount in mounts:
        scanner: ScannerService = request.app.state.scanner_service
        if scanner.is_mount_scanning(mount.id):
            continue
        drive = await session.get(DriveAccount, mount.drive_account_id)
        if drive is None or not drive.is_enabled:
            continue
        try:
            tasks.append(
                await _spawn_mount_scan(
                    request,
                    session,
                    mount,
                    lib.name,
                    scan_mode_override=mode_override,
                )
            )
        except HTTPException as exc:
            if exc.status_code == status.HTTP_409_CONFLICT:
                continue
            raise
    return LibraryScanResponse(tasks=tasks)


@admin_router.get("/scan-tasks", response_model=ScanTaskListResponse)
async def list_scan_tasks(
    limit: int = Query(default=20, ge=1, le=200),
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> ScanTaskListResponse:
    tasks = (
        await session.scalars(
            select(ScanTask)
            .order_by(ScanTask.started_at.desc().nulls_last(), ScanTask.id.desc())
            .limit(limit)
        )
    ).all()
    mount_meta = await _load_mount_meta_map(
        session,
        {t.library_mount_id for t in tasks if t.library_mount_id},
    )
    return ScanTaskListResponse(
        items=[_serialize_scan_task(t, mount_meta=mount_meta) for t in tasks]
    )


@admin_router.get("/scan-tasks/{task_id}", response_model=ScanTaskItem)
async def get_scan_task(
    task_id: str,
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> ScanTaskItem:
    task = await session.get(ScanTask, task_id)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="扫描任务不存在")
    mount_meta = await _load_mount_meta_map(
        session,
        {task.library_mount_id} if task.library_mount_id else set(),
    )
    return _serialize_scan_task(task, mount_meta=mount_meta)


# ── 4b. Library Batch Scrape & Scrape Tasks ───────────────────────────────────


def _serialize_scrape_task(
    task: ScrapeTask,
    *,
    library_name: str | None = None,
) -> ScrapeTaskItem:
    return ScrapeTaskItem(
        id=task.id,
        library_id=task.library_id,
        library_name=library_name,
        status=task.status,
        total_items=int(task.total_items or 0),
        processed_items=int(task.processed_items or 0),
        succeeded_items=int(task.succeeded_items or 0),
        failed_items=int(task.failed_items or 0),
        skipped_locked_items=int(task.skipped_locked_items or 0),
        error_message=task.error_message,
        started_at=_fmt_dt(task.started_at),
        finished_at=_fmt_dt(task.finished_at),
    )


@admin_router.post(
    "/libraries/{library_id}/scrape",
    response_model=ScrapeTaskItem,
    status_code=status.HTTP_202_ACCEPTED,
)
async def scrape_library_endpoint(
    library_id: str,
    request: Request,
    payload: LibraryScrapeRequest | None = Body(default=None),
    _admin: AdminAuthContext = Depends(require_admin),
) -> ScrapeTaskItem:
    scraper: ScraperService = request.app.state.scraper_service
    force = payload.force if payload is not None else False
    try:
        task, lib_name = await scraper.start_library_scrape(library_id, force=force)
    except ScraperConfigError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ScraperNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ScraperConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return _serialize_scrape_task(task, library_name=lib_name)


@admin_router.get("/scrape-tasks", response_model=ScrapeTaskListResponse)
async def list_scrape_tasks(
    active_only: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=100),
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> ScrapeTaskListResponse:
    stmt = select(ScrapeTask)
    if active_only:
        stmt = stmt.where(ScrapeTask.status.in_(("pending", "running")))
    stmt = stmt.order_by(ScrapeTask.created_at.desc(), ScrapeTask.id.desc()).limit(limit)
    tasks = (await session.scalars(stmt)).all()

    lib_ids = {t.library_id for t in tasks}
    lib_names: dict[str, str] = {}
    if lib_ids:
        lib_rows = (
            await session.scalars(select(Library).where(Library.id.in_(lib_ids)))
        ).all()
        lib_names = {lib.id: lib.name for lib in lib_rows}

    return ScrapeTaskListResponse(
        items=[
            _serialize_scrape_task(t, library_name=lib_names.get(t.library_id))
            for t in tasks
        ]
    )


@admin_router.get("/scrape-tasks/{task_id}", response_model=ScrapeTaskItem)
async def get_scrape_task(
    task_id: str,
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> ScrapeTaskItem:
    task = await session.get(ScrapeTask, task_id)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="刮削任务不存在")
    lib = await session.get(Library, task.library_id)
    return _serialize_scrape_task(task, library_name=lib.name if lib else None)


# ── 5. Media Explorer ─────────────────────────────────────────────────────────


def _serialize_media_file(
    mf: MediaFile,
    drive_map: dict[str, DriveAccount],
) -> MediaFileDetail:
    drive = drive_map.get(mf.drive_account_id)
    subs = sorted(mf.subtitles, key=lambda s: s.id)
    return MediaFileDetail(
        id=mf.id,
        drive_account_id=mf.drive_account_id,
        drive_name=drive.name if drive else "已删除网盘",
        drive_type=drive.provider_type if drive else mf.drive_type,
        file_name=mf.file_name,
        file_path=mf.file_path,
        file_size=int(mf.file_size or 0),
        container=mf.container,
        resolution=mf.resolution,
        video_codec=mf.video_codec,
        audio_codec=mf.audio_codec,
        hdr_type=mf.hdr_type,
        runtime_ticks=mf.runtime_ticks,
        is_available=mf.is_available,
        scrape_status=mf.scrape_status,
        subtitles=[
            MediaSubtitleItem(
                id=s.id,
                file_name=s.file_name,
                codec=s.codec,
                language=s.language,
                display_title=s.display_title,
                is_default=s.is_default,
                is_forced=s.is_forced,
            )
            for s in subs
        ],
    )


@admin_router.get("/media", response_model=MediaListResponse)
async def list_media(
    library_id: str | None = Query(default=None),
    item_type: str | None = Query(default=None),
    scrape_status: str | None = Query(default=None),
    q: str | None = Query(default=None),
    multi_source_only: bool = Query(default=False),
    include_unavailable: bool = Query(default=False),
    sort: str = Query(default="date_added"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> MediaListResponse:
    stmt = select(MediaItem)
    if not include_unavailable:
        stmt = stmt.where(MediaItem.is_available.is_(True))
    if library_id:
        stmt = stmt.where(MediaItem.library_id == library_id)
    if item_type:
        stmt = stmt.where(MediaItem.item_type == item_type)
    else:
        stmt = stmt.where(MediaItem.item_type.in_(("Movie", "Series")))
    if scrape_status:
        st_clean = scrape_status.strip().lower()
        if st_clean == "scraped":
            stmt = stmt.where(MediaItem.tmdb_id.is_not(None))
        elif st_clean == "failed":
            stmt = stmt.where(
                MediaItem.tmdb_id.is_(None),
                MediaItem.scrape_error.is_not(None),
                MediaItem.scrape_error != "",
            )
        elif st_clean == "unscraped":
            stmt = stmt.where(
                MediaItem.tmdb_id.is_(None),
                MediaItem.scrape_error.is_(None) | (MediaItem.scrape_error == ""),
            )
        elif st_clean == "locked":
            stmt = stmt.where(MediaItem.metadata_locked.is_(True))
    if q and q.strip():
        q_clean = q.strip()
        escaped = escape_like_pattern(q_clean)
        pattern = f"%{escaped}%"
        search_cond = (
            MediaItem.title.ilike(pattern, escape="\\")
            | MediaItem.original_title.ilike(pattern, escape="\\")
            | MediaItem.id.ilike(pattern, escape="\\")
        )
        if q_clean.isdigit():
            search_cond = search_cond | (MediaItem.year == int(q_clean))
        stmt = stmt.where(search_cond)

    stmt = stmt.options(selectinload(MediaItem.files).selectinload(MediaFile.subtitles))
    all_items = list((await session.scalars(stmt)).all())

    lib_rows = (await session.scalars(select(Library))).all()
    lib_names = {lib.id: lib.name for lib in lib_rows}

    series_ids = [item.id for item in all_items if item.item_type == "Series"]
    ep_counts: dict[str, int] = defaultdict(int)
    series_file_counts: dict[str, int] = defaultdict(int)
    series_has_multi_source: set[str] = set()
    series_sub_counts: dict[str, int] = defaultdict(int)
    series_resolutions: dict[str, set[str]] = defaultdict(set)
    if series_ids:
        ep_rows = (
            await session.scalars(
                select(MediaItem)
                .where(
                    MediaItem.series_id.in_(series_ids),
                    MediaItem.item_type == "Episode",
                )
                .options(selectinload(MediaItem.files).selectinload(MediaFile.subtitles))
            )
        ).all()
        for ep in ep_rows:
            if not ep.series_id or not ep.is_available:
                continue
            ep_counts[ep.series_id] += 1
            avail_ep_files = [mf for mf in ep.files if mf.is_available]
            if len(avail_ep_files) >= 2:
                series_has_multi_source.add(ep.series_id)
            for mf in avail_ep_files:
                series_file_counts[ep.series_id] += 1
                series_sub_counts[ep.series_id] += len(mf.subtitles)
                if mf.resolution:
                    series_resolutions[ep.series_id].add(mf.resolution)

    rows: list[MediaListItem] = []
    for item in all_items:
        avail_files = [mf for mf in item.files if mf.is_available]
        if item.item_type == "Series":
            source_count = series_file_counts.get(item.id, 0)
            is_multi_source = item.id in series_has_multi_source
            sub_count = series_sub_counts.get(item.id, 0)
            resolutions = sorted(
                series_resolutions.get(item.id, set()),
                key=lambda r: -_RESOLUTION_RANK.get(r.lower(), 0),
            )
            ep_count = ep_counts.get(item.id, 0)
        else:
            source_count = len(avail_files)
            is_multi_source = source_count >= 2
            sub_count = sum(len(mf.subtitles) for mf in avail_files)
            resolutions = sorted(
                {mf.resolution for mf in avail_files if mf.resolution},
                key=lambda r: -_RESOLUTION_RANK.get(r.lower(), 0),
            )
            ep_count = 0
        if multi_source_only and not is_multi_source:
            continue

        tag = item.image_tag or item.id[:12]
        rows.append(
            MediaListItem(
                id=item.id,
                library_id=item.library_id,
                library_name=lib_names.get(item.library_id, ""),
                item_type=item.item_type,
                title=item.title,
                original_title=item.original_title,
                year=item.year,
                tmdb_id=item.tmdb_id,
                match_key=item.match_key,
                match_source=item.match_source,
                metadata_locked=bool(item.metadata_locked),
                scrape_status=compute_scrape_status(item),
                scrape_error=item.scrape_error,
                runtime_ticks=item.runtime_ticks,
                runtime_source=item.runtime_source,
                source_count=source_count,
                subtitle_count=sub_count,
                episode_count=ep_count,
                resolutions=resolutions,
                poster_url=f"/emby/Items/{item.id}/Images/Primary?tag={tag}",
                is_available=item.is_available,
                date_added=_fmt_dt_req(item.date_added),
            )
        )

    sort_key = sort.strip().lower()
    if sort_key == "title":
        rows.sort(key=lambda r: r.title.lower())
    elif sort_key == "year":
        rows.sort(key=lambda r: (-(r.year or 0), r.title.lower()))
    elif sort_key == "source_count":
        rows.sort(key=lambda r: (-r.source_count, r.title.lower()))
    else:
        rows.sort(key=lambda r: r.date_added, reverse=True)

    total = len(rows)
    start = (page - 1) * page_size
    paged = rows[start : start + page_size]
    return MediaListResponse(items=paged, total=total, page=page, page_size=page_size)


async def _build_media_detail_response(
    session: AsyncSession,
    item_id: str,
    *,
    include_unavailable: bool = False,
) -> MediaDetailResponse:
    item = await session.scalar(
        select(MediaItem)
        .where(MediaItem.id == item_id)
        .options(selectinload(MediaItem.files).selectinload(MediaFile.subtitles))
    )
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="媒体项不存在")

    lib = await session.get(Library, item.library_id)
    drives = (await session.scalars(select(DriveAccount))).all()
    drive_map = {d.id: d for d in drives}

    sorted_files = sorted(
        item.files,
        key=lambda mf: (-_RESOLUTION_RANK.get((mf.resolution or "").lower(), 0), mf.id),
    )

    play_rows = (
        await session.execute(
            select(UserPlayState, User.username)
            .join(User, User.id == UserPlayState.user_id)
            .where(UserPlayState.media_item_id == item.id)
            .order_by(UserPlayState.last_played_at.desc().nulls_last())
        )
    ).all()
    play_states = [
        PlayStateDetail(
            user_id=st.user_id,
            username=username,
            position_ticks=int(st.position_ticks or 0),
            played=st.played,
            play_count=st.play_count,
            is_favorite=st.is_favorite,
            last_played_at=_fmt_dt(st.last_played_at),
        )
        for st, username in play_rows
    ]

    seasons_detail: list[SeasonDetail] = []
    if item.item_type == "Series":
        season_stmt = select(MediaItem).where(
            MediaItem.series_id == item.id,
            MediaItem.item_type == "Season",
        )
        ep_stmt = (
            select(MediaItem)
            .where(MediaItem.series_id == item.id, MediaItem.item_type == "Episode")
            .options(selectinload(MediaItem.files).selectinload(MediaFile.subtitles))
        )
        if item.is_available and not include_unavailable:
            season_stmt = season_stmt.where(MediaItem.is_available.is_(True))
            ep_stmt = ep_stmt.where(MediaItem.is_available.is_(True))
        seasons = (
            await session.scalars(
                season_stmt.order_by(MediaItem.season_number.asc(), MediaItem.id.asc())
            )
        ).all()
        episodes = (
            await session.scalars(
                ep_stmt.order_by(MediaItem.season_number.asc(), MediaItem.episode_number.asc())
            )
        ).all()
        eps_by_season: dict[str, list[MediaItem]] = defaultdict(list)
        for ep in episodes:
            if ep.parent_id:
                eps_by_season[ep.parent_id].append(ep)

        for season in seasons:
            s_eps = eps_by_season.get(season.id, [])
            seasons_detail.append(
                SeasonDetail(
                    id=season.id,
                    season_number=season.season_number or 0,
                    title=season.title,
                    episode_count=len(s_eps),
                    episodes=[
                        EpisodeDetail(
                            id=ep.id,
                            season_number=ep.season_number or 0,
                            episode_number=ep.episode_number or 0,
                            title=ep.title,
                            runtime_ticks=ep.runtime_ticks,
                            source_count=sum(1 for mf in ep.files if mf.is_available),
                            media_files=[
                                _serialize_media_file(mf, drive_map) for mf in ep.files
                            ],
                        )
                        for ep in s_eps
                    ],
                )
            )

    tag = item.image_tag or item.id[:12]
    return MediaDetailResponse(
        id=item.id,
        library_id=item.library_id,
        library_name=lib.name if lib else "",
        item_type=item.item_type,
        title=item.title,
        original_title=item.original_title,
        year=item.year,
        tmdb_id=item.tmdb_id,
        match_key=item.match_key,
        match_source=item.match_source,
        metadata_locked=bool(item.metadata_locked),
        scrape_status=compute_scrape_status(item),
        scrape_error=item.scrape_error,
        overview=item.overview,
        genres=_parse_genres(item.genres_json),
        official_rating=item.official_rating,
        community_rating=item.community_rating,
        runtime_ticks=item.runtime_ticks,
        runtime_source=item.runtime_source,
        poster_url=f"/emby/Items/{item.id}/Images/Primary?tag={tag}",
        backdrop_url=f"/emby/Items/{item.id}/Images/Backdrop?tag={tag}",
        is_available=item.is_available,
        date_added=_fmt_dt_req(item.date_added),
        media_files=[_serialize_media_file(mf, drive_map) for mf in sorted_files],
        play_states=play_states,
        seasons=seasons_detail,
    )


@admin_router.get("/media/{item_id}", response_model=MediaDetailResponse)
async def get_media_detail(
    item_id: str,
    include_unavailable: bool = Query(default=False),
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> MediaDetailResponse:
    return await _build_media_detail_response(
        session,
        item_id,
        include_unavailable=include_unavailable,
    )


@admin_router.patch("/media/{item_id}", response_model=MediaDetailResponse)
async def patch_media_item(
    item_id: str,
    payload: MediaPatchRequest,
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> MediaDetailResponse:
    item = await session.get(MediaItem, item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="媒体项不存在")
    if item.item_type not in {"Movie", "Series"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="仅支持锁定/解锁顶层电影或剧集条目",
        )
    item.metadata_locked = payload.metadata_locked
    await session.commit()
    return await _build_media_detail_response(session, item_id)


@admin_router.post("/media/{item_id}/scrape", response_model=MediaScrapeResponse)
async def scrape_media_item_endpoint(
    item_id: str,
    request: Request,
    payload: MediaScrapeRequest | None = Body(default=None),
    _admin: AdminAuthContext = Depends(require_admin),
) -> MediaScrapeResponse:
    scraper: ScraperService = request.app.state.scraper_service
    force = payload.force if payload is not None else False
    try:
        outcome = await scraper.scrape_item(item_id, force=force, use_dir_cache=False)
    except ScraperConfigError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ScraperNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ScraperConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except TmdbError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    async with request.app.state.session_factory() as session:
        detail = await _build_media_detail_response(session, outcome.winner_item_id)
    return MediaScrapeResponse(
        item=detail,
        merged=outcome.merged,
        winner_item_id=outcome.winner_item_id,
        merged_from_item_id=outcome.merged_from_item_id,
    )


@admin_router.post("/media/{item_id}/tmdb-override", response_model=MediaScrapeResponse)
async def override_media_tmdb_endpoint(
    item_id: str,
    payload: TmdbOverrideRequest,
    request: Request,
    _admin: AdminAuthContext = Depends(require_admin),
) -> MediaScrapeResponse:
    scraper: ScraperService = request.app.state.scraper_service
    try:
        outcome = await scraper.override_tmdb(
            item_id,
            tmdb_id=payload.tmdb_id,
            lock_metadata=payload.lock_metadata,
        )
    except ScraperConfigError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ScraperNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except TmdbError as exc:
        code = (
            status.HTTP_404_NOT_FOUND
            if exc.status_code == 404
            else status.HTTP_502_BAD_GATEWAY
        )
        raise HTTPException(status_code=code, detail=str(exc)) from exc

    async with request.app.state.session_factory() as session:
        detail = await _build_media_detail_response(session, outcome.winner_item_id)
    return MediaScrapeResponse(
        item=detail,
        merged=outcome.merged,
        winner_item_id=outcome.winner_item_id,
        merged_from_item_id=outcome.merged_from_item_id,
    )


# ── 5b. TMDB Proxy Search, Item Preview & Authenticated Thumbnail Proxy ──────


def _build_tmdb_proxy_url(poster_path: str | None, size: str = "w185") -> str | None:
    if not poster_path:
        return None
    return f"/api/admin/tmdb/image?path={quote(poster_path, safe='')}&size={size}"


@admin_router.get("/tmdb/search", response_model=TmdbSearchResponse)
async def search_tmdb_endpoint(
    request: Request,
    q: str = Query(min_length=1, max_length=200),
    media_type: Literal["movie", "tv"] = Query(default="movie"),
    year: int | None = Query(default=None, ge=1888, le=2100),
    _admin: AdminAuthContext = Depends(require_admin),
) -> TmdbSearchResponse:
    cipher: CredentialCipher = request.app.state.cipher
    scraper: ScraperService = request.app.state.scraper_service
    async with request.app.state.session_factory() as session:
        cfg = await load_scraper_config(session, cipher)
    if not cfg.tmdb_enabled or not cfg.tmdb_credential:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请先在系统设置中启用并配置 TMDB 凭据",
        )

    async with scraper.create_tmdb_client(cfg) as client:
        try:
            if media_type == "tv":
                candidates = await client.search_tv(q, year=year, language=cfg.tmdb_language)
            else:
                candidates = await client.search_movies(q, year=year, language=cfg.tmdb_language)
        except TmdbError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=str(exc),
            ) from exc

    return TmdbSearchResponse(
        results=[
            TmdbCandidateItem(
                tmdb_id=c.tmdb_id,
                media_type=c.media_type,
                title=c.title,
                original_title=c.original_title,
                year=c.year,
                overview=c.overview,
                vote_average=c.vote_average,
                poster_proxy_url=_build_tmdb_proxy_url(c.poster_path, "w185"),
            )
            for c in candidates
        ]
    )


@admin_router.get("/tmdb/item/{media_type}/{tmdb_id}", response_model=TmdbCandidateItem)
async def get_tmdb_item_preview_endpoint(
    media_type: Literal["movie", "tv"],
    request: Request,
    tmdb_id: int = Path(ge=1, le=2_147_483_647),
    _admin: AdminAuthContext = Depends(require_admin),
) -> TmdbCandidateItem:
    cipher: CredentialCipher = request.app.state.cipher
    scraper: ScraperService = request.app.state.scraper_service
    async with request.app.state.session_factory() as session:
        cfg = await load_scraper_config(session, cipher)
    if not cfg.tmdb_enabled or not cfg.tmdb_credential:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请先在系统设置中启用并配置 TMDB 凭据",
        )

    async with scraper.create_tmdb_client(cfg) as client:
        try:
            if media_type == "tv":
                detail = await client.get_tv_details(
                    tmdb_id,
                    language=cfg.tmdb_language,
                    fallback_en=cfg.tmdb_fallback_en,
                )
                return TmdbCandidateItem(
                    tmdb_id=detail.tmdb_id,
                    media_type="tv",
                    title=detail.title,
                    original_title=detail.original_title,
                    year=detail.year,
                    overview=detail.overview,
                    vote_average=detail.community_rating,
                    poster_proxy_url=_build_tmdb_proxy_url(detail.poster_path, "w185"),
                )
            detail_m = await client.get_movie_details(
                tmdb_id,
                language=cfg.tmdb_language,
                fallback_en=cfg.tmdb_fallback_en,
            )
            return TmdbCandidateItem(
                tmdb_id=detail_m.tmdb_id,
                media_type="movie",
                title=detail_m.title,
                original_title=detail_m.original_title,
                year=detail_m.year,
                overview=detail_m.overview,
                vote_average=detail_m.community_rating,
                poster_proxy_url=_build_tmdb_proxy_url(detail_m.poster_path, "w185"),
            )
        except TmdbError as exc:
            code = (
                status.HTTP_404_NOT_FOUND
                if exc.status_code == 404
                else status.HTTP_502_BAD_GATEWAY
            )
            raise HTTPException(status_code=code, detail=str(exc)) from exc


@admin_router.get("/tmdb/image")
async def proxy_tmdb_thumbnail_endpoint(
    request: Request,
    path: str = Query(min_length=2),
    size: Literal["w92", "w185", "w342"] = Query(default="w185"),
    _admin: AdminAuthContext = Depends(require_admin),
) -> Response:
    asset_service: AssetProxyService = request.app.state.asset_service
    try:
        asset = await asset_service.get_tmdb_proxy_image(path=path, size=size)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except DriveError as exc:
        code = (
            status.HTTP_404_NOT_FOUND
            if exc.status_code == 404
            else status.HTTP_502_BAD_GATEWAY
        )
        raise HTTPException(status_code=code, detail=str(exc)) from exc

    return Response(
        content=asset.data,
        media_type=asset.content_type,
        headers={
            "ETag": asset.etag,
            "Cache-Control": "private, max-age=86400",
            "X-Content-Type-Options": "nosniff",
        },
    )


# ── 6. Users & Sessions ───────────────────────────────────────────────────────


async def _serialize_user_item(session: AsyncSession, user: User) -> UserItem:
    session_count = int(
        await session.scalar(
            select(func.count(UserToken.id)).where(UserToken.user_id == user.id)
        )
        or 0
    )
    last_active = await session.scalar(
        select(func.max(UserToken.last_used_at)).where(UserToken.user_id == user.id)
    )
    return UserItem(
        id=user.id,
        username=user.username,
        is_admin=user.is_admin,
        is_active=user.is_active,
        session_count=session_count,
        last_active_at=_fmt_dt(last_active),
        created_at=_fmt_dt_req(user.created_at),
    )


@admin_router.get("/users", response_model=UserListResponse)
async def list_users(
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> UserListResponse:
    users = (await session.scalars(select(User).order_by(User.created_at.asc()))).all()
    items = [await _serialize_user_item(session, u) for u in users]
    return UserListResponse(items=items)


@admin_router.post("/users", response_model=UserItem, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: UserCreateRequest,
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
    auth_service: AuthService = Depends(get_admin_auth_service),
) -> UserItem:
    try:
        user = await auth_service.create_user(
            session,
            payload.username,
            payload.password,
            is_admin=payload.is_admin,
        )
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return await _serialize_user_item(session, user)


@admin_router.patch("/users/{user_id}", response_model=UserItem)
async def patch_user(
    user_id: str,
    payload: UserPatchRequest,
    admin_ctx: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
    auth_service: AuthService = Depends(get_admin_auth_service),
) -> UserItem:
    if user_id == admin_ctx.user.id:
        if payload.is_active is False:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="不能禁用当前登录账号",
            )
        if payload.is_admin is False:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="不能取消当前账号的管理员权限",
            )
    try:
        user = await auth_service.update_user_flags(
            session,
            user_id,
            is_admin=payload.is_admin,
            is_active=payload.is_active,
        )
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return await _serialize_user_item(session, user)


@admin_router.delete("/users/{user_id}", response_model=OkResponse)
async def delete_user(
    user_id: str,
    admin_ctx: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
    auth_service: AuthService = Depends(get_admin_auth_service),
) -> OkResponse:
    if user_id == admin_ctx.user.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不能删除当前登录账号")
    try:
        await auth_service.delete_user(session, user_id)
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return OkResponse(ok=True)


@admin_router.post("/users/{user_id}/reset-password", response_model=OkResponse)
async def reset_user_password(
    user_id: str,
    payload: ResetPasswordRequest,
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
    auth_service: AuthService = Depends(get_admin_auth_service),
) -> OkResponse:
    if payload.revoke_tokens:
        try:
            await auth_service.change_password(session, user_id, payload.new_password)
        except AuthError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    else:
        user = await session.get(User, user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")
        user.password_hash = hash_password(payload.new_password)
        await session.commit()
    return OkResponse(ok=True)


@admin_router.get("/sessions", response_model=SessionListResponse)
async def list_sessions(
    admin_ctx: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> SessionListResponse:
    rows = (
        await session.execute(
            select(UserToken, User.username)
            .join(User, User.id == UserToken.user_id)
            .order_by(UserToken.last_used_at.desc().nulls_last(), UserToken.created_at.desc())
        )
    ).all()
    items = [
        SessionItem(
            id=tok.id,
            user_id=tok.user_id,
            username=username,
            token_scope=tok.token_scope,
            token_hint=f"••••{tok.token_hash[-4:]}",
            client_name=tok.client_name,
            device_name=tok.device_name,
            device_id=tok.device_id,
            app_version=tok.app_version,
            last_used_at=_fmt_dt(tok.last_used_at),
            expires_at=_fmt_dt(tok.expires_at),
            created_at=_fmt_dt_req(tok.created_at),
            is_current=(tok.id == admin_ctx.token_record.id),
        )
        for tok, username in rows
    ]
    return SessionListResponse(items=items)


@admin_router.delete("/sessions/{token_id}", response_model=OkResponse)
async def revoke_session(
    token_id: str,
    admin_ctx: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> OkResponse:
    if token_id == admin_ctx.token_record.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="不能在此吊销当前管理会话，请使用退出登录",
        )
    token_row = await session.get(UserToken, token_id)
    if token_row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")
    await session.delete(token_row)
    await session.commit()
    return OkResponse(ok=True)


# ── 7. Settings & Scraper Test ────────────────────────────────────────────────


def _build_settings_response(
    settings: Settings,
    cfg: dict[str, str],
    cipher: CredentialCipher,
) -> SettingsResponse:
    raw_ttl = cfg.get("redirect_cache_ttl")
    try:
        ttl = int(raw_ttl) if raw_ttl is not None else settings.redirect_cache_ttl
    except ValueError:
        ttl = settings.redirect_cache_ttl
    scraper_cfg = load_scraper_config_from_map(cfg, cipher)
    return SettingsResponse(
        server_id=cfg.get("server_id", ""),
        server_name=cfg.get("server_name", settings.server_name),
        enable_public_users=cfg.get("enable_public_users", "true").lower() == "true",
        mock_stream_url=cfg.get("mock_stream_url", settings.mock_stream_url),
        redirect_cache_ttl=ttl,
        tmdb_enabled=scraper_cfg.tmdb_enabled,
        tmdb_auth_mode=scraper_cfg.tmdb_auth_mode,
        tmdb_has_credential=scraper_cfg.tmdb_has_credential,
        tmdb_credential_mask=scraper_cfg.tmdb_credential_mask,
        tmdb_language=scraper_cfg.tmdb_language,
        tmdb_fallback_en=scraper_cfg.tmdb_fallback_en,
        auto_scrape_on_scan=scraper_cfg.auto_scrape_on_scan,
        llm_enabled=scraper_cfg.llm_enabled,
        llm_base_url=scraper_cfg.llm_base_url,
        llm_has_api_key=scraper_cfg.llm_has_api_key,
        llm_api_key_mask=scraper_cfg.llm_api_key_mask,
        llm_model=scraper_cfg.llm_model,
        version=__version__,
        db_backend=_db_backend_name(settings.database_url),
        database_location=_safe_database_location(settings.database_url),
        data_dir=str(settings.data_dir),
        cache_dir=str(settings.data_dir / "cache"),
    )


@admin_router.get("/settings", response_model=SettingsResponse)
async def get_settings_endpoint(
    request: Request,
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> SettingsResponse:
    settings: Settings = request.app.state.settings
    cipher: CredentialCipher = request.app.state.cipher
    cfg = await _load_settings_map(session)
    return _build_settings_response(settings, cfg, cipher)


@admin_router.put("/settings", response_model=SettingsResponse)
async def update_settings_endpoint(
    payload: SettingsUpdateRequest,
    request: Request,
    _admin: AdminAuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_admin_db),
) -> SettingsResponse:
    settings: Settings = request.app.state.settings
    playback_service: PlaybackService = request.app.state.playback_service
    asset_service: AssetProxyService = request.app.state.asset_service
    scraper_service: ScraperService = request.app.state.scraper_service
    cipher: CredentialCipher = request.app.state.cipher

    raw_mock_url = payload.mock_stream_url.strip()
    mock_url = (
        _validate_http_url(raw_mock_url, field_name="mock_stream_url")
        if raw_mock_url
        else ""
    )

    existing_cfg_map = await _load_settings_map(session)
    existing_scraper = load_scraper_config_from_map(existing_cfg_map, cipher)

    new_tmdb_enabled = (
        payload.tmdb_enabled
        if payload.tmdb_enabled is not None
        else existing_scraper.tmdb_enabled
    )
    new_tmdb_auth_mode = (
        payload.tmdb_auth_mode
        if payload.tmdb_auth_mode is not None
        else existing_scraper.tmdb_auth_mode
    )
    new_tmdb_language = (
        payload.tmdb_language.strip()
        if payload.tmdb_language is not None and payload.tmdb_language.strip()
        else existing_scraper.tmdb_language
    )
    new_tmdb_fallback_en = (
        payload.tmdb_fallback_en
        if payload.tmdb_fallback_en is not None
        else existing_scraper.tmdb_fallback_en
    )
    new_auto_scrape = (
        payload.auto_scrape_on_scan
        if payload.auto_scrape_on_scan is not None
        else existing_scraper.auto_scrape_on_scan
    )

    new_llm_enabled = (
        payload.llm_enabled
        if payload.llm_enabled is not None
        else existing_scraper.llm_enabled
    )
    if payload.llm_base_url is not None:
        raw_llm_url = payload.llm_base_url.strip()
        if raw_llm_url:
            try:
                new_llm_base_url = validate_llm_base_url(raw_llm_url)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"llm_base_url 无效：{exc}",
                ) from exc
        else:
            new_llm_base_url = ""
    else:
        new_llm_base_url = existing_scraper.llm_base_url

    new_llm_model = (
        payload.llm_model.strip()
        if payload.llm_model is not None
        else existing_scraper.llm_model
    )
    if new_llm_enabled:
        if not new_llm_base_url:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="启用 LLM 辅助解析时必须填写合法的 llm_base_url",
            )
        if not new_llm_model:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="启用 LLM 辅助解析时必须填写 llm_model",
            )
    if not new_llm_model:
        new_llm_model = "gpt-4o-mini"

    new_tmdb_cred = (
        payload.tmdb_credential.strip()
        if payload.tmdb_credential is not None and payload.tmdb_credential.strip()
        else existing_scraper.tmdb_credential
    )
    if payload.llm_api_key is not None and payload.llm_api_key.strip():
        new_llm_key = payload.llm_api_key.strip()
    elif (
        new_llm_base_url
        and existing_scraper.llm_base_url
        and normalize_url_origin(new_llm_base_url)
        == normalize_url_origin(existing_scraper.llm_base_url)
    ):
        new_llm_key = existing_scraper.llm_api_key
    else:
        new_llm_key = ""
    encrypted_scraper_secrets = cipher.encrypt_json(
        {
            "tmdb_credential": new_tmdb_cred,
            "llm_api_key": new_llm_key,
        }
    )

    updates = {
        "server_name": payload.server_name.strip(),
        "enable_public_users": "true" if payload.enable_public_users else "false",
        "mock_stream_url": mock_url,
        "redirect_cache_ttl": str(payload.redirect_cache_ttl),
        "tmdb_enabled": "true" if new_tmdb_enabled else "false",
        "tmdb_auth_mode": new_tmdb_auth_mode,
        "tmdb_language": new_tmdb_language,
        "tmdb_fallback_en": "true" if new_tmdb_fallback_en else "false",
        "auto_scrape_on_scan": "true" if new_auto_scrape else "false",
        "llm_enabled": "true" if new_llm_enabled else "false",
        "llm_base_url": new_llm_base_url,
        "llm_model": new_llm_model,
        SCRAPER_SECRETS_KEY: encrypted_scraper_secrets,
    }
    await upsert_system_settings(session, updates)

    # Keep existing mock drive credentials aligned so mock_stream_url hot-reloads cleanly
    mock_drives = (
        await session.scalars(select(DriveAccount).where(DriveAccount.provider_type == "mock"))
    ).all()
    for mock_drive in mock_drives:
        creds = _decrypt_creds_safe(cipher, mock_drive.encrypted_credentials)
        if creds.get("mock_stream_url") != mock_url:
            creds["mock_stream_url"] = mock_url
            mock_drive.encrypted_credentials = cipher.encrypt_json(creds)

    await session.commit()

    # Apply immediately to in-memory services and invalidate cached mock direct URLs
    playback_service.update_runtime_config(
        redirect_cache_ttl=payload.redirect_cache_ttl,
        mock_stream_url=mock_url,
    )
    for mock_drive in mock_drives:
        playback_service.invalidate_drive_account(mock_drive.id)
    asset_service.set_mock_stream_url(mock_url)
    scraper_service.set_mock_stream_url(mock_url)

    cfg = await _load_settings_map(session)
    return _build_settings_response(settings, cfg, cipher)


@admin_router.post("/settings/test-tmdb", response_model=ScraperTestResponse)
async def test_tmdb_connection_endpoint(
    payload: TmdbTestRequest,
    request: Request,
    _admin: AdminAuthContext = Depends(require_admin),
) -> ScraperTestResponse:
    cipher: CredentialCipher = request.app.state.cipher
    scraper: ScraperService = request.app.state.scraper_service
    async with request.app.state.session_factory() as session:
        cfg = await load_scraper_config(session, cipher)

    effective_cred = (
        payload.credential.strip()
        if payload.credential is not None and payload.credential.strip()
        else cfg.tmdb_credential
    )
    if not effective_cred:
        return ScraperTestResponse(ok=False, latency_ms=0, message="请先填写 TMDB 凭据")

    test_cfg = replace(
        cfg,
        tmdb_auth_mode=payload.auth_mode,
        tmdb_credential=effective_cred,
    )
    async with scraper.create_tmdb_client(test_cfg) as client:
        ok, latency_ms, message = await client.test_connection(
            language=payload.language.strip() or cfg.tmdb_language
        )
    return ScraperTestResponse(ok=ok, latency_ms=latency_ms, message=message)


@admin_router.post("/settings/test-llm", response_model=ScraperTestResponse)
async def test_llm_connection_endpoint(
    payload: LlmTestRequest,
    request: Request,
    _admin: AdminAuthContext = Depends(require_admin),
) -> ScraperTestResponse:
    cipher: CredentialCipher = request.app.state.cipher
    async with request.app.state.session_factory() as session:
        cfg = await load_scraper_config(session, cipher)

    raw_base_url = payload.base_url.strip()
    effective_base_raw = raw_base_url or cfg.llm_base_url
    if not effective_base_raw:
        return ScraperTestResponse(ok=False, latency_ms=0, message="请先填写 LLM Base URL")

    try:
        validated_base_url = validate_llm_base_url(effective_base_raw)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"LLM Base URL 无效：{exc}",
        ) from exc

    # Credential-exfiltration guard: only reuse saved llm_api_key when base_url is omitted
    # OR matches the saved llm_base_url's (scheme, host, port).
    provided_key = (payload.api_key or "").strip()
    if provided_key:
        effective_key = provided_key
    elif cfg.llm_api_key and (
        not raw_base_url
        or (
            cfg.llm_base_url
            and normalize_url_origin(validated_base_url)
            == normalize_url_origin(cfg.llm_base_url)
        )
    ):
        effective_key = cfg.llm_api_key
    else:
        effective_key = ""

    effective_model = payload.model.strip() or cfg.llm_model or "gpt-4o-mini"
    async with OpenAICompatibleLlmClient(
        base_url=validated_base_url,
        api_key=effective_key,
        model=effective_model,
    ) as client:
        ok, latency_ms, message = await client.test_connection()
    return ScraperTestResponse(ok=ok, latency_ms=latency_ms, message=message)
