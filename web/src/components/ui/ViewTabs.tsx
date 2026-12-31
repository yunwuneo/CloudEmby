import type { ReactNode } from 'react';
import { cn } from '../../lib/cn';

export interface ViewTabItem<T extends string = string> {
  value: T;
  label: ReactNode;
  count?: number;
  hasError?: boolean;
  disabled?: boolean;
}

export interface ViewTabsProps<T extends string = string> {
  items: ViewTabItem<T>[];
  value: T;
  onChange: (value: T) => void;
  ariaLabel?: string;
  className?: string;
}

export function ViewTabs<T extends string = string>({
  items,
  value,
  onChange,
  ariaLabel = '视图切换',
  className,
}: ViewTabsProps<T>) {
  return (
    <div
      role="tablist"
      aria-label={ariaLabel}
      className={cn('flex h-[52px] items-center gap-5 overflow-x-auto', className)}
    >
      {items.map((item) => {
        const active = item.value === value;
        return (
          <button
            key={item.value}
            type="button"
            role="tab"
            aria-selected={active}
            disabled={item.disabled}
            onClick={() => {
              if (!item.disabled && item.value !== value) {
                onChange(item.value);
              }
            }}
            className={cn(
              'relative inline-flex h-full shrink-0 items-center text-[13px] whitespace-nowrap transition-colors duration-150 focus-visible:outline-offset-[-4px]',
              active
                ? 'font-medium text-ink-primary'
                : 'font-normal text-ink-muted hover:text-ink-secondary',
              item.disabled && 'opacity-45 pointer-events-none',
            )}
          >
            <span>{item.label}</span>
            {item.count !== undefined && (
              <span className="ml-1.5 font-mono text-[11.5px] font-normal text-ink-muted tabular-nums">
                {item.count}
              </span>
            )}
            {item.hasError && (
              <span
                aria-label="存在待处理错误"
                className="ml-1.5 inline-flex h-[5px] w-[5px] shrink-0 rounded-full bg-status-danger"
              />
            )}
            {active && (
              <span
                aria-hidden="true"
                className="absolute inset-x-0 bottom-0 h-[2px] bg-ink-primary"
              />
            )}
          </button>
        );
      })}
    </div>
  );
}
