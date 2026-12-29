# CloudEmby Web 管理控制台 UI/UX 设计规范（UI_DESIGN.md）

> **适用范围**：CloudEmby Phase 1 Web 管理控制台（挂载路径 `/console`，技术栈 `React 19 + TypeScript + Vite + Tailwind CSS`）。  
> **文档目标**：作为前端实现、API 对接与界面走查的唯一视觉与交互基准，确保工程实现零猜测，同时为后续 `README.md` 深/浅色自适应 Hero 截图提供一致的视觉质量保障。

---

## 1. 产品气质与视觉定位

### 1.1 设计哲学：Cinema Ops Console（影院级运维控制台）

CloudEmby 不是传统重度媒体墙，而是一套**自建私人影音云盘网关（Emby 协议兼容 API Facade）**。控制台的视觉气质定位为 **「影院级运维控制台（Cinema Ops Console）」**：

- **克制与高信噪比**：像专业调色台 / 线性基础设施工具（Linear / Raycast / DaVinci Studio）一样冷静精确，优先呈现可操作状态、技术参数与链路可观测性。
- **结构优于装饰**：以精细的 `1px` 细边框、克制的表面层级（Surface Tonal Elevation）和严谨排版建立层次；**严禁**廉价霓虹紫粉渐变、过度玻璃拟态模糊、大面积高饱和色块或营销式横幅。
- **架构心智显性化**：在 UI 信息架构中自然传达 CloudEmby 的核心优势——**逻辑条目与物理多源解耦**、**302 透传 UA 直连免转码**、**网盘凭证脱敏零泄露**。
- **健康态零噪音**：系统运行正常时，界面中**不允许出现**任何红色告警横幅、无意义的红点徽章或常驻提示条；仅在真实异常或明确操作反馈时按需浮现。

### 1.2 双主题视觉策略（深色默认 + 浅色无缝适配）

控制台完整支持 **深色（默认）** 与 **浅色** 两套主题，满足日常暗室运维、系统偏好自适应以及 `README.md` 双主题截图一致性要求：

1. **主题解析优先级与防闪烁（Zero-FOUC）**：
   - 持久化存储键：`localStorage.getItem("cloudemby_theme")`，取值 `'dark' | 'light'`（未设置时自动遵循系统）。
   - 解析规则：若存在本地手动设置则优先采用；否则检测 `window.matchMedia('(prefers-color-scheme: light)').matches`——系统显式偏好浅色时启用 `light`，系统偏好深色或无偏好（`no-preference`）时默认启用 `dark`。
   - **首屏防闪烁**：在 `web/index.html` 的 `<head>` 中注入极短同步内联脚本，在 React 挂载前立即设置 `<html data-theme="dark|light">`（并同步 `.dark` 类名），杜绝加载闪白。
   - **顶栏一键切换**：点击顶栏主题按钮立即在 `dark ↔ light` 间切换并写入 `localStorage`；若未手动覆盖，实时监听 `matchMedia` 变化自动跟随系统。
2. **双主题结构一致性铁律（截图对齐基准）**：
   - 两套主题共享完全一致的网格、间距、字号、字重、`1px` 边框宽度与圆角，切换主题**零布局抖动（0px CLS）**。
   - 深色模式依赖表面色阶差与细边框区隔层级；浅色模式使用冷白画布 `#F5F6F7` + 纯白卡片 `#FFFFFF` + 极轻微阴影区隔层级。
   - 所有正文与次要文字在双主题下均满足 **WCAG 2.1 AA（≥ 4.5:1）** 对比度标准。

---

## 2. Design Tokens（设计变量系统）

所有颜色均定义为语义化 CSS Custom Properties（置于 `web/src/styles/tokens.css`），并通过 Tailwind 映射为语义类名（如 `bg-surface`、`text-secondary`、`border-default`），**禁止在业务组件中硬编码 Hex 色值**。

### 2.1 色彩 Token 定义

主操作按钮采用高对比建筑感 **中性黑白（Snow / Ink）**，保持运维台冷静权威；品牌与焦点强调色采用克制的 **Cinema Emerald（影院祖母绿）**，既呼应 Emby 基因，又与语义状态色清晰分层。

```css
/* web/src/styles/tokens.css */

:root,
[data-theme="dark"] {
  color-scheme: dark;

  /* Surface 层级（由深至浅微抬升） */
  --bg-canvas: #0A0B0D;          /* 全局页面画布 */
  --bg-sidebar: #0E1013;         /* 左侧导航栏 */
  --bg-surface: #131519;         /* 卡片、表格容器 */
  --bg-surface-elevated: #1A1D23;/* 弹窗、抽屉、下拉菜单、表头 */
  --bg-surface-hover: #21252D;   /* 列表行 / 次级按钮悬停 */
  --bg-surface-subtle: #101216;  /* 凹陷代码块、只读信息槽、输入框底 */
  --bg-overlay: rgba(5, 6, 8, 0.72);

  /* Border 边框层级（统一 1px） */
  --border-subtle: rgba(255, 255, 255, 0.06);  /* 表格行分隔、内部分割线 */
  --border-default: rgba(255, 255, 255, 0.10); /* 卡片外框、输入框边框 */
  --border-strong: rgba(255, 255, 255, 0.18);  /* 悬停边框、选中项外框 */

  /* Typography 文字层级 */
  --text-primary: #F3F4F6;       /* 主标题、核心指标、主文案 (~16.5:1) */
  --text-secondary: #A1A7B3;     /* 正文辅助说明、表格次要列 (~7.6:1) */
  --text-muted: #7D8494;         /* 时间戳、元数据标签、占位提示 (~4.9:1) */
  --text-disabled: #545B69;      /* 禁用态文字 */

  /* Brand & Focus Accent（Cinema Emerald） */
  --accent: #2EC486;
  --accent-hover: #3AD495;
  --accent-text: #34D399;        /* 链接、选中态、技术强调文字 */
  --accent-soft: rgba(46, 196, 134, 0.12);
  --accent-border: rgba(46, 196, 134, 0.30);

  /* Primary Button（高对比冷静主按钮） */
  --btn-primary-bg: #F3F4F6;
  --btn-primary-hover: #E2E5EA;
  --btn-primary-text: #0A0B0D;

  /* Semantic Status 语义状态 */
  --status-ok: #22C55E;
  --status-ok-bg: rgba(34, 197, 94, 0.12);
  --status-ok-text: #4ADE80;

  --status-warn: #F59E0B;
  --status-warn-bg: rgba(245, 158, 11, 0.12);
  --status-warn-text: #FBBF24;

  --status-info: #38BDF8;
  --status-info-bg: rgba(56, 189, 248, 0.12);
  --status-info-text: #7DD3FC;

  --status-danger: #EF4444;
  --status-danger-bg: rgba(239, 68, 68, 0.12);
  --status-danger-text: #F87171;

  --status-muted: #7D8494;
  --status-muted-bg: rgba(125, 132, 148, 0.14);
  --status-muted-text: #A1A7B3;

  /* Elevation 阴影 */
  --shadow-sm: 0 1px 2px rgba(0, 0, 0, 0.35);
  --shadow-md: 0 8px 24px rgba(0, 0, 0, 0.45);
  --shadow-lg: 0 16px 48px rgba(0, 0, 0, 0.60);
}

[data-theme="light"] {
  color-scheme: light;

  /* Surface 层级（冷白画布 + 纯白卡片） */
  --bg-canvas: #F5F6F7;
  --bg-sidebar: #EFEFF1;
  --bg-surface: #FFFFFF;
  --bg-surface-elevated: #FFFFFF;
  --bg-surface-hover: #F1F3F5;
  --bg-surface-subtle: #F7F8FA;
  --bg-overlay: rgba(15, 23, 42, 0.36);

  /* Border 边框层级 */
  --border-subtle: rgba(15, 23, 42, 0.06);
  --border-default: rgba(15, 23, 42, 0.11);
  --border-strong: rgba(15, 23, 42, 0.20);

  /* Typography 文字层级 */
  --text-primary: #111318;       /* (~18.4:1) */
  --text-secondary: #4B5262;     /* (~7.8:1) */
  --text-muted: #666E80;         /* (~5.1:1) */
  --text-disabled: #9AA1B0;

  /* Brand & Focus Accent（Deep Architectural Emerald） */
  --accent: #0E8A5B;
  --accent-hover: #0B744C;
  --accent-text: #0B704A;        /* (~6.1:1) */
  --accent-soft: rgba(14, 138, 91, 0.10);
  --accent-border: rgba(14, 138, 91, 0.28);

  /* Primary Button */
  --btn-primary-bg: #111318;
  --btn-primary-hover: #252A34;
  --btn-primary-text: #FFFFFF;

  /* Semantic Status 语义状态 */
  --status-ok: #16A34A;
  --status-ok-bg: rgba(22, 163, 74, 0.10);
  --status-ok-text: #15803D;

  --status-warn: #D97706;
  --status-warn-bg: rgba(217, 119, 6, 0.10);
  --status-warn-text: #B45309;

  --status-info: #0284C7;
  --status-info-bg: rgba(2, 132, 199, 0.10);
  --status-info-text: #0369A1;

  --status-danger: #DC2626;
  --status-danger-bg: rgba(220, 38, 38, 0.10);
  --status-danger-text: #B91C1C;

  --status-muted: #666E80;
  --status-muted-bg: rgba(102, 110, 128, 0.12);
  --status-muted-text: #4B5262;

  /* Elevation 阴影 */
  --shadow-sm: 0 1px 2px rgba(15, 23, 42, 0.05);
  --shadow-md: 0 8px 24px rgba(15, 23, 42, 0.08);
  --shadow-lg: 0 16px 48px rgba(15, 23, 42, 0.14);
}
```

