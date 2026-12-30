import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from 'react';
import { Loader2 } from 'lucide-react';
import { cn } from '../../lib/cn';

export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger';
export type ButtonSize = 'xs' | 'sm' | 'md' | 'icon-sm' | 'icon';

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  loading?: boolean;
  icon?: ReactNode;
}

const variantClasses: Record<ButtonVariant, string> = {
  primary:
    'bg-btn-primary text-btn-primary-text hover:bg-btn-primary-hover border border-transparent disabled:bg-surface-active disabled:text-ink-disabled disabled:opacity-100',
  secondary:
    'bg-transparent text-ink-primary border border-border-default hover:bg-surface-hover hover:border-border-strong disabled:opacity-45',
  ghost:
    'bg-transparent text-ink-secondary border border-transparent hover:bg-surface-hover hover:text-ink-primary disabled:opacity-45',
  danger:
    'bg-status-danger-bg text-status-danger-text border border-status-danger-border hover:bg-status-danger-hover hover:text-white hover:border-transparent disabled:opacity-45',
};

const sizeClasses: Record<ButtonSize, string> = {
  xs: 'h-[26px] px-2 text-[12px] gap-1 rounded-md',
  sm: 'h-[30px] px-2.5 text-[12.5px] gap-1.5 rounded-md',
  md: 'h-[34px] px-3.5 text-[13px] gap-1.5 rounded-md',
  'icon-sm': 'h-[28px] w-[28px] p-0 rounded-md',
  icon: 'h-[32px] w-[32px] p-0 rounded-md',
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
        'inline-flex shrink-0 items-center justify-center font-medium whitespace-nowrap transition-colors duration-150 select-none disabled:pointer-events-none',
        variantClasses[variant],
        sizeClasses[size],
        className,
      )}
      {...props}
    >
      {loading ? (
        <Loader2 className="h-3.5 w-3.5 animate-spin shrink-0" strokeWidth={1.65} aria-hidden="true" />
      ) : (
        icon && <span className="inline-flex shrink-0 items-center">{icon}</span>
      )}
      {children}
    </button>
  );
});
