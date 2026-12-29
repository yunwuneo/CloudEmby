# CloudEmby Phase 2 & Phase 3 Web 管理控制台增量 UI/UX 设计与接口契约（UI_DESIGN_P2_P3.md）

> **适用范围**：CloudEmby Phase 2（115 开放平台官方 PKCE 驱动、增量扫描与定时调度）与 Phase 3（三层漏斗 TMDB & LLM 刮削配置、批量刮削、状态筛选与手动纠偏）前端控制台增量开发（挂载路径 `/console`，技术栈 `React 19 + TypeScript + Vite + Tailwind CSS v4 + TanStack Query v5`）。  
> **前置基线**：严格延续 [UI_DESIGN.md](./UI_DESIGN.md)「Cinema Ops Console」双主题视觉规范与 [ADMIN_API_CONTRACT.md](./ADMIN_API_CONTRACT.md) 协议约定，并强制满足 [ARCHITECTURE.md](../ARCHITECTURE.md) 与 [AGENTS.md](../AGENTS.md) 核心工程铁律。

---

## 1. 视觉体系延续、光学特例与原子组件复用

### 1.1 设计系统延续铁律
1. **100% 复用现有 Design Tokens**：全部表面、边框、文字、品牌强调色（Cinema Emerald）与语义状态色继续沿用 `web/src/styles/tokens.css` 与 `web/src/styles/globals.css` 的 Tailwind v4 `@theme inline` 语义类名，**严禁在业务组件中硬编码 Hex 色值**，**严禁引入外部字体 CDN**。
2. **双主题零偏差与健康态零噪音**：
   - 新增的所有卡片、表单、弹窗、抽屉与状态条在 `[data-theme="dark"]` 与 `[data-theme="light"]` 下结构完全一致，正文/次要文字均满足 WCAG 2.1 AA（≥ 4.5:1）。
   - 系统健康态不展示常驻警告条；仅在真实异常（如 115 凭证即将过期/需重新扫码、TMDB/LLM 测试失败、刮削失败）时按需呈现语义提示。
3. **唯一光学特例——115 二维码纯白 Quiet Zone**：
   - 在 `Drive115AuthModal` 的扫码阶段，即使处于深色模式（`[data-theme="dark"]`），二维码图片容器**必须强制采用纯白底色（`bg-white` / `#FFFFFF`）与四周 `16px`（`p-4`）白色静音区（Quiet Zone）**，外缘包裹 `1px` `--border-default` 与 `rounded-xl`。这保证暗室 OLED 屏幕下手机 115 App 摄像头仍可 1 秒精准识别，不因反色或低对比度导致扫不出。
4. **敏感凭据与海报代理铁律**：
   - 115 `AppID` 列表/卡片仅展示脱敏掩码（如 `1001••••4821`），PKCE `code_verifier` / `access_token` / `refresh_token` 绝不下发至前端。
   - TMDB 凭据与 LLM `API Key` 保存后前端恒定脱敏展示（`••••••••`），留空提交保留库内原 Fernet 密文；表单/抽屉关闭或提交后立即清空内存态明文输入。
   - `TmdbOverrideModal` 候选列表缩略海报禁止直连 `image.tmdb.org`，必须经由服务端受鉴权代理接口加载并落盘缓存（详见 §3.5 与 §5.7）。

### 1.2 原子组件复用矩阵

Phase 2 & Phase 3 **不引入第三方重型 UI 组件库**，完全复用现有 `web/src/components/ui/`：

| 新增场景 | 复用原子组件 | 规格 / 变体约定 |
|---|---|---|
| 115 扫码授权弹窗 | `Modal` (`size="md"`, `520px`)、`Input`、`Slider`、`Badge`、`Button` | 居中聚焦二维码；步骤条与倒计时内聚于内容区 |
| 编辑挂载策略弹窗 | `Modal` (`size="sm"`, `420px`)、`SegmentedControl`、`Select`、`Button` | 修改已有挂载的扫描模式与定时周期 |
| TMDB 在线搜索与纠偏弹窗 | `Modal` (`size="lg"`, `640px`)、`SegmentedControl`、`Input`、`Switch`、`Badge`、`Button`、`Skeleton` | 双模式切换（在线搜索 / 直接输入 ID） |
| 115 网盘编辑 | `Drawer` (`width="form"`, `480px`)、`Input`、`Slider`、`Switch` | 复用 `DriveFormDrawer` 按 `provider_type` 分支渲染 |
| 设置页 TMDB / LLM 区块 | `Card`、`CardHeader`、`Switch`、`SegmentedControl`、`Input`、`Select`、`Button` | 接入 `SettingsPage` 既有底部脏数据吸底保存条 |
| 批量/单条刮削与扫码通知 | `Toast`、`ConfirmDialog`、`Badge` | 沿用右下角 Toast 队列与 `tabular-nums` 计数规范 |

### 1.3 新增 `lucide-react` 图标映射（统一 `strokeWidth={1.75}`）

| 语义场景 | 图标组件 | 语义场景 | 图标组件 |
|---|---|---|---|
| 115 扫码授权 / 重新扫码 | `QrCode` | 元数据刮削 / 批量刮削 | `Sparkles` |
| 手机端确认 / 多端设备提示 | `Smartphone` | LLM 兜底配置 | `Bot` |
| 定时自动扫描 / 倒计时 | `Clock` | 挂载策略配置 | `SlidersHorizontal` |
| 定时任务触发来源 | `CalendarClock` | 同 TMDB 自动合并提示 | `GitMerge` |
| 元数据锁定 / 解锁 | `Lock` / `Unlock` | 凭证告警 / 失效提示 | `ShieldAlert` |
| 增量跳过目录提示 | `FastForward` | TMDB 外链核对 | `ExternalLink` |

---

## 2. Phase 2 增量界面设计

### 2.1 网盘管理（`/console/drives`）—— 正式激活「115 开放平台」

#### 2.1.1 页头与卡片网格升级
- **页头（`PageHeader`）操作区**：将原单按钮扩展为双按钮并列（`flex flex-wrap items-center gap-2`），消除二级下拉菜单点击成本：
  - 次级按钮：`Button variant="secondary" icon={<QrCode className="h-4 w-4" />}` → `添加 115 开放平台`
  - 主按钮：`Button variant="primary" icon={<Plus className="h-4 w-4" />}` → `添加 OpenList 网盘`
- **「添加 115 开放平台」可交互入口卡（升级 `Drive115PlaceholderCard` → `Drive115AddCard`）**：
  - **显示条件**：当网盘列表中**尚无** `provider_type === '115_open'` 实例时，显示在网格末尾引导首次绑定；一旦已绑定 ≥ 1 个 115 实例，该引导卡自动隐藏保持列表高信噪比（用户仍可随时通过页头「添加 115 开放平台」按钮绑定多个账号）。
  - **视觉升级**：
    - 保留柔和虚线容器骨架，增加交互态：`rounded-xl border border-dashed border-border-default bg-surface-subtle/60 p-5 transition-colors hover:border-accent-border hover:bg-surface-hover/40`。
    - 右上角徽章从 `Phase 2 即将支持` 正式升级为 `<Badge variant="accent">官方 PKCE OAuth</Badge>`。
    - 标题文字由弱化灰升格为 `text-ink-primary`；底部按钮由禁用态 `即将支持` 激活为可点击主引导按钮 `Button variant="secondary" size="sm" icon={<QrCode className="h-3.5 w-3.5" />} className="w-full"` → `扫码绑定 115 开放平台`。

#### 2.1.2 已绑定 `115_open` 网盘卡片（`DriveCard` 扩展）

```text
┌──────────────────────────────────────────────────────────┐
│ [☁] 我的 115 主盘                              [●══]     │
│     [115 开放平台]  [● 已授权]                           │
├──────────────────────────────────────────────────────────┤
│ 鉴权方式                           PKCE OAuth            │
│ AppID                              1001••••4821          │
│ 凭证有效期                          剩余 28 天           │
│ 限流配置                            1.0 QPS              │
│ 挂载目录                            2 个挂载             │
├──────────────────────────────────────────────────────────┤
│ [⚡ 测试连接]                 [⊞ 重新扫码] [✎] [🗑]     │
└──────────────────────────────────────────────────────────┘
```

- **头部标识与徽章层级**：
  - 图标容器：使用 `Cloud` 图标；启用且已授权时使用 `border-accent-border bg-accent-soft text-accent-text`；若 `auth_status === 'reauth_required'` 时切换为 `border-status-danger-border bg-status-danger-bg text-status-danger-text`。
  - Provider 徽章：`<Badge variant="accent">115 开放平台</Badge>`（与 OpenList 的 `info`、Mock 的 `mono` 形成三元视觉区分）。
  - **授权状态徽章（3 态，映射 `drive.auth_status`）**：
    - `'authorized'` → `<Badge variant="ok" dot>已授权</Badge>`
    - `'expiring_soon'` → `<Badge variant="warn" dot title="到期时间：YYYY-MM-DD HH:mm">凭证即将过期</Badge>`（距离过期 ≤ 7 天）
    - `'reauth_required'` → `<Badge variant="danger" dot>需重新扫码</Badge>`（令牌失效、刷新失败或被其他设备顶下线）
