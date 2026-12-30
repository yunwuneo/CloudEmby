# CloudEmby Web 控制台重构设计规范（UI_REDESIGN_V2.md）

> **适用范围**：CloudEmby Web 管理控制台（`web/`，挂载路径 `/console`，技术栈 `React 19 + TypeScript + Vite + Tailwind CSS v4 + TanStack Query v5 + lucide-react`）。  
> **设计目标**：将控制台从「开发运维表单工具」彻底重塑为面向真实个人与家庭影音用户的**商业级极简工作台**（参考 Drivemby 的产品克制感与 Linear / Raycast 的单屏工作台交互范式），同时 **100% 保留并优雅承载现有全部后端 API 功能**，不遗漏任何操作，也不虚构后端不存在的字段。  
> **工程约束**：严格遵守 [ARCHITECTURE.md](../ARCHITECTURE.md)、[AGENTS.md](../AGENTS.md) 与 [ADMIN_API_CONTRACT.md](./ADMIN_API_CONTRACT.md) 中的全部架构铁律与接口契约。

---

## 1. 设计哲学与前后对比诊断

### 1.1 旧版控制台的核心痛点诊断

基于现有前端源码与截图（`hero-dark.png`、`drives.png`、`libraries.png`、`settings-scraper.png`），旧版存在 5 类明显影响商业产品质感的结构性问题：

| 诊断维度 | 旧版现状（V1） | 新版重构方向（V2） |
|---|---|---|
| **视口与滚动模型** | `AppShell` 使用 `min-h-screen` 全局滚动；设置页长达 800+ 行瀑布，媒体库多层卡片叠加，滚动时丢失上下文。 | **一屏工作台锁死（`h-screen w-screen overflow-hidden`）**：侧栏、顶栏、筛选条、分页条全部固定，仅数据列表/内容区局部 `overflow-y-auto`。 |
| **导航与标题冗余** | 顶栏显示页面名，内容区 `PageHeader` 又重复超大 `<h1>` + 长副标题；侧栏带无用分组名、版本号胶囊与底部大号 `/emby` 框；顶栏堆砌健康胶囊、刷新、主题、头像框。 | **消除双重标题**：移除独立 `Topbar` 与 `PageHeader`，合并为单层 `52px` `ViewHeader`（承载标题、视图级 Tab 与唯一 Primary CTA）；账号与主题极简化归入侧栏底部。 |
| **容器与控件过载** | 万物皆 `Card`（卡片套表格、卡片套多行参数）；网盘页 3 个并排「添加」按钮；每个媒体库卡片塞 5 个操作按钮；满屏红绿蓝描边胶囊。 | **扁平 `1px` 分割线 + 渐进式披露**：废除常规卡片容器；每屏最多 **1 个 Primary CTA**；列表仅露 2–3 个核心字段；详情进右侧 `Drawer`，低频操作收进 `...` `DropdownMenu`。 |
| **信息架构与术语** | 概览页塞满 220px 绿色营销横幅（`Singleflight`、`User-Agent`、`DirectPlay`）；设置页塞入 `scrape_directory_cache`、`Fernet` 科普提示；片库列表直接裸露 32 位 Hex `ItemId`。 | **彻底净化产品语言**：剔除全部科普横幅、营销口号与开发行话，回归「连网盘 → 建媒体库 → 看片库 → 接播放器」自然心智；排查用技术 ID 收入详情抽屉折叠区。 |
| **色彩与去 AI 味** | 深色底偏冷蓝黑（`#0E1013`/`#1A1D23`），高饱和荧光祖母绿（`#2EC486`/`#22C55E`）高频出现在导航背景、开关、边框与大量胶囊中。 | **纯中性无色偏灰阶 + 单一低饱和松柏青**：主 CTA 采用高对比单色黑白反转；松柏青仅克制用于品牌标、焦点环、开关开启态与进度细条；语义色仅作 `6px` 圆点或极柔提示。 |

### 1.2 V2 四大核心设计铁律

1. **一屏工作台（Locked Viewport）**：所有页面（含登录页与控制台）锁定 `h-screen w-screen overflow-hidden`，严禁 `body` 全局滚动；所有视图保持 **≥ 30% 有效留白**，不为填满屏幕而捏造指标卡、图表或横幅。
2. **焦点唯一（Single Primary CTA）**：同一视口全屏仅允许存在 **1 个** `variant="primary"` 主行动按钮；其余操作按频次降级为 `secondary`、`ghost` 图标或收纳于 `...` 下拉菜单。
3. **展示即入口（Progressive Disclosure）**：主工作区只呈现核心概览与高频触发；编辑表单、完整参数、视频源/字幕明细统一由右侧 `Drawer` 承接；排查级技术字段默认折叠。
4. **扁平克制（Anti-AI Minimalism）**：主画布零 `box-shadow`、零渐变、零发光、零 Emoji；全局统一 `lucide-react` 线性图标（`strokeWidth={1.65}`）；所有计数、时长、体积、日期、比例强制 `tabular-nums`。

---

## 2. 设计令牌（Design Tokens）

完全沿用 `localStorage('cloudemby_theme')` + `<html data-theme="dark|light">` + `.dark` 类双主题机制，保留 `web/index.html` 首屏内联防闪烁脚本（同步将 favicon 中强调色更新为 `#3D9E7A`）。业务组件**严禁硬编码 Hex 色值**。

### 2.1 色彩系统（`web/src/styles/tokens.css`）

#### 配色决策说明
- **中性灰阶**：抛弃带蓝调的冷黑灰，改用接近 Linear / Raycast / Vercel 的纯中性炭灰（深色 `#0C0C0D` 画布 / `#09090A` 侧栏）与纯净编排白（浅色 `#FFFFFF` 画布 / `#F8F8F9` 侧栏），以极微弱明度阶梯与 `1px` 低透明度分割线建立秩序。
- **主 CTA 单色反转**：深色下为 `#F4F4F5` 浅底黑字，浅色下为 `#18181B` 深底白字，确保全屏唯一主行动点一眼识别且零色彩污染。
- **唯一品牌强调色（Muted Pine / 低饱和松柏青）**：深色 `#3D9E7A`（文字 `#5DB996`，对比度 `8.2:1`）、浅色 `#247A5B`（文字 `#1E6B4F`，对比度 `6.3:1`），显著降低饱和度以消除荧光感，与 `BrandMark` 协调且仅用于品牌标、键盘焦点环、开关激活态、进度细条与极少数激活图标。

