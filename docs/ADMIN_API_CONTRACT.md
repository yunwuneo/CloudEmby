# CloudEmby Admin API 契约文档（`/api/admin/*`）

> 本文档为后端 `src/cloudemby/admin/` 与前端 `web/src/` 的共享 JSON 协议契约，双方必须严格按以下路径、方法与字段名实现，确保前后端零偏差对接。

## 鉴权与错误格式约定

- **鉴权头**：除 `GET /health`、`GET /api/admin/auth/info`、`POST /api/admin/auth/login` 外，全部 `/api/admin/*` 均须通过 Header 携带管理员 Token：
  - `Authorization: Bearer <admin_token>` 或 `X-Admin-Token: <admin_token>`
  - **严禁接受 URL Query `api_key`**；必须校验 `token_scope == "admin"`、`user.is_active == True`、`user.is_admin == True`。
- **错误响应**：标准 FastAPI HTTP 错误 `{"detail": "错误原因"}`（`400` / `401` / `403` / `404` / `409` / `422` / `500`）。
- **时间字段**：ISO-8601 UTC 字符串（如 `"2026-12-29T12:00:00Z"`）；时长与进度字段统一 `.NET Ticks` 整数（`1 秒 = 10,000,000`）。

---

## 1. 健康与认证

### `GET /health`（公开）
```json
{
  "status": "ok",
  "version": "0.1.0",
  "db_backend": "sqlite"
}
```

### `GET /api/admin/auth/info`（公开）
```json
{
  "server_id": "32-char-hex-uuid",
  "server_name": "CloudEmby",
  "version": "0.1.0"
}
```

### `POST /api/admin/auth/login`（公开）
Request:
```json
{ "username": "admin", "password": "your-password" }
```
Response (`200 OK`):
```json
{
  "token": "opaque-admin-token",
  "expires_at": "2027-01-05T12:00:00Z",
  "user": { "id": "...", "username": "admin", "is_admin": true, "is_active": true }
}
```

### `GET /api/admin/auth/me`
Response: `{ "id": "...", "username": "admin", "is_admin": true, "is_active": true }`

### `POST /api/admin/auth/logout`
Response: `{ "ok": true }`

---

## 2. 总览仪表盘

### `GET /api/admin/dashboard`
```json
{
  "server_id": "32-char-hex",
  "server_name": "CloudEmby",
  "version": "0.1.0",
  "db_backend": "sqlite",
  "counts": {
    "libraries": 2,
    "media_items": 5,
    "movies": 1,
    "series": 1,
    "episodes": 3,
    "media_files": 5,
    "subtitles": 4,
    "drives_total": 1,
    "drives_enabled": 1,
    "users_total": 1
  },
  "cache": {
    "entries": 0,
    "maxsize": 4096,
    "hits": 0,
    "misses": 0,
    "hit_rate": null,
    "ttl_seconds": 1200
  },
  "drives": [
    {
      "id": "...",
      "name": "内置演示网盘 (Mock)",
      "provider_type": "mock",
      "base_url": "",
      "is_enabled": true,
      "rate_limit_qps": 5.0,
      "mount_count": 2
    }
  ],
  "recent_scans": [
    {
      "id": "...",
      "library_mount_id": "...",
      "library_name": "电影",
      "mount_path": "/Movies",
      "status": "succeeded",
      "scanned_dirs": 3,
      "added_files": 12,
      "updated_files": 0,
      "unavailable_files": 0,
      "error_message": null,
      "started_at": "2026-12-29T12:00:00Z",
      "finished_at": "2026-12-29T12:00:02Z"
    }
  ]
}
```
> 当 `hits + misses == 0` 时，`hit_rate` 返回 `null`（前端显示「尚无请求」，避免 `NaN%`）。

---

## 3. 网盘管理

### `DriveItem` 结构（凭证严格脱敏）
```json
{
  "id": "...",
  "name": "我的 OpenList",
  "provider_type": "openlist",
  "base_url": "https://pan.example.com",
  "public_base_url": null,
  "auth_mode": "token",
  "has_credentials": true,
  "credential_mask": "••••7f2a",
  "username_hint": null,
  "rate_limit_qps": 2.0,
  "is_enabled": true,
  "mount_count": 1,
  "created_at": "2026-12-29T12:00:00Z",
  "updated_at": "2026-12-29T12:00:00Z"
}
```

- `GET /api/admin/drives` → `{ "items": DriveItem[] }`
- `POST /api/admin/drives` → Request:
  ```json
  {
    "name": "我的 OpenList",
    "provider_type": "openlist",
    "base_url": "https://pan.example.com",
    "public_base_url": null,
    "auth_mode": "token",
    "token": "openlist-static-token",
    "username": null,
    "password": null,
    "rate_limit_qps": 2.0,
    "is_enabled": true
  }
  ```
  Response (`201 Created`): `DriveItem`
