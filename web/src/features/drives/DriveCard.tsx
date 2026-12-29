import { Link } from 'react-router-dom';
import { CheckCircle2, HardDrive, Pencil, PlugZap, Trash2, XCircle } from 'lucide-react';
import type { DriveItem, DriveTestResponse } from '../../types/admin';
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
  onEdit: () => void;
  onDelete: () => void;
}

export function DriveCard({
  drive,
  testing,
  toggling,
  testResult,
  onTest,
  onToggle,
  onEdit,
  onDelete,
}: DriveCardProps) {
  const isMock = drive.provider_type === 'mock';
  const isOpenList = drive.provider_type === 'openlist';
  const providerLabel = isOpenList ? 'OpenList' : isMock ? 'Mock' : '115 开放平台';
  const authLabel =
    drive.auth_mode === 'token'
      ? '静态 Token'
      : drive.auth_mode === 'password'
        ? '账号密码'
        : '无需鉴权';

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
                drive.is_enabled
                  ? 'border-accent-border bg-accent-soft text-accent-text'
                  : 'border-border-default bg-surface-subtle text-ink-muted',
              )}
            >
              <HardDrive className="h-4 w-4" strokeWidth={1.75} />
            </span>
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <h3 className="truncate text-[14px] font-semibold text-ink-primary">
                  {drive.name}
                </h3>
              </div>
              <div className="mt-0.5 flex items-center gap-1.5">
                <Badge variant={isOpenList ? 'info' : 'mono'}>
                  {providerLabel}
                </Badge>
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
      <div className="mt-5 flex items-center justify-between gap-2 border-t border-border-subtle pt-3">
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
            <Button
              variant="ghost"
              size="sm"
              icon={<Pencil className="h-3.5 w-3.5" strokeWidth={1.75} />}
              onClick={onEdit}
            >
              编辑
            </Button>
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
