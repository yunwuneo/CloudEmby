import { forwardRef, useId, useState, type InputHTMLAttributes, type ReactNode } from 'react';
import { Eye, EyeOff } from 'lucide-react';
import { cn } from '../../lib/cn';

export type InputSize = 'sm' | 'md';

export interface InputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'size'> {
  label?: string;
  hint?: string;
  error?: string;
  mono?: boolean;
  size?: InputSize;
  rightSlot?: ReactNode;
  containerClassName?: string;
  showPassword?: boolean;
  onShowPasswordChange?: (show: boolean) => void;
}

export const Input = forwardRef<HTMLInputElement, InputProps>(function Input(
  {
    label,
    hint,
    error,
    mono,
    size = 'md',
    rightSlot,
    className,
    containerClassName,
    id,
    type,
    showPassword: controlledShowPassword,
    onShowPasswordChange,
    ...props
  },
  ref,
) {
  const reactId = useId();
  const [internalShowPassword, setInternalShowPassword] = useState(false);
  const isPassword = type === 'password';
  const showPassword = controlledShowPassword ?? internalShowPassword;
  const resolvedType = isPassword ? (showPassword ? 'text' : 'password') : type;
  const inputId = id ?? reactId;

  return (
    <div className={cn('space-y-1.5', containerClassName)}>
      {label && (
        <label
          htmlFor={inputId}
          className="block text-[12.5px] font-medium text-ink-secondary"
        >
          {label}
          {props.required && <span className="ml-0.5 text-status-danger-text">*</span>}
        </label>
      )}
      <div className="relative flex items-center">
        <input
          ref={ref}
          id={inputId}
          type={resolvedType}
          aria-invalid={error ? true : undefined}
          className={cn(
            'w-full rounded-md border bg-surface-subtle text-ink-primary placeholder:text-ink-muted transition-colors duration-150',
            size === 'sm' ? 'h-[30px] px-2.5 text-[12.5px]' : 'h-[34px] px-3 text-[13px]',
            'focus:border-border-strong focus-visible:outline-2 focus-visible:outline-accent focus-visible:outline-offset-0',
            'disabled:opacity-55 disabled:text-ink-muted',
            error ? 'border-status-danger-border' : 'border-border-default hover:border-border-strong',
            mono && 'font-mono text-[12px] tabular-nums',
            (isPassword || rightSlot) && (size === 'sm' ? 'pr-8' : 'pr-9'),
            className,
          )}
          {...props}
        />
        {isPassword && !rightSlot && (
          <button
            type="button"
            aria-label={showPassword ? '隐藏密码' : '显示密码'}
            title={showPassword ? '隐藏密码' : '显示密码'}
            onClick={() => {
              const next = !showPassword;
              if (controlledShowPassword === undefined) {
                setInternalShowPassword(next);
              }
              onShowPasswordChange?.(next);
            }}
            className="absolute right-1.5 inline-flex h-6 w-6 items-center justify-center rounded text-ink-muted hover:text-ink-primary hover:bg-surface-hover transition-colors"
          >
            {showPassword ? (
              <EyeOff className="h-3.5 w-3.5" strokeWidth={1.65} />
            ) : (
              <Eye className="h-3.5 w-3.5" strokeWidth={1.65} />
            )}
          </button>
        )}
        {rightSlot && (
          <div className="absolute right-1.5 flex items-center">{rightSlot}</div>
        )}
      </div>
      {error ? (
        <p className="text-[12px] text-status-danger-text">{error}</p>
      ) : hint ? (
        <p className="text-[12px] text-ink-muted leading-snug">{hint}</p>
      ) : null}
    </div>
  );
});
