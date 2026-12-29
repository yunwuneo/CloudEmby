# CloudEmby 协作与开发规范（AGENTS.md）

本项目为轻量级自建网盘媒体服务 **CloudEmby**（Emby 协议兼容 API Facade + Web 控制台）。
技术栈：**Python 3.12（`uv`）+ FastAPI + SQLAlchemy 2.0 Async + Alembic + SQLite（可平滑切换 PostgreSQL）+ React / TypeScript / Vite / Tailwind CSS + Docker**。

所有参与本仓库开发、评审、设计与测试的代理必须严格遵守本文档及 [ARCHITECTURE.md](./ARCHITECTURE.md) 中的架构边界与工程铁律。

---

## 1. 角色分工与模型路由表

| 角色 | 适用任务范围 | 指定 Provider / Model / 参数 | 降级策略 |
|---|---|---|---|
| **指挥官（Coordinator）** | 需求对齐、任务拆解、进度统筹、汇总验收、最终决策 | 主会话模型 | — |
| **代码审查 / 架构评审子代理** | 架构方案评审、关键技术选型把关、阶段代码 Review、安全性与边界检查 | **Google Antigravity** / `gemini-4-neon` (`thought_level: "xhigh"`) | 当 Gemini 4 Neon 不可用时，降级至 **Google Antigravity** / `gemini-helium` (`thought_level: "xhigh"`) |
| **UI/UX 设计子代理** | 前端控制台全部 UI/UX 视觉设计、布局规范、交互动效、组件设计与界面走查 | **Google Antigravity** / `claude-opus-5-5` (`thought_level: "high"`) | 当 Claude Opus 5.5 不可用时，降级至 **Google Antigravity** / `gemini-4-neon` (`thought_level: "xhigh"`) |
| **测试与排错子代理** | 单元/集成测试编写与执行、构建排错、运行时 Bug 定位与修复验证 | **Google Antigravity** / `gemini-helium` (`thought_level: "high"`) | 当 Gemini Helium 不可用时，降级至 **Google Antigravity** / `gemini-4-hydrogen` (`thought_level: "high"`)；若两者均不可用，须先向用户确认替代模型后再派发，不得静默切换 |
| **简单检索与总结子代理** | 文档/依赖/外部 API 资料检索（如 OpenList / 115 / Emby 协议细节）、目录巡检、信息整理与摘要 | **Google Antigravity** / `gemini-helium` (`thought_level: "medium"`) | 当 Gemini Helium 不可用时，降级至 **Google Antigravity** / `gemini-4-hydrogen` (`thought_level: "high"`) |
| **实现子代理（Implementation）** | 脚手架搭建、Python FastAPI 后端模块、网盘适配器与 React/TS 前端控制台编码 | **Google Antigravity** / `gemini-helium` (`thought_level: "high"`) | 当 Gemini Helium 不可用时，降级至 **Google Antigravity** / `gemini-4-hydrogen` (`thought_level: "high"`) |

### 1.1 运行时参数映射与能力探测

指挥官在**每个新会话首次派发子代理前**，必须先调用 `orchestrator_capabilities` 核实当前可用 Provider 实例与参数枚举：

- **Google Antigravity**（`driverKind: "antigravity"`，通常 `providerInstanceId: "antigravity"`）：
  - `gemini-4-neon`：`thought_level` 枚举为 `low | medium | high | xhigh`；架构评审与代码审查使用最高档 **`thought_level: "xhigh"`**。
  - `claude-opus-5-5`：`thought_level` 枚举为 `low | medium | high`；UI/UX 设计与界面走查使用 **`thought_level: "high"`**。
  - `gemini-helium`：若当前运行时支持 `thought_level`，实现与测试排错传 **`high`**、简单检索与总结传 **`medium`**、作为审查降级传 **`xhigh`**；若 `orchestrator_capabilities` 未声明其 `options` 列表，则按能力探测结果省略 `options` 使用默认档位。
  - `gemini-4-hydrogen`：`thought_level` 枚举为 `low | medium | high | xhigh`（默认 `high`），作为 `gemini-helium` 不可用时的降级模型，使用 **`thought_level: "high"`**。

### 1.2 降级与模型不可用处理原则

