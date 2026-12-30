import { Layers, Search, X } from 'lucide-react';
import type { LibraryItem, MediaSortField, ScrapeStatusFilter } from '../../types/admin';
import { cn } from '../../lib/cn';
import { Select } from '../../components/ui/Select';
import { SegmentedControl } from '../../components/ui/SegmentedControl';

interface MediaFiltersProps {
  libraries: LibraryItem[];
  libraryId: string;
  itemType: '' | 'Movie' | 'Series';
  scrapeStatus: ScrapeStatusFilter;
  searchInput: string;
  multiSourceOnly: boolean;
  sort: MediaSortField;
  onLibraryChange: (value: string) => void;
  onItemTypeChange: (value: '' | 'Movie' | 'Series') => void;
  onScrapeStatusChange: (value: ScrapeStatusFilter) => void;
  onSearchChange: (value: string) => void;
  onMultiSourceChange: (value: boolean) => void;
  onSortChange: (value: MediaSortField) => void;
}

export function MediaFilters({
  libraries,
  libraryId,
  itemType,
  scrapeStatus,
  searchInput,
  multiSourceOnly,
  sort,
  onLibraryChange,
  onItemTypeChange,
  onScrapeStatusChange,
  onSearchChange,
  onMultiSourceChange,
  onSortChange,
}: MediaFiltersProps) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      {/* Search box */}
      <div className="relative w-full sm:w-[232px]">
        <Search
          className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-muted"
          strokeWidth={1.75}
        />
        <input
          type="text"
          value={searchInput}
          onChange={(e) => onSearchChange(e.target.value)}
          placeholder="搜索片名、年份或 ItemId..."
          aria-label="搜索片名、年份或 ItemId"
          className="h-[36px] w-full rounded-md border border-border-default bg-surface pl-8 pr-8 text-[13px] text-ink-primary placeholder:text-ink-muted focus:border-accent-border"
        />
        {searchInput && (
          <button
            type="button"
            onClick={() => onSearchChange('')}
            aria-label="清空搜索"
            className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-ink-muted hover:bg-surface-hover hover:text-ink-primary"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        )}
      </div>

      {/* Library filter */}
      <div className="w-[155px]">
        <Select
          aria-label="按媒体库筛选"
          value={libraryId}
          onChange={(e) => onLibraryChange(e.target.value)}
          options={[
            { value: '', label: '全部媒体库' },
            ...libraries.map((lib) => ({ value: lib.id, label: lib.name })),
          ]}
        />
      </div>

      {/* Type segmented filter */}
      <SegmentedControl<'' | 'Movie' | 'Series'>
        ariaLabel="按类型筛选"
        value={itemType}
        onChange={onItemTypeChange}
        options={[
          { value: '', label: '全部' },
          { value: 'Movie', label: '电影' },
          { value: 'Series', label: '剧集' },
        ]}
      />

      {/* Scrape status filter */}
      <div className="w-[138px]">
        <Select
          aria-label="按刮削状态筛选"
          value={scrapeStatus}
          onChange={(e) => onScrapeStatusChange(e.target.value as ScrapeStatusFilter)}
          options={[
            { value: '', label: '全部刮削状态' },
            { value: 'scraped', label: '已刮削' },
            { value: 'unscraped', label: '未刮削' },
            { value: 'failed', label: '刮削失败' },
            { value: 'locked', label: '已锁定' },
          ]}
        />
      </div>

      {/* Multi-source chip toggle */}
      <button
        type="button"
        aria-pressed={multiSourceOnly}
        onClick={() => onMultiSourceChange(!multiSourceOnly)}
        className={cn(
          'inline-flex h-[36px] items-center gap-1.5 rounded-md border px-3 text-[12.5px] font-medium whitespace-nowrap transition-colors',
          multiSourceOnly
            ? 'border-accent-border bg-accent-soft text-accent-text'
            : 'border-border-default bg-surface text-ink-secondary hover:border-border-strong hover:text-ink-primary',
        )}
      >
        <Layers className="h-3.5 w-3.5" strokeWidth={1.75} />
        仅多源聚合
      </button>

      {/* Sort dropdown */}
      <div className="w-[132px] sm:ml-auto">
        <Select
          aria-label="排序方式"
          value={sort}
          onChange={(e) => onSortChange(e.target.value as MediaSortField)}
          options={[
            { value: 'date_added', label: '最近入库' },
            { value: 'title', label: '片名 A–Z' },
            { value: 'year', label: '发行年份' },
          ]}
        />
      </div>
    </div>
  );
}
