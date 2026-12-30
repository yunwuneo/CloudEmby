# CloudEmby 架构设计文档（ARCHITECTURE.md）

> 本文档为 CloudEmby 后端、前端控制台、测试与代码审查的唯一架构事实源（已合入 Phase 1、Phase 2、百度网盘扩展及 Phase 3 完整实现）。

---

## 1. 项目定位与核心链路

CloudEmby 是轻量级自建 **Emby 协议兼容服务端（API Facade）** 与配套 **Web 管理控制台（`/console`）**。
- **不依赖**官方 Emby Server、rclone/WebDAV/STRM 挂载层，**不做**服务端视频转码。
- **核心链路**：
  `网盘适配器（OpenList / 115 开放平台 / 百度网盘 / Mock）限流只读扫描（支持目录 mtime 增量裁剪与定时调度）` → `文件名+目录结构解析与三层漏斗刮削（NFO/规则 → 轻量 LLM 兜底 → TMDB 元数据与代理海报）入库` → `标准 Emby HTTP API（深度兼容 Rex / Infuse）` → `播放时透传客户端 UA 换取 302 直链（百度网盘默认经服务端 Range 代理注入专用 UA，亦支持切换 302）交付给播放器`。

---

## 2. 技术栈与运行形态

| 层级 | 技术选型 | 说明 |
|---|---|---|
| **后端运行时** | Python 3.12（`uv` 管理） | `pyproject.toml` + `uv.lock`，通过 `uv` 锁定 Python 3.12 |
| **Web 框架** | FastAPI + Uvicorn | 异步 I/O，自定义 Emby 大小写不敏感路由与查询参数解析 |
| **ORM 与迁移** | SQLAlchemy 2.0 Async + Alembic（`0001`–`0004`，共 14 张表） | 默认 `sqlite+aiosqlite://`（每连接启用 `foreign_keys=ON`、`journal_mode=WAL`、`busy_timeout=10000`、`synchronous=NORMAL`），平滑切换 `postgresql+asyncpg://` |
| **HTTP 与解析** | `httpx (AsyncClient)` + `guessit` + 中文季集正则 + `defusedxml` | 网盘接口调用、流式海报/字幕/Range 代理、文件名解析与安全 NFO XML 解析 |
| **安全与二维码** | `argon2-cffi` + `cryptography`（Fernet）+ `segno` + `pillow` | Argon2id 密码哈希、网盘与刮削凭据加密落盘、`user_tokens` 仅存 SHA-256 `token_hash`、OAuth 扫码图生成 |
| **前端控制台** | React 19 + TypeScript + Vite（`base: '/console/'`）+ Tailwind CSS + `lucide-react` | 构建产物由 FastAPI 挂载在 `/console`，单容器托管，支持深/浅双主题 |
| **容器部署** | 多阶段 `Dockerfile` + `docker-compose.yml` | 持久化目录 `/data`（SQLite、`.secret_key`、海报缓存、字幕缓存、配置） |

---

## 3. 路由分层与边界隔离（严格 5 层顺序）

为确保 Web 控制台、管理 REST API 与 Emby 协议客户端零冲突，且兼容 Emby 路径/参数大小写不敏感特性：

1. **Layer 1（系统与管理接口，严格隔离）**：
   - `GET /health`：公开健康检查（返回 `status`, `version`, `db_backend`）。
   - `/api/admin/*`：管理 REST API，除登录/信息端点外全部依赖 `require_admin`（**仅接受 Header `Authorization: Bearer <token>` 或 `X-Admin-Token`，严禁接受 URL Query `api_key`**；校验 `token_scope == 'admin'`、`user.is_active`、`user.is_admin`）。涵盖总览、网盘管理与 115/百度扫码授权、媒体库挂载/策略配置与扫描、片库检视、单条/批量 TMDB 刮削与手动纠偏、TMDB/LLM 连通性测试、用户与会话管理。
   - `GET /`：按 `Accept` 协商——若包含 `text/html` 则 `302 -> /console/`，否则返回轻量 JSON 状态，不干扰客户端探测。
