import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from 'react';
import { Loader2 } from 'lucide-react';
import { cn } from '../../lib/cn';

export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger';
export type ButtonSize = 'sm' | 'md' | 'icon-sm' | 'icon';

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  loading?: boolean;
  icon?: ReactNode;
}

const variantClasses: Record<ButtonVariant, string> = {
  primary:
    'bg-btn-primary text-btn-primary-text hover:bg-btn-primary-hover border border-transparent shadow-sm',
  secondary:
    'bg-surface-elevated text-ink-primary border border-border-default hover:border-border-strong hover:bg-surface-hover',
  ghost:
    'bg-transparent text-ink-secondary border border-transparent hover:text-ink-primary hover:bg-surface-hover',
  danger:
    'bg-status-danger-bg text-status-danger-text border border-status-danger-border hover:bg-status-danger-hover hover:border-status-danger-hover hover:text-white',
};

const sizeClasses: Record<ButtonSize, string> = {
  sm: 'h-[30px] px-2.5 text-[12.5px] gap-1.5 rounded-md',
  md: 'h-[36px] px-3.5 text-[13px] gap-2 rounded-md',
  'icon-sm': 'h-[30px] w-[30px] p-0 rounded-md',
  icon: 'h-[36px] w-[36px] p-0 rounded-md',
};

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  {
    variant = 'secondary',
    size = 'md',
    loading = false,
    disabled,
    icon,
    className,
    children,
    type = 'button',
    ...props
  },
  ref,
) {
  const isDisabled = disabled || loading;

  return (
    <button
      ref={ref}
      type={type}
      disabled={isDisabled}
      className={cn(
        'inline-flex shrink-0 items-center justify-center font-medium whitespace-nowrap transition-colors duration-150 select-none disabled:opacity-50',
        variantClasses[variant],
        sizeClasses[size],
        className,
      )}
      {...props}
    >
      {loading ? (
        <Loader2 className="h-3.5 w-3.5 animate-spin shrink-0" strokeWidth={2} aria-hidden="true" />
      ) : (
        icon && <span className="inline-flex shrink-0 items-center">{icon}</span>
      )}
      {children}
    </button>
  );
});
