import type { ReactNode } from 'react';
import { cn } from '../../lib/cn';

export type BadgeVariant = 'neutral' | 'accent' | 'ok' | 'warn' | 'info' | 'danger' | 'mono';

export interface BadgeProps {
  variant?: BadgeVariant;
  dot?: boolean;
  className?: string;
  title?: string;
  children: ReactNode;
}

const badgeClasses: Record<BadgeVariant, string> = {
  neutral: 'bg-status-muted-bg text-ink-secondary border-transparent',
  accent: 'bg-accent-soft text-accent-text border-transparent',
  ok: 'bg-status-ok-bg text-status-ok-text border-transparent',
  warn: 'bg-status-warn-bg text-status-warn-text border-transparent',
  info: 'bg-status-info-bg text-status-info-text border-transparent',
  danger: 'bg-status-danger-bg text-status-danger-text border-transparent',
  mono: 'bg-status-muted-bg text-ink-secondary border-transparent font-mono uppercase tracking-[0.02em]',
};

const dotClasses: Record<BadgeVariant, string> = {
  neutral: 'bg-status-muted',
  accent: 'bg-accent',
  ok: 'bg-status-ok',
  warn: 'bg-status-warn',
  info: 'bg-status-info',
  danger: 'bg-status-danger',
  mono: 'bg-ink-muted',
};

export function Badge({
  variant = 'neutral',
  dot = false,
  className,
  title,
  children,
}: BadgeProps) {
  return (
    <span
      title={title}
      className={cn(
        'inline-flex shrink-0 items-center gap-1 rounded border px-1.5 py-0.5 text-[11px] leading-[14px] font-medium whitespace-nowrap tabular-nums',
        badgeClasses[variant],
        className,
      )}
    >
      {dot && (
        <span
          className={cn('h-1.5 w-1.5 rounded-full shrink-0', dotClasses[variant])}
          aria-hidden="true"
        />
      )}
      {children}
    </span>
  );
}
