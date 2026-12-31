import type {
  DashboardCacheStats,
  DashboardCounts,
  DashboardDriveSummary,
  DriveProviderType,
} from '../../types/admin';
import { cn } from '../../lib/cn';

interface MetricStripProps {
  counts: DashboardCounts;
  cache: DashboardCacheStats;
  drives: DashboardDriveSummary[];
}

function getShortProviderName(type: DriveProviderType): string {
  switch (type) {
    case 'openlist':
      return 'OpenList';
    case '115_open':
      return '115';
    case 'baidu_netdisk':
      return '百度';
    case 'mock':
      return '演示源';
  }
}

export function MetricStrip({ counts, cache, drives }: MetricStripProps) {
  const enabledTypes = Array.from(
    new Set(drives.filter((d) => d.is_enabled).map((d) => getShortProviderName(d.provider_type))),
  );

  const hasCacheRequests = cache.hit_rate !== null && cache.hits + cache.misses > 0;
  const memberMeta =
    hasCacheRequests && cache.hit_rate !== null
      ? `直链命中 ${Math.round(cache.hit_rate * 100)}%`
      : '服务运行中';

  const mediaItemsTooltip =
    counts.episodes > 0
      ? `电影 ${counts.movies} · 剧集 ${counts.series}（共 ${counts.episodes} 集）`
      : undefined;

  const driveMeta =
    enabledTypes.length > 0
      ? enabledTypes.join(' · ')
      : counts.drives_total === 0
        ? '未添加'
        : '已全部停用';

  const items = [
    {
      label: '影片与剧集',
      value: (counts.movies + counts.series).toLocaleString('en-US'),
      meta: `电影 ${counts.movies} · 剧集 ${counts.series}${counts.episodes > 0 ? ` · ${counts.episodes} 集` : ''}`,
      metaTitle: mediaItemsTooltip,
    },
    {
      label: '视频文件',
      value: counts.media_files.toLocaleString('en-US'),
      meta: `${counts.libraries} 个媒体库 · ${counts.subtitles} 条字幕`,
    },
    {
      label: '已连接网盘',
      value: `${counts.drives_enabled} / ${counts.drives_total}`,
      meta: driveMeta,
    },
    {
      label: '成员',
      value: counts.users_total.toLocaleString('en-US'),
      meta: memberMeta,
    },
  ];

  return (
    <section
      aria-label="核心统计"
      className="grid grid-cols-2 border-y border-border-subtle lg:grid-cols-4"
    >
      {items.map((item, index) => (
        <div
          key={item.label}
          className={cn(
            'min-w-0 py-5 border-border-subtle',
            index === 0 && 'pr-4 border-r border-b lg:border-b-0 lg:border-r-0 lg:pr-5',
            index === 1 && 'pl-4 border-b lg:border-b-0 lg:border-l lg:px-5',
            index === 2 && 'pr-4 border-r lg:border-r-0 lg:border-l lg:px-5',
            index === 3 && 'pl-4 lg:border-l lg:pl-5',
          )}
        >
          <p className="text-[12px] leading-[16px] text-ink-muted">{item.label}</p>
          <p className="mt-1.5 text-[26px] leading-[32px] font-semibold tracking-[-0.025em] text-ink-primary tabular-nums">
            {item.value}
          </p>
          <p
            title={item.metaTitle}
            className="mt-1 truncate text-[12px] leading-[16px] text-ink-muted tabular-nums"
          >
            {item.meta}
          </p>
        </div>
      ))}
    </section>
  );
}
