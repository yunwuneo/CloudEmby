import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  AlertCircle,
  ChevronRight,
  CornerLeftUp,
  FileVideo,
  Folder,
  RefreshCw,
  Search,
} from 'lucide-react';
import { apiRequest, buildQuery, getErrorMessage } from '../../lib/api-client';
import { formatBytes, formatDateTime } from '../../lib/format';
import type { BrowseEntry, DriveBrowseResponse, DriveItem } from '../../types/admin';
import { cn } from '../../lib/cn';
import { Modal } from '../../components/ui/Modal';
import { Button } from '../../components/ui/Button';
import { Select } from '../../components/ui/Select';

interface RemoteDirectoryPickerModalProps {
  open: boolean;
  libraryName: string;
  drives: DriveItem[];
  mounting: boolean;
  onClose: () => void;
  onConfirm: (payload: {
    drive_account_id: string;
    root_external_id: string;
    root_path: string;
  }) => Promise<void>;
}

function splitBreadcrumbs(path: string): { label: string; path: string }[] {
  const clean = path.trim() || '/';
  const parts = clean.split('/').filter(Boolean);
  const crumbs: { label: string; path: string }[] = [{ label: '根目录', path: '/' }];
  let acc = '';
  for (const part of parts) {
    acc += `/${part}`;
    crumbs.push({ label: part, path: acc });
  }
  return crumbs;
}

