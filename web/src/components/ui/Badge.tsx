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
  neutral: 'bg-status-muted-bg text-status-muted-text border-status-muted-border',
  accent: 'bg-accent-soft text-accent-text border-accent-border',
  ok: 'bg-status-ok-bg text-status-ok-text border-status-ok-border',
  warn: 'bg-status-warn-bg text-status-warn-text border-status-warn-border',
  info: 'bg-status-info-bg text-status-info-text border-status-info-border',
  danger: 'bg-status-danger-bg text-status-danger-text border-status-danger-border',
  mono: 'bg-surface-subtle text-ink-secondary border-border-default font-mono uppercase tracking-[0.02em] text-[11px] leading-[14px] px-1.5 py-0.5 rounded',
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

export function Badge({ variant = 'neutral', dot = false, className, title, children }: BadgeProps) {
  return (
    <span
      title={title}
      className={cn(
        'inline-flex shrink-0 items-center gap-1.5 border font-medium whitespace-nowrap',
        variant === 'mono'
          ? ''
          : 'rounded-md px-2 py-0.5 text-[11.5px] leading-[16px]',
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