```css
/* web/src/styles/tokens.css — CloudEmby V2 Minimalist Workbench Tokens */

:root {
  --ce-font-sans: "Inter", "HarmonyOS Sans SC", "PingFang SC", "Hiragino Sans GB",
    "Microsoft YaHei", system-ui, -apple-system, BlinkMacSystemFont, sans-serif;
  --ce-font-mono: "JetBrains Mono", "SFMono-Regular", ui-monospace, "Cascadia Code",
    Menlo, Monaco, Consolas, monospace;

  /* 空间与圆角常量 */
  --ce-radius-sm: 6px;
  --ce-radius-md: 8px;
  --ce-radius-lg: 10px;
  --ce-sidebar-width: 212px;
  --ce-header-height: 52px;

  /* 动效曲线（克制干脆，零弹跳） */
  --ce-ease-out: cubic-bezier(0.16, 1, 0.3, 1);
  --ce-duration-fast: 120ms;
  --ce-duration-base: 180ms;
}

:root,
[data-theme="dark"] {
  color-scheme: dark;

  /* Surface 层级（纯中性炭灰，无蓝偏） */
  --bg-canvas: #0C0C0D;                   /* 主工作区画布 */
  --bg-sidebar: #09090A;                  /* 左侧固定导航轨 */
  --bg-surface: #121214;                  /* 极少量静态容器 / 占位底 */
  --bg-surface-elevated: #18181B;         /* 浮层专用：Modal / Drawer / Dropdown / Toast */
  --bg-surface-hover: rgba(255, 255, 255, 0.04);
  --bg-surface-active: rgba(255, 255, 255, 0.075);
  --bg-surface-subtle: #111113;           /* 输入框、轨道、只读微槽 */
  --bg-overlay: rgba(0, 0, 0, 0.62);      /* 弹窗与抽屉遮罩 */

  /* Border 边框层级（全站统一 1px） */
  --border-subtle: rgba(255, 255, 255, 0.06);   /* 列表分割线、区块细线、外壳边界 */
  --border-default: rgba(255, 255, 255, 0.10);  /* 输入框、次级按钮、浮层外框 */
  --border-strong: rgba(255, 255, 255, 0.17);   /* 悬停态边框、强调态边框 */

  /* Typography 文字层级（均通过 WCAG 2.1 AA） */
  --text-primary: #F4F4F5;                /* 主标题、主列表名 (~17.5:1) */
  --text-secondary: #A1A1AA;              /* 次要内容、表单标签 (~7.4:1) */
  --text-muted: #787882;                  /* 辅助元数据、时间、占位符 (~4.55:1) */
  --text-disabled: #52525B;               /* 禁用态文字与图标 */

  /* Brand Accent（单一低饱和松柏青 — 仅克制点缀） */
  --accent: #3D9E7A;
  --accent-hover: #49AD88;
  --accent-text: #5DB996;                 /* (~8.2:1) */
  --accent-soft: rgba(61, 158, 122, 0.11);
  --accent-border: rgba(61, 158, 122, 0.28);

  /* Primary Button（高对比单色反转，零彩噪） */
  --btn-primary-bg: #F4F4F5;
  --btn-primary-hover: #E4E4E7;
  --btn-primary-text: #09090B;

  /* Semantic Status（低饱和状态点与柔和文字，禁高亮实心块） */
  --status-ok: #3EA875;
  --status-ok-bg: rgba(62, 168, 117, 0.10);
  --status-ok-text: #62C293;
  --status-ok-border: rgba(62, 168, 117, 0.22);

  --status-warn: #D4943A;
  --status-warn-bg: rgba(212, 148, 58, 0.10);
  --status-warn-text: #E2AC5B;
  --status-warn-border: rgba(212, 148, 58, 0.24);

  --status-info: #5B9BD5;
  --status-info-bg: rgba(91, 155, 213, 0.10);
  --status-info-text: #7EB4E6;
  --status-info-border: rgba(91, 155, 213, 0.22);

  --status-danger: #D95353;
  --status-danger-hover: #C24141;
  --status-danger-bg: rgba(217, 83, 83, 0.10);
  --status-danger-text: #E57878;
  --status-danger-border: rgba(217, 83, 83, 0.24);

  --status-muted: #71717A;
  --status-muted-bg: rgba(255, 255, 255, 0.055);
  --status-muted-text: #A1A1AA;
  --status-muted-border: rgba(255, 255, 255, 0.09);

  /* Elevation 阴影（主画布强制 0 阴影；以下仅用于浮层组件） */
  --ce-shadow-float: 0 8px 24px rgba(0, 0, 0, 0.42);
  --ce-shadow-panel: 0 16px 40px rgba(0, 0, 0, 0.56);
}

[data-theme="light"] {
  color-scheme: light;

  /* Surface 层级（纯白主画布 + 极浅灰侧栏） */
  --bg-canvas: #FFFFFF;
  --bg-sidebar: #F8F8F9;
  --bg-surface: #FFFFFF;
  --bg-surface-elevated: #FFFFFF;
  --bg-surface-hover: rgba(9, 9, 11, 0.035);
  --bg-surface-active: rgba(9, 9, 11, 0.065);
  --bg-surface-subtle: #F4F4F6;
  --bg-overlay: rgba(9, 9, 11, 0.30);

  /* Border 边框层级 */
  --border-subtle: rgba(9, 9, 11, 0.06);
  --border-default: rgba(9, 9, 11, 0.10);
  --border-strong: rgba(9, 9, 11, 0.18);

  /* Typography 文字层级 */
  --text-primary: #111113;                /* (~18.8:1) */
  --text-secondary: #52525B;              /* (~7.5:1) */
  --text-muted: #6E6E77;                  /* (~5.0:1) */
  --text-disabled: #A1A1AA;

  /* Brand Accent（深松柏青） */
  --accent: #247A5B;
  --accent-hover: #1D664B;
  --accent-text: #1E6B4F;                 /* (~6.3:1) */
  --accent-soft: rgba(36, 122, 91, 0.08);
  --accent-border: rgba(36, 122, 91, 0.24);

  /* Primary Button */
  --btn-primary-bg: #18181B;
  --btn-primary-hover: #27272A;
  --btn-primary-text: #FFFFFF;

  /* Semantic Status */
  --status-ok: #238A5C;
  --status-ok-bg: rgba(35, 138, 92, 0.08);
  --status-ok-text: #1B704A;
  --status-ok-border: rgba(35, 138, 92, 0.20);

  --status-warn: #B87514;
  --status-warn-bg: rgba(184, 117, 20, 0.08);
  --status-warn-text: #945D0E;
  --status-warn-border: rgba(184, 117, 20, 0.22);

  --status-info: #256EA8;
  --status-info-bg: rgba(37, 110, 168, 0.08);
  --status-info-text: #1D5A8A;
  --status-info-border: rgba(37, 110, 168, 0.20);

  --status-danger: #C83A3A;
  --status-danger-hover: #AD2E2E;
  --status-danger-text: #B02E2E;
  --status-danger-bg: rgba(200, 58, 58, 0.08);
  --status-danger-border: rgba(200, 58, 58, 0.22);

  --status-muted: #71717A;
  --status-muted-bg: rgba(9, 9, 11, 0.045);
  --status-muted-text: #52525B;
  --status-muted-border: rgba(9, 9, 11, 0.09);

  /* Elevation 阴影（仅浮层） */
  --ce-shadow-float: 0 4px 16px rgba(9, 9, 11, 0.08), 0 1px 2px rgba(9, 9, 11, 0.04);
  --ce-shadow-panel: 0 12px 32px rgba(9, 9, 11, 0.12), 0 2px 6px rgba(9, 9, 11, 0.04);
}
```

### 2.2 排版阶梯与数字规范

| 层级 | 字号 / 行高 | 字重 | 字距 | 适用位置 |
|---|---|---|---|---|
| **Metric** | `26px / 32px` | `600` | `-0.025em` | 概览页核心计数（强制 `tabular-nums`） |
| **View Title** | `15px / 20px` | `600` | `-0.015em` | 顶栏 `ViewHeader` 主标题、Modal/Drawer 标题 |
| **Section Title** | `13px / 18px` | `600` | `-0.005em` | 分区小标题（概览双栏标题、设置分组标题、抽屉小节） |
| **Body / Row Primary** | `13.5px / 20px` | `500` / `400` | `0` | 列表主名称、正文、输入框文本 |
| **Secondary / Label** | `12.5px / 18px` | `500` / `400` | `0` | 表单标签、次要说明、下拉菜单项 |
| **Meta / Caption** | `12px / 16px` | `400` | `0` | 辅助元数据、时间戳、字段计数、海报副行 |
| **Mono Technical** | `12px / 16px` | `400` | `0` | URL、目录路径、ServerId、文件体积、时长（`font-mono tabular-nums`） |

### 2.3 间距、圆角、边框与滚动条规范

- **间距节奏**：基准 `4px` 网格。页面主容器水平内边距 `px-6`（窄屏 `px-4`）；列表行高统一 `52px–56px`（紧凑子行 `42px–44px`）；区块间距 `space-y-8`（留足呼吸空间）。
- **圆角克制**：控件（Button / Input / Select / NavItem / MenuItem）统一 `rounded-md`（`6px`）；海报封面与容器 `rounded-lg`（`8px`）；浮层面板（Modal / DropdownMenu）`rounded-[10px]`；**禁止**大面积 `rounded-2xl` 玩具圆角。
- **阴影铁律**：主画布内的所有列表、指标带、海报、按钮、输入框**一律 `shadow-none`**；仅 `DropdownMenu`、`Toast` 使用 `shadow-float`，`Modal`、`Drawer` 使用 `shadow-panel`。
- **自定义极细滚动条（`globals.css`）**：
  - 宽度收窄至 `6px`（`width: 6px; height: 6px`），轨道全透明，滑块默认 `var(--border-default)`，悬停加深至 `var(--border-strong)`，仅在存在 `overflow-y-auto` 的局部容器内隐约显现。
  - 同时移除旧版 `.login-dot-grid` 背景点阵与 `globals.css` 中的 `min-height: 100%`，改为 `html, body, #root { height: 100%; overflow: hidden; }`。

### 2.4 动效与图标规范

- **动效**：抽屉滑入 `180ms var(--ce-ease-out)`、弹窗与下拉菜单淡入微移（`translateY(4px) → 0`, `140ms var(--ce-ease-out)`）、悬停色过渡 `120ms ease`；保留 `@media (prefers-reduced-motion: reduce)` 降级。
- **图标**：全站 100% 使用 `lucide-react`，统一 **`strokeWidth={1.65}`**，主导航与工具按钮 `16px`（`h-4 w-4`），行内微型图标 `14px`（`h-3.5 w-3.5`）。**严禁任何 Emoji**。

---

## 3. 全局工作台框架（AppShell / Sidebar / ViewHeader）

### 3.1 一屏锁死 DOM Flex 骨架

```text
<div class="flex h-screen w-screen overflow-hidden bg-canvas text-ink-primary">
  ├── <Sidebar />                        ← 桌面 md+: w-[212px] shrink-0 h-full flex flex-col border-r border-border-subtle bg-sidebar
  │   ├── Brand Header (h-[52px] shrink-0)
  │   ├── Nav List     (flex-1 min-h-0 overflow-y-auto)
  │   └── Account Row  (h-[52px] shrink-0 border-t border-border-subtle)
  │
  └── <div class="flex min-w-0 flex-1 flex-col overflow-hidden">   ← 右侧主列（不滚动！）
      └── <Outlet />                     ← 每个 Page 根节点均为: class="flex h-full min-h-0 flex-col overflow-hidden"
          ├── <ViewHeader />             ← h-[52px] shrink-0 border-b border-border-subtle（永不滚动）
          ├── [可选 Sub-Toolbar / FilterBar] ← shrink-0 border-b border-border-subtle（永不滚动）
          ├── [核心工作区]                ← flex-1 min-h-0 overflow-y-auto（或 Master-Detail 双独立滚动区）
          └── [可选 PaginationFooter]    ← h-[44px] shrink-0 border-t border-border-subtle（永不滚动）
</div>
```

> **实现要点**：`AppShell` 通过轻量 `WorkbenchContext` 向子路由暴露 `{ openMobileNav }`，使每个页面的 `<ViewHeader />` 在 `< md` 断点自动在最左侧渲染菜单呼出按钮，无需顶层重复渲染全局 `Topbar`，彻底消除双重标题。

### 3.2 左侧导航栏（`Sidebar` — `212px`）

```text
┌───────────────────────────┐
│ [▶] CloudEmby          ●  │  ← h-[52px]，仅品牌标 + 名称 + 6px 静默健康点（无 v0.1.0 框）
├───────────────────────────┤
│                           │
│  [⌂] 概览                 │  ← 32px 行高，无“核心运维”废话分组标题
│  [▤] 网盘                 │
│  [⊞] 媒体库               │
│  [🎞] 片库                 │
│  ───────────────────────  │  ← 1px border-subtle 极细分隔线
│  [👥] 成员                 │
│  [⚙] 设置                 │
│                           │
│                           │  ← 充沛垂直留白
│                           │
├───────────────────────────┤
│ (A) admin            [☀]  │  ← h-[52px]，左侧点击向上弹精简菜单，右侧主题切换
└───────────────────────────┘
```