- **元数据键值对（`<dl>`，等宽对齐）**：
  - `鉴权方式`：`PKCE OAuth`
  - `AppID`：等宽脱敏掩码 `drive.app_id_mask`（例：`1001••••4821`），**禁止展示明文完整 AppID 或 Token**
  - `凭证有效期`：由 `drive.token_expires_at` 计算展示（例：`剩余 28 天`；`expiring_soon` 使用 `text-status-warn-text`；`reauth_required` 显示 `已失效` + `text-status-danger-text`；Tooltip 展示精确本地时间）
  - `限流配置`：`{drive.rate_limit_qps.toFixed(1)} QPS`（`tabular-nums`，默认 `1.0 QPS`）
  - `挂载目录`：`{drive.mount_count} 个挂载`
- **异常态内联提示条（仅异常时出现）**：
  - 当 `auth_status === 'reauth_required'` 且当前无更新的 `testResult` 时，在元数据下方展示紧凑红色提示条：`授权凭证已失效或超过 2 台设备限制被顶下线，请点击「重新扫码」恢复。`
- **底部操作栏**：
  - 左侧：`测试连接`（`variant="secondary" size="sm" icon={<PlugZap />}`）
  - 右侧：
    - `重新扫码`：常规态 `variant="ghost" size="sm" icon={<QrCode />}`；当 `auth_status === 'expiring_soon' | 'reauth_required'` 时自动视觉升格（`text-accent-text` 或 `variant="secondary"`），引导一键无缝续期。
    - `编辑`（`variant="ghost" size="icon-sm" icon={<Pencil />}`）：打开 `DriveFormDrawer`（115 分支，仅可编辑名称、限流 QPS `0.5–3.0`、启停状态，并内嵌脱敏只读 `AppID` 与「前往重新扫码续期」快捷入口）。
    - `删除`（`variant="ghost" size="icon-sm" icon={<Trash2 />}`）：沿用现有 `ConfirmDialog`。

#### 2.1.3 115 PKCE 扫码授权弹窗（`Drive115AuthModal`，`Modal size="md"`, `520px`）

> 选用居中 `Modal (520px)` 而非侧边 `Drawer`：手机举起扫码时，视线自然落在屏幕居中区域，且双步流程信息紧凑，居中聚焦体验显著优于右侧边缘抽屉。弹窗支持两种模式：`mode: 'create'`（新建绑定）与 `mode: 'reauth'`（对已有 `drive` 无缝续期）。

**顶部紧凑步骤指示器**：`① 应用参数` ── `② 手机扫码授权`（当前步以 `--accent` 圆标 + `text-ink-primary` 高亮，已完成步显示绿色 `Check`）。

##### Step 1：应用参数配置

```text
+------------------------------------------------------------------+
| 绑定 115 开放平台（官方 PKCE OAuth）                         [✕] |
| ① 应用参数 ────────── ② 手机扫码授权                             |
+------------------------------------------------------------------+
| 账号名称 *                                                       |
| [ 我的 115 主盘                                                ] |
|                                                                  |
| 115 开放平台 AppID (client_id) *                                 |
| [ 10019xxxx                                                    ] |
| 在 115 开放平台开发者后台获取的应用 ID，无需填写 AppSecret。     |
|                                                                  |
| 扫描限流阈值                                  官方建议 ≤ 1.5 QPS |
| ──●──────────────────────────────  [ 1.0 ] [QPS]                 |
| 范围 0.5–3.0 QPS，默认 1.0 QPS 可稳定避免目录列举与换链风控。    |
|                                                                  |
| ┌──────────────────────────────────────────────────────────────┐ |
| │ [📱] 115 多端登录提示                                        │ |
| │ 单个 AppID 最多同时保留 2 台设备授权，超出后最早登录设备的   │ |
| │ Refresh Token 将被自动顶下线。                               │ |
| └──────────────────────────────────────────────────────────────┘ |
+------------------------------------------------------------------+
|                                      [取消] [生成授权二维码 →]   |
+------------------------------------------------------------------+
```

- **字段与校验规范**：
  1. `账号名称`（`name`）：必填（1–128 字符）。**续期模式**预填原 `drive.name` 并设为只读，避免误以为在新建网盘。
  2. `115 开放平台 AppID (client_id)`（`app_id`）：等宽输入（`mono`），新建模式必填（仅允许字母/数字/下划线/短横线）；**续期模式**为可选（Placeholder 显示 `已保存（1001••••4821），留空复用原 AppID`，留空时由后端按 `drive_id` 复用库内已存 `client_id`）。
  3. `扫描限流阈值`（`rate_limit_qps`）：复用 `Slider`，`min={0.5}`、`max={3.0}`、`step={0.1}`、**默认 `1.0`**、`unit="QPS"`、`extraMeta="官方建议 ≤ 1.5 QPS"`（续期模式预填原 QPS 值，支持顺手微调）。
  4. **115 多端登录提示条**：固定置于表单底部（`rounded-lg border border-border-default bg-surface-subtle px-3.5 py-2.5`），图标 `Smartphone`（`text-status-info-text`），清晰提示「单 AppID 最多保留 2 台设备授权」。
- **提交行为**：点击「生成授权二维码」调用 `POST /api/admin/drives/115/auth/start`，成功拿到 `session_id`、`qr_image_data_url` 与 `expires_at` 后切换至 Step 2。

##### Step 2：本地生成 PNG 二维码与实时轮询状态机

```text
+------------------------------------------------------------------+
| 手机 115 App 扫码授权                                        [✕] |
| ✓ 应用参数 ────────── ② 手机扫码授权                             |
+------------------------------------------------------------------+
|                                                                  |
|                    ┌──────────────────────┐                      |
|                    │  ████████  ██  ████  │  <- 纯白 bg-white    |
|                    │  ██    ██    ██  ██  │     + p-4 (16px)     |
|                    │  ████████  ████  ██  │     深色模式一秒扫码 │
|                    │  220 × 220 px PNG    │                      |
|                    └──────────────────────┘                      |
|                                                                  |
|         [● 等待手机 115 App 扫码]   有效期剩余 04:42             |
|                                                                  |
| ┌──────────────────────────────────────────────────────────────┐ |
| │ [📱] 请打开手机 115 App「扫一扫」确认授权；单 AppID 最多保   │ |
| │      留 2 台设备登录，授权凭证将加密存储于服务端。           │ |
| └──────────────────────────────────────────────────────────────┘ |
+------------------------------------------------------------------+
| [← 修改配置]                              [刷新二维码] [关闭]    |
+------------------------------------------------------------------+
```

- **二维码渲染与覆盖状态**：
  - 使用服务端本地生成的 PNG Data URL（`data:image/png;base64,...`），严禁请求外部二维码 API。
  - 外层强制白底静音区：`inline-flex items-center justify-center rounded-xl bg-white p-4 shadow-sm ring-1 ring-border-default`，内层 `<img width={220} height={220} alt="115 开放平台授权二维码" className="h-[220px] w-[220px] select-none [image-rendering:pixelated]" />`。
  - **扫码覆盖层（按 `pollStatus` 切换）**：
    - `waiting`：正常清晰展示二维码，底部状态为 `Badge variant="neutral" dot>等待手机 115 App 扫码</Badge>` + 等宽倒计时 `有效期剩余 04:42`（`tabular-nums`，剩余 `≤ 30s` 变为 `text-status-warn-text`）。
    - `scanned`：二维码 `opacity-35`，居中叠加轻量浮层（`rounded-lg bg-surface-elevated/95 border border-status-info-border px-3.5 py-2 shadow-md`）：`Smartphone` 图标 + `已扫码，请在手机端点击确认`；底部状态切 `<Badge variant="info" dot>已扫码 · 待手机确认</Badge>`。
    - `authorized`：二维码区域平滑切换为成功确认视图（绿色 `CheckCircle2` + `授权成功，凭证已加密保存`），底部状态切 `<Badge variant="ok" dot>授权成功</Badge>`；**约 `800ms` 后自动关闭弹窗**，立即 `invalidateQueries(['drives'])` 与 `invalidateQueries(['dashboard'])` 并弹出成功 Toast（新建：`已绑定 115 开放平台「xxx」`；续期：`「xxx」授权凭证已续期`）。
    - `expired` / `canceled` / `failed`：二维码叠加半透明遮罩（`bg-surface/85 backdrop-blur-[2px]`），居中显示失败/过期文案与一键主按钮 `刷新二维码`（直接重新调用 `/auth/start` 生成新会话与新二维码）。