- `PUT /api/admin/drives/{id}` → 同上字段（均为可选；`token`/`password` 为空或未传时保留库内原加密凭证）→ Response: `DriveItem`
- `DELETE /api/admin/drives/{id}` → Response: `{ "ok": true }`
- `POST /api/admin/drives/test`（未保存表单直测连接；若传 `drive_id` 且凭证留空则复用已保存加密凭证）:
  Request: `{ "drive_id"?: "...", "provider_type": "openlist", "base_url": "...", "public_base_url"?: "...", "auth_mode": "token", "token"?: "...", "username"?: "...", "password"?: "..." }`
  Response: `{ "ok": true, "latency_ms": 84, "message": "OpenList 连接正常（用户：admin）" }`
- `POST /api/admin/drives/{id}/test` → Response: `{ "ok": true, "latency_ms": 84, "message": "..." }`
- `GET /api/admin/drives/{id}/browse?path=/` → Response:
  ```json
  {
    "path": "/",
    "parent_path": null,
    "entries": [
      {
        "name": "Movies",
        "path": "/Movies",
        "external_id": "/Movies",
        "is_dir": true,
        "size": 0,
        "modified_at": "2026-12-29T10:00:00Z"
      }
    ]
  }
  ```

---

## 4. 媒体库、目录挂载与扫描任务

### `ScanTaskItem`
```json
{
  "id": "...",
  "library_mount_id": "...",
  "library_name": "电影",
  "mount_path": "/Movies",
  "status": "running",
  "scanned_dirs": 4,
  "added_files": 18,
  "updated_files": 2,
  "unavailable_files": 0,
  "error_message": null,
  "started_at": "2026-12-29T12:00:00Z",
  "finished_at": null
}
```

### `MountItem` & `LibraryItem`
```json
{
  "id": "...",
  "name": "电影",
  "collection_type": "movies",
  "sort_order": 0,
  "item_count": 1,
  "file_count": 2,
  "mounts": [
    {
      "id": "...",
      "library_id": "...",
      "drive_account_id": "...",
      "drive_name": "内置演示网盘 (Mock)",
      "drive_type": "mock",
      "root_external_id": "/Movies",
      "root_path": "/Movies",
      "last_scanned_at": "2026-12-29T12:00:00Z",
      "latest_scan": null
    }
  ],
  "created_at": "2026-12-29T12:00:00Z",
  "updated_at": "2026-12-29T12:00:00Z"
}
```

- `GET /api/admin/libraries` → `{ "items": LibraryItem[] }`
- `POST /api/admin/libraries` → `{ "name": "剧集", "collection_type": "tvshows", "sort_order": 1 }` → `LibraryItem`
- `PUT /api/admin/libraries/{id}` → `{ "name"?: "...", "sort_order"?: 0 }` → `LibraryItem`
- `DELETE /api/admin/libraries/{id}` → `{ "ok": true }`
- `POST /api/admin/libraries/{id}/mounts` → `{ "drive_account_id": "...", "root_external_id": "/Movies", "root_path": "/Movies" }` → `MountItem`
- `DELETE /api/admin/mounts/{mount_id}` → `{ "ok": true }`
- `POST /api/admin/mounts/{mount_id}/scan` → 后台异步启动扫描，立即返回 `ScanTaskItem`
- `POST /api/admin/libraries/{id}/scan` → 为该库所有挂载触发扫描，返回 `{ "tasks": ScanTaskItem[] }`
- `GET /api/admin/scan-tasks?limit=20` → `{ "items": ScanTaskItem[] }`
- `GET /api/admin/scan-tasks/{task_id}` → `ScanTaskItem`

---

## 5. 片库检视

- `GET /api/admin/media?library_id=&item_type=&scrape_status=&q=&multi_source_only=false&include_unavailable=false&sort=date_added&page=1&page_size=20`
  - 当 `item_type` 未指定时默认展示顶层逻辑项（`Movie` 与 `Series`）。
  - `scrape_status` 可选值：`scraped`、`unscraped`、`failed`、`locked`。
  - `include_unavailable` 默认为 `false`（仅返回 `is_available=true` 的条目）；设为 `true` 时包含已下线条目。
  - Response:
    ```json
    {
      "items": [
        {
          "id": "...",
          "library_id": "...",
          "library_name": "电影",
          "item_type": "Movie",
          "title": "Big Buck Bunny",
          "original_title": "Big Buck Bunny",
          "year": 2008,
          "tmdb_id": null,
          "match_key": "name:big buck bunny:2008",
          "match_source": "filename",
          "runtime_ticks": 5960000000,
          "runtime_source": "mock",
          "source_count": 2,
          "subtitle_count": 2,
          "episode_count": 0,
          "resolutions": ["2160p", "1080p"],
          "poster_url": "/emby/Items/.../Images/Primary?tag=...",
          "is_available": true,
          "date_added": "2026-12-29T12:00:00Z"
        }
      ],
      "total": 2,
      "page": 1,
      "page_size": 20
    }
    ```