#### 精确规范
- **顶部品牌栏（`h-[52px] px-4 flex items-center justify-between shrink-0`）**：
  - 左：`BrandMark`（`h-5 w-5`）+ `CloudEmby`（`text-[14px] font-semibold tracking-[-0.02em]`），点击返回 `/`。
  - 右：极简健康状态点（读取既有 `GET /health` 30s 轮询）：
    - 正常：`6px` `bg-status-ok` 静态圆点（无文字、无外框，Tooltip：`运行正常 · v{version}`）。
    - 异常：`6px` `bg-status-danger` 圆点 + 紧凑 `离线` 红字（Tooltip：`无法连接服务端`）。
- **导航项（6 项，零分组标题，完全净化术语）**：
  1. `概览`（`/`，`LayoutGrid`）
  2. `网盘`（`/drives`，`HardDrive`）
  3. `媒体库`（`/libraries`，`FolderClosed`）
  4. `片库`（`/media`，`Film`）
  - *`my-2.5 mx-2 h-px bg-border-subtle`*
  5. `成员`（`/users`，`Users`）
  6. `设置`（`/settings`，`Settings`）
  - **激活态**：`bg-surface-active text-ink-primary font-medium`，仅图标着色为 `text-accent-text`（**彻底废除旧版整行绿底与左侧绿条**）。
  - **默认态**：`text-ink-secondary hover:bg-surface-hover hover:text-ink-primary`，图标 `text-ink-muted`。
- **底部账号与主题区（`h-[52px] px-3 border-t border-border-subtle flex items-center justify-between gap-1 shrink-0`）**：
  - 废除旧版大块「Emby 直连入口 `/emby`」卡片。
  - 左侧账号触发器（`flex-1 min-w-0 h-8 px-1.5 rounded-md hover:bg-surface-hover flex items-center gap-2`）：`22px` 中性圆头像（首字母）+ 截断用户名（`12.5px font-medium text-ink-secondary`）。点击向上弹出 `DropdownMenu`（`side="top" align="start"`）：
    - Header（不可点击）：`{username}` · `管理员`
    - `复制播放器地址`（复制 `${window.location.origin}/emby` 并 Toast 提示 `已复制播放器地址`）
    - `修改密码`（跳转 `/users`）
    - 分隔线
    - `退出登录`（`danger: true`，执行 `logout()` 并跳转 `/login`）
  - 右侧：`ThemeToggle`（`28px × 28px` 无边框 `ghost` 图标按钮）。
- **响应式（`< md`，即 `< 768px`）**：
  - 桌面侧栏隐藏（`hidden md:flex`），呼出时以固定 `w-[236px]` 左侧滑出抽屉呈现，遮罩 `bg-overlay`，复用 `useDialogA11y` 焦点陷阱与 `Esc` 关闭，点击任意导航项自动收起。

### 3.3 统一视图顶栏（`ViewHeader` — `52px`）

```text
┌────────────────────────────────────────────────────────────────────────────┐
│ [≡(仅<md)]  片库  128                         [ ⊞ | ☰ ]  [ + 主操作按钮 ] │
└────────────────────────────────────────────────────────────────────────────┘
  ← 左区：视图标题 + 可选计数 / 视图级 Tab →        ← 右区：最多 1 个 Primary CTA →
```

- **结构**：`h-[52px] shrink-0 border-b border-border-subtle bg-canvas px-4 md:px-6 flex items-center justify-between gap-3`。
- **左区**：
  - `< md` 汉堡菜单按钮（`Menu` 图标，`h-7 w-7`）。
  - `<h1>` 页面标题（`15px font-semibold text-ink-primary`）。
  - 可选 `count`（`12px font-mono text-ink-muted tabular-nums`），紧贴标题右侧。
  - 可选 `tabs`（`ViewTabs`，如「成员 / 已登录设备」、「常规 / 元数据刮削 / 高级」），以 `ml-4 pl-4 border-l border-border-subtle` 与标题优雅隔开，与顶栏底边对齐。
- **右区**：放置当前视图的次要轻量切换器（如视图模式图标）及**全屏唯一的 Primary CTA**；不需要主操作的视图（如概览已有网盘时）保持极简或仅放 1 个 `RefreshCw` 静默图标按钮。

---

## 4. 基础 UI 组件规范（`web/src/components/ui/`）

### 4.1 按钮层级（`Button.tsx`）

| 变体 | 视觉定义 | 使用铁律 |
|---|---|---|
| `primary` | `bg-btn-primary text-btn-primary-text hover:bg-btn-primary-hover`（**无阴影**） | **全屏最多 1 个**（弹窗/抽屉内底部提交按钮独立计数，同样最多 1 个）。 |
| `secondary` | `bg-transparent border border-border-default text-ink-primary hover:bg-surface-hover hover:border-border-strong` | 抽屉/弹窗取消、媒体库次高频「添加目录」、连通性测试。 |
| `ghost` | `bg-transparent border-transparent text-ink-secondary hover:bg-surface-hover hover:text-ink-primary` | 行内单图标、刷新、放弃修改、`...` 菜单触发器。 |
| `danger` | `bg-status-danger-bg text-status-danger-text border border-status-danger-border hover:bg-status-danger-hover hover:text-white hover:border-transparent` | 仅用于 `ConfirmDialog` 不可逆删除确认按钮；普通列表禁止直接平铺红色按钮。 |

- **统一尺寸**：`xs`（`h-[26px] px-2 text-[12px]`）、`sm`（`h-[30px] px-2.5 text-[12.5px]`）、`md`（`h-[34px] px-3.5 text-[13px]`）、`icon-sm`（`h-[28px] w-[28px]`）、`icon`（`h-[32px] w-[32px]`）。

### 4.2 新增核心组件：`DropdownMenu.tsx`

用于承接所有「`...` 更多操作」与「`添加网盘` 平台选择」，是全站降噪的支柱组件：

- **渲染与防裁切**：通过 `createPortal(..., document.body)` 挂载至 `body`，打开时依据 `triggerRef.getBoundingClientRect()` 计算绝对坐标，自动处理边界碰撞（若下方空间 `< menuHeight + 12px` 自动向上翻转 `side="top"`），**杜绝在 `overflow-y-auto` 容器内被裁切**。
- **结构与样式**：
  - 面板：`min-w-[164px] max-w-[240px] rounded-[10px] border border-border-default bg-surface-elevated p-1 shadow-float animate-menu-in`。
  - 菜单项：`flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-[12.5px] text-ink-primary hover:bg-surface-hover`；支持可选副说明（`11px text-ink-muted`，用于平台选择菜单）；`danger` 项着色 `text-status-danger-text hover:bg-status-danger-bg`；`disabled` 项 `opacity-45 pointer-events-none`。
  - 分隔线：`my-1 h-px bg-border-subtle`。
- **交互与无障碍**：
  - `role="menu"`、`role="menuitem"`、`aria-haspopup="menu"`、`aria-expanded`。
  - 键盘支持：`ArrowDown` / `ArrowUp` 循环移动高亮（自动跳过分隔线与禁用项）、`Home` / `End`、`Enter` / `Space` 触发并关闭、`Escape` 或外部点击关闭并还原焦点至触发器。
  - 点击触发器时自动调用 `e.stopPropagation()`，避免误触发所在列表行的「打开详情抽屉」点击事件。

### 4.3 扁平列表（新增 `List.tsx`）与精简表格（`Table.tsx`）

- **扁平列表取代卡片堆叠**：
  - `ListContainer`：无外框、无底色、无阴影，直接置于画布中，子项由 `divide-y divide-border-subtle` 分隔。
  - `ListRow`：标准高度 `52px–56px`，水平内边距 `px-2 -mx-2 rounded-lg`（或全宽 `px-6`）+ `transition-colors hover:bg-surface-hover`。可点击行（进入 Drawer）使用 `cursor-pointer`，交互子元素（如 `...` 按钮）阻止冒泡。
- **`Table.tsx` 降噪**：表头去掉灰底色块（`bg-transparent border-b border-border-subtle`），字号 `11.5px text-ink-muted font-medium`，仅在确需多列对齐时使用（如概览/抽屉内极简记录表）。

### 4.4 抽屉（`Drawer.tsx`）与弹窗（`Modal.tsx`）

- **`Drawer`（右侧滑出面板）**：
  - 适用：网盘详情与编辑（`width="form"` `440px`）、片库条目详情（`width="detail"` `560px`）。
  - 样式：`bg-surface-elevated border-l border-border-default shadow-panel`；头部 `h-[56px] border-b border-border-subtle px-5`；主体 `flex-1 min-h-0 overflow-y-auto px-5 py-5`；底部 `border-t border-border-subtle px-5 py-3.5`（无灰底块，保持通透）。
- **`Modal`（居中聚焦弹窗）**：
  - 适用：115/百度扫码授权（`md` `480px`，视线居中利于手机扫码）、新建/编辑媒体库（`sm` `400px`）、挂载目录策略（`sm` `400px`）、远端目录选择器（`lg` `620px`）、TMDB 搜索纠偏（`lg` `620px`）、新建成员/修改密码/删除确认（`sm` `400px`）。
  - 样式：`rounded-[10px] border border-border-default bg-surface-elevated shadow-panel max-h-[86vh]`。

### 4.5 视图级标签（新增 `ViewTabs.tsx`）与分段切换（`SegmentedControl.tsx`）

- **`ViewTabs`（置于 `ViewHeader` 内）**：
  - `flex h-[52px] items-center gap-5`，每个 Tab 撑满 `h-full` 居中对齐，文字 `13px`。
  - 激活态：`text-ink-primary font-medium` + 底部 `2px` 水平线 `bg-ink-primary`（单色克制，绝不染绿）。
  - 非激活态：`text-ink-muted hover:text-ink-secondary`。
  - 支持可选 `count`（`11.5px text-ink-muted tabular-nums ml-1.5`）及校验错误 `hasError`（`5px` 红点）。
