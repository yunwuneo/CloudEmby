import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertCircle,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  Lock,
  MoreHorizontal,
  RefreshCw,
  Search,
  Star,
  Unlock,
} from 'lucide-react';
import { ApiError, api, getErrorMessage } from '../../lib/api-client';
import {
  formatEpisodeCode,
  formatRelativeTime,
  ticksToDuration,
  ticksToPercent,
  ticksToTimestamp,
} from '../../lib/format';
import type { MediaFileItem } from '../../types/admin';
import { cn } from '../../lib/cn';
import { Button } from '../../components/ui/Button';
import { ConfirmDialog } from '../../components/ui/ConfirmDialog';
import { CopyButton } from '../../components/ui/CopyButton';
import { Drawer } from '../../components/ui/Drawer';
import { DropdownMenu, type DropdownMenuEntry } from '../../components/ui/DropdownMenu';
import { QueryErrorState } from '../../components/ui/QueryErrorState';
import { Skeleton } from '../../components/ui/Skeleton';
import { StatusDot } from '../../components/ui/StatusDot';
import { useToast } from '../../components/ui/Toast';
import { MediaPoster } from './MediaPoster';
import { MediaSourceRow } from './MediaSourceRow';
import { TmdbOverrideModal } from './TmdbOverrideModal';
import { getMatchSourceMeta } from './matchSource';

interface MediaDetailDrawerProps {
  itemId: string | null;
  onClose: () => void;
  onItemChanged?: (winnerItemId: string) => void;
}

