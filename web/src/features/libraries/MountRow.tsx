import { useId, useState } from 'react';
import {
  CalendarClock,
  ChevronDown,
  ChevronUp,
  Clock,
  FastForward,
  ScanSearch,
  SlidersHorizontal,
  Unlink,
} from 'lucide-react';
import type { MountItem, ScanTaskItem } from '../../types/admin';
import { formatDateTime, formatElapsed, formatRelativeTime } from '../../lib/format';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { CopyButton } from '../../components/ui/CopyButton';
import { TableCell, TableRow } from '../../components/ui/Table';
import { formatScanIntervalShort } from './scanStrategy';

interface MountRowProps {
  mount: MountItem;
  activeTask: ScanTaskItem | null;
  triggering: boolean;
  onScan: () => void;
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
  const errorRowId = useId();

  const task = activeTask ?? mount.latest_scan;
  const isRunning = triggering || task?.status === 'pending' || task?.status === 'running';
  const lastScanRef = task?.finished_at ?? task?.started_at ?? mount.last_scanned_at ?? null;
  const is115 = mount.drive_type === '115_open';
  const isBaidu = mount.drive_type === 'baidu_netdisk';

  const renderTriggerSourceBadge = () => {
    if (!task) return null;
    if (task.trigger_source === 'scheduled') {
      return (
        <Badge variant="info">
          <CalendarClock className="h-3 w-3" strokeWidth={1.75} />
          定时
        </Badge>
      );
    }
    return <Badge variant="neutral">手动</Badge>;
  };

