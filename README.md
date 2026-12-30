> [!WARNING]
> **合规与免责声明**：CloudEmby 是一个独立开源的**非官方** Emby 协议兼容 API 网关项目，本身不提供、不聚合亦不分发任何影视资源与版权内容，不包含任何破解或绕过限制的功能。请仅在合法合规的前提下将其用于个人自建网盘媒体索引与标准播放器直连播放，并严格遵守您所在地区的法律法规及第三方网盘服务条款。

<div align="center">
  <h1>CloudEmby</h1>
  <p><strong>轻量级自建网盘媒体服务 —— Emby 协议兼容 API 网关与双主题运维控制台</strong></p>
  <p><code>Python 3.12 · FastAPI · SQLAlchemy Async · React 19 · Tailwind CSS · Docker</code></p>
  <p>
    <a href="./pyproject.toml"><img src="https://img.shields.io/badge/Version-v0.1.0-2EC486?style=flat-square" alt="Version" /></a>
    <a href="./pyproject.toml"><img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square" alt="Python" /></a>
    <a href="#emby-协议与客户端兼容"><img src="https://img.shields.io/badge/Emby%20API-Direct--Play-0E8A5B?style=flat-square" alt="Emby API" /></a>
    <a href="#网盘适配器矩阵"><img src="https://img.shields.io/badge/Drives-OpenList%20%7C%20115%20%7C%20Baidu%20%7C%20Mock-38BDF8?style=flat-square" alt="Drives" /></a>
    <a href="./docker-compose.yml"><img src="https://img.shields.io/badge/Docker-Ready-2496ED?style=flat-square" alt="Docker" /></a>
  </p>
  <p>
    <a href="#核心特性">核心特性</a> ·
    <a href="#界面预览">界面预览</a> ·
    <a href="#快速开始">快速开始</a> ·
    <a href="#网盘适配器矩阵">网盘适配器</a> ·
    <a href="#三层漏斗智能刮削">三层刮削</a> ·
    <a href="#emby-协议与客户端兼容">Emby 兼容</a> ·
    <a href="#本地开发与配置">开发与配置</a>
  </p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./docs/screenshots/hero-dark.png" />
    <source media="(prefers-color-scheme: light)" srcset="./docs/screenshots/hero-light.png" />
    <img src="./docs/screenshots/hero-light.png" alt="CloudEmby Web 控制台总览仪表盘" width="960" />
  </picture>
</div>

---

## 核心特性

<table>
  <tr>
    <td width="50%" valign="top">
      <strong>逻辑与物理彻底解耦</strong><br />
      <code>MediaItem</code> 持有稳定 32 位 Hex <code>ItemId</code>，<code>MediaFile</code> 映射为多版本 <code>MediaSources[]</code>，<code>UserPlayState</code> 仅绑定逻辑条目；多清晰度聚合、移库洗版与 TMDB 合并均不丢失播放进度。
    </td>
    <td width="50%" valign="top">
      <strong>302 UA 透传与防击穿缓存</strong><br />
      播放时原样透传播放器 <code>User-Agent</code> 换取直链，按 <code>(网盘实例, 文件哈希, UA)</code> 缓存（默认 20 分钟），并借助 <code>asyncio.shield</code> Singleflight 合并并发 Range 请求。
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>四大网盘原生直连与增量调度</strong><br />
      内置 <strong>OpenList / AList v3</strong>、<strong>115 开放平台</strong>（PKCE 扫码 + <code>mtime</code> 增量裁剪）、<strong>百度网盘</strong>（设备码 OAuth + Range 代理流）与<strong>内置 Mock</strong>，支持定时后台扫描与实例级 QPS 限流。
    </td>
    <td width="50%" valign="top">
      <strong>三层漏斗智能刮削与纠偏</strong><br />
      遵循 <code>defusedxml</code> NFO / 规则 → 轻量 OpenAI 兼容 LLM 兜底（目录缓存零冗余消耗）→ TMDB v3 元数据与代理海报；支持单条/批量异步刮削、元数据锁定与手动 TMDB 纠偏合并。
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>海报与外挂字幕服务端代理缓存</strong><br />
      TMDB 海报与外挂字幕（<code>.srt</code> / <code>.ass</code> / <code>.vtt</code>）经服务端流式代理拉取、按 <code>sha256</code> 原子磁盘缓存，并自动将 GBK/GB18030/UTF-16 字幕转码为 UTF-8，消除中文乱码。
    </td>
    <td width="50%" valign="top">
      <strong>深 / 浅双主题单容器控制台</strong><br />
      基于 React 19 与 Tailwind CSS 构建的管理台挂载于 <code>/console</code>，覆盖总览仪表盘、网盘扫码授权、定时增量挂载、多源与 TMDB 检视、刮削配置及 Rex / Infuse 设备令牌吊销。
    </td>
  </tr>
