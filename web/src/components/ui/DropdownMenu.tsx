import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent,
  type ReactNode,
  type Ref,
} from 'react';
import { createPortal } from 'react-dom';
import { cn } from '../../lib/cn';

export type DropdownMenuSide = 'bottom' | 'top';
export type DropdownMenuAlign = 'start' | 'end';

export interface DropdownMenuHeaderEntry {
  type: 'header';
  label: ReactNode;
  description?: ReactNode;
}

export interface DropdownMenuDividerEntry {
  type: 'divider';
}

export interface DropdownMenuItemEntry {
  type?: 'item';
  id?: string;
  label: ReactNode;
  description?: ReactNode;
  icon?: ReactNode;
  danger?: boolean;
  disabled?: boolean;
  title?: string;
  onSelect: () => void;
}

export type DropdownMenuEntry =
  | DropdownMenuHeaderEntry
  | DropdownMenuDividerEntry
  | DropdownMenuItemEntry;

export interface DropdownMenuTriggerProps {
  ref: Ref<HTMLButtonElement>;
  onClick: (event: ReactMouseEvent<HTMLElement>) => void;
  onKeyDown: (event: ReactKeyboardEvent<HTMLElement>) => void;
  'aria-haspopup': 'menu';
  'aria-expanded': boolean;
  'aria-controls'?: string;
  disabled?: boolean;
}

export interface DropdownMenuProps {
  items: DropdownMenuEntry[];
  /** Simple content rendered inside an internal unstyled button trigger. */
  trigger?: ReactNode;
  /** Render prop for custom buttons (e.g., <Button>) to avoid nested <button> tags. */
  renderTrigger?: (
    triggerProps: DropdownMenuTriggerProps,
    state: { open: boolean },
  ) => ReactNode;
  triggerClassName?: string;
  triggerAriaLabel?: string;
  triggerTitle?: string;
  triggerDisabled?: boolean;
  side?: DropdownMenuSide;
  align?: DropdownMenuAlign;
  sideOffset?: number;
  menuClassName?: string;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}

function isActionableItem(entry: DropdownMenuEntry): entry is DropdownMenuItemEntry {
  return entry.type !== 'header' && entry.type !== 'divider';
}