- **轮询生命周期与防御规范**：
  - 轮询周期：`poll_interval_ms`（默认 `2000ms`），请求 `GET /api/admin/drives/115/auth/sessions/{session_id}/status`。
  - **自动终止条件**：进入 `authorized | expired | canceled | failed` 任一终态、本地倒计时归零、用户返回 Step 1 或关闭弹窗时，**立即终止轮询定时器**；用户主动关闭未完成会话或返回 Step 1 时，静默发 `DELETE /api/admin/drives/115/auth/sessions/{session_id}` 清理后端临时 PKCE `code_verifier`。
  - **安全防误触**：当处于 `scanned`（已扫码待确认）状态时，禁用点击遮罩自动关闭（`closeOnBackdrop={pollStatus !== 'scanned'}`），防止手滑点歪丢失即将完成的授权。

#### 2.1.4 总览仪表盘（`/console`）同步升级
- 移除 `DashboardPage.tsx` 网盘状态列表底部的 `115 开放平台 · Phase 2` 占位行。
- 列表中正常渲染 `115_open` 网盘条目：
  - 徽章：`<Badge variant="accent">115 开放平台</Badge>`
  - 副行：显示 `AppID ${drive.app_id_mask ?? '••••'}`（不调用 `formatHostFromUrl`）
  - 左侧 `8px` 状态圆点映射：停用 → `bg-status-muted`；启用且 `reauth_required` → `bg-status-danger`（Tooltip：`需重新扫码`）；启用且 `expiring_soon` → `bg-status-warn`；其余正常启用 → `bg-status-ok`。

---

### 2.2 媒体库与目录挂载（`/console/libraries`）—— 115 目录浏览 + 增量模式 + 定时自动扫描

#### 2.2.1 `RemoteDirectoryPickerModal` 适配 `115_open` 与挂载策略内嵌

1. **双寻址模式统一抽象（路径 `path` + 目录 `cid` 显式导航栈）**：
   - Phase 1 通过 `splitBreadcrumbs(path)` 反推父目录，这在 `115_open` 下不可靠（115 按数字文件夹 ID `cid` 列举，根目录 `cid = "0"` 展示为 `/`）。
   - 升级为显式面包屑栈 `dirStack: { label: string; path: string; externalId: string }[]`：
     - 选中 `115_open` 网盘时初始化：`[{ label: '根目录', path: '/', externalId: '0' }]`。
     - 选中 `openlist` / `mock` 网盘时初始化：`[{ label: '根目录', path: '/', externalId: '/' }]`。
     - 查询接口携带双参数：`GET /api/admin/drives/{id}/browse?path={cur.path}&external_id={cur.externalId}`。
     - 钻入子目录：`setDirStack(prev => [...prev, { label: entry.name, path: entry.path, externalId: entry.external_id }])`。
     - 返回上级（`..` 行或 `Backspace` 键）或点击任意祖先面包屑：`setDirStack(prev => prev.slice(0, targetIndex + 1))`，精准还原该层 `cid` 与显示路径。
   - **面包屑栏 115 辅助标识**：当选中 `115_open` 网盘时，在刷新按钮左侧展示紧凑等宽徽章 `CID: {cur.externalId}`（`font-mono text-[11px] text-ink-muted`），方便运维核对目录 ID。
   - **115 专属错误恢复**：若目录列举返回授权失效（HTTP `401` 或明确过期错误），列表区在「重试」按钮旁并列提供快捷跳转链接 `前往网盘管理重新扫码 →`（跳转 `/console/drives`）。
2. **弹窗底部内嵌「扫描策略配置条」（新建挂载一步到位）**：
   - 位于目录列表下方、键盘提示上方，紧凑双列网格（`grid-cols-1 gap-3 rounded-lg border border-border-subtle bg-surface-subtle/60 p-3 sm:grid-cols-2`）：
     - **左侧 · 扫描模式**：`SegmentedControl size="sm"` —— `增量扫描`（`'incremental'`，**默认**） | `全量扫描`（`'full'`）；下方 11.5px 实时说明：
       - 选增量：`对比目录修改时间，跳过未变动目录与文件`
       - 选全量：`强制遍历全部子目录并全量校对文件状态`
     - **右侧 · 定时自动扫描**：`Select` 下拉框，6 档固定选项：
       - `0` → `仅手动`（默认）
       - `15` → `每 15 分钟`
       - `30` → `每 30 分钟`
       - `60` → `每 1 小时`
       - `360` → `每 6 小时`
       - `1440` → `每 24 小时`
   - 底部 Footer 保持展示 `当前将挂载：{cur.path}`（115 网盘括号附 `(CID: ${cur.externalId})`），确认挂载时将 `root_external_id`、`root_path`、`scan_mode`、`scan_interval_minutes` 一并提交。

#### 2.2.2 编辑挂载策略弹窗（`MountSettingsModal`，`Modal size="sm"`, `420px`）
- 入口：点击 `MountRow` 的「扫描策略」单元格或操作栏 `SlidersHorizontal` 图标按钮打开。
- 内容规格：
  1. **只读挂载摘要槽**（`rounded-lg border border-border-subtle bg-surface-subtle px-3 py-2.5`）：网盘 Provider 徽章 + 网盘名称 + 等宽路径（115 另显 `CID`）。
  2. **默认扫描模式**：`SegmentedControl`（`增量扫描` | `全量扫描`）+ 清晰对比说明卡：
     - `增量扫描`：`依据目录修改时间（remote_mtime）跳过未变动目录与未变更文件，显著降低 115 / OpenList 接口限流风险（推荐日常使用）。`
     - `全量扫描`：`忽略目录跳过缓存，完整递归遍历该挂载下全部目录与文件，适用于排查漏扫或目录元信息异常。`
  3. **定时自动扫描周期**：`Select`（`仅手动` / `每 15 分钟` / `每 30 分钟` / `每 1 小时` / `每 6 小时` / `每 24 小时`）；当选择非 `0` 且已有下次调度时间时，下方以等宽弱化文案展示 `下次预计扫描：2026-12-29 18:30`。
- Footer：`取消` + 主按钮 `保存策略`（调用 `PATCH /api/admin/mounts/{mount_id}`）。

#### 2.2.3 挂载行（`MountRow`）与扫描任务状态升级

```text
| 所属网盘              | 远端路径           | 扫描策略          | 扫描状态与进度                                           | 操作                     |
|-----------------------|--------------------|-------------------|----------------------------------------------------------|--------------------------|
| [115] 我的 115 主盘   | /电影/4K原盘       | [增量] ⏱ 每 1 小时 | [● 已完成] [定时] 12 分钟前                              | [立即扫描] [⚙] [⛓]      |
|                       |                    |                   | 扫描 14 目录 · 跳过 9 目录 · +2 新增 · ~0 更新 · 1.8s    |                          |
| [OpenList] 家庭主库   | /Media/Movies      | [全量] 仅手动      | [● 扫描中...] [手动] 已扫 8 · 跳过 0 · +4 新增           | [扫描中...] [⚙] [⛓]     |
|                       |                    |                   | ━━━━━━━━━━░░░░░░░░░░░░░░░░ (2px Emerald 进度条)          |                          |
```

- **表格列优化（5 列，桌面 `1280px` 零横向滚动）**：将原独立「最近扫描」列并入「扫描状态与进度」首行，腾出清晰空间给「扫描策略」列（展开错误行 `<td colSpan={5}>` 保持不变）：
  1. **所属网盘**：Provider 徽章（`OpenList` `info` / `115` `accent` / `Mock` `mono`）+ 网盘名称。
  2. **远端路径**：等宽截断路径；`115_open` 挂载悬停 Tooltip 显示 `${mount.root_path} (CID: ${mount.root_external_id})`。
  3. **扫描策略**（可点击打开 `MountSettingsModal`，带 `hover:bg-surface-hover` 轻交互反馈）：
     - 第一行：`<Badge variant="mono">{mount.scan_mode === 'full' ? '全量' : '增量'}</Badge>`
     - 第二行（或同行折行）：定时周期标签——`scan_interval_minutes > 0` 时显示 `<Clock className="h-3 w-3 text-accent-text" /> 每 1 小时`（`text-ink-secondary`）；为 `0` 时显示弱化 `仅手动`（`text-ink-muted`）。
  4. **扫描状态与进度**：
     - **触发来源徽章**（位于状态徽章紧右侧）：
       - `trigger_source === 'scheduled'` → `<Badge variant="info"><CalendarClock className="h-3 w-3" /> 定时</Badge>`
       - `trigger_source === 'manual'` → `<Badge variant="neutral">手动</Badge>`
     - **相对时间**：紧跟来源徽章展示 `12 分钟前`（Tooltip 精确时间）。
     - **第二行等宽计数（`tabular-nums`）**：
       - 运行中：`已扫 {scanned_dirs} 目录 · 跳过 {skipped_dirs} 目录 · +{added_files} 新增 · ~{updated_files} 更新` + `2px` 祖母绿动态进度条。
       - 已完成：`{scanned_dirs} 目录 · 跳过 {skipped_dirs} · +{added_files} 新增 · ~{updated_files} 更新 · {elapsed}`（当 `skipped_dirs > 0` 时，以 `text-accent-text` 或清晰的 `FastForward` 微图标凸显增量跳过收益）。
       - 失败：保留原有 `查看错误` 折叠展开行 + 一键复制按钮。
  5. **操作**：`立即扫描`（`secondary sm`，按当前挂载默认 `scan_mode` 启动）+ `策略设置`（`ghost icon-sm`，`SlidersHorizontal`）+ `解绑`（`ghost icon-sm`，`Unlink`）。
