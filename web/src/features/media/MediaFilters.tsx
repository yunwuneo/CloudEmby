import { useState } from 'react';
import { Layers, RotateCcw, Search, SlidersHorizontal, X } from 'lucide-react';
import type { LibraryItem, MediaSortField, ScrapeStatusFilter } from '../../types/admin';
import { cn } from '../../lib/cn';
import { Button } from '../../components/ui/Button';
import { SegmentedControl } from '../../components/ui/SegmentedControl';
import { Select } from '../../components/ui/Select';

interface MediaFiltersProps {
  libraries: LibraryItem[];
  libraryId: string;
  itemType: '' | 'Movie' | 'Series';
  scrapeStatus: ScrapeStatusFilter;
  searchInput: string;
  multiSourceOnly: boolean;
  sort: MediaSortField;
  hasActiveFilters: boolean;
  onLibraryChange: (value: string) => void;
  onItemTypeChange: (value: '' | 'Movie' | 'Series') => void;
  onScrapeStatusChange: (value: ScrapeStatusFilter) => void;
  onSearchChange: (value: string) => void;
  onMultiSourceChange: (value: boolean) => void;
  onSortChange: (value: MediaSortField) => void;
  onReset: () => void;
}

export function MediaFilters({
  libraries,
  libraryId,
  itemType,
  scrapeStatus,
  searchInput,
  multiSourceOnly,
  sort,
  hasActiveFilters,
  onLibraryChange,
  onItemTypeChange,
  onScrapeStatusChange,
  onSearchChange,
  onMultiSourceChange,
  onSortChange,
  onReset,
}: MediaFiltersProps) {
  const [mobileExpanded, setMobileExpanded] = useState(false);

  const activeFilterCount =
    (libraryId ? 1 : 0) +
    (itemType ? 1 : 0) +
    (scrapeStatus ? 1 : 0) +
    (multiSourceOnly ? 1 : 0);

  return (
    <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border-subtle bg-canvas px-4 py-2 md:px-6">
      {/* Search box (+ mobile filter toggle on the same row) */}
      <div className="flex w-full items-center gap-2 md:w-auto">
        <div className="relative min-w-0 flex-1 md:w-[208px] md:flex-none">
          <Search
            className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted"
            strokeWidth={1.65}
            aria-hidden="true"
          />
          <input
            type="text"
            value={searchInput}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="搜索片名或年份…"
            aria-label="搜索片名或年份"
            className="h-[30px] w-full rounded-md border border-border-default bg-surface-subtle pl-8 pr-7 text-[12.5px] text-ink-primary placeholder:text-ink-muted transition-colors hover:border-border-strong focus:border-border-strong focus-visible:outline-2 focus-visible:outline-accent focus-visible:outline-offset-0"
          />
          {searchInput && (
            <button
              type="button"
              onClick={() => onSearchChange('')}
              aria-label="清空搜索"
              className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-ink-muted hover:bg-surface-hover hover:text-ink-primary"
            >
              <X className="h-3.5 w-3.5" strokeWidth={1.65} />
            </button>
          )}
        </div>

        <button
          type="button"
          aria-expanded={mobileExpanded}
          onClick={() => setMobileExpanded((prev) => !prev)}
          className={cn(
            'inline-flex h-[30px] shrink-0 items-center gap-1.5 rounded-md border px-2.5 text-[12.5px] whitespace-nowrap transition-colors md:hidden',
            mobileExpanded || activeFilterCount > 0
              ? 'border-border-strong bg-surface-active font-medium text-ink-primary'
              : 'border-border-default bg-transparent text-ink-secondary hover:border-border-strong hover:text-ink-primary',
          )}
        >
          <SlidersHorizontal className="h-3.5 w-3.5" strokeWidth={1.65} aria-hidden="true" />
          <span>筛选</span>
          {activeFilterCount > 0 && (
            <span className="inline-flex h-4 min-w-[16px] items-center justify-center rounded-full bg-accent-soft px-1 font-mono text-[10.5px] font-medium text-accent-text tabular-nums">
              {activeFilterCount}
            </span>
          )}
        </button>
      </div>

      {/* Collapsible filter controls on mobile; inline on md+ */}
      <div
        className={cn(
          'w-full flex-wrap items-center gap-2 md:contents',
          mobileExpanded ? 'flex' : 'hidden',
        )}
      >
        {/* Library filter */}
        <div className="w-[136px]">
          <Select
            size="sm"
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
          size="sm"
          ariaLabel="按类型筛选"
          value={itemType}
          onChange={onItemTypeChange}
          options={[
            { value: '', label: '全部' },
            { value: 'Movie', label: '电影' },
            { value: 'Series', label: '剧集' },
          ]}
        />

        {/* Status filter */}
        <div className="w-[112px]">
          <Select
            size="sm"
            aria-label="按识别状态筛选"
            value={scrapeStatus}
            onChange={(e) => onScrapeStatusChange(e.target.value as ScrapeStatusFilter)}
            options={[
              { value: '', label: '全部状态' },
              { value: 'scraped', label: '已识别' },
              { value: 'unscraped', label: '未识别' },
              { value: 'failed', label: '识别失败' },
              { value: 'locked', label: '已锁定' },
            ]}
          />
        </div>

        {/* Multi-version toggle */}
        <button
          type="button"
          aria-pressed={multiSourceOnly}
          onClick={() => onMultiSourceChange(!multiSourceOnly)}
          className={cn(
            'inline-flex h-[30px] items-center gap-1.5 rounded-md border px-2.5 text-[12.5px] whitespace-nowrap transition-colors',
            multiSourceOnly
              ? 'border-border-strong bg-surface-active font-medium text-ink-primary'
              : 'border-border-default bg-transparent text-ink-secondary hover:border-border-strong hover:text-ink-primary',
          )}
        >
          <Layers
            className={cn('h-3.5 w-3.5', multiSourceOnly ? 'text-accent-text' : 'text-ink-muted')}
            strokeWidth={1.65}
            aria-hidden="true"
          />
          多版本
        </button>

        {hasActiveFilters && (
          <Button
            variant="ghost"
            size="xs"
            icon={<RotateCcw className="h-3 w-3" strokeWidth={1.65} />}
            onClick={onReset}
          >
            重置
          </Button>
        )}

        {/* Sort dropdown */}
        <div className="w-[116px] md:ml-auto">
          <Select
            size="sm"
            aria-label="排序方式"
            value={sort}
            onChange={(e) => onSortChange(e.target.value as MediaSortField)}
            options={[
              { value: 'date_added', label: '最近添加' },
              { value: 'title', label: '片名 A–Z' },
              { value: 'year', label: '年份' },
              { value: 'source_count', label: '版本数' },
            ]}
          />
        </div>
      </div>
    </div>
  );
}