**Tailwind CSS 语义映射示例**（推荐 Tailwind CSS v4 `@theme inline`，若使用 v3 则在 `tailwind.config.ts` 中映射同名变量）：

```css
/* web/src/styles/globals.css */
@import "tailwindcss";
@import "./tokens.css";

@theme inline {
  --color-canvas: var(--bg-canvas);
  --color-sidebar: var(--bg-sidebar);
  --color-surface: var(--bg-surface);
  --color-surface-elevated: var(--bg-surface-elevated);
  --color-surface-hover: var(--bg-surface-hover);
  --color-surface-subtle: var(--bg-surface-subtle);
  --color-border-subtle: var(--border-subtle);
  --color-border-default: var(--border-default);
  --color-border-strong: var(--border-strong);
  --color-ink-primary: var(--text-primary);
  --color-ink-secondary: var(--text-secondary);
  --color-ink-muted: var(--text-muted);
  --color-accent: var(--accent);
  --color-accent-text: var(--accent-text);
  --font-sans: var(--font-sans);
  --font-mono: var(--font-mono);
}
```

### 2.2 字体与排版规范

考虑到自建 Docker 容器常运行于内网/离线环境，**禁止依赖外部 Google Fonts CDN**，采用高质量离线系统无衬线 + 等宽字体栈（可选打包轻量 `Inter` / `JetBrains Mono` WOFF2 子集）：

```css
:root {
  --font-sans: "Inter", "HarmonyOS Sans SC", "PingFang SC", "Hiragino Sans GB",
    "Microsoft YaHei", system-ui, -apple-system, BlinkMacSystemFont, sans-serif;
  --font-mono: "JetBrains Mono", "SFMono-Regular", ui-monospace, "Cascadia Code",
    Menlo, Monaco, Consolas, monospace;
}
```

| 排版角色 | 字号 / 行高 | 字重 | 字体族与特性 | 典型场景 |
|---|---|---|---|---|
| **KPI 指标大数字** | `28px / 34px` | `600` | `--font-mono`, `tabular-nums`, `-0.02em` | 仪表盘顶部 4 枚 KPI 数字 |
| **页面主标题** | `20px / 28px` | `600` | `--font-sans`, `-0.015em` | 各页顶栏 / 页头标题 |
| **区块 / 卡片标题** | `14px / 20px` | `600` | `--font-sans` | 卡片头部、抽屉分段标题 |
| **正文 / 表格主列** | `13.5px / 20px` | `400` / `500` | `--font-sans` | 表单标签、片名、用户名、说明文字 |
| **辅助说明 / 次要列** | `12.5px / 18px` | `400` | `--font-sans`, `--text-secondary` | 副标题、空状态说明、表单帮助提示 |
| **导航分组 / 表头标签** | `11.5px / 16px` | `500` | `--font-sans`, `tracking-[0.04em]`, `--text-muted` | 侧栏分组名、表格 `<thead>` |
| **技术元数据 / 路径 / ID** | `12px / 18px` | `400` / `500` | `--font-mono`, `tabular-nums` | Emby URL、`ServerId`、`ItemId`、远端路径、时间戳、文件大小 |
| **规格徽章（Spec Tag）** | `11px / 14px` | `500` | `--font-mono`, uppercase | `4K`、`2160P`、`HEVC`、`HDR10`、`DV`、`ASS`、`3 QPS`、`DIRECT` |

> **等宽强制规则**：所有数字计数、百分比、耗时、字节大小、QPS、TTL、时间戳均必须启用 `tabular-nums`，避免轮询刷新时数字跳动。

### 2.3 间距、圆角、边框与图标规范

- **间距基准**：严格基于 `4px` 网格（`4 / 8 / 12 / 16 / 20 / 24 / 32`）。
  - 页面内边距：桌面端 `p-6`（`24px`），移动端 `p-4`（`16px`）。
  - 卡片内边距：标准卡片 `p-5`（`20px`），紧凑 KPI 卡 `p-4`（`16px`）。
  - 网格间距：卡片矩阵 `gap-4`（`16px`），区块垂直间距 `space-y-5`（`20px`）。
- **圆角层级**：
  - `rounded`（`4px`）：技术规格徽章（`4K`、`HEVC`）、快捷键提示。
  - `rounded-md`（`6px`）：按钮、输入框、下拉选择器、导航激活项、小标签。
  - `rounded-lg`（`8px`）：内嵌代码块、提示条、媒体物理源子卡片。
  - `rounded-xl`（`12px`）：主卡片、Modal 弹窗、登录卡片。
  - `rounded-full`：状态指示圆点（`6px–8px`）、Switch 开关、用户头像徽章。
- **图标体系**：统一使用 **`lucide-react`**，全局默认 `strokeWidth={1.75}`，严禁混用多套图标库。
  - 尺寸标准：微徽章 `13px`、按钮/导航/行内操作 `16px`、顶栏/卡片头部 `18px`、空状态/登录品牌 `24px–32px`。

| 语义场景 | `lucide-react` 图标 | 语义场景 | `lucide-react` 图标 |
|---|---|---|---|
| 总览仪表盘 | `LayoutDashboard` | 刷新 / 扫描 | `RefreshCw` / `ScanSearch` |
| 网盘管理 | `HardDrive` | 主题深/浅切换 | `Moon` / `Sun` |
| 媒体库与挂载 | `FolderTree` | 复制 / 已复制 | `Copy` / `Check` |
| 片库检视 | `Film` | 电影 / 剧集 | `Clapperboard` / `Tv` |
| 用户与设备 | `Users` | 外挂字幕 | `Subtitles` |
| 系统设置 | `Settings` | 测试连接 / 延迟 | `PlugZap` / `Activity` |
| 远程目录浏览 | `Folder` / `FolderOpen` | 吊销 / 删除 | `LogOut` / `Trash2` |
| 302 直连 / 缓存 | `Zap` | 管理员 / 安全锁 | `ShieldCheck` / `Lock` |

