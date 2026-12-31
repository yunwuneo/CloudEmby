import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from 'react';
import { useNavigate } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertCircle, GitMerge, Search, Star } from 'lucide-react';
import { api, getErrorMessage } from '../../lib/api-client';
import { cn } from '../../lib/cn';
import type { MediaDetailItem, TmdbCandidateItem } from '../../types/admin';
import { Button } from '../../components/ui/Button';
import { Input } from '../../components/ui/Input';
import { Modal } from '../../components/ui/Modal';
import { SegmentedControl } from '../../components/ui/SegmentedControl';
import { Skeleton } from '../../components/ui/Skeleton';
import { Switch } from '../../components/ui/Switch';
import { useToast } from '../../components/ui/Toast';
import { TmdbCandidatePoster } from './TmdbCandidatePoster';

interface TmdbOverrideModalProps {
  open: boolean;
  item: MediaDetailItem | null;
  onClose: () => void;
  onApplied: (winnerItemId: string) => void;
}

type OverrideMode = 'search' | 'direct';

interface ParsedDirectId {
  id: number | null;
  fromUrl: boolean;
}

function parseTmdbIdInput(raw: string): ParsedDirectId {
  const trimmed = raw.trim();
  if (!trimmed) {
    return { id: null, fromUrl: false };
  }
  if (/^\d+$/.test(trimmed)) {
    const parsed = Number.parseInt(trimmed, 10);
    return { id: parsed > 0 ? parsed : null, fromUrl: false };
  }
  const urlMatch = trimmed.match(/themoviedb\.org\/(?:movie|tv)\/(\d+)/i);
  if (urlMatch) {
    const parsed = Number.parseInt(urlMatch[1], 10);
    return { id: parsed > 0 ? parsed : null, fromUrl: true };
  }
  const pathMatch = trimmed.match(/\/(?:movie|tv)\/(\d+)/i);
  if (pathMatch) {
    const parsed = Number.parseInt(pathMatch[1], 10);
    return { id: parsed > 0 ? parsed : null, fromUrl: true };
  }
  return { id: null, fromUrl: false };
}

