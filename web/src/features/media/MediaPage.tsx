import { useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ChevronLeft,
  ChevronRight,
  Film,
  LayoutGrid,
  List,
  Lock,
  Subtitles,
} from 'lucide-react';
import { api } from '../../lib/api-client';
import { formatDateTime, formatResolutionBadge } from '../../lib/format';
import { cn } from '../../lib/cn';
import type {
  MediaSortField,
  MediaSummaryItem,
  ScrapeStatusFilter,
} from '../../types/admin';
import { ViewHeader } from '../../components/layout/ViewHeader';
import { Button } from '../../components/ui/Button';
import { EmptyState } from '../../components/ui/EmptyState';
import { ListContainer, ListRow } from '../../components/ui/List';
import { QueryErrorState } from '../../components/ui/QueryErrorState';
import { SegmentedControl } from '../../components/ui/SegmentedControl';
import { Skeleton } from '../../components/ui/Skeleton';
import { StatusDot } from '../../components/ui/StatusDot';
import { MediaDetailDrawer } from './MediaDetailDrawer';
import { MediaFilters } from './MediaFilters';
import { MediaPoster } from './MediaPoster';

const VALID_SORTS: readonly MediaSortField[] = ['date_added', 'title', 'year', 'source_count'];
const VALID_SCRAPE_STATUSES: readonly ScrapeStatusFilter[] = [
  '',
  'scraped',
  'unscraped',
  'failed',
  'locked',
];
const VIEW_STORAGE_KEY = 'cloudemby_media_view';

type MediaViewMode = 'grid' | 'list';

function readStoredViewMode(): MediaViewMode {
  try {
    return window.localStorage.getItem(VIEW_STORAGE_KEY) === 'list' ? 'list' : 'grid';
  } catch {
    return 'grid';
  }
}

function getResolutionRank(res: string): number {
  const lower = res.toLowerCase();
  if (lower.includes('4320') || lower.includes('8k')) return 5;
  if (lower.includes('2160') || lower.includes('4k')) return 4;
  if (lower.includes('1440') || lower.includes('2k')) return 3;
  if (lower.includes('1080')) return 2;
  if (lower.includes('720')) return 1;
  return 0;
}

function getBestResolution(resolutions: string[]): string | null {
  if (resolutions.length === 0) return null;
  let best = resolutions[0];
  for (let i = 1; i < resolutions.length; i += 1) {
    if (getResolutionRank(resolutions[i]) > getResolutionRank(best)) {
      best = resolutions[i];
    }
  }
  return formatResolutionBadge(best) || null;
}

function getCardSecondaryMeta(item: MediaSummaryItem): string {
  if (item.item_type === 'Series' && item.episode_count > 0) {
    return `${item.episode_count} 集`;
  }
  const bestRes = getBestResolution(item.resolutions);
  if (bestRes) return bestRes;
  return item.library_name;
}

function getMultiVersionLabel(item: MediaSummaryItem): string | null {
  if (item.item_type === 'Series') {
    return item.episode_count > 0 && item.source_count > item.episode_count
      ? '多版本'
      : null;
  }
  return item.source_count >= 2 ? `${item.source_count} 版本` : null;
}

