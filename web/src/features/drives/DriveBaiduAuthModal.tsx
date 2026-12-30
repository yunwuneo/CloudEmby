import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  ExternalLink,
  Info,
  RefreshCw,
} from 'lucide-react';
import { api, getErrorMessage } from '../../lib/api-client';
import { cn } from '../../lib/cn';
import type {
  BaiduStreamMode,
  DriveBaiduAuthPollStatus,
  DriveBaiduAuthStartResponse,
  DriveItem,
} from '../../types/admin';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { CopyButton } from '../../components/ui/CopyButton';
import { Input } from '../../components/ui/Input';
import { Modal } from '../../components/ui/Modal';
import { SegmentedControl } from '../../components/ui/SegmentedControl';
import { Slider } from '../../components/ui/Slider';
import { useToast } from '../../components/ui/Toast';

interface DriveBaiduAuthModalProps {
  open: boolean;
  mode: 'create' | 'reauth';
  drive?: DriveItem | null;
  onClose: () => void;
  onAuthorized?: (drive: DriveItem) => void;
}

type BaiduBindTab = 'device_oauth' | 'manual_token';

interface FieldErrors {
  name?: string;
  appKey?: string;
  secretKey?: string;
  accessToken?: string;
  refreshToken?: string;
}

const STREAM_MODE_OPTIONS: { value: BaiduStreamMode; label: string; hint: string }[] = [
  {
    value: 'proxy',
    label: '服务端代理流（推荐，解决 Rex/Infuse 播放 >20MB 403）',
    hint: '由 CloudEmby 服务端透传 Range 拉流给客户端，避免大文件外链防盗链拦截。',
  },
  {
    value: 'redirect',
    label: '302 直链转发',
    hint: '直接返回百度网盘 302 临时下载链接，节省服务端带宽但部分播放器可能受限。',
  },
];

const BAIDU_APP_KEY_RE = /^[A-Za-z0-9_-]{1,128}$/;

