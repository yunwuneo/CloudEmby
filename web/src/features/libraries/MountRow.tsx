import { useId, useState } from 'react';
import { ChevronDown, ChevronUp, ScanSearch, Unlink } from 'lucide-react';
import type { MountItem, ScanTaskItem } from '../../types/admin';
import { formatDateTime, formatElapsed, formatRelativeTime } from '../../lib/format';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { CopyButton } from '../../components/ui/CopyButton';
import { TableCell, TableRow } from '../../components/ui/Table';

interface MountRowProps {
  mount: MountItem;
  activeTask: ScanTaskItem | null;
  triggering: boolean;
  onScan: () => void;
  onUnbind: () => void;
}

export function MountRow({
  mount,
  activeTask,
  triggering,
  onScan,
  onUnbind,
}: MountRowProps) {
  const [errorExpanded, setErrorExpanded] = useState(false);
  const errorRowId = useId();

  const task = activeTask ?? mount.latest_scan;
  const isRunning = triggering || task?.status === 'pending' || task?.status === 'running';
  const lastScanRef = mount.last_scanned_at ?? task?.finished_at ?? task?.started_at ?? null;

  return (
    <>
      <TableRow>
        <TableCell className="min-w-[150px] whitespace-nowrap">
          <div className="flex items-center gap-2">
            <Badge variant={mount.drive_type === 'openlist' ? 'info' : 'mono'}>
              {mount.drive_type === 'openlist' ? 'OpenList' : mount.drive_type === 'mock' ? 'Mock' : '115'}
            </Badge>
            <span className="truncate font-medium text-ink-primary">{mount.drive_name}</span>
          </div>
        </TableCell>

        <TableCell className="max-w-[260px]">
          <span
            title={mount.root_path}
            className="block truncate font-mono text-[12px] text-ink-secondary"
          >
            {mount.root_path}
          </span>
        </TableCell>

        <TableCell
          title={formatDateTime(lastScanRef)}
          className="font-mono text-[12px] text-ink-muted tabular-nums whitespace-nowrap"
        >
          {lastScanRef ? formatRelativeTime(lastScanRef) : '从未扫描'}
        </TableCell>

        <TableCell className="min-w-[250px]">
          {isRunning ? (
            <div className="space-y-1.5" aria-live="polite">
              <div className="flex items-center gap-2">
                <Badge variant="accent" dot>
                  {task?.status === 'pending' ? '等待中' : '扫描中...'}
                </Badge>
                <span className="font-mono text-[11.5px] text-ink-secondary tabular-nums">
                  已扫 {task?.scanned_dirs ?? 0} 目录 · +{task?.added_files ?? 0} 新增 · ~{task?.updated_files ?? 0} 更新
                </span>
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
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="ok" dot>
                已完成
              </Badge>
              <span className="font-mono text-[11.5px] text-ink-muted tabular-nums">
                {task.scanned_dirs} 目录 · +{task.added_files} 新增 · ~{task.updated_files} 更新 ·{' '}
                {formatElapsed(task.started_at, task.finished_at)}
              </span>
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