2. **Layer 2（前端控制台 SPA）**：
   - `/console`、`GET /console/`、`/console/assets/*` 与 `/console/{path:path}`：
     - `/console/assets/*` 命中静态资源文件，**缺失时严格返回 `404`**（禁止回退 `index.html` 引发 MIME 错误）。
     - 其余 `/console/*` SPA 路由回退 `index.html`（设置 `Cache-Control: no-cache`）。
3. **Layer 3（Emby 核心协议路由，双前缀挂载 + 大小写不敏感）**：
   - 同一套 `emby_router`（使用定制 `CaseInsensitiveAPIRoute`，仅对 Emby 路由生效）同时挂载于 `prefix="/emby"` 与 `prefix=""`。
   - 所有 Emby 查询参数统一通过 `EmbyQueryParams`（键名小写归一化）解析，兼容 `ParentId`/`parentId`、`MediaSourceId`/`mediaSourceId`、`api_key`/`Api_Key` 等变体。
   - `/System/Ping`（`GET` & `POST`）返回 `text/plain` 纯文本 `"Emby Server"`。
4. **Layer 4（Emby 边缘接口显式白名单兜底，双前缀挂载）**：
   - 显式处理客户端顺手请求的辅助端点：
     - `/Items/{ItemId}/Similar`、`/Items/{ItemId}/ThemeMedia`、`/Items/{ItemId}/ThemeSongs`、`/Items/{ItemId}/ThemeVideos`、`/Users/{UserId}/Items/{ItemId}/Intros`、`/Users/{UserId}/Items/{ItemId}/SpecialFeatures`、`/Users/{UserId}/Items/{ItemId}/LocalTrailers`、`/Items/{ItemId}/Ancestors`、`/Items/{ItemId}/CriticReviews` → 返回 `200 OK` 空列表或空结果对象。
     - `/Sessions/Capabilities`、`/Sessions/Capabilities/Full`、`/Sessions/Logout` → 返回 `204 No Content`。
     - `/DisplayPreferences/{DisplayPreferencesId}`（`GET`/`POST`）→ 返回 `200 OK` 默认对象或 `204`。
     - `/Branding/Configuration`、`/Plugins`、`/LiveTv/Info`、`/Playback/BitrateTest`、`/Library/VirtualFolders` → 返回合法 `200 OK` 响应。
5. **Layer 5（`/emby/{rest:path}` 兜底，根路径禁止无条件 catch-all）**：
   - 仅在 `/emby/{rest:path}` 提供通用兜底：要求已通过 Emby 鉴权（未鉴权返回 `401`），记录 `WARNING` 日志（方法、路径、脱敏 UA）后按方法返回 `200 OK` 空结构或 `204 No Content`。
   - 根路径未命中上述 Layer 1–4 时返回标准 `404`，绝不吞噬拼错的 `/api/admin/*` 或 `/console/*`。

---

## 4. 模块划分与单向依赖边界