function formatCountdown(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(totalSeconds));
  const minutes = Math.floor(safe / 60);
  const seconds = safe % 60;
  return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`;
}

export function DriveBaiduAuthModal({
  open,
  mode,
  drive,
  onClose,
  onAuthorized,
}: DriveBaiduAuthModalProps) {
  const queryClient = useQueryClient();
  const toast = useToast();

  const [tab, setTab] = useState<BaiduBindTab>('device_oauth');
  const [step, setStep] = useState<1 | 2>(1);

  // Shared fields
  const [name, setName] = useState('');
  const [streamMode, setStreamMode] = useState<BaiduStreamMode>('proxy');
  const [rateLimitQps, setRateLimitQps] = useState(2.0);
  const [appKey, setAppKey] = useState('');
  const [secretKey, setSecretKey] = useState('');

  // Manual token fields
  const [accessToken, setAccessToken] = useState('');
  const [refreshToken, setRefreshToken] = useState('');

  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [startError, setStartError] = useState<string | null>(null);
  const [manualError, setManualError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [session, setSession] = useState<DriveBaiduAuthStartResponse | null>(null);
  const [nowTick, setNowTick] = useState(() => Date.now());

  const unfinishedSessionIdRef = useRef<string | null>(null);
  const handledSuccessRef = useRef(false);
  const closeTimerRef = useRef<number | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  const cancelUnfinishedSession = useCallback(async () => {
    const sid = unfinishedSessionIdRef.current;
    if (!sid) return;
    unfinishedSessionIdRef.current = null;
    await api.drives.cancelBaiduAuth(sid).catch(() => undefined);
  }, []);

  const clearCloseTimer = useCallback(() => {
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = null;
    }
  }, []);

  // Reset state and wipe sensitive credentials when modal opens/closes
  useEffect(() => {
    if (!open) {
      clearCloseTimer();
      void cancelUnfinishedSession();
      setTab('device_oauth');
      setStep(1);
      setSession(null);
      setAppKey('');
      setSecretKey('');
      setAccessToken('');
      setRefreshToken('');
      setFieldErrors({});
      setStartError(null);
      setManualError(null);
      setStarting(false);
      handledSuccessRef.current = false;
      return;
    }

    handledSuccessRef.current = false;
    setTab('device_oauth');
    setStep(1);
    setSession(null);
    setAppKey('');
    setSecretKey('');
    setAccessToken('');
    setRefreshToken('');
    setFieldErrors({});
    setStartError(null);
    setManualError(null);
    setStarting(false);

    if (mode === 'reauth' && drive) {
      setName(drive.name);
      setStreamMode(drive.stream_mode === 'redirect' ? 'redirect' : 'proxy');
      setRateLimitQps(Math.min(5.0, Math.max(0.5, drive.rate_limit_qps || 2.0)));
    } else {
      setName('');
      setStreamMode('proxy');
      setRateLimitQps(2.0);
    }
  }, [open, mode, drive, clearCloseTimer, cancelUnfinishedSession]);

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      clearCloseTimer();
      void cancelUnfinishedSession();
    };
  }, [clearCloseTimer, cancelUnfinishedSession]);

  const { data: pollData, error: pollError } = useQuery({
    queryKey: ['drive-baidu-auth', session?.session_id],
    queryFn: () => api.drives.pollBaiduAuthStatus(session!.session_id),
    enabled:
      open &&
      tab === 'device_oauth' &&
      step === 2 &&
      !starting &&
      Boolean(session?.session_id),
    refetchInterval: (query) => {
      const current = query.state.data;
      const status = current?.status;
      if (
        status === 'authorized' ||
        status === 'expired' ||
        status === 'canceled' ||
        status === 'failed'
      ) {
        return false;
      }
      const exp = Date.parse(current?.expires_at ?? session?.expires_at ?? '');
      if (!Number.isNaN(exp) && Date.now() >= exp) {
        return false;
      }
      // Honor dynamic poll_interval_ms (e.g. slow_down backoff from backend)
      const interval = current?.poll_interval_ms ?? session?.poll_interval_ms ?? 5000;
      return Math.max(1000, interval);
    },
    retry: 0,
  });

  const expiresAtIso = pollData?.expires_at ?? session?.expires_at ?? '';
  const expiresAtMs = Date.parse(expiresAtIso);
  const remainingSeconds = Number.isNaN(expiresAtMs)
    ? 0
    : Math.max(0, Math.ceil((expiresAtMs - nowTick) / 1000));

  const rawStatus: DriveBaiduAuthPollStatus = pollData?.status ?? 'waiting';
  const isLocalExpired = Boolean(
    session &&
      rawStatus === 'waiting' &&
      !Number.isNaN(expiresAtMs) &&
      remainingSeconds <= 0,
  );
  const effectiveStatus: DriveBaiduAuthPollStatus =
    !session && startError
      ? 'failed'
      : pollError
        ? 'failed'
        : isLocalExpired
          ? 'expired'
          : rawStatus;

  // Countdown timer while waiting
  useEffect(() => {
    if (!open || tab !== 'device_oauth' || step !== 2 || !session) return;
    if (effectiveStatus !== 'waiting') return;
    setNowTick(Date.now());
    const id = window.setInterval(() => {
      setNowTick(Date.now());
    }, 1000);
    return () => window.clearInterval(id);
  }, [open, tab, step, session, effectiveStatus]);

  const invalidateRelated = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ['drives'] });
    void queryClient.invalidateQueries({ queryKey: ['dashboard'] });
    void queryClient.invalidateQueries({ queryKey: ['libraries'] });
  }, [queryClient]);

  // Handle terminal authorized state
  useEffect(() => {
    if (
      !open ||
      tab !== 'device_oauth' ||
      step !== 2 ||
      effectiveStatus !== 'authorized' ||
      handledSuccessRef.current
    ) {
      return;
    }
    handledSuccessRef.current = true;
    unfinishedSessionIdRef.current = null;

    invalidateRelated();

    const driveName = pollData?.drive?.name || name.trim() || '百度网盘';
    toast.success(
      mode === 'reauth'
        ? `「${driveName}」授权凭证已续期`
        : `已绑定百度网盘「${driveName}」`,
    );

    if (pollData?.drive) {
      onAuthorized?.(pollData.drive);
    }

    closeTimerRef.current = window.setTimeout(() => {
      onCloseRef.current();
    }, 800);
  }, [
    open,
    tab,
    step,
    effectiveStatus,
    pollData,
    mode,
    name,
    invalidateRelated,
    toast,
    onAuthorized,
  ]);

  const requiresAppKeys = mode === 'create' || !drive?.app_id_mask;

  const validateDeviceStep1 = (): boolean => {
    const next: FieldErrors = {};
    const trimmedName = name.trim();
    if (!trimmedName) {
      next.name = '请输入网盘名称';
    } else if (trimmedName.length > 128) {
      next.name = '网盘名称不能超过 128 个字符';
    }

    const trimmedAppKey = appKey.trim();
    const trimmedSecretKey = secretKey.trim();
    if (requiresAppKeys) {
      if (!trimmedAppKey) {
        next.appKey = '请输入百度开放平台 AppKey';
      } else if (!BAIDU_APP_KEY_RE.test(trimmedAppKey)) {
        next.appKey = 'AppKey 仅允许字母、数字、下划线与短横线（1–128 位）';
      }
      if (!trimmedSecretKey) {
        next.secretKey = '请输入百度开放平台 SecretKey';
      }
    } else if (trimmedAppKey && !BAIDU_APP_KEY_RE.test(trimmedAppKey)) {
      next.appKey = 'AppKey 仅允许字母、数字、下划线与短横线（1–128 位）';
    }

    setFieldErrors(next);
    return Object.keys(next).length === 0;
  };

  const startAuthSession = async () => {
    if (starting || !validateDeviceStep1()) return;
    setStarting(true);
    setStartError(null);
    setSession(null);
    handledSuccessRef.current = false;

    try {
      await cancelUnfinishedSession();
      const clampedQps = Math.min(5.0, Math.max(0.5, Number(rateLimitQps.toFixed(1))));
      const trimmedAppKey = appKey.trim();
      const trimmedSecretKey = secretKey.trim();

      const res = await api.drives.startBaiduAuth({
        drive_id: mode === 'reauth' ? (drive?.id ?? null) : null,
        name: name.trim(),
        ...(trimmedAppKey ? { app_key: trimmedAppKey } : {}),
        ...(trimmedSecretKey ? { secret_key: trimmedSecretKey } : {}),
        rate_limit_qps: clampedQps,
        stream_mode: streamMode,
      });
      unfinishedSessionIdRef.current = res.session_id;
      setSession(res);
      setNowTick(Date.now());
      setStep(2);
    } catch (err) {
      setStartError(getErrorMessage(err, '生成百度授权二维码失败，请检查 AppKey / SecretKey 或网络状态'));
    } finally {
      setStarting(false);
    }
  };

  const handleDeviceStep1Submit = (event: FormEvent) => {
    event.preventDefault();
    void startAuthSession();
  };

  const manualMutation = useMutation({
    mutationFn: async () => {
      const clampedQps = Math.min(5.0, Math.max(0.5, Number(rateLimitQps.toFixed(1))));
      return api.drives.create({
        name: name.trim(),
        provider_type: 'baidu_netdisk',
        auth_mode: 'baidu_token',
        access_token: accessToken.trim() || null,
        refresh_token: refreshToken.trim() || null,
        app_key: appKey.trim() || null,
        secret_key: secretKey.trim() || null,
        stream_mode: streamMode,
        rate_limit_qps: clampedQps,
        is_enabled: true,
      });
    },
    onSuccess: (created) => {
      invalidateRelated();
      toast.success(`已绑定百度网盘「${created.name}」`);
      onAuthorized?.(created);
      onClose();
    },
    onError: (err) => {
      setManualError(getErrorMessage(err, '添加百度网盘失败，请检查 Token 或应用凭据'));
    },
  });

  const validateManualForm = (): boolean => {
    const next: FieldErrors = {};
    const trimmedName = name.trim();
    if (!trimmedName) {
      next.name = '请输入网盘名称';
    } else if (trimmedName.length > 128) {
      next.name = '网盘名称不能超过 128 个字符';
    }

    const hasAccess = Boolean(accessToken.trim());
    const hasRefresh = Boolean(refreshToken.trim());

    if (!hasAccess && !hasRefresh) {
      next.accessToken = '请填写 Access Token，或填写 Refresh Token + AppKey + SecretKey';
      next.refreshToken = '未填写 Access Token 时需提供 Refresh Token';
    }

    if (hasRefresh) {
      if (!appKey.trim()) {
        next.appKey = '使用 Refresh Token 自动续期时需填写 AppKey';
      }
      if (!secretKey.trim()) {
        next.secretKey = '使用 Refresh Token 自动续期时需填写 SecretKey';
      }
    }
    if (appKey.trim() && !BAIDU_APP_KEY_RE.test(appKey.trim())) {
      next.appKey = 'AppKey 仅允许字母、数字、下划线与短横线（1–128 位）';
    }

    setFieldErrors(next);
    return Object.keys(next).length === 0;
  };

  const handleManualSubmit = (event: FormEvent) => {
    event.preventDefault();
    setManualError(null);
    if (!validateManualForm()) return;
    manualMutation.mutate();
  };

  const handleTabChange = (nextTab: BaiduBindTab) => {
    if (starting || manualMutation.isPending) return;
    if (step === 2) {
      void cancelUnfinishedSession();
      setSession(null);
      setStep(1);
    }
    setFieldErrors({});
    setStartError(null);
    setManualError(null);
    setTab(nextTab);
  };

  const handleBackToStep1 = () => {
    if (effectiveStatus === 'authorized' || starting) return;
    void cancelUnfinishedSession();
    setSession(null);
    setStartError(null);
    setStep(1);
  };

  const handleClose = () => {
    if (effectiveStatus === 'authorized' || manualMutation.isPending) return;
    void cancelUnfinishedSession();
    onClose();
  };

  const modalTitle =
    mode === 'reauth'
      ? step === 2
        ? '百度网盘扫码续期'
        : '重新扫码续期百度网盘'
      : tab === 'manual_token'
        ? '添加百度网盘（手动凭据）'
        : step === 2
          ? '百度网盘设备码扫码授权'
          : '添加百度网盘（设备码 OAuth）';

  const statusMessage =
    !session && startError
      ? startError
      : pollError
        ? getErrorMessage(pollError, '轮询授权状态失败，请刷新二维码重试')
        : effectiveStatus === 'expired'
          ? '授权码已过期，请点击刷新重新生成'
          : effectiveStatus === 'canceled'
            ? '授权已取消'
            : pollData?.message || '授权失败，请刷新二维码重试';

  const renderStreamModeSelector = () => (
    <div className="space-y-2">
      <div className="text-[12.5px] font-medium text-ink-secondary">播放流模式</div>
      <div role="radiogroup" aria-label="播放流模式" className="grid grid-cols-1 gap-2">
        {STREAM_MODE_OPTIONS.map((opt) => {
          const selected = streamMode === opt.value;
          return (
            <button
              key={opt.value}
              type="button"
              role="radio"
              aria-checked={selected}
              onClick={() => setStreamMode(opt.value)}
              className={cn(
                'flex items-start gap-2.5 rounded-lg border px-3 py-2.5 text-left transition-colors',
                selected
                  ? 'border-accent-border bg-accent-soft/60'
                  : 'border-border-default bg-surface-subtle hover:border-border-strong',
              )}
            >
              <span
                className={cn(
                  'mt-0.5 inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full border',
                  selected
                    ? 'border-accent bg-accent text-white'
                    : 'border-border-strong bg-surface',
                )}
                aria-hidden="true"
              >
                {selected && <span className="h-1.5 w-1.5 rounded-full bg-white" />}
              </span>
              <span className="min-w-0">
                <span className="block text-[12.5px] font-medium text-ink-primary leading-snug">
                  {opt.label}
                </span>
                <span className="mt-0.5 block text-[11.5px] text-ink-muted leading-relaxed">
                  {opt.hint}
                </span>
              </span>
            </button>
          );
        })}
      </div>
    </div>
  );

  const renderSandboxNotice = () => (
    <div className="flex items-start gap-2.5 rounded-lg border border-border-default bg-surface-subtle px-3.5 py-2.5 text-[12px] leading-relaxed text-ink-secondary">
      <Info className="mt-0.5 h-4 w-4 shrink-0 text-status-info-text" strokeWidth={1.75} />
      <div>
        <div className="font-medium text-ink-primary">百度开放平台目录权限说明</div>
        <p className="mt-0.5 text-ink-muted">
          普通自建应用仅可访问 <span className="font-mono">/apps/&lt;应用名&gt;</span> 沙箱目录，全盘访问需百度开放平台审核通过。
        </p>
      </div>
    </div>
  );

  return (
    <Modal
      open={open}
      onClose={handleClose}
      size="md"
      closeOnBackdrop={
        tab === 'manual_token'
          ? !manualMutation.isPending
          : step === 1
            ? !starting
            : !starting && effectiveStatus !== 'authorized'
      }
      title={modalTitle}
      footer={
        tab === 'manual_token' ? (
          <div className="flex w-full items-center justify-end gap-2">
            <Button
              variant="ghost"
              onClick={handleClose}
              disabled={manualMutation.isPending}
            >
              取消
            </Button>
            <Button
              type="submit"
              form="drive-baidu-manual-form"
              variant="primary"
              loading={manualMutation.isPending}
            >
              保存并添加网盘
            </Button>
          </div>
        ) : step === 1 ? (
          <div className="flex w-full items-center justify-end gap-2">
            <Button variant="ghost" onClick={handleClose} disabled={starting}>
              取消
            </Button>
            <Button
              type="submit"
              form="drive-baidu-step1-form"
              variant="primary"
              loading={starting}
            >
              <span>生成授权二维码</span>
              <ArrowRight className="h-3.5 w-3.5" strokeWidth={1.75} />
            </Button>
          </div>
        ) : (
          <div className="flex w-full items-center justify-between gap-2">
            <Button
              variant="ghost"
              size="sm"
              icon={<ArrowLeft className="h-3.5 w-3.5" strokeWidth={1.75} />}
              onClick={handleBackToStep1}
              disabled={effectiveStatus === 'authorized' || starting}
            >
              修改配置
            </Button>
            <div className="flex items-center gap-2">
              <Button
                variant="secondary"
                size="sm"
                icon={<RefreshCw className="h-3.5 w-3.5" strokeWidth={1.75} />}
                loading={starting}
                disabled={effectiveStatus === 'authorized'}
                onClick={() => void startAuthSession()}
              >
                重新生成
              </Button>
              <Button
                variant="ghost"
                size="sm"
                onClick={handleClose}
                disabled={effectiveStatus === 'authorized'}
              >
                关闭
              </Button>
            </div>
          </div>
        )
      }
    >
      <div className="space-y-4">
        {mode === 'create' && step === 1 && (
          <div className="flex justify-center">
            <SegmentedControl<BaiduBindTab>
              ariaLabel="百度网盘绑定方式"
              value={tab}
              onChange={handleTabChange}
              className="w-full justify-center"
              options={[
                { value: 'device_oauth', label: '设备码扫码授权' },
                { value: 'manual_token', label: '手动填写 Token' },
              ]}
            />
          </div>
        )}

        {tab === 'device_oauth' ? (
          <>
            {/* Compact step indicator */}
            <div className="flex items-center gap-2.5 text-[12.5px]">
              <div className="flex items-center gap-1.5">
                <span
                  className={cn(
                    'inline-flex h-5 w-5 items-center justify-center rounded-full border font-mono text-[11px] font-semibold',
                    step === 2
                      ? 'border-status-ok-border bg-status-ok-bg text-status-ok-text'
                      : 'border-accent-border bg-accent-soft text-accent-text',
                  )}
                >
                  {step === 2 ? <Check className="h-3 w-3" strokeWidth={2.5} /> : '1'}
                </span>
                <span className={step === 1 ? 'font-medium text-ink-primary' : 'text-ink-secondary'}>
                  应用参数
                </span>
              </div>
              <div className="h-px flex-1 bg-border-default" aria-hidden="true" />
              <div className="flex items-center gap-1.5">
                <span
                  className={cn(
                    'inline-flex h-5 w-5 items-center justify-center rounded-full border font-mono text-[11px] font-semibold',
                    step === 2
                      ? 'border-accent-border bg-accent-soft text-accent-text'
                      : 'border-border-default bg-surface-subtle text-ink-muted',
                  )}
                >
                  2
                </span>
                <span className={step === 2 ? 'font-medium text-ink-primary' : 'text-ink-muted'}>
                  扫码确认授权
                </span>
              </div>
            </div>

            {step === 1 ? (
              <form
                id="drive-baidu-step1-form"
                noValidate
                onSubmit={handleDeviceStep1Submit}
                className="space-y-4"
              >
                <Input
                  label="网盘名称"
                  required
                  data-autofocus={mode === 'create' ? true : undefined}
                  value={name}
                  readOnly={mode === 'reauth'}
                  disabled={mode === 'reauth'}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="例如：我的百度网盘"
                  hint={mode === 'reauth' ? '续期模式保持原网盘名称不变。' : undefined}
                  error={fieldErrors.name}
                />

                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <Input
                    label="AppKey"
                    required={requiresAppKeys}
                    mono
                    data-autofocus={mode === 'reauth' ? true : undefined}
                    value={appKey}
                    onChange={(e) => setAppKey(e.target.value)}
                    placeholder={
                      requiresAppKeys
                        ? '输入百度应用 AppKey'
                        : `已保存（${drive?.app_id_mask}），留空复用`
                    }
                    error={fieldErrors.appKey}
                  />

                  <Input
                    label="SecretKey"
                    type="password"
                    required={requiresAppKeys}
                    mono
                    value={secretKey}
                    onChange={(e) => setSecretKey(e.target.value)}
                    placeholder={
                      requiresAppKeys ? '输入百度应用 SecretKey' : '留空复用已存 SecretKey'
                    }
                    error={fieldErrors.secretKey}
                  />
                </div>

                {renderStreamModeSelector()}

                <Slider
                  label="扫描限流阈值"
                  value={rateLimitQps}
                  min={0.5}
                  max={5.0}
                  step={0.1}
                  unit="QPS"
                  extraMeta="建议 1.0–2.5 QPS"
                  hint="范围 0.5–5.0 QPS，默认 2.0 QPS 可兼顾扫描速度与接口限流保护。"
                  onChange={setRateLimitQps}
                />

                {renderSandboxNotice()}

                {startError && (
                  <div
                    role="alert"
                    className="flex items-start gap-2 rounded-lg border border-status-danger-border bg-status-danger-bg px-3 py-2 text-[12px] text-status-danger-text"
                  >
                    <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={2} />
                    <span className="min-w-0 break-words leading-snug">{startError}</span>
                  </div>
                )}
              </form>
            ) : (
              <div className="space-y-4 py-1">
                {/* QR code area with optical white quiet zone */}
                <div className="flex flex-col items-center justify-center">
                  <div className="relative inline-flex items-center justify-center rounded-xl bg-white p-4 shadow-sm ring-1 ring-border-default">
                    {effectiveStatus === 'authorized' ? (
                      <div className="flex h-[212px] w-[212px] flex-col items-center justify-center gap-2.5 rounded-lg bg-surface-elevated p-4 text-center">
                        <CheckCircle2
                          className="h-10 w-10 text-status-ok-text"
                          strokeWidth={1.75}
                        />
                        <p className="text-[13.5px] font-semibold text-ink-primary">
                          授权成功
                        </p>
                        <p className="text-[12px] text-ink-muted">
                          凭证已加密保存，正在返回列表…
                        </p>
                      </div>
                    ) : !session && starting ? (
                      <div className="flex h-[212px] w-[212px] flex-col items-center justify-center gap-2.5 rounded-lg bg-surface-elevated p-4 text-center">
                        <RefreshCw
                          className="h-7 w-7 animate-spin text-accent-text"
                          strokeWidth={1.75}
                        />
                        <p className="text-[12.5px] font-medium text-ink-secondary">
                          正在生成授权二维码…
                        </p>
                      </div>
                    ) : (
                      <>
                        {session?.qr_image_data_url ? (
                          <img
                            src={session.qr_image_data_url}
                            width={212}
                            height={212}
                            alt="百度网盘设备码授权二维码"
                            className="h-[212px] w-[212px] select-none transition-opacity [image-rendering:pixelated]"
                          />
                        ) : (
                          <div className="h-[212px] w-[212px] rounded-lg bg-surface-subtle" />
                        )}

                        {(effectiveStatus === 'expired' ||
                          effectiveStatus === 'canceled' ||
                          effectiveStatus === 'failed') && (
                          <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 rounded-xl bg-surface/85 p-5 text-center backdrop-blur-[2px]">
                            <AlertCircle
                              className="h-7 w-7 text-status-warn-text"
                              strokeWidth={1.75}
                            />
                            <p className="text-[12.5px] font-medium text-ink-primary">
                              {statusMessage}
                            </p>
                            <Button
                              variant="primary"
                              size="sm"
                              loading={starting}
                              icon={<RefreshCw className="h-3.5 w-3.5" strokeWidth={1.75} />}
                              onClick={() => void startAuthSession()}
                            >
                              重新生成
                            </Button>
                          </div>
                        )}
                      </>
                    )}
                  </div>

                  {/* Status broadcast + countdown */}
                  <div className="mt-3.5 flex flex-wrap items-center justify-center gap-2.5">
                    <div role="status" aria-live="polite">
                      {effectiveStatus === 'waiting' && (
                        <Badge variant="neutral" dot>
                          等待扫码或输入设备码确认
                        </Badge>
                      )}
                      {effectiveStatus === 'authorized' && (
                        <Badge variant="ok" dot>
                          授权成功
                        </Badge>
                      )}
                      {effectiveStatus === 'expired' && (
                        <Badge variant="warn" dot>
                          授权码已过期
                        </Badge>
                      )}
                      {effectiveStatus === 'canceled' && (
                        <Badge variant="warn" dot>
                          已取消授权
                        </Badge>
                      )}
                      {effectiveStatus === 'failed' && (
                        <Badge variant="danger" dot>
                          授权失败
                        </Badge>
                      )}
                    </div>

                    {effectiveStatus === 'waiting' && (
                      <span
                        aria-live="off"
                        className={cn(
                          'font-mono text-[12px] tabular-nums',
                          remainingSeconds <= 30 ? 'text-status-warn-text' : 'text-ink-muted',
                        )}
                      >
                        有效期剩余 {formatCountdown(remainingSeconds)}
                      </span>
                    )}
                  </div>
                </div>

                {/* User code & verification URL */}
                {session && (
                  <div className="space-y-2 rounded-lg border border-border-default bg-surface-subtle px-3.5 py-3">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[12px] text-ink-muted">设备授权码 (user_code)</span>
                      <div className="flex items-center gap-2">
                        <span className="rounded border border-border-default bg-surface px-2.5 py-0.5 font-mono text-[14px] font-semibold tracking-wider text-ink-primary">
                          {session.user_code}
                        </span>
                        <CopyButton
                          value={session.user_code}
                          size="xs"
                          ariaLabel="复制设备授权码"
                        />
                      </div>
                    </div>
                    {session.verification_url && (
                      <div className="flex items-center justify-between gap-2 border-t border-border-subtle pt-2 text-[12px]">
                        <span className="shrink-0 text-ink-muted">验证页面</span>
                        {/^https:\/\//i.test(session.verification_url) ? (
                          <a
                            href={session.verification_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex min-w-0 items-center gap-1 font-mono text-[11.5px] text-accent-text hover:underline"
                          >
                            <span className="truncate">{session.verification_url}</span>
                            <ExternalLink className="h-3 w-3 shrink-0" strokeWidth={1.75} />
                          </a>
                        ) : (
                          <span className="min-w-0 truncate font-mono text-[11.5px] text-ink-secondary">
                            {session.verification_url}
                          </span>
                        )}
                      </div>
                    )}
                  </div>
                )}

                {startError && (
                  <div
                    role="alert"
                    className="flex items-start gap-2 rounded-lg border border-status-danger-border bg-status-danger-bg px-3 py-2 text-[12px] text-status-danger-text"
                  >
                    <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={2} />
                    <span className="min-w-0 break-words leading-snug">{startError}</span>
                  </div>
                )}
              </div>
            )}
          </>
        ) : (
          <form
            id="drive-baidu-manual-form"
            noValidate
            onSubmit={handleManualSubmit}
            className="space-y-4"
          >
            <Input
              label="网盘名称"
              required
              data-autofocus
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="例如：我的百度网盘"
              error={fieldErrors.name}
            />

            {renderStreamModeSelector()}

            <Slider
              label="扫描限流阈值"
              value={rateLimitQps}
              min={0.5}
              max={5.0}
              step={0.1}
              unit="QPS"
              extraMeta="建议 1.0–2.5 QPS"
              hint="范围 0.5–5.0 QPS，默认 2.0 QPS 可兼顾扫描速度与接口限流保护。"
              onChange={setRateLimitQps}
            />

            <div className="space-y-3 rounded-lg border border-border-subtle bg-surface-subtle/50 p-3.5">
              <Input
                label="Access Token"
                type="password"
                mono
                value={accessToken}
                onChange={(e) => setAccessToken(e.target.value)}
                placeholder="填写百度网盘 OAuth access_token"
                hint="若仅填写 Access Token（不填 Refresh Token），令牌到期后需手动更新或扫码续期。"
                error={fieldErrors.accessToken}
              />

              <Input
                label="Refresh Token（可选，用于自动续期）"
                type="password"
                mono
                value={refreshToken}
                onChange={(e) => setRefreshToken(e.target.value)}
                placeholder="填写 refresh_token（需同时填写 AppKey 与 SecretKey）"
                error={fieldErrors.refreshToken}
              />

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <Input
                  label="AppKey"
                  mono
                  required={Boolean(refreshToken.trim())}
                  value={appKey}
                  onChange={(e) => setAppKey(e.target.value)}
                  placeholder="自动续期需填写"
                  error={fieldErrors.appKey}
                />
                <Input
                  label="SecretKey"
                  type="password"
                  mono
                  required={Boolean(refreshToken.trim())}
                  value={secretKey}
                  onChange={(e) => setSecretKey(e.target.value)}
                  placeholder="自动续期需填写"
                  error={fieldErrors.secretKey}
                />
              </div>
            </div>

            {renderSandboxNotice()}

            {manualError && (
              <div
                role="alert"
                className="flex items-start gap-2 rounded-lg border border-status-danger-border bg-status-danger-bg px-3 py-2 text-[12px] text-status-danger-text"
              >
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={2} />
                <span className="min-w-0 break-words leading-snug">{manualError}</span>
              </div>
            )}
          </form>
        )}
      </div>
    </Modal>
  );
}