- **仪表盘 `RecentScansTable` 同步**：状态列在状态徽章旁附极简触发来源标（`定时` 蓝点微标 / `手动` 省略或中性微标），计数列悬停 Tooltip 完整列出 `扫描 X 目录 · 增量跳过 Y 目录 · 新增 +A · 更新 ~U`，不破坏总览首屏紧凑宽度。

---

## 3. Phase 3 增量界面设计

### 3.1 系统设置（`/console/settings`）—— 「元数据刮削配置（TMDB & LLM）」区块

沿用 `SettingsPage.tsx` 单栏专注表单流（`max-w-[780px] space-y-5 pb-20`），新增区块插入在 **「卡片 2：302 播放与直链缓存策略」** 与 **「卡片 5：运行环境与持久化存储」** 之间，所有新增表单字段无缝接入底部的 **Dirty-State 吸底保存条**（仅在有改动时浮现「保存设置」与「放弃修改」）。

在两张新卡片上方放置轻量分组标题行（`pt-2`）：
- 主标签：`元数据刮削配置（TMDB & LLM）`（`13px font-semibold text-ink-primary`）
- 副标签：`三层漏斗架构：第一层 NFO / 规则 → 第二层轻量 LLM 兜底 → 第三层 TMDB 官方元数据与代理海报`（`12px text-ink-muted`）

#### 3.1.1 卡片 3：TMDB 元数据刮削配置

```text
┌─────────────────────────────────────────────────────────────────────────┐
│ TMDB 元数据刮削                                              [● 已启用] │
│ 对接 TMDB API v3 拉取中文片名、剧情简介、演职员、分级与代理缓存海报。   │
├─────────────────────────────────────────────────────────────────────────┤
│ 启用 TMDB 元数据刮削                                              [●══] │
│ 开启后支持手动/批量刮削，并可在入库扫描后自动补全官方元数据。           │
│ ─────────────────────────────────────────────────────────────────────── │
│ 认证方式                                                                │
│ [ Read Access Token (推荐) | API Key (v3) ]                             │
│                                                                         │
│ TMDB Read Access Token (v4 Bearer) *                                    │
│ [ 已保存（••••••••7a9c），留空则保留原密文                         👁 ] │
│ 凭据采用 Fernet 加密存储，接口永不下发明文。                            │
│                                                                         │
│ 首选元数据语言                        英文简介回退                      │
│ [ 简体中文 (zh-CN)               ▾ ]  缺少中文简介时回退 en-US    [●══] │
│                                                                         │
│ 扫描入库后自动刮削                                                [●══] │
│ 扫描新增条目后在后台异步排队刮削，不阻塞网盘入库速度。                  │
│ ─────────────────────────────────────────────────────────────────────── │
│ [⚡ 测试 TMDB 连接]   ✓ TMDB 连通正常 · 响应 142ms · API 校验通过       │
└─────────────────────────────────────────────────────────────────────────┘
```

- **字段规格与安全约束**：
  1. `启用 TMDB 元数据刮削`（`tmdb_enabled`）：`Switch`。关闭时，下方字段区附加 `opacity-65` 视觉弱化但仍可预览脱敏状态与编辑，避免误操作丢失配置感。
  2. `认证方式`（`tmdb_auth_mode`）：`SegmentedControl` —— `Read Access Token (推荐)`（`'bearer'`） | `API Key (v3)`（`'api_key'`）。
  3. `TMDB 凭据输入`（`tmdb_credential`）：`Input type="password" mono`（自带显隐眼睛按钮）。
     - 若后端返回 `tmdb_has_credential === true`，Placeholder 显示 `已保存（${data.tmdb_credential_mask || '••••••••'}），留空则保留原密文`；**留空保存绝不清空后端原密文**。
     - 仅当用户输入非空字符串时标记 `isDirty`，保存成功后自动重置输入框为空字符串（`""`）防止明文滞留内存。
  4. `首选元数据语言`（`tmdb_language`）：`Select`，预设选项：
     - `'zh-CN'` → `简体中文 (zh-CN)`（默认）
     - `'en-US'` → `English (en-US)`
     - `'ja-JP'` → `日本語 (ja-JP)`
  5. `英文简介回退`（`tmdb_fallback_en`）：`Switch`（默认开），描述 `当首选语言暂无剧情简介（Overview）时，自动回退拉取 en-US 简介补全`。
  6. `扫描入库后自动刮削`（`auto_scrape_on_scan`）：`Switch`（默认关或按用户意愿开启），描述 `目录扫描新增逻辑条目后自动后台异步触发刮削，不阻塞入库流程`。
  7. **一键「测试 TMDB 连接」**：
     - `Button variant="secondary" size="sm" loading={testingTmdb} icon={<PlugZap />}`，调用 `POST /api/admin/settings/test-tmdb`。
     - **支持未保存直测**：携带当前表单的 `auth_mode`、`language` 及输入框内的 `credential`（若留空则由后端复用已加密保存的凭据）。
     - 内联结果反馈条（同 `DriveCard` 样式，带 `animate-fade-in`）：
       - 成功：`✓ 连通正常 · 142ms · TMDB 配置接口校验通过`
       - 失败：`✕ HTTP 401：凭据无效，请核对认证方式与 Token / Key`

#### 3.1.2 卡片 4：轻量 LLM 兜底识别配置（OpenAI 兼容）

```text
┌─────────────────────────────────────────────────────────────────────────┐
│ 轻量 LLM 兜底识别（OpenAI 兼容）                             [可选增强] │
│ 兼容 OpenAI Chat Completions 协议（GPT-4o-mini / DeepSeek / Ollama）。  │
├─────────────────────────────────────────────────────────────────────────┤
│ ┌─────────────────────────────────────────────────────────────────────┐ │
│ │ [✦] 省 Token 触发机制：仅在第一层 NFO / 文件名规则与 guessit 无法   │ │
│ │     匹配 TMDB 时，按目录粒度调用一次 LLM 提取标准片名并写入目录级   │ │
│ │     缓存（scrape_directory_cache），常规规范命名零 Token 消耗。     │ │
│ └─────────────────────────────────────────────────────────────────────┘ │
│                                                                         │
│ 启用 LLM 兜底识别                                                 [══○] │
│ 对命名不规范、含大量字幕组标签的杂乱目录启用智能片名提取。              │
│ ─────────────────────────────────────────────────────────────────────── │
│ API Base URL                                                            │
│ [ https://api.example.com/v1                                          ] │
│ 兼容标准 OpenAI /v1 端点，提交前自动去除末尾 /。                        │
│                                                                         │
│ API Key                                                                 │
│ [ 已保存（••••••••9f1e），留空则保留原密文                         👁 ] │
│                                                                         │
│ Model 名称                                                              │
│ [ gpt-4o-mini                                                         ] │
│ 推荐轻量高性价比模型，如 gpt-4o-mini、deepseek-chat。                   │
│ ─────────────────────────────────────────────────────────────────────── │
│ [⚡ 测试 LLM 连接]    ✓ 模型可用 · 418ms · gpt-4o-mini 探活正常         │
└─────────────────────────────────────────────────────────────────────────┘
```

- **字段规格与校验**：
  1. **省 Token 机制说明槽**：固定置顶于卡片内容区（`rounded-lg border border-border-subtle bg-surface-subtle px-3.5 py-2.5`），使用 `Sparkles`（`text-accent-text`）强调“仅第一层失败时触发 + 目录级缓存复用”。
  2. `启用 LLM 兜底识别`（`llm_enabled`）：`Switch`，默认关闭。
  3. `API Base URL`（`llm_base_url`）：`Input mono`，Placeholder `https://api.example.com/v1`；当 `llm_enabled === true` 时强校验以 `http://` 或 `https://` 开头，提交前去尾 `/`。
  4. `API Key`（`llm_api_key`）：`Input type="password" mono`，严格脱敏，留空保留库内原密文（支持本地免密 Ollama 场景，允许显式留空）。
  5. `Model 名称`（`llm_model`）：`Input mono`，Placeholder `gpt-4o-mini`（提示可填 `deepseek-chat` 等）；开启 LLM 时必填。
  6. **一键「测试 LLM 连接」**：
     - `Button variant="secondary" size="sm" loading={testingLlm} icon={<PlugZap />}`，调用 `POST /api/admin/settings/test-llm`（支持未保存直测与复用已存 Key）。
     - 内联延时与结果反馈条样式与 TMDB 测试完全一致。