- **`SegmentedControl`**：
  - 用于表单内二选一（如认证方式、扫描模式）与片库筛选/视图切换。
  - 容器 `bg-surface-subtle p-0.5 rounded-md border border-border-subtle`；激活项深色下 `bg-surface-elevated text-ink-primary`，浅色下 `bg-canvas text-ink-primary border border-border-subtle`（**移除旧版 `shadow-sm` 与 `ring-1`**）。

### 4.6 状态指示（新增 `StatusDot.tsx`）与克制标签（`Badge.tsx`）

- **首选 `StatusDot` + 文本**：`6px × 6px`（`h-1.5 w-1.5 rounded-full`）纯色圆点搭配 `12.5px` 文字表达状态（在线/停用/同步中/失败/需重新授权），彻底替换旧版花哨彩色大胶囊。
- **降级后的 `Badge`**：
  - 仅用于极少数真正需要微型标签的场景（如片库海报角落 `2 版本`、详情内规格短签 `4K`、`HEVC`、`默认`、扫码弹窗倒计时状态）。
  - 默认中性态：`bg-status-muted-bg text-ink-secondary border-transparent rounded px-1.5 py-0.5 text-[11px] leading-[14px]`（去掉外描边，视觉重量减半）。
  - 语义态（`ok`/`warn`/`danger`）：仅保留用于真实异常提示（如「识别失败」「授权已过期」），**禁止**给网盘厂商类型（OpenList / 115 / 百度）或媒体类型（电影 / 剧集）贴彩色胶囊。

### 4.7 表单控件、空状态与提示反馈

- **`Input` / `Select`**：统一高度 `h-[34px]`（筛选栏紧凑尺寸 `h-[30px]`），底色 `bg-surface-subtle`，边框 `border-border-default`，聚焦边框 `border-border-strong` + `:focus-visible` 焦点环。精简 `hint`，每条说明严格不超过 1 行。
- **`Switch`**：`h-[18px] w-[32px]`（更精致），开启态 `bg-accent`，关闭态 `bg-border-strong`，滑块 `14px` 纯白无重阴影。
- **`Slider`**：延续 `ce-slider`，将滑块改为 `14px`，移除多余技术副标（如 `令牌桶 + 指数退避`）。
- **`EmptyState`**：**移除旧版虚线边框与灰底框**，改为直接悬浮在空白画布中央：24px `text-ink-disabled` 图标 + `13.5px font-medium text-ink-primary` 短标题 + 1 句简洁说明 + 可选 1 个动作按钮。
- **`Toast`**：`bg-surface-elevated border border-border-default shadow-float rounded-lg`，**取消整圈彩色边框**，仅靠左侧 `15px` 语义图标传达成功/警告/失败。

### 4.8 旧组件重构与清理清单

| 组件 | 处置策略 | 说明 |
|---|---|---|
| `Card.tsx` | **弃用并移除** | 全站 7 个视图均不再使用卡片包裹内容，改用 `1px` 分割线与留白布局。 |
| `Topbar.tsx`、`PageHeader.tsx` | **合并替换** | 由 `ViewHeader.tsx` + `Sidebar` 底部账号区完全替代。 |
| `HealthIndicator.tsx` | **极简内嵌** | 改为 `Sidebar` 品牌行右侧 `6px` 静默状态点（复用 `/health` 查询）。 |
| `DriveCard.tsx`、`Drive115AddCard.tsx` | **删除替换** | 替换为扁平 `DriveRow.tsx` + 顶栏「添加网盘」下拉菜单。 |
| `LibraryCard.tsx` | **删除替换** | 替换为 Master-Detail 双栏组件（`LibraryListPane` + `LibraryDetailPane`）。 |
| `QuickConnectCard.tsx` | **删除替换** | 替换为概览页单行极简连接条（`PlayerConnectBar.tsx`）。 |
| `KpiGrid.tsx` | **重构** | 改为无卡片、无图标的 4 列细线指标带（`MetricStrip.tsx`）。 |
| `MediaSourceCard.tsx` | **重构** | 改为抽屉内扁平细线源列表项（`MediaSourceRow.tsx`）。 |

---

## 5. 全 7 个视图逐页详细设计

> 以下所有视图均严格保证 **100% 后端真实接口覆盖**，且无任何虚构字段。

---

### 视图 1：登录页（`LoginPage` — `/console/login`）

#### 1.1 布局与线框（锁死一屏，无卡片、无点阵背景、无营销废话）

```text
┌─────────────────────────────────────────────────────────────────────────┐
│                                                                    [☀]  │
│                                                                         │
│                                                                         │
│                             [▶]                                         │
│                          CloudEmby                                      │
│                         登录管理控制台                                   │
│                                                                         │
│                   用户名                                                │
│                   ┌──────────────────────────────────┐                  │
│                   │ admin                            │                  │
│                   └──────────────────────────────────┘                  │
│                                                                         │
│                   密码                                                  │
│                   ┌──────────────────────────────────┐                  │
│                   │ ••••••••••••                  👁 │                  │
│                   └──────────────────────────────────┘                  │
│                                                                         │
│                   ┌──────────────────────────────────┐                  │
│                   │              登 录               │  ← 唯一 Primary  │
│                   └──────────────────────────────────┘                  │
│                                                                         │
│                                                                         │
└─────────────────────────────────────────────────────────────────────────┘
```

#### 1.2 设计规范与接口映射
- **视口容器**：`h-screen w-screen overflow-hidden flex items-center justify-center bg-canvas relative`，留白面积 > 75%。
- **表单列**：`w-full max-w-[320px] px-4`，无边框、无卡片阴影，直接居中排布。
  - 顶部居中：`BrandMark`（`h-8 w-8`）+ `server_name`（来自 `GET /api/admin/auth/info`，`18px font-semibold`）+ 单行副题 `登录控制台`（`12.5px text-ink-muted`）。**删除**版本号胶囊、「私人影音云盘网关」标语以及底部 `/emby` 说明文字。
  - 表单项：`用户名`（`autoFocus`）、`密码`（支持显隐切换）、全宽 `Button variant="primary"` `登录`（提交中 `验证中…`）。
  - 错误提示：仅在提交失败时于按钮上方展示紧凑红色提示行（`AlertCircle` + `errorMessage`，无大色块）。
- **右上角**：固定 `ThemeToggle`（`fixed top-5 right-5`，无边框无阴影）。
- **后端能力核对（首启初始化边界说明）**：
  - 当前后端 `src/cloudemby/admin/router.py` 仅提供 `GET /api/admin/auth/info`（返回 `server_id`、`server_name`、`version`）与 `POST /api/admin/auth/login`，尚未提供 Web 首启初始化管理员接口（初始管理员由服务端启动引导创建）。
  - 因此本页严格对接上述 2 个真实接口，**不虚构初始化字段**；若后续后端扩展 `needs_setup` 标志与 `/api/admin/auth/setup` 端点，可直接复用同一居中 `320px` 骨架条件切换为「创建管理员账号（用户名 + 密码 + 确认密码）」。

---

### 视图 2：概览页（`DashboardPage` — `/console/`）

#### 2.1 布局与线框（去营销横幅、去卡片堆叠、克制实用）

```text
┌─────────────────────────────────────────────────────────────────────────┐
│ 概览                                                [↻] [ + 添加网盘* ] │  ← 52px ViewHeader
├─────────────────────────────────────────────────────────────────────────┤
│                                                                         │
│   影片与剧集          视频文件            已连接网盘           成员       │  ← 4 列 1px 细线指标带
│   128                 142                3 / 3               4          │    (无卡片、无图标框)
│   电影 96 · 剧集 32    2 个媒体库 · 18 字幕 OpenList · 115 · 百度 播放就绪  │
│  ─────────────────────────────────────────────────────────────────────  │
│                                                                         │
│   [🔗] 播放器地址   https://media.example.com/emby   [复制地址] [复制ID] │  ← 单行 44px 极简连接行
│                                                                         │
│   网盘状态                       管理     近期同步            查看媒体库  │
│  ────────────────────────────────────   ──────────────────────────────  │
│   ● 家庭 OpenList  OpenList   2 个目录    ● 电影 /Movies    +12  2分钟前 │
│   ● 115 主盘       115        1 个目录    ● 剧集 /TVShows   无变更 1小时前│
│   ● 百度归档盘     百度网盘    0 个目录    ● 4K 精选 /4K     同步中 刚刚  │
│                                                                         │
│   * 「+ 添加网盘」Primary CTA 仅在 drives_total === 0 时显示以引导首配    │
└─────────────────────────────────────────────────────────────────────────┘
```

#### 2.2 字段预算与接口映射（`GET /api/admin/dashboard`）
- **实时轮询**：沿用存在 `pending`/`running` 扫描任务时 `1.5s` 轮询，空闲态 `30s` 轮询。
- **ViewHeader**：左 `概览`；右静默 `RefreshCw` 刷新按钮；仅当 `counts.drives_total === 0` 时展示全屏唯一 Primary CTA `添加网盘`（点击跳转 `/drives`）。
- **主内容区**：`flex-1 min-h-0 overflow-y-auto`，内部 `max-w-[1040px] mx-auto px-6 py-7 space-y-8`。
- **区块 1 — 细线指标带（`MetricStrip`）**：
  - `grid grid-cols-2 lg:grid-cols-4 border-y border-border-subtle divide-y lg:divide-y-0 lg:divide-x divide-border-subtle`。
  - 每项仅 3 行（标签 `12px text-ink-muted` / 数值 `26px font-semibold tabular-nums` / 1 行自然摘要 `12px text-ink-muted`）：
    1. **影片与剧集**：`counts.media_items` ｜ `电影 {movies} · 剧集 {series}`（`episodes > 0` 时 Tooltip 补充共 `{episodes}` 集）
    2. **视频文件**：`counts.media_files` ｜ `{libraries} 个媒体库 · {subtitles} 条字幕`
    3. **已连接网盘**：`{drives_enabled} / {drives_total}` ｜ 启用类型简名（如 `OpenList · 115 · 百度`）或 `未添加`
    4. **成员**：`counts.users_total` ｜ 若 `cache.hit_rate !== null && cache.hits + cache.misses > 0` 显示 `直链命中 {(hit_rate*100).toFixed(0)}%`，否则显示 `服务运行中`（彻底消除「302 直链缓存 · UA 隔离 · 尚无请求」开发腔）
