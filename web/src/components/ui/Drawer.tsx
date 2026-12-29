import { useRef, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import { cn } from '../../lib/cn';
import { useDialogA11y } from '../../lib/useDialogA11y';

export interface DrawerProps {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  subtitle?: ReactNode;
  width?: 'form' | 'detail';
  footer?: ReactNode;
  children: ReactNode;
  className?: string;
}

const widthClasses = {
  form: 'max-w-[480px]',
  detail: 'max-w-[600px]',
};

export function Drawer({
  open,
  onClose,
  title,
  subtitle,
  width = 'form',
  footer,
  children,
  className,
}: DrawerProps) {
  const panelRef = useRef<HTMLDivElement>(null);
  const { titleId } = useDialogA11y({ open, onClose, panelRef });

  if (!open) return null;

  return createPortal(
    <div
      className="fixed inset-0 z-50 flex justify-end"
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
    >
      <div
        className="animate-fade-in fixed inset-0 bg-overlay"
        onClick={onClose}
        aria-hidden="true"
      />
      <aside
        ref={panelRef}
        tabIndex={-1}
        className={cn(
          'animate-drawer-in relative z-10 flex h-full w-full flex-col border-l border-border-default bg-surface-elevated shadow-lg focus:outline-none',
          widthClasses[width],
          className,
        )}
      >
        <div className="flex items-start justify-between gap-4 border-b border-border-subtle px-5 py-4 shrink-0">
          <div className="min-w-0 space-y-0.5">
            <h2 id={titleId} className="text-[15px] font-semibold text-ink-primary">{title}</h2>
            {subtitle && (
              <p className="text-[12.5px] text-ink-secondary">{subtitle}</p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭抽屉"
            title="关闭抽屉"
            className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-ink-muted hover:bg-surface-hover hover:text-ink-primary transition-colors"
          >
            <X className="h-4 w-4" strokeWidth={1.75} />
          </button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">{children}</div>

        {footer && (
          <div className="border-t border-border-subtle bg-surface-subtle/70 px-5 py-3.5 shrink-0">
            {footer}
          </div>
        )}
      </aside>
    </div>,
    document.body,
  );
}
