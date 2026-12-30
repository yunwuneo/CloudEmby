import {
  FolderPlus,
  MoreHorizontal,
  Pencil,
  RefreshCw,
  Sparkles,
  Trash2,
} from 'lucide-react';
import type {
  LibraryItem,
  MountItem,
  ScanMode,
  ScanTaskItem,
  ScrapeTaskItem,
} from '../../types/admin';
import { cn } from '../../lib/cn';
import { Button } from '../../components/ui/Button';
import { DropdownMenu, type DropdownMenuEntry } from '../../components/ui/DropdownMenu';
import { EmptyState } from '../../components/ui/EmptyState';
import { ListContainer } from '../../components/ui/List';
import { MountRow } from './MountRow';

interface LibraryDetailPaneProps {
  library: LibraryItem;
  latestTaskByMountId: Map<string, ScanTaskItem>;
  activeScrapeTask: ScrapeTaskItem | null;
  triggeringMountIds: Set<string>;
  scanningLibraryIds: Set<string>;
  scrapingLibraryIds: Set<string>;
  onAddMount: () => void;
  onScanLibrary: (scanMode?: ScanMode) => void;
  onScrapeLibrary: (force?: boolean) => void;
  onEditLibrary: () => void;
  onDeleteLibrary: () => void;
  onScanMount: (mount: MountItem, scanMode?: ScanMode) => void;
  onEditMountSettings: (mount: MountItem) => void;
  onUnbindMount: (mount: MountItem) => void;
}