---

## 3. 全局应用壳层与响应式布局

### 3.1 视窗断点与黄金桌面比例

| 断点区间 | 典型设备 | 布局行为 |
|---|---|---|
| **`≥ 1280px`（黄金视窗 `1280×820` & `1440+`）** | 桌面浏览器 / README 截图基准 | 左侧固定 `228px` 导航栏 + 右侧流体主内容区（`max-w-[1360px] mx-auto`）；`1280×820` 下总览页完整首屏呈 4 KPI + 快速接入卡 + 网盘/扫描双列区，**无横向滚动条** |
| **`1024px – 1279px`** | 小屏笔记本 | 保持 `220px` 侧栏；双列区域保持或微缩内边距至 `p-5` |
| **`768px – 1023px`** | 平板竖屏 | 左侧导航收起为抽屉（通过顶栏汉堡菜单触发）；KPI 卡片 `2×2` 网格 |
| **`< 768px`** | 移动端 | 顶部通栏 + 抽屉导航；卡片单列堆叠；宽表格外包 `overflow-x-auto` 或切为紧凑信息行 |

### 3.2 全局壳层线框结构（`1280×820`）

```text
+----------------------+------------------------------------------------------------------------+
| [◈] CloudEmby v0.1.0 | 页面标题 (总览仪表盘)        [● 服务正常]  [↻]  [☀/☾]  [AD admin ▾] | 56px Topbar
+----------------------+------------------------------------------------------------------------+
| 核心运维             |                                                                        |
| ▌ [⊞] 总览仪表盘     |   <main class="max-w-[1360px] mx-auto p-6 space-y-5">                  |
|   [▤] 网盘管理       |                                                                        |
|   [◫] 媒体库与挂载   |     (当前路由页面内容区)                                               |
|   [◩] 片库检视       |                                                                        |
|                      |                                                                        |
| 访问与系统           |                                                                        |
|   [◈] 用户与设备     |                                                                        |
|   [⚙] 系统设置       |                                                                        |
|                      |                                                                        |
|----------------------|                                                                        |
| Emby 直连端点        |                                                                        |
| /emby  [复制]        |                                                                        |
+----------------------+------------------------------------------------------------------------+
       228px                                         1052px (at 1280px)
```

### 3.3 侧边栏（Sidebar）与顶栏（Topbar）规范

- **侧边栏（`228px`）**：
  - **品牌头部（`h-14` / `56px`，底部 `1px` `--border-subtle`）**：定制极简几何 SVG 标识（影院播放棱镜与云弧融合，单色 `--accent`）+ `CloudEmby`（`15px font-semibold`）+ 紧凑版本胶囊 `v0.1.0`（`11px mono`）。
  - **导航分组**：
    - `核心运维`：总览仪表盘（`/console`）、网盘管理（`/console/drives`）、媒体库与挂载（`/console/libraries`）、片库检视（`/console/media`）。
    - `访问与系统`：用户与设备（`/console/users`）、系统设置（`/console/settings`）。
  - **激活态样式**：左侧 `2px` 竖向 `--accent` 指示条 + 背景 `--bg-surface-hover`（或 `--accent-soft` 微染）+ 图标 `--accent-text` + 文字 `--text-primary font-medium`。
  - **侧栏底槽**：单行紧凑卡片展示 `Emby 入口`（`/emby`）与一键复制图标，不占视觉焦点。
- **顶栏（`h-14` / `56px`，`sticky top-0 z-20`，背景 `--bg-canvas/90 backdrop-blur-sm` + 底边框 `--border-subtle`）**：
  - **左侧**：移动端汉堡按钮（`<1024px`）+ 当前页面标题（支持二级面包屑，如 `片库检视`）。
  - **右侧控制组（`gap-2`）**：
    1. **服务健康指示灯**：轮询 `/health`（每 30s 及窗口聚焦时刷新）。健康态显示静谧稳态绿点（**禁止呼吸闪烁动画造成干扰**）+ `服务正常`；Hover 显示 `Tooltip`（版本号、后端状态）。仅当 `/health` 不可达或返回非 `ok` 时切换为 `--status-danger` `连接中断`。
    2. **快速刷新按钮**：`RefreshCw` 图标按钮，点击使当前页面 TanStack Query 缓存立即失效重拉，刷新期间平滑旋转。
    3. **主题一键切换按钮**：深色态显示 `Sun`（Tooltip：`切换为浅色主题`），浅色态显示 `Moon`（Tooltip：`切换为深色主题`）。
    4. **当前管理员菜单**：圆形首字母标识（如 `A`）+ 当前用户名 + 向下箭头；展开 Popover 显示角色标签（`管理员`）、快捷跳转「修改密码（用户页）」及「退出登录」。

### 3.4 健康态、空状态与加载态规范

- **健康态零噪音**：正常运行时顶栏与页内无任何告警条、无未读红点、无“欢迎使用向导弹窗”。
- **空状态（Empty State）**：虚线边框容器（`border border-dashed border-default rounded-xl py-12 px-6 text-center`），包含 `32px` 弱化图标、一句明确说明（≤ 25 字）与唯一的主 CTA 按钮（如「添加 OpenList 网盘」「挂载首个媒体目录」）。
- **骨架屏（Skeleton）**：数据首次加载时使用与真实卡片/表格等高的静态微脉动色块（`--bg-surface-hover`），**禁止整页白屏转圈**。

---

## 4. Phase 1 全部页面与核心交互流

### 4.1 登录页（`/console/login`）

#### 布局与视觉
- 独立无侧栏居中画布（`min-h-screen flex items-center justify-center p-4`），背景叠加极微弱 `24px` 点阵纹理（不透明度 `3%`），右上角保留**主题切换按钮**（确保登录页双主题体验完整）。
- 居中登录卡（`w-full max-w-[400px] bg-surface border border-default rounded-xl p-7 shadow-md`）：
  - **顶部身份区**：CloudEmby 几何 Logo + 动态服务器名称（从公开接口获取 `server_name`，默认 `CloudEmby`）+ 副标题 `私人影音云盘网关 · 管理控制台` + 右上角版本号胶囊（如 `v0.1.0`）。
  - **登录表单**：
    - `用户名`：标准输入框，自动聚焦，`autoComplete="username"`。
    - `密码`：密码输入框 + 右侧显隐切换眼睛图标，`autoComplete="current-password"`。
    - 主按钮（全宽）：`登录控制台`（提交中禁用并展示 Spinner + `正在验证...`）。
  - **错误反馈**：仅在鉴权失败（401）或非管理员（403）或网络超时时，在表单上方平滑展开紧凑红色提示框（如 `用户名或密码错误` / `该账号无管理员权限`）。
  - **底部注脚**：弱化单行文字 `Emby 客户端请直接通过 /emby 入口连接`。

#### 交互流
1. 访问 `/console/login` 时自动请求公开服务信息（`/health` + `/emby/System/Info/Public` 或 `/api/admin/auth/info`）以展示服务器名称与版本号；若已有有效管理员 Token，直接重定向至 `/console`。
2. 任意受保护页面请求返回 `401 Unauthorized` 时，清除本地 Token 并携带 `?redirect=<原路径>` 跳转登录页，登录成功后自动回跳。

---

### 4.2 总览仪表盘（`/console`）

> 本页是 `README.md` 深/浅色 Hero 截图的核心展示页，必须在 `1280×820` 视窗下呈现极佳的密度平衡与视觉秩序。

#### 页面线框结构（`1280×820` 首屏全览）

