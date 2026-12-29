> [!WARNING]
> **合规与免责声明**：CloudEmby 是一个独立开源的**非官方** Emby 协议兼容 API 网关项目，本身不提供、不聚合亦不分发任何影视资源与版权内容，不包含任何破解或绕过限制的功能。请仅在合法合规的前提下将其用于个人自建网盘媒体索引与标准播放器直连播放，并严格遵守您所在地区的法律法规及第三方网盘服务条款。

<div align="center">
  <h1>CloudEmby</h1>
  <p><strong>轻量级自建网盘媒体服务 —— Emby 协议兼容 API 网关与双主题运维控制台</strong></p>
  <p><code>Python 3.12 · FastAPI · SQLAlchemy Async · React 19 · Tailwind CSS · Docker</code></p>
  <p>
    <a href="./pyproject.toml"><img src="https://img.shields.io/badge/Version-v0.1.0-2EC486?style=flat-square" alt="Version" /></a>
    <a href="./pyproject.toml"><img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square" alt="Python" /></a>
    <a href="#协议与网盘支持"><img src="https://img.shields.io/badge/Emby%20API-Direct%20Play-0E8A5B?style=flat-square" alt="Emby API" /></a>
    <a href="#协议与网盘支持"><img src="https://img.shields.io/badge/Drive-OpenList%20%7C%20Mock-38BDF8?style=flat-square" alt="Drive" /></a>
    <a href="./docker-compose.yml"><img src="https://img.shields.io/badge/Docker-Ready-2496ED?style=flat-square" alt="Docker" /></a>
  </p>
  <p>
    <a href="#核心特性">核心特性</a> ·
    <a href="#界面预览">界面预览</a> ·
    <a href="#快速开始">快速开始</a> ·
    <a href="#协议与网盘支持">协议与网盘支持</a> ·
    <a href="#架构与路线图">架构与路线图</a> ·
    <a href="#本地开发与配置">本地开发与配置</a>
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
      <code>MediaItem</code> 持有稳定 32 位 Hex <code>ItemId</code>，<code>MediaFile</code> 映射为多版本 <code>MediaSources[]</code>，<code>UserPlayState</code> 仅绑定逻辑条目，多清晰度聚合、移库与洗版均不丢失播放进度。
    </td>
    <td width="50%" valign="top">
      <strong>302 直链 UA 透传与防击穿缓存</strong><br />
      播放时原样透传客户端 <code>User-Agent</code> 实时换取网盘直链，按 <code>(网盘实例, 文件哈希, UA)</code> 缓存（默认 20 分钟），并借助 <code>asyncio.shield</code> Singleflight 合并并发 Range 请求。
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>Rex / Infuse 直连免转码</strong><br />
      <code>PlaybackInfo</code> 强制声明 <code>DirectPlay</code> 与 <code>DirectStream</code>（不做服务端视频转码）；同时挂载 <code>/emby/*</code> 与根路径 <code>/*</code>，大小写不敏感并兼容四种 Emby 鉴权通道。
    </td>
    <td width="50%" valign="top">
      <strong>OpenList 限流扫描 + Mock 开箱试玩</strong><br />
      原生对接 OpenList / AList v3（静态 Token 与账密自动重登、令牌桶限流、<code>/d/</code> 回退与公网基址重写）；内置双源电影与剧集 Mock 网盘，首次启动即可完成协议联调。
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>海报与外挂字幕服务端代理缓存</strong><br />
      海报与外挂字幕（<code>.srt</code> / <code>.ass</code> / <code>.vtt</code>）经服务端流式代理拉取、按 <code>sha256</code> 原子磁盘缓存，并自动将 GBK/GB18030/UTF-16 字幕转码为 UTF-8，消除中文乱码。
    </td>
    <td width="50%" valign="top">
      <strong>内置深/浅双主题 Web 控制台</strong><br />
      基于 React 19 与 Tailwind CSS 构建的单容器管理台挂载于 <code>/console</code>，提供总览仪表盘、网盘配置、目录挂载扫描、片库多源检视与客户端设备令牌吊销。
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
      <sub>支持 Mock、OpenList 实例加密配置、连通性测试与 Phase 2 115 开放平台占位</sub>
    </td>
    <td width="50%" valign="top" align="center">
      <img src="./docs/screenshots/libraries.png" alt="媒体库与目录挂载" />
      <br />
      <strong>媒体库与目录挂载（<code>/console/libraries</code>）</strong>
      <br />
      <sub>多网盘远端目录挂载、重叠路径校验与异步增量扫描进度追踪</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top" align="center">
      <img src="./docs/screenshots/media-detail.png" alt="片库检视与多源详情抽屉" />
      <br />
      <strong>片库检视与多源详情（<code>/console/media</code>）</strong>
      <br />
      <sub>单逻辑条目聚合同名 2160p/1080p 物理源、外挂字幕、Ticks 进度与 Phase 3 TMDB 占位</sub>
    </td>
    <td width="50%" valign="top" align="center">
      <img src="./docs/screenshots/users-sessions.png" alt="用户与客户端会话" />
      <br />
      <strong>用户与客户端会话（<code>/console/users</code>）</strong>
      <br />
      <sub>统一管理 Emby 登录账号与 Infuse / Rex / Console 设备持久令牌并支持单端吊销</sub>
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

- **Web 管理控制台**：`http://media.example.com:8096/console`
- **Emby 客户端接入地址**：`http://media.example.com:8096` 或 `http://media.example.com:8096/emby`
- **公开健康检查**：`http://media.example.com:8096/health`

### Rex 与 Infuse（直连模式）接入指引

1. 在控制台「网盘管理」添加 OpenList 实例（或直接体验首次启动自动注入的 Mock 演示片库），并在「媒体库与挂载」挂载目录触发扫描。
2. 在 **Infuse** 中选择「添加 Emby（直连模式 / Direct Mode）」或 **Rex** 中选择添加 Emby 服务器，填写服务器地址 `https://media.example.com`（端口与 HTTPS 按实际反代填写）以及 CloudEmby 账号密码。
3. 播放时客户端向 `/Videos/{ItemId}/stream` 发起请求，CloudEmby 透传客户端 `User-Agent` 换链并返回 `302 Found`，由播放器直接向网盘直链拉流硬件解码。

> [!NOTE]
> - **首启管理员引导**：若 `CLOUDEMBY_ADMIN_PASSWORD` 留空，CloudEmby 会在首次启动日志中打印自动生成的 20 位随机管理员密码；请及时登录 `/console` 修改密码。
> - **反向代理配置铁律**：使用 Nginx / Caddy 等反向代理时，必须**原样透传 `User-Agent` 与 `Range` 请求头**，并**禁止缓存** `/Videos/*/stream*`、`/Items/*/Download` 的 `302` 响应及上游 OpenList `/api/*` 接口，否则会导致直链失效或跨客户端风控。

---

## 协议与网盘支持

### 网盘适配器状态

| 适配器标识 | 网盘类型 | 当前状态 | 说明 |
|---|---|---|---|
| `mock` | 内置 Mock 演示网盘 | **已实现（Phase 1）** | 内置双源电影（2160p HDR10 + 1080p）、3 集演示剧集与多语种字幕，受 `CLOUDEMBY_SEED_MOCK` 控制 |
| `openlist` | OpenList / AList v3 | **已实现（Phase 1）** | 支持静态 Token 与账密自动重登、`per_page=100` 分页列举、实例级令牌桶限流、UA 透传换链、`/d/` 回退与 `public_base_url` 重写 |
| `115_open` | 115 开放平台 | **规划中（Phase 2）** | 规划支持 PKCE OAuth 扫码授权与 `pick_code` 直链换取；当前版本创建该类型会返回 `400` 提示 Phase 2 支持 |

### 已实现 Emby 协议接口摘要

CloudEmby 对 Emby 路由启用大小写不敏感匹配与 `/emby/*` + 根路径 `/*` 双前缀挂载，时间字段统一使用 `.NET Ticks`（`1 秒 = 10,000,000 Ticks`）：

| 功能分组 | 已实现端点 | 协议细节与客户端兼容要点 |
|---|---|---|
| **系统与认证** | `/System/Ping`（`GET`/`POST`）、`/System/Info/Public`、`/System/Info`、`/Users/Public`、`/Users/AuthenticateByName`、`/Users/Me`、`/Users/{userId}` | 支持 `X-Emby-Token`、`X-MediaBrowser-Token`、`X-Emby-Authorization`、`Authorization: MediaBrowser ...` 及 Query `api_key` |
| **库与条目查询** | `/Users/{userId}/Views`、`/Users/{userId}/Items`、`/Items`、`/Users/{userId}/Items/Latest`、`/Users/{userId}/Items/Resume`、`/Users/{userId}/Items/{itemId}`、`/Search/Hints` | 支持 `ParentId`、`IncludeItemTypes`、`Filters`（`IsPlayed`/`IsUnplayed`/`IsFavorite`/`IsResumable`）、排序与分页 |
| **剧集与续播** | `/Shows/NextUp`、`/Users/{userId}/Sections/nextup/Items`、`/Shows/{seriesId}/Seasons`、`/Shows/{seriesId}/Episodes` | 按请求用户隔离计算 `UnplayedItemCount` 与 `NextUp` 下一集推进 |
| **播放与 302 直链** | `/Items/{itemId}/PlaybackInfo`（`GET`/`POST`）、`/Videos/{itemId}/stream[.container]`、`/Videos/{itemId}/original.{container}`、`/Items/{itemId}/Download`（`GET`/`HEAD`） | `PlaybackInfo` 强制返回 `SupportsDirectPlay: true`、`SupportsDirectStream: true`、`SupportsTranscoding: false`；流端点返回 `302` 且不缓存 |
| **会话与播放记录** | `/Sessions/Playing`、`/Sessions/Playing/Progress`、`/Sessions/Playing/Stopped`、`/Users/{userId}/PlayedItems/{itemId}`、`/Users/{userId}/FavoriteItems/{itemId}` | 进度持久化于逻辑条目（`user_play_states`）；仅真实/可信时长启用 90% 自动完播判定 |
| **海报与字幕代理** | `/Items/{itemId}/Images/{imageType}[/{index}]`（`GET`/`HEAD`）、`/Videos/{itemId}/{mediaSourceId}/Subtitles/{index}/Stream.{fmt}`（`GET`/`HEAD`） | 图片代理支持匿名海报墙访问与 `ETag`；外挂字幕鉴权拉取并自动转 UTF-8 缓存 |
| **边缘端点兜底** | `/Items/*/Similar`、`/ThemeMedia`、`/ThemeSongs`、`/ThemeVideos`、`/Intros`、`/SpecialFeatures`、`/LocalTrailers`、`/Ancestors`、`/DisplayPreferences/*`、`/Sessions/Capabilities*`、`/Branding/Configuration`、`/Plugins`、`/LiveTv/Info`、`/Playback/BitrateTest`、`/Library/VirtualFolders` 及 `/emby/{rest:path}` | 避免客户端顺手请求未实现接口触发 `404`/`500` 导致界面卡顿；根路径绝不无条件 catch-all |

> **客户端验证说明**：当前项目已通过涵盖上述 Emby 核心协议闭环、302 UA 透传缓存、字幕转码及安全回归的自动化测试；Rex 与 Infuse（直连模式）各真实客户端版本的边角字段差异将随实机验证反馈持续微调。

---

## 架构与路线图

CloudEmby 采用严格的五层路由隔离（系统与管理接口 `/health`、`/api/admin/*` → 控制台 SPA `/console` → Emby 核心协议双前缀 → 边缘白名单兜底 → `/emby/*` 鉴权兜底）与单向模块依赖，严禁在持有数据库事务期间发起远程网盘 HTTP 请求。完整表结构、唯一约束与接口契约请参阅 [ARCHITECTURE.md](./ARCHITECTURE.md)。

- **Phase 1（当前 `v0.1.0` 已完成）**：核心底座与 SQLite/PostgreSQL 跨库 Alembic 迁移、Emby 核心协议闭环、`Mock` 与 `OpenList` 适配器及限流扫描、基于 `guessit` + 中文季集正则的轻量入库管道（扫描期禁全量 `ffprobe`）、服务端海报/字幕代理缓存、React 19 双主题控制台与 Docker 交付。
- **Phase 2（规划中）**：`115_open` 网盘适配器（PKCE OAuth 控制台扫码授权、`pick_code` 直链与令牌滚动刷新）及增量目录变更优化。
- **Phase 3（规划中）**：三层漏斗刮削器（NFO/规则 → OpenAI 兼容 LLM 兜底 → TMDB 元数据与海报拉取）、目录级刮削缓存与控制台手动 TMDB ID 纠偏/重复项合并。

---

## 本地开发与配置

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

CloudEmby 支持 YAML 配置文件（默认读取工作目录 `config.yaml`，可通过 `CLOUDEMBY_CONFIG_FILE` 指定路径，参考模板 [`config.example.yaml`](./config.example.yaml)）与 `CLOUDEMBY_*` 环境变量；环境变量优先级高于 YAML 文件。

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
| `CLOUDEMBY_SEED_MOCK` | `mock_seed.seed_mock` | `true` | 首次启动且无媒体库时是否注入 Mock 网盘与示例片库 |
| `CLOUDEMBY_MOCK_STREAM_URL` | `mock_seed.mock_stream_url` | `""` | Mock 默认测试视频直链；留空使用本机内置 `/mock-media/*` 演示视频（支持 Range 206） |
| `CLOUDEMBY_MOCK_MEDIA_DIR` | `mock_seed.mock_media_dir` | `./assets/mock-media` | 本机内置 Mock 视频与 PNG 海报资源目录 |
| `CLOUDEMBY_CONFIG_FILE` | — | `config.yaml` | 自定义 YAML 配置文件路径 |
| `CLOUDEMBY_WEB_DIST_DIR` | — | `./web/dist` | 前端构建产物目录覆盖路径 |
| `CLOUDEMBY_ALEMBIC_INI` | — | `./alembic.ini` | Alembic 配置文件路径覆盖 |

</details>

<details>
<summary>切换 PostgreSQL 与 Alembic 数据库迁移</summary>

1. 确保 PostgreSQL 数据库已创建，并在 `docker-compose.yml` 或环境变量中设置连接串（使用脱敏占位格式）：

```bash
export CLOUDEMBY_DATABASE_URL="postgresql+asyncpg://cloudemby:••••••••@db.example.com:5432/cloudemby"
```

2. 服务启动 Lifespan 会自动执行 Alembic 迁移至最新 `head`；如需手动执行或生成迁移脚本：

```bash
uv run alembic upgrade head
```

</details>

<details>
<summary>测试与代码规范检查（pytest / ruff / tsc）</summary>

```bash
# 运行全部后端单元测试、Emby 协议闭环、OpenList/扫描与安全回归测试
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
Emby® 为 Emby Media LLC 注册商标，Infuse® 为 Firecore LLC 注册商标，Rex、OpenList / AList、TMDB 等名称及标识均归其各自权利人所有。CloudEmby 与上述产品或团队无任何隶属、授权或官方背书关系。
</sub>
</div>