export function TmdbOverrideModal({
  open,
  item,
  onClose,
  onApplied,
}: TmdbOverrideModalProps) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const toast = useToast();
  const listboxRef = useRef<HTMLDivElement>(null);
  const previewSeqRef = useRef(0);

  const [mode, setMode] = useState<OverrideMode>('search');
  const [searchQuery, setSearchQuery] = useState('');
  const [searchYear, setSearchYear] = useState('');
  const [submittedSearch, setSubmittedSearch] = useState<{
    q: string;
    year?: number;
    mediaType: 'movie' | 'tv';
  } | null>(null);
  const [selectedCandidate, setSelectedCandidate] = useState<TmdbCandidateItem | null>(null);

  const [directInput, setDirectInput] = useState('');
  const [directPreview, setDirectPreview] = useState<TmdbCandidateItem | null>(null);
  const [directError, setDirectError] = useState<string | null>(null);
  const [lockMetadata, setLockMetadata] = useState(true);

  const tmdbMediaType: 'movie' | 'tv' = item?.item_type === 'Series' ? 'tv' : 'movie';
  const parsedDirect = useMemo(() => parseTmdbIdInput(directInput), [directInput]);

  const openRef = useRef(open);
  openRef.current = open;
  const tmdbMediaTypeRef = useRef(tmdbMediaType);
  tmdbMediaTypeRef.current = tmdbMediaType;
  const latestDirectIdRef = useRef<number | null>(parsedDirect.id);
  latestDirectIdRef.current = parsedDirect.id;

  const previewMutation = useMutation({
    mutationFn: ({
      tmdbId,
      mediaType,
    }: {
      tmdbId: number;
      mediaType: 'movie' | 'tv';
      seq: number;
    }) => api.tmdb.getItem(mediaType, tmdbId),
    onSuccess: (candidate, vars) => {
      if (
        vars.seq !== previewSeqRef.current ||
        !openRef.current ||
        vars.tmdbId !== latestDirectIdRef.current ||
        vars.mediaType !== tmdbMediaTypeRef.current
      ) {
        return;
      }
      setDirectPreview(candidate);
      setDirectError(null);
    },
    onError: (err, vars) => {
      if (
        vars.seq !== previewSeqRef.current ||
        !openRef.current ||
        vars.tmdbId !== latestDirectIdRef.current ||
        vars.mediaType !== tmdbMediaTypeRef.current
      ) {
        return;
      }
      setDirectPreview(null);
      setDirectError(getErrorMessage(err, '未找到对应的 TMDB 条目'));
    },
  });

  useEffect(() => {
    previewSeqRef.current += 1;
    previewMutation.reset();

    if (!open || !item) {
      setMode('search');
      setSearchQuery('');
      setSearchYear('');
      setSubmittedSearch(null);
      setSelectedCandidate(null);
      setDirectInput('');
      setDirectPreview(null);
      setDirectError(null);
      setLockMetadata(true);
      return;
    }

    const initialTitle = item.title.trim();
    const initialYear = item.year ? String(item.year) : '';
    const mediaType: 'movie' | 'tv' = item.item_type === 'Series' ? 'tv' : 'movie';

    setMode('search');
    setSearchQuery(item.title);
    setSearchYear(initialYear);
    setSelectedCandidate(null);
    setDirectInput(item.tmdb_id ? String(item.tmdb_id) : '');
    setDirectPreview(null);
    setDirectError(null);
    setLockMetadata(true);
    setSubmittedSearch(
      initialTitle
        ? {
            q: initialTitle,
            year: item.year ?? undefined,
            mediaType,
          }
        : null,
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, item?.id]);

  const settingsQuery = useQuery({
    queryKey: ['settings'],
    queryFn: () => api.settings.get(),
    enabled: open,
    staleTime: 60_000,
  });

  const tmdbConfigured = Boolean(
    settingsQuery.data?.tmdb_enabled && settingsQuery.data?.tmdb_has_credential,
  );
  const tmdbUnconfigured = settingsQuery.isSuccess && !tmdbConfigured;
  const searchAllowed = settingsQuery.isError || (settingsQuery.isSuccess && tmdbConfigured);

  const searchQueryObj = useQuery({
    queryKey: [
      'tmdb-search',
      submittedSearch?.mediaType,
      submittedSearch?.q,
      submittedSearch?.year,
    ],
    queryFn: () =>
      api.tmdb.search({
        q: submittedSearch!.q,
        media_type: submittedSearch!.mediaType,
        year: submittedSearch!.year,
      }),
    enabled:
      open &&
      mode === 'search' &&
      Boolean(submittedSearch?.q) &&
      searchAllowed,
    staleTime: 60_000,
    retry: 0,
  });

  const results = searchQueryObj.data?.results ?? [];

  useEffect(() => {
    if (!open || mode !== 'search') return;
    if (results.length === 0) {
      setSelectedCandidate(null);
      return;
    }
    setSelectedCandidate((prev) => {
      if (prev && results.some((r) => r.tmdb_id === prev.tmdb_id)) {
        return prev;
      }
      return results[0];
    });
  }, [open, mode, results]);

  const applyMutation = useMutation({
    mutationFn: ({
      itemId,
      tmdbId,
      lock,
    }: {
      itemId: string;
      tmdbId: number;
      lock: boolean;
    }) => api.media.overrideTmdb(itemId, { tmdb_id: tmdbId, lock_metadata: lock }),
    onSuccess: (res) => {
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

      if (res.merged) {
        toast.success(
          `已与「${res.item.title}」自动合并，视频版本与观看记录均已保留`,
        );
      } else {
        toast.success(
          `已更新信息：${res.item.title}`,
          res.item.tmdb_id ? `TMDB #${res.item.tmdb_id}` : undefined,
        );
      }

      onApplied(res.winner_item_id);
      onClose();
    },
    onError: (err) => {
      toast.error('应用匹配信息失败', getErrorMessage(err));
    },
  });

  const targetTmdbId =
    mode === 'search' ? (selectedCandidate?.tmdb_id ?? null) : parsedDirect.id;

  const handleSearchSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (tmdbUnconfigured) return;
    const trimmed = searchQuery.trim();
    if (!trimmed) return;
    const parsedYear = /^\d{4}$/.test(searchYear.trim())
      ? Number.parseInt(searchYear.trim(), 10)
      : undefined;
    if (
      submittedSearch &&
      submittedSearch.q === trimmed &&
      submittedSearch.year === parsedYear &&
      submittedSearch.mediaType === tmdbMediaType
    ) {
      void searchQueryObj.refetch();
      return;
    }
    setSelectedCandidate(null);
    setSubmittedSearch({
      q: trimmed,
      year: parsedYear,
      mediaType: tmdbMediaType,
    });
  };

  const handlePreviewDirect = (e: FormEvent) => {
    e.preventDefault();
    if (!parsedDirect.id) {
      setDirectError('请输入有效的 TMDB ID 或 TMDB 网页链接');
      return;
    }
    setDirectError(null);
    previewSeqRef.current += 1;
    previewMutation.mutate({
      tmdbId: parsedDirect.id,
      mediaType: tmdbMediaType,
      seq: previewSeqRef.current,
    });
  };

  const handleApply = () => {
    if (!item || !targetTmdbId || applyMutation.isPending) return;
    applyMutation.mutate({
      itemId: item.id,
      tmdbId: targetTmdbId,
      lock: lockMetadata,
    });
  };

  const handleListboxKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (results.length === 0) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const currentIdx = selectedCandidate
        ? results.findIndex((r) => r.tmdb_id === selectedCandidate.tmdb_id)
        : -1;
      const nextIdx =
        e.key === 'ArrowDown'
          ? currentIdx < results.length - 1
            ? currentIdx + 1
            : 0
          : currentIdx > 0
            ? currentIdx - 1
            : results.length - 1;
      const next = results[nextIdx];
      setSelectedCandidate(next);
      const optEl = listboxRef.current?.querySelector<HTMLElement>(
        `#tmdb-opt-${next.tmdb_id}`,
      );
      optEl?.scrollIntoView({ block: 'nearest' });
    } else if (e.key === 'Enter' && selectedCandidate) {
      e.preventDefault();
      handleApply();
    }
  };

  const footerSelectionText = useMemo(() => {
    if (mode === 'search') {
      if (!selectedCandidate) return '请选择一条结果';
      const yr = selectedCandidate.year ? ` (${selectedCandidate.year})` : '';
      return `${selectedCandidate.title}${yr} · #${selectedCandidate.tmdb_id}`;
    }
    if (
      directPreview &&
      parsedDirect.id === directPreview.tmdb_id &&
      directPreview.media_type === tmdbMediaType
    ) {
      const yr = directPreview.year ? ` (${directPreview.year})` : '';
      return `${directPreview.title}${yr} · #${directPreview.tmdb_id}`;
    }
    if (parsedDirect.id) {
      return `TMDB #${parsedDirect.id}`;
    }
    return '请输入 TMDB ID';
  }, [mode, selectedCandidate, directPreview, parsedDirect.id, tmdbMediaType]);

  const itemTypeLabel = item?.item_type === 'Series' ? '剧集' : '电影';

  return (
    <Modal
      open={open}
      onClose={applyMutation.isPending ? () => undefined : onClose}
      closeOnBackdrop={!applyMutation.isPending}
      size="lg"
      title="匹配信息"
      description={
        item
          ? `${item.title}${item.year ? ` (${item.year})` : ''} · ${itemTypeLabel}`
          : undefined
      }
      footer={
        <div className="flex w-full flex-wrap items-center justify-between gap-3">
          <span className="min-w-0 truncate text-[12px] text-ink-muted tabular-nums">
            {footerSelectionText}
          </span>
          <div className="flex shrink-0 items-center gap-2">
            <Button
              variant="ghost"
              size="sm"
              onClick={onClose}
              disabled={applyMutation.isPending}
            >
              取消
            </Button>
            <Button
              variant="primary"
              size="sm"
              loading={applyMutation.isPending}
              disabled={!targetTmdbId}
              onClick={handleApply}
            >
              应用
            </Button>
          </div>
        </div>
      }
    >
      <div className="space-y-4">
        <SegmentedControl<OverrideMode>
          size="sm"
          ariaLabel="匹配方式"
          value={mode}
          onChange={setMode}
          options={[
            { value: 'search', label: '在线搜索' },
            { value: 'direct', label: '输入 TMDB ID' },
          ]}
        />

        {mode === 'search' ? (
          <div className="space-y-3">
            <form
              onSubmit={handleSearchSubmit}
              className="flex flex-wrap items-center gap-2 sm:flex-nowrap"
            >
              <Input
                size="sm"
                aria-label="搜索片名"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="输入电影或剧集片名…"
                containerClassName="min-w-[180px] flex-1"
              />
              <Input
                size="sm"
                aria-label="年份"
                mono
                inputMode="numeric"
                maxLength={4}
                value={searchYear}
                onChange={(e) =>
                  setSearchYear(e.target.value.replace(/\D/g, '').slice(0, 4))
                }
                placeholder="年份"
                containerClassName="w-[84px] shrink-0"
              />
              <Button
                type="submit"
                variant="secondary"
                size="sm"
                loading={searchQueryObj.isFetching}
                disabled={!searchQuery.trim()}
                icon={<Search className="h-3.5 w-3.5" strokeWidth={1.65} />}
              >
                搜索
              </Button>
            </form>

            <div
              ref={listboxRef}
              role="listbox"
              aria-label="搜索结果"
              aria-activedescendant={
                selectedCandidate ? `tmdb-opt-${selectedCandidate.tmdb_id}` : undefined
              }
              tabIndex={0}
              onKeyDown={handleListboxKeyDown}
              className="h-[280px] divide-y divide-border-subtle overflow-y-auto rounded-lg border border-border-default bg-canvas focus-visible:outline-2 focus-visible:outline-accent"
            >
              {tmdbUnconfigured && !searchQueryObj.isError ? (
                <div className="flex h-full flex-col items-center justify-center gap-2.5 p-6 text-center">
                  <AlertCircle className="h-5 w-5 text-ink-muted" strokeWidth={1.65} />
                  <p className="text-[13px] font-medium text-ink-secondary">
                    尚未配置 TMDB 凭据
                  </p>
                  <p className="text-[12px] text-ink-muted">
                    前往设置开启 TMDB 元数据并填写凭据后，即可在线搜索匹配信息。
                  </p>
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => {
                      onClose();
                      navigate('/settings?tab=scraper');
                    }}
                  >
                    前往设置
                  </Button>
                </div>
              ) : searchQueryObj.isFetching ? (
                <div className="space-y-2.5 p-3">
                  {Array.from({ length: 4 }).map((_, idx) => (
                    <div key={idx} className="flex items-center gap-3">
                      <Skeleton className="h-[66px] w-[44px] shrink-0 rounded-md" />
                      <div className="flex-1 space-y-2">
                        <Skeleton className="h-4 w-48" />
                        <Skeleton className="h-3 w-32" />
                        <Skeleton className="h-3 w-full" />
                      </div>
                    </div>
                  ))}
                </div>
              ) : searchQueryObj.isError ? (
                <div className="flex h-full flex-col items-center justify-center gap-2.5 p-6 text-center">
                  <AlertCircle className="h-5 w-5 text-status-danger-text" strokeWidth={1.65} />
                  <p className="text-[12.5px] text-status-danger-text">
                    {getErrorMessage(searchQueryObj.error, 'TMDB 搜索失败')}
                  </p>
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => void searchQueryObj.refetch()}
                  >
                    重试
                  </Button>
                </div>
              ) : results.length === 0 ? (
                <div className="flex h-full flex-col items-center justify-center gap-1 p-6 text-center">
                  <p className="text-[13px] font-medium text-ink-secondary">
                    {submittedSearch ? '未找到匹配结果' : '输入片名后点击搜索'}
                  </p>
                  <p className="text-[12px] text-ink-muted">
                    可尝试去掉年份、使用原名，或切换「输入 TMDB ID」。
                  </p>
                </div>
              ) : (
                results.map((candidate) => {
                  const selected = selectedCandidate?.tmdb_id === candidate.tmdb_id;
                  return (
                    <button
                      key={candidate.tmdb_id}
                      id={`tmdb-opt-${candidate.tmdb_id}`}
                      type="button"
                      role="option"
                      tabIndex={-1}
                      aria-selected={selected}
                      onClick={() => {
                        setSelectedCandidate(candidate);
                        listboxRef.current?.focus();
                      }}
                      className={cn(
                        'flex w-full items-start gap-3 px-3.5 py-2.5 text-left transition-colors',
                        selected ? 'bg-surface-active' : 'hover:bg-surface-hover',
                      )}
                    >
                      <TmdbCandidatePoster
                        posterProxyUrl={candidate.poster_proxy_url}
                        title={candidate.title}
                        mediaType={candidate.media_type}
                      />

                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-baseline gap-1.5">
                          <span className="text-[13px] font-semibold text-ink-primary">
                            {candidate.title}
                          </span>
                          {candidate.year && (
                            <span className="font-mono text-[12px] text-ink-muted tabular-nums">
                              {candidate.year}
                            </span>
                          )}
                          {candidate.original_title &&
                            candidate.original_title !== candidate.title && (
                              <span className="truncate text-[12px] text-ink-muted">
                                {candidate.original_title}
                              </span>
                            )}
                        </div>

                        <div className="flex flex-wrap items-center gap-2 text-[11.5px] text-ink-muted tabular-nums">
                          <span className="font-mono">#{candidate.tmdb_id}</span>
                          {candidate.vote_average !== null && candidate.vote_average > 0 && (
                            <span className="inline-flex items-center gap-0.5 text-status-warn-text">
                              <Star className="h-3 w-3 fill-current" strokeWidth={1.65} />
                              {candidate.vote_average.toFixed(1)}
                            </span>
                          )}
                        </div>

                        {candidate.overview ? (
                          <p className="line-clamp-2 text-[12px] leading-snug text-ink-muted">
                            {candidate.overview}
                          </p>
                        ) : (
                          <p className="text-[11.5px] text-ink-disabled">暂无简介</p>
                        )}
                      </div>

                      <span
                        aria-hidden="true"
                        className={cn(
                          'mt-1 inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full border transition-colors',
                          selected
                            ? 'border-accent bg-accent/15'
                            : 'border-border-strong bg-transparent',
                        )}
                      >
                        {selected && <span className="h-2 w-2 rounded-full bg-accent" />}
                      </span>
                    </button>
                  );
                })
              )}
            </div>
          </div>
        ) : (
          <div className="space-y-3">
            <form onSubmit={handlePreviewDirect} className="flex items-start gap-2">
              <Input
                size="sm"
                aria-label="输入 TMDB ID 或链接"
                mono
                value={directInput}
                onChange={(e) => {
                  const next = e.target.value;
                  setDirectInput(next);
                  setDirectError(null);
                  const nextParsed = parseTmdbIdInput(next);
                  if (nextParsed.id !== parsedDirect.id) {
                    previewSeqRef.current += 1;
                    if (previewMutation.isPending) {
                      previewMutation.reset();
                    }
                  }
                  if (directPreview && nextParsed.id !== directPreview.tmdb_id) {
                    setDirectPreview(null);
                  }
                }}
                placeholder="例如 693134 或 TMDB 网页链接"
                hint={
                  parsedDirect.fromUrl && parsedDirect.id
                    ? `已识别 ID：${parsedDirect.id}`
                    : '支持纯数字 ID 或完整 themoviedb.org 链接。'
                }
                error={directError ?? undefined}
                containerClassName="flex-1"
              />
              <Button
                type="submit"
                variant="secondary"
                size="sm"
                loading={previewMutation.isPending}
                disabled={!parsedDirect.id}
              >
                预览
              </Button>
            </form>

            {previewMutation.isPending ? (
              <div className="flex items-center gap-3 rounded-lg border border-border-subtle p-3">
                <Skeleton className="h-[66px] w-[44px] shrink-0 rounded-md" />
                <div className="flex-1 space-y-2">
                  <Skeleton className="h-4 w-48" />
                  <Skeleton className="h-3 w-28" />
                  <Skeleton className="h-3 w-full" />
                </div>
              </div>
            ) : directPreview &&
              directPreview.tmdb_id === parsedDirect.id &&
              directPreview.media_type === tmdbMediaType ? (
              <div className="flex items-start gap-3 rounded-lg border border-border-default bg-surface-subtle/60 p-3">
                <TmdbCandidatePoster
                  posterProxyUrl={directPreview.poster_proxy_url}
                  title={directPreview.title}
                  mediaType={directPreview.media_type}
                />
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-baseline gap-1.5">
                    <span className="text-[13px] font-semibold text-ink-primary">
                      {directPreview.title}
                    </span>
                    {directPreview.year && (
                      <span className="font-mono text-[12px] text-ink-muted tabular-nums">
                        {directPreview.year}
                      </span>
                    )}
                    {directPreview.original_title &&
                      directPreview.original_title !== directPreview.title && (
                        <span className="truncate text-[12px] text-ink-muted">
                          {directPreview.original_title}
                        </span>
                      )}
                  </div>
                  <div className="flex flex-wrap items-center gap-2 text-[11.5px] text-ink-muted tabular-nums">
                    <span className="font-mono">#{directPreview.tmdb_id}</span>
                    {directPreview.vote_average !== null && directPreview.vote_average > 0 && (
                      <span className="inline-flex items-center gap-0.5 text-status-warn-text">
                        <Star className="h-3 w-3 fill-current" strokeWidth={1.65} />
                        {directPreview.vote_average.toFixed(1)}
                      </span>
                    )}
                  </div>
                  {directPreview.overview && (
                    <p className="line-clamp-2 text-[12px] leading-snug text-ink-muted">
                      {directPreview.overview}
                    </p>
                  )}
                </div>
              </div>
            ) : (
              <p className="py-4 text-center text-[12px] text-ink-muted">
                点击「预览」可核对片名与海报，也可直接点击「应用」。
              </p>
            )}
          </div>
        )}

        <div className="border-t border-border-subtle pt-3.5">
          <Switch
            label="锁定信息"
            description="开启后，后续扫描不会覆盖此条目的片名、海报与绑定关系。"
            checked={lockMetadata}
            onChange={setLockMetadata}
          />
        </div>

        <div className="flex items-start gap-2 text-[12px] leading-snug text-ink-muted">
          <GitMerge className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-disabled" strokeWidth={1.65} />
          <span>若片库中已存在相同条目，将自动合并视频版本并保留全部观看记录。</span>
        </div>
      </div>
    </Modal>
  );
}