</table>

---

## 界面预览

<table width="100%">
  <tr>
    <td width="50%" valign="top" align="center">
      <img src="./docs/screenshots/drives.png" alt="网盘管理" />
      <br />
      <strong>网盘管理（<code>/console/drives</code>）</strong>
      <br />
      <sub>支持 Mock、OpenList、115 开放平台 PKCE 扫码与百度网盘设备码授权及加密脱敏</sub>
    </td>
    <td width="50%" valign="top" align="center">
      <img src="./docs/screenshots/libraries.png" alt="媒体库与目录挂载" />
      <br />
      <strong>媒体库与目录挂载（<code>/console/libraries</code>）</strong>
      <br />
      <sub>多网盘远端目录挂载、全量/增量定时策略配置与一键批量刮削元数据</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top" align="center">
      <img src="./docs/screenshots/media-detail.png" alt="片库检视与多源详情抽屉" />
      <br />
      <strong>片库检视与 TMDB 纠偏（<code>/console/media</code>）</strong>
      <br />
      <sub>逻辑条目聚合双版本物理源、外挂字幕、Ticks 进度与 TMDB 锁定/手动纠偏面板</sub>
    </td>
    <td width="50%" valign="top" align="center">
      <img src="./docs/screenshots/settings-scraper.png" alt="TMDB 与 LLM 刮削配置" />
      <br />
      <strong>刮削引擎配置（<code>/console/settings</code>）</strong>
      <br />
      <sub>Fernet 加密保存 TMDB 凭据与 OpenAI 兼容 LLM 兜底参数，支持一键连通测试</sub>
    </td>
  </tr>
  <tr>
    <td colspan="2" align="center">
      <img src="./docs/screenshots/users-sessions.png" alt="用户与客户端会话" width="600" />
      <br />
      <strong>用户与客户端设备会话（<code>/console/users</code>）</strong>
      <br />
      <sub>统一管理 Emby 登录账号与 Console / Rex / Infuse 持久会话令牌，支持按设备单端吊销</sub>
    </td>
  </tr>
</table>

---

## 快速开始

### Docker Compose 一键部署

1. 准备持久化数据目录并确保容器用户（UID `1000`）可写：

```bash
mkdir -p ./data && chown -R 1000:1000 ./data
```

2. 修改 [`docker-compose.yml`](./docker-compose.yml) 中的 `CLOUDEMBY_ADMIN_PASSWORD` 为强密码后启动：

```bash
docker compose up -d
```

3. 访问入口：

- **Web 管理控制台**：`https://media.example.com/console`（本地默认端口 `8096`）
- **Emby 客户端接入地址**：`https://media.example.com` 或 `https://media.example.com/emby`
- **公开健康检查**：`https://media.example.com/health`

### Rex 与 Infuse（直连模式）接入指引

1. 在控制台「网盘管理」添加 OpenList、115 开放平台或百度网盘（或直接体验首次启动自动注入的 Mock 演示片库），并在「媒体库与挂载」挂载目录触发扫描。
2. 在 **Infuse** 中选择「添加 Emby（直连模式 / Direct Mode）」或 **Rex** 中添加 Emby 服务器，填写服务器地址 `https://media.example.com` 与 CloudEmby 账号密码。
3. 播放时播放器请求 `/Videos/{ItemId}/stream`：OpenList / 115 实例会透传客户端 `User-Agent` 换链并返回 `302 Found` 由播放器硬件解码；百度网盘默认启用服务端 Range 代理流注入专用 UA 稳定拉流。

> [!NOTE]
> - **首启管理员引导**：若 `CLOUDEMBY_ADMIN_PASSWORD` 留空，CloudEmby 会在首次启动日志中打印自动生成的 20 位随机管理员密码；请及时登录 `/console` 修改密码。
> - **反向代理配置铁律**：使用 Nginx / Caddy 等反向代理时，必须**原样透传 `User-Agent` 与 `Range` 请求头**，并**禁止缓存** `/Videos/*/stream*`、`/Items/*/Download` 的 `302` 与代理流响应，否则会导致直链失效或跨客户端风控。