- **区块 2 — 极简播放器连接行（`PlayerConnectBar`）**：
  - 单行 `flex flex-wrap items-center justify-between gap-3 rounded-lg bg-surface-subtle/70 px-4 py-2.5`（无左绿条、无营销文案、无双输入框）。
  - 左：`Tv` 图标 + `播放器地址` + `font-mono text-[13px] text-ink-primary select-all` 展示 `${origin}/emby`。
  - 右：`CopyButton`（`label="复制地址"`，`variant="secondary" size="sm"`）+ 静默 `CopyButton`（`label="服务器 ID"`，`variant="ghost" size="sm"`，复制 `data.server_id`）。
- **区块 3 — 双栏细线列表（`grid grid-cols-1 lg:grid-cols-12 gap-8`）**：
  - **左栏（5 列）`网盘状态`**：展示前 6 个网盘（`divide-y divide-border-subtle`），每行 `44px`，严格 3 要素：`StatusDot` + `drive.name` & 平台简名（异常时改显示 `需重新授权`/`即将过期`） + 右侧 `{mount_count} 个目录`。点击行跳转 `/drives?id={drive.id}` 直接滑出详情抽屉。
  - **右栏（7 列）`近期同步`**：展示前 6 条 `recent_scans`，每行 `44px`，严格 3 要素：`StatusDot` + `{library_name}` & `{mount_path}` + 同步结果（`同步中` / `+{added_files} 新增` / `~{updated_files} 更新` / `无变更` / `失败`，悬停 Tooltip 完整展示目录数、跳过数、耗时与 `error_message`） + 相对时间。点击行跳转 `/libraries`。

---

### 视图 3：网盘页（`DrivesPage` — `/console/drives`）

#### 3.1 布局与线框（单一 Primary CTA + 扁平 1px 列表 + 右侧详情/编辑抽屉）

```text
┌─────────────────────────────────────────────────────────────────────────┐
│ 网盘  4                                                [ + 添加网盘 ▾ ] │  ← 唯一 Primary CTA
├─────────────────────────────────────────────────────────────────────────┤
│                                                                         │
│   [▤] 家庭 OpenList   OpenList           ● 已启用        2 个目录   [⋯] │
│  ─────────────────────────────────────────────────────────────────────  │
│   [☁] 我的 115 主盘   115 网盘            ● 已启用        1 个目录   [⋯] │
│  ─────────────────────────────────────────────────────────────────────  │
│   [☁] 百度归档盘      百度网盘            ● 需重新授权    0 个目录   [⋯] │
│  ─────────────────────────────────────────────────────────────────────  │
│   [▤] 内置演示网盘    演示源              ● 已启用        2 个目录   [⋯] │
│                                                                         │
│                          （点击任意行 → 右侧滑出详情与配置抽屉）          │
└─────────────────────────────────────────────────────────────────────────┘

[ + 添加网盘 ▾ ] 下拉菜单：                    行尾 [⋯] 下拉菜单：
┌──────────────────────────┐                  ┌────────────────────┐
│ [▤] OpenList / AList     │                  │ [⚡] 测试连接       │
│     自建聚合网盘服务       │                  │ [⊞] 重新扫码授权*   │
│ [☁] 115 网盘             │                  │ [⏻] 停用 / 启用*    │
│     手机扫码授权接入       │                  │ [⚙] 编辑配置*       │
│ [☁] 百度网盘             │                  ├────────────────────┤
│     扫码或令牌接入         │                  │ [🗑] 删除网盘*      │
└──────────────────────────┘                  └────────────────────┘
                                              * Mock 网盘仅显示「测试连接」
```

#### 3.2 字段预算与交互流程
- **列表项字段预算（严格 3 列）**：
  1. 名称与来源：`32px` 中性圆角图标底（`Cloud` / `HardDrive`）+ `drive.name` + 平台简名（`OpenList` / `115 网盘` / `百度网盘` / `演示源`，纯灰字无彩色胶囊）。
  2. 状态：`StatusDot` + 单一状态文本（`已启用` / `已停用` / `即将过期` / `需重新授权`）；执行完行内「测试连接」后，当前会话临时替换为 `正常 · {latency_ms}ms`（绿点）或 `连接失败`（红点，Tooltip 显示 `message`）。
  3. 关键统计：`{drive.mount_count} 个目录`（`tabular-nums`）。
  - **以下字段从主列表移除，全部收纳至右侧抽屉**：`base_url`、`public_base_url`、`auth_mode`、`credential_mask`、`app_id_mask`、`username_hint`、`token_expires_at`、`rate_limit_qps`、`stream_mode`。
- **行点击 → 右侧滑出抽屉（`DriveFormDrawer`，`440px`）**：
  - 统一承担「查看网盘详情 + 编辑配置 + 新建 OpenList」：
    - **OpenList（新建 / 编辑）**：名称、服务地址（`base_url`）、公网访问地址（可选，`public_base_url`）、认证方式（`SegmentedControl`：`令牌` / `账号密码`）、凭据输入框（已保存时 placeholder 显示脱敏掩码）、启用开关；**默认折叠「高级选项」**：请求频率限制（`Slider` `0.5–10.0 QPS`）。
    - **115 网盘（编辑）**：只读连接摘要条（平台 `115 网盘`、已绑定 `AppID` 脱敏掩码、授权有效期剩余天数 + 快捷按钮 `重新扫码续期`）、名称、启用开关；**默认折叠「高级选项」**：请求频率限制（`0.5–3.0 QPS`）。
    - **百度网盘（编辑）**：只读连接摘要条（平台 `百度网盘`、关联账号 / `AppKey` 脱敏掩码、授权有效期 + `重新扫码续期`）、名称、播放方式（`SegmentedControl`：`服务端中转（推荐）` / `网盘直连`）、启用开关；**默认折叠「高级选项」**：请求频率限制（`0.5–5.0 QPS`）+ 可选更新凭据（`Access Token`、`Refresh Token`、`AppKey`、`SecretKey`）。
    - **Mock 演示盘（只读详情）**：简要说明内置演示源用途 + `挂载目录数` + 跳转链接 `在设置中配置自定义演示流 →`（`/settings?tab=advanced`），底部仅展示 `测试连接` 与 `关闭`。
  - 抽屉底部：左侧 `测试连接`（`secondary`，内联显示成功耗时或失败原因），右侧 `取消`（`ghost`）+ `保存`（`primary`）。关闭抽屉时立刻清空内存中的明文凭据。
- **115 / 百度扫码弹窗（`Drive115AuthModal` / `DriveBaiduAuthModal`）**：
  - 保留居中 `Modal (480px)` 与 **深色模式强制纯白 `bg-white p-4` 二维码静音区**（保证暗室一秒扫码）。
  - 100% 保留：双步向导、实时轮询与动态 `poll_interval_ms` 退避、倒计时、关闭/切换时自动 `DELETE` 取消未完成会话、百度 `user_code` 复制与 `verification_url` 外链、百度「扫码授权 / 手动令牌」双模式。
  - 文案净化：标题改为 `连接 115 网盘` / `重新授权 115 网盘`、`连接百度网盘` / `重新授权百度网盘`；将 `扫描限流阈值` 折叠进 `高级选项`（默认推荐值 `1.0 QPS` / `2.0 QPS`），首屏步骤一更清爽。
- **后端 API 覆盖**：`drives.list / create / update / delete / test / testById / start115Auth / poll115AuthStatus / cancel115Auth / startBaiduAuth / pollBaiduAuthStatus / cancelBaiduAuth`（100%）。

---

### 视图 4：媒体库页（`LibrariesPage` — `/console/libraries`）

#### 4.1 布局与线框（一屏 Master-Detail 双栏工作台）

```text
┌────────────────────────────────────────────────────────────────────────────┐
│ 媒体库  3                                                  [ + 新建媒体库 ] │  ← 52px ViewHeader
├───────────────────────┬────────────────────────────────────────────────────┤
│                       │ 电影   电影 · 96 项 · 108 个视频                    │  ← 56px 库子头栏
│ ┌───────────────────┐ │                         [+ 添加目录] [↻ 扫描] [⋯]  │
│ │ [🎬] 电影         │ ├────────────────────────────────────────────────────┤
│ │      96 项 · 2 目录│ │ (仅刮削时显现) 正在识别元数据 · 14/96 · 15%   ━━━  │  ← 36px 实时进度细条
│ └───────────────────┘ ├────────────────────────────────────────────────────┤
│   [📺] 剧集           │                                                    │
│        32 项 · 1 目录 │  [📁] /Movies/4K                                   │  ← 仅右侧目录列表
│                       │       家庭 OpenList · 增量 · 每 1 小时              │     局部滚动
│   [🎬] 纪录片         │                         ● 2 分钟前 (+3)   [↻] [⋯]  │
│        18 项 · 1 目录 │  ────────────────────────────────────────────────  │
│                       │  [📁] /网盘影视/电影                                │
│                       │       我的 115 主盘 · 增量 · 仅手动                 │
│   ← 248px 固定左栏 →  │                         ● 同步中 · 4 目录 [↻] [⋯]  │
│   (独立局部滚动)       │                                                    │
└───────────────────────┴────────────────────────────────────────────────────┘

右侧子头栏 [⋯] 菜单：                          目录行 [⋯] 菜单：
┌────────────────────┐                        ┌────────────────────┐
│ [↻] 全量扫描此库    │                        │ [↻] 增量/默认扫描   │
│ [✦] 识别元数据      │                        │ [↻] 全量扫描       │
│ [✦] 强制重新识别    │                        │ [⚙] 扫描策略       │
├────────────────────┤                        ├────────────────────┤
│ [✎] 编辑媒体库      │                        │ [⛓] 移除目录       │
│ [🗑] 删除媒体库     │                        └────────────────────┘
└────────────────────┘
```