export function LibraryDetailPane({
  library,
  latestTaskByMountId,
  activeScrapeTask,
  triggeringMountIds,
  scanningLibraryIds,
  scrapingLibraryIds,
  onAddMount,
  onScanLibrary,
  onScrapeLibrary,
  onEditLibrary,
  onDeleteLibrary,
  onScanMount,
  onEditMountSettings,
  onUnbindMount,
}: LibraryDetailPaneProps) {
  const typeLabel = library.collection_type === 'movies' ? '电影' : '剧集';
  const anyMountRunning = library.mounts.some((m) => {
    const task = latestTaskByMountId.get(m.id) ?? m.latest_scan;
    return task?.status === 'pending' || task?.status === 'running';
  });
  const libraryBusy = scanningLibraryIds.has(library.id) || anyMountRunning;
  const isScrapeActive =
    activeScrapeTask?.status === 'pending' || activeScrapeTask?.status === 'running';
  const libraryScraping = scrapingLibraryIds.has(library.id) || isScrapeActive;

  const scrapePct =
    activeScrapeTask && activeScrapeTask.total_items > 0
      ? Math.min(
          100,
          Math.round((activeScrapeTask.processed_items / activeScrapeTask.total_items) * 100),
        )
      : 0;

  const menuItems: DropdownMenuEntry[] = [
    {
      id: 'full-scan',
      label: '全量扫描此库',
      icon: <RefreshCw className="h-3.5 w-3.5" strokeWidth={1.65} />,
      disabled: library.mounts.length === 0 || libraryBusy,
      onSelect: () => onScanLibrary('full'),
    },
    {
      id: 'scrape',
      label: '识别元数据',
      icon: <Sparkles className="h-3.5 w-3.5" strokeWidth={1.65} />,
      disabled: library.item_count === 0 || libraryScraping,
      onSelect: () => onScrapeLibrary(false),
    },
    {
      id: 'force-scrape',
      label: '强制重新识别',
      icon: <Sparkles className="h-3.5 w-3.5" strokeWidth={1.65} />,
      disabled: library.item_count === 0 || libraryScraping,
      onSelect: () => onScrapeLibrary(true),
    },
    { type: 'divider' },
    {
      id: 'edit',
      label: '编辑媒体库',
      icon: <Pencil className="h-3.5 w-3.5" strokeWidth={1.65} />,
      onSelect: onEditLibrary,
    },
    {
      id: 'delete',
      label: '删除媒体库',
      icon: <Trash2 className="h-3.5 w-3.5" strokeWidth={1.65} />,
      danger: true,
      onSelect: onDeleteLibrary,
    },
  ];

  return (
    <section className="flex min-w-0 flex-1 flex-col overflow-hidden">
      {/* Fixed 56px library sub-header (expands gracefully on mobile for stacked meta) */}
      <div className="flex min-h-[56px] shrink-0 items-center justify-between gap-3 border-b border-border-subtle px-4 py-2 sm:h-[56px] sm:py-0 md:px-6">
        <div className="flex min-w-0 flex-col sm:flex-row sm:items-baseline sm:gap-2">
          <h2 className="truncate text-[14px] leading-[20px] font-semibold text-ink-primary">
            {library.name}
          </h2>
          <span className="truncate text-[11.5px] leading-[16px] text-ink-muted tabular-nums sm:text-[12px]">
            {typeLabel} · {library.item_count} 项 · {library.file_count} 个视频
          </span>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          <Button
            variant="secondary"
            size="sm"
            icon={<FolderPlus className="h-3.5 w-3.5" strokeWidth={1.65} />}
            onClick={onAddMount}
          >
            添加目录
          </Button>
          <Button
            variant="ghost"
            size="sm"
            disabled={library.mounts.length === 0 || libraryBusy}
            icon={
              <RefreshCw
                className={cn('h-3.5 w-3.5', libraryBusy && 'animate-spin')}
                strokeWidth={1.65}
              />
            }
            onClick={() => onScanLibrary()}
          >
            扫描
          </Button>
          <DropdownMenu
            align="end"
            items={menuItems}
            renderTrigger={(triggerProps) => (
              <Button
                {...triggerProps}
                variant="ghost"
                size="icon-sm"
                title="更多操作"
                aria-label={`${library.name} 更多操作`}
              >
                <MoreHorizontal className="h-4 w-4" strokeWidth={1.65} />
              </Button>
            )}
          />
        </div>
      </div>

      {/* Optional 36px inline metadata recognition progress bar */}
      {activeScrapeTask && isScrapeActive && (
        <div
          aria-live="polite"
          title={`成功 ${activeScrapeTask.succeeded_items} · 跳过锁定 ${activeScrapeTask.skipped_locked_items} · 失败 ${activeScrapeTask.failed_items}`}
          className="flex h-[36px] shrink-0 flex-col justify-center gap-1.5 border-b border-border-subtle bg-surface-subtle/60 px-4 md:px-6"
        >
          <div className="flex items-center justify-between gap-2 text-[12px] text-ink-secondary tabular-nums">
            <span className="truncate">
              {activeScrapeTask.total_items > 0
                ? `正在识别元数据 · ${activeScrapeTask.processed_items}/${activeScrapeTask.total_items} · ${scrapePct}%`
                : '正在识别元数据 · 准备中…'}
            </span>
            {activeScrapeTask.failed_items > 0 && (
              <span className="shrink-0 text-[11.5px] text-status-danger-text">
                失败 {activeScrapeTask.failed_items}
              </span>
            )}
          </div>
          <div className="relative h-[2px] w-full overflow-hidden rounded-full bg-border-subtle">
            {activeScrapeTask.total_items > 0 ? (
              <div
                className="h-full rounded-full bg-accent transition-[width] duration-300"
                style={{ width: `${scrapePct}%` }}
              />
            ) : (
              <div className="animate-indeterminate absolute inset-y-0 w-1/3 rounded-full bg-accent" />
            )}
          </div>
        </div>
      )}

      {/* Independently scrollable mounts list */}
      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3 md:px-6">
        {library.mounts.length === 0 ? (
          <EmptyState
            icon={<FolderPlus className="h-6 w-6" strokeWidth={1.65} />}
            title="暂未添加目录"
            description="选择一个网盘目录添加到此媒体库后即可开始扫描。"
            action={
              <Button
                variant="secondary"
                size="sm"
                icon={<FolderPlus className="h-3.5 w-3.5" strokeWidth={1.65} />}
                onClick={onAddMount}
              >
                添加目录
              </Button>
            }
          />
        ) : (
          <ListContainer>
            {library.mounts.map((mount) => (
              <MountRow
                key={mount.id}
                mount={mount}
                activeTask={latestTaskByMountId.get(mount.id) ?? null}
                triggering={triggeringMountIds.has(mount.id)}
                onScan={(scanMode) => onScanMount(mount, scanMode)}
                onEditSettings={() => onEditMountSettings(mount)}
                onUnbind={() => onUnbindMount(mount)}
              />
            ))}
          </ListContainer>
        )}
      </div>
    </section>
  );
}