export function MediaPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [viewMode, setViewMode] = useState<MediaViewMode>(readStoredViewMode);

  const libraryId = searchParams.get('library_id') ?? '';
  const rawItemType = searchParams.get('item_type') ?? '';
  const itemType: '' | 'Movie' | 'Series' =
    rawItemType === 'Movie' || rawItemType === 'Series' ? rawItemType : '';
  const rawScrapeStatus = searchParams.get('scrape_status') ?? '';
  const scrapeStatus: ScrapeStatusFilter = VALID_SCRAPE_STATUSES.includes(
    rawScrapeStatus as ScrapeStatusFilter,
  )
    ? (rawScrapeStatus as ScrapeStatusFilter)
    : '';
  const q = searchParams.get('q') ?? '';
  const multiSourceOnly = searchParams.get('multi_source_only') === 'true';
  const rawSort = searchParams.get('sort') ?? '';
  const sort: MediaSortField = VALID_SORTS.includes(rawSort as MediaSortField)
    ? (rawSort as MediaSortField)
    : 'date_added';
  const parsedPage = Number(searchParams.get('page') ?? '1');
  const page = Number.isInteger(parsedPage) && parsedPage >= 1 ? parsedPage : 1;
  const rawPageSize = Number(searchParams.get('page_size') ?? '');
  const pageSize =
    Number.isInteger(rawPageSize) && rawPageSize >= 1 && rawPageSize <= 100
      ? rawPageSize
      : 24;

  const [searchInput, setSearchInput] = useState(q);
  const [selectedItemId, setSelectedItemId] = useState<string | null>(null);

  useEffect(() => {
    setSearchInput(q);
  }, [q]);

  const handleViewModeChange = (next: MediaViewMode) => {
    setViewMode(next);
    try {
      window.localStorage.setItem(VIEW_STORAGE_KEY, next);
    } catch {
      // Ignore storage errors
    }
  };

  const updateParams = useCallback(
    (patch: Record<string, string | null>, resetPage = true) => {
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          for (const [k, v] of Object.entries(patch)) {
            if (!v) next.delete(k);
            else next.set(k, v);
          }
          if (resetPage) next.delete('page');
          return next;
        },
        { replace: true },
      );
    },
    [setSearchParams],
  );

  // Debounce search input -> URL query
  useEffect(() => {
    const trimmed = searchInput.trim();
    if (trimmed === q) return;
    const timer = window.setTimeout(() => {
      updateParams({ q: trimmed || null });
    }, 300);
    return () => window.clearTimeout(timer);
  }, [searchInput, q, updateParams]);

  const { data: librariesData } = useQuery({
    queryKey: ['libraries'],
    queryFn: () => api.libraries.list(),
    staleTime: 30_000,
  });

  const queryParams = {
    library_id: libraryId || undefined,
    item_type: itemType || undefined,
    scrape_status: scrapeStatus || undefined,
    q: q || undefined,
    multi_source_only: multiSourceOnly ? true : undefined,
    sort,
    page,
    page_size: pageSize,
  };

  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['media', queryParams],
    queryFn: () => api.media.list(queryParams),
  });

  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const libraries = librariesData?.items ?? [];
  const hasActiveFilters = Boolean(
    q || libraryId || itemType || scrapeStatus || multiSourceOnly,
  );

  const resetFilters = () => {
    setSearchInput('');
    setSearchParams({}, { replace: true });
  };

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden">
      <ViewHeader
        title="片库"
        count={!isLoading && !isError ? total : undefined}
        actions={
          <SegmentedControl<MediaViewMode>
            size="sm"
            ariaLabel="视图模式"
            value={viewMode}
            onChange={handleViewModeChange}
            options={[
              {
                value: 'grid',
                ariaLabel: '海报网格',
                label: <LayoutGrid className="h-3.5 w-3.5" strokeWidth={1.65} />,
              },
              {
                value: 'list',
                ariaLabel: '精简列表',
                label: <List className="h-3.5 w-3.5" strokeWidth={1.65} />,
              },
            ]}
          />
        }
      />

      <MediaFilters
        libraries={libraries}
        libraryId={libraryId}
        itemType={itemType}
        scrapeStatus={scrapeStatus}
        searchInput={searchInput}
        multiSourceOnly={multiSourceOnly}
        sort={sort}
        hasActiveFilters={hasActiveFilters}
        onLibraryChange={(val) => updateParams({ library_id: val || null })}
        onItemTypeChange={(val) => updateParams({ item_type: val || null })}
        onScrapeStatusChange={(val) => updateParams({ scrape_status: val || null })}
        onSearchChange={setSearchInput}
        onMultiSourceChange={(val) =>
          updateParams({ multi_source_only: val ? 'true' : null })
        }
        onSortChange={(val) => updateParams({ sort: val === 'date_added' ? null : val })}
        onReset={resetFilters}
      />

      {/* Scrollable main content */}
      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-5 md:px-6">
        {isLoading ? (
          viewMode === 'grid' ? (
            <div className="grid grid-cols-2 gap-x-4 gap-y-6 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6">
              {Array.from({ length: 12 }).map((_, i) => (
                <div key={i} className="space-y-2">
                  <Skeleton className="aspect-[2/3] w-full rounded-lg" />
                  <Skeleton className="h-3.5 w-3/4" />
                  <Skeleton className="h-3 w-1/2" />
                </div>
              ))}
            </div>
          ) : (
            <div className="space-y-2">
              {Array.from({ length: 8 }).map((_, i) => (
                <Skeleton key={i} className="h-[54px] w-full" />
              ))}
            </div>
          )
        ) : isError ? (
          <QueryErrorState error={error} onRetry={() => void refetch()} title="加载片库失败" />
        ) : items.length === 0 && total > 0 && page > 1 ? (
          <EmptyState
            icon={<Film className="h-6 w-6" strokeWidth={1.65} />}
            title="当前页码超出范围"
            description={`共 ${total} 项（${totalPages} 页），当前为第 ${page} 页。`}
            action={
              <Button
                variant="secondary"
                size="sm"
                onClick={() => updateParams({ page: null }, true)}
              >
                返回第 1 页
              </Button>
            }
          />
        ) : items.length === 0 ? (
          <EmptyState
            icon={<Film className="h-6 w-6" strokeWidth={1.65} />}
            title={hasActiveFilters ? '未找到匹配的内容' : '片库为空'}
            description={
              hasActiveFilters
                ? '试试调整筛选条件或清空搜索关键词。'
                : '前往「媒体库」添加目录并扫描后，影片和剧集将显示在这里。'
            }
            action={
              hasActiveFilters ? (
                <Button variant="secondary" size="sm" onClick={resetFilters}>
                  重置筛选
                </Button>
              ) : undefined
            }
          />
        ) : viewMode === 'grid' ? (
          <div className="grid grid-cols-2 gap-x-4 gap-y-6 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6">
            {items.map((item) => {
              const showFailed = item.scrape_status === 'failed';
              const multiVersionLabel = getMultiVersionLabel(item);
              const showLocked = item.metadata_locked;
              const hasBadges = showFailed || Boolean(multiVersionLabel) || showLocked;

              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setSelectedItemId(item.id)}
                  className="group min-w-0 rounded-lg text-left focus-visible:outline-2 focus-visible:outline-accent focus-visible:outline-offset-2"
                >
                  <div className="relative aspect-[2/3] w-full overflow-hidden rounded-lg border border-border-subtle bg-surface transition-colors duration-150 group-hover:border-border-strong">
                    <MediaPoster
                      src={item.poster_url}
                      title={item.title}
                      itemType={item.item_type}
                      size="fill"
                      className="rounded-none border-0"
                    />
                    {hasBadges && (
                      <div className="pointer-events-none absolute right-2 top-2 flex flex-col items-end gap-1">
                        {showFailed && (
                          <span className="inline-flex items-center gap-1 rounded bg-black/70 px-1.5 py-0.5 text-[10.5px] leading-[14px] font-medium text-white backdrop-blur-[2px]">
                            <span
                              className="h-1.5 w-1.5 rounded-full bg-status-danger"
                              aria-hidden="true"
                            />
                            识别失败
                          </span>
                        )}
                        {multiVersionLabel && (
                          <span className="rounded bg-black/70 px-1.5 py-0.5 text-[10.5px] leading-[14px] font-medium text-white tabular-nums backdrop-blur-[2px]">
                            {multiVersionLabel}
                          </span>
                        )}
                        {showLocked && (
                          <span
                            className="inline-flex h-[18px] w-[18px] items-center justify-center rounded bg-black/70 text-white backdrop-blur-[2px]"
                            title="已锁定"
                          >
                            <Lock className="h-2.5 w-2.5" strokeWidth={1.85} />
                          </span>
                        )}
                      </div>
                    )}
                  </div>
                  <div className="mt-2 min-w-0 space-y-0.5">
                    <p className="truncate text-[13px] leading-[18px] font-medium text-ink-primary">
                      {item.title}
                    </p>
                    <p className="truncate text-[11.5px] leading-[16px] text-ink-muted tabular-nums">
                      {item.year ?? '—'} · {getCardSecondaryMeta(item)}
                    </p>
                  </div>
                </button>
              );
            })}
          </div>
        ) : (
          <ListContainer>
            {items.map((item) => {
              const bestRes = getBestResolution(item.resolutions);
              const multiVersionLabel = getMultiVersionLabel(item);
              const specParts = [
                item.item_type === 'Series'
                  ? item.episode_count > 0
                    ? `${item.episode_count} 集`
                    : '剧集'
                  : bestRes,
                multiVersionLabel,
              ].filter(Boolean) as string[];

              return (
                <ListRow
                  key={item.id}
                  onClick={() => setSelectedItemId(item.id)}
                  className="min-h-[54px] py-1.5"
                >
                  {/* Left: tiny poster + title/year/library */}
                  <div className="flex min-w-0 flex-1 items-center gap-3">
                    <MediaPoster
                      src={item.poster_url}
                      title={item.title}
                      itemType={item.item_type}
                      size="xs"
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <span className="truncate text-[13.5px] font-medium text-ink-primary">
                          {item.title}
                        </span>
                        {item.year && (
                          <span className="shrink-0 text-[12px] text-ink-muted tabular-nums">
                            {item.year}
                          </span>
                        )}
                        {item.metadata_locked && (
                          <Lock
                            className="h-3 w-3 shrink-0 text-ink-muted"
                            strokeWidth={1.65}
                            aria-label="已锁定"
                          />
                        )}
                      </div>
                      <p className="truncate text-[12px] text-ink-muted">{item.library_name}</p>
                    </div>
                  </div>

                  {/* Middle: specs & status */}
                  <div className="hidden shrink-0 items-center gap-3 text-[12px] text-ink-muted tabular-nums sm:flex">
                    {specParts.length > 0 && (
                      <span className="font-mono text-[11.5px] text-ink-secondary">
                        {specParts.join(' · ')}
                      </span>
                    )}
                    {item.subtitle_count > 0 && (
                      <span
                        className="inline-flex items-center gap-1 text-[11.5px] text-ink-muted"
                        title={`${item.subtitle_count} 份外挂字幕`}
                      >
                        <Subtitles className="h-3.5 w-3.5" strokeWidth={1.65} />
                        {item.subtitle_count}
                      </span>
                    )}
                    <div className="flex w-[64px] shrink-0 items-center justify-end text-right">
                      {item.scrape_status === 'failed' ? (
                        <StatusDot
                          tone="danger"
                          label="识别失败"
                          title={item.scrape_error || '打开详情手动匹配'}
                          labelClassName="text-[12px]"
                        />
                      ) : item.scrape_status === 'unscraped' ? (
                        <span className="text-[12px] text-ink-muted">未识别</span>
                      ) : null}
                    </div>
                  </div>

                  {/* Right: date added */}
                  <span className="shrink-0 text-[12px] text-ink-muted tabular-nums whitespace-nowrap">
                    {formatDateTime(item.date_added, false)}
                  </span>
                </ListRow>
              );
            })}
          </ListContainer>
        )}
      </div>

      {/* Fixed 44px pagination footer */}
      <footer className="flex h-[44px] shrink-0 items-center justify-between gap-3 border-t border-border-subtle bg-canvas px-4 md:px-6">
        <div className="truncate text-[12px] text-ink-muted tabular-nums">
          共 <span className="text-ink-primary">{total}</span> 项 · 第{' '}
          <span className="text-ink-primary">{page}</span> / {totalPages} 页
        </div>

        <div className="flex shrink-0 items-center gap-2">
          <div className="hidden items-center gap-0.5 text-[12px] tabular-nums sm:flex">
            {[24, 48].map((size, idx) => (
              <span key={size} className="inline-flex items-center">
                {idx > 0 && <span className="mx-1 text-border-strong">|</span>}
                <button
                  type="button"
                  onClick={() => updateParams({ page_size: size === 24 ? null : String(size) })}
                  className={cn(
                    'rounded px-1.5 py-0.5 font-mono text-[11.5px] transition-colors',
                    pageSize === size
                      ? 'font-medium text-ink-primary'
                      : 'text-ink-muted hover:text-ink-primary',
                  )}
                >
                  {size}
                </button>
              </span>
            ))}
          </div>

          <div className="flex items-center gap-1">
            <Button
              variant="ghost"
              size="sm"
              disabled={page <= 1}
              icon={<ChevronLeft className="h-3.5 w-3.5" strokeWidth={1.65} />}
              onClick={() => updateParams({ page: page - 1 <= 1 ? null : String(page - 1) }, false)}
            >
              上一页
            </Button>
            <Button
              variant="ghost"
              size="sm"
              disabled={page >= totalPages}
              onClick={() => updateParams({ page: String(page + 1) }, false)}
            >
              下一页
              <ChevronRight className="h-3.5 w-3.5" strokeWidth={1.65} />
            </Button>
          </div>
        </div>
      </footer>

      <MediaDetailDrawer
        itemId={selectedItemId}
        onClose={() => setSelectedItemId(null)}
        onItemChanged={(winnerItemId) => setSelectedItemId(winnerItemId)}
      />
    </div>
  );
}