1. 仅在明确定义降级策略的角色上，允许按表执行对应降级，并在向用户汇报进度时注明已触发降级及原因。
2. **严禁静默切换**：
   - 若指定模型及其已配置的降级模型均不可用，必须暂停派发并向用户说明，待确认替代模型后再继续。
   - 其余未配置降级策略的角色若指定 Provider/模型不可用，同样不得擅自替换，须立即向用户说明并等待确认。

---

## 2. 指挥官（Coordinator）职责与调度规则

1. **只做统筹与把关，不越俎代庖**：
   - 需求澄清、架构决策、任务拆解、子代理调度、结果验收由指挥官主导。
   - 具体的代码实现、UI/UX 设计、大范围调研、测试排错必须派发给对应子代理执行。
   - **例外**：代码审查后的极小规模返工（几行显而易见的笔误、格式或小边界修复）以及快速单文件确认，指挥官可直接完成。
2. **自包含任务书（Task Brief）**：
   - 通过 `delegate_task` 派发的子代理不继承父会话上下文，指挥官必须在 `task` 中完整交代：任务目标、涉及文件路径、架构/风格约束、明确验收标准及要求返回的信息结构。
3. **并行与工作区隔离**：
   - 互不冲突的只读调研、设计、审查任务可并行派发（`isolation: "shared"`）。
   - 多路并行编码若可能触及重叠文件，使用 `isolation: "worktree"` 隔离；单路顺序实现或目录严格互斥任务可使用 `isolation: "shared"`。
   - 等待异步子代理完成时禁止轮询，遵循系统唤醒通知。
4. **独立复查**：
   - 每一轮新的代码审查或复查必须发起新的 `delegate_task`（附带改动摘要与关注点），不复用旧审查会话继续追问。

---

## 3. 标准开发工作流（SOP）

1. **需求对齐与前置调研**
   - 指挥官与用户明确需求、范围与验收标准。
   - 查阅外部协议/API（如 OpenList v3 API、Emby 协议客户端差异、115 开放平台、TMDB）时，派发 **简单检索与总结子代理**。
2. **方案与设计先行**
   - 涉及核心架构、数据库 Schema、模块边界、安全鉴权或 302 转发逻辑时，先派发 **代码审查 / 架构评审子代理** 评审技术方案。
   - 涉及前端控制台界面、布局、样式规范或组件设计时，先派发 **UI/UX 设计子代理** 输出设计方案。
3. **编码实现**
   - 指挥官拆分任务后派发 **实现子代理** 进行 Python FastAPI 后端模块与 React/TypeScript 前端控制台编码。
4. **测试与排错**
   - 派发 **测试与排错子代理** 编写/运行单元与集成测试、前端类型检查与构建验证、定位并验证修复问题。
5. **审查与走查**
   - 关键里程碑或较大改动完成后，派发 **代码审查 / 架构评审子代理** 进行代码 Review、安全性与边界检查。
   - 前端控制台改动完成后，由 **UI/UX 设计子代理** 进行界面与代码走查。
6. **汇总验收**
   - 指挥官汇总各方结论，确认测试、构建与审查全部通过后向用户交付结果。

---

## 4. 子代理执行规范

所有被派发的子代理必须遵守以下约束：

- **禁止二次派发**：子代理独立完成自身职责，除非任务书明确授权，否则不得自行再启动子代理。
- **遵循项目架构边界**：严格遵守 [ARCHITECTURE.md](./ARCHITECTURE.md) 与第 5 节工程铁律。
- **结构化回报**：完成任务后须清晰报告：
  1. 结论 / 改动文件清单；
  2. 关键实现或分析依据；
  3. 已运行的验证命令与结果（或明确说明未运行的验证及原因）；
  4. 风险、边界问题或需指挥官决策的事项。

---

## 5. CloudEmby 核心工程铁律（不可违背）

所有后端、前端、测试与审查工作必须强制校核以下约束：

