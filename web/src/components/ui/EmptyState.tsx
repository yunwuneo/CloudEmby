import type { ReactNode } from 'react';
import { cn } from '../../lib/cn';

export interface EmptyStateProps {
  icon: ReactNode;
  title: string;
  description?: string;
  action?: ReactNode;
  className?: string;
  compact?: boolean;
}

export function EmptyState({
  icon,
  title,
  description,
  action,
  className,
  compact = false,
}: EmptyStateProps) {
  return (
    <div
      className={cn(
        'flex flex-col items-center justify-center text-center',
        compact ? 'px-5 py-8' : 'px-6 py-16',
        className,
      )}
    >
      <div
        className="mb-3 flex h-6 w-6 items-center justify-center text-ink-disabled [&>svg]:h-6 [&>svg]:w-6"
        aria-hidden="true"
      >
        {icon}
      </div>
      <p className="text-[13.5px] font-medium text-ink-primary">{title}</p>
      {description && (
        <p className="mt-1 max-w-sm text-[12.5px] leading-[18px] text-ink-muted">
          {description}
        </p>
      )}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}
