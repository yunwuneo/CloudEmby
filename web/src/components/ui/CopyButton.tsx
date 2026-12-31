import { useEffect, useRef, useState } from 'react';
import { Check, Copy } from 'lucide-react';
import { cn } from '../../lib/cn';

export interface CopyButtonProps {
  value: string;
  label?: string;
  copiedLabel?: string;
  ariaLabel?: string;
  size?: 'xs' | 'sm' | 'md';
  variant?: 'ghost' | 'secondary';
  className?: string;
}

export async function writeClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fallback below
  }
  try {
    const textarea = document.createElement('textarea');
    textarea.value = text;
    textarea.setAttribute('readonly', '');
    textarea.style.position = 'fixed';
    textarea.style.left = '-9999px';
    document.body.appendChild(textarea);
    textarea.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(textarea);
    return ok;
  } catch {
    return false;
  }
}

export function CopyButton({
  value,
  label,
  copiedLabel = '已复制',
  ariaLabel = '复制',
  size = 'sm',
  variant = 'secondary',
  className,
}: CopyButtonProps) {
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
      }
    };
  }, []);

  const handleCopy = async () => {
    const ok = await writeClipboard(value);
    if (!ok) return;
    setCopied(true);
    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    timerRef.current = window.setTimeout(() => setCopied(false), 1600);
  };

  const sizeClass =
    size === 'xs'
      ? label
        ? 'h-[26px] px-2 text-[12px] gap-1'
        : 'h-[26px] w-[26px] p-0'
      : size === 'sm'
        ? label
          ? 'h-[30px] px-2.5 text-[12.5px] gap-1.5'
          : 'h-[28px] w-[28px] p-0'
        : label
          ? 'h-[34px] px-3 text-[13px] gap-1.5'
          : 'h-[32px] w-[32px] p-0';

  return (
    <button
      type="button"
      onClick={(e) => {
        e.stopPropagation();
        void handleCopy();
      }}
      title={copied ? copiedLabel : ariaLabel}
      aria-label={copied ? copiedLabel : ariaLabel}
      className={cn(
        'inline-flex shrink-0 items-center justify-center rounded-md font-medium whitespace-nowrap transition-colors duration-150',
        variant === 'secondary'
          ? 'border border-border-default bg-transparent hover:border-border-strong hover:bg-surface-hover'
          : 'border border-transparent hover:bg-surface-hover',
        copied
          ? 'text-status-ok-text border-status-ok-border'
          : 'text-ink-secondary hover:text-ink-primary',
        sizeClass,
        className,
      )}
    >
      {copied ? (
        <Check className="h-3.5 w-3.5 shrink-0" strokeWidth={1.65} />
      ) : (
        <Copy className="h-3.5 w-3.5 shrink-0" strokeWidth={1.65} />
      )}
      {label && <span>{copied ? copiedLabel : label}</span>}
    </button>
  );
}
