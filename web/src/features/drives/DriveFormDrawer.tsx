import { useEffect, useRef, useState, type FormEvent } from 'react';
import { CheckCircle2, PlugZap, QrCode, XCircle } from 'lucide-react';
import { api, getErrorMessage } from '../../lib/api-client';
import type {
  BaiduStreamMode,
  DriveCreateRequest,
  DriveItem,
  DriveTestRequest,
  DriveTestResponse,
  DriveUpdateRequest,
} from '../../types/admin';
import { Drawer } from '../../components/ui/Drawer';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Input } from '../../components/ui/Input';
import { SegmentedControl } from '../../components/ui/SegmentedControl';
import { Slider } from '../../components/ui/Slider';
import { Switch } from '../../components/ui/Switch';
import { cn } from '../../lib/cn';

interface DriveFormDrawerProps {
  open: boolean;
  editingDrive: DriveItem | null;
  saving: boolean;
  onClose: () => void;
  onReauth?: (drive: DriveItem) => void;
  onSubmit: (payload: DriveCreateRequest | DriveUpdateRequest, driveId?: string) => Promise<void>;
}

type AuthModeChoice = 'token' | 'password';

interface FieldErrors {
  name?: string;
  base_url?: string;
  public_base_url?: string;
  token?: string;
  username?: string;
  password?: string;
  app_key?: string;
}

const BAIDU_APP_KEY_RE = /^[A-Za-z0-9_-]{1,128}$/;

function normalizeUrl(raw: string): string {
  return raw.trim().replace(/\/+$/, '');
}

