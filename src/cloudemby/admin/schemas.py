"""Pydantic schemas strictly matching docs/ADMIN_API_CONTRACT.md."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

# ── 1. Health & Auth ──────────────────────────────────────────────────────────


class AuthInfoResponse(BaseModel):
    server_id: str
    server_name: str
    version: str


class AdminLoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1)


class AuthUserSummary(BaseModel):
    id: str
    username: str
    is_admin: bool
    is_active: bool


class AdminLoginResponse(BaseModel):
    token: str
    expires_at: str | None = None
    user: AuthUserSummary


class OkResponse(BaseModel):
    ok: bool = True


# ── 2. Dashboard ──────────────────────────────────────────────────────────────


class DashboardCounts(BaseModel):
    libraries: int
    media_items: int
    movies: int
    series: int
    episodes: int
    media_files: int
    subtitles: int
    drives_total: int
    drives_enabled: int
    users_total: int


class DashboardCache(BaseModel):
    entries: int
    maxsize: int
    hits: int
    misses: int
    hit_rate: float | None = None
    ttl_seconds: int


class DashboardDriveItem(BaseModel):
    id: str
    name: str
    provider_type: str
    base_url: str
    app_id_mask: str | None = None
    auth_status: Literal["authorized", "expiring_soon", "reauth_required"] | None = None
    stream_mode: Literal["proxy", "redirect"] | None = None
    is_enabled: bool
    rate_limit_qps: float
    mount_count: int


class ScanTaskItem(BaseModel):
    id: str
    library_mount_id: str | None = None
    library_name: str | None = None
    mount_path: str | None = None
    status: str
    scan_mode: str = "full"
    trigger_source: str = "manual"
    scanned_dirs: int
    skipped_dirs: int = 0
    added_files: int
    updated_files: int
    unavailable_files: int
    error_message: str | None = None
    started_at: str | None = None
    finished_at: str | None = None


class DashboardResponse(BaseModel):
    server_id: str
    server_name: str
    version: str
    db_backend: str
    counts: DashboardCounts
    cache: DashboardCache
    drives: list[DashboardDriveItem]
    recent_scans: list[ScanTaskItem]


# ── 3. Drives ─────────────────────────────────────────────────────────────────


DriveProviderType = Literal["mock", "openlist", "115_open", "baidu_netdisk"]
DriveAuthMode = Literal[
    "token",
    "password",
    "mock",
    "pkce_oauth",
    "baidu_device_oauth",
    "baidu_token",
]
BaiduStreamMode = Literal["proxy", "redirect"]


class DriveItem(BaseModel):
    id: str
    name: str
    provider_type: str
    base_url: str
    public_base_url: str | None = None
    auth_mode: str
    has_credentials: bool
    credential_mask: str
    app_id_mask: str | None = None
    auth_status: Literal["authorized", "expiring_soon", "reauth_required"] | None = None
    token_expires_at: str | None = None
    username_hint: str | None = None
    stream_mode: BaiduStreamMode | None = None
    rate_limit_qps: float
    is_enabled: bool
    mount_count: int
    created_at: str
    updated_at: str


class DriveListResponse(BaseModel):
    items: list[DriveItem]


class DriveCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    provider_type: DriveProviderType
    base_url: str = ""
    public_base_url: str | None = None
    auth_mode: DriveAuthMode = "token"
    token: str | None = None
    username: str | None = None
    password: str | None = None
    app_key: str | None = None
    secret_key: str | None = None
    access_token: str | None = None
    refresh_token: str | None = None
    stream_mode: BaiduStreamMode | None = None
    rate_limit_qps: float = Field(default=2.0, ge=0.5, le=50.0)
    is_enabled: bool = True


class DriveUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    provider_type: DriveProviderType | None = None
    base_url: str | None = None
    public_base_url: str | None = None
    auth_mode: DriveAuthMode | None = None
    token: str | None = None
    username: str | None = None
    password: str | None = None
    app_key: str | None = None
    secret_key: str | None = None
    access_token: str | None = None
    refresh_token: str | None = None
    stream_mode: BaiduStreamMode | None = None
    rate_limit_qps: float | None = Field(default=None, ge=0.5, le=50.0)
    is_enabled: bool | None = None


class Drive115AuthStartRequest(BaseModel):
    drive_id: str | None = None
    name: str | None = Field(default=None, min_length=1, max_length=128)
    app_id: str | None = Field(default=None, max_length=128)
    rate_limit_qps: float | None = Field(default=None, ge=0.5, le=3.0)


class Drive115AuthStartResponse(BaseModel):
    session_id: str
    mode: Literal["create", "reauth"]
    qr_image_data_url: str
    expires_at: str
    poll_interval_ms: int


class Drive115AuthStatusResponse(BaseModel):
    session_id: str
    status: Literal[
        "waiting",
        "scanned",
        "authorized",
        "expired",
        "canceled",
        "failed",
    ]
    message: str
    expires_at: str
    drive: DriveItem | None = None


class BaiduAuthStartRequest(BaseModel):
    drive_id: str | None = None
    name: str | None = Field(default=None, min_length=1, max_length=128)
    app_key: str | None = Field(default=None, max_length=128)
    secret_key: str | None = Field(default=None, max_length=256)
    rate_limit_qps: float | None = Field(default=None, ge=0.5, le=5.0)
    stream_mode: BaiduStreamMode | None = None


class BaiduAuthStartResponse(BaseModel):
    session_id: str
    mode: Literal["create", "reauth"]
    qr_image_data_url: str
    user_code: str
    verification_url: str
    expires_at: str
    poll_interval_ms: int


class BaiduAuthStatusResponse(BaseModel):
    session_id: str
    status: Literal[
        "waiting",
        "authorized",
        "expired",
        "canceled",
        "failed",
    ]
    message: str
    expires_at: str
    poll_interval_ms: int | None = None
    drive: DriveItem | None = None


class DriveTestRequest(BaseModel):
    drive_id: str | None = None
    provider_type: DriveProviderType | None = None
    base_url: str | None = None
    public_base_url: str | None = None
    auth_mode: DriveAuthMode | None = None
    token: str | None = None
    username: str | None = None
    password: str | None = None
    app_key: str | None = None
    secret_key: str | None = None
    access_token: str | None = None
    refresh_token: str | None = None
    stream_mode: BaiduStreamMode | None = None


class DriveTestResponse(BaseModel):
    ok: bool
    latency_ms: int
    message: str


class BrowseEntry(BaseModel):
    name: str
    path: str
    external_id: str
    is_dir: bool
    size: int
    modified_at: str | None = None


class DriveBrowseResponse(BaseModel):
    path: str
    parent_path: str | None = None
    external_id: str
    parent_external_id: str | None = None
    entries: list[BrowseEntry]


# ── 4. Libraries, Mounts & Scans ──────────────────────────────────────────────


class MountItem(BaseModel):
    id: str
    library_id: str
    drive_account_id: str
    drive_name: str
    drive_type: str
    root_external_id: str
    root_path: str
    scan_mode: Literal["full", "incremental"] = "full"
    scan_interval_minutes: int = 0
    next_scheduled_scan_at: str | None = None
    last_scanned_at: str | None = None
    latest_scan: ScanTaskItem | None = None


class LibraryItem(BaseModel):
    id: str
    name: str
    collection_type: str
    sort_order: int
    item_count: int
    file_count: int
    mounts: list[MountItem]
    created_at: str
    updated_at: str


class LibraryListResponse(BaseModel):
    items: list[LibraryItem]


class LibraryCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    collection_type: Literal["movies", "tvshows"]
    sort_order: int = 0


class LibraryUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    sort_order: int | None = None


class MountCreateRequest(BaseModel):
    drive_account_id: str = Field(min_length=1, max_length=32)
    root_external_id: str = "/"
    root_path: str = "/"
    scan_mode: Literal["full", "incremental"] = "incremental"
    scan_interval_minutes: Literal[0, 15, 30, 60, 360, 1440] = 0


class MountUpdateRequest(BaseModel):
    scan_mode: Literal["full", "incremental"] | None = None
    scan_interval_minutes: Literal[0, 15, 30, 60, 360, 1440] | None = None


class ScanTriggerRequest(BaseModel):
    scan_mode: Literal["full", "incremental"] | None = None


class ScanTaskListResponse(BaseModel):
    items: list[ScanTaskItem]


class LibraryScanResponse(BaseModel):
    tasks: list[ScanTaskItem]


# ── 5. Media Explorer ─────────────────────────────────────────────────────────


class MediaListItem(BaseModel):
    id: str
    library_id: str
    library_name: str
    item_type: str
    title: str
    original_title: str | None = None
    year: int | None = None
    tmdb_id: int | None = None
    match_key: str
    match_source: str
    metadata_locked: bool = False
    scrape_status: Literal["scraped", "unscraped", "failed"] = "unscraped"
    scrape_error: str | None = None
    runtime_ticks: int | None = None
    runtime_source: str
    source_count: int
    subtitle_count: int
    episode_count: int
    resolutions: list[str]
    poster_url: str
    is_available: bool
    date_added: str


class MediaListResponse(BaseModel):
    items: list[MediaListItem]
    total: int
    page: int
    page_size: int


class MediaSubtitleItem(BaseModel):
    id: str
    file_name: str
    codec: str
    language: str
    display_title: str
    is_default: bool
    is_forced: bool


class MediaFileDetail(BaseModel):
    id: str
    drive_account_id: str
    drive_name: str
    drive_type: str
    file_name: str
    file_path: str
    file_size: int
    container: str | None = None
    resolution: str | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    hdr_type: str | None = None
    runtime_ticks: int | None = None
    is_available: bool
    scrape_status: str
    subtitles: list[MediaSubtitleItem]


class PlayStateDetail(BaseModel):
    user_id: str
    username: str
    position_ticks: int
    played: bool
    play_count: int
    is_favorite: bool
    last_played_at: str | None = None


class EpisodeDetail(BaseModel):
    id: str
    season_number: int
    episode_number: int
    title: str
    runtime_ticks: int | None = None
    source_count: int
    media_files: list[MediaFileDetail]


class SeasonDetail(BaseModel):
    id: str
    season_number: int
    title: str
    episode_count: int
    episodes: list[EpisodeDetail]


class MediaDetailResponse(BaseModel):
    id: str
    library_id: str
    library_name: str
    item_type: str
    title: str
    original_title: str | None = None
    year: int | None = None
    tmdb_id: int | None = None
    match_key: str
    match_source: str
    metadata_locked: bool = False
    scrape_status: Literal["scraped", "unscraped", "failed"] = "unscraped"
    scrape_error: str | None = None
    overview: str | None = None
    genres: list[str]
    official_rating: str | None = None
    community_rating: float | None = None
    runtime_ticks: int | None = None
    runtime_source: str
    poster_url: str
    backdrop_url: str
    is_available: bool
    date_added: str
    media_files: list[MediaFileDetail]
    play_states: list[PlayStateDetail]
    seasons: list[SeasonDetail]


class MediaPatchRequest(BaseModel):
    metadata_locked: bool


class MediaScrapeRequest(BaseModel):
    force: bool = False


class MediaScrapeResponse(BaseModel):
    item: MediaDetailResponse
    merged: bool
    winner_item_id: str
    merged_from_item_id: str | None = None


class TmdbOverrideRequest(BaseModel):
    tmdb_id: int = Field(ge=1, le=2_147_483_647)
    lock_metadata: bool = True


class TmdbCandidateItem(BaseModel):
    tmdb_id: int
    media_type: Literal["movie", "tv"]
    title: str
    original_title: str | None = None
    year: int | None = None
    overview: str | None = None
    vote_average: float | None = None
    poster_proxy_url: str | None = None


class TmdbSearchResponse(BaseModel):
    results: list[TmdbCandidateItem]


class LibraryScrapeRequest(BaseModel):
    force: bool = False


class ScrapeTaskItem(BaseModel):
    id: str
    library_id: str
    library_name: str | None = None
    status: str
    total_items: int
    processed_items: int
    succeeded_items: int
    failed_items: int
    skipped_locked_items: int
    error_message: str | None = None
    started_at: str | None = None
    finished_at: str | None = None


class ScrapeTaskListResponse(BaseModel):
    items: list[ScrapeTaskItem]


# ── 6. Users & Sessions ───────────────────────────────────────────────────────


class UserItem(BaseModel):
    id: str
    username: str
    is_admin: bool
    is_active: bool
    session_count: int
    last_active_at: str | None = None
    created_at: str


class UserListResponse(BaseModel):
    items: list[UserItem]


class UserCreateRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=6)
    is_admin: bool = False


class UserPatchRequest(BaseModel):
    is_active: bool | None = None
    is_admin: bool | None = None


class ResetPasswordRequest(BaseModel):
    new_password: str = Field(min_length=6)
    revoke_tokens: bool = True


class SessionItem(BaseModel):
    id: str
    user_id: str
    username: str
    token_scope: str
    token_hint: str
    client_name: str | None = None
    device_name: str | None = None
    device_id: str | None = None
    app_version: str | None = None
    last_used_at: str | None = None
    expires_at: str | None = None
    created_at: str
    is_current: bool


class SessionListResponse(BaseModel):
    items: list[SessionItem]


# ── 7. Settings & Scraper Test ────────────────────────────────────────────────


class SettingsResponse(BaseModel):
    server_id: str
    server_name: str
    enable_public_users: bool
    mock_stream_url: str
    redirect_cache_ttl: int
    tmdb_enabled: bool = False
    tmdb_auth_mode: Literal["bearer", "api_key"] = "bearer"
    tmdb_has_credential: bool = False
    tmdb_credential_mask: str = ""
    tmdb_language: str = "zh-CN"
    tmdb_fallback_en: bool = True
    auto_scrape_on_scan: bool = False
    llm_enabled: bool = False
    llm_base_url: str = ""
    llm_has_api_key: bool = False
    llm_api_key_mask: str = ""
    llm_model: str = "gpt-4o-mini"
    version: str
    db_backend: str
    database_location: str
    data_dir: str
    cache_dir: str


class SettingsUpdateRequest(BaseModel):
    server_name: str = Field(min_length=1, max_length=128)
    enable_public_users: bool
    mock_stream_url: str = ""
    redirect_cache_ttl: int = Field(ge=900, le=1800)
    tmdb_enabled: bool | None = None
    tmdb_auth_mode: Literal["bearer", "api_key"] | None = None
    tmdb_credential: str | None = None
    tmdb_language: str | None = Field(default=None, min_length=2, max_length=16)
    tmdb_fallback_en: bool | None = None
    auto_scrape_on_scan: bool | None = None
    llm_enabled: bool | None = None
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = Field(default=None, max_length=128)


class TmdbTestRequest(BaseModel):
    auth_mode: Literal["bearer", "api_key"] = "bearer"
    credential: str | None = None
    language: str = "zh-CN"


class LlmTestRequest(BaseModel):
    base_url: str = ""
    api_key: str | None = None
    model: str = "gpt-4o-mini"


class ScraperTestResponse(BaseModel):
    ok: bool
    latency_ms: int
    message: str