```text
┌───────────────────┐ ┌───────────────────┐ ┌───────────────────┐ ┌───────────────────┐
│ 逻辑媒体条目  [◩] │ │ 物理文件源    [▤] │ │ 已启用网盘    [◉] │ │ 302 直链缓存  [⚡] │
│ 128               │ │ 164               │ │ 2 / 2             │ │ 94.2%             │
│ 电影 96 · 剧集 32 │ │ 含 36 项多源聚合  │ │ OpenList · Mock   │ │ 38 条缓存 · 20m   │
└───────────────────┘ └───────────────────┘ └───────────────────┘ └───────────────────┘

┌─────────────────────────────────────────────────────────────────────────────────────┐
│ 客户端快速接入   [302 直连 · 无需转码]   [Rex] [Infuse]                             │
│ 透传播放器 UA 实时换取网盘直链，客户端开启「直连模式」本地解码播放。                 │
│                                                                                     │
│ Emby 服务地址                                 ServerId                              │
│ [ https://media.example.com/emby    ] [复制]  [ a8f3c9d1e04b...729c       ] [复制]  │
│ 提示：同样兼容根路径直接接入；登录账号请在「用户与设备」中管理。                    │
└─────────────────────────────────────────────────────────────────────────────────────┘

┌─────────────────────────────────┐ ┌─────────────────────────────────────────────────┐
│ 网盘连接状态          管理全部 →│ │ 最近扫描任务                          媒体库挂载 →│
│ ● 家庭 OpenList   pan.ex... 3QPS│ │ 媒体库 / 路径         状态   目录/+增/~改 耗时  │
│ ● 内置 Mock 网盘  演示源     —  │ │ 电影 /4K原盘          ● 成功 12 / +8 / ~1  3.4s │
│ ○ 115 开放平台    Phase 2       │ │ 剧集 /美剧            ● 成功  6 / +24 / ~0 2.1s │
│                                 │ │ 电影 /Mock演示        ● 成功  2 / +3 / ~0  0.2s │
└─────────────────────────────────┘ └─────────────────────────────────────────────────┘
```

#### 核心模块规格

1. **顶部 4 枚 KPI 指标卡（`grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4`）**：
   - **逻辑媒体条目**：展示 `media_items_count`（主指标，电影+剧集逻辑顶层数或总项数并在副文案明示，如 `电影 96 · 剧集 32 (412 集)`）。
   - **物理文件源**：展示 `media_files_count`，副文案凸显多源解耦与字幕，如 `36 项多源 · 89 份外挂字幕`。
   - **已启用网盘**：展示 `enabled_drives / total_drives`，副文案展示已启用适配器类型标签（如 `OpenList · Mock`），状态点与实际连通性一致。
   - **302 直链缓存**：
     - 当有命中统计（`hits + misses > 0`）时，主指标显示命中率（如 `94.2%`），副文案显示 `当前 38 条 · TTL 20m`。
     - 当尚未发生播放请求（`hits + misses === 0`）时，主指标显示 `就绪`（或当前缓存条数 `0 条`），副文案显示 `TTL 20m · UA 隔离 · Singleflight`，**严禁展示 `NaN%` 或异常样式**。
2. **Rex / Infuse 快速接入卡片**：
   - 位于 KPI 下方的水平紧凑操作卡片，左边框可选 `2px` `--accent` 微高亮以标示入口重要性。
   - **Emby 服务地址**：前端默认自动拼接 `${window.location.origin}/emby`（等宽只读输入框 + 一键复制按钮；复制后图标变为绿色勾选并提示 `已复制`）。
   - **ServerId**：完整 32 位小写十六进制 UUID（等宽字体，支持一键复制）。
   - **接入摘要**：明确突出 **直连模式（Direct Play / Direct Stream）**、**无需服务端转码**、**透传 UA 302 跳转** 三大特性，并附带 `Rex`、`Infuse` 紧凑标签。
3. **下方双列运维区（`grid-cols-1 lg:grid-cols-12 gap-4`，左 5 列 / 右 7 列）**：
   - **网盘连接状态列表（5 列）**：展示前 5 条网盘实例（名称、Provider 类型徽章、脱敏域名如 `pan.example.com`、限流 QPS、启用状态点）；无外部网盘时清晰展示内置 Mock 与引导添加 OpenList 按钮。
   - **最近扫描任务状态表格（7 列）**：展示最近 5 条 `scan_tasks` 记录，列包括：`媒体库 / 挂载路径`、`状态徽章`（`成功` / `扫描中` / `失败` / `等待中`）、`目录 / 新增 / 更新`（等宽紧凑格式 `12 / +8 / ~1`）、`耗时`、`时间`；若有任务处于 `running`，该页自动触发轻量轮询更新状态。

---

### 4.3 网盘管理（`/console/drives`）

#### 页面布局
- **页头**：标题 `网盘管理` + 副文案 `配置只读扫描与 302 换链网盘实例，凭证保存后严格脱敏。` + 主按钮 `+ 添加 OpenList 网盘`。
- **网盘卡片网格（`grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4`）**：
  1. **内置 Mock 网盘卡片**（`provider_type === 'mock'`）：
     - 标签：`Mock`（`--status-muted` 或 `--status-info`）+ 副标签 `内置演示`。
     - 展示信息：数据来源（内置双源电影 + 多集剧集 + 外挂字幕）、测试流地址摘要（指向「系统设置」可自定义覆盖）、关联挂载数。
     - 操作：`测试连接`、启/禁用 Switch（不可删除）。
  2. **OpenList 网盘卡片**（`provider_type === 'openlist'`）：
     - 顶部：名称 + `OpenList` 徽章 + 启/禁用 Switch。
     - 元数据区（等宽键值列表）：
       - `服务地址`：`https://pan.example.com`
       - `鉴权方式`：`静态 Token` 或 `账号密码`（凭证值恒定显示为 `••••••••`，**严禁展示明文**）
       - `限流配置`：`2.5 QPS`（令牌桶 + 指数退避）
       - `挂载目录`：`2 个挂载`
     - 底部操作栏：
       - `测试连接`：点击后按钮进入 loading，完成后在卡片内联反馈条显示结果（例：`✓ 连通正常 · 78ms` 或 `✕ 401 鉴权失败`）。
       - `编辑`：打开右侧配置抽屉。
       - `删除`：点击弹出二次确认 Modal（明确告知将同时移除其下关联的挂载目录与未绑定物理源）。
  3. **115 开放平台占位卡片（Phase 2 规划）**：
     - 样式：`border-dashed border-default bg-surface-subtle`，右上角徽章 `Phase 2 即将支持`。
     - 内容：标题 `115 开放平台`，简介 `支持官方 PKCE OAuth 扫码授权与 pick_code 透传 UA 直链换取，安全合规免 Cookie。`
     - 底部按钮：禁用态 `即将支持`（无死链、不产生误导交互）。

#### 新增 / 编辑 OpenList 侧边抽屉（`width: 480px`，移动端全宽）
- **表单字段规格**：
  1. **网盘名称**（`name`，必填）：例 `家庭 OpenList 主库`。
  2. **OpenList 服务地址**（`base_url`，必填）：Placeholder `https://pan.example.com`；校验 `http://` 或 `https://` 前缀，提交前自动去除末尾 `/`；提示：`支持 OpenList / AList v3 HTTP API`。
  3. **鉴权方式切换**（Segmented Control：`静态 Token` | `用户名 + 密码`）：
     - **`静态 Token`**：单行密码输入框 `API Token`（带显隐按钮；编辑已有网盘时留空代表保持原凭证不变，Placeholder 显示 `已保存（••••••••），留空则不修改`）。
     - **`用户名 + 密码`**：`用户名` 文本输入框 + `密码` 密码输入框（编辑态同样支持密码留空保留原值，且后台自动登录换取 JWT）。
  4. **扫描限流阈值（`rate_limit_qps`）**：滑块（范围 `0.5` – `10.0`，步长 `0.5`，默认 `2.0`）联动右侧等宽数字输入框（后缀 `QPS`）；帮助文案：`限制每秒目录列举请求次数，避免触发上游网盘接口风控`。
  5. **立即启用**（`is_enabled`）：Switch，默认开启。
