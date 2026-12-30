// Strictly aligned with docs/ADMIN_API_CONTRACT.md

export interface HealthResponse {
  status: string;
  version: string;
  db_backend: string;
}

export interface AuthInfoResponse {
  server_id: string;
  server_name: string;
  version: string;
}

export interface AuthUser {
  id: string;
  username: string;
  is_admin: boolean;
  is_active: boolean;
}

export interface LoginRequest {
  username: string;
  password: string;
}

export interface LoginResponse {
  token: string;
  expires_at: string | null;
  user: AuthUser;
}

export interface OkResponse {
  ok: boolean;
}

// Dashboard
export interface DashboardCounts {
  libraries: number;
  media_items: number;
  movies: number;
  series: number;
  episodes: number;
  media_files: number;
  subtitles: number;
  drives_total: number;
  drives_enabled: number;
  users_total: number;
}

export interface DashboardCacheStats {
  entries: number;
  maxsize: number;
  hits: number;
  misses: number;
  hit_rate: number | null;
  ttl_seconds: number;
}

export interface DashboardDriveSummary {
  id: string;
  name: string;
  provider_type: DriveProviderType;
  base_url: string;
  app_id_mask: string | null;
  auth_status: DriveAuthStatus | null;
  stream_mode: BaiduStreamMode | null;
  is_enabled: boolean;
  rate_limit_qps: number;
  mount_count: number;
}

export type DashboardDriveItem = DashboardDriveSummary;

export type ScanStatus = 'pending' | 'running' | 'succeeded' | 'failed';
export type ScanMode = 'incremental' | 'full';
export type ScanTriggerSource = 'manual' | 'scheduled';
export type ScanIntervalMinutes = 0 | 15 | 30 | 60 | 360 | 1440;

