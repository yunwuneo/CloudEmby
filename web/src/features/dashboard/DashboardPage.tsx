import { Link, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { HardDrive, Plus, RefreshCw } from 'lucide-react';
import { apiRequest } from '../../lib/api-client';
import { cn } from '../../lib/cn';
import type { DashboardDriveSummary, DashboardResponse, DriveProviderType } from '../../types/admin';
import { ViewHeader } from '../../components/layout/ViewHeader';
import { Button } from '../../components/ui/Button';
import { EmptyState } from '../../components/ui/EmptyState';
import { ListContainer, ListRow } from '../../components/ui/List';
import { QueryErrorState } from '../../components/ui/QueryErrorState';
import { KpiSkeletonGrid, Skeleton } from '../../components/ui/Skeleton';
import { StatusDot, type StatusDotTone } from '../../components/ui/StatusDot';
import { MetricStrip } from './MetricStrip';
import { PlayerConnectBar } from './PlayerConnectBar';
import { RecentSyncList } from './RecentSyncList';

function getProviderLabel(type: DriveProviderType): string {
  switch (type) {
    case 'openlist':
      return 'OpenList';
    case '115_open':
      return '115 网盘';
    case 'baidu_netdisk':
      return '百度网盘';
    case 'mock':
      return '演示源';
  }
}

function getDriveRowStatus(drive: DashboardDriveSummary): {
  tone: StatusDotTone;
  subLabel: string;
  subClass: string;
} {
  const isOAuthCloud =
    drive.provider_type === '115_open' || drive.provider_type === 'baidu_netdisk';

  if (!drive.is_enabled) {
    return {
      tone: 'muted',
      subLabel: '已停用',
      subClass: 'text-ink-muted',
    };
  }
  if (isOAuthCloud && drive.auth_status === 'reauth_required') {
    return {
      tone: 'danger',
      subLabel: '需重新授权',
      subClass: 'text-status-danger-text',
    };
  }
  if (isOAuthCloud && drive.auth_status === 'expiring_soon') {
    return {
      tone: 'warn',
      subLabel: '即将过期',
      subClass: 'text-status-warn-text',
    };
  }
  return {
    tone: 'ok',
    subLabel: getProviderLabel(drive.provider_type),
    subClass: 'text-ink-muted',
  };
}

export function DashboardPage() {
  const navigate = useNavigate();

  const { data, isLoading, isError, isFetching, error, refetch } = useQuery({
    queryKey: ['dashboard'],
    queryFn: () => apiRequest<DashboardResponse>('/api/admin/dashboard'),
    refetchInterval: (query) => {
      const scans = query.state.data?.recent_scans ?? [];
      const hasActive = scans.some((s) => s.status === 'pending' || s.status === 'running');
      return hasActive ? 1500 : 30_000;
    },
  });

  const showAddDriveCta = data?.counts.drives_total === 0;

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden">
      <ViewHeader
        title="概览"
        actions={
          <>
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label="刷新概览"
              title="刷新"
              disabled={isFetching}
              onClick={() => void refetch()}
            >
              <RefreshCw
                className={cn('h-4 w-4', isFetching && 'animate-spin')}
                strokeWidth={1.65}
              />
            </Button>
            {showAddDriveCta && (
              <Button
                variant="primary"
                size="sm"
                icon={<Plus className="h-3.5 w-3.5" strokeWidth={1.65} />}
                onClick={() => navigate('/drives')}
              >
                添加网盘
              </Button>
            )}
          </>
        }
      />

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-[1040px] space-y-8 px-4 py-6 md:px-6 md:py-7">
          {isLoading ? (
            <>
              <KpiSkeletonGrid />
              <Skeleton className="h-[46px] w-full rounded-lg" />
              <div className="grid grid-cols-1 gap-8 lg:grid-cols-12">
                <div className="space-y-2 lg:col-span-5">
                  <Skeleton className="h-4 w-20" />
                  <Skeleton className="h-11 w-full" />
                  <Skeleton className="h-11 w-full" />
                  <Skeleton className="h-11 w-full" />
                </div>
                <div className="space-y-2 lg:col-span-7">
                  <Skeleton className="h-4 w-20" />
                  <Skeleton className="h-11 w-full" />
                  <Skeleton className="h-11 w-full" />
                  <Skeleton className="h-11 w-full" />
                </div>
              </div>
            </>
          ) : isError || !data ? (
            <QueryErrorState
              error={error}
              onRetry={() => void refetch()}
              title="无法加载概览数据"
            />
          ) : (
            <>
              <MetricStrip counts={data.counts} cache={data.cache} drives={data.drives} />

              <PlayerConnectBar serverId={data.server_id} />

              <div className="grid grid-cols-1 gap-8 lg:grid-cols-12">
                <section aria-label="网盘状态" className="min-w-0 lg:col-span-5">
                  <div className="flex items-center justify-between gap-2 border-b border-border-subtle pb-2.5">
                    <h2 className="text-[13px] leading-[18px] font-semibold tracking-[-0.005em] text-ink-primary">
                      网盘状态
                    </h2>
                    <Link
                      to="/drives"
                      className="text-[12px] text-ink-muted transition-colors hover:text-ink-primary"
                    >
                      管理
                    </Link>
                  </div>

                  {data.drives.length === 0 ? (
                    <EmptyState
                      compact
                      icon={<HardDrive strokeWidth={1.65} />}
                      title="尚未添加网盘"
                      description="添加网盘后即可挂载目录并开始同步。"
                    />
                  ) : (
                    <ListContainer>
                      {data.drives.slice(0, 6).map((drive) => {
                        const status = getDriveRowStatus(drive);
                        return (
                          <ListRow
                            key={drive.id}
                            onClick={() => navigate(`/drives?id=${encodeURIComponent(drive.id)}`)}
                            className="min-h-[44px] py-2"
                          >
                            <div className="flex min-w-0 flex-1 items-center gap-2.5">
                              <StatusDot tone={status.tone} />
                              <span className="truncate text-[13px] font-medium text-ink-primary">
                                {drive.name}
                              </span>
                              <span
                                className={cn(
                                  'shrink-0 whitespace-nowrap text-[12px]',
                                  status.subClass,
                                )}
                              >
                                {status.subLabel}
                              </span>
                            </div>
                            <span className="shrink-0 whitespace-nowrap text-[12px] text-ink-muted tabular-nums">
                              {drive.mount_count} 个目录
                            </span>
                          </ListRow>
                        );
                      })}
                    </ListContainer>
                  )}
                </section>

                <div className="min-w-0 lg:col-span-7">
                  <RecentSyncList scans={data.recent_scans} />
                </div>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
