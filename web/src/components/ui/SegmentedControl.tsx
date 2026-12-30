import type { ReactNode } from 'react';
import { cn } from '../../lib/cn';

export interface SegmentedOption<T extends string> {
  value: T;
  label: ReactNode;
  ariaLabel?: string;
}

export interface SegmentedControlProps<T extends string> {
  options: SegmentedOption<T>[];
  value: T;
  onChange: (value: T) => void;
  size?: 'sm' | 'md';
  className?: string;
  ariaLabel?: string;
}

export function SegmentedControl<T extends string>({
  options,
  value,
  onChange,
  size = 'md',
  className,
  ariaLabel,
}: SegmentedControlProps<T>) {
  return (
    <div
      role="tablist"
      aria-label={ariaLabel}
      className={cn(
        'inline-flex items-center rounded-md border border-border-subtle bg-surface-subtle p-0.5',
        className,
      )}
    >
      {options.map((opt) => {
        const active = opt.value === value;
        return (
          <button
            key={opt.value}
            type="button"
            role="tab"
            aria-selected={active}
            aria-label={opt.ariaLabel}
            onClick={() => onChange(opt.value)}
            className={cn(
              'inline-flex items-center justify-center rounded-[5px] border font-medium whitespace-nowrap transition-colors duration-150',
              size === 'sm' ? 'h-[24px] px-2.5 text-[12px]' : 'h-[28px] px-3 text-[12.5px]',
              active
                ? 'border-border-segment-active bg-segment-active text-ink-primary'
                : 'border-transparent text-ink-muted hover:text-ink-primary',
            )}
          >
            {opt.label}
          </button>
        );
      })}
    </div>
  );
}
