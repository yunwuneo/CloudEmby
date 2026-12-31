import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { Link } from 'react-router-dom';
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
import { ApiError, api, getErrorMessage } from '../../lib/api-client';
import { formatBytes, formatDateTime } from '../../lib/format';
import type {
  BrowseEntry,
  DriveItem,
  MountCreateRequest,
  ScanIntervalMinutes,
  ScanMode,
} from '../../types/admin';
import { cn } from '../../lib/cn';
import { Modal } from '../../components/ui/Modal';
import { Button } from '../../components/ui/Button';
import { SegmentedControl } from '../../components/ui/SegmentedControl';
import { Select } from '../../components/ui/Select';
import {
  SCAN_INTERVAL_OPTIONS,
  SCAN_MODE_DESCRIPTIONS,
  SCAN_MODE_OPTIONS,
  formatDriveProviderLabel,
} from './scanStrategy';

interface DirStackItem {
  label: string;
  path: string;
  externalId: string;
}

interface RemoteDirectoryPickerModalProps {
  open: boolean;
  libraryName: string;
  drives: DriveItem[];
  mounting: boolean;
  onClose: () => void;
  onConfirm: (payload: MountCreateRequest) => Promise<void>;
}

function createRootStack(drive?: DriveItem): DirStackItem[] {
  if (drive?.provider_type === '115_open') {
    return [{ label: '/', path: '/', externalId: '0' }];
  }
  if (drive?.provider_type === 'baidu_netdisk') {
    return [{ label: '/', path: '/', externalId: '/' }];
  }
  return [{ label: '根目录', path: '/', externalId: '/' }];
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
  const [dirStack, setDirStack] = useState<DirStackItem[]>([
    { label: '根目录', path: '/', externalId: '/' },
  ]);
  const [scanMode, setScanMode] = useState<ScanMode>('incremental');
  const [scanInterval, setScanInterval] = useState<ScanIntervalMinutes>(0);
  const [filterText, setFilterText] = useState('');
  const [highlightedIndex, setHighlightedIndex] = useState(0);
  const listRef = useRef<HTMLDivElement>(null);
  const prevOpenRef = useRef(false);
  const optionIdPrefix = useId();

  useEffect(() => {
    const justOpened = open && !prevOpenRef.current;
    prevOpenRef.current = open;
    if (!open) {
      setSelectedDriveId('');
      setDirStack(createRootStack(undefined));
      setScanMode('incremental');
      setScanInterval(0);
      setFilterText('');
      setHighlightedIndex(0);
      return;
    }

    if (justOpened) {
      const defaultDrive = enabledDrives[0];
      setSelectedDriveId(defaultDrive?.id ?? '');
      setDirStack(createRootStack(defaultDrive));
      setScanMode('incremental');
      setScanInterval(0);
      setFilterText('');
      setHighlightedIndex(0);
      return;
    }

    const stillAvailable = enabledDrives.some((d) => d.id === selectedDriveId);
    if (!stillAvailable) {
      const nextDrive = enabledDrives[0];
      setSelectedDriveId(nextDrive?.id ?? '');
      setDirStack(createRootStack(nextDrive));
      setFilterText('');
      setHighlightedIndex(0);
    }
  }, [open, enabledDrives, selectedDriveId]);

  const selectedDrive = useMemo(
    () => enabledDrives.find((d) => d.id === selectedDriveId),
    [enabledDrives, selectedDriveId],
  );
  const is115 = selectedDrive?.provider_type === '115_open';
  const isBaidu = selectedDrive?.provider_type === 'baidu_netdisk';

  const currentStackItem = dirStack[dirStack.length - 1] ?? createRootStack(selectedDrive)[0];
  const currentPath = currentStackItem.path;
  const currentExternalId = currentStackItem.externalId;

  const { data, isFetching, isError, error, refetch } = useQuery({
    queryKey: ['drive-browse', selectedDriveId, currentExternalId, currentPath],
    queryFn: () => api.drives.browse(selectedDriveId, currentPath, currentExternalId),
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

  const hasParent = dirStack.length > 1;

  type NavItem = { kind: 'parent' } | { kind: 'dir'; entry: BrowseEntry };
  const navItems: NavItem[] = useMemo(() => {
    const items: NavItem[] = [];
    if (hasParent) {
      items.push({ kind: 'parent' });
    }
    for (const d of dirs) {
      items.push({ kind: 'dir', entry: d });
    }
    return items;
  }, [hasParent, dirs]);

  useEffect(() => {
    setHighlightedIndex(0);
  }, [currentPath, currentExternalId, selectedDriveId, filterText]);

  useEffect(() => {
    if (!open || isFetching || navItems.length === 0) return;
    const optionEl = document.getElementById(`${optionIdPrefix}-opt-${highlightedIndex}`);
    optionEl?.scrollIntoView({ block: 'nearest' });
  }, [open, isFetching, highlightedIndex, navItems.length, optionIdPrefix]);

  const focusListAfterNav = () => {
    setFilterText('');
    window.requestAnimationFrame(() => {
      listRef.current?.focus();
    });
  };

  const enterDir = (entry: BrowseEntry) => {
    setDirStack((prev) => [
      ...prev,
      {
        label: entry.name,
        path: entry.path,
        externalId: entry.external_id || entry.path,
      },
    ]);
    focusListAfterNav();
  };

  const goParent = () => {
    setDirStack((prev) => (prev.length > 1 ? prev.slice(0, prev.length - 1) : prev));
    focusListAfterNav();
  };

  const jumpToBreadcrumb = (targetIndex: number) => {
    setDirStack((prev) => prev.slice(0, targetIndex + 1));
    focusListAfterNav();
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const target = event.target as HTMLElement;
    const isInput =
      target.tagName === 'INPUT' || target.tagName === 'SELECT' || target.tagName === 'TEXTAREA';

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
        goParent();
      } else {
        enterDir(item.entry);
      }
      return;
    }
    if (event.key === 'Backspace' && !isInput && hasParent) {
      event.preventDefault();
      goParent();
    }
  };

  const activeOptionId =
    !isFetching && !isError && navItems.length > 0 && highlightedIndex < navItems.length
      ? `${optionIdPrefix}-opt-${highlightedIndex}`
      : undefined;

  const displayedCid = data?.external_id || currentExternalId;
  const displayedPath = data?.path || currentPath;

  const isAuthError =
    isError &&
    (is115 || isBaidu) &&
    ((error instanceof ApiError && error.status === 424) ||
      /授权|过期|重新扫码|token|unauthorized/i.test(getErrorMessage(error, '')));

  const handleConfirm = async () => {
    if (!selectedDriveId) return;
    await onConfirm({
      drive_account_id: selectedDriveId,
      root_external_id: data?.external_id || currentExternalId,
      root_path: data?.path || currentPath,
      scan_mode: scanMode,
      scan_interval_minutes: scanInterval,
    });
  };

  return (
    <Modal
      open={open}
      onClose={mounting ? () => undefined : onClose}
      size="lg"
      title={`添加目录至「${libraryName}」`}
      footer={
        <div className="flex w-full flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0 flex-1 truncate text-[12px] text-ink-muted">
            <span
              title={is115 ? `${displayedPath} (CID: ${displayedCid})` : displayedPath}
              className="font-mono text-ink-primary"
            >
              {displayedPath}
            </span>
            {is115 && (
              <span className="ml-1.5 font-mono text-[11px] text-ink-muted tabular-nums">
                CID {displayedCid}
              </span>
            )}
          </div>
          <div className="flex shrink-0 items-center justify-end gap-2">
            <Button variant="ghost" size="sm" onClick={onClose} disabled={mounting}>
              取消
            </Button>
            <Button
              variant="primary"
              size="sm"
              loading={mounting}
              disabled={!selectedDriveId || isError || isFetching}
              onClick={() => void handleConfirm()}
            >
              添加此目录
            </Button>
          </div>
        </div>
      }
    >
      <div className="space-y-3" onKeyDown={handleKeyDown}>
        {/* Drive selector + filter */}
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-12">
          <div className="sm:col-span-7">
            <Select
              size="sm"
              aria-label="选择网盘"
              value={selectedDriveId}
              disabled={enabledDrives.length === 0}
              onChange={(e) => {
                const nextId = e.target.value;
                const nextDrive = enabledDrives.find((d) => d.id === nextId);
                setSelectedDriveId(nextId);
                setDirStack(createRootStack(nextDrive));
                setFilterText('');
              }}
              options={
                enabledDrives.length > 0
                  ? enabledDrives.map((d) => ({
                      value: d.id,
                      label: `${d.name} · ${formatDriveProviderLabel(d.provider_type)}`,
                    }))
                  : [{ value: '', label: '暂无已启用的网盘' }]
              }
            />
          </div>
          <div className="relative sm:col-span-5">
            <Search
              className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted"
              strokeWidth={1.65}
              aria-hidden="true"
            />
            <input
              type="text"
              value={filterText}
              onChange={(e) => setFilterText(e.target.value)}
              placeholder="筛选当前目录…"
              aria-label="筛选当前目录"
              className="h-[30px] w-full rounded-md border border-border-default bg-surface-subtle pl-8 pr-2.5 text-[12.5px] text-ink-primary placeholder:text-ink-muted transition-colors hover:border-border-strong focus:border-border-strong focus-visible:outline-2 focus-visible:outline-accent focus-visible:outline-offset-0"
            />
          </div>
        </div>

        {/* Breadcrumb bar */}
        <div className="flex items-center justify-between gap-2 border-b border-border-subtle pb-2">
          <nav
            aria-label="目录路径"
            className="flex min-w-0 flex-wrap items-center gap-0.5 text-[12px]"
          >
            {dirStack.map((crumb, idx) => {
              const isLast = idx === dirStack.length - 1;
              return (
                <span
                  key={`${crumb.externalId}-${crumb.path}-${idx}`}
                  className="inline-flex min-w-0 items-center gap-0.5"
                >
                  {idx > 0 && (
                    <ChevronRight
                      className="h-3.5 w-3.5 shrink-0 text-ink-disabled"
                      strokeWidth={1.65}
                    />
                  )}
                  <button
                    type="button"
                    disabled={isLast}
                    onClick={() => jumpToBreadcrumb(idx)}
                    className={cn(
                      'max-w-[160px] truncate rounded px-1.5 py-0.5 font-mono text-[12px] transition-colors',
                      isLast
                        ? 'cursor-default font-medium text-ink-primary'
                        : 'text-ink-secondary hover:bg-surface-hover hover:text-ink-primary',
                    )}
                  >
                    {crumb.label}
                  </button>
                </span>
              );
            })}
          </nav>

          <div className="flex shrink-0 items-center gap-2">
            {is115 && (
              <span className="font-mono text-[11px] text-ink-muted tabular-nums">
                CID {displayedCid}
              </span>
            )}
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={() => void refetch()}
              title="刷新目录"
              aria-label="刷新目录"
              disabled={isFetching || !selectedDriveId}
            >
              <RefreshCw
                className={cn('h-3.5 w-3.5', isFetching && 'animate-spin')}
                strokeWidth={1.65}
              />
            </Button>
          </div>
        </div>

        {/* Directory list */}
        <div
          ref={listRef}
          tabIndex={0}
          data-autofocus
          role="listbox"
          aria-activedescendant={activeOptionId}
          aria-label="目录列表，支持方向键选择、回车进入、退格返回上级"
          className="h-[268px] overflow-y-auto rounded-lg border border-border-default bg-canvas focus-visible:outline-2 focus-visible:outline-accent"
        >
          {enabledDrives.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center gap-2 px-6 text-center text-[12.5px] text-ink-muted">
              <p>暂无已启用的网盘。</p>
              <Link
                to="/drives"
                onClick={onClose}
                className="text-accent-text hover:underline"
              >
                前往网盘添加 →
              </Link>
            </div>
          ) : isFetching ? (
            <div className="space-y-1 p-2.5">
              {Array.from({ length: 6 }).map((_, i) => (
                <div key={i} className="h-9 animate-pulse rounded-md bg-surface-hover" />
              ))}
            </div>
          ) : isError ? (
            <div className="flex h-full flex-col items-center justify-center gap-2 px-6 text-center">
              <AlertCircle className="h-5 w-5 text-status-danger-text" strokeWidth={1.65} />
              <p className="text-[13px] font-medium text-ink-primary">目录读取失败</p>
              <p className="max-w-sm text-[12px] text-ink-muted">
                {getErrorMessage(error, '暂时无法读取远端目录，请稍后重试')}
              </p>
              <div className="mt-1 flex flex-wrap items-center justify-center gap-2">
                <Button variant="secondary" size="sm" onClick={() => void refetch()}>
                  重试
                </Button>
                {isAuthError && (
                  <Link
                    to="/drives"
                    onClick={onClose}
                    className="inline-flex h-[30px] items-center rounded-md border border-border-default px-2.5 text-[12.5px] font-medium text-ink-primary transition-colors hover:bg-surface-hover"
                  >
                    前往网盘重新授权 →
                  </Link>
                )}
              </div>
            </div>
          ) : navItems.length === 0 && files.length === 0 ? (
            <div className="flex h-full items-center justify-center px-6 text-center text-[12.5px] text-ink-muted">
              {filterText ? '未匹配到相关目录或文件' : '该目录为空，仍可直接添加此路径'}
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
                      onDoubleClick={goParent}
                      className={cn(
                        'flex w-full cursor-pointer items-center gap-2.5 px-3 py-2 text-left text-[12.5px] transition-colors',
                        active
                          ? 'bg-surface-active text-ink-primary'
                          : 'text-ink-secondary hover:bg-surface-hover',
                      )}
                    >
                      <CornerLeftUp
                        className="h-4 w-4 shrink-0 text-ink-muted"
                        strokeWidth={1.65}
                      />
                      <span className="font-mono text-[12px]">..</span>
                      <span className="text-[12px] text-ink-muted">上级目录</span>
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
                    onDoubleClick={() => enterDir(entry)}
                    className={cn(
                      'group flex cursor-pointer items-center justify-between gap-3 px-3 py-2 transition-colors',
                      active ? 'bg-surface-active' : 'hover:bg-surface-hover',
                    )}
                  >
                    <div className="flex min-w-0 items-center gap-2.5">
                      <Folder
                        className={cn(
                          'h-4 w-4 shrink-0',
                          active ? 'text-accent-text' : 'text-ink-muted',
                        )}
                        strokeWidth={1.65}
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
                          enterDir(entry);
                        }}
                        className="rounded px-1.5 py-0.5 text-[12px] text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink-primary"
                      >
                        进入
                      </button>
                    </div>
                  </div>
                );
              })}

              {files.length > 0 && (
                <div role="group" aria-label="文件预览" className="divide-y divide-border-subtle">
                  {files.map((file) => (
                    <div
                      key={file.external_id || file.path}
                      className="flex items-center justify-between gap-3 px-3 py-1.5 opacity-60 select-none"
                    >
                      <div className="flex min-w-0 items-center gap-2.5">
                        <FileVideo
                          className="h-3.5 w-3.5 shrink-0 text-ink-muted"
                          strokeWidth={1.65}
                        />
                        <span className="truncate font-mono text-[12px] text-ink-secondary">
                          {file.name}
                        </span>
                      </div>
                      <span className="shrink-0 font-mono text-[11px] text-ink-muted tabular-nums">
                        {formatBytes(file.size)}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>

        {/* Compact scan strategy row */}
        <div className="grid grid-cols-1 gap-3 border-t border-border-subtle pt-3 sm:grid-cols-2">
          <div className="space-y-1.5">
            <div className="text-[12px] font-medium text-ink-secondary">扫描模式</div>
            <div className="flex items-center gap-2.5">
              <SegmentedControl<ScanMode>
                size="sm"
                ariaLabel="扫描模式"
                value={scanMode}
                onChange={setScanMode}
                options={SCAN_MODE_OPTIONS}
              />
              <span className="truncate text-[11.5px] text-ink-muted">
                {SCAN_MODE_DESCRIPTIONS[scanMode]}
              </span>
            </div>
          </div>
          <Select
            size="sm"
            label="定时自动扫描"
            value={String(scanInterval)}
            onChange={(e) => setScanInterval(Number(e.target.value) as ScanIntervalMinutes)}
            options={SCAN_INTERVAL_OPTIONS}
          />
        </div>

        <p className="text-[11.5px] text-ink-muted">
          快捷键：<span className="font-mono">↑/↓</span> 选择 · <span className="font-mono">Enter</span> 进入 · <span className="font-mono">Backspace</span> 上级 · <span className="font-mono">Esc</span> 关闭
        </p>
      </div>
    </Modal>
  );
}