export function DropdownMenu({
  items,
  trigger,
  renderTrigger,
  triggerClassName,
  triggerAriaLabel,
  triggerTitle,
  triggerDisabled = false,
  side = 'bottom',
  align = 'end',
  sideOffset = 6,
  menuClassName,
  open: controlledOpen,
  onOpenChange,
}: DropdownMenuProps) {
  const menuId = useId();
  const [internalOpen, setInternalOpen] = useState(false);
  const isControlled = controlledOpen !== undefined;
  const open = isControlled ? controlledOpen : internalOpen;

  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const pendingFocusRef = useRef<'first' | 'last' | null>(null);

  const [coords, setCoords] = useState<{ top: number; left: number; ready: boolean }>({
    top: -9999,
    left: -9999,
    ready: false,
  });

  const setOpen = useCallback(
    (next: boolean) => {
      if (!isControlled) setInternalOpen(next);
      onOpenChange?.(next);
    },
    [isControlled, onOpenChange],
  );

  const enabledIndices = useMemo(() => {
    const indices: number[] = [];
    items.forEach((entry, idx) => {
      if (isActionableItem(entry) && !entry.disabled) {
        indices.push(idx);
      }
    });
    return indices;
  }, [items]);

  const enabledIndicesRef = useRef(enabledIndices);
  enabledIndicesRef.current = enabledIndices;

  const closeMenu = useCallback(
    (restoreFocus: boolean) => {
      setOpen(false);
      pendingFocusRef.current = null;
      if (restoreFocus && triggerRef.current?.isConnected) {
        triggerRef.current.focus();
      }
    },
    [setOpen],
  );

  const updatePosition = useCallback(() => {
    const triggerEl = triggerRef.current;
    const menuEl = menuRef.current;
    if (!triggerEl || !menuEl) return;

    const triggerRect = triggerEl.getBoundingClientRect();
    const menuRect = menuEl.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const padding = 8;

    let resolvedSide: DropdownMenuSide = side;
    const spaceBelow = vh - triggerRect.bottom - sideOffset;
    const spaceAbove = triggerRect.top - sideOffset;

    if (side === 'bottom' && spaceBelow < menuRect.height + 12 && spaceAbove > spaceBelow) {
      resolvedSide = 'top';
    } else if (side === 'top' && spaceAbove < menuRect.height + 12 && spaceBelow > spaceAbove) {
      resolvedSide = 'bottom';
    }

    let top =
      resolvedSide === 'bottom'
        ? triggerRect.bottom + sideOffset
        : triggerRect.top - sideOffset - menuRect.height;

    if (top + menuRect.height > vh - padding) {
      top = vh - padding - menuRect.height;
    }
    if (top < padding) {
      top = padding;
    }

    let left = align === 'start' ? triggerRect.left : triggerRect.right - menuRect.width;
    if (left + menuRect.width > vw - padding) {
      left = vw - padding - menuRect.width;
    }
    if (left < padding) {
      left = padding;
    }

    setCoords({ top, left, ready: true });
  }, [align, side, sideOffset]);

  useLayoutEffect(() => {
    if (!open) {
      setCoords((prev) => (prev.ready ? { top: -9999, left: -9999, ready: false } : prev));
      return;
    }
    updatePosition();
  }, [open, items, updatePosition]);

  useEffect(() => {
    if (!open) return;

    const focusTarget = pendingFocusRef.current;
    pendingFocusRef.current = null;
    const raf = window.requestAnimationFrame(() => {
      const indices = enabledIndicesRef.current;
      if (focusTarget === 'first' && indices.length > 0) {
        itemRefs.current[indices[0]]?.focus();
      } else if (focusTarget === 'last' && indices.length > 0) {
        itemRefs.current[indices[indices.length - 1]]?.focus();
      } else {
        menuRef.current?.focus({ preventScroll: true });
      }
    });

    const handlePointerDown = (event: PointerEvent) => {
      const target = event.target as Node | null;
      if (!target) return;
      if (menuRef.current?.contains(target)) return;
      if (triggerRef.current?.contains(target)) return;
      closeMenu(false);
    };

    const handleDocumentKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        closeMenu(true);
      }
    };

    const handleScroll = (event: Event) => {
      const target = event.target as Node | null;
      if (target && menuRef.current?.contains(target)) return;
      closeMenu(false);
    };

    const handleResize = () => closeMenu(false);

    document.addEventListener('pointerdown', handlePointerDown);
    document.addEventListener('keydown', handleDocumentKeyDown, true);
    window.addEventListener('scroll', handleScroll, true);
    window.addEventListener('resize', handleResize);

    return () => {
      window.cancelAnimationFrame(raf);
      document.removeEventListener('pointerdown', handlePointerDown);
      document.removeEventListener('keydown', handleDocumentKeyDown, true);
      window.removeEventListener('scroll', handleScroll, true);
      window.removeEventListener('resize', handleResize);
    };
  }, [open, closeMenu]);

  const handleTriggerClick = (event: ReactMouseEvent<HTMLElement>) => {
    event.stopPropagation();
    if (triggerDisabled) return;
    if (open) {
      closeMenu(false);
    } else {
      pendingFocusRef.current = null;
      setOpen(true);
    }
  };

  const handleTriggerKeyDown = (event: ReactKeyboardEvent<HTMLElement>) => {
    if (triggerDisabled) return;
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      event.stopPropagation();
      pendingFocusRef.current = 'first';
      setOpen(true);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      event.stopPropagation();
      pendingFocusRef.current = 'last';
      setOpen(true);
    } else if (event.key === 'Escape' && open) {
      event.preventDefault();
      event.stopPropagation();
      closeMenu(true);
    }
  };

  const handleMenuKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      closeMenu(true);
      return;
    }

    if (event.key === 'Tab') {
      closeMenu(false);
      return;
    }

    if (enabledIndices.length === 0) return;

    const activeEl = document.activeElement;
    const currentItemIdx = itemRefs.current.findIndex((el) => el === activeEl);
    const currentPos = enabledIndices.indexOf(currentItemIdx);

    if (event.key === 'ArrowDown') {
      event.preventDefault();
      const nextPos = currentPos < 0 ? 0 : (currentPos + 1) % enabledIndices.length;
      itemRefs.current[enabledIndices[nextPos]]?.focus();
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      const prevPos =
        currentPos < 0
          ? enabledIndices.length - 1
          : (currentPos - 1 + enabledIndices.length) % enabledIndices.length;
      itemRefs.current[enabledIndices[prevPos]]?.focus();
    } else if (event.key === 'Home') {
      event.preventDefault();
      itemRefs.current[enabledIndices[0]]?.focus();
    } else if (event.key === 'End') {
      event.preventDefault();
      itemRefs.current[enabledIndices[enabledIndices.length - 1]]?.focus();
    }
  };

  const triggerProps: DropdownMenuTriggerProps = {
    ref: triggerRef,
    onClick: handleTriggerClick,
    onKeyDown: handleTriggerKeyDown,
    'aria-haspopup': 'menu',
    'aria-expanded': open,
    'aria-controls': open ? menuId : undefined,
    disabled: triggerDisabled || undefined,
  };

  return (
    <>
      {renderTrigger ? (
        renderTrigger(triggerProps, { open })
      ) : (
        <button
          ref={triggerRef}
          type="button"
          disabled={triggerDisabled}
          aria-label={triggerAriaLabel}
          title={triggerTitle}
          aria-haspopup="menu"
          aria-expanded={open}
          aria-controls={open ? menuId : undefined}
          onClick={handleTriggerClick}
          onKeyDown={handleTriggerKeyDown}
          className={cn(
            'inline-flex shrink-0 items-center justify-center rounded-md transition-colors duration-150',
            triggerClassName,
          )}
        >
          {trigger}
        </button>
      )}

      {open &&
        createPortal(
          <div
            ref={menuRef}
            id={menuId}
            role="menu"
            tabIndex={-1}
            onKeyDown={handleMenuKeyDown}
            onClick={(e) => e.stopPropagation()}
            style={{
              top: coords.top,
              left: coords.left,
              visibility: coords.ready ? 'visible' : 'hidden',
            }}
            className={cn(
              'fixed z-[70] min-w-[168px] max-w-[260px] rounded-[10px] border border-border-default bg-surface-elevated p-1 shadow-float focus:outline-none',
              coords.ready && 'animate-menu-in',
              menuClassName,
            )}
          >
            {items.map((entry, index) => {
              if (entry.type === 'divider') {
                return (
                  <div
                    key={`divider-${index}`}
                    role="separator"
                    className="my-1 h-px bg-border-subtle"
                  />
                );
              }

              if (entry.type === 'header') {
                return (
                  <div
                    key={`header-${index}`}
                    role="presentation"
                    className="px-2.5 py-1.5 select-none"
                  >
                    <div className="truncate text-[12px] font-medium text-ink-primary">
                      {entry.label}
                    </div>
                    {entry.description && (
                      <div className="mt-0.5 truncate text-[11px] text-ink-muted">
                        {entry.description}
                      </div>
                    )}
                  </div>
                );
              }

              return (
                <button
                  key={entry.id ?? `item-${index}`}
                  ref={(el) => {
                    itemRefs.current[index] = el;
                  }}
                  type="button"
                  role="menuitem"
                  aria-disabled={entry.disabled || undefined}
                  tabIndex={entry.disabled ? -1 : 0}
                  title={entry.title}
                  onClick={(e) => {
                    e.stopPropagation();
                    if (entry.disabled) return;
                    closeMenu(true);
                    entry.onSelect();
                  }}
                  className={cn(
                    'flex w-full rounded-md px-2.5 py-1.5 text-left text-[12.5px] transition-colors duration-100 focus:outline-none',
                    entry.description ? 'items-start gap-2.5' : 'items-center gap-2',
                    entry.disabled
                      ? cn(
                          'cursor-not-allowed opacity-45',
                          entry.danger ? 'text-status-danger-text' : 'text-ink-primary',
                        )
                      : entry.danger
                        ? 'text-status-danger-text hover:bg-status-danger-bg focus:bg-status-danger-bg'
                        : 'text-ink-primary hover:bg-surface-hover focus:bg-surface-hover',
                  )}
                >
                  {entry.icon && (
                    <span
                      className={cn(
                        'inline-flex h-4 w-4 shrink-0 items-center justify-center',
                        entry.description && 'mt-0.5',
                        entry.danger ? 'text-status-danger-text' : 'text-ink-muted',
                      )}
                      aria-hidden="true"
                    >
                      {entry.icon}
                    </span>
                  )}
                  <span className="min-w-0 flex-1">
                    <span className="block truncate leading-[18px]">{entry.label}</span>
                    {entry.description && (
                      <span className="block truncate text-[11px] leading-[15px] text-ink-muted">
                        {entry.description}
                      </span>
                    )}
                  </span>
                </button>
              );
            })}
          </div>,
          document.body,
        )}
    </>
  );
}
