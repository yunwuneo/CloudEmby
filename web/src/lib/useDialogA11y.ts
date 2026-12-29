import { useEffect, useId, useRef, type RefObject } from 'react';

const FOCUSABLE_SELECTOR =
  'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

const dialogStack: symbol[] = [];
let scrollLockCount = 0;
let savedBodyOverflow = '';

function getVisibleFocusables(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
    (el) => el.offsetParent !== null && !el.hasAttribute('aria-hidden'),
  );
}

export interface UseDialogA11yOptions {
  open: boolean;
  onClose: () => void;
  panelRef: RefObject<HTMLElement | null>;
}

export function useDialogA11y({ open, onClose, panelRef }: UseDialogA11yOptions) {
  const titleId = useId();
  const previousActiveRef = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!open) return;

    const token = Symbol('dialog');
    dialogStack.push(token);

    previousActiveRef.current = document.activeElement as HTMLElement | null;

    if (scrollLockCount === 0) {
      savedBodyOverflow = document.body.style.overflow;
      document.body.style.overflow = 'hidden';
    }
    scrollLockCount += 1;

    const timer = window.setTimeout(() => {
      const panel = panelRef.current;
      if (!panel) return;
      const autoFocusEl = panel.querySelector<HTMLElement>('[data-autofocus]');
      const firstFocusable = getVisibleFocusables(panel)[0];
      (autoFocusEl ?? firstFocusable ?? panel).focus();
    }, 10);

    const handleKeyDown = (event: KeyboardEvent) => {
      // Only the topmost open dialog handles Escape and Tab trap
      if (dialogStack[dialogStack.length - 1] !== token) return;

      if (event.key === 'Escape') {
        event.stopPropagation();
        onCloseRef.current();
        return;
      }

      if (event.key === 'Tab' && panelRef.current) {
        const panel = panelRef.current;
        const focusables = getVisibleFocusables(panel);
        if (focusables.length === 0) {
          event.preventDefault();
          panel.focus();
          return;
        }
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const active = document.activeElement as HTMLElement | null;
        const inside = Boolean(active && panel.contains(active));

        if (!inside) {
          event.preventDefault();
          (event.shiftKey ? last : first).focus();
          return;
        }

        if (event.shiftKey && active === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && active === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };

    document.addEventListener('keydown', handleKeyDown);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener('keydown', handleKeyDown);

      const idx = dialogStack.lastIndexOf(token);
      if (idx !== -1) dialogStack.splice(idx, 1);

      scrollLockCount = Math.max(0, scrollLockCount - 1);
      if (scrollLockCount === 0) {
        document.body.style.overflow = savedBodyOverflow;
      }

      const prev = previousActiveRef.current;
      if (prev && prev.isConnected) {
        prev.focus?.();
      }
    };
  }, [open, panelRef]);

  return { titleId };
}
