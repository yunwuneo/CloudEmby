import { Link } from 'react-router-dom';
import {
  CheckCircle2,
  Cloud,
  HardDrive,
  Pencil,
  PlugZap,
  QrCode,
  ShieldAlert,
  Trash2,
  XCircle,
} from 'lucide-react';
import type { DriveAuthStatus, DriveItem, DriveTestResponse } from '../../types/admin';
import { formatDateTime } from '../../lib/format';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { Switch } from '../../components/ui/Switch';
import { cn } from '../../lib/cn';

interface DriveCardProps {
  drive: DriveItem;
  testing: boolean;
  toggling: boolean;
  testResult?: DriveTestResponse | null;
  onTest: () => void;
  onToggle: (enabled: boolean) => void;
  onReauth: () => void;
  onEdit: () => void;
  onDelete: () => void;
}

function formatTokenValidity(
  expiresAt: string | null,
  authStatus: DriveAuthStatus | null,
): { text: string; toneClass: string } {
  if (authStatus === 'reauth_required') {
    return { text: '已失效', toneClass: 'text-status-danger-text font-medium' };
  }
  if (!expiresAt) {
    return { text: '—', toneClass: 'text-ink-secondary' };
  }
  const ts = Date.parse(expiresAt);
  if (Number.isNaN(ts)) {
    return { text: '—', toneClass: 'text-ink-secondary' };
  }
  const diffMs = ts - Date.now();
  if (diffMs <= 0) {
    return { text: '预计已到期，建议续期', toneClass: 'text-status-warn-text font-medium' };
  }
  const diffHours = diffMs / 3_600_000;
  const toneClass =
    authStatus === 'expiring_soon' ? 'text-status-warn-text font-medium' : 'text-ink-secondary';
  if (diffHours < 24) {
    return { text: `剩余 ${Math.max(1, Math.floor(diffHours))} 小时`, toneClass };
  }
  const diffDays = Math.floor(diffHours / 24);
  return { text: `剩余 ${diffDays} 天`, toneClass };
}