---

## 网盘适配器矩阵

| 适配器标识 | 网盘类型 | 鉴权方式 | 播放交付与扫描特性 |
|---|---|---|---|
| `openlist` | **OpenList / AList v3** | 静态 Token / 账密自动重登 | `per_page=100` 分页限流扫描；UA 透传 `302` 直链；支持 `/d/` 回退与 `public_base_url` 内外网基址重写 |
| `115_open` | **115 开放平台** | 控制台 PKCE OAuth 扫码 + 令牌滚动刷新 | `pick_code` UA 透传 `302` 直链；支持目录 `remote_mtime` 增量裁剪（跳过未变动子树） |
| `baidu_netdisk` | **百度网盘（xpan v2）** | 控制台设备码 OAuth 扫码 / 手动 Token | 默认服务端 `Range` 流式代理注入 `pan.baidu.com` UA（返回 `206`），亦可在编辑页切换 `302` 模式 |
| `mock` | **内置 Mock 演示网盘** | 免配置 | 内置 2160p HDR10 + 1080p 双源电影、3 集演示剧集与中英外挂字幕，受 `CLOUDEMBY_SEED_MOCK` 控制 |

---

## 三层漏斗智能刮削

CloudEmby 在扫描期坚持**轻量入库、严禁全量 `ffprobe`**，元数据补全交由 `ScraperService` 三层漏斗异步完成（不阻塞扫描与播放）：

| 层级 | 模块与机制 | 触发条件与工程边界 |
|---|---|---|
| **Layer 1：本地规则与安全 NFO** | [`nfo.py`](./src/cloudemby/scraper/nfo.py) + [`parser.py`](./src/cloudemby/scanner/parser.py) | 优先提取路径 `{tmdb-12345}` / `[tmdbid=12345]` 标签与同目录 `.nfo`（使用 `defusedxml` 禁用 DTD/XXE），回退 `guessit` + 中文季集正则；**零 LLM Token 消耗** |
| **Layer 2：轻量 LLM 兜底** | [`llm.py`](./src/cloudemby/scraper/llm.py) | 仅当 Layer 1 未命中 TMDB 且管理员显式启用时触发；按目录粒度调用 OpenAI 兼容接口并写入 `scrape_directory_cache` 避免重复调用，内置 SSRF 元数据 IP 拦截与 JSON Schema 校验 |
| **Layer 3：TMDB 官方信息与合并** | [`tmdb.py`](./src/cloudemby/scraper/tmdb.py) + [`merge.py`](./src/cloudemby/scraper/merge.py) | 支持 Bearer Token 与 API Key 双鉴权、`zh-CN` 优先 + `en-US` 简介回退；海报经 `image.tmdb.org` 白名单代理并本地缓存；命中重复 `tmdb_id` 时单事务 `merge_media_items` 合并多源并保留全部播放进度 |

---

## Emby 协议与客户端兼容

CloudEmby 对 Emby 路由启用大小写不敏感匹配与 `/emby/*` + 根路径 `/*` 双前缀挂载，时间字段统一使用 `.NET Ticks`（`1 秒 = 10,000,000 Ticks`）：

