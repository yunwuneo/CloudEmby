import { Link, useNavigate } from 'react-router-dom';
import { ScanSearch } from 'lucide-react';
import type { ScanTaskItem } from '../../types/admin';
import { formatDateTime, formatElapsed, formatRelativeTime } from '../../lib/format';
import { cn } from '../../lib/cn';
import { EmptyState } from '../../components/ui/EmptyState';
import { ListContainer, ListRow } from '../../components/ui/List';
import { StatusDot, type StatusDotTone } from '../../components/ui/StatusDot';

interface RecentSyncListProps {
  scans: ScanTaskItem[];
}

function getScanSummary(task: ScanTaskItem): {
  tone: StatusDotTone;
  pulse: boolean;
  resultText: string;
  resultClass: string;
} {
  if (task.status === 'pending' || task.status === 'running') {
    return {
      tone: task.status === 'running' ? 'accent' : 'info',
      pulse: true,
      resultText: '同步中',
      resultClass: task.status === 'running' ? 'text-accent-text' : 'text-status-info-text',
    };
  }
  if (task.status === 'failed') {
    return {
      tone: 'danger',
      pulse: false,
      resultText: '失败',
      resultClass: 'text-status-danger-text',
    };
  }
  if (task.added_files > 0) {
    return {
      tone: 'ok',
      pulse: false,
      resultText: `+${task.added_files} 新增`,
      resultClass: 'text-ink-secondary',
    };
  }
  if (task.updated_files > 0) {
    return {
      tone: 'ok',
      pulse: false,
      resultText: `~${task.updated_files} 更新`,
      resultClass: 'text-ink-secondary',
    };
  }
  return {
    tone: 'ok',
    pulse: false,
    resultText: '无变更',
    resultClass: 'text-ink-muted',
  };
}

export function RecentSyncList({ scans }: RecentSyncListProps) {
  const navigate = useNavigate();

  return (
    <section aria-label="近期同步" className="min-w-0">
      <div className="flex items-center justify-between gap-2 border-b border-border-subtle pb-2.5">
        <h2 className="text-[13px] leading-[18px] font-semibold tracking-[-0.005em] text-ink-primary">
          近期同步
        </h2>
        <Link
          to="/libraries"
          className="text-[12px] text-ink-muted transition-colors hover:text-ink-primary"
        >
          查看媒体库
        </Link>
      </div>

      {scans.length === 0 ? (
        <EmptyState
          compact
          icon={<ScanSearch strokeWidth={1.65} />}
          title="暂无同步记录"
          description="前往媒体库添加目录并开始同步。"
        />
      ) : (
        <ListContainer>
          {scans.slice(0, 6).map((task) => {
            const summary = getScanSummary(task);
            const timeRef = task.finished_at ?? task.started_at;
            const tooltipParts = [
              `扫描 ${task.scanned_dirs} 目录`,
              `跳过 ${task.skipped_dirs} 目录`,
              `新增 +${task.added_files}`,
              `更新 ~${task.updated_files}`,
              `耗时 ${formatElapsed(task.started_at, task.finished_at)}`,
            ];
            if (task.error_message) {
              tooltipParts.push(`错误：${task.error_message}`);
            }

            return (
              <ListRow
                key={task.id}
                onClick={() => navigate('/libraries')}
                title={tooltipParts.join(' · ')}
                className="min-h-[44px] py-2"
              >
                <div className="flex min-w-0 flex-1 items-center gap-2.5">
                  <StatusDot tone={summary.tone} pulse={summary.pulse} />
                  <span className="shrink-0 truncate text-[13px] font-medium text-ink-primary max-w-[140px]">
                    {task.library_name ?? '已移除媒体库'}
                  </span>
                  <span className="min-w-0 truncate font-mono text-[12px] text-ink-muted">
                    {task.mount_path ?? '—'}
                  </span>
                </div>

                <div className="flex shrink-0 items-center gap-3 text-[12px] tabular-nums whitespace-nowrap">
                  <span className={cn(summary.resultClass)}>{summary.resultText}</span>
                  <span
                    title={formatDateTime(timeRef)}
                    className="w-[64px] text-right text-ink-muted"
                  >
                    {formatRelativeTime(timeRef)}
                  </span>
                </div>
              </ListRow>
            );
          })}
        </ListContainer>
      )}
    </section>
  );
}