---

### 3.2 媒体库卡片（`/console/libraries`）—— 批量刮削触发与进度反馈

- **`LibraryCard` 头部操作栏升级**：
  - 按钮顺序：`挂载目录` · `扫描此库` · **`刮削元数据`**（新增） · `编辑` · `删除`。
  - 新增按钮规格：`Button variant="secondary" size="sm" icon={<Sparkles className="h-3.5 w-3.5" />} loading={libraryScraping} disabled={library.item_count === 0}` → 文案 `刮削元数据`（运行中为 `刮削中...`）。
  - **交互与边界处理**：
    - 默认仅对库内 **`metadata_locked === false`** 且待刮削/未命中 TMDB 的逻辑条目执行后台批量异步刮削（请求 `POST /api/admin/libraries/{id}/scrape`）。
    - 若后端因未启用/未配置 TMDB 返回 `400`，弹出 `warning` Toast：`尚未启用 TMDB 刮削，请先前往「系统设置」完成配置`。
- **卡片内联刮削进度 Banner（仅该库有活跃 `pending | running` 刮削任务时展开）**：
  - 位置：紧贴 `LibraryCard` 头部下方、挂载表上方（`border-b border-border-subtle bg-accent-soft/40 px-5 py-2.5`）。
  - 内容：
    - 顶行：`Sparkles` 图标 + `正在批量刮削未锁定条目...` + 等宽实时计数 `已处理 18 / 42 · 成功 15 · 跳过锁定 4 · 失败 1` + 右侧百分比 `43%`（`tabular-nums`）。
    - 底行：`2px` 进度条（`total_items > 0` 时渲染确定宽度 `style={{ width: `${pct}%` }}`，否则使用 `animate-indeterminate`）。
  - **轮询与终态刷新**：与 `scan-tasks` 一致，存在活跃 `scrape-tasks` 时以 `1500ms` 轮询 `GET /api/admin/scrape-tasks?active_only=true`；任务结束自动停止轮询，刷新 `['libraries']`、`['media']`、`['media-detail']`、`['dashboard']` 并弹出结果 Toast：
    - 全部成功：`「4K 电影库」元数据刮削完成：成功 38 项，跳过锁定 4 项`
    - 含失败项（`warning`）：`「4K 电影库」刮削完成：成功 35 项，失败 3 项（前往「片库检视」筛选失败项可手动纠偏）`

---

### 3.3 片库检视（`/console/media`）—— 刮削状态筛选与列表徽章

#### 3.3.1 `MediaFilters` 新增刮削状态筛选
- 在「类型分段过滤（全部 / 电影 / 剧集）」与「仅多源聚合」之间插入 **刮削状态下拉选择器**（`w-[138px]`），状态同步至 URL Query `?scrape_status=...`：
  - `''` → `全部刮削状态`
  - `'scraped'` → `已刮削`
  - `'unscraped'` → `未刮削`
  - `'failed'` → `刮削失败`
  - `'locked'` → `已锁定`
- 桌面 `1280px` 布局适配：搜索框宽度微调为 `sm:w-[232px]`，工具栏项间距 `gap-2`，确保 6 个控件在 `1280px` 视窗下依然单行整齐排布，平板/移动端自动平滑折行。
- 空状态判断与「重置筛选」按钮同步涵盖 `scrapeStatus`。

#### 3.3.2 列表行内联 TMDB / 锁定徽章
不新增表格列宽，直接在首列 `影片 / 剧集` 的次行（`ItemId` 截断值右侧，`flex items-center gap-2`）展示高信噪比刮削徽章：

| 条目状态 | 展示样式 | 悬停 Tooltip |
|---|---|---|
| **已刮削 + 已锁定** | `<Badge variant="accent"><Lock className="h-3 w-3" /> TMDB #693134</Badge>` | `元数据已锁定（来源：手动指定），后续扫盘不会覆盖` |
| **已刮削 + 未锁定** | `<Badge variant="mono">TMDB #693134</Badge>` | `匹配来源：TMDB / NFO / LLM` |
| **未刮削** | `<span className="text-[11px] text-ink-muted">未刮削</span>`（极低视觉噪音） | `尚未匹配 TMDB 元数据` |
| **刮削失败** | `<Badge variant="danger" dot>刮削失败</Badge>` | `点击打开详情抽屉查看失败原因或手动指定 TMDB ID` |

---

### 3.4 `MediaDetailDrawer`（`600px`）—— 正式激活底部「TMDB 元数据与纠偏」区

将原 Phase 1 底部虚线只读占位块（`MediaDetailDrawer.tsx:356-384`）全面替换为实线交互运维区块（仅对 `Movie` / `Series` 顶层逻辑条目展示）：

```text
┌─────────────────────────────────────────────────────────────────────────┐
│ TMDB 元数据与纠偏                                          [🔒 已锁定] │
├─────────────────────────────────────────────────────────────────────────┤
│ TMDB ID                    匹配来源                刮削状态             │
│ #693134 [📋] [↗]           [手动指定]              [● 已刮削]           │
├─────────────────────────────────────────────────────────────────────────┤
│ [🔓 解除锁定]                  [↻ 重新自动刮削] [🔍 手动指定 / 搜索 TMDB]│
└─────────────────────────────────────────────────────────────────────────┘
```

- **区块容器**：`rounded-lg border border-border-default bg-surface-subtle/60 p-4 space-y-3.5`。
- **头部行**：左侧标题 `TMDB 元数据与纠偏`（`13.5px font-semibold text-ink-primary`）；右侧锁定状态徽章：
  - `metadata_locked === true` → `<Badge variant="accent"><Lock className="h-3 w-3" /> 已锁定</Badge>`
  - `metadata_locked === false` → `<Badge variant="neutral">未锁定</Badge>`
- **3 列事实网格（`grid-cols-1 gap-3 sm:grid-cols-3`）**：
  1. `TMDB ID`：有值时展示等宽 `#693134` + `CopyButton size="xs"` + 外链图标按钮（`href="https://www.themoviedb.org/${item_type === 'Series' ? 'tv' : 'movie'}/${tmdb_id}"`，`target="_blank" rel="noopener noreferrer"`，方便核对）；无值展示 `未刮削`。
  2. `匹配来源（match_source）`：统一映射为清晰中文徽章：
     - `'nfo'` → `<Badge variant="info">NFO 文件</Badge>`
     - `'rule'` / `'filename'` → `<Badge variant="neutral">文件名规则</Badge>`
     - `'llm'` → `<Badge variant="accent">LLM 兜底</Badge>`
     - `'tmdb'` → `<Badge variant="ok">TMDB 检索</Badge>`
     - `'manual'` → `<Badge variant="warn">手动指定</Badge>`
  3. `刮削状态`：`已刮削`（`ok`） / `未刮削`（`neutral`） / `刮削失败`（`danger`）。
- **失败原因提示条（仅 `scrape_status === 'failed'` 且 `scrape_error` 非空时渲染）**：紧凑红色槽展示脱敏错误原因（如 `TMDB 未找到匹配片名`）。
- **操作栏（`border-t border-border-subtle pt-3 flex flex-wrap items-center justify-between gap-2`）**：
  - 左侧：当 `metadata_locked === true` 时显示 `Button variant="ghost" size="sm" icon={<Unlock />}` → `解除锁定`（调用 `PATCH /api/admin/media/{id}` `{ metadata_locked: false }`）；未锁定时可显示 `锁定元数据` 快捷切换。
  - 右侧：
    1. `重新自动刮削`（`Button variant="secondary" size="sm" icon={<RefreshCw />} loading={rescraping}`）：
       - 未锁定时直接调用 `POST /api/admin/media/{id}/scrape`。
       - **已锁定保护**：点击后弹出 `ConfirmDialog`（「当前条目元数据已锁定，继续操作将解除锁定并重新自动刮削，是否继续？」），确认后携带 `{ force: true }` 执行，严防误覆盖精修数据。
    2. `手动指定 / 搜索 TMDB`（`Button variant="primary" size="sm" icon={<Search />}`）：打开 `TmdbOverrideModal`。

---

### 3.5 TMDB 在线搜索与纠偏弹窗（`TmdbOverrideModal`，`Modal size="lg"`, `640px`）

