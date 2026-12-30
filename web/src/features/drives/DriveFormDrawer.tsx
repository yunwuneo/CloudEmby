import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import {
  ArrowRight,
  CheckCircle2,
  ChevronRight,
  PlugZap,
  QrCode,
  XCircle,
} from 'lucide-react';
import { api, getErrorMessage } from '../../lib/api-client';
import { cn } from '../../lib/cn';
import type {
  BaiduStreamMode,
  DriveCreateRequest,
  DriveItem,
  DriveTestRequest,
  DriveTestResponse,
  DriveUpdateRequest,
} from '../../types/admin';
import { Drawer } from '../../components/ui/Drawer';
import { Button } from '../../components/ui/Button';
import { Input } from '../../components/ui/Input';
import { SegmentedControl } from '../../components/ui/SegmentedControl';
import { Slider } from '../../components/ui/Slider';
import { StatusDot } from '../../components/ui/StatusDot';
import { Switch } from '../../components/ui/Switch';
import { formatTokenExpiry, getProviderLabel } from './DriveRow';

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
  const isMock = editingDrive?.provider_type === 'mock';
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
      // Immediately clear in-memory plaintext credentials when drawer closes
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
    if (isMock || is115) {
      setErrors(next);
      return Object.keys(next).length === 0;
    }
    if (isBaidu) {
      const trimmedAppKey = appKey.trim();
      if (trimmedAppKey && !BAIDU_APP_KEY_RE.test(trimmedAppKey)) {
        next.app_key = 'AppKey 仅支持字母、数字、下划线或短横线';
      }
      setErrors(next);
      return Object.keys(next).length === 0;
    }

    const cleanBase = normalizeUrl(baseUrl);
    if (!cleanBase) {
      next.base_url = '请输入服务地址';
    } else if (!isValidHttpUrl(cleanBase)) {
      next.base_url = '地址需以 http:// 或 https:// 开头';
    }

    const cleanPublic = normalizeUrl(publicBaseUrl);
    if (cleanPublic && !isValidHttpUrl(cleanPublic)) {
      next.public_base_url = '地址需以 http:// 或 https:// 开头';
    }

    const canReuseSaved =
      isEditing && editingDrive?.auth_mode === authMode && editingDrive.has_credentials;

    if (authMode === 'token') {
      if (!token.trim() && !canReuseSaved) {
        next.token = '请输入访问令牌';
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
    if (!isMock && !validate(true)) return;
    const seq = ++testSeqRef.current;
    setTesting(true);
    setTestResult(null);
    try {
      if ((isMock || is115) && editingDrive) {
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
    if (isMock || !validate(false)) return;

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
      ? `已存 ${editingDrive.credential_mask || '••••••••'}，留空保持现有凭据`
      : undefined;

  const drawerTitle = isMock
    ? editingDrive?.name ?? '演示源'
    : is115
      ? editingDrive?.name ?? '115 网盘'
      : isBaidu
        ? editingDrive?.name ?? '百度网盘'
        : isEditing
          ? editingDrive?.name ?? 'OpenList'
          : '添加 OpenList';

  const drawerSubtitle = isEditing && editingDrive ? getProviderLabel(editingDrive.provider_type) : undefined;

  const testResultBanner = testResult ? (
    <div
      className={cn(
        'animate-fade-in flex items-start gap-2 text-[12px] leading-[18px]',
        testResult.ok ? 'text-status-ok-text' : 'text-status-danger-text',
      )}
    >
      {testResult.ok ? (
        <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={1.65} />
      ) : (
        <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={1.65} />
      )}
      <span className="min-w-0 break-words">
        {testResult.ok ? (
          <>
            连接正常 · <span className="font-mono tabular-nums">{testResult.latency_ms}ms</span>
            {testResult.message ? ` · ${testResult.message}` : ''}
          </>
        ) : (
          testResult.message || '连接失败，请检查地址与凭据'
        )}
      </span>
    </div>
  ) : null;

  return (
    <Drawer
      open={open}
      onClose={saving ? () => undefined : onClose}
      width="form"
      title={drawerTitle}
      subtitle={drawerSubtitle}
      footer={
        <div className="space-y-3">
          {testResultBanner}
          <div className="flex items-center justify-between gap-2">
            <Button
              variant="secondary"
              size="sm"
              loading={testing}
              disabled={saving}
              icon={<PlugZap className="h-3.5 w-3.5" strokeWidth={1.65} />}
              onClick={() => void handleTest()}
            >
              测试连接
            </Button>

            {isMock ? (
              <Button variant="ghost" size="sm" onClick={onClose}>
                关闭
              </Button>
            ) : (
              <div className="flex items-center gap-2">
                <Button variant="ghost" size="sm" onClick={onClose} disabled={saving}>
                  取消
                </Button>
                <Button
                  type="submit"
                  form="drive-form"
                  variant="primary"
                  size="sm"
                  loading={saving}
                >
                  保存
                </Button>
              </div>
            )}
          </div>
        </div>
      }
    >
      {isMock && editingDrive ? (
        <div className="space-y-6">
          <p className="text-[13px] leading-[20px] text-ink-secondary">
            内置演示数据源，用于快速体验媒体库扫描与播放器接入，无需外部账号或网络凭据。
          </p>

          <dl className="divide-y divide-border-subtle border-y border-border-subtle text-[13px]">
            <div className="flex items-center justify-between gap-4 py-3">
              <dt className="text-ink-muted">平台</dt>
              <dd className="text-ink-primary">演示源</dd>
            </div>
            <div className="flex items-center justify-between gap-4 py-3">
              <dt className="text-ink-muted">状态</dt>
              <dd>
                <StatusDot
                  tone={editingDrive.is_enabled ? 'ok' : 'muted'}
                  label={editingDrive.is_enabled ? '已启用' : '已停用'}
                />
              </dd>
            </div>
            <div className="flex items-center justify-between gap-4 py-3">
              <dt className="text-ink-muted">关联目录</dt>
              <dd className="text-ink-primary tabular-nums">{editingDrive.mount_count} 个目录</dd>
            </div>
          </dl>

          <Link
            to="/settings?tab=advanced"
            onClick={onClose}
            className="inline-flex items-center gap-1 text-[12.5px] font-medium text-accent-text hover:underline"
          >
            <span>在设置中配置自定义演示流</span>
            <ArrowRight className="h-3.5 w-3.5" strokeWidth={1.65} />
          </Link>
        </div>
      ) : (
        <form id="drive-form" noValidate onSubmit={(e) => void handleSubmit(e)} className="space-y-5">
          {is115 && editingDrive && (
            <div className="space-y-3">
              <dl className="divide-y divide-border-subtle border-y border-border-subtle text-[13px]">
                <div className="flex items-center justify-between gap-4 py-2.5">
                  <dt className="text-ink-muted">平台</dt>
                  <dd className="text-ink-primary">115 网盘</dd>
                </div>
                <div className="flex items-center justify-between gap-4 py-2.5">
                  <dt className="text-ink-muted">已绑定 AppID</dt>
                  <dd className="font-mono text-[12px] text-ink-primary tabular-nums">
                    {editingDrive.app_id_mask || '••••'}
                  </dd>
                </div>
                <div className="flex items-center justify-between gap-4 py-2.5">
                  <dt className="text-ink-muted">授权有效期</dt>
                  <dd className="text-[12.5px] text-ink-secondary tabular-nums">
                    {editingDrive.auth_status === 'reauth_required'
                      ? '需重新授权'
                      : formatTokenExpiry(editingDrive.token_expires_at)}
                  </dd>
                </div>
              </dl>

              {onReauth && (
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  icon={<QrCode className="h-3.5 w-3.5" strokeWidth={1.65} />}
                  onClick={() => onReauth(editingDrive)}
                >
                  重新扫码续期
                </Button>
              )}
            </div>
          )}

          {isBaidu && editingDrive && (
            <div className="space-y-3">
              <dl className="divide-y divide-border-subtle border-y border-border-subtle text-[13px]">
                <div className="flex items-center justify-between gap-4 py-2.5">
                  <dt className="text-ink-muted">平台</dt>
                  <dd className="text-ink-primary">百度网盘</dd>
                </div>
                {editingDrive.username_hint && (
                  <div className="flex items-center justify-between gap-4 py-2.5">
                    <dt className="text-ink-muted">关联账号</dt>
                    <dd className="font-mono text-[12px] text-ink-primary">
                      {editingDrive.username_hint}
                    </dd>
                  </div>
                )}
                <div className="flex items-center justify-between gap-4 py-2.5">
                  <dt className="text-ink-muted">已绑定 AppKey</dt>
                  <dd className="font-mono text-[12px] text-ink-primary tabular-nums">
                    {editingDrive.app_id_mask || '未设置'}
                  </dd>
                </div>
                <div className="flex items-center justify-between gap-4 py-2.5">
                  <dt className="text-ink-muted">授权有效期</dt>
                  <dd className="text-[12.5px] text-ink-secondary tabular-nums">
                    {editingDrive.auth_status === 'reauth_required'
                      ? '需重新授权'
                      : formatTokenExpiry(editingDrive.token_expires_at)}
                  </dd>
                </div>
              </dl>

              {onReauth && (
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  icon={<QrCode className="h-3.5 w-3.5" strokeWidth={1.65} />}
                  onClick={() => onReauth(editingDrive)}
                >
                  重新扫码续期
                </Button>
              )}
            </div>
          )}

          <Input
            label="名称"
            required
            data-autofocus
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder={
              is115
                ? '例如：我的 115 主盘'
                : isBaidu
                  ? '例如：百度归档盘'
                  : '例如：家庭 OpenList'
            }
            error={errors.name}
          />

          {isBaidu && (
            <div className="space-y-2">
              <div className="text-[12.5px] font-medium text-ink-secondary">播放方式</div>
              <SegmentedControl<BaiduStreamMode>
                ariaLabel="播放方式"
                value={streamMode}
                onChange={setStreamMode}
                options={[
                  { value: 'proxy', label: '服务端中转（推荐）' },
                  { value: 'redirect', label: '网盘直连' },
                ]}
              />
              <p className="text-[12px] leading-[18px] text-ink-muted">
                {streamMode === 'proxy'
                  ? '由服务端转发视频流，播放大文件更稳定。'
                  : '直接返回网盘临时地址，节省服务端带宽。'}
              </p>
            </div>
          )}

          {!is115 && !isBaidu && (
            <>
              <Input
                label="服务地址"
                required
                mono
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
                placeholder="https://pan.example.com"
                error={errors.base_url}
              />

              <Input
                label="公网访问地址（可选）"
                mono
                value={publicBaseUrl}
                onChange={(e) => setPublicBaseUrl(e.target.value)}
                placeholder="https://media-pan.example.com"
                hint="内外网分离时，用于改写播放器访问的地址域名。"
                error={errors.public_base_url}
              />

              <div className="space-y-2">
                <div className="text-[12.5px] font-medium text-ink-secondary">认证方式</div>
                <SegmentedControl<AuthModeChoice>
                  ariaLabel="认证方式"
                  value={authMode}
                  onChange={(next) => {
                    if (next === authMode) return;
                    setAuthMode(next);
                    if (next === 'token') {
                      setUsername('');
                      setPassword('');
                    } else {
                      setToken('');
                    }
                    setErrors((prev) => ({
                      ...prev,
                      token: undefined,
                      username: undefined,
                      password: undefined,
                    }));
                  }}
                  options={[
                    { value: 'token', label: '令牌' },
                    { value: 'password', label: '账号密码' },
                  ]}
                />
              </div>

              {authMode === 'token' ? (
                <Input
                  label="访问令牌"
                  type="password"
                  mono
                  required={
                    !isEditing ||
                    editingDrive?.auth_mode !== 'token' ||
                    !editingDrive?.has_credentials
                  }
                  value={token}
                  onChange={(e) => setToken(e.target.value)}
                  placeholder={
                    isEditing && editingDrive?.auth_mode === 'token' && maskHint
                      ? maskHint
                      : '粘贴 OpenList 访问令牌'
                  }
                  error={errors.token}
                />
              ) : (
                <div className="space-y-3">
                  <Input
                    label="用户名"
                    required={
                      !isEditing ||
                      editingDrive?.auth_mode !== 'password' ||
                      !editingDrive?.has_credentials
                    }
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    placeholder="OpenList 登录用户名"
                    error={errors.username}
                  />
                  <Input
                    label="密码"
                    type="password"
                    required={
                      !isEditing ||
                      editingDrive?.auth_mode !== 'password' ||
                      !editingDrive?.has_credentials
                    }
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder={
                      isEditing && editingDrive?.auth_mode === 'password' && maskHint
                        ? maskHint
                        : '请输入密码'
                    }
                    error={errors.password}
                  />
                </div>
              )}
            </>
          )}

          <div className="border-t border-border-subtle pt-4">
            <Switch
              label="启用"
              description="停用后暂不参与目录浏览与媒体库同步。"
              checked={isEnabled}
              onChange={setIsEnabled}
            />
          </div>

          <details className="group border-t border-border-subtle pt-3.5">
            <summary className="flex cursor-pointer list-none items-center gap-1.5 text-[12.5px] font-medium text-ink-secondary hover:text-ink-primary select-none [&::-webkit-details-marker]:hidden">
              <ChevronRight
                className="h-3.5 w-3.5 text-ink-muted transition-transform duration-150 group-open:rotate-90"
                strokeWidth={1.65}
              />
              <span>高级选项</span>
            </summary>

            <div className="mt-4 space-y-4">
              {is115 ? (
                <Slider
                  label="请求频率限制"
                  value={rateLimitQps}
                  min={0.5}
                  max={3.0}
                  step={0.1}
                  unit="QPS"
                  hint="建议保持在 1.0–1.5 QPS，降低触发风控的概率。"
                  onChange={setRateLimitQps}
                />
              ) : isBaidu ? (
                <>
                  <Slider
                    label="请求频率限制"
                    value={rateLimitQps}
                    min={0.5}
                    max={5.0}
                    step={0.1}
                    unit="QPS"
                    hint="默认 2.0 QPS，兼顾同步效率与接口稳定。"
                    onChange={setRateLimitQps}
                  />

                  <div className="space-y-3 border-t border-border-subtle pt-4">
                    <p className="text-[12px] text-ink-muted">
                      可选：更新凭据，留空保持现有凭据。
                    </p>
                    <Input
                      label="Access Token"
                      type="password"
                      mono
                      value={accessToken}
                      onChange={(e) => setAccessToken(e.target.value)}
                      placeholder={maskHint ?? '输入新的 Access Token'}
                    />
                    <Input
                      label="Refresh Token"
                      type="password"
                      mono
                      value={refreshToken}
                      onChange={(e) => setRefreshToken(e.target.value)}
                      placeholder="输入新的 Refresh Token"
                    />
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      <Input
                        label="AppKey"
                        mono
                        value={appKey}
                        onChange={(e) => setAppKey(e.target.value)}
                        placeholder={
                          editingDrive?.app_id_mask
                            ? `已存 ${editingDrive.app_id_mask}`
                            : '留空保持现有凭据'
                        }
                        error={errors.app_key}
                      />
                      <Input
                        label="SecretKey"
                        type="password"
                        mono
                        value={secretKey}
                        onChange={(e) => setSecretKey(e.target.value)}
                        placeholder="留空保持现有凭据"
                      />
                    </div>
                  </div>
                </>
              ) : (
                <Slider
                  label="请求频率限制"
                  value={rateLimitQps}
                  min={0.5}
                  max={10.0}
                  step={0.5}
                  unit="QPS"
                  hint="限制每秒目录请求次数，避免触发上游限流。"
                  onChange={setRateLimitQps}
                />
              )}
            </div>
          </details>
        </form>
      )}
    </Drawer>
  );
}
