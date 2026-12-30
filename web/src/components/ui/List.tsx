import type { HTMLAttributes, KeyboardEvent, ReactNode } from 'react';
import { cn } from '../../lib/cn';

export interface ListContainerProps extends HTMLAttributes<HTMLDivElement> {
  children: ReactNode;
}

/** Flat, borderless, shadowless list container separated by 1px subtle dividers. */
export function ListContainer({ className, children, ...props }: ListContainerProps) {
  return (
    <div
      role="list"
      className={cn('divide-y divide-border-subtle', className)}
      {...props}
    >
      {children}
    </div>
  );
}

export interface ListRowProps extends Omit<HTMLAttributes<HTMLDivElement>, 'onClick'> {
  interactive?: boolean;
  selected?: boolean;
  onClick?: () => void;
  children: ReactNode;
}

/** Flat list row (min-h-[52px]) supporting interactive drawer triggers via pointer and keyboard. */
export function ListRow({
  interactive,
  selected = false,
  onClick,
  onKeyDown,
  className,
  children,
  ...props
}: ListRowProps) {
  const isInteractive = interactive ?? Boolean(onClick);

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    onKeyDown?.(event);
    if (event.defaultPrevented || !isInteractive || !onClick) return;
    if (event.target !== event.currentTarget) return;
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      onClick();
    }
  };

  return (
    <div
      role="listitem"
      tabIndex={isInteractive ? 0 : undefined}
      onClick={onClick}
      onKeyDown={handleKeyDown}
      data-selected={selected ? 'true' : undefined}
      className={cn(
        'flex min-h-[52px] items-center justify-between gap-3 px-2 -mx-2 rounded-lg transition-colors duration-100',
        isInteractive && 'cursor-pointer hover:bg-surface-hover focus-visible:outline-offset-[-2px]',
        selected && 'bg-surface-active',
        className,
      )}
      {...props}
    >
      {children}
    </div>
  );
}
