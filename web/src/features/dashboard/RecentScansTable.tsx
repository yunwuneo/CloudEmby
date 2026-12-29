import { Link } from 'react-router-dom';
import { ArrowRight, CalendarClock, FastForward, ScanSearch } from 'lucide-react';
import type { ScanStatus, ScanTaskItem } from '../../types/admin';
import { formatElapsed, formatRelativeTime, formatDateTime } from '../../lib/format';
import { Badge, type BadgeVariant } from '../../components/ui/Badge';
import { Card, CardHeader } from '../../components/ui/Card';
import {
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableHeaderCell,
  TableRow,
} from '../../components/ui/Table';

const STATUS_META: Record<ScanStatus, { label: string; variant: BadgeVariant }> = {
  pending: { label: '等待中', variant: 'info' },
  running: { label: '扫描中', variant: 'accent' },
  succeeded: { label: '成功', variant: 'ok' },
  failed: { label: '失败', variant: 'danger' },
};

export function RecentScansTable({ scans }: { scans: ScanTaskItem[] }) {
  return (
    <Card className="flex h-full flex-col overflow-hidden">
      <CardHeader
        title="最近扫描任务"
        actions={
          <Link
            to="/libraries"
            className="inline-flex items-center gap-1 text-[12px] font-medium text-accent-text hover:underline"
          >
            媒体库挂载
            <ArrowRight className="h-3.5 w-3.5" strokeWidth={1.75} />
          </Link>
        }
      />

      {scans.length === 0 ? (
        <div className="flex flex-1 flex-col items-center justify-center px-5 py-10 text-center">
          <ScanSearch className="mb-2 h-6 w-6 text-ink-muted" strokeWidth={1.6} />
          <p className="text-[13px] text-ink-secondary">暂无扫描任务记录</p>
          <p className="mt-0.5 text-[12px] text-ink-muted">
            前往「媒体库与挂载」添加目录并启动扫描
          </p>
        </div>
      ) : (
        <TableContainer>
          <Table>
            <TableHead>
              <tr>
                <TableHeaderCell>媒体库 / 挂载路径</TableHeaderCell>
                <TableHeaderCell>状态</TableHeaderCell>
                <TableHeaderCell className="text-right">目录 / 新增 / 更新</TableHeaderCell>
                <TableHeaderCell className="text-right">耗时</TableHeaderCell>
                <TableHeaderCell className="text-right">时间</TableHeaderCell>
              </tr>
            </TableHead>
            <TableBody>
              {scans.slice(0, 5).map((task) => {
                const meta = STATUS_META[task.status] ?? { label: task.status, variant: 'neutral' as BadgeVariant };
                const timeRef = task.finished_at ?? task.started_at;
                return (
                  <TableRow key={task.id}>
                    <TableCell className="min-w-[180px] max-w-[260px]">
                      <div className="truncate font-medium text-ink-primary">
                        {task.library_name ?? '已移除媒体库'}
                      </div>
                      <div
                        title={task.mount_path ?? undefined}
                        className="truncate font-mono text-[11.5px] text-ink-muted"
                      >
                        {task.mount_path ?? '—'}
                      </div>
                    </TableCell>
                    <TableCell>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Badge variant={meta.variant} dot title={task.error_message ?? undefined}>
                          {meta.label}
                        </Badge>
                        {task.trigger_source === 'scheduled' ? (
                          <Badge variant="info">
                            <CalendarClock className="h-3 w-3" strokeWidth={1.75} />
                            定时
                          </Badge>
                        ) : (
                          <Badge variant="neutral">手动</Badge>
                        )}
                      </div>
                    </TableCell>
                    <TableCell
                      title={`扫描 ${task.scanned_dirs} 目录 · 增量跳过 ${task.skipped_dirs} 目录 · 新增 +${task.added_files} · 更新 ~${task.updated_files}`}
                      className="text-right font-mono text-[12px] text-ink-secondary tabular-nums whitespace-nowrap"
                    >
                      <div>
                        <span>{task.scanned_dirs}</span>
                        <span className="mx-1 text-ink-disabled">/</span>
                        <span className={task.added_files > 0 ? 'text-status-ok-text' : ''}>
                          +{task.added_files}
                        </span>
                        <span className="mx-1 text-ink-disabled">/</span>
                        <span>~{task.updated_files}</span>
                      </div>
                      {task.skipped_dirs > 0 && (
                        <div className="mt-0.5 inline-flex items-center justify-end gap-0.5 text-[11px] text-accent-text">
                          <FastForward className="h-3 w-3" strokeWidth={1.75} />
                          跳过 {task.skipped_dirs} 目录
                        </div>
                      )}
                    </TableCell>
                    <TableCell className="text-right font-mono text-[12px] text-ink-muted tabular-nums whitespace-nowrap">
                      {formatElapsed(task.started_at, task.finished_at)}
                    </TableCell>
                    <TableCell
                      title={formatDateTime(timeRef)}
                      className="text-right font-mono text-[11.5px] text-ink-muted tabular-nums whitespace-nowrap"
                    >
                      {formatRelativeTime(timeRef)}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </TableContainer>
      )}
    </Card>
  );
}