export function RemoteDirectoryPickerModal({
  open,
  libraryName,
  drives,
  mounting,
  onClose,
  onConfirm,
}: RemoteDirectoryPickerModalProps) {
  const enabledDrives = useMemo(() => drives.filter((d) => d.is_enabled), [drives]);
  const [selectedDriveId, setSelectedDriveId] = useState('');
  const [currentPath, setCurrentPath] = useState('/');
  const [currentExternalId, setCurrentExternalId] = useState('/');
  const [filterText, setFilterText] = useState('');
  const [highlightedIndex, setHighlightedIndex] = useState(0);
  const listRef = useRef<HTMLDivElement>(null);
  const prevOpenRef = useRef(false);
  const optionIdPrefix = useId();

  useEffect(() => {
    const justOpened = open && !prevOpenRef.current;
    prevOpenRef.current = open;
    if (!open) return;

    if (justOpened) {
      const defaultDrive = enabledDrives[0]?.id ?? '';
      setSelectedDriveId(defaultDrive);
      setCurrentPath('/');
      setCurrentExternalId('/');
      setFilterText('');
      setHighlightedIndex(0);
      return;
    }

    const stillAvailable = enabledDrives.some((d) => d.id === selectedDriveId);
    if (!stillAvailable) {
      const nextDrive = enabledDrives[0]?.id ?? '';
      setSelectedDriveId(nextDrive);
      setCurrentPath('/');
      setCurrentExternalId('/');
      setFilterText('');
      setHighlightedIndex(0);
    }
  }, [open, enabledDrives, selectedDriveId]);

  const { data, isFetching, isError, error, refetch } = useQuery({
    queryKey: ['drive-browse', selectedDriveId, currentPath],
    queryFn: () =>
      apiRequest<DriveBrowseResponse>(
        `/api/admin/drives/${selectedDriveId}/browse${buildQuery({ path: currentPath })}`,
      ),
    enabled: open && Boolean(selectedDriveId),
    staleTime: 10_000,
    retry: 0,
  });

  const { dirs, files } = useMemo(() => {
    const raw = data?.entries ?? [];
    const q = filterText.trim().toLowerCase();
    const filtered = q ? raw.filter((e) => e.name.toLowerCase().includes(q)) : raw;
    return {
      dirs: filtered.filter((e) => e.is_dir),
      files: filtered.filter((e) => !e.is_dir),
    };
  }, [data?.entries, filterText]);

  const hasParent = Boolean(data?.parent_path !== null && data?.parent_path !== undefined && currentPath !== '/');

  type NavItem = { kind: 'parent'; path: string } | { kind: 'dir'; entry: BrowseEntry };
  const navItems: NavItem[] = useMemo(() => {
    const items: NavItem[] = [];
    if (hasParent && data?.parent_path) {
      items.push({ kind: 'parent', path: data.parent_path });
    }
    for (const d of dirs) {
      items.push({ kind: 'dir', entry: d });
    }
    return items;
  }, [hasParent, data?.parent_path, dirs]);

  useEffect(() => {
    setHighlightedIndex(0);
  }, [currentPath, selectedDriveId, filterText]);

  useEffect(() => {
    if (!open || isFetching || navItems.length === 0) return;
    const optionEl = document.getElementById(`${optionIdPrefix}-opt-${highlightedIndex}`);
    optionEl?.scrollIntoView({ block: 'nearest' });
  }, [open, isFetching, highlightedIndex, navItems.length, optionIdPrefix]);

  const navigateTo = (path: string, externalId?: string) => {
    const normalized = path || '/';
    setCurrentPath(normalized);
    setCurrentExternalId(externalId || normalized);
    setFilterText('');
    window.requestAnimationFrame(() => {
      listRef.current?.focus();
    });
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const target = event.target as HTMLElement;
    const isInput = target.tagName === 'INPUT' || target.tagName === 'SELECT' || target.tagName === 'TEXTAREA';

    if (event.key === 'ArrowDown' && navItems.length > 0) {
      event.preventDefault();
      setHighlightedIndex((prev) => Math.min(navItems.length - 1, prev + 1));
      return;
    }
    if (event.key === 'ArrowUp' && navItems.length > 0) {
      event.preventDefault();
      setHighlightedIndex((prev) => Math.max(0, prev - 1));
      return;
    }
    if (event.key === 'Enter' && target.tagName !== 'BUTTON' && target.tagName !== 'SELECT') {
      const item = navItems[highlightedIndex];
      if (!item) return;
      event.preventDefault();
      if (item.kind === 'parent') {
        navigateTo(item.path, item.path);
      } else {
        navigateTo(item.entry.path, item.entry.external_id);
      }
      return;
    }
    if (event.key === 'Backspace' && !isInput && hasParent && data?.parent_path) {
      event.preventDefault();
      navigateTo(data.parent_path, data.parent_path);
    }
  };

  const breadcrumbs = splitBreadcrumbs(data?.path ?? currentPath);
  const activeOptionId =
    !isFetching && !isError && navItems.length > 0 && highlightedIndex < navItems.length
      ? `${optionIdPrefix}-opt-${highlightedIndex}`
      : undefined;

  const handleConfirm = async () => {
    if (!selectedDriveId) return;
    await onConfirm({
      drive_account_id: selectedDriveId,
      root_external_id: currentExternalId || data?.path || currentPath,
      root_path: data?.path || currentPath,
    });
  };

  return (
    <Modal
      open={open}
      onClose={mounting ? () => undefined : onClose}
      size="lg"
      title={`挂载远端目录至「${libraryName}」`}
      description="浏览网盘目录并钻取至目标文件夹后确认挂载（文件仅作只读预览）。"
      footer={
        <div className="flex w-full flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0 flex-1 text-[12px] text-ink-secondary">
            <span>当前将挂载：</span>
            <span
              title={data?.path ?? currentPath}
              className="font-mono text-ink-primary break-all"
            >
              {data?.path ?? currentPath}
            </span>
          </div>
          <div className="flex shrink-0 items-center justify-end gap-2">
            <Button variant="secondary" onClick={onClose} disabled={mounting}>
              取消
            </Button>
            <Button
              variant="primary"
              loading={mounting}
              disabled={!selectedDriveId || isError || isFetching}
              onClick={() => void handleConfirm()}
            >
              确认挂载
            </Button>
          </div>
        </div>
      }
    >
      <div className="space-y-3" onKeyDown={handleKeyDown}>
        {/* Drive selector + filter */}
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-12">
          <div className="sm:col-span-7">
            <Select
              aria-label="选择网盘"
              value={selectedDriveId}
              disabled={enabledDrives.length === 0}
              onChange={(e) => {
                setSelectedDriveId(e.target.value);
                setCurrentPath('/');
                setCurrentExternalId('/');
                setFilterText('');
              }}
              options={
                enabledDrives.length > 0
                  ? enabledDrives.map((d) => ({
                      value: d.id,
                      label: `${d.name} (${d.provider_type === 'openlist' ? 'OpenList' : d.provider_type === 'mock' ? 'Mock' : '115 开放平台'})`,
                    }))
                  : [{ value: '', label: '暂无已启用的网盘' }]
              }
            />
          </div>
          <div className="relative sm:col-span-5">
            <Search
              className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted"
              strokeWidth={1.75}
            />
            <input
              type="text"
              value={filterText}
              onChange={(e) => setFilterText(e.target.value)}
              placeholder="筛选当前目录..."
              aria-label="筛选当前目录"
              className="h-[36px] w-full rounded-md border border-border-default bg-surface-subtle pl-8 pr-3 text-[12.5px] text-ink-primary placeholder:text-ink-muted focus:border-accent-border"
            />
          </div>
        </div>

        {/* Breadcrumb bar */}
        <div className="flex items-center justify-between gap-2 rounded-lg border border-border-default bg-surface-subtle px-3 py-1.5">
          <nav aria-label="目录面包屑" className="flex min-w-0 flex-wrap items-center gap-0.5 text-[12.5px]">
            {breadcrumbs.map((crumb, idx) => {
              const isLast = idx === breadcrumbs.length - 1;
              return (
                <span key={crumb.path} className="inline-flex min-w-0 items-center gap-0.5">
                  {idx > 0 && (
                    <ChevronRight className="h-3.5 w-3.5 shrink-0 text-ink-disabled" strokeWidth={1.75} />
                  )}
                  <button
                    type="button"
                    disabled={isLast}
                    onClick={() => navigateTo(crumb.path, crumb.path)}
                    className={cn(
                      'max-w-[160px] truncate rounded px-1.5 py-0.5 font-mono text-[12px] transition-colors',
                      isLast
                        ? 'font-medium text-ink-primary cursor-default'
                        : 'text-ink-secondary hover:bg-surface-hover hover:text-ink-primary',
                    )}
                  >
                    {crumb.label}
                  </button>
                </span>
              );
            })}
          </nav>

          <button
            type="button"
            onClick={() => void refetch()}
            title="刷新当前目录"
            aria-label="刷新当前目录"
            disabled={isFetching || !selectedDriveId}
            className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-ink-muted hover:bg-surface-hover hover:text-ink-primary disabled:opacity-40"
          >
            <RefreshCw className={cn('h-3.5 w-3.5', isFetching && 'animate-spin')} strokeWidth={1.75} />
          </button>
        </div>

        {/* Entry list */}
        <div
          ref={listRef}
          tabIndex={0}
          data-autofocus
          role="listbox"
          aria-activedescendant={activeOptionId}
          aria-label="远程目录列表，支持方向键选择、回车进入、退格返回上级"
          className="h-[300px] overflow-y-auto rounded-lg border border-border-default bg-surface focus-visible:outline-2 focus-visible:outline-accent"
        >
          {enabledDrives.length === 0 ? (
            <div className="flex h-full items-center justify-center px-6 text-center text-[13px] text-ink-muted">
              当前没有已启用的网盘，请先在「网盘管理」添加并启用网盘。
            </div>
          ) : isFetching ? (
            <div className="space-y-1 p-3">
              {Array.from({ length: 6 }).map((_, i) => (
                <div key={i} className="h-9 animate-pulse rounded-md bg-surface-hover" />
              ))}
            </div>
          ) : isError ? (
            <div className="flex h-full flex-col items-center justify-center gap-2 px-6 text-center">
              <AlertCircle className="h-6 w-6 text-status-danger-text" strokeWidth={1.75} />
              <p className="text-[13px] font-medium text-ink-primary">目录读取失败</p>
              <p className="max-w-sm text-[12px] text-ink-secondary">
                {getErrorMessage(error, '无法列举远端目录，可能触发了上游限流或超时')}
              </p>
              <Button variant="secondary" size="sm" onClick={() => void refetch()} className="mt-1">
                重试
              </Button>
            </div>
          ) : navItems.length === 0 && files.length === 0 ? (
            <div className="flex h-full items-center justify-center px-6 text-center text-[13px] text-ink-muted">
              {filterText ? '未匹配到相关目录或文件' : '该目录为空，仍可直接挂载此路径'}
            </div>
          ) : (
            <div role="none" className="divide-y divide-border-subtle">
              {navItems.map((item, idx) => {
                const active = idx === highlightedIndex;
                const optionId = `${optionIdPrefix}-opt-${idx}`;
                if (item.kind === 'parent') {
                  return (
                    <div
                      key="parent-row"
                      id={optionId}
                      role="option"
                      aria-selected={active}
                      onClick={() => setHighlightedIndex(idx)}
                      onDoubleClick={() => navigateTo(item.path, item.path)}
                      className={cn(
                        'flex w-full cursor-pointer items-center gap-2.5 px-3.5 py-2.5 text-left text-[13px] transition-colors',
                        active ? 'bg-accent-soft text-ink-primary' : 'text-ink-secondary hover:bg-surface-hover',
                      )}
                    >
                      <CornerLeftUp className="h-4 w-4 shrink-0 text-ink-muted" strokeWidth={1.75} />
                      <span className="font-mono text-[12px]">..</span>
                      <span className="text-[12px] text-ink-muted">返回上级目录</span>
                    </div>
                  );
                }

                const entry = item.entry;
                return (
                  <div
                    key={entry.external_id || entry.path}
                    id={optionId}
                    role="option"
                    aria-selected={active}
                    onClick={() => setHighlightedIndex(idx)}
                    onDoubleClick={() => navigateTo(entry.path, entry.external_id)}
                    className={cn(
                      'group flex cursor-pointer items-center justify-between gap-3 px-3.5 py-2.5 transition-colors',
                      active ? 'bg-accent-soft' : 'hover:bg-surface-hover',
                    )}
                  >
                    <div className="flex min-w-0 items-center gap-2.5">
                      <Folder
                        className={cn(
                          'h-4 w-4 shrink-0',
                          active ? 'text-accent-text' : 'text-ink-secondary',
                        )}
                        strokeWidth={1.75}
                      />
                      <span className="truncate text-[13px] font-medium text-ink-primary">
                        {entry.name}
                      </span>
                    </div>
                    <div className="flex shrink-0 items-center gap-3">
                      {entry.modified_at && (
                        <span className="hidden font-mono text-[11.5px] text-ink-muted tabular-nums sm:inline">
                          {formatDateTime(entry.modified_at)}
                        </span>
                      )}
                      <button
                        type="button"
                        tabIndex={-1}
                        aria-hidden="true"
                        onClick={(e) => {
                          e.stopPropagation();
                          navigateTo(entry.path, entry.external_id);
                        }}
                        className="rounded px-2 py-0.5 text-[11.5px] font-medium text-accent-text opacity-80 hover:bg-accent-soft hover:opacity-100"
                      >
                        进入 →
                      </button>
                    </div>
                  </div>
                );
              })}

              {files.length > 0 && (
                <div role="group" aria-label="只读文件预览" className="divide-y divide-border-subtle">
                  {files.map((file) => (
                    <div
                      key={file.external_id || file.path}
                      className="flex items-center justify-between gap-3 px-3.5 py-2 opacity-60 select-none"
                    >
                      <div className="flex min-w-0 items-center gap-2.5">
                        <FileVideo className="h-4 w-4 shrink-0 text-ink-muted" strokeWidth={1.6} />
                        <span className="truncate font-mono text-[12px] text-ink-secondary">
                          {file.name}
                        </span>
                      </div>
                      <div className="flex shrink-0 items-center gap-2 font-mono text-[11px] text-ink-muted tabular-nums">
                        <span>{formatBytes(file.size)}</span>
                        <span className="hidden sm:inline">只读预览</span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>

        <p className="text-[11.5px] text-ink-muted">
          键盘提示：<span className="font-mono">↑/↓</span> 移动选中 · <span className="font-mono">Enter</span> 或双击进入子目录 · <span className="font-mono">Backspace</span> 返回上级 · <span className="font-mono">Esc</span> 关闭
        </p>
      </div>
    </Modal>
  );
}
