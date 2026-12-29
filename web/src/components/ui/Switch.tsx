import { useId } from 'react';
import { cn } from '../../lib/cn';

export interface SwitchProps {
  checked: boolean;
  onChange: (checked: boolean) => void;
  disabled?: boolean;
  label?: string;
  description?: string;
  title?: string;
  className?: string;
  id?: string;
}

export function Switch({
  checked,
  onChange,
  disabled = false,
  label,
  description,
  title,
  className,
  id,
}: SwitchProps) {
  const reactId = useId();
  const switchId = id ?? reactId;
  const descriptionId = description ? `${switchId}-desc` : undefined;

  const button = (
    <button
      id={switchId}
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={!label ? title : undefined}
      aria-describedby={descriptionId}
      title={title}
      disabled={disabled}
      onClick={() => {
        if (!disabled) onChange(!checked);
      }}
      className={cn(
        'relative inline-flex h-[20px] w-[36px] shrink-0 items-center rounded-full border border-transparent transition-colors duration-150',
        checked ? 'bg-accent' : 'bg-border-strong',
        disabled && 'opacity-45',
      )}
    >
      <span
        className={cn(
          'pointer-events-none inline-block h-[14px] w-[14px] rounded-full bg-white shadow-sm transition-transform duration-150',
          checked ? 'translate-x-[18px]' : 'translate-x-[2px]',
        )}
      />
    </button>
  );

  if (!label && !description) {
    return button;
  }

  return (
    <div className={cn('flex items-start justify-between gap-4', className)}>
      <div className="min-w-0 space-y-0.5">
        {label && (
          <label
            htmlFor={switchId}
            className={cn(
              'block text-[13px] font-medium text-ink-primary',
              !disabled && 'cursor-pointer',
            )}
          >
            {label}
          </label>
        )}
        {description && (
          <div id={descriptionId} className="text-[12px] text-ink-muted leading-relaxed">
            {description}
          </div>
        )}
      </div>
      <div className="pt-0.5">{button}</div>
    </div>
  );
}