```text
src/cloudemby/
├── main.py                # FastAPI 应用工厂、Lifespan（迁移/僵尸 Scan+Scrape 任务清理/调度器/Seed）、5层路由装配
├── config.py              # YAML + CLOUDEMBY_* 环境变量配置（pydantic-settings）
├── core/
│   ├── ticks.py           # .NET Ticks 换算（1s = 10,000,000）
│   ├── security.py        # Argon2id 哈希、SHA-256 token_hash、Fernet 凭证加解密与 .secret_key 自动管理
│   ├── cache.py           # 有界 LRU+TTL 直链缓存（maxsize=4096）+ asyncio.shield Singleflight
│   ├── rate_limiter.py    # 实例级异步令牌桶 + 指数退避重试
│   └── text.py            # 路径规范化、match_key 归一化、LIKE 通配符转义、URL/域名校验
├── db/
│   ├── base.py            # DeclarativeBase、显式 naming_convention、UTCDateTime、UUID32 Mixin
│   ├── session.py         # AsyncEngine（SQLite PRAGMA 初始化 / PG 兼容）、AsyncSessionLocal
│   └── models/            # system / user / library / drive / media / play_state / scan / scrape（共14张表）
├── providers/
│   ├── base.py            # CloudDriveProvider 抽象接口 + DriveDirRef / DriveEntry / DirectUrlResult
│   ├── mock.py            # 内置可播 Mock 网盘（双源电影 + 3集演示剧集 + 外挂字幕）
│   ├── openlist.py        # OpenList / AList v3 适配器（Raw Token / 账密自动重登 / 分页 / UA 透传 / /d/ 回退）
│   ├── drive115.py        # 115 开放平台适配器（PKCE OAuth 扫码与滚动刷新 / pick_code 直链 / 目录 mtime 增量裁剪）
│   ├── baidu.py           # 百度网盘 xpan v2 适配器（设备码 OAuth / 手动 Token / proxy Range 拉流与 redirect 302）
│   └── factory.py         # 驱动工厂 + 实例级限流/刷新锁/冷却注册表 + on_credentials_updated 持久化回调
├── scanner/
│   ├── parser.py          # 轻量文件名+目录解析管道（中文季集正则 + guessit，禁全量 ffprobe）
│   ├── service.py         # 非持锁网络列举（支持 mtime 裁剪）→ 内存整理 → 短事务批量 upsert + 同挂载互斥锁
│   ├── scheduler.py       # ScanScheduler 后台周期扫描调度器（支持 15m/30m/1h/6h/24h 与失败冷却）
│   └── seed.py            # 幂等 Mock 种子与首启管理员初始化（受 CLOUDEMBY_SEED_MOCK 控制）
├── scraper/
│   ├── config.py          # TMDB / LLM 凭据 Fernet 加密读写（system_settings）
│   ├── nfo.py             # defusedxml 安全解析 Kodi/Emby .nfo（禁 DTD/XXE）+ 显式 {tmdb-id} 标签提取
│   ├── tmdb.py            # 限流 TMDB v3 客户端（Bearer / API Key 双鉴权、en-US 回退、image.tmdb.org 白名单）
│   ├── llm.py             # OpenAI 兼容 LLM 兜底解析（SSRF 元数据 IP 拦截 + 结构化 JSON 校验）
│   ├── merge.py           # 单事务 merge_media_items(winner, loser) 合并冲突条目与用户播放进度
│   └── service.py         # 三层漏斗编排器、scrape_directory_cache 目录缓存、ScrapeTask 批量任务与鉴权熔断
├── services/
│   ├── playback.py        # MediaSource 路由校验 + UA 透传 302/代理换链 + Singleflight + 缓存统计
│   ├── assets.py          # 海报（含 TMDB 代理）/外挂字幕服务端代理 + sha256 原子磁盘缓存 + UTF-8 转码 + 10MB 上限
│   ├── auth.py            # 用户认证、Token 签发/吊销、首启管理员引导
│   └── media.py           # Emby 媒体查询、按用户隔离的 NextUp / UnplayedItemCount / 90% 完播判定
├── emby/
│   ├── routing.py         # CaseInsensitiveAPIRoute + EmbyQueryParams
│   ├── auth.py            # Emby 四合一鉴权（X-Emby-Token / Authorization / X-Emby-Authorization / api_key）
│   ├── schemas.py         # Emby PascalCase DTO
│   ├── mapper.py          # DB → Emby DTO（强制 DirectPlay/DirectStream, 稳定 MediaStreams Index）
│   ├── fallback.py        # Layer 4 显式边缘白名单 + Layer 5 /emby 兜底
│   └── routers/           # system / library / shows / playback / sessions / media_assets
└── admin/                 # /api/admin/* 管理 REST 路由与 Pydantic 契约
alembic/versions/          # 0001_initial ~ 0004_phase3_scraper_fields
web/                       # React 19 + TypeScript + Vite + Tailwind 前端控制台
```

