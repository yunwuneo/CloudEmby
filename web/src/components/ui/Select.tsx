import { forwardRef, useId, type SelectHTMLAttributes } from 'react';
import { ChevronDown } from 'lucide-react';
import { cn } from '../../lib/cn';

export type SelectSize = 'sm' | 'md';

export interface SelectOption {
  value: string;
  label: string;
  disabled?: boolean;
}

export interface SelectProps extends Omit<SelectHTMLAttributes<HTMLSelectElement>, 'size'> {
  label?: string;
  hint?: string;
  error?: string;
  size?: SelectSize;
  options: SelectOption[];
  containerClassName?: string;
}

export const Select = forwardRef<HTMLSelectElement, SelectProps>(function Select(
  { label, hint, error, size = 'md', options, className, containerClassName, id, ...props },
  ref,
) {
  const reactId = useId();
  const selectId = id ?? reactId;

  return (
    <div className={cn('space-y-1.5', containerClassName)}>
      {label && (
        <label htmlFor={selectId} className="block text-[12.5px] font-medium text-ink-secondary">
          {label}
        </label>
      )}
      <div className="relative">
        <select
          ref={ref}
          id={selectId}
          aria-invalid={error ? true : undefined}
          className={cn(
            'w-full appearance-none rounded-md border bg-surface-subtle text-ink-primary transition-colors duration-150',
            size === 'sm'
              ? 'h-[30px] pl-2.5 pr-7 text-[12.5px]'
              : 'h-[34px] pl-3 pr-8 text-[13px]',
            'focus:border-border-strong focus-visible:outline-2 focus-visible:outline-accent focus-visible:outline-offset-0',
            'hover:border-border-strong disabled:opacity-55',
            error ? 'border-status-danger-border' : 'border-border-default',
            className,
          )}
          {...props}
        >
          {options.map((option) => (
            <option
              key={option.value}
              value={option.value}
              disabled={option.disabled}
              className="bg-surface-elevated text-ink-primary"
            >
              {option.label}
            </option>
          ))}
        </select>
        <ChevronDown
          className={cn(
            'pointer-events-none absolute top-1/2 -translate-y-1/2 text-ink-muted',
            size === 'sm' ? 'right-2 h-3.5 w-3.5' : 'right-2.5 h-4 w-4',
          )}
          strokeWidth={1.65}
          aria-hidden="true"
        />
      </div>
      {error ? (
        <p className="text-[12px] text-status-danger-text">{error}</p>
      ) : hint ? (
        <p className="text-[12px] text-ink-muted leading-snug">{hint}</p>
      ) : null}
    </div>
  );
});