#### 4.2 桌面与窄屏适配策略
- **桌面（`md+`）**：左右 Master-Detail 双栏（`flex flex-1 min-h-0 overflow-hidden`）：
  - 左栏 `w-[248px] shrink-0 border-r border-border-subtle overflow-y-auto p-2 space-y-0.5`。选中项高亮 `bg-surface-active text-ink-primary`；默认选中第 1 个媒体库（支持 URL `?id=` 或自动回退至首项）。若某媒体库有进行中的扫描或刮削任务，行尾显示 `6px` 脉动 `accent` 圆点。
  - 右栏 `flex-1 min-w-0 flex flex-col overflow-hidden`，顶部固定 `56px` 库子头栏，下方目录列表区 `flex-1 min-h-0 overflow-y-auto px-6`。
- **窄屏（`< md`）**：左栏自动切换为 `ViewHeader` 下方的横向滚动标签条（`h-[42px] shrink-0 border-b border-border-subtle px-4 flex items-center gap-1.5 overflow-x-auto`），下方仍为单屏局部滚动目录列表，严格遵守 `h-screen overflow-hidden`。

#### 4.3 交互细节与功能完整映射
- **右侧库子头栏**：
  - 仅保留 2 个高频次级操作 + 1 个 `...` 菜单（彻底告别 5 按钮并排）：
    - `添加目录`（`secondary sm`，打开 `RemoteDirectoryPickerModal`）
    - `扫描`（`ghost sm`，调用 `triggerLibraryScan(library.id)`；进行中显示旋转动画）
    - `...` 菜单：`全量扫描此库`（`{ scan_mode: 'full' }`）、`识别元数据`（`triggerScrape(library.id)`）、`强制重新识别`（`triggerScrape(library.id, { force: true })`）、分隔线、`编辑媒体库`（打开 `LibraryFormModal`）、`删除媒体库`（打开 `ConfirmDialog`）。
- **目录行（`MountRow`）**：
  - 左侧：`Folder` 图标 + `mount.root_path`（`font-mono text-[13px] font-medium`，115 目录 Tooltip 显示 CID）+ 次行 `{mount.drive_name} · {增量|全量} · {仅手动|每 1h}`（点击策略文字快捷打开 `MountSettingsModal`）。
  - 中右状态：
    - 运行中：`StatusDot(accent, pulse)` + `同步中 · {scanned_dirs} 目录 · +{added_files}` + `2px` 微进度条。
    - 失败：`StatusDot(danger)` + `同步失败` + `查看原因` 折叠按钮（展开行内错误详情与 `CopyButton`）。
    - 成功：`StatusDot(ok)` + 相对时间 + 简洁增量摘要（仅当 `added_files > 0 || updated_files > 0` 显示 `+N` / `~N`，否则简洁显示时间，完整统计放 Tooltip）。
    - 未同步：`未同步`（`text-ink-muted`）。
  - 右侧：仅 1 个静默 `RefreshCw` 扫描图标按钮 + 1 个 `...` 菜单（默认扫描、全量扫描、扫描策略、移除目录）。
- **弹窗组件**：
  - `LibraryFormModal`：名称、内容类型（`电影` / `剧集`，移除 `(movies)`/`(tvshows)` 括号后缀与内部术语）、排序权重（默认折叠或简洁数字输入）。
  - `RemoteDirectoryPickerModal`：保留全部键盘操作（`↑/↓/Enter/Backspace/Esc`）、搜索过滤、面包屑、115 CID 提示、授权失效直达 `/drives` 引导以及底部紧凑扫描策略配置。
  - `MountSettingsModal`：扫描模式（`增量` / `全量`）与定时自动扫描周期（`仅手动` / `15 分钟` / `30 分钟` / `1 小时` / `6 小时` / `24 小时`）+ 下次预计同步时间。
- **后端 API 覆盖**：`libraries.list / create / update / delete / createMount / updateMount / deleteMount / triggerMountScan / triggerLibraryScan / triggerScrape / listScanTasks`、`scrapeTasks.list / get`、`drives.list / browse`（100%）。

---

### 视图 5：片库页（`MediaPage` — `/console/media`）

#### 5.1 布局与线框（单行固定筛选 + 海报网格/精简列表切换 + 右侧详情抽屉）

```text
┌────────────────────────────────────────────────────────────────────────────┐
│ 片库  128                                                     [ ⊞ | ☰ ]   │  ← 52px ViewHeader
├────────────────────────────────────────────────────────────────────────────┤
│ [🔍 搜索片名或年份…] [全部媒体库▾] [全部|电影|剧集] [全部状态▾] [多版本] [最近添加▾] │  ← 46px 固定筛选条
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│   ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐    │  ← flex-1 局部滚动
│   │          │  │    2版本 │  │          │  │  ● 失败  │  │      🔒  │    │    默认清爽海报墙
│   │  Poster  │  │  Poster  │  │  Poster  │  │  Poster  │  │  Poster  │    │    (无外框、无原始ID)
│   │  (2:3)   │  │  (2:3)   │  │  (2:3)   │  │  (2:3)   │  │  (2:3)   │    │
│   └──────────┘  └──────────┘  └──────────┘  └──────────┘  └──────────┘    │
│   沙丘 2        奥本海默       三体          未知影片       星际穿越        │
│   2024 · 4K     2023 · 4K     2024 · 8 集   — · 电影       2014 · 1080P   │
│                                                                            │
├────────────────────────────────────────────────────────────────────────────┤
│ 共 128 项 · 第 1 / 6 页                        24 | 48   [上一页] [下一页] │  ← 44px 固定底分页
└────────────────────────────────────────────────────────────────────────────┘
```

#### 5.2 筛选条与双视图规范
- **筛选条（`MediaFilters`）**：单行固定，全部控件统一 `h-[30px]`，URL Query 同步（保留原有 `library_id`、`item_type`、`scrape_status`、`q`、`multi_source_only`、`sort`、`page`、`page_size` 全部参数）：
  - 搜索框：`搜索片名或年份…`（300ms 防抖；后端依然兼容搜索 `ItemId`，但占位符不对普通用户提 `ItemId`）。
  - 媒体库下拉：`全部媒体库` + 各媒体库。
  - 类型分段：`全部` / `电影` / `剧集`。
  - 识别状态下拉：`全部状态` / `已识别` / `未识别` / `识别失败` / `已锁定`。
  - 多版本开关：`多版本`（`multi_source_only`）。
  - 排序下拉（右对齐）：`最近添加`（`date_added`）/ `片名 A–Z`（`title`）/ `年份`（`year`）/ `版本数`（`source_count`）。
- **视图模式切换（持久化 `localStorage('cloudemby_media_view')`，默认 `grid`）**：
  - **海报网格（`grid`）**：`grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-x-4 gap-y-6`。
    - 海报 `aspect-[2/3] rounded-lg border border-border-subtle overflow-hidden bg-surface`，无外部大卡片框。
    - 角标克制规则：健康单源未锁定时**封面零角标**；仅在 `scrape_status === 'failed'`（`识别失败` 极简深色半透明微标）、`source_count >= 2`（`{n} 版本`）或 `metadata_locked`（极简小锁图标）时在右上角低调提示。
    - 封面下方严格 2 行：第 1 行片名（`13px font-medium truncate`）；第 2 行 `{year ?? '—'} · {最高分辨率或集数或媒体库名}`（`11.5px text-ink-muted tabular-nums`）。
  - **精简列表（`list`）**：扁平 `divide-y divide-border-subtle` 行（高度 `54px`），展示 `28×42px` 缩略图 + 片名/年份/媒体库 + 规格与状态（分辨率、多版本数、字幕数、异常/锁定状态）+ 添加日期。**列表页彻底隐藏原始 32 位 Hex `ItemId` 与 `TMDB #id` 胶囊噪音**。
- **固定分页栏**：高度 `44px`，固定于底部，支持每页 `24` / `48`（兼容 URL 传 `20`/`50`），完美适配 2/3/4/6 列网格不留残缺尾行。

#### 5.3 右侧详情抽屉（`MediaDetailDrawer` — `560px`）

```text
┌────────────────────────────────────────────────────────┐
│ 沙丘 2                                            [✕]  │  ← 56px 抽屉顶栏
├────────────────────────────────────────────────────────┤
│ ┌──────┐  沙丘 2 (2024)                                │
│ │Poster│  电影 · 2h 46m · PG-13 · ● 可播放             │
│ │72×108│  保罗·厄崔迪与弗雷曼人联手踏上复仇之路…        │
│ └──────┘                                               │
│                                                        │
│ [匹配信息]  [重新识别]                            [⋯]  │  ← 紧凑操作行（锁/解锁与TMDB外链收进⋯）
│ ────────────────────────────────────────────────────── │
│ 视频版本 (2)                                           │  ← 剧集则展示 [第1季][第2季] + 折叠单集
│                                                        │
│ Dune.Part.Two.2024.2160p.DV.HEVC.mkv                   │
│ 家庭 OpenList · 4K · HEVC · DV · 28.4 GB · 2h 46m      │
│ /Movies/Dune.Part.Two/Dune.Part.Two.2024...       [📋] │
│   └ 字幕: Dune.Part.Two.chs.ass  ASS · 中文 · 默认     │
│ ────────────────────────────────────────────────────── │
│ Dune.Part.Two.2024.1080p.WEB-DL.mkv                    │
│ 115 主盘 · 1080P · H264 · 6.2 GB · 2h 46m              │
│ ────────────────────────────────────────────────────── │
│ 观看记录                                               │
│ alice ★      ━━━━━━────── 42:18 (25%)   2 次   昨天    │
│ ────────────────────────────────────────────────────── │
│ ▸ 技术信息（ItemId · TMDB #693134 · 识别来源）          │  ← 默认折叠，按需展开排查与复制
└────────────────────────────────────────────────────────┘
```