### 单向依赖铁律
- `core` 仅依赖标准库与基础工具包，禁止依赖 `db` / `providers` / `emby` / `admin`。
- `db` 仅依赖 `core` 与 SQLAlchemy，禁止依赖 FastAPI 路由。
- `providers` 仅依赖 `core` 与 `httpx`，禁止输出 Emby DTO。
- `services` / `scanner` / `scraper` 协调 `db`、`providers`、`core`；**严禁在持有数据库事务期间发起任何远程网盘、TMDB 或 LLM HTTP 请求**。
- `emby` 与 `admin` 为薄协议适配层，禁止内联复杂扫描、刮削或网盘调用逻辑。

---

## 5. 核心数据模型与跨库约束（SQLite ↔ PostgreSQL）

### 通用类型与迁移约束
- 主键统一 `VARCHAR(32)`（32 位小写无连字符 Hex UUID）。
- 所有时间列使用统一 `UTCDateTime(TypeDecorator)`（强制 UTC aware 入出库）。
- 所有 `*_ticks`、`file_size` 强制 `BigInteger`（.NET Ticks 1 秒 = 10,000,000）。
- 所有长路径与说明（`file_path`, `parent_dir_path`, `dir_path`, `overview`, `error_message`）使用 `Text`；`external_file_id` 配套 `external_file_id_hash CHAR(64)` 作为唯一索引列，防止 PostgreSQL B-Tree 8191 字节行上限溢出。
- 所有模糊搜索强制 `.ilike()` 并转义 `%`/`_`/`\`。
- Alembic 配置 `render_as_batch=True` 与 `MetaData(naming_convention=...)`；增量列迁移（`0002`）采用原生 `op.add_column` 避免 SQLite `PRAGMA foreign_keys=ON` 下重建父表触发级联误删。

### 核心表与外键级联矩阵（共 14 张表）

| 表名 | 关键字段 | 唯一索引与外键级联策略 |
|---|---|---|
| `system_settings` | `key (PK)`, `value (Text)`, `updated_at` | 存储 `server_id`、`server_name`、`enable_public_users`、`mock_stream_url`、`redirect_cache_ttl`、TMDB/LLM 开关与 Fernet 加密 `scraper_secrets_encrypted` |
| `users` | `id`, `username (UNIQUE)`, `password_hash`, `is_admin`, `is_active`, `created_at`, `updated_at` | 禁止删除/禁用最后一个活跃管理员 |
| `user_tokens` | `id`, `user_id`, `token_hash (CHAR(64), UNIQUE)`, `token_scope ('emby' \| 'admin')`, `client_name`, `device_name`, `device_id`, `app_version`, `expires_at`, `last_used_at`, `created_at` | `user_id -> users.id ON DELETE CASCADE`；数据库绝不存明文 Token |
| `libraries` | `id`, `name`, `collection_type ('movies' \| 'tvshows')`, `sort_order`, `created_at`, `updated_at` | — |
| `drive_accounts` | `id`, `name`, `provider_type ('mock' \| 'openlist' \| '115_open' \| 'baidu_netdisk')`, `base_url`, `public_base_url (nullable)`, `encrypted_credentials (Text)`, `rate_limit_qps`, `is_enabled`, `created_at`, `updated_at` | 凭证 Fernet 加密存储；接口返回仅输出脱敏摘要与 `auth_status` |
| `library_mounts` | `id`, `library_id`, `drive_account_id`, `root_external_id (Text)`, `root_path (Text)`, `scan_mode ('full' \| 'incremental')`, `scan_interval_minutes`, `last_scanned_at`, `created_at` | `library_id -> libraries.id ON DELETE CASCADE`；`drive_account_id -> drive_accounts.id ON DELETE RESTRICT`；创建时校验同网盘禁止重叠/嵌套挂载 |
| `media_items` | `id (Emby ItemId)`, `library_id`, `item_type ('Movie' \| 'Series' \| 'Season' \| 'Episode')`, `match_key (VARCHAR(255) NOT NULL)`, `match_source ('filename' \| 'nfo' \| 'rule' \| 'llm' \| 'tmdb' \| 'manual')`, `metadata_locked (BOOL)`, `is_available (BOOL)`, `parent_id`, `series_id`, `tmdb_id (INT nullable)`, `imdb_id`, `title`, `original_title`, `sort_title`, `overview`, `year`, `premiere_date`, `season_number`, `episode_number`, `runtime_ticks (BIGINT nullable)`, `runtime_source ('none' \| 'estimated' \| 'mock' \| 'tmdb' \| 'nfo' \| 'probe')`, `community_rating`, `official_rating`, `genres_json`, `people_json`, `poster_path`, `backdrop_path`, `still_path`, `image_tag`, `scrape_attempted_at`, `scrape_error`, `date_added`, `created_at`, `updated_at` | 表级 `UNIQUE(library_id, item_type, match_key)`；Partial Unique Indexes：`UNIQUE(library_id, item_type, tmdb_id) WHERE tmdb_id IS NOT NULL AND item_type IN ('Movie', 'Series')`、`UNIQUE(series_id, season_number) WHERE item_type = 'Season' AND series_id IS NOT NULL`、`UNIQUE(series_id, season_number, episode_number) WHERE item_type = 'Episode' AND series_id IS NOT NULL`；高频复合索引 `(library_id, item_type, is_available, sort_title)` 等 |
| `media_files` | `id (MediaSourceId)`, `media_item_id (nullable)`, `drive_account_id`, `library_mount_id (nullable)`, `drive_type`, `external_file_id (Text)`, `external_file_id_hash (CHAR(64))`, `pick_code`, `file_name`, `file_path (Text)`, `parent_dir_path (Text)`, `file_size (BIGINT)`, `container`, `resolution`, `video_codec`, `audio_codec`, `hdr_type`, `runtime_ticks (BIGINT nullable)`, `media_streams_json`, `scrape_status`, `remote_mtime`, `is_available (BOOL)`, `created_at`, `updated_at` | `UNIQUE(drive_account_id, external_file_id_hash)`；`media_item_id -> media_items.id ON DELETE SET NULL`；`drive_account_id -> drive_accounts.id ON DELETE RESTRICT`；`library_mount_id -> library_mounts.id ON DELETE SET NULL`；扫描消失仅软标 `is_available = False`，绝不级联删进度 |
| `media_subtitles` | `id`, `media_file_id`, `drive_account_id`, `external_file_id (Text)`, `external_file_id_hash (CHAR(64))`, `pick_code`, `file_name`, `codec`, `language`, `display_title`, `is_default`, `is_forced`, `created_at` | `UNIQUE(media_file_id, drive_account_id, external_file_id_hash)`（支持同目录多版本视频共享同一外挂字幕）；`media_file_id -> media_files.id ON DELETE CASCADE` |
| `user_play_states` | `id`, `user_id`, `media_item_id`, `position_ticks (BIGINT DEFAULT 0)`, `played (BOOL DEFAULT FALSE)`, `play_count (INT DEFAULT 0)`, `is_favorite (BOOL DEFAULT FALSE)`, `last_media_source_id (nullable)`, `last_played_at`, `updated_at` | `UNIQUE(user_id, media_item_id)`；`user_id -> users.id ON DELETE CASCADE`；`media_item_id -> media_items.id ON DELETE RESTRICT`；`last_media_source_id -> media_files.id ON DELETE SET NULL`（严禁 `CASCADE`）；索引 `(user_id, played, last_played_at)`、`(user_id, is_favorite)` |
| `drive_directories` | `id`, `drive_account_id`, `library_mount_id`, `external_dir_id (Text)`, `external_dir_id_hash (CHAR(64))`, `dir_path (Text)`, `dir_path_hash (CHAR(64))`, `nfo_files_json (Text)`, `remote_mtime`, `last_scanned_at` | `UNIQUE(drive_account_id, external_dir_id_hash)`；索引 `(drive_account_id, dir_path_hash)`；记录目录 `remote_mtime` 与同目录 `.nfo` 文件元信息以供增量裁剪及 Phase 3 刮削 |
| `scrape_directory_cache` | `id`, `drive_account_id`, `dir_path (Text)`, `dir_path_hash (CHAR(64))`, `scope_type ('single_movie' \| 'series' \| 'season' \| 'mixed_directory')`, `media_type`, `tmdb_id`, `season_number`, `source ('nfo' \| 'rule' \| 'llm' \| 'manual')`, `updated_at` | `UNIQUE(drive_account_id, dir_path_hash)`；扁平电影目录标记为 `mixed_directory` 不缓存单片 `tmdb_id` |
| `scan_tasks` | `id`, `library_mount_id (nullable)`, `status ('pending' \| 'running' \| 'succeeded' \| 'failed')`, `scan_mode ('full' \| 'incremental')`, `trigger_source ('manual' \| 'scheduled')`, `scanned_dirs`, `skipped_dirs`, `added_files`, `updated_files`, `unavailable_files`, `error_message (Text)`, `started_at`, `finished_at` | `library_mount_id -> library_mounts.id ON DELETE SET NULL`；服务重启时自动将遗留 `pending`/`running` 僵尸任务标记为 `failed` |
| `scrape_tasks` | `id`, `library_id`, `status ('pending' \| 'running' \| 'succeeded' \| 'failed')`, `total_items`, `processed_items`, `succeeded_items`, `failed_items`, `skipped_locked_items`, `error_message (Text)`, `started_at`, `finished_at`, `created_at` | `library_id -> libraries.id ON DELETE CASCADE`；服务重启时自动将遗留 `pending`/`running` 僵尸任务标记为 `failed` |

### `match_key` 规则与 Phase 3 刮削合并契约
- **初步入库（扫描期）**：
  - `Movie`：`name:{norm(title)}:{year or 0}`（缺失片名回退父目录名；极异常文件名回退 `file:{sha256(rel_path)[:16]}`）。同库不同分辨率/网盘版本的同片自动聚合成 **1 `MediaItem` + N `MediaFiles`**。
  - `Series`：`name:{norm(series_title)}:{year or 0}`（优先从剧集目录名提取）。
  - `Season` / `Episode`：绑定父剧集稳定 `series_id`：`season:{series_id}:{season_num}`、`episode:{series_id}:s{season_num:02d}e{ep_num:02d}`。
- **三层漏斗刮削与合并（`ScraperService`）**：
  - **第一层（零外部 AI 消耗）**：路径显式 `{tmdb-id}` / `[tmdbid=id]` 标签、同目录 `.nfo`（`defusedxml` 解析）、`guessit` + 中文季集正则规则直接匹配 TMDB；命中即写入 `scrape_directory_cache`。
  - **第二层（省 Token 兜底）**：仅当第一层未能匹配 TMDB 且已启用 LLM 时，按目录粒度调用一次 OpenAI 兼容 LLM 提取规范片名与年份再查询 TMDB。
  - **第三层（TMDB 官方元数据 & 合并）**：拉取首选语言（默认 `zh-CN`，缺失简介回退 `en-US`）剧情、评分、分级、演职员及剧集分季/单集信息。无冲突时原地更新 `MediaItem`（保持 `id` 不变，回填 `tmdb_id` 并升级 `match_key = tmdb:{tmdb_id}`）；若库内已存在同 `(library_id, item_type, tmdb_id)` 条目，则在单事务内执行 `merge_media_items(winner, loser)` 合并全部 `MediaFile` 与 `UserPlayState` 后删除空壳 `loser`。

---

## 6. 网盘适配器契约（`CloudDriveProvider`）

```python
# 核心类型
DriveDirRef(external_id: str, path: str)
DriveFileRef(external_id: str, path: str, pick_code: str | None = None, sign: str | None = None)
DriveEntry(external_id: str, path: str, name: str, is_dir: bool, size: int, modified_at: datetime | None, pick_code: str | None, sign: str | None)
DirectUrlResult(url: str, expires_in_seconds: int | None = None, required_headers: dict[str, str] | None = None, proxy_stream: bool = False)
```

### 1. `OpenListDriveProvider`（`openlist`）
- **鉴权**：`Authorization: <raw_token_or_jwt>`（**严禁加 `Bearer ` 前缀**），支持静态 Token 与账密登录（401 Singleflight 自动重登），同时校验 HTTP 200 与 JSON `code == 200`。
- **目录列举（`POST /api/fs/list`）**：显式分页 `per_page=100`（禁用 `per_page=0`），令牌桶限流 + 指数退避，仅以 `is_dir` 判目录、扩展名判媒体/字幕/NFO。
- **直链换取（`POST /api/fs/get`）**：显式透传播放器 `User-Agent`（未传时显式置 `""`），优先 `data.raw_url`，空时回退 `{public_base_url or base_url}/d{quoted_path}` 并支持内网基址重写。

### 2. `Drive115OpenProvider`（`115_open`）
- **鉴权**：PKCE OAuth 2.0 控制台二维码扫码授权（`Drive115OAuthManager`），访问/刷新令牌 Fernet 加密落盘；支持临近到期主动刷新及过期 Singleflight 滚动刷新，通过 `on_credentials_updated` 持久化回写。
- **增量扫描**：`supports_dir_mtime_pruning = True`，结合 `drive_directories.remote_mtime` 实现未变更子树跳过（`skipped_dirs` 统计）。
- **直链换取**：基于 `pick_code` 透传客户端 `User-Agent` 换取直链返回 `302`。

### 3. `BaiduNetdiskProvider`（`baidu_netdisk`）
- **鉴权**：xpan v2 设备码 OAuth（`BaiduOAuthManager` 控制台展示二维码与 `user_code`）或手动 Token；访问令牌与刷新令牌 Fernet 加密存储并支持滚动刷新。
- **播放流模式**：
  - **`proxy`（默认，推荐）**：网盘下载链接绑定百度官方 UA（`pan.baidu.com`），浏览器与播放器无法在 `302` 后改写自定义 UA；服务端返回 `proxy_stream=True` 与 `required_headers`，由 `/Videos/{ItemId}/stream` 发起上游流式 Range 请求并原样透传 `206 Partial Content`、`Content-Range`、`Accept-Ranges` 给播放器。
  - **`redirect`（可选）**：仅在客户端或代理环境明确支持时切为 `302` 直链转发。

---

## 7. 播放、302 缓存与媒体资源代理边界

1. **`PlaybackInfo`（`GET` & `POST`）**：
   - 绝不在 `PlaybackInfo` 阶段预换网盘直链。
   - 强制 `SupportsDirectPlay: true`、`SupportsDirectStream: true`、`SupportsTranscoding: false`、`CanDownload: true`、`Protocol: "Http"`。
   - `DirectStreamUrl` 指向 `/emby/Videos/{ItemId}/stream.{container}?Static=true&MediaSourceId={MediaSourceId}&api_key={token}`。
   - `MediaStreams` 按确定顺序生成：视频流 `Index=0`、音频流 `Index=1`、外挂字幕按 `media_subtitles.id` 升序从 `Index=2` 起编，`DeliveryMethod: "External"`，`DeliveryUrl` 携带会话 `api_key`。
2. **`/Videos/{ItemId}/stream`（及 `.{container}`）与 `/Items/{ItemId}/Download`**：
   - 同时支持 **`GET` 与 `HEAD`**（`HEAD` 返回 `302` 或代理头且响应体为空）。
   - 强校验 `media_file.media_item_id == item_id AND media_file.is_available == True`；未传 `MediaSourceId` 时优先取用户 `last_media_source_id`（有效时）否则取默认首个可用源。
   - 缓存键 `(drive_account_id, external_file_id_hash, sanitized_ua)`，有界 LRU+TTL（`maxsize=4096`，TTL 取 `min(config_ttl, upstream_expires - 60s)`），Singleflight 用独立超时 Task + `asyncio.shield` 隔离客户端断连取消，不缓存异常。
   - 302 响应附带 `Cache-Control: no-store, no-cache, must-revalidate`；日志脱敏 URL query 参数。
3. **海报与字幕代理缓存**：
   - 缓存路径由 `sha256(cache_key)` 分级哈希生成并校验 `is_relative_to(cache_root)`，同目录临时文件 + `os.replace()` 原子落盘，复用 Singleflight。
   - `httpx.stream()` 边读边计字节，上限 `10 MB`，`max_redirects=5`，仅允许 `http`/`https`，响应带 `X-Content-Type-Options: nosniff`。
   - `/Items/{ItemId}/Images/{Type}` 允许匿名访问（适配 Rex/Infuse 海报墙）并返回 `ETag` + `Cache-Control`；内置 Mock 海报使用服务端静态 PNG，TMDB 远端海报仅允许 `image.tmdb.org` 白名单域名并经服务端代理缓存（禁远端 SVG/HTML）。
   - 外挂字幕代理校验 Emby Token 或 `api_key`，下载落盘时自动探测 `UTF-8`/`GB18030`/`GBK`/`UTF-16` 并转码为 `UTF-8` 消除中文乱码。
4. **进度与完播判定**：
   - 全量 `BIGINT` `.NET Ticks` 存储于 `user_play_states`（仅关联 `media_item_id`）。
   - 仅当 `runtime_source in ('mock', 'tmdb', 'nfo', 'probe')` 且 `runtime_ticks > 0` 时启用 90% 自动完播判定，防止仅凭文件名估算/未知时长导致误判已看。
   - `Series`/`Season` 的 `UnplayedItemCount` 与 `/Shows/NextUp` 按当前请求用户实时隔离计算。

---

## 8. 阶段状态（`v0.1.0` 已完整交付）

- **Phase 1（已完成）**：核心底座与跨库 Alembic 迁移 + Emby 核心闭环（Rex/Infuse 深度兼容）+ `MockDriveProvider` 与 `OpenListDriveProvider` 限流扫描入库 + 服务端图片/字幕代理缓存 + React 19 双主题 Web 控制台（`/console`）+ Docker 多阶段交付。
- **Phase 2（已完成）**：`Drive115OpenProvider`（`115_open`，PKCE OAuth 控制台扫码授权、`pick_code` 直链与令牌滚动刷新）+ 目录 `mtime` 增量裁剪 + `ScanScheduler` 周期定时扫描调度。
- **百度网盘扩展（已完成）**：`BaiduNetdiskProvider`（`baidu_netdisk`，xpan v2 设备码 OAuth / 手动 Token、默认 Range 代理流注入专用 UA + 可选 302 直链模式）。
- **Phase 3（已完成）**：三层漏斗刮削器（`defusedxml` 安全 NFO / 规则 → SSRF 防护 OpenAI 兼容 LLM 兜底 → TMDB v3 元数据与代理海报）+ 目录级刮削缓存（`scrape_directory_cache`）+ 批量异步 `ScrapeTask` + 单事务冲突合并（`merge_media_items`）+ 控制台设置页与片库抽屉手动 TMDB 搜索纠偏/锁定。