- **抽屉内「一键测试连接」**：
  - 底部操作栏左侧放置次级按钮 `测试连接`（图标 `PlugZap`），右侧为 `取消` 与主按钮 `保存网盘`。
  - 点击 `测试连接` 时，前端将当前表单配置（编辑态且未改密时附带 `drive_id` 指示后端复用已存凭证）发送至测试接口，**无需先保存即可验证连通性**。
  - 紧贴按钮区上方内联渲染测试结果卡：
    - 成功（`--status-ok`）：`连接验证成功 · 响应 92ms · 根目录可读`
    - 失败（`--status-danger`）：精准透出后端脱敏错误信息（如 `HTTP 401：Token 无效或已过期`、`连接超时：请检查服务地址可达性`）。
- **敏感凭证零泄露约束**：API 列表与详情接口绝不下发真实 Token/密码，仅下发 `auth_mode`、`username`（若为账号模式，可选）与 `has_credentials: true`；前端展示一律采用 `••••••••`，表单关闭时立即清空内存态输入。

---

### 4.4 媒体库与目录挂载（`/console/libraries`）

#### 页面布局
- **页头**：标题 `媒体库与目录挂载` + 副文案 `定义 Emby 媒体库视图，将多个网盘远端目录聚合挂载并触发增量扫描。` + 主按钮 `+ 新建媒体库`。
- **媒体库卡片列表（`space-y-4`）**：每个媒体库为一个独立结构化卡片：
  - **卡片头部**：
    - 左侧：类型图标（`Clapperboard` 电影 / `Tv` 剧集）+ 媒体库名称（如 `4K 电影库`）+ 类型徽章（`movies` / `tvshows`）+ 统计信息（`2 个挂载 · 96 部逻辑影片`）+ 排序权重标签（`#1`）。
    - 右侧操作组：`+ 挂载目录`（次级按钮）、`扫描此库`（次级按钮，运行中禁用并转圈）、`编辑`（图标按钮）、`删除`（图标按钮，带确认 Modal）。
  - **挂载目录子表格（`library_mounts`）**：
    - 若尚未挂载目录：卡片内嵌轻量空状态行 `尚未绑定网盘目录` + 快捷按钮 `浏览并挂载远端目录`。
    - 列定义：
      1. `所属网盘`：Provider 徽章 + 网盘名称。
      2. `远端路径`：等宽路径文本（如 `/115网盘/电影/4K`），长路径自动省略并带完整路径 Tooltip。
      3. `最近扫描`：相对时间（`12 分钟前`）+ 精确时间 Tooltip。
      4. `扫描状态与进度`：
         - 空闲成功：`● 已完成` + 紧凑计数 `14 目录 · +6 新增 · ~2 更新 · 3.2s`
         - **运行中（Live Polling）**：细长 `2px` 祖母绿动态进度条 + `扫描中...` + 实时增量计数 `已扫 8 目录 · +4 新增 · ~1 更新 · 耗时 5.1s`
         - 失败：`● 扫描失败` + 可点击展开的 `查看错误` 按钮（Popover / 折叠区展示 `error_message` 并支持一键复制）。
      5. `操作`：`立即扫描`（单挂载触发）+ `解绑`（确认后移除挂载）。

#### 新建 / 编辑媒体库 Modal（`width: 440px`）
- `媒体库名称`（`name`，必填，例：`电影`、`美剧`）
- `内容类型`（`collection_type`，双卡片单选，创建后可提示谨慎修改）：
  - `电影 (movies)`：独立影片，自动支持多版本物理源聚合。
  - `剧集 (tvshows)`：自动按「剧集 → 季 → 单集」三层结构入库。
- `排序权重`（`sort_order`，数字输入，默认 `0`，数值越小在 Rex / Infuse 首页越靠前）。

#### 交互式远程目录浏览器弹窗（Remote Directory Picker，`width: 640px`，高度自适应上限 `580px`）
挂载网盘目录的核心交互组件，彻底消除手敲路径拼写错误：

```text
+--------------------------------------------------------------------------+
| 挂载远端目录至「电影」                                               [✕] |
+--------------------------------------------------------------------------+
| 选择网盘：[ 家庭 OpenList 主库 (OpenList) ▾ ]     [🔍 筛选当前目录...]   |
+--------------------------------------------------------------------------+
| 根目录  /  电影  /  4K原盘                                        [↻]   |
+--------------------------------------------------------------------------+
|  ↩  ..  返回上级目录                                                     |
|  [📁]  2024 院线精选                                   2026-12-10 21:04  |
|  [📁]  IMAX 典藏                                       2026-11-28 14:22  |
|  [📄]  Dune.Part.Two.2024.2160p.HEVC.mkv     18.4 GB  (仅预览不可选)     |
|  [📄]  Dune.Part.Two.2024.zh.ass              142 KB  (仅预览不可选)     |
+--------------------------------------------------------------------------+
| 当前将挂载：/电影/4K原盘                              [取消] [确认挂载]  |
+--------------------------------------------------------------------------+
```

- **交互细节**：
  1. **切换网盘**：顶部下拉框仅列出已启用网盘；切换网盘自动重置浏览路径为根目录 `/` 并触发 `GET /api/admin/drives/{id}/browse?path=/`。
  2. **面包屑导航**：路径按 `/` 拆分渲染，点击任意父级段立即跳回该层。
  3. **目录进入与选择**：
     - 单击文件夹行选中，双击文件夹（或点击行右侧 `进入 →` 按钮）钻取下一层目录；支持直接将当前所在目录作为挂载根路径（点击「确认挂载」挂载当前目录，或若高亮选中了子文件夹则明确展示「将挂载：`<选中路径>`」）。
     - 为避免歧义，**推荐清晰单一规则**：底部始终显示「当前将挂载路径」，用户进入目标目录后直接点「确认挂载」（也可点击子目录行的「选择此目录」单选 radio 选中而不必钻入）。
  4. **文件只读上下文预览**：目录中的视频与字幕文件以弱化态（`opacity-60`、不可选中）排在文件夹之后展示，并标注大小，帮助管理员一眼确认“选对了包含影片的目录”。
  5. **异常处理与限流提示**：若 OpenList 返回限流或超时，目录区展示结构化错误提示与「重试」按钮，不关闭弹窗。

#### 扫描实时轮询规范
- 点击「立即扫描」或「扫描此库」后立即乐观显示 `pending` / `running` 状态，并开启 **`1500ms` 轮询**（`GET /api/admin/scan-tasks?active_only=true` 或对应任务 ID）。
- 只要列表中存在任意 `pending` 或 `running` 任务即保持轮询；全部进入终态（`succeeded` / `failed`）后自动停止轮询，并自动触发 `libraries`、`media` 与 `dashboard` 缓存刷新 + 弹出完成 Toast（例：`「电影 / 4K原盘」扫描完成：新增 6 个文件`）。

---

### 4.5 片库检视（`/console/media`）

本页直观验证 CloudEmby 最核心的工程铁律：**逻辑 `MediaItem`（稳定 32 位 Hex `ItemId`）与底层物理源 `MediaFile[]` 严格解耦**。

