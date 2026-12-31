import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from 'react';
import { AlertCircle, AlertTriangle, CheckCircle2, Info, X } from 'lucide-react';
import { cn } from '../../lib/cn';

export type ToastVariant = 'success' | 'info' | 'warning' | 'error';

interface ToastRecord {
  id: number;
  variant: ToastVariant;
  title: string;
  description?: string;
}

interface ToastContextValue {
  push: (toast: Omit<ToastRecord, 'id'>) => void;
  success: (title: string, description?: string) => void;
  info: (title: string, description?: string) => void;
  warning: (title: string, description?: string) => void;
  error: (title: string, description?: string) => void;
}

const ToastContext = createContext<ToastContextValue | null>(null);

const MAX_TOASTS = 3;

function getToastKey(input: Pick<ToastRecord, 'variant' | 'title' | 'description'>): string {
  return `${input.variant}\u0000${input.title}\u0000${input.description ?? ''}`;
}

function ToastIcon({ variant }: { variant: ToastVariant }) {
  switch (variant) {
    case 'success':
      return <CheckCircle2 className="h-[15px] w-[15px] shrink-0 text-status-ok-text" strokeWidth={1.65} />;
    case 'warning':
      return <AlertTriangle className="h-[15px] w-[15px] shrink-0 text-status-warn-text" strokeWidth={1.65} />;
    case 'error':
      return <AlertCircle className="h-[15px] w-[15px] shrink-0 text-status-danger-text" strokeWidth={1.65} />;
    default:
      return <Info className="h-[15px] w-[15px] shrink-0 text-status-info-text" strokeWidth={1.65} />;
  }
}

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastRecord[]>([]);
  const nextIdRef = useRef(1);
  const timersRef = useRef<Map<number, number>>(new Map());
  const activeKeyToIdRef = useRef<Map<string, number>>(new Map());

  const clearTimer = useCallback((id: number) => {
    const timer = timersRef.current.get(id);
    if (timer !== undefined) {
      window.clearTimeout(timer);
      timersRef.current.delete(id);
    }
  }, []);

  const dismiss = useCallback(
    (id: number) => {
      clearTimer(id);
      for (const [key, mappedId] of activeKeyToIdRef.current.entries()) {
        if (mappedId === id) {
          activeKeyToIdRef.current.delete(key);
        }
      }
      setToasts((prev) => prev.filter((item) => item.id !== id));
    },
    [clearTimer],
  );

  const push = useCallback(
    (input: Omit<ToastRecord, 'id'>) => {
      const key = getToastKey(input);
      const existingId = activeKeyToIdRef.current.get(key);
      if (existingId !== undefined) {
        clearTimer(existingId);
      }

      const id = nextIdRef.current++;
      const record: ToastRecord = { id, ...input };
      activeKeyToIdRef.current.set(key, id);

      setToasts((prev) => {
        const deduped = prev.filter((item) => getToastKey(item) !== key);
        const next = [...deduped, record];
        if (next.length > MAX_TOASTS) {
          const evicted = next.slice(0, next.length - MAX_TOASTS);
          evicted.forEach((item) => {
            clearTimer(item.id);
            const evictedKey = getToastKey(item);
            if (activeKeyToIdRef.current.get(evictedKey) === item.id) {
              activeKeyToIdRef.current.delete(evictedKey);
            }
          });
          return next.slice(-MAX_TOASTS);
        }
        return next;
      });
      const ttl = input.variant === 'error' ? 6000 : 3500;
      const timer = window.setTimeout(() => dismiss(id), ttl);
      timersRef.current.set(id, timer);
    },
    [clearTimer, dismiss],
  );

  const value = useMemo<ToastContextValue>(
    () => ({
      push,
      success: (title, description) => push({ variant: 'success', title, description }),
      info: (title, description) => push({ variant: 'info', title, description }),
      warning: (title, description) => push({ variant: 'warning', title, description }),
      error: (title, description) => push({ variant: 'error', title, description }),
    }),
    [push],
  );

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div
        aria-live="polite"
        aria-label="通知"
        className="pointer-events-none fixed inset-x-4 bottom-4 z-[60] flex flex-col gap-2 sm:inset-x-auto sm:bottom-5 sm:right-5 sm:w-[340px]"
      >
        {toasts.map((item) => (
          <div
            key={item.id}
            role={item.variant === 'error' ? 'alert' : 'status'}
            className={cn(
              'animate-menu-in pointer-events-auto flex items-start gap-2.5 rounded-lg border border-border-default bg-surface-elevated px-3.5 py-2.5 shadow-float',
            )}
          >
            <div className="mt-0.5">
              <ToastIcon variant={item.variant} />
            </div>
            <div className="min-w-0 flex-1 space-y-0.5">
              <p className="text-[12.5px] font-medium leading-[18px] text-ink-primary">{item.title}</p>
              {item.description && (
                <p className="text-[12px] leading-[16px] text-ink-secondary break-words">
                  {item.description}
                </p>
              )}
            </div>
            <button
              type="button"
              onClick={() => dismiss(item.id)}
              aria-label="关闭通知"
              className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded text-ink-muted hover:bg-surface-hover hover:text-ink-primary transition-colors"
            >
              <X className="h-3.5 w-3.5" strokeWidth={1.65} />
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast(): ToastContextValue {
  const ctx = useContext(ToastContext);
  if (!ctx) {
    throw new Error('useToast must be used within ToastProvider');
  }
  return ctx;
}