  return (
    <>
      <TableRow>
        <TableCell className="min-w-[140px] whitespace-nowrap">
          <div className="flex items-center gap-2">
            <Badge
              variant={
                mount.drive_type === 'openlist' || isBaidu
                  ? 'info'
                  : is115
                    ? 'accent'
                    : 'mono'
              }
            >
              {mount.drive_type === 'openlist'
                ? 'OpenList'
                : isBaidu
                  ? 'BAIDU'
                  : is115
                    ? '115'
                    : 'Mock'}
            </Badge>
            <span className="truncate font-medium text-ink-primary">{mount.drive_name}</span>
          </div>
        </TableCell>

        <TableCell className="max-w-[220px]">
          <span
            title={is115 ? `${mount.root_path} (CID: ${mount.root_external_id})` : mount.root_path}
            className="block truncate font-mono text-[12px] text-ink-secondary"
          >
            {mount.root_path}
          </span>
        </TableCell>

        <TableCell className="whitespace-nowrap">
          <button
            type="button"
            onClick={onEditSettings}
            title={
              mount.scan_interval_minutes > 0 && mount.next_scheduled_scan_at
                ? `下次定时扫描：${formatDateTime(mount.next_scheduled_scan_at)}`
                : '点击配置扫描策略'
            }
            className="-mx-2 -my-1 flex flex-col items-start gap-1 rounded-md px-2 py-1 text-left transition-colors hover:bg-surface-hover"
          >
            <Badge variant="mono">{mount.scan_mode === 'full' ? '全量' : '增量'}</Badge>
            {mount.scan_interval_minutes > 0 ? (
              <span className="inline-flex items-center gap-1 text-[11.5px] text-ink-secondary tabular-nums">
                <Clock className="h-3 w-3 text-accent-text" strokeWidth={1.75} />
                {formatScanIntervalShort(mount.scan_interval_minutes)}
              </span>
            ) : (
              <span className="text-[11.5px] text-ink-muted">仅手动</span>
            )}
          </button>
        </TableCell>

        <TableCell className="min-w-[270px]">
          {isRunning ? (
            <div className="space-y-1.5" aria-live="polite">
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge variant="accent" dot>
                  {task?.status === 'pending' ? '等待中' : '扫描中...'}
                </Badge>
                {renderTriggerSourceBadge()}
              </div>
              <div className="font-mono text-[11.5px] text-ink-secondary tabular-nums">
                已扫 {task?.scanned_dirs ?? 0} 目录
                {(task?.skipped_dirs ?? 0) > 0 && (
                  <>
                    {' · '}
                    <span className="text-accent-text">跳过 {task?.skipped_dirs} 目录</span>
                  </>
                )}
                {' · '}+{task?.added_files ?? 0} 新增 · ~{task?.updated_files ?? 0} 更新
              </div>
              <div className="relative h-[2px] w-full overflow-hidden rounded-full bg-border-default">
                <div className="animate-indeterminate absolute inset-y-0 w-1/3 rounded-full bg-accent" />
              </div>
            </div>
          ) : task?.status === 'failed' ? (
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="danger" dot>
                扫描失败
              </Badge>
              {renderTriggerSourceBadge()}
              {lastScanRef && (
                <span
                  title={formatDateTime(lastScanRef)}
                  className="font-mono text-[11.5px] text-ink-muted tabular-nums"
                >
                  {formatRelativeTime(lastScanRef)}
                </span>
              )}
              {task.error_message && (
                <button
                  type="button"
                  aria-expanded={errorExpanded}
                  aria-controls={errorRowId}
                  onClick={() => setErrorExpanded((prev) => !prev)}
                  className="inline-flex items-center gap-0.5 text-[12px] font-medium text-status-danger-text hover:underline"
                >
                  {errorExpanded ? '收起错误' : '查看错误'}
                  {errorExpanded ? (
                    <ChevronUp className="h-3.5 w-3.5" />
                  ) : (
                    <ChevronDown className="h-3.5 w-3.5" />
                  )}
                </button>
              )}
            </div>
          ) : task?.status === 'succeeded' ? (
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge variant="ok" dot>
                  已完成
                </Badge>
                {renderTriggerSourceBadge()}
                {lastScanRef && (
                  <span
                    title={formatDateTime(lastScanRef)}
                    className="font-mono text-[11.5px] text-ink-muted tabular-nums"
                  >
                    {formatRelativeTime(lastScanRef)}
                  </span>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-x-1 font-mono text-[11.5px] text-ink-muted tabular-nums">
                <span>{task.scanned_dirs} 目录</span>
                {task.skipped_dirs > 0 && (
                  <>
                    <span>·</span>
                    <span
                      title="增量扫描跳过的未变动目录数"
                      className="inline-flex items-center gap-0.5 text-accent-text"
                    >
                      <FastForward className="h-3 w-3" strokeWidth={1.75} />
                      跳过 {task.skipped_dirs} 目录
                    </span>
                  </>
                )}
                <span>·</span>
                <span>+{task.added_files} 新增</span>
                <span>·</span>
                <span>~{task.updated_files} 更新</span>
                <span>·</span>
                <span>{formatElapsed(task.started_at, task.finished_at)}</span>
              </div>
            </div>
          ) : (
            <span className="text-[12px] text-ink-muted">尚无扫描记录</span>
          )}
        </TableCell>

        <TableCell className="text-right whitespace-nowrap">
          <div className="inline-flex items-center gap-1">
            <Button
              variant="secondary"
              size="sm"
              loading={isRunning}
              icon={<ScanSearch className="h-3.5 w-3.5" strokeWidth={1.75} />}
              onClick={onScan}
            >
              立即扫描
            </Button>
            <Button
              variant="ghost"
              size="icon-sm"
              title="策略设置"
              aria-label={`配置 ${mount.root_path} 扫描策略`}
              onClick={onEditSettings}
            >
              <SlidersHorizontal className="h-3.5 w-3.5" strokeWidth={1.75} />
            </Button>
            <Button
              variant="ghost"
              size="icon-sm"
              title="解绑此目录"
              aria-label={`解绑 ${mount.root_path}`}
              disabled={isRunning}
              className="hover:bg-status-danger-bg hover:text-status-danger-text"
              onClick={onUnbind}
            >
              <Unlink className="h-3.5 w-3.5" strokeWidth={1.75} />
            </Button>
          </div>
        </TableCell>
      </TableRow>

      {errorExpanded && task?.error_message && (
        <tr id={errorRowId} className="bg-status-danger-bg">
          <td colSpan={5} className="px-4 py-2.5">
            <div className="flex items-start justify-between gap-3">
              <pre className="whitespace-pre-wrap break-all font-mono text-[11.5px] text-status-danger-text">
                {task.error_message}
              </pre>
              <CopyButton value={task.error_message} size="xs" ariaLabel="复制错误信息" />
            </div>
          </td>
        </tr>
      )}
    </>
  );
}