```text
+--------------------------------------------------------------------------+
| 手动指定 / 搜索 TMDB 元数据                                          [✕] |
| 当前条目：沙丘2 (2024) · Movie · ItemId e4a9b102…7a1c                    |
+--------------------------------------------------------------------------+
| [ 在线搜索 TMDB | 直接输入 TMDB ID ]                                     |
|                                                                          |
| [ 沙丘2                                  ] [ 2024 ] [🔍 搜索]            |
|                                                                          |
| ┌──────────────────────────────────────────────────────────────────────┐ |
| │ [海报]  沙丘2  2024                                            (●)   │ |
| │ 44×66   Dune: Part Two · [TMDB #693134] · ★ 8.2                      │ |
| │         保罗·厄崔迪与契妮和弗雷曼人联手，对毁灭他家族的阴谋者展开…    │ |
| ├──────────────────────────────────────────────────────────────────────┤ |
| │ [海报]  沙丘  2021                                             ( )   │ |
| │ 44×66   Dune · [TMDB #438631] · ★ 7.8                                │ |
| │         天赋异禀的少年保罗·厄崔迪被命运指引，前往宇宙中最危险的星球…  │ |
| └──────────────────────────────────────────────────────────────────────┘ |
|                                                                          |
| 锁定元数据（后续扫盘不覆盖）                                      [●══]  |
| 开启后该条目的片名、海报与 TMDB 绑定将被锁定，增量扫描与批量刮削不覆盖。 |
|                                                                          |
| ┌──────────────────────────────────────────────────────────────────────┐ |
| │ [⑂] 安心提示：若库内已存在相同 TMDB ID 的逻辑条目，系统将自动合并    │ |
| │     全部物理文件源并完整保留所有用户的播放进度与收藏，不会丢失记录。 │ |
| └──────────────────────────────────────────────────────────────────────┘ |
+--------------------------------------------------------------------------+
| 已选：沙丘2 (2024) · TMDB #693134             [取消] [应用并更新元数据]  |
+--------------------------------------------------------------------------+
```

#### 双模式交互细节
1. **Tab 1：`在线搜索 TMDB`（默认）**：
   - **搜索栏**：
     - 片名输入框（`flex-1`，默认预填 `item.title`，支持 `Enter` 触发检索）。
     - 年份输入框（`w-[92px] mono`，默认预填 `item.year ?? ''`，4 位数字可选）。
     - `搜索` 按钮（`variant="secondary"`，检索中 `loading`）。
     - 打开弹窗且存在预填标题时**自动执行首次检索**（加载态展示 4 条 `Skeleton` 候选行）。
   - **候选结果列表（`h-[280px] overflow-y-auto rounded-lg border border-border-default bg-surface divide-y divide-border-subtle`）**：
     - 单选选中（支持鼠标点击与键盘 `↑ / ↓` 切换），选中行高亮 `bg-accent-soft/60 ring-1 ring-inset ring-accent-border`。
     - 每条候选展示：`44×66px` 缩略海报 + 中文/首选标题 + 年份 + 原名（与标题不同时显示）+ `<Badge variant="mono">TMDB #{tmdb_id}</Badge>` + 评分（`★ 8.2`）+ 两行截断简介（`line-clamp-2`）。
     - **海报代理合规加载（`<TmdbCandidatePoster />`）**：由于 `/api/admin/*` 严格要求 Header 携带 Admin Token（禁止 URL Query `api_key`），候选缩略图通过受鉴权 `fetch(poster_proxy_url, { headers: adminAuthHeaders })` 获取 Blob 并转为 `URL.createObjectURL` 渲染（卸载时 `URL.revokeObjectURL` 释放内存），加载中呈弱化占位框，无图/失败优雅回退类型图标占位，**绝不直连 `image.tmdb.org`**。
2. **Tab 2：`直接输入 TMDB ID`**：
   - 单行等宽输入（`Input mono`）：支持直接粘贴纯数字 ID（如 `693134`），**并内置智能容错解析**——若用户粘贴整段 TMDB 网页链接（如 `https://www.themoviedb.org/movie/693134-dune-part-two`），自动提取其中的正整数 `693134` 并给出轻提示。
   - 右侧附 `预览校验` 按钮（调用 `GET /api/admin/tmdb/item/{media_type}/{tmdb_id}`），校验后在下方单张预览卡展示对应的海报、标题、年份与简介，避免贴错 ID。
3. **锁定开关与自动合并安心提示**：
   - `Switch`：`锁定元数据（后续扫盘不覆盖）`，**默认 `true`**。
   - 安心提示条（`rounded-lg border border-accent-border/60 bg-accent-soft/40 px-3.5 py-2.5` + `GitMerge` 图标）：明确传达单事务合并物理源并保留所有用户播放进度/收藏。
4. **提交后的合并重定向防 404 处理（关键前端约束）**：
   - 点击「应用并更新元数据」调用 `POST /api/admin/media/{item_id}/tmdb-override`。
   - 响应返回 `{ item, merged, winner_item_id, merged_from_item_id }`：
     - **无论是否发生合并**，调用父组件回调 `onApplied(res.winner_item_id)` 将 `MediaPage` 的 `selectedItemId` 更新为 `res.winner_item_id`（若触发重复项合并且原 `item_id` 作为 `loser` 被清理，抽屉无缝切至胜出条目 `winner_item_id`，绝不触发 `404` 报错！）。
     - 同步写入/失效查询缓存：`setQueryData(['media-detail', res.winner_item_id], res.item)` 并 `invalidateQueries(['media'])`、`invalidateQueries(['libraries'])`、`invalidateQueries(['dashboard'])`。
     - Toast 提示：
       - 未合并：`已更新元数据：${res.item.title} (TMDB #${res.item.tmdb_id})`
       - 已合并：`已与库内已有「${res.item.title}」自动合并，物理源与全部播放进度均已保留`

---

## 4. 前端工程文件增量清单、状态管理与无障碍补充

### 4.1 `web/src/` 文件变更范围

```text
web/src/
├── types/
│   └── admin.ts                                # [修改] 增量扩展 P2/P3 接口类型定义
├── features/
│   ├── dashboard/
│   │   ├── DashboardPage.tsx                   # [修改] 移除 Phase 2 占位行，适配 115 状态点与 AppID 掩码
│   │   └── RecentScansTable.tsx                # [修改] 展示触发来源微标与 skipped_dirs Tooltip
│   ├── drives/
│   │   ├── DrivesPage.tsx                      # [修改] 页头双入口、接入 Drive115AuthModal（新建+续期）
│   │   ├── DriveCard.tsx                       # [修改] 115 专属元数据、3 态授权徽章与「重新扫码」按钮
│   │   ├── Drive115PlaceholderCard.tsx         # [升级] 升级为可交互引导卡 Drive115AddCard（可原文件重构或重命名）
│   │   ├── Drive115AuthModal.tsx               # [新增] 115 PKCE 双步扫码弹窗与轮询状态机
│   │   └── DriveFormDrawer.tsx                 # [修改] 兼容 115 网盘编辑分支（名称/QPS 0.5–3.0/启停）
│   ├── libraries/
│   │   ├── LibrariesPage.tsx                   # [修改] 接入批量刮削轮询、MountSettingsModal 与扩展挂载提交
│   │   ├── LibraryCard.tsx                     # [修改] 新增「刮削元数据」按钮与内联批量刮削进度 Banner
│   │   ├── MountRow.tsx                        # [修改] 扫描策略列、触发来源徽章与 skipped_dirs 展示
│   │   ├── MountSettingsModal.tsx              # [新增] 编辑已有挂载扫描模式与定时周期弹窗
│   │   └── RemoteDirectoryPickerModal.tsx      # [修改] 显式 cid/path 导航栈、115 错误引导与内嵌扫描策略栏
│   ├── media/
│   │   ├── MediaPage.tsx                       # [修改] scrape_status URL 筛选、TMDB/锁定行内徽章、合并 winner 切换
│   │   ├── MediaFilters.tsx                    # [修改] 新增刮削状态下拉筛选
│   │   ├── MediaDetailDrawer.tsx               # [修改] 正式激活底部「TMDB 元数据与纠偏」交互区块
│   │   ├── TmdbOverrideModal.tsx               # [新增] TMDB 在线搜索与手动 ID 纠偏弹窗
│   │   └── TmdbCandidatePoster.tsx             # [新增] 带 Admin Token 的服务端代理缩略海报组件（自动 revokeObjectURL）
│   └── settings/
│       └── SettingsPage.tsx                    # [修改] 新增 TMDB & LLM 配置卡片、一键测试连接与脏状态联动
```

### 4.2 TanStack Query 缓存与轮询增量策略

