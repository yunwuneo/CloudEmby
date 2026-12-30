import { createContext, useContext, type ReactNode } from 'react';
import { Menu } from 'lucide-react';
import { cn } from '../../lib/cn';

export interface WorkbenchContextValue {
  openMobileNav: () => void;
}

export const WorkbenchContext = createContext<WorkbenchContextValue>({
  openMobileNav: () => undefined,
});

export function WorkbenchProvider({
  value,
  children,
}: {
  value: WorkbenchContextValue;
  children: ReactNode;
}) {
  return <WorkbenchContext.Provider value={value}>{children}</WorkbenchContext.Provider>;
}

export function useWorkbench(): WorkbenchContextValue {
  return useContext(WorkbenchContext);
}

export interface ViewHeaderProps {
  title: ReactNode;
  count?: number;
  tabs?: ReactNode;
  actions?: ReactNode;
  className?: string;
}

export function ViewHeader({ title, count, tabs, actions, className }: ViewHeaderProps) {
  const { openMobileNav } = useWorkbench();

  return (
    <header
      className={cn(
        'flex h-[52px] shrink-0 items-center justify-between gap-3 border-b border-border-subtle bg-canvas px-4 md:px-6',
        className,
      )}
    >
      <div className="flex h-full min-w-0 flex-1 items-center">
        <button
          type="button"
          onClick={openMobileNav}
          aria-label="打开导航菜单"
          title="打开导航菜单"
          className="mr-2.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-ink-secondary hover:bg-surface-hover hover:text-ink-primary transition-colors md:hidden"
        >
          <Menu className="h-4 w-4" strokeWidth={1.65} />
        </button>

        <h1 className="shrink-0 truncate text-[15px] leading-[20px] font-semibold tracking-[-0.015em] text-ink-primary">
          {title}
        </h1>

        {count !== undefined && (
          <span className="ml-2 shrink-0 font-mono text-[12px] text-ink-muted tabular-nums">
            {count}
          </span>
        )}

        {tabs && (
          <>
            <span className="ml-4 h-4 w-px shrink-0 bg-border-default" aria-hidden="true" />
            <div className="ml-4 flex h-full min-w-0 items-center">
              {tabs}
            </div>
          </>
        )}
      </div>

      {actions && (
        <div className="flex shrink-0 items-center gap-2">{actions}</div>
      )}
    </header>
  );
}