#### 筛选工具栏与列表视图
- **工具栏（单行 Flex，移动端折行）**：
  - 搜索框（`w-72`）：`搜索片名、年份或 ItemId...`（`300ms` 防抖）。
  - 媒体库筛选下拉框：`全部媒体库` / 具体库名。
  - 类型分段过滤：`全部` | `电影` | `剧集`（注：默认列表按顶层逻辑项 `Movie` 与 `Series` 展示，剧集的季/单集在详情抽屉中展开，避免几百集把主表撑爆）。
  - 仅看多源筛选开关/芯片：`仅多源聚合`（快速检验多版本合并效果）。
  - 排序下拉框：`最近入库` | `片名 A–Z` | `发行年份`。
- **高信噪比表格（默认视图）**：
  - `影片 / 剧集`：`36×52px` 圆角固定比例海报缩略图（通过服务端代理路径加载，无海报时显示克制的片名首字 + 类型图标占位）+ 主标题 + 年份 + 弱化等宽 `ItemId` 前 8 位（`e4a9b102…`）。
  - `类型 / 媒体库`：`Movie` 或 `Series` 徽章（剧集附加 `2 季 · 16 集` 副文本）+ 所属库名。
  - `物理文件源`：源数量胶囊（`≥ 2 个源` 时以 `--accent-soft` 祖母绿微高亮，清晰标示多源聚合）+ 聚合后的最高/主要技术规格标签（如 `4K` `HEVC` `HDR10`）。
  - `外挂字幕`：关联字幕份数（如 `2 份` / `—`）。
  - `观看进度`：聚合最近观看状态（`已看完` / `进度 42%` + 极细 `3px` 进度条 / `未观看`）。
  - `入库时间`：等宽日期时间。
- **底部分页栏**：总条目数 + 每页条数切换（`20 / 50`）+ 上一页/下一页。

#### 右侧片库详情抽屉（`width: 600px`，移动端全宽）
点击任意行滑出详情抽屉，结构清晰分为 4 段：

1. **逻辑条目头部（Logical `MediaItem`）**：
   - `72×108px` 代理海报 + 标题 + 年份 + 类型徽章 + 时长（由 `.NET Ticks` 换算为 `2h 14m`，Tooltip 显示原始 `RunTimeTicks` 便于协议排错）。
   - 完整 32 位等宽 `ItemId`（带一键复制按钮）。
   - 若为 **剧集（`Series`）**：下方展示「季切换胶囊栏（`第 1 季` | `第 2 季`）」+ 单集紧凑列表（`S01E01`、单集名、时长、物理源数）；点击任意单集可展开或切换查看该单集对应的物理文件源与外挂字幕。
2. **解耦物理文件源列表（`MediaFiles[]` → Emby `MediaSources[]`）**：
   - 区块副文案：`以下物理源共同绑定至当前逻辑条目，洗版或新增清晰度源不会丢失观看进度。`
   - 每个 `MediaFile` 渲染为独立技术卡片（`bg-surface-subtle border border-default rounded-lg p-3.5`）：
     - 顶行：网盘来源徽章（`OpenList` / `Mock`）+ 网盘名 + 文件名（等宽、支持断行）+ 可用性标签（`可用` / `已离线`）。
     - 规格标签行（等宽微胶囊）：分辨率（`4K` / `2160P` / `1080P`）、视频编码（`HEVC` / `H264` / `AV1`）、动态范围（`DV` / `HDR10`）、音频编码（`EAC3` / `DTS`）、封装容器（`MKV` / `MP4`）、文件大小（`18.4 GB`）、直出标识（`DirectPlay`）。
     - 路径与 ID 折叠/明细行：完整远端路径 `file_path`（可一键复制）、`MediaSourceId`（`id`）、`external_file_id`。
3. **同目录外挂字幕（`MediaSubtitles[]`）**：
   - 列表展示字幕文件名、格式徽章（`ASS` / `SRT` / `VTT`）、语言代码（`zh-CN` / `en`）、`默认` / `强制` 标记，以及弱化标注 `服务端磁盘代理缓存`。
   - 无字幕时展示单行静默文案 `未检测到同目录外挂字幕`。
4. **观看状态与元数据刮削区**：
   - **观看记录（`UserPlayStates`）**：紧凑表格列出各用户对该逻辑项的进度（用户名、状态 `已看完` / `01:04:12 (48%)`、播放次数、收藏星标、最后观看时间）。
   - **TMDB 元数据与纠偏（Phase 3 预留位）**：展示当前 `TMDB ID`（如 `未刮削` 或数字 ID）与解析来源（`文件名规则解析`）；右侧放置**只读占位入口**按钮 `手动指定 TMDB ID`（禁用态 + 徽章 `Phase 3` + Tooltip：`Phase 3 三层漏斗刮削器上线后开放手动纠偏与目录级缓存覆盖`）。

---

### 4.6 用户与设备（`/console/users`）

采用单页清晰双区块垂直结构（桌面端一屏兼顾用户管理与活跃客户端会话，避免多余二级跳转）。

#### 区块 1：Emby / 控制台用户列表
- **头部**：`用户管理` + 副文案 `账号同时用于 Rex / Infuse 登录；仅管理员可访问本控制台。` + 主按钮 `+ 创建用户`。
- **用户表格**：
  - `用户名`：圆形首字母头像 + 用户名 + 角色标签（管理员显示 `ShieldCheck` + `管理员` 祖母绿徽章，普通用户显示 `普通用户`）。
  - `账号状态`：`启用` / `已禁用` 状态点 + 内联 Switch（**安全保护**：禁止禁用当前登录账号或最后一个活跃管理员，Hover 时提示原因）。
  - `活跃设备`：当前有效 `user_tokens` 数量（如 `2 台设备`）。
  - `创建时间`：等宽日期。
  - `操作`：`重置密码`（次级小按钮）、`删除`（对当前自身与唯一管理员禁用）。
- **创建用户 Modal（`width: 420px`）**：
  - `用户名`（必填，唯一校验）
  - `密码`（必填，≥ 6 位，附带一键「生成随机密码」图标按钮 + 显隐切换）
  - `管理员权限`（Switch，默认关）
  - `立即启用`（Switch，默认开）
- **重置密码 Modal（`width: 420px`）**：
  - 目标用户只读徽章 + `新密码` + `确认新密码` + 复选框 `同时吊销该用户所有已登录客户端令牌`（默认勾选，提升安全性）。

#### 区块 2：已登录客户端设备会话（`user_tokens`）
- **头部**：`已登录设备会话` + 副文案 `实时展示通过 Emby 协议或控制台签发的持久会话令牌，支持按设备吊销。` + 按用户筛选下拉框。
- **设备会话表格**：
  - `客户端 / 设备`：根据 `client_name` 智能识别并展示客户端特征标签（如 **`Infuse`**、**`Rex`**、**`CloudEmby Console`**、其他 Emby 客户端）+ 版本号等宽胶囊（`app_version`）+ 设备名（`device_name`，如 `Apple TV 4K`、`iPhone 16 Pro`）。
  - `所属用户`：用户名标签。
  - `DeviceId`：等宽截断展示，悬停显示完整 ID。
  - `会话标识`：脱敏前缀/尾码（例 `••••••••a91f`，**绝不返回或展示完整 Token**）；若为当前控制台正在使用的会话，标注 `当前会话` 徽章。
  - `最近活跃`：相对时间（`2 分钟前`）+ 精确时间 Tooltip（`last_used_at`）。
  - `操作`：`吊销令牌` 按钮（点击弹出轻量确认，确认后立即吊销并从列表移除；吊销当前自身会话时给出二次警告并在完成后跳回登录页）。

---

### 4.7 系统设置（`/console/settings`）

采用单栏专注表单流（`max-w-[780px]`），按职责拆分为 3 张设置卡片，并配备**脏数据感知（Dirty-State）底部保存条**（仅在有未保存改动时高亮「保存设置」与「放弃修改」）。