| `queryKey` | 轮询 / 缓存策略 | 触发失效的变更操作 |
|---|---|---|
| `['drive-115-auth', sessionId]` | 仅 Modal 打开且处于 `waiting \| scanned` 时 `refetchInterval: 2000`；终态/关闭立停 | 授权成功后失效 `['drives']`、`['dashboard']` |
| `['drive-browse', driveId, externalId, path]` | `staleTime: 10_000`，`retry: 0` | 切换网盘或点击刷新按钮 |
| `['scrape-tasks']` | 存在 `pending \| running` 任务时 `refetchInterval: 1500`；全终态停止 | 终态后失效 `['libraries']`、`['media']`、`['media-detail']`、`['dashboard']` |
| `['tmdb-search', mediaType, q, year]` | 显式点击搜索或初始预填触发，`staleTime: 60_000`，`retry: 0` | — |

### 4.3 无障碍（a11y）与键盘交互补充
- `Drive115AuthModal`：扫码状态区标注 `role="status" aria-live="polite"`，状态由 `waiting` 切至 `scanned` / `authorized` / `expired` 时读屏器即时播报；倒计时单独置 `aria-live="off"` 避免每秒打断播报。
- `RemoteDirectoryPickerModal`：保留 `↑ / ↓`、`Enter`、`Backspace`、`Escape` 键盘导航，115 模式下 `Backspace` 直接弹出导航栈顶返回上一级 `cid`。
- `TmdbOverrideModal`：候选列表设为 `role="listbox"`，支持 `↑ / ↓` 移动选中、`Enter` 聚焦确认；海报预览图使用规范 `alt={candidate.title}`。

---

## 5. Phase 2 & Phase 3 `/api/admin/*` 接口契约增补建议

> 以下契约严格遵循 [ADMIN_API_CONTRACT.md](./ADMIN_API_CONTRACT.md) 规范：除 `/health` 及登录公开端点外，**全部端点强制 `require_admin` Header 鉴权（`Authorization: Bearer <token>` 或 `X-Admin-Token`，严禁 URL Query `api_key`）**；时间字段统一 ISO-8601 UTC 字符串；时长/进度统一 `.NET Ticks` 整数。

### 5.1 网盘模型扩展（Phase 2）

#### `DriveItem` 扩展字段（向后兼容）
```json
{
  "id": "...",
  "name": "我的 115 主盘",
  "provider_type": "115_open",
  "base_url": "",
  "public_base_url": null,
  "auth_mode": "pkce_oauth",
  "has_credentials": true,
  "credential_mask": "••••8b2f",
  "app_id_mask": "1001••••4821",
  "auth_status": "authorized",
  "token_expires_at": "2027-01-26T12:00:00Z",
  "username_hint": null,
  "rate_limit_qps": 1.0,
  "is_enabled": true,
  "mount_count": 2,
  "created_at": "2026-12-29T12:00:00Z",
  "updated_at": "2026-12-29T12:00:00Z"
}
```
- `auth_mode` 枚举扩展：`"mock" | "token" | "password" | "pkce_oauth"`。
- `app_id_mask`、`auth_status`（`"authorized" | "expiring_soon" | "reauth_required" | null`）、`token_expires_at`（ISO-8601 UTC 或 `null`）在 OpenList / Mock 网盘中统一返回 `null`。
- `DashboardDriveItem` 同步增补 `app_id_mask` 与 `auth_status`。
- `PUT /api/admin/drives/{id}` 对 `115_open` 网盘允许更新 `name`、`rate_limit_qps`（服务端强校验 `0.5 <= rate_limit_qps <= 3.0`）与 `is_enabled`。

---

### 5.2 115 开放平台 PKCE 扫码授权（Phase 2 新增）

#### `POST /api/admin/drives/115/auth/start`
启动 PKCE 授权会话并在服务端本地生成 PNG 二维码（新建或续期统一入口）。

Request:
```json
{
  "drive_id": null,
  "name": "我的 115 主盘",
  "app_id": "10019xxxx",
  "rate_limit_qps": 1.0
}
```
> - **新建模式**：`drive_id` 为 `null` / 省略；`name` 与 `app_id` 必填，`rate_limit_qps` 默认 `1.0`（范围 `0.5–3.0`）。
> - **续期模式**：传已有 `drive_id`；`app_id` 留空则复用库内已存 `client_id`，`name` / `rate_limit_qps` 省略则保持原值。

Response (`200 OK`):
```json
{
  "session_id": "a1b2c3d4e5f6...",
  "mode": "create",
  "qr_image_data_url": "data:image/png;base64,iVBORw0KGgo...",
  "expires_at": "2026-12-29T12:05:00Z",
  "poll_interval_ms": 2000
}
```
> **安全铁律**：PKCE `code_verifier`、`uid` 与换取到的 `access_token`/`refresh_token` 严禁返回给前端。

#### `GET /api/admin/drives/115/auth/sessions/{session_id}/status`
轮询当前扫码状态；授权确认后由后端自动完成换 Token、Fernet 加密落盘并返回脱敏 `DriveItem`。

Response (`200 OK`):
```json
{
  "session_id": "a1b2c3d4e5f6...",
  "status": "waiting",
  "message": "等待手机 115 App 扫码",
  "expires_at": "2026-12-29T12:05:00Z",
  "drive": null
}
```
- `status` 枚举：`"waiting" | "scanned" | "authorized" | "expired" | "canceled" | "failed"`。
- 当 `status === "authorized"` 时，`drive` 返回新建或已续期更新的完整 `DriveItem`；会话随即销毁。

#### `DELETE /api/admin/drives/115/auth/sessions/{session_id}`
用户关闭弹窗或返回上一步时主动清理后端临时 PKCE 会话。Response: `{ "ok": true }`。

---

### 5.3 115 目录浏览适配（Phase 2 扩展）

#### `GET /api/admin/drives/{id}/browse?path=/&external_id=0`
- 新增可选查询参数 `external_id`：`115_open` 优先使用 `external_id`（即 `cid`，默认 `"0"`）列举目录；OpenList / Mock 继续使用 `path`。
- Response（向后兼容新增 `external_id` 与 `parent_external_id`）：
```json
{
  "path": "/电影/4K原盘",
  "parent_path": "/电影",
  "external_id": "284910384712",
  "parent_external_id": "284910380001",
  "entries": [
    {
      "name": "2024 院线精选",
      "path": "/电影/4K原盘/2024 院线精选",
      "external_id": "284910399999",
      "is_dir": true,
      "size": 0,
      "modified_at": "2026-12-29T10:00:00Z"
    }
  ]
}
```

---

### 5.4 挂载扫描策略与增量任务扩展（Phase 2 扩展 + 新增）

#### `MountItem` 与 `ScanTaskItem` 扩展字段
- `MountItem` 新增：
  - `"scan_mode": "incremental"`（枚举 `"incremental" | "full"`，默认 `"incremental"`）
  - `"scan_interval_minutes": 60`（枚举 `0 | 15 | 30 | 60 | 360 | 1440`，默认 `0`）
  - `"next_scheduled_scan_at": "2026-12-29T13:00:00Z"`（`scan_interval_minutes === 0` 时为 `null`）
- `ScanTaskItem` 新增：
  - `"scan_mode": "incremental"`（`"incremental" | "full"`）
  - `"trigger_source": "manual"`（`"manual" | "scheduled"`）
  - `"skipped_dirs": 9`（非负整数，默认 `0`）

#### `POST /api/admin/libraries/{id}/mounts`（扩展请求字段）
```json
{
  "drive_account_id": "...",
  "root_external_id": "284910384712",
  "root_path": "/电影/4K原盘",
  "scan_mode": "incremental",
  "scan_interval_minutes": 60
}
```

#### `PATCH /api/admin/mounts/{mount_id}`（新增）
更新已有挂载的默认扫描模式与定时周期，立即重算后台调度器下次触发时间。
```json
{
  "scan_mode": "incremental",
  "scan_interval_minutes": 360
}
```
Response (`200 OK`): `MountItem`

#### `POST /api/admin/mounts/{mount_id}/scan` 与 `POST /api/admin/libraries/{id}/scan`（可选请求体扩展）
- 可不传 Body（沿用各挂载自身 `scan_mode`），也可传 `{ "scan_mode": "full" | "incremental" }` 作为本次手动触发覆盖。

---

### 5.5 系统设置 TMDB & LLM 配置与测试连接（Phase 3 扩展 + 新增）

#### `GET /api/admin/settings`（扩展返回字段，严格脱敏）
```json
{
  "server_id": "32-char-hex",
  "server_name": "CloudEmby",
  "enable_public_users": true,
  "mock_stream_url": "",
  "redirect_cache_ttl": 1200,
  "tmdb_enabled": true,
  "tmdb_auth_mode": "bearer",
  "tmdb_has_credential": true,
  "tmdb_credential_mask": "••••7a9c",
  "tmdb_language": "zh-CN",
  "tmdb_fallback_en": true,
  "auto_scrape_on_scan": false,
  "llm_enabled": false,
  "llm_base_url": "https://api.example.com/v1",
  "llm_has_api_key": true,
  "llm_api_key_mask": "••••9f1e",
  "llm_model": "gpt-4o-mini",
  "version": "0.1.0",
  "db_backend": "sqlite",
  "database_location": "data/cloudemby.db",
  "data_dir": "data",
  "cache_dir": "data/cache"
}
```

