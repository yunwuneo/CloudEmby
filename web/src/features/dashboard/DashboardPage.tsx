import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { ArrowRight, HardDrive } from 'lucide-react';
import { apiRequest } from '../../lib/api-client';
import { formatHostFromUrl } from '../../lib/format';
import type { DashboardResponse } from '../../types/admin';
import { Badge } from '../../components/ui/Badge';
import { Card, CardHeader } from '../../components/ui/Card';
import { QueryErrorState } from '../../components/ui/QueryErrorState';
import { KpiSkeletonGrid, Skeleton } from '../../components/ui/Skeleton';
import { KpiGrid } from './KpiGrid';
import { QuickConnectCard } from './QuickConnectCard';
import { RecentScansTable } from './RecentScansTable';

export function DashboardPage() {
  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['dashboard'],
    queryFn: () => apiRequest<DashboardResponse>('/api/admin/dashboard'),
    refetchInterval: (query) => {
      const scans = query.state.data?.recent_scans ?? [];
      const hasActive = scans.some((s) => s.status === 'pending' || s.status === 'running');
      return hasActive ? 1500 : 30_000;
    },
  });

  if (isLoading) {
    return (
      <div className="space-y-5">
        <KpiSkeletonGrid />
        <Skeleton className="h-[156px] w-full rounded-xl" />
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          <Skeleton className="h-[260px] rounded-xl lg:col-span-5" />
          <Skeleton className="h-[260px] rounded-xl lg:col-span-7" />
        </div>
      </div>
    );
  }

  if (isError || !data) {
    return (
      <QueryErrorState
        error={error}
        onRetry={() => void refetch()}
        title="无法加载总览仪表盘数据"
      />
    );
  }

  return (
    <div className="space-y-5">
      <h1 className="sr-only">总览仪表盘</h1>
      <KpiGrid counts={data.counts} cache={data.cache} drives={data.drives} />

      <QuickConnectCard serverId={data.server_id} />

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* Drives summary */}
        <Card className="flex flex-col overflow-hidden lg:col-span-5">
          <CardHeader
            title="网盘连接状态"
            actions={
              <Link
                to="/drives"
                className="inline-flex items-center gap-1 text-[12px] font-medium text-accent-text hover:underline"
              >
                管理全部
                <ArrowRight className="h-3.5 w-3.5" strokeWidth={1.75} />
              </Link>
            }
          />
          <div className="divide-y divide-border-subtle">
            {data.drives.length === 0 ? (
              <div className="flex flex-col items-center justify-center px-5 py-10 text-center">
                <HardDrive className="mb-2 h-6 w-6 text-ink-muted" strokeWidth={1.6} />
                <p className="text-[13px] text-ink-secondary">尚未配置任何网盘</p>
                <Link
                  to="/drives"
                  className="mt-2 text-[12.5px] font-medium text-accent-text hover:underline"
                >
                  前往添加网盘 →
                </Link>
              </div>
            ) : (
              data.drives.slice(0, 5).map((drive) => {
                const is115 = drive.provider_type === '115_open';
                const isBaidu = drive.provider_type === 'baidu_netdisk';
                const isOAuthCloud = is115 || isBaidu;
                const dotClass = !drive.is_enabled
                  ? 'bg-status-muted'
                  : isOAuthCloud && drive.auth_status === 'reauth_required'
                    ? 'bg-status-danger'
                    : isOAuthCloud && drive.auth_status === 'expiring_soon'
                      ? 'bg-status-warn'
                      : 'bg-status-ok';
                const dotTitle = !drive.is_enabled
                  ? '已停用'
                  : isOAuthCloud && drive.auth_status === 'reauth_required'
                    ? '需重新扫码'
                    : isOAuthCloud && drive.auth_status === 'expiring_soon'
                      ? '凭证即将过期'
                      : '正常启用';

                return (
                  <div
                    key={drive.id}
                    className="flex items-center justify-between gap-3 px-5 py-3"
                  >
                    <div className="flex min-w-0 items-center gap-2.5">
                      <span
                        title={dotTitle}
                        className={`h-2 w-2 shrink-0 rounded-full ${dotClass}`}
                        aria-hidden="true"
                      />
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="truncate text-[13px] font-medium text-ink-primary">
                            {drive.name}
                          </span>
                          <Badge
                            variant={
                              drive.provider_type === 'openlist' || isBaidu
                                ? 'info'
                                : is115
                                  ? 'accent'
                                  : 'mono'
                            }
                          >
                            {drive.provider_type === 'openlist'
                              ? 'OpenList'
                              : isBaidu
                                ? '百度网盘'
                                : is115
                                  ? '115 开放平台'
                                  : 'Mock'}
                          </Badge>
                          {isOAuthCloud && drive.auth_status === 'authorized' && (
                            <Badge variant="ok" dot>
                              已授权
                            </Badge>
                          )}
                          {isOAuthCloud && drive.auth_status === 'expiring_soon' && (
                            <Badge variant="warn" dot>
                              即将过期
                            </Badge>
                          )}
                          {isOAuthCloud && drive.auth_status === 'reauth_required' && (
                            <Badge variant="danger" dot>
                              需重新扫码
                            </Badge>
                          )}
                        </div>
                        <div className="truncate font-mono text-[11.5px] text-ink-muted">
                          {drive.provider_type === 'mock'
                            ? '内置演示源 · 免配置'
                            : is115
                              ? `AppID ${drive.app_id_mask ?? '••••'}`
                              : isBaidu
                                ? `${drive.stream_mode === 'redirect' ? '302 直连' : '代理拉流'}${drive.app_id_mask ? ` · AppKey ${drive.app_id_mask}` : ''}`
                                : formatHostFromUrl(drive.base_url)}
                        </div>
                      </div>
                    </div>
                    <div className="shrink-0 text-right font-mono text-[11.5px] text-ink-muted tabular-nums">
                      <div>{drive.rate_limit_qps.toFixed(1)} QPS</div>
                      <div className="text-[11px]">{drive.mount_count} 个挂载</div>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </Card>

        {/* Recent scans */}
        <div className="lg:col-span-7">
          <RecentScansTable scans={data.recent_scans} />
        </div>
      </div>
    </div>
  );
}