- **核心交互保留**：
  - 点击 `匹配信息` 打开 `TmdbOverrideModal`（支持在线搜索 + 键盘选择 + 直接输入 TMDB ID/链接预览 + 锁定开关 + 自动合并保留进度提示，保留 `TmdbCandidatePoster` 服务端鉴权代理加载）。
  - 点击 `重新识别` 调用 `api.media.scrape`（若已锁定先弹出 `ConfirmDialog` 确认解除锁定并重刮）。
  - `...` 菜单：`锁定信息` / `解除锁定`（`api.media.patch`）、`在 TMDB 查看`（仅 `tmdb_id` 存在时显示）。
  - 若 `scrape_error` 存在，在操作行下方展示单行克制错误条。
  - 底部 `▸ 技术信息`（原生 `<details>` 折叠区）：完整保留只读可复制的 32 位 Hex `ItemId`、`TMDB ID`、识别来源（`NFO 文件` / `文件名规则` / `AI 识别` / `TMDB 检索` / `手动指定`）、各视频文件 `MediaSourceId` 与原始解析状态。
- **后端 API 覆盖**：`media.list / detail / patch / scrape / overrideTmdb`、`tmdb.search / getItem`、代理海报 `/api/admin/tmdb/image`（100%）。

---

### 视图 6：成员页（`UsersPage` — `/console/users`）

#### 6.1 布局与线框（顶栏双 Tab：成员 / 已登录设备）

```text
┌─────────────────────────────────────────────────────────────────────────┐
│ 成员   │  成员 3   已登录设备 5                           [ + 添加成员 ] │  ← 52px ViewHeader
│        │  ══════                                                        │
├─────────────────────────────────────────────────────────────────────────┤
│                                                                         │
│   (A) admin   管理员 · 当前           ● 正常      2 台设备 · 2026-12-01  [⋯] │
│  ─────────────────────────────────────────────────────────────────────  │
│   (L) lucy    普通成员                ● 正常      3 台设备 · 2026-12-15  [⋯] │
│  ─────────────────────────────────────────────────────────────────────  │
│   (G) guest   普通成员                ● 已停用    0 台设备 · 2026-12-20  [⋯] │
│                                                                         │
└─────────────────────────────────────────────────────────────────────────┘

切换至「已登录设备」Tab 时：
┌─────────────────────────────────────────────────────────────────────────┐
│ 成员   │  成员 3   已登录设备 5                       [ 全部成员 ▾ ]     │
│        │           ═══════════                                          │
├─────────────────────────────────────────────────────────────────────────┤
│                                                                         │
│   [📱] iPhone 16 Pro   Infuse 8.1          lucy        3 分钟前    [下线] │
│  ─────────────────────────────────────────────────────────────────────  │
│   [🖥] Chrome · Web    控制台 · 当前设备    admin       刚刚        [退出] │
│  ─────────────────────────────────────────────────────────────────────  │
│   [📺] Apple TV 4K     Rex 2.4             lucy        2 小时前    [下线] │
│                                                                         │
└─────────────────────────────────────────────────────────────────────────┘
```

#### 6.2 功能完整性与边界保护
- **Tab 1 — `成员`**：
  - 顶栏右侧唯一 Primary CTA：`添加成员`（打开 `UserFormModal`，完整保留随机密码生成器、密码复制、`管理员权限`与`立即启用`开关）。
  - 每行 3 核心字段 + `...` 菜单：
    - `修改密码`（打开 `ResetPasswordModal`，保留同时下线旧设备复选框，重置自身且吊销令牌后自动清理本地会话并跳转 `/login`）
    - `查看已登录设备`（直接切换至「已登录设备」Tab 并自动筛选该成员）
    - `停用账号` / `启用账号`（`PATCH /api/admin/users/{id}` `{ is_active }`）
    - `设为管理员` / `取消管理员`（`PATCH /api/admin/users/{id}` `{ is_admin }`）
    - 分隔线 + `删除成员`（`danger`，打开 `ConfirmDialog`）
  - **自我保护与唯一管理员保护**：当前登录账号或系统唯一启用的管理员账号，禁止停用、取消管理员或删除（对应菜单项置灰并附 Tooltip 原因说明）。
- **Tab 2 — `已登录设备`**：
  - 顶栏右侧：紧凑 `按成员筛选` 下拉选择器（`全部成员` / 各用户名）。
  - 每行展示：设备类型图标（`Smartphone` / `Tv` / `Monitor`）+ 设备名 & 客户端名/版本（当前会话标注极简中性 `当前设备`）｜ 所属成员名 ｜ 最近活跃相对时间（Tooltip 保留精确时间、`DeviceId` 与脱敏令牌尾号供排查）｜ 右侧单按钮 `下线`（当前会话显示 `退出登录`，经 `ConfirmDialog` 确认）。
- **后端 API 覆盖**：`GET/POST /api/admin/users`、`PATCH/DELETE /api/admin/users/{id}`、`POST /api/admin/users/{id}/reset-password`、`GET /api/admin/sessions`、`DELETE /api/admin/sessions/{token_id}`（100%）。

---

### 视图 7：设置页（`SettingsPage` — `/console/settings`）

#### 7.1 布局与线框（一屏三 Tab 分区，彻底消灭长卷轴与科普横幅）

```text
┌─────────────────────────────────────────────────────────────────────────┐
│ 设置   │  常规   元数据刮削   高级                  [放弃*]  [保存更改]  │  ← 52px ViewHeader
│        │  ════                                                          │    (* 仅脏态显示)
├─────────────────────────────────────────────────────────────────────────┤
│                                                                         │
│     ┌─────────────────── max-w-[640px] 居中排版 ───────────────────┐     │
│     │                                                             │     │
│     │  服务信息                                                    │     │
│     │  服务器名称                                                  │     │
│     │  [ CloudEmby                                              ] │     │
│     │                                                             │     │
│     │  服务器 ID              535b29e7f61a465db24a057790c86f97 [📋]│     │
│     │  播放器接入地址          https://media.example.com/emby  [📋]│     │
│     │                                                             │     │
│     │  ─────────────────────────────────────────────────────────  │     │
│     │                                                             │     │
│     │  公开用户列表                                         [●═]  │     │
│     │  局域网内方便客户端快速选择账号，公网部署建议关闭。             │     │
│     │                                                             │     │
│     └─────────────────────────────────────────────────────────────┘     │
└─────────────────────────────────────────────────────────────────────────┘
```

#### 7.2 三个分区 Tab 的精确字段分配（100% 映射 `SettingsResponse` & `SettingsUpdateRequest`）

| Tab | 包含区块与全部真实字段 | 交互与留白优化 |
|---|---|---|
| **常规** | **1. 服务信息**：`server_name`（服务器名称 Input）、`server_id`（只读等宽行 + `CopyButton`）、播放器接入地址（只读 `${origin}/emby` + `CopyButton`）<br>**2. 登录与访问**：`enable_public_users`（公开用户列表 Switch） | 单屏无滚动，留白 > 50%；零技术术语。 |
| **元数据刮削** | **1. TMDB 元数据**：`tmdb_enabled` 开关；展开后显示 `tmdb_auth_mode`（`Read Access Token` / `API Key`）、`tmdb_credential`（密码输入框，已存时显示脱敏掩码）、`tmdb_language`（简体中文 / English / 日本語）、`tmdb_fallback_en`（英文简介回退）、`auto_scrape_on_scan`（扫描后自动补全）、`测试连接` 按钮及内联结果。<br>**2. AI 辅助识别**：`llm_enabled` 开关 + 1 行简明说明（`仅在文件名无法匹配时按目录调用一次。`）；展开后显示 `llm_base_url`（接口地址）、`llm_api_key`（API Key，留空保留原值，本地 Ollama 可留空）、`llm_model`（模型名称）、`测试连接` 按钮及内联结果。 | **渐进式折叠**：`tmdb_enabled` 或 `llm_enabled` 关闭时，仅展示标题行与开关，隐藏其下配置项；开启即平滑展开。彻底删除绿色 `scrape_directory_cache` 科普框与 `Fernet` 加密脚注。 |
| **高级** | **1. 播放缓存**：`redirect_cache_ttl`（直链缓存时长 Slider `15–30 分钟`，精确换算 `900–1800` 秒）。<br>**2. 演示源**：`mock_stream_url`（内置演示流地址 Input + `恢复默认` 静默按钮）。<br>**3. 运行信息（只读细线表）**：`version`、`db_backend`、`database_location`、`data_dir`、`cache_dir`。 | 删除「UA 透传 / Singleflight」宣传条；所有只读环境信息以极简细线 KV 展示，单屏舒适浏览。 |

- **全局统一保存机制**：
  - 3 个 Tab 共享同一份本地表单状态与 `isDirty` 计算，切换 Tab 不丢失未保存修改。
  - `ViewHeader` 右侧常驻唯一 Primary CTA `保存更改`（无修改时 `disabled` 降暗，有修改时点亮，并在左侧浮现 `放弃` ghost 按钮），**彻底消除底部弹跳吸底保存条**。
  - 提交校验若命中非当前 Tab 字段，在对应 Tab 标题旁点亮 `5px` 红点并自动切换至首个出错 Tab，确保反馈零遗漏。

