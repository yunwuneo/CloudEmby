import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  ChevronRight,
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
      startSeqRef.current += 1;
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
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      startSeqRef.current += 1;
      clearCloseTimer();
      void cancelUnfinishedSession();
    };
  }, [clearCloseTimer, cancelUnfinishedSession]);

  const { data: pollData, error: pollError } = useQuery({
    queryKey: ['drive-115-auth', session?.session_id],
    queryFn: () => api.drives.poll115AuthStatus(session!.session_id),
    enabled: open && step === 2 && !starting && Boolean(session?.session_id),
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

    const driveName = pollData?.drive?.name || name.trim() || '115 网盘';
    toast.success(
      mode === 'reauth'
        ? `「${driveName}」已完成重新授权`
        : `已连接 115 网盘「${driveName}」`,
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
      next.name = '请输入网盘名称';
    } else if (trimmedName.length > 128) {
      next.name = '网盘名称不能超过 128 个字符';
    }

    const trimmedAppId = appId.trim();
    if (mode === 'create') {
      if (!trimmedAppId) {
        next.appId = '请输入 AppID';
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
    const seq = ++startSeqRef.current;
    setStarting(true);
    setStartError(null);
    setSession(null);
    handledSuccessRef.current = false;

    try {
      await cancelUnfinishedSession();
      if (seq !== startSeqRef.current || !openRef.current || !mountedRef.current) return;
      const clampedQps = Math.min(3.0, Math.max(0.5, Number(rateLimitQps.toFixed(1))));
      const res = await api.drives.start115Auth({
        drive_id: mode === 'reauth' ? (drive?.id ?? null) : null,
        name: name.trim(),
        app_id: appId.trim() || null,
        rate_limit_qps: clampedQps,
      });
      if (seq !== startSeqRef.current || !openRef.current || !mountedRef.current) {
        void api.drives.cancel115Auth(res.session_id).catch(() => undefined);
        return;
      }
      unfinishedSessionIdRef.current = res.session_id;
      setSession(res);
      setNowTick(Date.now());
      setStep(2);
    } catch (err) {
      if (seq !== startSeqRef.current || !openRef.current || !mountedRef.current) return;
      setStartError(getErrorMessage(err, '生成二维码失败，请检查 AppID 或网络状态'));
    } finally {
      if (seq === startSeqRef.current && openRef.current && mountedRef.current) {
        setStarting(false);
      }
    }
  };

  const handleStep1Submit = (event: FormEvent) => {
    event.preventDefault();
    void startAuthSession();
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
    if (effectiveStatus === 'authorized') return;
    startSeqRef.current += 1;
    void cancelUnfinishedSession();
    onClose();
  };

  const modalTitle =
    step === 2
      ? mode === 'reauth'
        ? '重新授权 115 网盘'
        : '手机扫码确认'
      : mode === 'reauth'
        ? '重新授权 115 网盘'
        : '连接 115 网盘';

  const statusMessage =
    !session && startError
      ? startError
      : pollError
        ? getErrorMessage(pollError, '获取授权状态失败，请刷新重试')
        : effectiveStatus === 'expired'
          ? '二维码已过期，请刷新重试'
          : effectiveStatus === 'canceled'
            ? '已在手机端取消授权'
            : pollData?.message || '授权失败，请刷新重试';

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
      title={modalTitle}
      footer={
        step === 1 ? (
          <div className="flex w-full items-center justify-end gap-2">
            <Button variant="ghost" size="sm" onClick={handleClose} disabled={starting}>
              取消
            </Button>
            <Button
              type="submit"
              form="drive-115-step1-form"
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
              手机扫码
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
              label="名称"
              required
              data-autofocus={mode === 'create' ? true : undefined}
              value={name}
              readOnly={mode === 'reauth'}
              disabled={mode === 'reauth'}
              onChange={(e) => setName(e.target.value)}
              placeholder="例如：我的 115 主盘"
              hint={mode === 'reauth' ? '重新授权将沿用当前名称。' : undefined}
              error={fieldErrors.name}
            />

            <Input
              label="AppID"
              required={mode === 'create'}
              mono
              data-autofocus={mode === 'reauth' ? true : undefined}
              value={appId}
              onChange={(e) => setAppId(e.target.value)}
              placeholder={
                mode === 'reauth'
                  ? `已存 ${drive?.app_id_mask ?? '••••'}，留空复用`
                  : '例如：10019xxxx'
              }
              hint="在 115 开放平台获取的应用 ID，无需填写密钥。"
              error={fieldErrors.appId}
            />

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
                  max={3.0}
                  step={0.1}
                  unit="QPS"
                  hint="默认 1.0 QPS，建议不超过 1.5 QPS。"
                  onChange={setRateLimitQps}
                />
              </div>
            </details>

            <p className="flex items-start gap-2 text-[12px] leading-[18px] text-ink-muted">
              <Smartphone className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={1.65} />
              <span>单个 AppID 最多同时保留 2 台设备登录，超出后较早设备将自动下线。</span>
            </p>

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
                  <div className="flex h-[216px] w-[216px] flex-col items-center justify-center gap-2.5 rounded-md bg-surface-elevated p-4 text-center">
                    <CheckCircle2
                      className="h-9 w-9 text-status-ok-text"
                      strokeWidth={1.65}
                    />
                    <p className="text-[13.5px] font-semibold text-ink-primary">授权成功</p>
                    <p className="text-[12px] text-ink-muted">凭据已保存，正在返回…</p>
                  </div>
                ) : !session && starting ? (
                  <div className="flex h-[216px] w-[216px] flex-col items-center justify-center gap-2.5 rounded-md bg-surface-elevated p-4 text-center">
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
                        width={216}
                        height={216}
                        alt="115 网盘授权二维码"
                        className={cn(
                          'h-[216px] w-[216px] select-none transition-opacity [image-rendering:pixelated]',
                          effectiveStatus === 'scanned' && 'opacity-30',
                        )}
                      />
                    ) : (
                      <div className="h-[216px] w-[216px] rounded-md bg-surface-subtle" />
                    )}

                    {effectiveStatus === 'scanned' && (
                      <div className="absolute inset-0 flex items-center justify-center p-4">
                        <div className="flex items-center gap-2 rounded-lg border border-border-default bg-surface-elevated px-3.5 py-2 text-[12.5px] font-medium text-ink-primary shadow-float">
                          <Smartphone
                            className="h-4 w-4 shrink-0 text-status-info-text"
                            strokeWidth={1.65}
                          />
                          <span>已扫码，请在手机确认</span>
                        </div>
                      </div>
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
                      等待 115 App 扫码
                    </Badge>
                  )}
                  {effectiveStatus === 'scanned' && (
                    <Badge variant="info" dot>
                      已扫码 · 等待确认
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
                    剩余 {formatCountdown(remainingSeconds)}
                  </span>
                )}
              </div>
            </div>

            {startError && (
              <div
                role="alert"
                className="flex items-start gap-2 text-[12px] leading-[18px] text-status-danger-text"
              >
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={1.65} />
                <span className="min-w-0 break-words">{startError}</span>
              </div>
            )}

            <p className="text-center text-[12px] leading-[18px] text-ink-muted">
              打开手机 115 App 扫一扫完成授权确认。
            </p>
          </div>
        )}
      </div>
    </Modal>
  );
}
