import { cn } from '../../lib/cn';

export type StatusDotTone = 'ok' | 'warn' | 'danger' | 'info' | 'accent' | 'muted';

export interface StatusDotProps {
  tone?: StatusDotTone;
  pulse?: boolean;
  label?: string;
  title?: string;
  className?: string;
  labelClassName?: string;
}

const toneDotClasses: Record<StatusDotTone, string> = {
  ok: 'bg-status-ok',
  warn: 'bg-status-warn',
  danger: 'bg-status-danger',
  info: 'bg-status-info',
  accent: 'bg-accent',
  muted: 'bg-status-muted',
};

const toneTextClasses: Record<StatusDotTone, string> = {
  ok: 'text-ink-secondary',
  warn: 'text-status-warn-text',
  danger: 'text-status-danger-text',
  info: 'text-status-info-text',
  accent: 'text-accent-text',
  muted: 'text-ink-muted',
};

export function StatusDot({
  tone = 'muted',
  pulse = false,
  label,
  title,
  className,
  labelClassName,
}: StatusDotProps) {
  const dot = (
    <span className="relative inline-flex h-1.5 w-1.5 shrink-0 items-center justify-center">
      {pulse && (
        <span
          aria-hidden="true"
          className={cn(
            'absolute inline-flex h-full w-full animate-ping rounded-full opacity-60',
            toneDotClasses[tone],
          )}
        />
      )}
      <span
        aria-hidden="true"
        className={cn('relative inline-flex h-1.5 w-1.5 rounded-full', toneDotClasses[tone])}
      />
    </span>
  );

  if (!label) {
    return (
      <span title={title} className={cn('inline-flex shrink-0 items-center', className)}>
        {dot}
      </span>
    );
  }

  return (
    <span
      title={title}
      className={cn('inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap', className)}
    >
      {dot}
      <span className={cn('text-[12.5px] leading-[18px]', toneTextClasses[tone], labelClassName)}>
        {label}
      </span>
    </span>
  );
}