function isValidHttpUrl(value: string): boolean {
  try {
    const parsed = new URL(value);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
}

export function DriveFormDrawer({
  open,
  editingDrive,
  saving,
  onClose,
  onReauth,
  onSubmit,
}: DriveFormDrawerProps) {
  const isEditing = Boolean(editingDrive);
  const is115 = editingDrive?.provider_type === '115_open';
  const isBaidu = editingDrive?.provider_type === 'baidu_netdisk';

  const [name, setName] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [publicBaseUrl, setPublicBaseUrl] = useState('');
  const [authMode, setAuthMode] = useState<AuthModeChoice>('token');
  const [token, setToken] = useState('');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [streamMode, setStreamMode] = useState<BaiduStreamMode>('proxy');
  const [accessToken, setAccessToken] = useState('');
  const [refreshToken, setRefreshToken] = useState('');
  const [appKey, setAppKey] = useState('');
  const [secretKey, setSecretKey] = useState('');
  const [rateLimitQps, setRateLimitQps] = useState(2.0);
  const [isEnabled, setIsEnabled] = useState(true);

  const [errors, setErrors] = useState<FieldErrors>({});
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<DriveTestResponse | null>(null);
  const testSeqRef = useRef(0);

  useEffect(() => {
    testSeqRef.current += 1;
    setTesting(false);
    if (!open) {
      // Security: immediately wipe in-memory credentials when drawer closes
      setToken('');
      setPassword('');
      setAccessToken('');
      setRefreshToken('');
      setAppKey('');
      setSecretKey('');
      setTestResult(null);
      setErrors({});
      return;
    }

    if (editingDrive) {
      setName(editingDrive.name);
      setBaseUrl(editingDrive.base_url);
      setPublicBaseUrl(editingDrive.public_base_url ?? '');
      setAuthMode(editingDrive.auth_mode === 'password' ? 'password' : 'token');
      setToken('');
      setUsername(editingDrive.username_hint ?? '');
      setPassword('');
      setStreamMode(editingDrive.stream_mode === 'redirect' ? 'redirect' : 'proxy');
      setAccessToken('');
      setRefreshToken('');
      setAppKey('');
      setSecretKey('');
      setRateLimitQps(
        editingDrive.provider_type === '115_open'
          ? Math.min(3.0, Math.max(0.5, editingDrive.rate_limit_qps))
          : editingDrive.provider_type === 'baidu_netdisk'
            ? Math.min(5.0, Math.max(0.5, editingDrive.rate_limit_qps))
            : editingDrive.rate_limit_qps,
      );
      setIsEnabled(editingDrive.is_enabled);
    } else {
      setName('');
      setBaseUrl('');
      setPublicBaseUrl('');
      setAuthMode('token');
      setToken('');
      setUsername('');
      setPassword('');
      setStreamMode('proxy');
      setAccessToken('');
      setRefreshToken('');
      setAppKey('');
      setSecretKey('');
      setRateLimitQps(2.0);
      setIsEnabled(true);
    }
    setErrors({});
    setTestResult(null);
  }, [open, editingDrive]);

  const validate = (forTest: boolean): boolean => {
    const next: FieldErrors = {};
    if (!forTest && !name.trim()) {
      next.name = '请输入网盘名称';
    }
    if (is115) {
      setErrors(next);
      return Object.keys(next).length === 0;
    }
    if (isBaidu) {
      const trimmedAppKey = appKey.trim();
      if (trimmedAppKey && !BAIDU_APP_KEY_RE.test(trimmedAppKey)) {
        next.app_key = 'AppKey 仅允许字母、数字、下划线与短横线（1–128 位）';
      }
      setErrors(next);
      return Object.keys(next).length === 0;
    }

    const cleanBase = normalizeUrl(baseUrl);
    if (!cleanBase) {
      next.base_url = '请输入 OpenList 服务地址';
    } else if (!isValidHttpUrl(cleanBase)) {
      next.base_url = '服务地址必须以 http:// 或 https:// 开头';
    }

    const cleanPublic = normalizeUrl(publicBaseUrl);
    if (cleanPublic && !isValidHttpUrl(cleanPublic)) {
      next.public_base_url = '公网地址必须以 http:// 或 https:// 开头';
    }

    const canReuseSaved = isEditing && editingDrive?.auth_mode === authMode && editingDrive.has_credentials;

    if (authMode === 'token') {
      if (!token.trim() && !canReuseSaved) {
        next.token = '请输入静态 API Token';
      }
    } else {
      if (!username.trim() && !canReuseSaved) {
        next.username = '请输入用户名';
      }
      if (!password && !canReuseSaved) {
        next.password = '请输入密码';
      }
    }

    setErrors(next);
    return Object.keys(next).length === 0;
  };

  const handleTest = async () => {
    if (!validate(true)) return;
    const seq = ++testSeqRef.current;
    setTesting(true);
    setTestResult(null);
    try {
      if (is115 && editingDrive) {
        const result = await api.drives.testById(editingDrive.id);
        if (seq !== testSeqRef.current) return;
        setTestResult(result);
        return;
      }
      if (isBaidu && editingDrive) {
        const hasNewBaiduCreds = Boolean(
          accessToken.trim() || refreshToken.trim() || appKey.trim() || secretKey.trim(),
        );
        const result = hasNewBaiduCreds
          ? await api.drives.test({
              drive_id: editingDrive.id,
              provider_type: 'baidu_netdisk',
              auth_mode:
                editingDrive.auth_mode === 'baidu_device_oauth'
                  ? 'baidu_device_oauth'
                  : 'baidu_token',
              access_token: accessToken.trim() || null,
              refresh_token: refreshToken.trim() || null,
              app_key: appKey.trim() || null,
              secret_key: secretKey.trim() || null,
              stream_mode: streamMode,
            })
          : await api.drives.testById(editingDrive.id);
        if (seq !== testSeqRef.current) return;
        setTestResult(result);
        return;
      }
      const payload: DriveTestRequest = {
        drive_id: editingDrive?.id,
        provider_type: 'openlist',
        base_url: normalizeUrl(baseUrl),
        public_base_url: normalizeUrl(publicBaseUrl) || null,
        auth_mode: authMode,
        token: authMode === 'token' && token.trim() ? token.trim() : null,
        username: authMode === 'password' && username.trim() ? username.trim() : null,
        password: authMode === 'password' && password ? password : null,
      };
      const result = await api.drives.test(payload);
      if (seq !== testSeqRef.current) return;
      setTestResult(result);
    } catch (err) {
      if (seq !== testSeqRef.current) return;
      setTestResult({
        ok: false,
        latency_ms: 0,
        message: getErrorMessage(err, '连接测试请求失败'),
      });
    } finally {
      if (seq === testSeqRef.current) {
        setTesting(false);
      }
    }
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!validate(false)) return;

    if (is115 && editingDrive) {
      const clampedQps = Math.min(3.0, Math.max(0.5, Number(rateLimitQps.toFixed(1))));
      const payload: DriveUpdateRequest = {
        name: name.trim(),
        rate_limit_qps: clampedQps,
        is_enabled: isEnabled,
      };
      await onSubmit(payload, editingDrive.id);
      return;
    }

    if (isBaidu && editingDrive) {
      const clampedQps = Math.min(5.0, Math.max(0.5, Number(rateLimitQps.toFixed(1))));
      const payload: DriveUpdateRequest = {
        name: name.trim(),
        stream_mode: streamMode,
        rate_limit_qps: clampedQps,
        is_enabled: isEnabled,
        ...(accessToken.trim() ? { access_token: accessToken.trim() } : {}),
        ...(refreshToken.trim() ? { refresh_token: refreshToken.trim() } : {}),
        ...(appKey.trim() ? { app_key: appKey.trim() } : {}),
        ...(secretKey.trim() ? { secret_key: secretKey.trim() } : {}),
      };
      await onSubmit(payload, editingDrive.id);
      return;
    }

    const cleanBase = normalizeUrl(baseUrl);
    const cleanPublic = normalizeUrl(publicBaseUrl) || null;
    const clampedQps = Math.min(10, Math.max(0.5, Number(rateLimitQps.toFixed(1))));

    if (isEditing && editingDrive) {
      const payload: DriveUpdateRequest = {
        name: name.trim(),
        provider_type: 'openlist',
        base_url: cleanBase,
        public_base_url: cleanPublic,
        auth_mode: authMode,
        token: authMode === 'token' && token.trim() ? token.trim() : undefined,
        username: authMode === 'password' && username.trim() ? username.trim() : undefined,
        password: authMode === 'password' && password ? password : undefined,
        rate_limit_qps: clampedQps,
        is_enabled: isEnabled,
      };
      await onSubmit(payload, editingDrive.id);
    } else {
      const payload: DriveCreateRequest = {
        name: name.trim(),
        provider_type: 'openlist',
        base_url: cleanBase,
        public_base_url: cleanPublic,
        auth_mode: authMode,
        token: authMode === 'token' ? token.trim() : null,
        username: authMode === 'password' ? username.trim() : null,
        password: authMode === 'password' ? password : null,
        rate_limit_qps: clampedQps,
        is_enabled: isEnabled,
      };
      await onSubmit(payload);
    }
  };

  const maskHint =
    isEditing && editingDrive?.has_credentials
      ? `已保存（${editingDrive.credential_mask || '••••••••'}），留空则不修改`
      : undefined;

  return (
    <Drawer
      open={open}
      onClose={saving ? () => undefined : onClose}
      width="form"
      title={
        is115
          ? '编辑 115 开放平台网盘'
          : isBaidu
            ? '编辑百度网盘'
            : isEditing
              ? '编辑 OpenList 网盘'
              : '添加 OpenList 网盘'
      }
      subtitle={
        is115
          ? '可修改显示名称、扫描限流阈值与启停状态；更新凭证请点击「重新扫码」。'
          : isBaidu
            ? '可修改名称、播放流模式、限流阈值或可选更新 Token；也可通过设备码重新扫码续期。'
            : '支持 OpenList / AList v3 HTTP API，保存后凭证自动加密脱敏。'
      }
      footer={
        <div className="space-y-3">
          {testResult && (
            <div
              className={cn(
                'animate-fade-in flex items-start gap-2 rounded-lg border px-3 py-2.5 text-[12.5px]',
                testResult.ok
                  ? 'border-status-ok-border bg-status-ok-bg text-status-ok-text'
                  : 'border-status-danger-border bg-status-danger-bg text-status-danger-text',
              )}
            >
              {testResult.ok ? (
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" strokeWidth={2} />
              ) : (
                <XCircle className="mt-0.5 h-4 w-4 shrink-0" strokeWidth={2} />
              )}
              <span className="min-w-0 break-words leading-snug">
                {testResult.ok ? (
                  <>
                    连接验证成功 · 响应 <span className="font-mono tabular-nums">{testResult.latency_ms}ms</span>
                    {testResult.message ? ` · ${testResult.message}` : ''}
                  </>
                ) : (
                  testResult.message || '连接测试失败，请检查地址与凭证'
                )}
              </span>
            </div>
          )}

          <div className="flex items-center justify-between gap-2">
            <Button
              variant="secondary"
              loading={testing}
              disabled={saving}
              icon={<PlugZap className="h-3.5 w-3.5" strokeWidth={1.75} />}
              onClick={() => void handleTest()}
            >
              测试连接
            </Button>
            <div className="flex items-center gap-2">
              <Button variant="ghost" onClick={onClose} disabled={saving}>
                取消
              </Button>
              <Button
                type="submit"
                form="drive-form"
                variant="primary"
                loading={saving}
              >
                保存网盘
              </Button>
            </div>
          </div>
        </div>
      }
    >
      <form id="drive-form" noValidate onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
        <Input
          label="网盘名称"
          required
          data-autofocus
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder={
            is115
              ? '例如：我的 115 主盘'
              : isBaidu
                ? '例如：我的百度网盘'
                : '例如：家庭 OpenList 主库'
          }
          error={errors.name}
        />

        {is115 && editingDrive ? (
          <>
            <div className="space-y-2.5 rounded-lg border border-border-subtle bg-surface-subtle/60 p-3.5 text-[12.5px]">
              <div className="flex items-center justify-between gap-2">
                <span className="text-ink-muted">驱动类型</span>
                <Badge variant="accent">115 开放平台</Badge>
              </div>
              <div className="flex items-center justify-between gap-2">
                <span className="text-ink-muted">已绑定 AppID</span>
                <span className="font-mono text-[12px] text-ink-primary">
                  {editingDrive.app_id_mask || '••••'}
                </span>
              </div>
              {onReauth && (
                <div className="border-t border-border-subtle pt-2.5">
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    icon={<QrCode className="h-3.5 w-3.5" strokeWidth={1.75} />}
                    className="w-full"
                    onClick={() => onReauth(editingDrive)}
                  >
                    前往重新扫码续期
                  </Button>
                </div>
              )}
            </div>

            <div className="border-t border-border-subtle pt-4">
              <Slider
                label="扫描限流阈值"
                value={rateLimitQps}
                min={0.5}
                max={3.0}
                step={0.1}
                unit="QPS"
                extraMeta="官方建议 ≤ 1.5 QPS"
                hint="范围 0.5–3.0 QPS，默认 1.0 QPS 可稳定避免目录列举与换链风控。"
                onChange={setRateLimitQps}
              />
            </div>
          </>
        ) : isBaidu && editingDrive ? (
          <>
            <div className="space-y-2.5 rounded-lg border border-border-subtle bg-surface-subtle/60 p-3.5 text-[12.5px]">
              <div className="flex items-center justify-between gap-2">
                <span className="text-ink-muted">驱动类型</span>
                <Badge variant="info">百度网盘</Badge>
              </div>
              <div className="flex items-center justify-between gap-2">
                <span className="text-ink-muted">已绑定 AppKey</span>
                <span className="font-mono text-[12px] text-ink-primary">
                  {editingDrive.app_id_mask || '未设置'}
                </span>
              </div>
              {editingDrive.username_hint && (
                <div className="flex items-center justify-between gap-2">
                  <span className="text-ink-muted">关联账号</span>
                  <span className="font-mono text-[12px] text-ink-secondary">
                    {editingDrive.username_hint}
                  </span>
                </div>
              )}
              {onReauth && (
                <div className="border-t border-border-subtle pt-2.5">
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    icon={<QrCode className="h-3.5 w-3.5" strokeWidth={1.75} />}
                    className="w-full"
                    onClick={() => onReauth(editingDrive)}
                  >
                    前往重新扫码续期
                  </Button>
                </div>
              )}
            </div>

            <div className="space-y-2 pt-1">
              <div className="text-[12.5px] font-medium text-ink-secondary">播放流模式</div>
              <SegmentedControl<BaiduStreamMode>
                ariaLabel="播放流模式"
                value={streamMode}
                onChange={setStreamMode}
                options={[
                  { value: 'proxy', label: '服务端代理流（推荐）' },
                  { value: 'redirect', label: '302 直链转发' },
                ]}
              />
              <p className="text-[11.5px] leading-relaxed text-ink-muted">
                {streamMode === 'proxy'
                  ? '服务端代理透传 Range 拉流，可解决 Rex / Infuse 播放 >20MB 文件触发 403 的问题。'
                  : '直接返回百度网盘 302 临时链接，节省服务端带宽但部分播放器可能出现 403。'}
              </p>
            </div>

            <div className="border-t border-border-subtle pt-4">
              <Slider
                label="扫描限流阈值"
                value={rateLimitQps}
                min={0.5}
                max={5.0}
                step={0.1}
                unit="QPS"
                extraMeta="建议 1.0–2.5 QPS"
                hint="范围 0.5–5.0 QPS，默认 2.0 QPS 可兼顾扫描效率与接口限流保护。"
                onChange={setRateLimitQps}
              />
            </div>

            <div className="space-y-3 rounded-lg border border-border-subtle bg-surface-subtle/50 p-3.5">
              <div className="text-[12px] font-medium text-ink-secondary">
                可选：更新凭证（留空则保留已保存密文）
              </div>
              <Input
                label="Access Token"
                type="password"
                mono
                value={accessToken}
                onChange={(e) => setAccessToken(e.target.value)}
                placeholder={maskHint ?? '输入新的 access_token（可选）'}
              />
              <Input
                label="Refresh Token"
                type="password"
                mono
                value={refreshToken}
                onChange={(e) => setRefreshToken(e.target.value)}
                placeholder="输入新的 refresh_token（可选）"
              />
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <Input
                  label="AppKey"
                  mono
                  value={appKey}
                  onChange={(e) => setAppKey(e.target.value)}
                  placeholder={editingDrive.app_id_mask ? `已存 ${editingDrive.app_id_mask}` : '留空不修改'}
                  error={errors.app_key}
                />
                <Input
                  label="SecretKey"
                  type="password"
                  mono
                  value={secretKey}
                  onChange={(e) => setSecretKey(e.target.value)}
                  placeholder="留空不修改"
                />
              </div>
            </div>
          </>
        ) : (
          <>
            <Input
              label="OpenList 服务地址"
              required
              mono
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
              placeholder="https://pan.example.com"
              hint="后端容器访问 OpenList 的地址，提交前将自动去除末尾 /。"
              error={errors.base_url}
            />

            <Input
              label="公网直链重写地址（可选）"
              mono
              value={publicBaseUrl}
              onChange={(e) => setPublicBaseUrl(e.target.value)}
              placeholder="https://media-pan.example.com"
              hint="用于 Docker 内外网分离场景：若服务地址为内网地址，将把返回的代理直链域名重写为该公网地址供播放器访问。"
              error={errors.public_base_url}
            />

            <div className="space-y-2 pt-1">
              <div className="text-[12.5px] font-medium text-ink-secondary">鉴权方式</div>
              <SegmentedControl<AuthModeChoice>
                ariaLabel="鉴权方式"
                value={authMode}
                onChange={(next) => {
                  setAuthMode(next);
                  setErrors((prev) => ({
                    ...prev,
                    token: undefined,
                    username: undefined,
                    password: undefined,
                  }));
                }}
                options={[
                  { value: 'token', label: '静态 Token' },
                  { value: 'password', label: '用户名 + 密码' },
                ]}
              />
            </div>

            {authMode === 'token' ? (
              <Input
                label="API Token"
                type="password"
                mono
                required={!isEditing || editingDrive?.auth_mode !== 'token' || !editingDrive?.has_credentials}
                value={token}
                onChange={(e) => setToken(e.target.value)}
                placeholder={
                  isEditing && editingDrive?.auth_mode === 'token' && maskHint
                    ? maskHint
                    : '粘贴 OpenList 管理员或只读令牌'
                }
                error={errors.token}
              />
            ) : (
              <div className="space-y-3 rounded-lg border border-border-subtle bg-surface-subtle/50 p-3.5">
                <Input
                  label="用户名"
                  required={!isEditing || editingDrive?.auth_mode !== 'password' || !editingDrive?.has_credentials}
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="OpenList 登录用户名"
                  error={errors.username}
                />
                <Input
                  label="密码"
                  type="password"
                  required={!isEditing || editingDrive?.auth_mode !== 'password' || !editingDrive?.has_credentials}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder={
                    isEditing && editingDrive?.auth_mode === 'password' && maskHint
                      ? maskHint
                      : '请输入密码（后台自动换取 JWT）'
                  }
                  error={errors.password}
                />
              </div>
            )}

            <div className="border-t border-border-subtle pt-4">
              <Slider
                label="扫描限流阈值"
                value={rateLimitQps}
                min={0.5}
                max={10.0}
                step={0.5}
                unit="QPS"
                extraMeta="令牌桶 + 指数退避"
                hint="限制每秒目录列举请求次数，避免触发上游网盘接口风控。"
                onChange={setRateLimitQps}
              />
            </div>
          </>
        )}

        <div className="border-t border-border-subtle pt-4">
          <Switch
            label="立即启用"
            description="停用后该网盘不会出现在远程目录选择器中，也不会触发新的扫描。"
            checked={isEnabled}
            onChange={setIsEnabled}
          />
        </div>
      </form>
    </Drawer>
  );
}