#### `PUT /api/admin/settings`（扩展请求字段）
新增以下可选字段（`tmdb_credential` 与 `llm_api_key` 为 `null` / 省略 / 空字符串 `""` 时，后端**保留原有加密密文不变**）：
```json
{
  "server_name": "CloudEmby",
  "enable_public_users": true,
  "mock_stream_url": "",
  "redirect_cache_ttl": 1200,
  "tmdb_enabled": true,
  "tmdb_auth_mode": "bearer",
  "tmdb_credential": null,
  "tmdb_language": "zh-CN",
  "tmdb_fallback_en": true,
  "auto_scrape_on_scan": false,
  "llm_enabled": true,
  "llm_base_url": "https://api.example.com/v1",
  "llm_api_key": null,
  "llm_model": "gpt-4o-mini"
}
```

#### `POST /api/admin/settings/test-tmdb`（新增）
支持未保存表单直测；`credential` 为空时复用后端已加密保存的 TMDB 凭据。
- Request: `{ "auth_mode": "bearer", "credential": null, "language": "zh-CN" }`
- Response (`200 OK`): `{ "ok": true, "latency_ms": 142, "message": "TMDB v3 配置接口校验通过" }`

#### `POST /api/admin/settings/test-llm`（新增）
支持未保存表单直测；`api_key` 为空时复用后端已加密保存的 LLM Key。
- Request: `{ "base_url": "https://api.example.com/v1", "api_key": null, "model": "gpt-4o-mini" }`
- Response (`200 OK`): `{ "ok": true, "latency_ms": 418, "message": "模型 gpt-4o-mini 探活成功" }`

---

### 5.6 媒体库批量刮削与刮削任务轮询（Phase 3 新增）

#### `ScrapeTaskItem` 结构
```json
{
  "id": "...",
  "library_id": "...",
  "library_name": "4K 电影库",
  "status": "running",
  "total_items": 42,
  "processed_items": 18,
  "succeeded_items": 15,
  "failed_items": 1,
  "skipped_locked_items": 2,
  "error_message": null,
  "started_at": "2026-12-29T12:00:00Z",
  "finished_at": null
}
```

- `POST /api/admin/libraries/{library_id}/scrape`
  - Request（可选）: `{ "force": false }`（默认仅刮削未锁定且未刮削/失败项；若未启用 TMDB 返回 `400`）
  - Response (`200 OK` / `202 Accepted`): `ScrapeTaskItem`
- `GET /api/admin/scrape-tasks?active_only=false&limit=20` → `{ "items": ScrapeTaskItem[] }`
- `GET /api/admin/scrape-tasks/{task_id}` → `ScrapeTaskItem`

---

### 5.7 片库刮削筛选、单条重刮、锁定开关、TMDB 代理检索与手动纠偏（Phase 3 扩展 + 新增）

#### `GET /api/admin/media`（扩展查询参数与列表项字段）
- 新增查询参数：`scrape_status`（`"" | "scraped" | "unscraped" | "failed" | "locked"`）。
- `MediaSummaryItem` 与 `MediaDetailItem` 新增字段：
  - `"metadata_locked": false`（`boolean`）
  - `"scrape_status": "scraped"`（枚举 `"scraped" | "unscraped" | "failed"`）
  - `"scrape_error": null`（`string | null`，记录最近一次刮削失败的脱敏原因）
  - `"match_source"` 值域扩展：`"filename" | "nfo" | "rule" | "llm" | "tmdb" | "manual"`  
    > **后端迁移提醒**：`src/cloudemby/db/models/media.py` 现有 `CheckConstraint` 仅含 `('filename', 'nfo', 'tmdb', 'manual')`，Phase 3 Alembic 迁移须同步放宽加入 `'rule'` 与 `'llm'`。

#### `PATCH /api/admin/media/{item_id}`（新增）
轻量切换逻辑条目元数据锁定状态，不触发外部网络请求。
- Request: `{ "metadata_locked": true }`
- Response (`200 OK`): `MediaDetailItem`

#### `POST /api/admin/media/{item_id}/scrape`（新增）
对单个顶层逻辑条目（`Movie` / `Series`）执行重新自动刮削。
- Request: `{ "force": false }`（若条目 `metadata_locked === true` 且 `force === false`，返回 `409 Conflict` 提示已锁定；确认后传 `force: true` 解锁并重刮）
- Response (`200 OK`):
```json
{
  "item": { "...MediaDetailItem..." },
  "merged": false,
  "winner_item_id": "e4a9b102...",
  "merged_from_item_id": null
}
```

#### `GET /api/admin/tmdb/search?q=沙丘2&year=2024&media_type=movie`（新增）
后端代查 TMDB 在线候选（`media_type` 枚举 `"movie" | "tv"`，`year` 可选）。
- Response (`200 OK`):
```json
{
  "results": [
    {
      "tmdb_id": 693134,
      "media_type": "movie",
      "title": "沙丘2",
      "original_title": "Dune: Part Two",
      "year": 2024,
      "overview": "保罗·厄崔迪与契妮和弗雷曼人联手...",
      "vote_average": 8.2,
      "poster_proxy_url": "/api/admin/tmdb/image?path=%2F1pdfLvkbY9ohJlCjQH2CZjjYVvJ.jpg&size=w185"
    }
  ]
}
```

#### `GET /api/admin/tmdb/item/{media_type}/{tmdb_id}`（新增，可选预览校验）
供「直接输入 TMDB ID」模式预览单条 TMDB 信息，返回与 `results[]` 同构的单条候选对象。

#### `GET /api/admin/tmdb/image?path=/xxx.jpg&size=w185`（新增，受鉴权缩略图代理）
- 严格校验 `require_admin` Header 鉴权（由前端 `<TmdbCandidatePoster />` 使用 `fetch` + Bearer Token 转 ObjectURL 渲染，绝不走 URL `api_key`）。
- 严格校验 `path` 正则 `^/[A-Za-z0-9_.-]+\.(jpg|jpeg|png|webp)$` 与 `size` 白名单 `("w92", "w185", "w342")`，复用服务端图片代理与磁盘缓存，响应带 `X-Content-Type-Options: nosniff`。

#### `POST /api/admin/media/{item_id}/tmdb-override`（新增）
手动指定 TMDB ID，拉取元数据与代理海报，更新目录级缓存（`source = 'manual'`），并在同库存在相同 `tmdb_id` 时单事务执行 `merge_media_items` 合并物理源与 `user_play_states`。
- Request:
```json
{
  "tmdb_id": 693134,
  "lock_metadata": true
}
```
- Response (`200 OK`):
```json
{
  "item": { "...MediaDetailItem..." },
  "merged": true,
  "winner_item_id": "a1b2c3d4...",
  "merged_from_item_id": "e4a9b102..."
}
```

---

## 6. Phase 2 & Phase 3 界面走查与验收清单

1. **115 二维码暗黑模式实测**：在 `[data-theme="dark"]` 与 `[data-theme="light"]` 下核验 `Drive115AuthModal` 二维码均具备 `bg-white p-4` 纯白静音区，手机 115 App 可 1 秒扫码；倒计时归零自动切换过期态且停止轮询。
2. **凭证绝对零泄露**：DOM、网络响应、Tooltip 与截图中均不出现明文 115 `access_token` / `refresh_token` / 完整 `AppID`、TMDB 凭据或 LLM `API Key`；设置页保存后密码框立即清空回显脱敏占位符。
3. **115 目录逐层钻取与返回**：在 `RemoteDirectoryPickerModal` 选中 `115_open` 网盘，验证根目录 `cid="0"` 显示 `/`、连续钻取 3 层子目录、点击任意面包屑与 `Backspace` 均精确传递对应 `cid`。
4. **增量与定时可观测性**：新建/编辑挂载支持切换 `全量扫描 / 增量扫描` 与 6 档定时周期；任务列表与挂载行清晰展示 `手动 / 定时` 徽章与 `skipped_dirs` 跳过计数。
5. **刮削与合并零破坏**：验证 `SettingsPage` TMDB & LLM 均可未保存直测连接；`LibrariesPage` 批量刮削仅处理未锁定项并实时展示进度条；`TmdbOverrideModal` 候选海报经代理加载不直连外网；触发同库重复 TMDB 合并后抽屉无缝跳转 `winner_item_id` 且播放进度与多物理源完整保留。
6. **响应式与双主题一致**：在 `1280×820`、`1440×900` 与 `390×844` 视窗下核验 `MediaFilters`、`MountRow`、`DriveCard` 与各新建弹窗无横向溢出或文字裁切。
