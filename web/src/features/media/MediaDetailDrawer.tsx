import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ChevronDown, ChevronRight, Lock, Star, Subtitles } from 'lucide-react';
import { apiRequest } from '../../lib/api-client';
import {
  formatDateTime,
  formatEpisodeCode,
  ticksToDuration,
  ticksToPercent,
  ticksToTimestamp,
} from '../../lib/format';
import type { MediaDetailItem, MediaFileItem } from '../../types/admin';
import { cn } from '../../lib/cn';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { CopyButton } from '../../components/ui/CopyButton';
import { Drawer } from '../../components/ui/Drawer';
import { QueryErrorState } from '../../components/ui/QueryErrorState';
import { Skeleton } from '../../components/ui/Skeleton';
import { MediaPoster } from './MediaPoster';
import { MediaSourceCard } from './MediaSourceCard';

interface MediaDetailDrawerProps {
  itemId: string | null;
  onClose: () => void;
}

export function MediaDetailDrawer({ itemId, onClose }: MediaDetailDrawerProps) {
  const [selectedSeasonNum, setSelectedSeasonNum] = useState<number | null>(null);
  const [expandedEpisodeId, setExpandedEpisodeId] = useState<string | null>(null);

  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['media-detail', itemId],
    queryFn: () => apiRequest<MediaDetailItem>(`/api/admin/media/${itemId}`),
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

          {/* Section 4: TMDB Metadata (Phase 3 read-only placeholder) */}
          <section className="rounded-lg border border-dashed border-border-default bg-surface-subtle/50 p-3.5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="space-y-0.5">
                <div className="flex items-center gap-2 text-[13px] font-medium text-ink-secondary">
                  <span>TMDB 元数据与纠偏</span>
                  <Badge variant="mono">Phase 3 开放</Badge>
                </div>
                <p className="text-[12px] text-ink-muted">
                  当前 TMDB ID：
                  <span className="ml-1 font-mono text-ink-secondary">
                    {data.tmdb_id ?? '未刮削'}
                  </span>
                  {data.match_source && (
                    <span className="ml-2">· 来源：{data.match_source}</span>
                  )}
                </p>
              </div>
              <Button
                variant="secondary"
                size="sm"
                disabled
                title="Phase 3 三层漏斗刮削器上线后开放手动纠偏与目录级缓存覆盖"
                icon={<Lock className="h-3.5 w-3.5" strokeWidth={1.75} />}
              >
                手动指定 TMDB ID
              </Button>
            </div>
          </section>
        </div>
      )}
    </Drawer>
  );
}