| 功能分组 | 已实现端点 | 协议细节与客户端兼容要点 |
|---|---|---|
| **系统与认证** | `/System/Ping`（`GET`/`POST`）、`/System/Info/Public`、`/System/Info`、`/Users/Public`、`/Users/AuthenticateByName`、`/Users/Me`、`/Users/{userId}` | 同时兼容 `X-Emby-Token`、`X-MediaBrowser-Token`、`X-Emby-Authorization`、`Authorization: MediaBrowser ...` 及 Query `api_key` |
| **库与条目查询** | `/Users/{userId}/Views`、`/Users/{userId}/Items`、`/Items`、`/Users/{userId}/Items/Latest`、`/Users/{userId}/Items/Resume`、`/Users/{userId}/Items/{itemId}`、`/Search/Hints` | 支持 `ParentId`、`IncludeItemTypes`、`Filters`（`IsPlayed`/`IsUnplayed`/`IsFavorite`/`IsResumable`）、排序与分页 |
| **剧集与续播** | `/Shows/NextUp`、`/Users/{userId}/Sections/nextup/Items`、`/Shows/{seriesId}/Seasons`、`/Shows/{seriesId}/Episodes` | 按请求用户隔离计算 `UnplayedItemCount` 与 `NextUp` 下一集推进 |
| **播放与直出流** | `/Items/{itemId}/PlaybackInfo`（`GET`/`POST`）、`/Videos/{itemId}/stream[.container]`、`/Videos/{itemId}/original.{container}`、`/Items/{itemId}/Download`（`GET`/`HEAD`） | `PlaybackInfo` 强制返回 `SupportsDirectPlay: true`、`SupportsDirectStream: true`、`SupportsTranscoding: false`；流端点返回 `302`（或百度 Range 代理 `206`）且不缓存 |
| **会话与播放记录** | `/Sessions/Playing`、`/Sessions/Playing/Progress`、`/Sessions/Playing/Stopped`、`/Users/{userId}/PlayedItems/{itemId}`、`/Users/{userId}/FavoriteItems/{itemId}` | 进度持久化于逻辑条目（`user_play_states`）；仅 `mock`/`tmdb`/`nfo`/`probe` 等可信时长启用 90% 自动完播判定 |
| **海报与字幕代理** | `/Items/{itemId}/Images/{imageType}[/{index}]`（`GET`/`HEAD`）、`/Videos/{itemId}/{mediaSourceId}/Subtitles/{index}/Stream.{fmt}`（`GET`/`HEAD`） | 图片代理支持匿名海报墙访问与 `ETag`；外挂字幕鉴权拉取并自动转 UTF-8 缓存 |
| **边缘端点兜底** | `/Items/*/Similar`、`/ThemeMedia`、`/ThemeSongs`、`/ThemeVideos`、`/Intros`、`/SpecialFeatures`、`/LocalTrailers`、`/Ancestors`、`/CriticReviews`、`/DisplayPreferences/*`、`/Sessions/Capabilities*`、`/Sessions/Logout`、`/Branding/Configuration`、`/Plugins`、`/LiveTv/Info`、`/Playback/BitrateTest`、`/Library/VirtualFolders` 及 `/emby/{rest:path}` | 避免 Rex / Infuse 顺手请求边缘接口触发 `404`/`500` 导致界面卡顿；根路径绝不无条件 catch-all |

| 客户端 | 接入模式 | 支持状态 | 说明 |
|---|---|---|---|
| **Rex** | Emby 标准协议 | **已适配** | 覆盖海报墙、多清晰度选流、外挂字幕、进度上报与 `NextUp` 续播 |
| **Infuse** | Emby 直连模式（Direct Mode） | **已适配** | 透传客户端 `User-Agent` 换链直出硬解，兼容大小写混合路由与边缘兜底 |

---

## 本地开发与配置

CloudEmby 采用严格的五层路由隔离与单向模块依赖，完整 14 张数据表结构、唯一约束与接口契约请参阅 [ARCHITECTURE.md](./ARCHITECTURE.md)。

<details>
<summary>后端与前端本地开发环境搭建（uv + Vite）</summary>

1. 安装 Python 3.12 依赖并同步虚拟环境：

```bash
uv sync
```

2. 构建前端静态产物（构建输出至 `web/dist`，由 FastAPI 自动托管在 `/console`）：

```bash
cd web && npm ci && npm run build && cd ..
```

3. 启动本地开发服务器：

```bash
uv run uvicorn cloudemby.main:app --host 0.0.0.0 --port 8096 --reload
```

4. 前端热更新开发（另开终端，需先启动后端提供 `/api/admin/*` 与 `/health`）：

```bash
cd web && npm run dev
```

</details>

<details>
<summary>环境变量与 config.example.yaml 配置详解</summary>

CloudEmby 支持 YAML 配置文件（默认读取工作目录 `config.yaml`，可通过 `CLOUDEMBY_CONFIG_FILE` 指定路径，参考模板 [`config.example.yaml`](./config.example.yaml)）与 `CLOUDEMBY_*` 环境变量；环境变量优先级高于 YAML 文件。TMDB 与 LLM 凭据在 Web 控制台 `/console/settings` 配置后使用 Fernet 加密写入 `system_settings`。