#### 卡片 1：Emby 服务身份与访问控制
- **服务器名称（`server_name`）**：文本输入，用于 Emby 客户端显示及控制台登录页标题。
- **服务器唯一标识（`server_id`）**：等宽只读输入框 + 一键复制按钮；提示：`首次启动生成并持久化，变更将导致 Rex / Infuse 识别为全新服务器`。
- **允许公开用户列表（`enable_public_users`）**：Switch 开关；说明：`控制 /Users/Public 接口是否返回用户清单。局域网内开启方便客户端点选；公网部署强烈建议关闭`。

#### 卡片 2：302 播放与直链缓存策略
- **302 直链缓存 TTL（`redirect_cache_ttl`）**：
  - 滑块 + 等宽数字输入，范围严格约束在 **`15` – `30` 分钟**（默认 `20` 分钟，与 `AGENTS.md` 铁律 #2 对齐），右侧同步显示换算秒数（如 `1200 秒`）。
  - 下方内嵌只读策略条（`bg-surface-subtle`）：展示 `UA 原样透传：已启用` · `缓存键：(DriveId, FileId, User-Agent)` · `防击穿：Singleflight 并发合并`。
- **Mock 测试流直链 URL（`mock_stream_url`）**：
  - URL 输入框（支持 `http://` / `https://` MP4/MKV 测试流地址）+ 右侧 `恢复默认` 按钮。
  - 帮助文案：`Phase 1 未配置外部网盘时，Mock 媒体源播放请求将 302 跳转至此直链，便于快速实测 Rex / Infuse 播放链路`。

#### 卡片 3：运行环境与持久化存储（只读观测）
等宽键值对双列网格（所有敏感信息如 PostgreSQL 连接串中的密码均须由后端脱敏后下发）：
- `服务版本`：`v0.1.0`
- `数据库类型`：`SQLite (aiosqlite · WAL)` / `PostgreSQL (asyncpg)`
- `数据库位置`：`/data/cloudemby.db`（或脱敏后的 PG Host/DB 名）
- `海报代理缓存路径`：`/data/cache/images`
- `字幕代理缓存路径`：`/data/cache/subtitles`
- `Emby 协议入口`：`/emby/*` 与根路径白名单别名（直出免转码模式）

---

## 5. 前端工程架构与组件规范

### 5.1 推荐目录结构（`web/`）

```text
web/
├── index.html                      # 内联零闪烁主题初始化脚本 + 标题
├── package.json
├── vite.config.ts                  # base: '/console/'，开发代理 /api, /health, /emby
├── tsconfig.json
└── src/
    ├── main.tsx                    # React 19 入口、QueryClientProvider、ThemeProvider
    ├── app/
    │   ├── router.tsx              # createBrowserRouter (basename: '/console') + 路由守卫
    │   └── providers.tsx           # TanStack Query + ToastProvider + AuthProvider
    ├── styles/
    │   ├── tokens.css              # 双主题语义 CSS Custom Properties（2.1 节）
    │   └── globals.css             # Tailwind 导入、基础重置、滚动条与 focus-visible 规范
    ├── lib/
    │   ├── api-client.ts           # Fetch 封装（自动附带 Admin Token、401 统一跳转、错误规范化）
    │   ├── format.ts               # ticksToDuration() / ticksToPercent() / formatBytes() / formatRelativeTime()
    │   ├── theme.ts                # 主题读写、system preference 监听
    │   └── cn.ts                   # clsx + tailwind-merge
    ├── types/
    │   └── admin.ts                # 与 /api/admin/* 严格对应的 TypeScript 接口定义
    ├── components/
    │   ├── ui/                     # 无业务依赖的基础原子组件库
    │   │   ├── Button.tsx
    │   │   ├── Input.tsx
    │   │   ├── Select.tsx
    │   │   ├── Switch.tsx
    │   │   ├── Slider.tsx
    │   │   ├── Badge.tsx
    │   │   ├── Card.tsx
    │   │   ├── Table.tsx
    │   │   ├── Modal.tsx
    │   │   ├── Drawer.tsx
    │   │   ├── SegmentedControl.tsx
    │   │   ├── CopyButton.tsx
    │   │   ├── Skeleton.tsx
    │   │   ├── EmptyState.tsx
    │   │   ├── ConfirmDialog.tsx
    │   │   └── Toast.tsx
    │   └── layout/                 # 全局壳层组件
    │       ├── AppShell.tsx
    │       ├── Sidebar.tsx
    │       ├── Topbar.tsx
    │       ├── HealthIndicator.tsx
    │       ├── ThemeToggle.tsx
    │       └── PageHeader.tsx
    └── features/                   # 按业务页面聚合（高内聚）
        ├── auth/
        │   └── LoginPage.tsx
        ├── dashboard/
        │   ├── DashboardPage.tsx
        │   ├── KpiGrid.tsx
        │   ├── QuickConnectCard.tsx
        │   └── RecentScansTable.tsx
        ├── drives/
        │   ├── DrivesPage.tsx
        │   ├── DriveCard.tsx
        │   ├── Drive115PlaceholderCard.tsx
        │   └── DriveFormDrawer.tsx
        ├── libraries/
        │   ├── LibrariesPage.tsx
        │   ├── LibraryCard.tsx
        │   ├── LibraryFormModal.tsx
        │   ├── MountRow.tsx
        │   └── RemoteDirectoryPickerModal.tsx
        ├── media/
        │   ├── MediaPage.tsx
        │   ├── MediaFilters.tsx
        │   ├── MediaDetailDrawer.tsx
        │   └── MediaSourceCard.tsx
        ├── users/
        │   ├── UsersPage.tsx
        │   ├── UserFormModal.tsx
        │   ├── ResetPasswordModal.tsx
        │   └── DeviceSessionsTable.tsx
        └── settings/
            └── SettingsPage.tsx
```

> **部署与路由铁律**：`vite.config.ts` 必须配置 `base: '/console/'`，FastAPI 侧将 `/console` 静态构建产物挂载并对 `/console/*` 未知子路径回退返回 `index.html`，彻底避免与 `/emby/*` 及 `/api/admin/*` 冲突。

### 5.2 核心原子组件规格清单

| 组件 | 变体 / 尺寸 | 关键行为与样式约定 |
|---|---|---|
| `Button` | `primary` / `secondary` / `ghost` / `danger`；`sm (30px)` / `md (36px)` | 内置 `loading` 态（冻结宽度防抖动 + 旋转图标）；主按钮使用 `--btn-primary-bg` |
| `Badge` | `neutral` / `accent` / `ok` / `warn` / `info` / `danger` / `mono` | `mono` 变体专用于 `4K`、`HEVC`、`ASS`、`3 QPS`、`Phase 2` 等技术标签 |
| `Drawer` | `width: 480px`（表单）/ `600px`（片库详情） | 右侧滑出（`200ms ease-out`），头部固定、内容区滚动、底部操作栏吸底 |
| `Modal` | `sm (420px)` / `md (520px)` / `lg (640px)` | 居中弹出，点击遮罩可选关闭，表单修改未保存时可提示 |
| `CopyButton` | 独立按钮或嵌于只读输入框右侧 | 复制成功后切换 `Check` 图标 + `--status-ok-text` 持续 `1600ms`，降级兼容非 HTTPS 剪贴板回退 |
| `Switch` | 标准 `36×20px` | 激活态填充 `--accent`，未激活 `--border-strong`，内置 `role="switch"` 与 `aria-checked` |
| `Toast` | `success` / `info` / `warning` / `error` | 固定于右下角（`bottom-5 right-5`，避开顶栏按钮），最多叠放 3 条；成功 `3.5s` 自动消失，错误 `6s` 或手动关闭 |

### 5.3 前端 ↔ 后端 `/api/admin/*` 接口对接约定

