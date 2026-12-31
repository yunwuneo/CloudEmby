import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  ChevronRight,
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
    label: '服务端中转（推荐）',
    hint: '由服务端转发视频流，播放大文件更稳定。',
  },
  {
    value: 'redirect',
    label: '网盘直连',
    hint: '直接返回网盘临时地址，节省服务端带宽。',
  },
];

const BAIDU_APP_KEY_RE = /^[A-Za-z0-9_-]{1,128}$/;

function isHttpsUrl(raw: string): boolean {
  try {
    return new URL(raw).protocol === 'https:';
  } catch {
    return false;
  }
}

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
  const openRef = useRef(open);
  openRef.current = open;
  const mountedRef = useRef(true);
  const startSeqRef = useRef(0);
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

  // Reset state and clear plaintext credentials when modal opens/closes
  useEffect(() => {
    if (!open) {
      startSeqRef.current += 1;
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
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      startSeqRef.current += 1;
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
        ? `「${driveName}」已完成重新授权`
        : `已连接百度网盘「${driveName}」`,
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
        next.appKey = '请输入 AppKey';
      } else if (!BAIDU_APP_KEY_RE.test(trimmedAppKey)) {
        next.appKey = 'AppKey 仅支持字母、数字、下划线或短横线';
      }
      if (!trimmedSecretKey) {
        next.secretKey = '请输入 SecretKey';
      }
    } else if (trimmedAppKey && !BAIDU_APP_KEY_RE.test(trimmedAppKey)) {
      next.appKey = 'AppKey 仅支持字母、数字、下划线或短横线';
    }

    setFieldErrors(next);
    return Object.keys(next).length === 0;
  };

  const startAuthSession = async () => {
    if (starting || !validateDeviceStep1()) return;
    const seq = ++startSeqRef.current;
    setStarting(true);
    setStartError(null);
    setSession(null);
    handledSuccessRef.current = false;

    try {
      await cancelUnfinishedSession();
      if (seq !== startSeqRef.current || !openRef.current || !mountedRef.current) return;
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
      if (seq !== startSeqRef.current || !openRef.current || !mountedRef.current) {
        void api.drives.cancelBaiduAuth(res.session_id).catch(() => undefined);
        return;
      }
      unfinishedSessionIdRef.current = res.session_id;
      setSession(res);
      setNowTick(Date.now());
      setStep(2);
    } catch (err) {
      if (seq !== startSeqRef.current || !openRef.current || !mountedRef.current) return;
      setStartError(getErrorMessage(err, '生成二维码失败，请检查应用凭据或网络状态'));
    } finally {
      if (seq === startSeqRef.current && openRef.current && mountedRef.current) {
        setStarting(false);
      }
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
      toast.success(`已连接百度网盘「${created.name}」`);
      onAuthorized?.(created);
      onClose();
    },
    onError: (err) => {
      setManualError(getErrorMessage(err, '连接百度网盘失败，请检查令牌或应用凭据'));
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
      next.accessToken = '请填写 Access Token，或填写 Refresh Token 及应用凭据';
      next.refreshToken = '未填写 Access Token 时需提供 Refresh Token';
    }

    if (hasRefresh) {
      if (!appKey.trim()) {
        next.appKey = '自动续期需填写 AppKey';
      }
      if (!secretKey.trim()) {
        next.secretKey = '自动续期需填写 SecretKey';
      }
    }
    if (appKey.trim() && !BAIDU_APP_KEY_RE.test(appKey.trim())) {
      next.appKey = 'AppKey 仅支持字母、数字、下划线或短横线';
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
    startSeqRef.current += 1;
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
    startSeqRef.current += 1;
    void cancelUnfinishedSession();
    setSession(null);
    setStartError(null);
    setStep(1);
  };

  const handleClose = () => {
    if (effectiveStatus === 'authorized' || manualMutation.isPending) return;
    startSeqRef.current += 1;
    void cancelUnfinishedSession();
    onClose();
  };

  const modalTitle = mode === 'reauth' ? '重新授权百度网盘' : '连接百度网盘';

  const statusMessage =
    !session && startError
      ? startError
      : pollError
        ? getErrorMessage(pollError, '获取授权状态失败，请刷新重试')
        : effectiveStatus === 'expired'
          ? '授权已过期，请重新生成'
          : effectiveStatus === 'canceled'
            ? '授权已取消'
            : pollData?.message || '授权失败，请重新生成';

  const renderStreamModeSelector = () => (
    <div className="space-y-2">
      <div className="text-[12.5px] font-medium text-ink-secondary">播放方式</div>
      <SegmentedControl<BaiduStreamMode>
        ariaLabel="播放方式"
        value={streamMode}
        onChange={setStreamMode}
        options={STREAM_MODE_OPTIONS.map((opt) => ({
          value: opt.value,
          label: opt.label,
        }))}
      />
      <p className="text-[12px] leading-[18px] text-ink-muted">
        {STREAM_MODE_OPTIONS.find((o) => o.value === streamMode)?.hint}
      </p>
    </div>
  );

  const renderAdvancedRateLimit = () => (
    <details className="group border-t border-border-subtle pt-3">
      <summary className="flex cursor-pointer list-none items-center gap-1.5 text-[12.5px] font-medium text-ink-secondary hover:text-ink-primary select-none [&::-webkit-details-marker]:hidden">
        <ChevronRight
          className="h-3.5 w-3.5 text-ink-muted transition-transform duration-150 group-open:rotate-90"
          strokeWidth={1.65}
        />
        <span>高级选项</span>
      </summary>
      <div className="mt-3">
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
      </div>
    </details>
  );

  const renderSandboxNotice = () => (
    <p className="flex items-start gap-2 text-[12px] leading-[18px] text-ink-muted">
      <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={1.65} />
      <span>
        普通自建应用仅可访问 <span className="font-mono text-ink-secondary">/apps/&lt;应用名&gt;</span> 目录，全盘访问需在百度开放平台申请权限。
      </span>
    </p>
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
              size="sm"
              onClick={handleClose}
              disabled={manualMutation.isPending}
            >
              取消
            </Button>
            <Button
              type="submit"
              form="drive-baidu-manual-form"
              variant="primary"
              size="sm"
              loading={manualMutation.isPending}
            >
              保存并连接
            </Button>
          </div>
        ) : step === 1 ? (
          <div className="flex w-full items-center justify-end gap-2">
            <Button variant="ghost" size="sm" onClick={handleClose} disabled={starting}>
              取消
            </Button>
            <Button
              type="submit"
              form="drive-baidu-step1-form"
              variant="primary"
              size="sm"
              loading={starting}
            >
              <span>生成二维码</span>
              <ArrowRight className="h-3.5 w-3.5" strokeWidth={1.65} />
            </Button>
          </div>
        ) : (
          <div className="flex w-full items-center justify-between gap-2">
            <Button
              variant="ghost"
              size="sm"
              icon={<ArrowLeft className="h-3.5 w-3.5" strokeWidth={1.65} />}
              onClick={handleBackToStep1}
              disabled={effectiveStatus === 'authorized' || starting}
            >
              返回修改
            </Button>
            <div className="flex items-center gap-2">
              <Button
                variant="secondary"
                size="sm"
                icon={<RefreshCw className="h-3.5 w-3.5" strokeWidth={1.65} />}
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
          <SegmentedControl<BaiduBindTab>
            ariaLabel="接入方式"
            value={tab}
            onChange={handleTabChange}
            className="w-full justify-center [&>button]:flex-1"
            options={[
              { value: 'device_oauth', label: '扫码授权' },
              { value: 'manual_token', label: '手动令牌' },
            ]}
          />
        )}

        {tab === 'device_oauth' ? (
          <>
            {/* Compact step indicator */}
            <div className="flex items-center gap-2.5 text-[12px]">
              <div className="flex items-center gap-1.5">
                <span
                  className={cn(
                    'inline-flex h-5 w-5 items-center justify-center rounded-full font-mono text-[11px] font-medium tabular-nums',
                    step === 2
                      ? 'bg-status-ok-bg text-status-ok-text'
                      : 'bg-accent-soft text-accent-text',
                  )}
                >
                  {step === 2 ? <Check className="h-3 w-3" strokeWidth={1.65} /> : '1'}
                </span>
                <span className={step === 1 ? 'font-medium text-ink-primary' : 'text-ink-muted'}>
                  基本配置
                </span>
              </div>
              <div className="h-px flex-1 bg-border-subtle" aria-hidden="true" />
              <div className="flex items-center gap-1.5">
                <span
                  className={cn(
                    'inline-flex h-5 w-5 items-center justify-center rounded-full font-mono text-[11px] font-medium tabular-nums',
                    step === 2
                      ? 'bg-accent-soft text-accent-text'
                      : 'bg-surface-subtle text-ink-muted',
                  )}
                >
                  2
                </span>
                <span className={step === 2 ? 'font-medium text-ink-primary' : 'text-ink-muted'}>
                  扫码确认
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
                  label="名称"
                  required
                  data-autofocus={mode === 'create' ? true : undefined}
                  value={name}
                  readOnly={mode === 'reauth'}
                  disabled={mode === 'reauth'}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="例如：百度归档盘"
                  hint={mode === 'reauth' ? '重新授权将沿用当前名称。' : undefined}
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
                        ? '输入应用 AppKey'
                        : `已存 ${drive?.app_id_mask}，留空复用`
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
                      requiresAppKeys ? '输入应用 SecretKey' : '留空复用已存 SecretKey'
                    }
                    error={fieldErrors.secretKey}
                  />
                </div>

                {renderStreamModeSelector()}

                {renderAdvancedRateLimit()}

                {renderSandboxNotice()}

                {startError && (
                  <div
                    role="alert"
                    className="flex items-start gap-2 text-[12px] leading-[18px] text-status-danger-text"
                  >
                    <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={1.65} />
                    <span className="min-w-0 break-words">{startError}</span>
                  </div>
                )}
              </form>
            ) : (
              <div className="space-y-4 py-1">
                {/* QR code area with pure white quiet zone in both light and dark modes */}
                <div className="flex flex-col items-center justify-center">
                  <div className="relative inline-flex items-center justify-center rounded-lg border border-border-default bg-white p-4">
                    {effectiveStatus === 'authorized' ? (
                      <div className="flex h-[212px] w-[212px] flex-col items-center justify-center gap-2.5 rounded-md bg-surface-elevated p-4 text-center">
                        <CheckCircle2
                          className="h-9 w-9 text-status-ok-text"
                          strokeWidth={1.65}
                        />
                        <p className="text-[13.5px] font-semibold text-ink-primary">授权成功</p>
                        <p className="text-[12px] text-ink-muted">凭据已保存，正在返回…</p>
                      </div>
                    ) : !session && starting ? (
                      <div className="flex h-[212px] w-[212px] flex-col items-center justify-center gap-2.5 rounded-md bg-surface-elevated p-4 text-center">
                        <RefreshCw
                          className="h-6 w-6 animate-spin text-ink-muted"
                          strokeWidth={1.65}
                        />
                        <p className="text-[12.5px] text-ink-secondary">正在生成二维码…</p>
                      </div>
                    ) : (
                      <>
                        {session?.qr_image_data_url?.startsWith('data:image/') ? (
                          <img
                            src={session.qr_image_data_url}
                            width={212}
                            height={212}
                            alt="百度网盘授权二维码"
                            className="h-[212px] w-[212px] select-none transition-opacity [image-rendering:pixelated]"
                          />
                        ) : (
                          <div className="h-[212px] w-[212px] rounded-md bg-surface-subtle" />
                        )}

                        {(effectiveStatus === 'expired' ||
                          effectiveStatus === 'canceled' ||
                          effectiveStatus === 'failed') && (
                          <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 rounded-lg bg-surface-elevated/92 p-5 text-center backdrop-blur-[2px]">
                            <AlertCircle
                              className="h-6 w-6 text-status-warn-text"
                              strokeWidth={1.65}
                            />
                            <p className="text-[12.5px] font-medium text-ink-primary">
                              {statusMessage}
                            </p>
                            <Button
                              variant="primary"
                              size="sm"
                              loading={starting}
                              icon={<RefreshCw className="h-3.5 w-3.5" strokeWidth={1.65} />}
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
                          等待扫码或输入授权码
                        </Badge>
                      )}
                      {effectiveStatus === 'authorized' && (
                        <Badge variant="ok" dot>
                          授权成功
                        </Badge>
                      )}
                      {effectiveStatus === 'expired' && (
                        <Badge variant="warn" dot>
                          授权已过期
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
                        剩余 {formatCountdown(remainingSeconds)}
                      </span>
                    )}
                  </div>
                </div>

                {/* User code & verification URL */}
                {session && (
                  <div className="divide-y divide-border-subtle border-y border-border-subtle text-[12.5px]">
                    <div className="flex items-center justify-between gap-2 py-2.5">
                      <span className="text-ink-muted">授权码</span>
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-[14px] font-semibold tracking-wider text-ink-primary tabular-nums select-all">
                          {session.user_code}
                        </span>
                        <CopyButton
                          value={session.user_code}
                          size="xs"
                          variant="ghost"
                          ariaLabel="复制授权码"
                        />
                      </div>
                    </div>
                    {session.verification_url && (
                      <div className="flex items-center justify-between gap-3 py-2.5">
                        <span className="shrink-0 text-ink-muted">验证地址</span>
                        {isHttpsUrl(session.verification_url) ? (
                          <a
                            href={session.verification_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex min-w-0 items-center gap-1 font-mono text-[12px] text-accent-text hover:underline"
                          >
                            <span className="truncate">{session.verification_url}</span>
                            <ExternalLink className="h-3.5 w-3.5 shrink-0" strokeWidth={1.65} />
                          </a>
                        ) : (
                          <span className="min-w-0 truncate font-mono text-[12px] text-ink-secondary">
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
                    className="flex items-start gap-2 text-[12px] leading-[18px] text-status-danger-text"
                  >
                    <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={1.65} />
                    <span className="min-w-0 break-words">{startError}</span>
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
              label="名称"
              required
              data-autofocus
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="例如：百度归档盘"
              error={fieldErrors.name}
            />

            {renderStreamModeSelector()}

            <div className="space-y-3 border-t border-border-subtle pt-4">
              <Input
                label="Access Token"
                type="password"
                mono
                value={accessToken}
                onChange={(e) => setAccessToken(e.target.value)}
                placeholder="填写百度网盘 Access Token"
                hint="未填写 Refresh Token 时，令牌过期后需手动更新。"
                error={fieldErrors.accessToken}
              />

              <Input
                label="Refresh Token（可选，用于自动续期）"
                type="password"
                mono
                value={refreshToken}
                onChange={(e) => setRefreshToken(e.target.value)}
                placeholder="填写 Refresh Token（需配合 AppKey 与 SecretKey）"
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

            {renderAdvancedRateLimit()}

            {renderSandboxNotice()}

            {manualError && (
              <div
                role="alert"
                className="flex items-start gap-2 text-[12px] leading-[18px] text-status-danger-text"
              >
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={1.65} />
                <span className="min-w-0 break-words">{manualError}</span>
              </div>
            )}
          </form>
        )}
      </div>
    </Modal>
  );
}