export function MediaDetailDrawer({
  itemId,
  onClose,
  onItemChanged,
}: MediaDetailDrawerProps) {
  const queryClient = useQueryClient();
  const toast = useToast();

  const [selectedSeasonNum, setSelectedSeasonNum] = useState<number | null>(null);
  const [expandedEpisodeId, setExpandedEpisodeId] = useState<string | null>(null);
  const [overviewExpanded, setOverviewExpanded] = useState(false);
  const [overrideModalOpen, setOverrideModalOpen] = useState(false);
  const [forceScrapeConfirmOpen, setForceScrapeConfirmOpen] = useState(false);

  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['media-detail', itemId],
    queryFn: () => api.media.detail(itemId!),
    enabled: Boolean(itemId),
  });

  useEffect(() => {
    setExpandedEpisodeId(null);
    setOverviewExpanded(false);
  }, [data?.id]);

  useEffect(() => {
    const seasons = data?.seasons;
    if (!seasons || seasons.length === 0) {
      setSelectedSeasonNum(null);
      return;
    }
    setSelectedSeasonNum((prev) =>
      prev !== null && seasons.some((s) => s.season_number === prev)
        ? prev
        : seasons[0].season_number,
    );
  }, [data?.seasons]);

  useEffect(() => {
    if (!itemId) {
      setOverrideModalOpen(false);
      setForceScrapeConfirmOpen(false);
    }
  }, [itemId]);

  const lockMutation = useMutation({
    mutationFn: ({ id, locked }: { id: string; locked: boolean }) =>
      api.media.patch(id, { metadata_locked: locked }),
    onSuccess: (updated) => {
      queryClient.setQueryData(['media-detail', updated.id], updated);
      void queryClient.invalidateQueries({ queryKey: ['media'] });
      toast.success(updated.metadata_locked ? '已锁定信息' : '已解除锁定');
    },
    onError: (err) => {
      toast.error('更新锁定状态失败', getErrorMessage(err));
    },
  });

  const scrapeMutation = useMutation({
    mutationFn: ({ id, force }: { id: string; force: boolean }) =>
      api.media.scrape(id, { force }),
    onSuccess: (res) => {
      setForceScrapeConfirmOpen(false);
      queryClient.setQueryData(['media-detail', res.winner_item_id], res.item);
      if (res.merged && res.merged_from_item_id) {
        queryClient.removeQueries({
          queryKey: ['media-detail', res.merged_from_item_id],
          exact: true,
        });
      }
      void queryClient.invalidateQueries({ queryKey: ['media'] });
      void queryClient.invalidateQueries({ queryKey: ['libraries'] });
      void queryClient.invalidateQueries({ queryKey: ['dashboard'] });
      onItemChanged?.(res.winner_item_id);

      if (res.merged) {
        toast.success(`已与「${res.item.title}」自动合并，视频版本与观看记录均已保留`);
      } else if (res.item.scrape_status === 'failed' || Boolean(res.item.scrape_error)) {
        toast.warning(
          '自动识别未命中',
          res.item.scrape_error ?? '可点击「匹配信息」手动选择',
        );
      } else {
        toast.success(`已更新信息：${res.item.title}`);
      }
    },
    onError: (err, vars) => {
      if (err instanceof ApiError && err.status === 409 && !vars.force) {
        setForceScrapeConfirmOpen(true);
        return;
      }
      setForceScrapeConfirmOpen(false);
      toast.error('重新识别失败', getErrorMessage(err));
    },
  });

  const activeSeason =
    data?.seasons.find((s) => s.season_number === selectedSeasonNum) ?? data?.seasons[0];

  const allFilesForTech = useMemo<MediaFileItem[]>(() => {
    if (!data) return [];
    if (data.item_type === 'Series' && data.seasons.length > 0) {
      const list: MediaFileItem[] = [...data.media_files];
      for (const s of data.seasons) {
        for (const e of s.episodes) {
          list.push(...e.media_files);
        }
      }
      return list;
    }
    return data.media_files;
  }, [data]);

  const isTopLevel = data?.item_type === 'Movie' || data?.item_type === 'Series';
  const typeLabel =
    data?.item_type === 'Series'
      ? '剧集'
      : data?.item_type === 'Season'
        ? '季'
        : data?.item_type === 'Episode'
          ? '单集'
          : '电影';

  const metaItems = data
    ? [
        typeLabel,
        data.runtime_ticks !== null && data.runtime_ticks > 0
          ? ticksToDuration(data.runtime_ticks)
          : null,
        data.official_rating || null,
      ].filter(Boolean)
    : [];

  const menuItems: DropdownMenuEntry[] = data
    ? [
        {
          id: 'toggle-lock',
          label: data.metadata_locked ? '解除锁定' : '锁定信息',
          icon: data.metadata_locked ? (
            <Unlock className="h-3.5 w-3.5" strokeWidth={1.65} />
          ) : (
            <Lock className="h-3.5 w-3.5" strokeWidth={1.65} />
          ),
          disabled: lockMutation.isPending,
          onSelect: () =>
            lockMutation.mutate({
              id: data.id,
              locked: !data.metadata_locked,
            }),
        },
        ...(data.tmdb_id !== null
          ? [
              { type: 'divider' as const },
              {
                id: 'open-tmdb',
                label: '在 TMDB 查看',
                icon: <ExternalLink className="h-3.5 w-3.5" strokeWidth={1.65} />,
                onSelect: () => {
                  const mediaSeg = data.item_type === 'Series' ? 'tv' : 'movie';
                  window.open(
                    `https://www.themoviedb.org/${mediaSeg}/${data.tmdb_id}`,
                    '_blank',
                    'noopener,noreferrer',
                  );
                },
              },
            ]
          : []),
      ]
    : [];

  const matchSourceMeta = getMatchSourceMeta(data?.match_source);
  const scrapeStatusText =
    data?.scrape_status === 'scraped'
      ? '已识别'
      : data?.scrape_status === 'failed'
        ? '识别失败'
        : '未识别';

  const techSummaryParts = data
    ? [
        'ItemId',
        data.tmdb_id !== null ? `TMDB #${data.tmdb_id}` : null,
        matchSourceMeta?.label ?? null,
      ].filter(Boolean)
    : [];

  const overviewIsLong = Boolean(data?.overview && data.overview.length > 100);

  return (
    <Drawer
      open={Boolean(itemId)}
      onClose={onClose}
      width="detail"
      title={data ? data.title : '条目详情'}
    >
      {isLoading ? (
        <div className="space-y-5">
          <div className="flex gap-4">
            <Skeleton className="h-[108px] w-[72px] shrink-0 rounded-lg" />
            <div className="flex-1 space-y-2.5">
              <Skeleton className="h-5 w-48" />
              <Skeleton className="h-4 w-36" />
              <Skeleton className="h-12 w-full" />
            </div>
          </div>
          <Skeleton className="h-8 w-44" />
          <Skeleton className="h-24 w-full" />
          <Skeleton className="h-20 w-full" />
        </div>
      ) : isError || !data ? (
        <QueryErrorState
          error={error}
          onRetry={() => void refetch()}
          title="加载详情失败"
        />
      ) : (
        <div className="space-y-5">
          {/* Top basic info */}
          <div className="flex items-start gap-4">
            <MediaPoster
              src={data.poster_url}
              title={data.title}
              itemType={data.item_type}
              size="lg"
            />
            <div className="min-w-0 flex-1 space-y-1.5">
              <div className="flex flex-wrap items-baseline gap-1.5">
                <h3 className="text-[15.5px] leading-[22px] font-semibold text-ink-primary">
                  {data.title}
                </h3>
                {data.year && (
                  <span className="font-mono text-[13px] text-ink-muted tabular-nums">
                    ({data.year})
                  </span>
                )}
                {data.metadata_locked && (
                  <Lock
                    className="h-3.5 w-3.5 text-ink-muted"
                    strokeWidth={1.65}
                    aria-label="已锁定"
                  />
                )}
              </div>

              <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1 text-[12px] text-ink-muted tabular-nums">
                {metaItems.map((part, idx) => (
                  <span key={`${part}-${idx}`} className="inline-flex items-center gap-1.5">
                    {idx > 0 && <span aria-hidden="true">·</span>}
                    <span>{part}</span>
                  </span>
                ))}
                <span aria-hidden="true">·</span>
                <StatusDot
                  tone={data.is_available ? 'ok' : 'danger'}
                  label={data.is_available ? '可播放' : '不可用'}
                  labelClassName="text-[12px]"
                />
              </div>

              {data.overview && (
                <div className="pt-0.5">
                  <p
                    className={cn(
                      'text-[12.5px] leading-[19px] text-ink-secondary',
                      !overviewExpanded && 'line-clamp-3',
                    )}
                  >
                    {data.overview}
                  </p>
                  {overviewIsLong && (
                    <button
                      type="button"
                      onClick={() => setOverviewExpanded((prev) => !prev)}
                      className="mt-0.5 text-[12px] text-ink-muted transition-colors hover:text-ink-primary"
                    >
                      {overviewExpanded ? '收起' : '展开'}
                    </button>
                  )}
                </div>
              )}
            </div>
          </div>

          {/* Compact action row */}
          {isTopLevel && (
            <div className="space-y-2.5">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5">
                  <Button
                    variant="secondary"
                    size="sm"
                    icon={<Search className="h-3.5 w-3.5" strokeWidth={1.65} />}
                    onClick={() => setOverrideModalOpen(true)}
                  >
                    匹配信息
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    loading={scrapeMutation.isPending}
                    icon={<RefreshCw className="h-3.5 w-3.5" strokeWidth={1.65} />}
                    onClick={() => {
                      if (data.metadata_locked) {
                        setForceScrapeConfirmOpen(true);
                      } else {
                        scrapeMutation.mutate({ id: data.id, force: false });
                      }
                    }}
                  >
                    重新识别
                  </Button>
                </div>

                <DropdownMenu
                  align="end"
                  items={menuItems}
                  renderTrigger={(triggerProps) => (
                    <Button
                      {...triggerProps}
                      variant="ghost"
                      size="icon-sm"
                      title="更多操作"
                      aria-label="更多操作"
                    >
                      <MoreHorizontal className="h-4 w-4" strokeWidth={1.65} />
                    </Button>
                  )}
                />
              </div>

              {Boolean(data.scrape_error) && (
                <div className="flex items-start gap-2 rounded-md bg-status-danger-bg px-3 py-2 text-[12px] text-status-danger-text">
                  <AlertCircle
                    className="mt-0.5 h-3.5 w-3.5 shrink-0"
                    strokeWidth={1.65}
                    aria-hidden="true"
                  />
                  <span className="min-w-0 break-words leading-snug">{data.scrape_error}</span>
                </div>
              )}
            </div>
          )}

          {/* Video versions / Seasons & Episodes */}
          <section className="border-t border-border-subtle pt-4">
            {data.item_type === 'Series' && data.seasons.length > 0 ? (
              <div className="space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <h4 className="text-[13px] font-semibold text-ink-primary">
                    视频版本
                  </h4>
                  <span className="text-[12px] text-ink-muted tabular-nums">
                    {data.seasons.length} 季
                  </span>
                </div>

                {/* Season tabs */}
                <div className="flex flex-wrap gap-1">
                  {data.seasons.map((season) => {
                    const active = season.season_number === activeSeason?.season_number;
                    return (
                      <button
                        key={season.id}
                        type="button"
                        aria-pressed={active}
                        onClick={() => {
                          setSelectedSeasonNum(season.season_number);
                          setExpandedEpisodeId(null);
                        }}
                        className={cn(
                          'h-[28px] rounded-md px-2.5 text-[12px] transition-colors tabular-nums',
                          active
                            ? 'bg-surface-active font-medium text-ink-primary'
                            : 'text-ink-muted hover:bg-surface-hover hover:text-ink-primary',
                        )}
                      >
                        第 {season.season_number} 季
                        <span className="ml-1 opacity-75">{season.episode_count}</span>
                      </button>
                    );
                  })}
                </div>

                {/* Flat episode list */}
                {activeSeason && (
                  <div className="divide-y divide-border-subtle">
                    {activeSeason.episodes.map((ep) => {
                      const expanded = expandedEpisodeId === ep.id;
                      return (
                        <div key={ep.id}>
                          <button
                            type="button"
                            aria-expanded={expanded}
                            onClick={() => setExpandedEpisodeId(expanded ? null : ep.id)}
                            className="flex w-full items-center justify-between gap-3 py-2.5 text-left transition-colors hover:bg-surface-hover -mx-2 px-2 rounded-md"
                          >
                            <div className="flex min-w-0 items-center gap-2">
                              {expanded ? (
                                <ChevronDown
                                  className="h-3.5 w-3.5 shrink-0 text-ink-muted"
                                  strokeWidth={1.65}
                                />
                              ) : (
                                <ChevronRight
                                  className="h-3.5 w-3.5 shrink-0 text-ink-muted"
                                  strokeWidth={1.65}
                                />
                              )}
                              <span className="shrink-0 font-mono text-[12px] font-medium text-ink-secondary tabular-nums">
                                {formatEpisodeCode(ep.season_number, ep.episode_number)}
                              </span>
                              <span className="truncate text-[13px] text-ink-primary">
                                {ep.title}
                              </span>
                            </div>
                            <div className="flex shrink-0 items-center gap-2 text-[12px] text-ink-muted tabular-nums">
                              {ep.runtime_ticks !== null && ep.runtime_ticks > 0 && (
                                <span>{ticksToDuration(ep.runtime_ticks)}</span>
                              )}
                              {ep.source_count >= 2 && (
                                <span className="text-accent-text">{ep.source_count} 版本</span>
                              )}
                            </div>
                          </button>
                          {expanded && (
                            <div className="divide-y divide-border-subtle border-t border-border-subtle pl-6">
                              {ep.media_files.length === 0 ? (
                                <p className="py-2.5 text-[12px] text-ink-muted">暂无关联视频文件</p>
                              ) : (
                                ep.media_files.map((file) => (
                                  <MediaSourceRow key={file.id} file={file} />
                                ))
                              )}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            ) : (
              <div>
                <h4 className="mb-1 text-[13px] font-semibold text-ink-primary tabular-nums">
                  视频版本 ({data.media_files.length})
                </h4>
                {data.media_files.length === 0 ? (
                  <p className="py-3 text-[12.5px] text-ink-muted">暂无关联视频文件</p>
                ) : (
                  <div className="divide-y divide-border-subtle">
                    {data.media_files.map((file) => (
                      <MediaSourceRow key={file.id} file={file} />
                    ))}
                  </div>
                )}
              </div>
            )}
          </section>

          {/* Watch history */}
          <section className="border-t border-border-subtle pt-4">
            <h4 className="mb-2 text-[13px] font-semibold text-ink-primary">观看记录</h4>
            {data.play_states.length === 0 ? (
              <p className="py-2 text-[12.5px] text-ink-muted">暂无观看记录</p>
            ) : (
              <div className="divide-y divide-border-subtle">
                {data.play_states.map((ps) => {
                  const percent = ticksToPercent(ps.position_ticks, data.runtime_ticks);
                  return (
                    <div
                      key={ps.user_id}
                      className="flex flex-wrap items-center justify-between gap-3 py-2.5 text-[12.5px]"
                    >
                      <div className="flex min-w-[80px] items-center gap-1.5 font-medium text-ink-primary">
                        <span className="truncate">{ps.username}</span>
                        {ps.is_favorite && (
                          <Star
                            className="h-3.5 w-3.5 shrink-0 fill-status-warn text-status-warn"
                            strokeWidth={1.65}
                            aria-label="已收藏"
                          />
                        )}
                      </div>

                      <div className="flex min-w-0 flex-1 items-center justify-end gap-3 tabular-nums">
                        {ps.played ? (
                          <span className="text-[12px] text-ink-secondary">已看完</span>
                        ) : ps.position_ticks > 0 ? (
                          <div className="flex items-center gap-2">
                            {percent > 0 && (
                              <div className="h-[2px] w-16 overflow-hidden rounded-full bg-border-default">
                                <div
                                  className="h-full rounded-full bg-accent"
                                  style={{ width: `${percent}%` }}
                                />
                              </div>
                            )}
                            <span className="font-mono text-[11.5px] text-ink-secondary">
                              {ticksToTimestamp(ps.position_ticks)}
                              {percent > 0 ? ` (${percent}%)` : ''}
                            </span>
                          </div>
                        ) : (
                          <span className="text-[12px] text-ink-muted">未观看</span>
                        )}

                        <span className="shrink-0 text-[12px] text-ink-muted">
                          {ps.play_count} 次
                        </span>
                        <span className="shrink-0 text-[12px] text-ink-muted">
                          {formatRelativeTime(ps.last_played_at)}
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          {/* Collapsible technical info */}
          <section className="border-t border-border-subtle pt-4">
            <details className="group">
              <summary className="flex cursor-pointer list-none items-center gap-1.5 text-[12.5px] text-ink-muted transition-colors hover:text-ink-primary select-none [&::-webkit-details-marker]:hidden">
                <ChevronRight
                  className="h-3.5 w-3.5 shrink-0 transition-transform duration-150 group-open:rotate-90"
                  strokeWidth={1.65}
                  aria-hidden="true"
                />
                <span className="truncate">
                  技术信息
                  {techSummaryParts.length > 0 && (
                    <span className="ml-1.5 text-[11.5px] opacity-80">
                      ({techSummaryParts.join(' · ')})
                    </span>
                  )}
                </span>
              </summary>

              <div className="mt-3 space-y-2.5 text-[12px]">
                <div className="flex items-center justify-between gap-2">
                  <span className="shrink-0 text-ink-muted">ItemId</span>
                  <div className="flex min-w-0 items-center gap-1">
                    <code className="truncate font-mono text-[11.5px] text-ink-secondary">
                      {data.id}
                    </code>
                    <CopyButton value={data.id} size="xs" variant="ghost" ariaLabel="复制 ItemId" />
                  </div>
                </div>

                {data.tmdb_id !== null && (
                  <div className="flex items-center justify-between gap-2">
                    <span className="shrink-0 text-ink-muted">TMDB ID</span>
                    <div className="flex items-center gap-1">
                      <code className="font-mono text-[11.5px] text-ink-secondary tabular-nums">
                        {data.tmdb_id}
                      </code>
                      <CopyButton
                        value={String(data.tmdb_id)}
                        size="xs"
                        variant="ghost"
                        ariaLabel="复制 TMDB ID"
                      />
                    </div>
                  </div>
                )}

                <div className="flex items-center justify-between gap-2">
                  <span className="shrink-0 text-ink-muted">识别来源</span>
                  <span className="text-ink-secondary">{matchSourceMeta?.label ?? '—'}</span>
                </div>

                <div className="flex items-center justify-between gap-2">
                  <span className="shrink-0 text-ink-muted">识别状态</span>
                  <span className="text-ink-secondary">
                    {scrapeStatusText} · {data.metadata_locked ? '已锁定' : '未锁定'}
                  </span>
                </div>

                {allFilesForTech.length > 0 && (
                  <div className="space-y-1.5 border-t border-border-subtle pt-2.5">
                    <div className="text-[11.5px] text-ink-muted">视频源标识</div>
                    {allFilesForTech.map((file) => (
                      <div
                        key={file.id}
                        className="flex items-center justify-between gap-2 font-mono text-[11px] text-ink-muted"
                      >
                        <span className="min-w-0 truncate" title={file.file_name}>
                          {file.file_name}
                        </span>
                        <div className="flex shrink-0 items-center gap-1">
                          <span className="text-ink-secondary">{file.id}</span>
                          {file.scrape_status && <span>({file.scrape_status})</span>}
                          <CopyButton
                            value={file.id}
                            size="xs"
                            variant="ghost"
                            ariaLabel="复制 MediaSourceId"
                          />
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </details>
          </section>
        </div>
      )}

      <ConfirmDialog
        open={forceScrapeConfirmOpen}
        onClose={() => setForceScrapeConfirmOpen(false)}
        onConfirm={() => {
          if (data) {
            scrapeMutation.mutate({ id: data.id, force: true });
          }
        }}
        loading={scrapeMutation.isPending}
        variant="primary"
        confirmLabel="解除锁定并识别"
        title="重新识别此条目？"
        description="该条目信息已锁定，继续操作将解除锁定并重新识别元数据。"
      />

      <TmdbOverrideModal
        open={overrideModalOpen}
        item={data ?? null}
        onClose={() => setOverrideModalOpen(false)}
        onApplied={(winnerItemId) => {
          onItemChanged?.(winnerItemId);
        }}
      />
    </Drawer>
  );
}
