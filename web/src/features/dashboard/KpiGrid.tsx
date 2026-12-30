import { Database, Film, HardDrive, Zap } from 'lucide-react';
import type { DashboardCacheStats, DashboardCounts, DashboardDriveSummary } from '../../types/admin';
import { Card } from '../../components/ui/Card';

interface KpiGridProps {
  counts: DashboardCounts;
  cache: DashboardCacheStats;
  drives: DashboardDriveSummary[];
}

export function KpiGrid({ counts, cache, drives }: KpiGridProps) {
  const ttlMinutes = Math.round(cache.ttl_seconds / 60);
  const enabledTypes = Array.from(
    new Set(
      drives
        .filter((d) => d.is_enabled)
        .map((d) =>
          d.provider_type === 'openlist'
            ? 'OpenList'
            : d.provider_type === 'mock'
              ? 'Mock'
              : d.provider_type === 'baidu_netdisk'
                ? '百度网盘'
                : '115',
        ),
    ),
  );
  const hasCacheRequests = cache.hit_rate !== null && cache.hits + cache.misses > 0;
  const hitRateDisplay =
    hasCacheRequests && cache.hit_rate !== null
      ? `${(cache.hit_rate * 100).toFixed(1)}%`
      : '尚无请求';

  const items = [
    {
      label: '逻辑媒体条目',
      value: counts.media_items.toLocaleString('en-US'),
      meta: `电影 ${counts.movies} · 剧集 ${counts.series}${counts.episodes > 0 ? ` (${counts.episodes} 集)` : ''}`,
      icon: Film,
      accent: false,
      monoValue: true,
    },
    {
      label: '物理文件源',
      value: counts.media_files.toLocaleString('en-US'),
      meta: `${counts.libraries} 个媒体库 · ${counts.subtitles} 份外挂字幕`,
      icon: Database,
      accent: false,
      monoValue: true,
    },
    {
      label: '已启用网盘',
      value: `${counts.drives_enabled} / ${counts.drives_total}`,
      meta: enabledTypes.length > 0 ? enabledTypes.join(' · ') : '尚未启用网盘实例',
      icon: HardDrive,
      accent: counts.drives_enabled > 0,
      monoValue: true,
    },
    {
      label: '302 直链缓存',
      value: hitRateDisplay,
      meta: `当前 ${cache.entries} 条 · TTL ${ttlMinutes}m · UA 隔离`,
      icon: Zap,
      accent: hasCacheRequests,
      monoValue: hasCacheRequests,
    },
  ];

  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
      {items.map((item) => {
        const Icon = item.icon;
        return (
          <Card key={item.label} className="p-4 transition-colors hover:border-border-strong">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[12.5px] font-medium text-ink-secondary">
                {item.label}
              </span>
              <span
                className={
                  item.accent
                    ? 'inline-flex h-7 w-7 items-center justify-center rounded-md border border-accent-border bg-accent-soft text-accent-text'
                    : 'inline-flex h-7 w-7 items-center justify-center rounded-md border border-border-subtle bg-surface-subtle text-ink-muted'
                }
              >
                <Icon className="h-3.5 w-3.5" strokeWidth={1.75} />
              </span>
            </div>
            <div
              className={
                item.monoValue
                  ? 'mt-2.5 font-mono text-[26px] leading-[32px] font-semibold tracking-[-0.02em] text-ink-primary tabular-nums'
                  : 'mt-2.5 text-[22px] leading-[32px] font-semibold tracking-[-0.015em] text-ink-primary'
              }
            >
              {item.value}
            </div>
            <div className="mt-1 truncate text-[12px] text-ink-muted tabular-nums">
              {item.meta}
            </div>
          </Card>
        );
      })}
    </div>
  );
}
