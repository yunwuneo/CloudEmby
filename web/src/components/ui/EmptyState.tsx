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
        'flex flex-col items-center justify-center rounded-xl border border-dashed border-border-default bg-surface-subtle/40 text-center',
        compact ? 'px-5 py-7' : 'px-6 py-12',
        className,
      )}
    >
      <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-xl border border-border-subtle bg-surface text-ink-muted">
        {icon}
      </div>
      <p className="text-[13.5px] font-medium text-ink-primary">{title}</p>
      {description && (
        <p className="mt-1 max-w-md text-[12.5px] text-ink-secondary leading-relaxed">
          {description}
        </p>
      )}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}