export function DriveCard({
  drive,
  testing,
  toggling,
  testResult,
  onTest,
  onToggle,
  onReauth,
  onEdit,
  onDelete,
}: DriveCardProps) {
  const isMock = drive.provider_type === 'mock';
  const isOpenList = drive.provider_type === 'openlist';
  const is115 = drive.provider_type === '115_open';
  const isBaidu = drive.provider_type === 'baidu_netdisk';
  const isOAuthCloud = is115 || isBaidu;
  const providerLabel = isOpenList
    ? 'OpenList'
    : isMock
      ? 'Mock'
      : isBaidu
        ? '百度网盘'
        : '115 开放平台';
  const authLabel =
    drive.auth_mode === 'pkce_oauth'
      ? 'PKCE OAuth'
      : drive.auth_mode === 'baidu_device_oauth'
        ? '设备码 OAuth'
        : drive.auth_mode === 'baidu_token'
          ? '手动 Token'
          : drive.auth_mode === 'token'
            ? '静态 Token'
            : drive.auth_mode === 'password'
              ? '账号密码'
              : '无需鉴权';

  const Icon = isOAuthCloud ? Cloud : HardDrive;
  const needsReauth = isOAuthCloud && drive.auth_status === 'reauth_required';
  const expiringSoon = isOAuthCloud && drive.auth_status === 'expiring_soon';
  const tokenValidity = isOAuthCloud
    ? formatTokenValidity(drive.token_expires_at, drive.auth_status)
    : null;

  return (
    <Card
      className={cn(
        'flex flex-col justify-between p-5 transition-colors hover:border-border-strong',
        !drive.is_enabled && 'opacity-80',
      )}
    >
      <div>
        <div className="flex items-start justify-between gap-3">
          <div className="flex min-w-0 items-center gap-2.5">
            <span
              className={cn(
                'inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border',
                !drive.is_enabled
                  ? 'border-border-default bg-surface-subtle text-ink-muted'
                  : needsReauth
                    ? 'border-status-danger-border bg-status-danger-bg text-status-danger-text'
                    : 'border-accent-border bg-accent-soft text-accent-text',
              )}
            >
              <Icon className="h-4 w-4" strokeWidth={1.75} />
            </span>
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <h3 className="truncate text-[14px] font-semibold text-ink-primary">
                  {drive.name}
                </h3>
              </div>
              <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
                <Badge variant={is115 ? 'accent' : isOpenList || isBaidu ? 'info' : 'mono'}>
                  {providerLabel}
                </Badge>
                {isBaidu && (
                  <Badge variant={drive.stream_mode === 'redirect' ? 'mono' : 'ok'}>
                    {drive.stream_mode === 'redirect' ? '302 直连' : '代理拉流'}
                  </Badge>
                )}
                {isOAuthCloud && drive.auth_status === 'authorized' && (
                  <Badge variant="ok" dot>
                    已授权
                  </Badge>
                )}
                {isOAuthCloud && drive.auth_status === 'expiring_soon' && (
                  <Badge
                    variant="warn"
                    dot
                    title={
                      drive.token_expires_at
                        ? `到期时间：${formatDateTime(drive.token_expires_at)}`
                        : undefined
                    }
                  >
                    凭证即将过期
                  </Badge>
                )}
                {isOAuthCloud && drive.auth_status === 'reauth_required' && (
                  <Badge variant="danger" dot>
                    需重新扫码
                  </Badge>
                )}
                {isMock && (
                  <span className="text-[11.5px] text-ink-muted">内置演示</span>
                )}
              </div>
            </div>
          </div>

          <Switch
            checked={drive.is_enabled}
            disabled={toggling}
            title={drive.is_enabled ? '停用此网盘' : '启用此网盘'}
            onChange={onToggle}
          />
        </div>

        {/* Metadata kv list */}
        <dl className="mt-4 space-y-2 border-t border-border-subtle pt-3.5 text-[12.5px]">
          {isMock ? (
            <>
              <div className="flex items-center justify-between gap-3">
                <dt className="text-ink-muted shrink-0">数据来源</dt>
                <dd className="truncate text-right text-ink-secondary">
                  双源电影 + 剧集 + 外挂字幕
                </dd>
              </div>
              <div className="flex items-center justify-between gap-3">
                <dt className="text-ink-muted shrink-0">测试流地址</dt>
                <dd className="truncate text-right">
                  <Link
                    to="/settings"
                    className="text-[12px] font-medium text-accent-text hover:underline"
                  >
                    在系统设置中配置 →
                  </Link>
                </dd>
              </div>
            </>
          ) : isBaidu ? (
            <>
              <div className="flex items-center justify-between gap-3">
                <dt className="text-ink-muted shrink-0">鉴权方式</dt>
                <dd className="flex items-center gap-1.5 text-right text-ink-secondary">
                  <span>{authLabel}</span>
                  {drive.has_credentials && (
                    <span className="font-mono text-[11.5px] text-ink-muted">
                      {drive.credential_mask || '••••••••'}
                    </span>
                  )}
                </dd>
              </div>
              {drive.app_id_mask && (
                <div className="flex items-center justify-between gap-3">
                  <dt className="text-ink-muted shrink-0">AppKey</dt>
                  <dd className="truncate text-right font-mono text-[12px] text-ink-primary">
                    {drive.app_id_mask}
                  </dd>
                </div>
              )}
              {drive.username_hint && (
                <div className="flex items-center justify-between gap-3">
                  <dt className="text-ink-muted shrink-0">账号</dt>
                  <dd className="truncate text-right font-mono text-[12px] text-ink-secondary">
                    {drive.username_hint}
                  </dd>
                </div>
              )}
              <div className="flex items-center justify-between gap-3">
                <dt className="text-ink-muted shrink-0">凭证有效期</dt>
                <dd
                  title={
                    drive.token_expires_at ? formatDateTime(drive.token_expires_at) : undefined
                  }
                  className={cn('text-right tabular-nums', tokenValidity?.toneClass)}
                >
                  {tokenValidity?.text}
                </dd>
              </div>
            </>
          ) : is115 ? (
            <>
              <div className="flex items-center justify-between gap-3">
                <dt className="text-ink-muted shrink-0">鉴权方式</dt>
                <dd className="text-right text-ink-secondary">{authLabel}</dd>
              </div>
              <div className="flex items-center justify-between gap-3">
                <dt className="text-ink-muted shrink-0">AppID</dt>
                <dd className="truncate text-right font-mono text-[12px] text-ink-primary">
                  {drive.app_id_mask || '••••'}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-3">
                <dt className="text-ink-muted shrink-0">凭证有效期</dt>
                <dd
                  title={
                    drive.token_expires_at ? formatDateTime(drive.token_expires_at) : undefined
                  }
                  className={cn('text-right tabular-nums', tokenValidity?.toneClass)}
                >
                  {tokenValidity?.text}
                </dd>
              </div>
            </>
          ) : (
            <>
              <div className="flex items-center justify-between gap-3">
                <dt className="text-ink-muted shrink-0">服务地址</dt>
                <dd
                  title={drive.base_url}
                  className="truncate text-right font-mono text-[12px] text-ink-primary"
                >
                  {drive.base_url}
                </dd>
              </div>
              {drive.public_base_url && (
                <div className="flex items-center justify-between gap-3">
                  <dt className="text-ink-muted shrink-0">公网重写</dt>
                  <dd
                    title={drive.public_base_url}
                    className="truncate text-right font-mono text-[12px] text-ink-secondary"
                  >
                    {drive.public_base_url}
                  </dd>
                </div>
              )}
              <div className="flex items-center justify-between gap-3">
                <dt className="text-ink-muted shrink-0">鉴权方式</dt>
                <dd className="flex items-center gap-1.5 text-right text-ink-secondary">
                  <span>{authLabel}</span>
                  {drive.has_credentials && (
                    <span className="font-mono text-[11.5px] text-ink-muted">
                      {drive.credential_mask || '••••••••'}
                    </span>
                  )}
                </dd>
              </div>
              {drive.auth_mode === 'password' && drive.username_hint && (
                <div className="flex items-center justify-between gap-3">
                  <dt className="text-ink-muted shrink-0">账号</dt>
                  <dd className="truncate text-right font-mono text-[12px] text-ink-secondary">
                    {drive.username_hint}
                  </dd>
                </div>
              )}
            </>
          )}

          <div className="flex items-center justify-between gap-3">
            <dt className="text-ink-muted shrink-0">限流配置</dt>
            <dd className="font-mono text-[12px] text-ink-secondary tabular-nums">
              {drive.rate_limit_qps.toFixed(1)} QPS
            </dd>
          </div>

          <div className="flex items-center justify-between gap-3">
            <dt className="text-ink-muted shrink-0">挂载目录</dt>
            <dd className="font-mono text-[12px] text-ink-secondary tabular-nums">
              {drive.mount_count} 个挂载
            </dd>
          </div>
        </dl>

        {/* Inline OAuth reauth warning */}
        {needsReauth && !testResult && (
          <div className="mt-3.5 flex items-start gap-2 rounded-lg border border-status-danger-border bg-status-danger-bg px-3 py-2 text-[12px] text-status-danger-text">
            <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={1.75} />
            <span className="min-w-0 break-words leading-snug">
              {is115
                ? '授权凭证已失效或超过 2 台设备限制被顶下线，请点击「重新扫码」恢复。'
                : '授权凭证已失效或过期，请点击「重新扫码」或编辑更新凭证恢复。'}
            </span>
          </div>
        )}

        {/* Inline test feedback */}
        {testResult && (
          <div
            className={cn(
              'animate-fade-in mt-3.5 flex items-start gap-2 rounded-lg border px-3 py-2 text-[12px]',
              testResult.ok
                ? 'border-status-ok-border bg-status-ok-bg text-status-ok-text'
                : 'border-status-danger-border bg-status-danger-bg text-status-danger-text',
            )}
          >
            {testResult.ok ? (
              <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={2} />
            ) : (
              <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={2} />
            )}
            <span className="min-w-0 break-words leading-snug">
              {testResult.ok ? (
                <>
                  连通正常 · <span className="font-mono tabular-nums">{testResult.latency_ms}ms</span>
                  {testResult.message ? ` · ${testResult.message}` : ''}
                </>
              ) : (
                testResult.message || '连接测试失败'
              )}
            </span>
          </div>
        )}
      </div>

      {/* Footer actions */}
      <div className="mt-5 flex flex-wrap items-center justify-between gap-2 border-t border-border-subtle pt-3">
        <Button
          variant="secondary"
          size="sm"
          loading={testing}
          icon={<PlugZap className="h-3.5 w-3.5" strokeWidth={1.75} />}
          onClick={onTest}
        >
          测试连接
        </Button>

        {!isMock && (
          <div className="flex items-center gap-1">
            {isOAuthCloud && (
              <Button
                variant={needsReauth || expiringSoon ? 'secondary' : 'ghost'}
                size="sm"
                icon={<QrCode className="h-3.5 w-3.5" strokeWidth={1.75} />}
                className={
                  needsReauth || expiringSoon
                    ? 'border-accent-border text-accent-text hover:bg-accent-soft'
                    : undefined
                }
                onClick={onReauth}
              >
                重新扫码
              </Button>
            )}
            {isOAuthCloud ? (
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label={`编辑 ${drive.name}`}
                title="编辑网盘"
                onClick={onEdit}
              >
                <Pencil className="h-3.5 w-3.5" strokeWidth={1.75} />
              </Button>
            ) : (
              <Button
                variant="ghost"
                size="sm"
                icon={<Pencil className="h-3.5 w-3.5" strokeWidth={1.75} />}
                onClick={onEdit}
              >
                编辑
              </Button>
            )}
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label={`删除 ${drive.name}`}
              title="删除网盘"
              className="hover:bg-status-danger-bg hover:text-status-danger-text"
              onClick={onDelete}
            >
              <Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} />
            </Button>
          </div>
        )}
      </div>
    </Card>
  );
}