| 环境变量 | YAML 键名 | 默认值 | 说明 |
|---|---|---|---|
| `CLOUDEMBY_HOST` | `server.host` | `0.0.0.0` | 监听地址 |
| `CLOUDEMBY_PORT` | `server.port` | `8096` | 监听端口 |
| `CLOUDEMBY_SERVER_NAME` | `server.server_name` | `CloudEmby` | Emby 服务端显示名称 |
| `CLOUDEMBY_DATA_DIR` | `server.data_dir` | `./data` | SQLite 数据库、`.secret_key`、海报与字幕缓存目录 |
| `CLOUDEMBY_ENABLE_PUBLIC_USERS` | `server.enable_public_users` | `true` | 是否通过 `/Users/Public` 暴露活跃用户列表 |
| `CLOUDEMBY_DATABASE_URL` | `database.database_url` | `sqlite+aiosqlite:///./data/cloudemby.db` | SQLAlchemy 异步连接串（支持切换 `postgresql+asyncpg://`） |
| `CLOUDEMBY_SECRET_KEY` | `auth.secret_key` | `""` | Fernet 加密主密钥；留空时自动生成并写入 `data_dir/.secret_key` |
| `CLOUDEMBY_ADMIN_USERNAME` | `auth.admin_username` | `admin` | 首次启动引导管理员用户名 |
| `CLOUDEMBY_ADMIN_PASSWORD` | `auth.admin_password` | `""` | 首次启动引导管理员密码；留空时自动生成随机密码并记录到启动日志 |
| `CLOUDEMBY_REDIRECT_CACHE_TTL` | `cache.redirect_cache_ttl` | `1200` | 302 直链缓存 TTL（秒，允许范围 `900`–`1800`） |
| `CLOUDEMBY_CACHE_MAX_ENTRIES` | `cache.cache_max_entries` | `4096` | 302 直链 LRU 缓存最大条目数 |
| `CLOUDEMBY_ASSET_CACHE_MAX_MB` | `cache.asset_cache_max_mb` | `512` | 海报与字幕磁盘缓存上限（MB，最小 `16`） |
| `CLOUDEMBY_ENABLE_SCAN_SCHEDULER` | — | `true` | 是否启用后台周期定时扫描调度器（`ScanScheduler`） |
| `CLOUDEMBY_SEED_MOCK` | `mock_seed.seed_mock` | `true` | 首次启动且无媒体库时是否注入 Mock 网盘与示例片库 |
| `CLOUDEMBY_MOCK_STREAM_URL` | `mock_seed.mock_stream_url` | `""` | Mock 默认测试视频直链；留空使用本机内置 `/mock-media/*` 演示视频（支持 Range 206） |
| `CLOUDEMBY_MOCK_MEDIA_DIR` | `mock_seed.mock_media_dir` | `./assets/mock-media` | 本机内置 Mock 视频与 PNG 海报资源目录 |
| `CLOUDEMBY_CONFIG_FILE` | — | `config.yaml` | 自定义 YAML 配置文件路径 |
| `CLOUDEMBY_WEB_DIST_DIR` | — | `./web/dist` | 前端构建产物目录覆盖路径 |
| `CLOUDEMBY_ALEMBIC_INI` | — | `./alembic.ini` | Alembic 配置文件路径覆盖 |

</details>

<details>
<summary>切换 PostgreSQL 与 Alembic 数据库迁移（0001–0004）</summary>

1. 确保 PostgreSQL 数据库已创建，并在 `docker-compose.yml` 或环境变量中设置连接串（使用脱敏占位格式）：

```bash
export CLOUDEMBY_DATABASE_URL="postgresql+asyncpg://cloudemby:••••••••@db.example.com:5432/cloudemby"
```

2. 服务启动 Lifespan 会自动执行 Alembic 迁移至最新 `head`（当前包含 `0001_initial_schema` → `0002_phase2_mount_schedule_and_115` → `0003_add_baidu_netdisk_provider` → `0004_phase3_scraper_fields`，共 14 张表）；如需手动执行：

```bash
uv run alembic upgrade head
```

</details>

<details>
<summary>测试与代码规范检查（pytest / ruff / tsc）</summary>

```bash
# 运行全部 70 项后端单元测试、Emby 协议、115/百度网盘、三层刮削与安全回归测试
uv run pytest

# 运行后端代码风格与静态规则检查
uv run ruff check src tests

# 运行前端 TypeScript 类型检查与生产构建验证
cd web && npm run typecheck && npm run build
```

</details>

---

<div align="center">
<sub>
Emby® 为 Emby Media LLC 注册商标，Infuse® 为 Firecore LLC 注册商标，Rex、OpenList / AList、115、百度网盘、TMDB 等名称及标识均归其各自权利人所有。CloudEmby 与上述产品或团队无任何隶属、授权或官方背书关系。
</sub>
</div>
