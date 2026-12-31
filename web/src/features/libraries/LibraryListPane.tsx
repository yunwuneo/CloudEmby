import { Film, Tv } from 'lucide-react';
import type { LibraryItem, ScanTaskItem, ScrapeTaskItem } from '../../types/admin';
import { cn } from '../../lib/cn';
import { StatusDot } from '../../components/ui/StatusDot';

interface LibraryListPaneProps {
  libraries: LibraryItem[];
  selectedLibraryId: string | null;
  latestTaskByMountId: Map<string, ScanTaskItem>;
  activeScrapeTaskByLibraryId: Map<string, ScrapeTaskItem>;
  onSelect: (libraryId: string) => void;
}

export function isLibraryActive(
  library: LibraryItem,
  latestTaskByMountId: Map<string, ScanTaskItem>,
  activeScrapeTaskByLibraryId: Map<string, ScrapeTaskItem>,
): boolean {
  const scrapeTask = activeScrapeTaskByLibraryId.get(library.id);
  if (scrapeTask && (scrapeTask.status === 'pending' || scrapeTask.status === 'running')) {
    return true;
  }
  return library.mounts.some((m) => {
    const task = latestTaskByMountId.get(m.id) ?? m.latest_scan;
    return task?.status === 'pending' || task?.status === 'running';
  });
}

export function LibraryListPane({
  libraries,
  selectedLibraryId,
  latestTaskByMountId,
  activeScrapeTaskByLibraryId,
  onSelect,
}: LibraryListPaneProps) {
  return (
    <aside
      aria-label="媒体库列表"
      className="hidden h-full w-[248px] shrink-0 overflow-y-auto border-r border-border-subtle p-2 md:block"
    >
      <div className="space-y-0.5" role="listbox" aria-label="媒体库">
        {libraries.map((library) => {
          const selected = library.id === selectedLibraryId;
          const active = isLibraryActive(
            library,
            latestTaskByMountId,
            activeScrapeTaskByLibraryId,
          );
          const Icon = library.collection_type === 'movies' ? Film : Tv;

          return (
            <button
              key={library.id}
              type="button"
              role="option"
              aria-selected={selected}
              onClick={() => onSelect(library.id)}
              className={cn(
                'flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left transition-colors duration-100',
                selected
                  ? 'bg-surface-active text-ink-primary'
                  : 'text-ink-secondary hover:bg-surface-hover hover:text-ink-primary',
              )}
            >
              <Icon
                className={cn(
                  'h-4 w-4 shrink-0',
                  selected ? 'text-accent-text' : 'text-ink-muted',
                )}
                strokeWidth={1.65}
                aria-hidden="true"
              />
              <span className="min-w-0 flex-1">
                <span
                  className={cn(
                    'block truncate text-[13px] leading-[18px]',
                    selected ? 'font-medium text-ink-primary' : 'font-normal',
                  )}
                >
                  {library.name}
                </span>
                <span className="block truncate text-[11.5px] leading-[16px] text-ink-muted tabular-nums">
                  {library.item_count} 项 · {library.mounts.length} 目录
                </span>
              </span>
              {active && (
                <StatusDot
                  tone="accent"
                  pulse
                  title="正在同步或识别元数据"
                  className="shrink-0"
                />
              )}
            </button>
          );
        })}
      </div>
    </aside>
  );
}
