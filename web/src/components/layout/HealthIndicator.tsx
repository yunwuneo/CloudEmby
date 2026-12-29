import { useQuery } from '@tanstack/react-query';
import { apiRequest } from '../../lib/api-client';
import type { HealthResponse } from '../../types/admin';
import { cn } from '../../lib/cn';

export function HealthIndicator() {
  const { data, isError, isLoading } = useQuery({
    queryKey: ['health'],
    queryFn: () => apiRequest<HealthResponse>('/health', { auth: false }),
    refetchInterval: 30_000,
    staleTime: 15_000,
  });

  const healthy = !isError && data?.status === 'ok';
  const label = isLoading ? '检测中' : healthy ? '服务正常' : '连接中断';
  const tooltip = healthy
    ? `CloudEmby v${data.version} · ${data.db_backend.toUpperCase()} 后端正常`
    : isError
      ? '无法连接 /health 端点'
      : '正在检测服务状态';

  return (
    <div
      title={tooltip}
      className={cn(
        'hidden sm:inline-flex h-[28px] items-center gap-1.5 rounded-full border px-2.5 text-[12px] font-medium select-none',
        isLoading
          ? 'border-border-default bg-surface text-ink-muted'
          : healthy
            ? 'border-border-default bg-surface text-ink-secondary'
            : 'border-status-danger-border bg-status-danger-bg text-status-danger-text',
      )}
    >
      <span
        className={cn(
          'h-[7px] w-[7px] rounded-full shrink-0',
          isLoading ? 'bg-ink-muted' : healthy ? 'bg-status-ok' : 'bg-status-danger',
        )}
        aria-hidden="true"
      />
      <span>{label}</span>
      {healthy && data?.version && (
        <span className="font-mono text-[11px] text-ink-muted tabular-nums">
          v{data.version}
        </span>
      )}
    </div>
  );
}