1. **逻辑与物理严格解耦**：严禁把网盘 `file_id` / `pick_code` / 路径直接当作 Emby `ItemId`。`MediaItem` 持有稳定 32 位 Hex UUID，`MediaFile` 映射为 `MediaSources[]`，`UserPlayState` 仅关联 `MediaItem`（保证多源聚合与洗版不丢进度）。
2. **302 直链 UA 透传与缓存键**：向网盘换取直链时必须原样透传播放器的 `User-Agent`；直链缓存 Key 必须为 `(drive_account_id, external_file_id/pick_code, User-Agent)` 组合，TTL 15–30 分钟（默认 20 分钟），并配 Singleflight 并发合并防止多 Range 请求击穿限流。
3. **鉴权头全兼容与双路由前缀**：Emby 鉴权必须同时支持 `X-Emby-Token`、`Authorization: MediaBrowser ...`、`X-Emby-Authorization` 以及 URL Query `api_key`；Emby API 同时挂载 `/emby/*` 与根路径 `/*`；管理台接口隔离在 `/api/admin/*`，Web 控制台静态产物挂载于 `/console`，杜绝路径冲突。
4. **时间单位强制 `.NET Ticks`**：所有 `RunTimeTicks` 与 `PositionTicks` 必须使用 `.NET Ticks`（`1 秒 = 10,000,000 Ticks`），数据库字段使用 `BIGINT`，严禁传秒或毫秒。
5. **未实现接口优雅兜底**：客户端顺手请求的边缘接口（如 `/Similar`、`/ThemeMedia`、`/Intros`、`/SpecialFeatures`、`/Sessions/Capabilities`、`/DisplayPreferences/*` 等）必须返回 `200 OK`（`{"Items": [], "TotalRecordCount": 0}` 或合理空对象）或 `204 No Content`，严禁甩 `404`/`500` 导致 Rex / Infuse 卡死。
6. **强制直出声明与无全量 ffprobe**：`PlaybackInfo` 的 `MediaSources` 必须明确返回 `SupportsDirectPlay: true`、`SupportsDirectStream: true`、`SupportsTranscoding: false`；入库仅通过文件名正则/`guessit` 提取分辨率与编码，时长用 TMDB 或合理默认值兜底，严禁扫描期全量执行 `ffprobe`。
7. **海报与字幕服务端代理缓存**：TMDB 海报与网盘外挂字幕（`.srt`/`.ass`/`.vtt`）禁止直接吐原始外链或 302，必须经由服务端拉取并做本地磁盘缓存后吐给客户端。
8. **安全与零泄露**：网盘 Token、密码、JWT 密钥等绝不硬编码或写入日志/示例配置/截图；管理接口必须校验管理员身份；对 OpenList/115 扫描实施令牌桶限流与失败退避。

---

## 6. `README.md` 撰写与美化规范

撰写或更新 `README.md` 时，必须遵循 `readme-polish` 原则：

1. **100% 基于代码事实**：所有版本号、已实现 Emby 接口清单、支持的网盘适配器（如 OpenList / Mock / 规划中的 115）、客户端验证状态（Rex / Infuse）及已知限制，均须与源码和配置完全核对，严禁夸大未实现功能。
2. **尊重合规与免责声明**：清晰保留非官方 Emby 协议兼容项目声明、商标归属说明（Emby / TMDB / 115 / OpenList 等）及合法合规使用提示，不可弱化、删除或掩埋。
3. **视觉层次优于文字墙**：
   - 顶部保留必要提示/免责块后，使用居中 Hero 区：一句话定位 + 精炼技术栈副标题 + 3–5 枚统一 `style=flat-square` 徽章（字面连字符按 shields.io 规范转义为 `--`）+ 单行锚点导航。
   - 核心特性使用紧凑 HTML 表格（如 2×2 或 3×2）；界面展示优先采用干净真实的 `./docs/screenshots/*.png`（无报错横幅、脱敏演示数据、版本一致）；功能/客户端兼容性采用紧凑 GFM 表格。
   - 冗长的本地开发、数据库迁移、环境变量详解与测试步骤折叠在 `<details>` 中。
4. **零隐私与凭据泄露**：正文、示例配置与截图中严禁出现真实内网域名、公网私有地址、真实 Token/Cookie/AppID、个人文件路径，统一使用 `*.example.com` 与脱敏占位符（如 `••••••••`）。
5. **GFM 渲染与交付自检**：
   - `<details>` 内部在 `</summary>` 后、代码块前后与 `</details>` 前均保留空行。
   - 原始 HTML 块（`<div>`/`<table>`）内不留空行且标签严格闭合。
   - 所有相对链接（`./ARCHITECTURE.md`、`./docs/screenshots/*.png`）均对应实际存在的文件，无孤立截图。
   - 完成前逐项核对免责声明、截图视觉质量、表格列数、内部锚点及 `git status` 洁净度。