为保证前端与 FastAPI `admin/` 路由无缝协作，汇总 Phase 1 全部页面所需的管理 API 契约（全部受管理员 Bearer Token / `X-Admin-Token` 保护，登录与公开信息除外）：

| 模块 | 方法与推荐路径 | 页面用途与关键字段约束 |
|---|---|---|
| **健康与认证** | `GET /health` | 顶栏健康指示灯，返回 `{ status: "ok", version }` |
| | `GET /api/admin/auth/info`（或 `/emby/System/Info/Public`） | 登录页展示 `server_name`、`version`（公开、无敏感信息） |
| | `POST /api/admin/auth/login` | 用户名/密码登录，返回管理员会话 Token 与用户信息 |
| | `GET /api/admin/auth/me` | 校验当前管理员会话并获取当前用户名 |
| | `POST /api/admin/auth/logout` | 吊销当前控制台会话 Token |
| **总览** | `GET /api/admin/dashboard` | 返回 KPI（逻辑条目、物理源、字幕数、网盘启停数、302 缓存命中/条目/TTL）、`server_id`、网盘摘要列表、最近扫描任务 |
| **网盘管理** | `GET /api/admin/drives` | 网盘列表（凭证**必须脱敏**，仅返回 `auth_mode`、`has_credentials`、`credential_mask: "••••••••"`） |
| | `POST /api/admin/drives` / `PUT /api/admin/drives/{id}` / `DELETE /api/admin/drives/{id}` | 新增、更新（凭证留空则保留原值）、删除网盘 |
| | `POST /api/admin/drives/test` / `POST /api/admin/drives/{id}/test` | 一键测试连接，返回 `{ ok, latency_ms, message }` |
| | `GET /api/admin/drives/{id}/browse?path=/...` | 远程目录浏览器，返回当前 `path` 及 `entries[]`（`name, path, external_id, is_dir, size, modified_at`） |
| **媒体库与扫描** | `GET /api/admin/libraries` / `POST` / `PUT /{id}` / `DELETE /{id}` | 媒体库列表（嵌套返回其 `mounts[]` 与最近一次扫描任务状态）及增删改 |
| | `POST /api/admin/libraries/{id}/mounts` / `DELETE /api/admin/mounts/{mount_id}` | 挂载/解绑远端目录 |
| | `POST /api/admin/mounts/{mount_id}/scan` / `POST /api/admin/libraries/{id}/scan` | 触发单个挂载或整库后台扫描，返回新建的 `scan_task` |
| | `GET /api/admin/scan-tasks` / `GET /api/admin/scan-tasks/{task_id}` | 扫描任务列表与实时进度轮询（`status, scanned_dirs, added_files, updated_files, error_message, started_at, finished_at`） |
| **片库检视** | `GET /api/admin/media` | 分页筛选逻辑 `MediaItem`（支持 `library_id, item_type, q, multi_source_only, sort, page, page_size`） |
| | `GET /api/admin/media/{item_id}` | 逻辑项详情，包含关联的 `media_files[]`、`media_subtitles[]`、`play_states[]`；剧集附带 `seasons[]` 与 `episodes[]` |
| **用户与设备** | `GET /api/admin/users` / `POST` / `PATCH /{id}` / `DELETE /{id}` | 用户列表、创建、启停切换、删除 |
| | `POST /api/admin/users/{id}/reset-password` | 重置密码（支持 `revoke_tokens: boolean`） |
| | `GET /api/admin/sessions` / `DELETE /api/admin/sessions/{token_id}` | 已登录设备令牌列表（仅返回脱敏令牌后缀 `token_hint`）及单条吊销 |
| **系统设置** | `GET /api/admin/settings` / `PUT /api/admin/settings` | 读写 `server_name`、`enable_public_users`、`mock_stream_url`、`redirect_cache_ttl`（后端同样强校验 15–30 分钟），并附带只读环境信息（DB 类型、路径、缓存目录） |

> **时间单位铁律提醒**：后端返回的 `runtime_ticks` 与 `position_ticks` 均为 `.NET Ticks`（`1 秒 = 10,000,000 Ticks`），前端统一通过 `lib/format.ts` 中的 `ticksToSeconds(ticks)` / `ticksToDuration(ticks)` 换算，绝不在业务组件内散落魔术数字。

---

## 6. 状态管理、反馈机制与无障碍规范

### 6.1 状态分层与缓存策略
- **服务端状态**：统一采用 `@tanstack/react-query`（v5），按领域划分 `queryKey`（`['health']`、`['dashboard']`、`['drives']`、`['libraries']`、`['scan-tasks']`、`['media', params]`、`['media-detail', id]`、`['users']`、`['sessions']`、`['settings']`）。
  - 变更操作（Mutation）成功后精准 `invalidateQueries` 相关键，并弹出明确 Toast。
  - 扫描任务存在 `pending | running` 时启用 `refetchInterval: 1500`，终态自动关闭轮询；`/health` 使用 `refetchInterval: 30000`。
- **客户端 UI 状态**：仅限抽屉/弹窗开关、当前选中条目、主题与筛选参数（片库筛选建议同步至 URL Query，支持刷新与分享不丢状态）。
- **错误分级呈现**：
  - **表单字段校验错误** → 紧贴对应输入框下方 `12px` `--status-danger-text` 提示，不弹 Toast。
  - **操作执行结果（保存/测试/扫描/吊销）** → 右下角 Toast 通知（测试连接同步在抽屉/卡片内联呈现）。
  - **页面级加载失败（5xx / 断网）** → 卡片内结构化重试态，不整页崩溃白屏（顶层配置 React ErrorBoundary）。

### 6.2 无障碍（a11y）与键盘交互细节
- **焦点可见性**：全站统一 `:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }`，严禁 `outline: none` 吞掉键盘焦点。
- **弹窗与抽屉**：打开时自动将焦点移入首个交互元素并启用 Focus Trap；按 `Escape` 关闭并将焦点还原至触发按钮；背景 `<main>` 设为 `inert` 或 `aria-hidden="true"`。
- **远程目录浏览器键盘操作**：支持 `↑` / `↓` 移动高亮目录、`Enter` 钻入目录、`Backspace` 返回上级目录、`Escape` 关闭弹窗。
- **语义与读屏**：侧栏使用 `<nav aria-label="主导航">`，纯图标按钮必须提供 `aria-label` 与 Tooltip，Toast 容器与扫描进度条标注 `aria-live="polite"`。
- **动效尊重**：遵循 `@media (prefers-reduced-motion: reduce)`，减弱或禁用过渡位移动画。

---

## 7. 界面走查与 README 截图验收清单

前端控制台编码完成并进入 UI/UX 走查阶段时，按以下清单逐项核验：

1. **双主题零偏差**：在 `1280×820` 视窗下分别截取深色与浅色模式的总览仪表盘（`/console`）、网盘管理（`/console/drives`）与片库检视（`/console/media`），确认布局像素级对齐、无文字低对比度、无硬编码错色。
2. **健康态画面洁净**：截图及正常运行时无任何红色报错条、无测试告警、无多余红点，版本号与代码完全一致。
3. **零隐私与凭据泄露**：页面 DOM、演示数据与截图中仅使用脱敏域名（`pan.example.com`、`media.example.com`）与脱敏凭据占位符（`••••••••`），绝不出现真实内网地址、Token、Cookie 或个人隐私路径。
4. **核心闭环可感**：仪表盘清晰可见「302 直连免转码」与一键复制 Emby 地址；片库抽屉清晰呈现单 `MediaItem` 对应多 `MediaFile` 与外挂字幕；设置页严格约束 TTL 15–30 分钟并可配置 Mock 测试流。
5. **响应式无破坏**：分别验证 `1280×820`、`1440×900` 与 `390×844` 移动端抽屉导航及表格滚动均无内容裁切或溢出。