---

## 6. 全局文案净化对照表

实施阶段必须逐项核对以下文案替换，杜绝任何内部模型名、协议实现术语与营销废话残留在主界面中：

| 场景 / 位置 | 旧版开发者 / 运维文案（严禁保留） | 新版商业产品文案（V2 标准） |
|---|---|---|
| **主导航** | `总览仪表盘` / `网盘管理` / `媒体库与挂载` / `片库检视` / `用户与设备` / `系统设置` | `概览` / `网盘` / `媒体库` / `片库` / `成员` / `设置` |
| **侧栏分组** | `核心运维` / `访问与系统` / `Emby 直连入口` | **全部删除**（仅以 `1px` 分隔线区分导航簇） |
| **登录页** | `私人影音云盘网关 · 管理控制台`、`Emby 客户端请直接通过 /emby 入口连接` | `登录控制台`（底部说明删除） |
| **概览指标** | `逻辑媒体条目` / `物理文件源` / `302 直链缓存 · TTL 20m · UA 隔离` | `影片与剧集` / `视频文件` / `已连接网盘` / `成员` |
| **概览接入** | `Rex / Infuse 快速接入 · 302 直连·无需转码 · 服务端原样透传 User-Agent · Singleflight 防并发击穿限流` | `播放器地址`（单行地址 + `复制地址` + `服务器 ID`） |
| **网盘列表** | `配置只读扫描与 302 换链网盘实例，凭证保存后严格加密脱敏`、`官方 PKCE OAuth`、`设备码 OAuth`、`服务端代理流（推荐，解决 Rex/Infuse 播放 >20MB 403）` | 删除副标题；平台名简化为 `OpenList` / `115 网盘` / `百度网盘` / `演示源`；播放方式简化为 `服务端中转（推荐）` / `网盘直连` |
| **网盘表单** | `令牌桶 + 指数退避`、`后端容器访问 OpenList 的地址`、`凭据采用 Fernet 加密存储` | `请求频率限制`、`服务地址`、`公网访问地址（可选）`、`留空保持现有凭据` |
| **媒体库** | `定义 Emby 媒体库视图，将多个网盘远端目录聚合挂载并触发增量扫描`、`电影 (movies)`、`剧集 (tvshows)`、`1 个逻辑条目 · 2 个物理文件`、`依据目录修改时间（remote_mtime）跳过` | 删除副标题；`电影` / `剧集`；`1 项 · 2 个视频`；`增量（仅检查变动目录）` / `全量（检查全部目录）` |
| **片库列表** | `检视逻辑 MediaItem（稳定 32 位 Hex ItemId）与底层物理文件源 MediaFiles[]`、`仅多源聚合`、`按集挂载`、`刮削状态`、`搜索片名、年份或 ItemId...` | 删除副标题；`多版本`；`识别状态`（`已识别`/`未识别`/`识别失败`/`已锁定`）；`搜索片名或年份…` |
| **片库详情** | `稳定逻辑 ItemId（与网盘物理文件解耦）`、`解耦物理文件源`、`DirectPlay` 绿胶囊、`手动指定 / 搜索 TMDB`、`用户播放状态（关联逻辑条目）` | `视频版本`、`观看记录`、`匹配信息`、`重新识别`；原始 `ItemId` / `MediaSourceId` 收纳至底部折叠 `技术信息` |
| **成员页** | `管理 Emby 登录账号与客户端持久会话令牌`、`吊销会话令牌`、`作用域`、`DeviceId`、`令牌标识` | 删除副标题；Tab `成员` / `已登录设备`；操作 `下线`（`DeviceId` 与令牌尾号仅在 Tooltip 展示） |
| **设置页** | `三层漏斗架构`、`省 Token 触发机制 · scrape_directory_cache`、`轻量 LLM 兜底识别（OpenAI 兼容）`、`UA 原样透传 · 缓存键 (DriveId, FileId, User-Agent)`、`Fernet 加密存储` | 全部删除；分区名称 `常规` / `元数据刮削` / `高级`；LLM 区块更名为 `AI 辅助识别` |

---

## 7. 实施拆分清单（File-by-file Implementation Plan）

建议实现子代理严格按以下 **4 个阶段** 顺序施工，每阶段完成后运行 `npm run typecheck && npm run build` 校验：

### Phase A：设计令牌、全局工作台壳与基础组件底座
1. **修改** `web/index.html`：更新 favicon 强调色至 `#3D9E7A`；保持防闪烁主题脚本不变。
2. **修改** `web/src/styles/tokens.css`：全面替换为 §2.1 纯中性双主题与低饱和松柏青 Token（新增 `--bg-surface-active`、`--ce-shadow-float`、`--ce-shadow-panel`）。
3. **修改** `web/src/styles/globals.css`：映射新 Token；锁定 `html, body, #root { height: 100%; overflow: hidden; }`；收窄自定义细滚动条至 `6px`；移除 `.login-dot-grid`；新增 `.animate-menu-in`。
4. **新增** `web/src/components/ui/DropdownMenu.tsx`：Portal 浮层 + 边界自动翻转 + 完整键盘交互。
5. **新增** `web/src/components/ui/StatusDot.tsx`、`web/src/components/ui/ViewTabs.tsx`、`web/src/components/ui/List.tsx`。
6. **重构** `web/src/components/ui/Button.tsx`、`Badge.tsx`、`Drawer.tsx`、`Modal.tsx`、`Input.tsx`、`Select.tsx`、`Switch.tsx`、`Slider.tsx`、`SegmentedControl.tsx`、`EmptyState.tsx`、`Toast.tsx`、`Table.tsx`、`Skeleton.tsx`、`ConfirmDialog.tsx`。
7. **新增** `web/src/components/layout/ViewHeader.tsx`（含 `WorkbenchContext`）。
8. **重构** `web/src/components/layout/AppShell.tsx`、`Sidebar.tsx`、`BrandMark.tsx`、`ThemeToggle.tsx`。
9. **删除** `web/src/components/layout/Topbar.tsx`、`PageHeader.tsx`、`HealthIndicator.tsx`、`web/src/components/ui/Card.tsx`（待全页面迁移完成后统一移除以防中间态编译报错）。

### Phase B：登录页、概览页与网盘页
10. **重构** `web/src/features/auth/LoginPage.tsx`：无卡片一屏居中极简登录。
11. **重构** `web/src/features/dashboard/DashboardPage.tsx`；**替换** `KpiGrid.tsx` → `MetricStrip.tsx`、`QuickConnectCard.tsx` → `PlayerConnectBar.tsx`、`RecentScansTable.tsx` → 扁平 `RecentSyncList.tsx`。
12. **重构** `web/src/features/drives/DrivesPage.tsx`（单 Primary CTA 下拉选择平台 + 支持 `?id=` 自动打开抽屉）；**新增** `DriveRow.tsx`；**删除** `DriveCard.tsx`、`Drive115AddCard.tsx`。
13. **重构** `web/src/features/drives/DriveFormDrawer.tsx`（支持全部 4 种网盘查看/编辑，折叠高级限流与凭据更新）、`Drive115AuthModal.tsx`、`DriveBaiduAuthModal.tsx`（净化文案并折叠高级参数，保留纯白扫码静音区）。

### Phase C：媒体库（Master-Detail）与片库（网格/列表 + 抽屉）
14. **重构** `web/src/features/libraries/LibrariesPage.tsx`（一屏 Master-Detail 工作台 + `< md` 横向库选择条）；**新增** `LibraryListPane.tsx`、`LibraryDetailPane.tsx`；**删除** `LibraryCard.tsx`。
15. **重构** `web/src/features/libraries/MountRow.tsx`（扁平细线行 + `...` 菜单含全量扫描/策略/移除）、`LibraryFormModal.tsx`、`MountSettingsModal.tsx`、`RemoteDirectoryPickerModal.tsx`、`scanStrategy.ts`。
16. **重构** `web/src/features/media/MediaPage.tsx`（默认海报网格 + 精简列表双视图切换 + 固定底部 `44px` 分页栏）、`MediaFilters.tsx`（单行紧凑筛选含 `source_count` 排序）、`MediaPoster.tsx`（支持网格响应式 `aspect-[2/3]` 尺寸）。
17. **重构** `web/src/features/media/MediaDetailDrawer.tsx`（无卡片细线分区 + 操作行 + 底部折叠 `技术信息`）、`MediaSourceCard.tsx` → 扁平 `MediaSourceRow.tsx`、`TmdbOverrideModal.tsx`、`matchSource.ts`。

### Phase D：成员页、设置页与全量清理验收
18. **重构** `web/src/features/users/UsersPage.tsx`（顶栏 `成员` / `已登录设备` 双 Tab + `...` 菜单完整支持启停/角色切换/改密/筛选设备/删除）、`DeviceSessionsTable.tsx`（扁平细线设备行）、`UserFormModal.tsx`、`ResetPasswordModal.tsx`。
19. **重构** `web/src/features/settings/SettingsPage.tsx`（顶栏 `常规` / `元数据刮削` / `高级` 三 Tab + 顶栏唯一 `保存更改` Primary CTA + 渐进式展开 TMDB/AI 配置 + 零科普横幅）。
20. **最终验证**：删除已无引用的旧组件文件，执行 `npm run typecheck && npm run build`，在 `1440×900`、`1280×800`、`390×844` 三档视口与深/浅双主题下逐页验收：
    - 确认 `document.documentElement.scrollHeight === window.innerHeight`（零全局滚动）；
    - 确认每屏 Primary CTA 数量 ≤ 1；
    - 确认所有交互（网盘增删改测扫码、目录挂载/扫描/刮削、片库网格/列表与 TMDB 纠偏、成员与设备下线、设置全字段保存与测试）与后端 API 100% 通畅。
