import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { ChevronLeft, ChevronRight, Film, Lock, Subtitles } from 'lucide-react';
import { api } from '../../lib/api-client';
import {
  formatDateTime,
  formatResolutionBadge,
  truncateMiddleId,
} from '../../lib/format';
import type {
  MediaSortField,
  ScrapeStatusFilter,
} from '../../types/admin';
import { PageHeader } from '../../components/layout/PageHeader';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { EmptyState } from '../../components/ui/EmptyState';
import { QueryErrorState } from '../../components/ui/QueryErrorState';
import { Skeleton } from '../../components/ui/Skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableHeaderCell,
  TableRow,
} from '../../components/ui/Table';
import { MediaFilters } from './MediaFilters';
import { MediaPoster } from './MediaPoster';
import { MediaDetailDrawer } from './MediaDetailDrawer';
import { getMatchSourceMeta } from './matchSource';

const VALID_SORTS: readonly MediaSortField[] = ['date_added', 'title', 'year', 'source_count'];
const VALID_SCRAPE_STATUSES: readonly ScrapeStatusFilter[] = [
  '',
  'scraped',
  'unscraped',
  'failed',
  'locked',
];

export function MediaPage() {
  const [searchParams, setSearchParams] = useSearchParams();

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
  const pageSize = searchParams.get('page_size') === '50' ? 50 : 20;

  const [searchInput, setSearchInput] = useState(q);
  const [selectedItemId, setSelectedItemId] = useState<string | null>(null);

  useEffect(() => {
    setSearchInput(q);
  }, [q]);

  const updateParams = (patch: Record<string, string | null>, resetPage = true) => {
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
  };

  // Debounce search input -> URL query
  useEffect(() => {
    const timer = window.setTimeout(() => {
      const trimmed = searchInput.trim();
      if (trimmed !== q) {
        updateParams({ q: trimmed || null });
      }
    }, 300);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchInput]);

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

  return (
    <div className="space-y-5">
      <PageHeader
        title="片库检视"
        description="检视逻辑 MediaItem（稳定 32 位 Hex ItemId）与底层物理文件源 MediaFiles[] 的解耦聚合结果。"
      />

      <MediaFilters
        libraries={libraries}
        libraryId={libraryId}
        itemType={itemType}
        scrapeStatus={scrapeStatus}
        searchInput={searchInput}
        multiSourceOnly={multiSourceOnly}
        sort={sort}
        onLibraryChange={(val) => updateParams({ library_id: val || null })}
        onItemTypeChange={(val) => updateParams({ item_type: val || null })}
        onScrapeStatusChange={(val) => updateParams({ scrape_status: val || null })}
        onSearchChange={setSearchInput}
        onMultiSourceChange={(val) =>
          updateParams({ multi_source_only: val ? 'true' : null })
        }
        onSortChange={(val) => updateParams({ sort: val === 'date_added' ? null : val })}
      />

      {isLoading ? (
        <Card className="p-4 space-y-2">
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="h-[60px] w-full rounded-lg" />
          ))}
        </Card>
      ) : isError ? (
        <QueryErrorState error={error} onRetry={() => void refetch()} title="加载片库列表失败" />
      ) : items.length === 0 && total > 0 && page > 1 ? (
        <EmptyState
          icon={<Film className="h-6 w-6" strokeWidth={1.6} />}
          title="当前页码超出范围"
          description={`共 ${total} 个逻辑条目（${totalPages} 页），当前请求为第 ${page} 页。`}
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
          icon={<Film className="h-6 w-6" strokeWidth={1.6} />}
          title={hasActiveFilters ? '未找到符合条件的媒体条目' : '片库暂无数据'}
          description={
            hasActiveFilters
              ? '请尝试放宽筛选条件或清空搜索关键词。'
              : '前往「媒体库与挂载」触发目录扫描后，逻辑条目将在此呈现。'
          }
          action={
            hasActiveFilters ? (
              <Button
                variant="secondary"
                size="sm"
                onClick={() => {
                  setSearchInput('');
                  setSearchParams({}, { replace: true });
                }}
              >
                重置筛选
              </Button>
            ) : undefined
          }
        />
      ) : (
        <Card className="overflow-hidden">
          <TableContainer>
            <Table>
              <TableHead>
                <tr>
                  <TableHeaderCell>影片 / 剧集</TableHeaderCell>
                  <TableHeaderCell>类型 / 媒体库</TableHeaderCell>
                  <TableHeaderCell>分辨率规格</TableHeaderCell>
                  <TableHeaderCell className="text-center">物理源</TableHeaderCell>
                  <TableHeaderCell className="text-center">外挂字幕</TableHeaderCell>
                  <TableHeaderCell className="text-right">入库时间</TableHeaderCell>
                </tr>
              </TableHead>
              <TableBody>
                {items.map((item) => (
                  <TableRow
                    key={item.id}
                    onClick={() => setSelectedItemId(item.id)}
                  >
                    <TableCell className="min-w-[260px]">
                      <div className="flex items-center gap-3">
                        <MediaPoster
                          src={item.poster_url}
                          title={item.title}
                          itemType={item.item_type}
                        />
                        <div className="min-w-0">
                          <div className="flex items-baseline gap-1.5">
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                setSelectedItemId(item.id);
                              }}
                              className="truncate rounded-sm text-left font-medium text-ink-primary hover:text-accent-text hover:underline"
                            >
                              {item.title}
                            </button>
                            {item.year && (
                              <span className="shrink-0 font-mono text-[12px] text-ink-muted tabular-nums">
                                {item.year}
                              </span>
                            )}
                          </div>
                          <div className="mt-0.5 flex flex-wrap items-center gap-2">
                            <span
                              title={item.id}
                              className="font-mono text-[11px] text-ink-muted"
                            >
                              {truncateMiddleId(item.id, 8, 4)}
                            </span>
                            {item.scrape_status === 'failed' ? (
                              <Badge
                                variant="danger"
                                dot
                                title={
                                  item.scrape_error ||
                                  '点击打开详情抽屉查看失败原因或手动指定 TMDB ID'
                                }
                              >
                                刮削失败
                              </Badge>
                            ) : item.tmdb_id !== null && item.metadata_locked ? (
                              <Badge
                                variant="accent"
                                title={`元数据已锁定（来源：${getMatchSourceMeta(item.match_source)?.label ?? '未知'}），后续扫盘不会覆盖`}
                              >
                                <Lock className="h-3 w-3" strokeWidth={1.75} />
                                TMDB #{item.tmdb_id}
                              </Badge>
                            ) : item.tmdb_id !== null ? (
                              <Badge
                                variant="mono"
                                title={`匹配来源：${getMatchSourceMeta(item.match_source)?.label ?? 'TMDB'}`}
                              >
                                TMDB #{item.tmdb_id}
                              </Badge>
                            ) : (
                              <span
                                title="尚未匹配 TMDB 元数据"
                                className="text-[11px] text-ink-muted"
                              >
                                未刮削
                              </span>
                            )}
                            {item.metadata_locked && item.tmdb_id === null && (
                              <Badge
                                variant="accent"
                                title="元数据已锁定，后续扫盘与批量刮削不会覆盖"
                              >
                                <Lock className="h-3 w-3" strokeWidth={1.75} />
                                已锁定
                              </Badge>
                            )}
                          </div>
                        </div>
                      </div>
                    </TableCell>

                    <TableCell className="whitespace-nowrap">
                      <div className="flex items-center gap-1.5">
                        <Badge variant={item.item_type === 'Series' ? 'info' : 'neutral'}>
                          {item.item_type}
                        </Badge>
                        {item.item_type === 'Series' && item.episode_count > 0 && (
                          <span className="font-mono text-[11.5px] text-ink-muted tabular-nums">
                            {item.episode_count} 集
                          </span>
                        )}
                      </div>
                      <div className="mt-0.5 text-[12px] text-ink-muted">
                        {item.library_name}
                      </div>
                    </TableCell>

                    <TableCell>
                      <div className="flex flex-wrap items-center gap-1">
                        {item.resolutions.length > 0 ? (
                          item.resolutions.map((res) => (
                            <Badge key={res} variant="mono">
                              {formatResolutionBadge(res)}
                            </Badge>
                          ))
                        ) : (
                          <span className="text-[12px] text-ink-muted">—</span>
                        )}
                      </div>
                    </TableCell>

                    <TableCell className="text-center whitespace-nowrap">
                      {item.item_type === 'Series' && item.source_count === 0 ? (
                        <Badge variant="mono">按集挂载</Badge>
                      ) : (
                        <Badge variant={item.source_count >= 2 ? 'accent' : 'neutral'}>
                          {item.source_count} 源
                        </Badge>
                      )}
                    </TableCell>

                    <TableCell className="text-center whitespace-nowrap">
                      {item.subtitle_count > 0 ? (
                        <span className="inline-flex items-center gap-1 font-mono text-[12px] text-ink-secondary tabular-nums">
                          <Subtitles className="h-3.5 w-3.5 text-ink-muted" strokeWidth={1.75} />
                          {item.subtitle_count}
                        </span>
                      ) : (
                        <span className="text-[12px] text-ink-muted">—</span>
                      )}
                    </TableCell>

                    <TableCell className="text-right font-mono text-[12px] text-ink-muted tabular-nums whitespace-nowrap">
                      {formatDateTime(item.date_added)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>

          {/* Pagination bar */}
          <div className="flex flex-col gap-2 border-t border-border-subtle bg-surface-subtle/40 px-4 py-2.5 sm:flex-row sm:items-center sm:justify-between">
            <div className="text-[12px] text-ink-muted tabular-nums">
              共 <span className="font-mono text-ink-primary">{total}</span> 个逻辑条目 · 第{' '}
              <span className="font-mono text-ink-primary">{page}</span> /{' '}
              <span className="font-mono">{totalPages}</span> 页
            </div>

            <div className="flex items-center gap-2">
              <div className="flex items-center gap-1 text-[12px] text-ink-muted">
                <span>每页</span>
                {[20, 50].map((size) => (
                  <button
                    key={size}
                    type="button"
                    onClick={() => updateParams({ page_size: size === 20 ? null : String(size) })}
                    className={
                      pageSize === size
                        ? 'rounded border border-border-strong bg-surface-elevated px-2 py-0.5 font-mono text-[11.5px] font-medium text-ink-primary'
                        : 'rounded border border-transparent px-2 py-0.5 font-mono text-[11.5px] text-ink-muted hover:text-ink-primary'
                    }
                  >
                    {size}
                  </button>
                ))}
              </div>
              <Button
                variant="secondary"
                size="sm"
                disabled={page <= 1}
                icon={<ChevronLeft className="h-3.5 w-3.5" />}
                onClick={() => updateParams({ page: String(page - 1) }, false)}
              >
                上一页
              </Button>
              <Button
                variant="secondary"
                size="sm"
                disabled={page >= totalPages}
                onClick={() => updateParams({ page: String(page + 1) }, false)}
              >
                下一页
                <ChevronRight className="h-3.5 w-3.5" />
              </Button>
            </div>
          </div>
        </Card>
      )}

      <MediaDetailDrawer
        itemId={selectedItemId}
        onClose={() => setSelectedItemId(null)}
        onItemChanged={(winnerItemId) => setSelectedItemId(winnerItemId)}
      />
    </div>
  );
}
