import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertCircle,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  Lock,
  RefreshCw,
  Search,
  Star,
  Subtitles,
  Unlock,
} from 'lucide-react';
import { ApiError, api, getErrorMessage } from '../../lib/api-client';
import {
  formatDateTime,
  formatEpisodeCode,
  ticksToDuration,
  ticksToPercent,
  ticksToTimestamp,
} from '../../lib/format';
import type { MediaFileItem } from '../../types/admin';
import { cn } from '../../lib/cn';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { ConfirmDialog } from '../../components/ui/ConfirmDialog';
import { CopyButton } from '../../components/ui/CopyButton';
import { Drawer } from '../../components/ui/Drawer';
import { QueryErrorState } from '../../components/ui/QueryErrorState';
import { Skeleton } from '../../components/ui/Skeleton';
import { useToast } from '../../components/ui/Toast';
import { MediaPoster } from './MediaPoster';
import { MediaSourceCard } from './MediaSourceCard';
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
  const [overrideModalOpen, setOverrideModalOpen] = useState(false);
  const [forceScrapeConfirmOpen, setForceScrapeConfirmOpen] = useState(false);

  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['media-detail', itemId],
    queryFn: () => api.media.detail(itemId!),
    enabled: Boolean(itemId),
  });

  useEffect(() => {
    setExpandedEpisodeId(null);
    if (data?.seasons && data.seasons.length > 0) {
      setSelectedSeasonNum(data.seasons[0].season_number);
    } else {
      setSelectedSeasonNum(null);
    }
  }, [data?.id, data?.seasons]);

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
      toast.success(updated.metadata_locked ? '已锁定元数据' : '已解除元数据锁定');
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
        toast.success(
          `已与库内已有「${res.item.title}」自动合并，物理源与全部播放进度均已保留`,
        );
      } else if (res.item.scrape_status === 'failed' || Boolean(res.item.scrape_error)) {
        toast.warning(
          '自动刮削未命中',
          res.item.scrape_error ?? '请尝试手动指定 TMDB ID',
        );
      } else {
        toast.success(
          `已更新元数据：${res.item.title}${res.item.tmdb_id ? ` (TMDB #${res.item.tmdb_id})` : ''}`,
        );
      }
    },
    onError: (err, vars) => {
      if (err instanceof ApiError && err.status === 409 && !vars.force) {
        setForceScrapeConfirmOpen(true);
        return;
      }
      setForceScrapeConfirmOpen(false);
      toast.error('重新自动刮削失败', getErrorMessage(err));
    },
  });

  const activeSeason = data?.seasons.find((s) => s.season_number === selectedSeasonNum) ?? data?.seasons[0];
  const allTopSubtitles = (data?.media_files ?? []).flatMap((f) => f.subtitles);

  const collectEpisodeFiles = (): MediaFileItem[] => {
    if (!data?.seasons) return [];
    const list: MediaFileItem[] = [];
    for (const s of data.seasons) {
      for (const e of s.episodes) {
        list.push(...e.media_files);
      }
    }
    return list;
  };

  const totalSubtitleCount =
    allTopSubtitles.length +
    collectEpisodeFiles().reduce((sum, f) => sum + f.subtitles.length, 0);

  return (
    <Drawer
      open={Boolean(itemId)}
      onClose={onClose}
      width="detail"
      title={data ? data.title : '逻辑条目详情'}
      subtitle={
        data
          ? `${data.library_name} · ${data.item_type}${data.year ? ` · ${data.year}` : ''}`
          : '正在读取 MediaItem 与解耦物理源...'
      }
    >
      {isLoading ? (
        <div className="space-y-4">
          <div className="flex gap-4">
            <Skeleton className="h-[108px] w-[72px] rounded-lg" />
            <div className="flex-1 space-y-2.5">
              <Skeleton className="h-5 w-48" />
              <Skeleton className="h-4 w-32" />
              <Skeleton className="h-8 w-full" />
            </div>
          </div>
          <Skeleton className="h-32 w-full rounded-lg" />
          <Skeleton className="h-24 w-full rounded-lg" />
        </div>
      ) : isError || !data ? (
        <QueryErrorState
          error={error}
          onRetry={() => void refetch()}
          title="加载条目详情失败"
        />
      ) : (
        <div className="space-y-6">
          {/* Section 1: Logical MediaItem header */}
          <div className="flex gap-4">
            <MediaPoster
              src={data.poster_url}
              title={data.title}
              itemType={data.item_type}
              size="lg"
            />
            <div className="min-w-0 flex-1 space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="text-[16px] font-semibold text-ink-primary">
                  {data.title}
                </h3>
                {data.year && (
                  <span className="font-mono text-[13px] text-ink-muted tabular-nums">
                    ({data.year})
                  </span>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                <Badge variant={data.item_type === 'Series' ? 'info' : 'accent'}>
                  {data.item_type}
                </Badge>
                <Badge variant={data.is_available ? 'ok' : 'danger'} dot>
                  {data.is_available ? '可播放' : '不可用'}
                </Badge>
                {data.runtime_ticks !== null && data.runtime_ticks > 0 && (
                  <Badge
                    variant="mono"
                    title={`原始 .NET Ticks: ${data.runtime_ticks.toLocaleString('en-US')}`}
                  >
                    {ticksToDuration(data.runtime_ticks)}
                  </Badge>
                )}
                {data.official_rating && <Badge variant="mono">{data.official_rating}</Badge>}
              </div>

              {/* Stable 32-char Hex ItemId */}
              <div className="space-y-1">
                <div className="text-[11px] font-medium text-ink-muted">
                  稳定逻辑 ItemId（与网盘物理文件解耦）
                </div>
                <div className="flex items-center gap-1.5">
                  <code className="min-w-0 flex-1 truncate rounded-md border border-border-default bg-surface-subtle px-2.5 py-1 font-mono text-[11.5px] text-ink-primary">
                    {data.id}
                  </code>
                  <CopyButton value={data.id} size="xs" ariaLabel="复制完整 ItemId" />
                </div>
              </div>
            </div>
          </div>

          {data.overview && (
            <p className="text-[12.5px] leading-relaxed text-ink-secondary">
              {data.overview}
            </p>
          )}

          {/* Section 2: Series Seasons / Episodes OR Movie MediaFiles */}
          {data.item_type === 'Series' && data.seasons.length > 0 ? (
            <section className="space-y-3">
              <div className="flex items-center justify-between gap-2">
                <h4 className="text-[13.5px] font-semibold text-ink-primary">
                  季与单集物理源
                </h4>
                <span className="font-mono text-[11.5px] text-ink-muted tabular-nums">
                  {data.seasons.length} 季 · {totalSubtitleCount} 份外挂字幕
                </span>
              </div>

              {/* Season pill bar */}
              <div className="flex flex-wrap gap-1.5">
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
                        'rounded-md border px-2.5 py-1 text-[12px] font-medium transition-colors',
                        active
                          ? 'border-accent-border bg-accent-soft text-accent-text'
                          : 'border-border-default bg-surface-subtle text-ink-secondary hover:border-border-strong hover:text-ink-primary',
                      )}
                    >
                      第 {season.season_number} 季
                      <span className="ml-1 font-mono text-[11px] opacity-80">
                        ({season.episode_count})
                      </span>
                    </button>
                  );
                })}
              </div>

              {/* Episodes list */}
              {activeSeason && (
                <div className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border-default bg-surface">
                  {activeSeason.episodes.map((ep) => {
                    const expanded = expandedEpisodeId === ep.id;
                    return (
                      <div key={ep.id}>
                        <button
                          type="button"
                          aria-expanded={expanded}
                          onClick={() => setExpandedEpisodeId(expanded ? null : ep.id)}
                          className="flex w-full items-center justify-between gap-3 px-3.5 py-2.5 text-left hover:bg-surface-hover/70 transition-colors"
                        >
                          <div className="flex min-w-0 items-center gap-2">
                            {expanded ? (
                              <ChevronDown className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
                            ) : (
                              <ChevronRight className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
                            )}
                            <span className="font-mono text-[12px] font-medium text-accent-text shrink-0">
                              {formatEpisodeCode(ep.season_number, ep.episode_number)}
                            </span>
                            <span className="truncate text-[13px] text-ink-primary">
                              {ep.title}
                            </span>
                          </div>
                          <div className="flex shrink-0 items-center gap-2 font-mono text-[11.5px] text-ink-muted tabular-nums">
                            {ep.runtime_ticks !== null && ep.runtime_ticks > 0 && (
                              <span title={`RunTimeTicks: ${ep.runtime_ticks}`}>
                                {ticksToDuration(ep.runtime_ticks)}
                              </span>
                            )}
                            <Badge variant={ep.source_count >= 2 ? 'accent' : 'neutral'}>
                              {ep.source_count} 源
                            </Badge>
                          </div>
                        </button>
                        {expanded && (
                          <div className="space-y-2 border-t border-border-subtle bg-canvas/40 p-3">
                            {ep.media_files.length === 0 ? (
                              <p className="text-[12px] text-ink-muted">该单集暂无关联物理文件源</p>
                            ) : (
                              ep.media_files.map((file) => (
                                <MediaSourceCard key={file.id} file={file} />
                              ))
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </section>
          ) : (
            <section className="space-y-3">
              <div>
                <h4 className="text-[13.5px] font-semibold text-ink-primary">
                  解耦物理文件源 ({data.media_files.length})
                </h4>
                <p className="mt-0.5 text-[12px] text-ink-muted">
                  以下物理源共同绑定至当前逻辑条目，洗版或新增清晰度源不会丢失观看进度。
                </p>
              </div>
              {data.media_files.length === 0 ? (
                <div className="rounded-lg border border-dashed border-border-default px-4 py-6 text-center text-[12.5px] text-ink-muted">
                  暂未绑定物理文件源
                </div>
              ) : (
                <div className="space-y-2.5">
                  {data.media_files.map((file) => (
                    <MediaSourceCard key={file.id} file={file} />
                  ))}
                </div>
              )}

              {allTopSubtitles.length === 0 && (
                <div className="flex items-center gap-2 rounded-lg border border-border-subtle bg-surface-subtle/50 px-3.5 py-2.5 text-[12px] text-ink-muted">
                  <Subtitles className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} />
                  未检测到同目录外挂字幕
                </div>
              )}
            </section>
          )}

          {/* Section 3: User Play States */}
          <section className="space-y-2.5">
            <h4 className="text-[13.5px] font-semibold text-ink-primary">
              用户播放状态（关联逻辑条目）
            </h4>
            {data.play_states.length === 0 ? (
              <p className="rounded-lg border border-border-subtle bg-surface-subtle/50 px-3.5 py-3 text-[12px] text-ink-muted">
                暂无用户观看记录
              </p>
            ) : (
              <div className="overflow-hidden rounded-lg border border-border-default">
                <table className="w-full text-left text-[12.5px]">
                  <thead className="border-b border-border-subtle bg-surface-subtle text-[11.5px] text-ink-muted">
                    <tr>
                      <th className="px-3 py-2 font-medium">用户</th>
                      <th className="px-3 py-2 font-medium">观看进度</th>
                      <th className="px-3 py-2 font-medium text-right">次数</th>
                      <th className="px-3 py-2 font-medium text-right">最近观看</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border-subtle">
                    {data.play_states.map((ps) => {
                      const percent = ticksToPercent(ps.position_ticks, data.runtime_ticks);
                      return (
                        <tr key={ps.user_id}>
                          <td className="px-3 py-2">
                            <span className="inline-flex items-center gap-1.5 font-medium text-ink-primary">
                              {ps.username}
                              {ps.is_favorite && (
                                <Star className="h-3.5 w-3.5 fill-status-warn text-status-warn" />
                              )}
                            </span>
                          </td>
                          <td className="px-3 py-2">
                            {ps.played ? (
                              <Badge variant="ok">已看完</Badge>
                            ) : ps.position_ticks > 0 ? (
                              <div className="space-y-1">
                                <span
                                  title={`PositionTicks: ${ps.position_ticks.toLocaleString('en-US')}`}
                                  className="font-mono text-[11.5px] text-ink-secondary tabular-nums"
                                >
                                  {ticksToTimestamp(ps.position_ticks)}
                                  {percent > 0 ? ` (${percent}%)` : ''}
                                </span>
                                {percent > 0 && (
                                  <div className="h-[3px] w-24 overflow-hidden rounded-full bg-border-default">
                                    <div
                                      className="h-full rounded-full bg-accent"
                                      style={{ width: `${percent}%` }}
                                    />
                                  </div>
                                )}
                              </div>
                            ) : (
                              <span className="text-ink-muted">未观看</span>
                            )}
                          </td>
                          <td className="px-3 py-2 text-right font-mono text-[12px] text-ink-secondary tabular-nums">
                            {ps.play_count}
                          </td>
                          <td className="px-3 py-2 text-right font-mono text-[11.5px] text-ink-muted tabular-nums">
                            {formatDateTime(ps.last_played_at)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* Section 4: TMDB Metadata & Override (Movie / Series top-level only) */}
          {(data.item_type === 'Movie' || data.item_type === 'Series') && (
            <section className="space-y-3.5 rounded-lg border border-border-default bg-surface-subtle/60 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h4 className="text-[13.5px] font-semibold text-ink-primary">
                  TMDB 元数据与纠偏
                </h4>
                {data.metadata_locked ? (
                  <Badge variant="accent">
                    <Lock className="h-3 w-3" strokeWidth={1.75} />
                    已锁定
                  </Badge>
                ) : (
                  <Badge variant="neutral">未锁定</Badge>
                )}
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div className="space-y-1">
                  <div className="text-[11px] font-medium text-ink-muted">TMDB ID</div>
                  {data.tmdb_id !== null ? (
                    <div className="flex items-center gap-1.5">
                      <span className="font-mono text-[13px] font-medium text-ink-primary tabular-nums">
                        #{data.tmdb_id}
                      </span>
                      <CopyButton
                        value={String(data.tmdb_id)}
                        size="xs"
                        ariaLabel="复制 TMDB ID"
                      />
                      <a
                        href={`https://www.themoviedb.org/${data.item_type === 'Series' ? 'tv' : 'movie'}/${data.tmdb_id}`}
                        target="_blank"
                        rel="noopener noreferrer"
                        title="在 TMDB 网站查看"
                        aria-label="在 TMDB 网站查看"
                        className="inline-flex h-6 w-6 items-center justify-center rounded border border-border-default bg-surface text-ink-muted transition-colors hover:border-border-strong hover:text-ink-primary"
                      >
                        <ExternalLink className="h-3 w-3" strokeWidth={1.75} />
                      </a>
                    </div>
                  ) : (
                    <div className="text-[12.5px] text-ink-muted">未刮削</div>
                  )}
                </div>

                <div className="space-y-1">
                  <div className="text-[11px] font-medium text-ink-muted">匹配来源</div>
                  <div>
                    {(() => {
                      const meta = getMatchSourceMeta(data.match_source);
                      return meta ? (
                        <Badge variant={meta.variant}>{meta.label}</Badge>
                      ) : (
                        <span className="text-[12.5px] text-ink-muted">—</span>
                      );
                    })()}
                  </div>
                </div>

                <div className="space-y-1">
                  <div className="text-[11px] font-medium text-ink-muted">刮削状态</div>
                  <div>
                    {data.scrape_status === 'scraped' ? (
                      <Badge variant="ok" dot>
                        已刮削
                      </Badge>
                    ) : data.scrape_status === 'failed' ? (
                      <Badge variant="danger" dot>
                        刮削失败
                      </Badge>
                    ) : (
                      <Badge variant="neutral">未刮削</Badge>
                    )}
                  </div>
                </div>
              </div>

              {Boolean(data.scrape_error) && (
                <div className="flex items-start gap-2 rounded-md border border-status-danger-border bg-status-danger-bg px-3 py-2 text-[12px] text-status-danger-text">
                  <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={1.75} />
                  <span className="min-w-0 break-words leading-snug">{data.scrape_error}</span>
                </div>
              )}

              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border-subtle pt-3">
                <Button
                  variant="ghost"
                  size="sm"
                  loading={lockMutation.isPending}
                  icon={
                    data.metadata_locked ? (
                      <Unlock className="h-3.5 w-3.5" strokeWidth={1.75} />
                    ) : (
                      <Lock className="h-3.5 w-3.5" strokeWidth={1.75} />
                    )
                  }
                  onClick={() =>
                    lockMutation.mutate({
                      id: data.id,
                      locked: !data.metadata_locked,
                    })
                  }
                >
                  {data.metadata_locked ? '解除锁定' : '锁定元数据'}
                </Button>

                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    variant="secondary"
                    size="sm"
                    loading={scrapeMutation.isPending}
                    icon={<RefreshCw className="h-3.5 w-3.5" strokeWidth={1.75} />}
                    onClick={() => {
                      if (data.metadata_locked) {
                        setForceScrapeConfirmOpen(true);
                      } else {
                        scrapeMutation.mutate({ id: data.id, force: false });
                      }
                    }}
                  >
                    重新自动刮削
                  </Button>
                  <Button
                    variant="primary"
                    size="sm"
                    icon={<Search className="h-3.5 w-3.5" strokeWidth={1.75} />}
                    onClick={() => setOverrideModalOpen(true)}
                  >
                    手动指定 / 搜索 TMDB
                  </Button>
                </div>
              </div>
            </section>
          )}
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
        confirmLabel="解除锁定并重刮"
        title="确认重新自动刮削？"
        description="当前条目元数据已锁定，继续操作将解除锁定并重新自动刮削，是否继续？"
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
