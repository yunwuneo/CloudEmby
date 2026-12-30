import { useId, useState } from 'react';
import {
  Folder,
  MoreHorizontal,
  RefreshCw,
  SlidersHorizontal,
  Unlink,
} from 'lucide-react';
import type { MountItem, ScanMode, ScanTaskItem } from '../../types/admin';
import { formatDateTime, formatElapsed, formatRelativeTime } from '../../lib/format';
import { cn } from '../../lib/cn';
import { Button } from '../../components/ui/Button';
import { CopyButton } from '../../components/ui/CopyButton';
import { DropdownMenu, type DropdownMenuEntry } from '../../components/ui/DropdownMenu';
import { StatusDot } from '../../components/ui/StatusDot';
import { formatScanIntervalShort } from './scanStrategy';

interface MountRowProps {
  mount: MountItem;
  activeTask: ScanTaskItem | null;
  triggering: boolean;
  onScan: (scanMode?: ScanMode) => void;
  onEditSettings: () => void;
  onUnbind: () => void;
}

export function MountRow({
  mount,
  activeTask,
  triggering,
  onScan,
  onEditSettings,
  onUnbind,
}: MountRowProps) {
  const [errorExpanded, setErrorExpanded] = useState(false);
  const errorRegionId = useId();

  const task = activeTask ?? mount.latest_scan;
  const isRunning = triggering || task?.status === 'pending' || task?.status === 'running';
  const lastScanRef = task?.finished_at ?? task?.started_at ?? mount.last_scanned_at ?? null;
  const is115 = mount.drive_type === '115_open';

  const modeLabel = mount.scan_mode === 'full' ? '全量' : '增量';
  const intervalLabel = formatScanIntervalShort(mount.scan_interval_minutes);
  const strategyTooltip =
    mount.scan_interval_minutes > 0 && mount.next_scheduled_scan_at
      ? `点击调整扫描策略 · 下次自动同步：${formatDateTime(mount.next_scheduled_scan_at)}`
      : '点击调整扫描策略';

  const successDiffParts: string[] = [];
  if (task?.status === 'succeeded') {
    if (task.added_files > 0) successDiffParts.push(`+${task.added_files}`);
    if (task.updated_files > 0) successDiffParts.push(`~${task.updated_files}`);
  }
  const successTooltip =
    task?.status === 'succeeded'
      ? [
          lastScanRef ? formatDateTime(lastScanRef) : null,
          `${task.trigger_source === 'scheduled' ? '定时' : '手动'} · ${task.scan_mode === 'full' ? '全量' : '增量'}`,
          `${task.scanned_dirs} 目录`,
          task.skipped_dirs > 0 ? `跳过 ${task.skipped_dirs} 目录` : null,
          `新增 ${task.added_files}`,
          `更新 ${task.updated_files}`,
          `耗时 ${formatElapsed(task.started_at, task.finished_at)}`,
        ]
          .filter(Boolean)
          .join(' · ')
      : undefined;

  const menuItems: DropdownMenuEntry[] = [
    {
      id: 'scan-incremental',
      label: mount.scan_mode === 'incremental' ? '增量扫描（默认）' : '增量扫描',
      icon: <RefreshCw className="h-3.5 w-3.5" strokeWidth={1.65} />,
      disabled: isRunning,
      onSelect: () => onScan('incremental'),
    },
    {
      id: 'scan-full',
      label: mount.scan_mode === 'full' ? '全量扫描（默认）' : '全量扫描',
      icon: <RefreshCw className="h-3.5 w-3.5" strokeWidth={1.65} />,
      disabled: isRunning,
      onSelect: () => onScan('full'),
    },
    {
      id: 'settings',
      label: '扫描策略',
      icon: <SlidersHorizontal className="h-3.5 w-3.5" strokeWidth={1.65} />,
      onSelect: onEditSettings,
    },
    { type: 'divider' },
    {
      id: 'unbind',
      label: '移除目录',
      icon: <Unlink className="h-3.5 w-3.5" strokeWidth={1.65} />,
      danger: true,
      disabled: isRunning,
      onSelect: onUnbind,
    },
  ];

  return (
    <div role="listitem" className="py-3 transition-colors">
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        {/* Left: folder icon + path + drive & strategy */}
        <div className="flex min-w-0 flex-1 basis-[220px] items-start gap-3">
          <Folder
            className="mt-0.5 h-4 w-4 shrink-0 text-ink-muted"
            strokeWidth={1.65}
            aria-hidden="true"
          />
          <div className="min-w-0 flex-1">
            <div
              title={
                is115 ? `${mount.root_path} (CID: ${mount.root_external_id})` : mount.root_path
              }
              className="truncate font-mono text-[13px] leading-[18px] font-medium text-ink-primary"
            >
              {mount.root_path}
            </div>
            <div className="mt-0.5 flex flex-wrap items-center gap-x-1.5 text-[12px] leading-[16px] text-ink-muted">
              <span className="truncate">{mount.drive_name}</span>
              <span aria-hidden="true">·</span>
              <button
                type="button"
                onClick={onEditSettings}
                title={strategyTooltip}
                className="rounded-sm text-ink-muted transition-colors hover:text-ink-primary hover:underline tabular-nums"
              >
                {modeLabel} · {intervalLabel}
              </button>
            </div>
          </div>
        </div>

        {/* Middle-right: status summary */}
        <div className="flex w-full items-center justify-between gap-3 pl-7 sm:w-auto sm:justify-end sm:pl-0">
          {isRunning ? (
            <div className="min-w-[168px] space-y-1.5" aria-live="polite">
              <StatusDot
                tone="accent"
                pulse
                label={
                  task?.status === 'pending'
                    ? '等待同步…'
                    : `同步中 · ${task?.scanned_dirs ?? 0} 目录 · +${task?.added_files ?? 0}`
                }
                labelClassName="text-[12px] tabular-nums"
              />
              <div className="relative h-[2px] w-full overflow-hidden rounded-full bg-border-subtle">
                <div className="animate-indeterminate absolute inset-y-0 w-1/3 rounded-full bg-accent" />
              </div>
            </div>
          ) : task?.status === 'failed' ? (
            <div className="flex items-center gap-2">
              <StatusDot
                tone="danger"
                label="同步失败"
                title={lastScanRef ? `失败时间：${formatDateTime(lastScanRef)}` : undefined}
                labelClassName="text-[12px]"
              />
              {task.error_message && (
                <button
                  type="button"
                  aria-expanded={errorExpanded}
                  aria-controls={errorRegionId}
                  onClick={() => setErrorExpanded((prev) => !prev)}
                  className="text-[12px] text-ink-muted transition-colors hover:text-ink-primary hover:underline"
                >
                  {errorExpanded ? '收起' : '查看原因'}
                </button>
              )}
            </div>
          ) : task?.status === 'succeeded' ? (
            <div
              className="flex items-center gap-1.5 text-[12px] text-ink-muted tabular-nums"
              title={successTooltip}
            >
              <StatusDot tone="ok" />
              <span>{lastScanRef ? formatRelativeTime(lastScanRef) : '已完成'}</span>
              {successDiffParts.length > 0 && (
                <span className="font-mono text-[11.5px] text-ink-secondary">
                  ({successDiffParts.join(' ')})
                </span>
              )}
            </div>
          ) : (
            <span className="text-[12px] text-ink-muted">未同步</span>
          )}

          {/* Right: quiet scan button + overflow menu */}
          <div className="flex shrink-0 items-center gap-0.5">
            <Button
              variant="ghost"
              size="icon-sm"
              disabled={isRunning}
              title="扫描此目录"
              aria-label={`扫描 ${mount.root_path}`}
              onClick={() => onScan()}
            >
              <RefreshCw
                className={cn('h-3.5 w-3.5', isRunning && 'animate-spin')}
                strokeWidth={1.65}
              />
            </Button>
            <DropdownMenu
              align="end"
              items={menuItems}
              renderTrigger={(triggerProps) => (
                <Button
                  {...triggerProps}
                  variant="ghost"
                  size="icon-sm"
                  title="更多操作"
                  aria-label={`${mount.root_path} 更多操作`}
                >
                  <MoreHorizontal className="h-4 w-4" strokeWidth={1.65} />
                </Button>
              )}
            />
          </div>
        </div>
      </div>

      {/* Expandable error detail */}
      {errorExpanded && task?.status === 'failed' && task.error_message && (
        <div
          id={errorRegionId}
          className="mt-2.5 ml-7 flex items-start justify-between gap-3 rounded-md bg-status-danger-bg px-3 py-2"
        >
          <pre className="min-w-0 flex-1 whitespace-pre-wrap break-all font-mono text-[11.5px] leading-relaxed text-status-danger-text">
            {task.error_message}
          </pre>
          <CopyButton value={task.error_message} size="xs" variant="ghost" ariaLabel="复制错误信息" />
        </div>
      )}
    </div>
  );
}