- `GET /api/admin/media/{item_id}?include_unavailable=false` → Response:
  - 当剧集自身可用且 `include_unavailable=false` 时，返回的 `seasons` 与 `episodes` 仅包含 `is_available=true` 的季/集。
  ```json
  {
    "id": "...",
    "library_id": "...",
    "library_name": "电影",
    "item_type": "Movie",
    "title": "Big Buck Bunny",
    "original_title": "Big Buck Bunny",
    "year": 2008,
    "tmdb_id": null,
    "match_key": "name:big buck bunny:2008",
    "match_source": "filename",
    "overview": "...",
    "genres": ["Animation", "Comedy"],
    "official_rating": "G",
    "community_rating": 7.5,
    "runtime_ticks": 5960000000,
    "runtime_source": "mock",
    "poster_url": "/emby/Items/.../Images/Primary?tag=...",
    "backdrop_url": "/emby/Items/.../Images/Backdrop?tag=...",
    "is_available": true,
    "date_added": "2026-12-29T12:00:00Z",
    "media_files": [
      {
        "id": "...",
        "drive_account_id": "...",
        "drive_name": "内置演示网盘 (Mock)",
        "drive_type": "mock",
        "file_name": "Big.Buck.Bunny.2008.2160p.HEVC.HDR10.mkv",
        "file_path": "/Movies/Big Buck Bunny (2008)/Big.Buck.Bunny.2008.2160p.HEVC.HDR10.mkv",
        "file_size": 165000000,
        "container": "mkv",
        "resolution": "2160p",
        "video_codec": "hevc",
        "audio_codec": "aac",
        "hdr_type": "HDR10",
        "runtime_ticks": 5960000000,
        "is_available": true,
        "scrape_status": "matched",
        "subtitles": [
          {
            "id": "...",
            "file_name": "Big.Buck.Bunny.2008.chs.srt",
            "codec": "srt",
            "language": "chi",
            "display_title": "简体中文 (SRT)",
            "is_default": true,
            "is_forced": false
          }
        ]
      }
    ],
    "play_states": [
      {
        "user_id": "...",
        "username": "admin",
        "position_ticks": 1200000000,
        "played": false,
        "play_count": 0,
        "is_favorite": false,
        "last_played_at": "2026-12-29T12:10:00Z"
      }
    ],
    "seasons": [
      {
        "id": "...",
        "season_number": 1,
        "title": "Season 1",
        "episode_count": 3,
        "episodes": [
          {
            "id": "...",
            "season_number": 1,
            "episode_number": 1,
            "title": "Episode 1",
            "runtime_ticks": 6000000000,
            "source_count": 1,
            "media_files": []
          }
        ]
      }
    ]
  }
  ```

---

## 6. 用户与设备会话

- `GET /api/admin/users` → `{ "items": [{ "id", "username", "is_admin", "is_active", "session_count", "last_active_at", "created_at" }] }`
- `POST /api/admin/users` → `{ "username": "alice", "password": "secret", "is_admin": false }` → UserItem
- `PATCH /api/admin/users/{id}` → `{ "is_active"?: boolean, "is_admin"?: boolean }` → UserItem
- `DELETE /api/admin/users/{id}` → `{ "ok": true }`
- `POST /api/admin/users/{id}/reset-password` → `{ "new_password": "...", "revoke_tokens": true }` → `{ "ok": true }`
- `GET /api/admin/sessions` →
  ```json
  {
    "items": [
      {
        "id": "...",
        "user_id": "...",
        "username": "admin",
        "token_scope": "emby",
        "token_hint": "••••9c4e",
        "client_name": "Infuse-Direct",
        "device_name": "Apple TV",
        "device_id": "atv-01",
        "app_version": "8.0.5",
        "last_used_at": "2026-12-29T12:15:00Z",
        "expires_at": null,
        "created_at": "2026-12-29T12:00:00Z",
        "is_current": false
      }
    ]
  }
  ```
- `DELETE /api/admin/sessions/{token_id}` → `{ "ok": true }`

---

## 7. 系统设置

- `GET /api/admin/settings` →
  ```json
  {
    "server_id": "32-char-hex",
    "server_name": "CloudEmby",
    "enable_public_users": true,
    "mock_stream_url": "https://commondatastorage.googleapis.com/gtv-videos-bucket/sample/BigBuckBunny.mp4",
    "redirect_cache_ttl": 1200,
    "version": "0.1.0",
    "db_backend": "sqlite",
    "database_location": "data/cloudemby.db",
    "data_dir": "data",
    "cache_dir": "data/cache"
  }
  ```
- `PUT /api/admin/settings` → Request:
  ```json
  {
    "server_name": "My CloudEmby",
    "enable_public_users": true,
    "mock_stream_url": "https://...",
    "redirect_cache_ttl": 1200
  }
  ```
  > 后端强制校验 `900 <= redirect_cache_ttl <= 1800`（15–30 分钟）。
