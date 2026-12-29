import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  RefreshCw,
  Smartphone,
} from 'lucide-react';
import { api, getErrorMessage } from '../../lib/api-client';
import { cn } from '../../lib/cn';
import type {
  Drive115AuthPollStatus,
  Drive115AuthStartResponse,
  DriveItem,
} from '../../types/admin';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Input } from '../../components/ui/Input';
import { Modal } from '../../components/ui/Modal';
import { Slider } from '../../components/ui/Slider';
import { useToast } from '../../components/ui/Toast';

interface Drive115AuthModalProps {
  open: boolean;
  mode: 'create' | 'reauth';
  drive?: DriveItem | null;
  onClose: () => void;
  onAuthorized?: (drive: DriveItem) => void;
}

const APP_ID_REGEX = /^[A-Za-z0-9_-]+$/;

function formatCountdown(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(totalSeconds));
  const minutes = Math.floor(safe / 60);
  const seconds = safe % 60;
  return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`;
}

export function Drive115AuthModal({
  open,
  mode,
  drive,
  onClose,
  onAuthorized,
}: Drive115AuthModalProps) {
  const queryClient = useQueryClient();
  const toast = useToast();

  const [step, setStep] = useState<1 | 2>(1);
  const [name, setName] = useState('');
  const [appId, setAppId] = useState('');
  const [rateLimitQps, setRateLimitQps] = useState(1.0);
  const [fieldErrors, setFieldErrors] = useState<{ name?: string; appId?: string }>({});
  const [startError, setStartError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [session, setSession] = useState<Drive115AuthStartResponse | null>(null);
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
    await api.drives.cancel115Auth(sid).catch(() => undefined);
  }, []);

  const clearCloseTimer = useCallback(() => {
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = null;
    }
  }, []);

  // Reset form state when modal opens/closes
  useEffect(() => {
    if (!open) {
      clearCloseTimer();
      void cancelUnfinishedSession();
      setStep(1);
      setSession(null);
      setAppId('');
      setFieldErrors({});
      setStartError(null);
      setStarting(false);
      handledSuccessRef.current = false;
      return;
    }

    handledSuccessRef.current = false;
    setStep(1);
    setSession(null);
    setFieldErrors({});
    setStartError(null);
    setStarting(false);

    if (mode === 'reauth' && drive) {
      setName(drive.name);
      setAppId('');
      setRateLimitQps(Math.min(3.0, Math.max(0.5, drive.rate_limit_qps || 1.0)));
    } else {
      setName('');
      setAppId('');
      setRateLimitQps(1.0);
    }
  }, [open, mode, drive, clearCloseTimer, cancelUnfinishedSession]);

  // Ensure cleanup on unmount
  useEffect(() => {
    return () => {
      clearCloseTimer();
      void cancelUnfinishedSession();
    };
  }, [clearCloseTimer, cancelUnfinishedSession]);

  const {
    data: pollData,
    error: pollError,
  } = useQuery({
    queryKey: ['drive-115-auth', session?.session_id],
    queryFn: () => api.drives.poll115AuthStatus(session!.session_id),
    enabled: open && step === 2 && !starting && Boolean(session?.session_id),
    refetchInterval: (query) => {
      const current = query.state.data;
      const status = current?.status;
      if (status === 'authorized' || status === 'expired' || status === 'canceled' || status === 'failed') {
        return false;
      }
      const exp = Date.parse(current?.expires_at ?? session?.expires_at ?? '');
      if (!Number.isNaN(exp) && Date.now() >= exp) {
        return false;
      }
      return session?.poll_interval_ms || 2000;
    },
    retry: 0,
  });

  const expiresAtIso = pollData?.expires_at ?? session?.expires_at ?? '';
  const expiresAtMs = Date.parse(expiresAtIso);
  const remainingSeconds = Number.isNaN(expiresAtMs)
    ? 0
    : Math.max(0, Math.ceil((expiresAtMs - nowTick) / 1000));

  const rawStatus: Drive115AuthPollStatus = pollData?.status ?? 'waiting';
  const isLocalExpired = Boolean(
    session &&
      (rawStatus === 'waiting' || rawStatus === 'scanned') &&
      !Number.isNaN(expiresAtMs) &&
      remainingSeconds <= 0,
  );
  const effectiveStatus: Drive115AuthPollStatus =
    !session && startError
      ? 'failed'
      : pollError
        ? 'failed'
        : isLocalExpired
          ? 'expired'
          : rawStatus;

  // Countdown tick while waiting or scanned
  useEffect(() => {
    if (!open || step !== 2 || !session) return;
    if (effectiveStatus !== 'waiting' && effectiveStatus !== 'scanned') return;
    setNowTick(Date.now());
    const id = window.setInterval(() => {
      setNowTick(Date.now());
    }, 1000);
    return () => window.clearInterval(id);
  }, [open, step, session, effectiveStatus]);

  // Handle terminal authorized transition
  useEffect(() => {
    if (!open || step !== 2 || effectiveStatus !== 'authorized' || handledSuccessRef.current) {
      return;
    }
    handledSuccessRef.current = true;
    unfinishedSessionIdRef.current = null;

    void queryClient.invalidateQueries({ queryKey: ['drives'] });
    void queryClient.invalidateQueries({ queryKey: ['dashboard'] });
    void queryClient.invalidateQueries({ queryKey: ['libraries'] });

    const driveName = pollData?.drive?.name || name.trim() || '115 开放平台';
    toast.success(
      mode === 'reauth'
        ? `「${driveName}」授权凭证已续期`
        : `已绑定 115 开放平台「${driveName}」`,
    );

    if (pollData?.drive) {
      onAuthorized?.(pollData.drive);
    }

    closeTimerRef.current = window.setTimeout(() => {
      onCloseRef.current();
    }, 800);
  }, [open, step, effectiveStatus, pollData, mode, name, queryClient, toast, onAuthorized]);

  const validateStep1 = (): boolean => {
    const next: { name?: string; appId?: string } = {};
    const trimmedName = name.trim();
    if (!trimmedName) {
      next.name = '请输入账号名称';
    } else if (trimmedName.length > 128) {
      next.name = '账号名称不能超过 128 个字符';
    }

    const trimmedAppId = appId.trim();
    if (mode === 'create') {
      if (!trimmedAppId) {
        next.appId = '请输入 115 开放平台 AppID';
      } else if (!APP_ID_REGEX.test(trimmedAppId)) {
        next.appId = 'AppID 仅支持字母、数字、下划线或短横线';
      }
    } else if (trimmedAppId && !APP_ID_REGEX.test(trimmedAppId)) {
      next.appId = 'AppID 仅支持字母、数字、下划线或短横线';
    }

    setFieldErrors(next);
    return Object.keys(next).length === 0;
  };

  const startAuthSession = async () => {
    if (starting || !validateStep1()) return;
    setStarting(true);
    setStartError(null);
    setSession(null);
    handledSuccessRef.current = false;

    try {
      await cancelUnfinishedSession();
      const clampedQps = Math.min(3.0, Math.max(0.5, Number(rateLimitQps.toFixed(1))));
      const res = await api.drives.start115Auth({
        drive_id: mode === 'reauth' ? (drive?.id ?? null) : null,
        name: name.trim(),
        app_id: appId.trim() || null,
        rate_limit_qps: clampedQps,
      });
      unfinishedSessionIdRef.current = res.session_id;
      setSession(res);
      setNowTick(Date.now());
      setStep(2);
    } catch (err) {
      setStartError(getErrorMessage(err, '生成授权二维码失败，请检查 AppID 或网络状态'));
    } finally {
      setStarting(false);
    }
  };

  const handleStep1Submit = (event: FormEvent) => {
    event.preventDefault();
    void startAuthSession();
  };

  const handleBackToStep1 = () => {
    if (effectiveStatus === 'authorized' || starting) return;
    void cancelUnfinishedSession();
    setSession(null);
    setStartError(null);
    setStep(1);
  };

  const handleClose = () => {
    if (effectiveStatus === 'authorized') return;
    void cancelUnfinishedSession();
    onClose();
  };

  const step1Title =
    mode === 'reauth' ? '重新扫码续期 115 开放平台' : '绑定 115 开放平台（官方 PKCE OAuth）';

  const statusMessage =
    !session && startError
      ? startError
      : pollError
        ? getErrorMessage(pollError, '轮询授权状态失败，请刷新二维码重试')
        : effectiveStatus === 'expired'
          ? '二维码已过期，请点击刷新重新生成'
          : effectiveStatus === 'canceled'
            ? '手机端已取消本次授权'
            : pollData?.message || '授权失败，请刷新二维码重试';

  return (
    <Modal
      open={open}
      onClose={handleClose}
      size="md"
      closeOnBackdrop={
        step === 1
          ? !starting
          : !starting && effectiveStatus !== 'scanned' && effectiveStatus !== 'authorized'
      }
      title={step === 1 ? step1Title : '手机 115 App 扫码授权'}
      footer={
        step === 1 ? (
          <div className="flex w-full items-center justify-end gap-2">
            <Button variant="ghost" onClick={handleClose} disabled={starting}>
              取消
            </Button>
            <Button
              type="submit"
              form="drive-115-step1-form"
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
                刷新二维码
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
              手机扫码授权
            </span>
          </div>
        </div>

        {step === 1 ? (
          <form
            id="drive-115-step1-form"
            noValidate
            onSubmit={handleStep1Submit}
            className="space-y-4"
          >
            <Input
              label="账号名称"
              required
              data-autofocus={mode === 'create' ? true : undefined}
              value={name}
              readOnly={mode === 'reauth'}
              disabled={mode === 'reauth'}
              onChange={(e) => setName(e.target.value)}
              placeholder="例如：我的 115 主盘"
              hint={mode === 'reauth' ? '续期模式保持原网盘名称不变。' : undefined}
              error={fieldErrors.name}
            />

            <Input
              label="115 开放平台 AppID (client_id)"
              required={mode === 'create'}
              mono
              data-autofocus={mode === 'reauth' ? true : undefined}
              value={appId}
              onChange={(e) => setAppId(e.target.value)}
              placeholder={
                mode === 'reauth'
                  ? `已保存（${drive?.app_id_mask ?? '••••'}），留空复用原 AppID`
                  : '例如：10019xxxx'
              }
              hint="在 115 开放平台开发者后台获取的应用 ID，无需填写 AppSecret。"
              error={fieldErrors.appId}
            />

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

            <div className="flex items-start gap-2.5 rounded-lg border border-border-default bg-surface-subtle px-3.5 py-2.5 text-[12px] leading-relaxed text-ink-secondary">
              <Smartphone
                className="mt-0.5 h-4 w-4 shrink-0 text-status-info-text"
                strokeWidth={1.75}
              />
              <div>
                <div className="font-medium text-ink-primary">115 多端登录提示</div>
                <p className="mt-0.5 text-ink-muted">
                  单个 AppID 最多同时保留 2 台设备授权，超出后最早登录设备的 Refresh Token 将被自动顶下线。
                </p>
              </div>
            </div>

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
                  <div className="flex h-[220px] w-[220px] flex-col items-center justify-center gap-2.5 rounded-lg bg-surface-elevated p-4 text-center">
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
                  <div className="flex h-[220px] w-[220px] flex-col items-center justify-center gap-2.5 rounded-lg bg-surface-elevated p-4 text-center">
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
                        width={220}
                        height={220}
                        alt="115 开放平台授权二维码"
                        className={cn(
                          'h-[220px] w-[220px] select-none transition-opacity [image-rendering:pixelated]',
                          effectiveStatus === 'scanned' && 'opacity-35',
                        )}
                      />
                    ) : (
                      <div className="h-[220px] w-[220px] rounded-lg bg-surface-subtle" />
                    )}

                    {effectiveStatus === 'scanned' && (
                      <div className="absolute inset-0 flex items-center justify-center p-4">
                        <div className="flex items-center gap-2 rounded-lg border border-status-info-border bg-surface-elevated/95 px-3.5 py-2 text-[12.5px] font-medium text-ink-primary shadow-md">
                          <Smartphone
                            className="h-4 w-4 shrink-0 text-status-info-text"
                            strokeWidth={1.75}
                          />
                          <span>已扫码，请在手机端点击确认</span>
                        </div>
                      </div>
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
                          刷新二维码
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
                      等待手机 115 App 扫码
                    </Badge>
                  )}
                  {effectiveStatus === 'scanned' && (
                    <Badge variant="info" dot>
                      已扫码 · 待手机确认
                    </Badge>
                  )}
                  {effectiveStatus === 'authorized' && (
                    <Badge variant="ok" dot>
                      授权成功
                    </Badge>
                  )}
                  {effectiveStatus === 'expired' && (
                    <Badge variant="warn" dot>
                      二维码已过期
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

                {(effectiveStatus === 'waiting' || effectiveStatus === 'scanned') && (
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

            {startError && (
              <div
                role="alert"
                className="flex items-start gap-2 rounded-lg border border-status-danger-border bg-status-danger-bg px-3 py-2 text-[12px] text-status-danger-text"
              >
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={2} />
                <span className="min-w-0 break-words leading-snug">{startError}</span>
              </div>
            )}

            <div className="flex items-start gap-2.5 rounded-lg border border-border-default bg-surface-subtle px-3.5 py-2.5 text-[12px] leading-relaxed text-ink-secondary">
              <Smartphone
                className="mt-0.5 h-4 w-4 shrink-0 text-status-info-text"
                strokeWidth={1.75}
              />
              <p className="text-ink-muted">
                请打开手机 115 App「扫一扫」确认授权；单 AppID 最多保留 2 台设备登录，授权凭证将加密存储于服务端。
              </p>
            </div>
          </div>
        )}
      </div>
    </Modal>
  );
}