export interface ScanTaskItem {
  id: string;
  library_mount_id: string | null;
  library_name: string | null;
  mount_path: string | null;
  status: ScanStatus;
  scan_mode: ScanMode;
  trigger_source: ScanTriggerSource;
  scanned_dirs: number;
  skipped_dirs: number;
  added_files: number;
  updated_files: number;
  unavailable_files: number;
  error_message: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface DashboardResponse {
  server_id: string;
  server_name: string;
  version: string;
  db_backend: string;
  counts: DashboardCounts;
  cache: DashboardCacheStats;
  drives: DashboardDriveSummary[];
  recent_scans: ScanTaskItem[];
}

// Drives
export type DriveProviderType = 'mock' | 'openlist' | '115_open' | 'baidu_netdisk';
export type DriveAuthMode =
  | 'mock'
  | 'token'
  | 'password'
  | 'pkce_oauth'
  | 'baidu_device_oauth'
  | 'baidu_token';
export type DriveAuthStatus = 'authorized' | 'expiring_soon' | 'reauth_required';
export type BaiduStreamMode = 'proxy' | 'redirect';
export type Drive115AuthPollStatus =
  | 'waiting'
  | 'scanned'
  | 'authorized'
  | 'expired'
  | 'canceled'
  | 'failed';
export type DriveBaiduAuthPollStatus =
  | 'waiting'
  | 'authorized'
  | 'expired'
  | 'canceled'
  | 'failed';

export interface DriveItem {
  id: string;
  name: string;
  provider_type: DriveProviderType;
  base_url: string;
  public_base_url: string | null;
  auth_mode: DriveAuthMode;
  has_credentials: boolean;
  credential_mask: string;
  app_id_mask: string | null;
  auth_status: DriveAuthStatus | null;
  stream_mode: BaiduStreamMode | null;
  token_expires_at: string | null;
  username_hint: string | null;
  rate_limit_qps: number;
  is_enabled: boolean;
  mount_count: number;
  created_at: string;
  updated_at: string;
}

export interface Drive115AuthStartRequest {
  drive_id?: string | null;
  name?: string | null;
  app_id?: string | null;
  rate_limit_qps?: number;
}

export interface Drive115AuthStartResponse {
  session_id: string;
  mode: 'create' | 'reauth';
  qr_image_data_url: string;
  expires_at: string;
  poll_interval_ms: number;
}

export interface Drive115AuthStatusResponse {
  session_id: string;
  status: Drive115AuthPollStatus;
  message: string;
  expires_at: string;
  drive: DriveItem | null;
}

export interface DriveBaiduAuthStartRequest {
  drive_id?: string | null;
  name?: string;
  app_key?: string;
  secret_key?: string;
  rate_limit_qps?: number;
  stream_mode?: BaiduStreamMode;
}

export interface DriveBaiduAuthStartResponse {
  session_id: string;
  mode: 'create' | 'reauth';
  qr_image_data_url: string;
  user_code: string;
  verification_url: string;
  expires_at: string;
  poll_interval_ms: number;
}

export interface DriveBaiduAuthStatusResponse {
  session_id: string;
  status: DriveBaiduAuthPollStatus;
  message: string;
  expires_at: string;
  poll_interval_ms?: number | null;
  drive: DriveItem | null;
}

export interface DriveListResponse {
  items: DriveItem[];
}

export interface DriveCreateRequest {
  name: string;
  provider_type: 'openlist' | 'baidu_netdisk';
  base_url?: string;
  public_base_url?: string | null;
  auth_mode: 'token' | 'password' | 'baidu_token';
  token?: string | null;
  username?: string | null;
  password?: string | null;
  access_token?: string | null;
  refresh_token?: string | null;
  app_key?: string | null;
  secret_key?: string | null;
  stream_mode?: BaiduStreamMode | null;
  rate_limit_qps: number;
  is_enabled: boolean;
}

export interface DriveUpdateRequest {
  name?: string;
  provider_type?: DriveProviderType;
  base_url?: string;
  public_base_url?: string | null;
  auth_mode?: DriveAuthMode;
  token?: string | null;
  username?: string | null;
  password?: string | null;
  access_token?: string | null;
  refresh_token?: string | null;
  app_key?: string | null;
  secret_key?: string | null;
  stream_mode?: BaiduStreamMode | null;
  rate_limit_qps?: number;
  is_enabled?: boolean;
}

export interface DriveTestRequest {
  drive_id?: string;
  provider_type: DriveProviderType;
  base_url?: string;
  public_base_url?: string | null;
  auth_mode?: DriveAuthMode;
  token?: string | null;
  username?: string | null;
  password?: string | null;
  access_token?: string | null;
  refresh_token?: string | null;
  app_key?: string | null;
  secret_key?: string | null;
  stream_mode?: BaiduStreamMode | null;
}

export interface DriveTestResponse {
  ok: boolean;
  latency_ms: number;
  message: string;
}

export interface BrowseEntry {
  name: string;
  path: string;
  external_id: string;
  is_dir: boolean;
  size: number;
  modified_at: string | null;
}

export interface DriveBrowseResponse {
  path: string;
  parent_path: string | null;
  external_id: string;
  parent_external_id: string | null;
  entries: BrowseEntry[];
}

export type BrowseResponse = DriveBrowseResponse;

// Libraries & Mounts
export type CollectionType = 'movies' | 'tvshows';

export interface MountItem {
  id: string;
  library_id: string;
  drive_account_id: string;
  drive_name: string;
  drive_type: DriveProviderType;
  root_external_id: string;
  root_path: string;
  scan_mode: ScanMode;
  scan_interval_minutes: ScanIntervalMinutes;
  next_scheduled_scan_at: string | null;
  last_scanned_at: string | null;
  latest_scan: ScanTaskItem | null;
}

export interface LibraryItem {
  id: string;
  name: string;
  collection_type: CollectionType;
  sort_order: number;
  item_count: number;
  file_count: number;
  mounts: MountItem[];
  created_at: string;
  updated_at: string;
}

export interface LibraryListResponse {
  items: LibraryItem[];
}

export interface LibraryCreateRequest {
  name: string;
  collection_type: CollectionType;
  sort_order: number;
}

export interface LibraryUpdateRequest {
  name?: string;
  sort_order?: number;
}

export interface MountCreateRequest {
  drive_account_id: string;
  root_external_id: string;
  root_path: string;
  scan_mode?: ScanMode;
  scan_interval_minutes?: ScanIntervalMinutes;
}

export interface MountUpdateRequest {
  scan_mode?: ScanMode;
  scan_interval_minutes?: ScanIntervalMinutes;
}

export interface ScanTriggerRequest {
  scan_mode?: ScanMode;
}

export interface LibraryScanResponse {
  tasks: ScanTaskItem[];
}

export interface ScanTaskListResponse {
  items: ScanTaskItem[];
}

// Media
export type MediaItemType = 'Movie' | 'Series' | 'Season' | 'Episode';
export type MediaSortField = 'date_added' | 'title' | 'year' | 'source_count';
export type ScrapeStatus = 'scraped' | 'unscraped' | 'failed';
export type ScrapeStatusFilter = '' | 'scraped' | 'unscraped' | 'failed' | 'locked';
export type MatchSource = 'filename' | 'nfo' | 'rule' | 'llm' | 'tmdb' | 'manual';

export interface MediaQueryParams {
  library_id?: string;
  item_type?: '' | 'Movie' | 'Series';
  scrape_status?: ScrapeStatusFilter;
  q?: string;
  multi_source_only?: boolean;
  sort?: MediaSortField;
  page?: number;
  page_size?: number;
}

export interface MediaSummaryItem {
  id: string;
  library_id: string;
  library_name: string;
  item_type: MediaItemType;
  title: string;
  original_title: string | null;
  year: number | null;
  tmdb_id: number | null;
  match_key: string | null;
  match_source: MatchSource | null;
  metadata_locked: boolean;
  scrape_status: ScrapeStatus;
  scrape_error: string | null;
  runtime_ticks: number | null;
  runtime_source: string | null;
  source_count: number;
  subtitle_count: number;
  episode_count: number;
  resolutions: string[];
  poster_url: string | null;
  is_available: boolean;
  date_added: string;
}

export interface MediaListResponse {
  items: MediaSummaryItem[];
  total: number;
  page: number;
  page_size: number;
}

export interface MediaSubtitleItem {
  id: string;
  file_name: string;
  codec: string;
  language: string | null;
  display_title: string;
  is_default: boolean;
  is_forced: boolean;
}

export interface MediaFileItem {
  id: string;
  drive_account_id: string;
  drive_name: string;
  drive_type: DriveProviderType;
  file_name: string;
  file_path: string;
  file_size: number;
  container: string | null;
  resolution: string | null;
  video_codec: string | null;
  audio_codec: string | null;
  hdr_type: string | null;
  runtime_ticks: number | null;
  is_available: boolean;
  scrape_status: string | null;
  subtitles: MediaSubtitleItem[];
}

export interface MediaPlayStateItem {
  user_id: string;
  username: string;
  position_ticks: number;
  played: boolean;
  play_count: number;
  is_favorite: boolean;
  last_played_at: string | null;
}

export interface MediaEpisodeItem {
  id: string;
  season_number: number;
  episode_number: number;
  title: string;
  runtime_ticks: number | null;
  source_count: number;
  media_files: MediaFileItem[];
}

export interface MediaSeasonItem {
  id: string;
  season_number: number;
  title: string;
  episode_count: number;
  episodes: MediaEpisodeItem[];
}

export interface MediaDetailItem {
  id: string;
  library_id: string;
  library_name: string;
  item_type: MediaItemType;
  title: string;
  original_title: string | null;
  year: number | null;
  tmdb_id: number | null;
  match_key: string | null;
  match_source: MatchSource | null;
  metadata_locked: boolean;
  scrape_status: ScrapeStatus;
  scrape_error: string | null;
  overview: string | null;
  genres: string[];
  official_rating: string | null;
  community_rating: number | null;
  runtime_ticks: number | null;
  runtime_source: string | null;
  poster_url: string | null;
  backdrop_url: string | null;
  is_available: boolean;
  date_added: string;
  media_files: MediaFileItem[];
  play_states: MediaPlayStateItem[];
  seasons: MediaSeasonItem[];
}

export interface MediaPatchRequest {
  metadata_locked: boolean;
}

export interface MediaScrapeRequest {
  force?: boolean;
}

export interface TmdbOverrideRequest {
  tmdb_id: number;
  lock_metadata: boolean;
}

export interface MediaScrapeResponse {
  item: MediaDetailItem;
  merged: boolean;
  winner_item_id: string;
  merged_from_item_id: string | null;
}

export interface TmdbCandidateItem {
  tmdb_id: number;
  media_type: 'movie' | 'tv';
  title: string;
  original_title: string | null;
  year: number | null;
  overview: string | null;
  vote_average: number | null;
  poster_proxy_url: string | null;
}

export interface TmdbSearchResponse {
  results: TmdbCandidateItem[];
}

// Scrape Tasks
export type ScrapeTaskStatus = 'pending' | 'running' | 'succeeded' | 'failed';

export interface ScrapeTaskItem {
  id: string;
  library_id: string;
  library_name: string | null;
  status: ScrapeTaskStatus;
  total_items: number;
  processed_items: number;
  succeeded_items: number;
  failed_items: number;
  skipped_locked_items: number;
  error_message: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface ScrapeTaskListResponse {
  items: ScrapeTaskItem[];
}

export interface LibraryScrapeRequest {
  force?: boolean;
}

// Users & Sessions
export interface UserItem {
  id: string;
  username: string;
  is_admin: boolean;
  is_active: boolean;
  session_count: number;
  last_active_at: string | null;
  created_at: string;
}

export interface UserListResponse {
  items: UserItem[];
}

export interface UserCreateRequest {
  username: string;
  password: string;
  is_admin: boolean;
}

export interface UserUpdateRequest {
  is_active?: boolean;
  is_admin?: boolean;
}

export interface UserResetPasswordRequest {
  new_password: string;
  revoke_tokens: boolean;
}

export interface SessionItem {
  id: string;
  user_id: string;
  username: string;
  token_scope: 'admin' | 'emby' | string;
  token_hint: string;
  client_name: string | null;
  device_name: string | null;
  device_id: string | null;
  app_version: string | null;
  last_used_at: string | null;
  expires_at: string | null;
  created_at: string;
  is_current: boolean;
}

export interface SessionListResponse {
  items: SessionItem[];
}

// Settings
export type TmdbAuthMode = 'bearer' | 'api_key';

export interface SettingsResponse {
  server_id: string;
  server_name: string;
  enable_public_users: boolean;
  mock_stream_url: string;
  redirect_cache_ttl: number;
  tmdb_enabled: boolean;
  tmdb_auth_mode: TmdbAuthMode;
  tmdb_has_credential: boolean;
  tmdb_credential_mask: string;
  tmdb_language: string;
  tmdb_fallback_en: boolean;
  auto_scrape_on_scan: boolean;
  llm_enabled: boolean;
  llm_base_url: string;
  llm_has_api_key: boolean;
  llm_api_key_mask: string;
  llm_model: string;
  version: string;
  db_backend: string;
  database_location: string;
  data_dir: string;
  cache_dir: string;
}

export type SettingsItem = SettingsResponse;

export interface SettingsUpdateRequest {
  server_name: string;
  enable_public_users: boolean;
  mock_stream_url: string;
  redirect_cache_ttl: number;
  tmdb_enabled: boolean;
  tmdb_auth_mode: TmdbAuthMode;
  tmdb_credential?: string | null;
  tmdb_language: string;
  tmdb_fallback_en: boolean;
  auto_scrape_on_scan: boolean;
  llm_enabled: boolean;
  llm_base_url: string;
  llm_api_key?: string | null;
  llm_model: string;
}

export interface TmdbTestRequest {
  auth_mode: TmdbAuthMode;
  credential?: string | null;
  language: string;
}

export interface LlmTestRequest {
  base_url: string;
  api_key?: string | null;
  model: string;
}

export interface ConnectionTestResponse {
  ok: boolean;
  latency_ms: number;
  message: string;
}
