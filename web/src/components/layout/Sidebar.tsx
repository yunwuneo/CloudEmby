import { useRef } from 'react';
import { NavLink } from 'react-router-dom';
import {
  Film,
  FolderTree,
  HardDrive,
  LayoutDashboard,
  Settings,
  Users,
  X,
} from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { cn } from '../../lib/cn';
import { apiRequest } from '../../lib/api-client';
import { useDialogA11y } from '../../lib/useDialogA11y';
import type { HealthResponse } from '../../types/admin';
import { CopyButton } from '../ui/CopyButton';
import { BrandMark } from './BrandMark';

interface NavGroup {
  label: string;
  items: {
    to: string;
    label: string;
    end?: boolean;
    icon: typeof LayoutDashboard;
  }[];
}

const NAV_GROUPS: NavGroup[] = [
  {
    label: '核心运维',
    items: [
      { to: '/', label: '总览仪表盘', end: true, icon: LayoutDashboard },
      { to: '/drives', label: '网盘管理', icon: HardDrive },
      { to: '/libraries', label: '媒体库与挂载', icon: FolderTree },
      { to: '/media', label: '片库检视', icon: Film },
    ],
  },
  {
    label: '访问与系统',
    items: [
      { to: '/users', label: '用户与设备', icon: Users },
      { to: '/settings', label: '系统设置', icon: Settings },
    ],
  },
];

interface SidebarProps {
  mobileOpen: boolean;
  onCloseMobile: () => void;
}

export function Sidebar({ mobileOpen, onCloseMobile }: SidebarProps) {
  const mobilePanelRef = useRef<HTMLElement>(null);
  const { titleId: mobileTitleId } = useDialogA11y({
    open: mobileOpen,
    onClose: onCloseMobile,
    panelRef: mobilePanelRef,
  });

  const { data: health } = useQuery({
    queryKey: ['health'],
    queryFn: () => apiRequest<HealthResponse>('/health', { auth: false }),
    refetchInterval: 30_000,
    staleTime: 15_000,
  });

  const version = health?.version ?? '0.1.0';
  const embyUrl =
    typeof window !== 'undefined' ? `${window.location.origin}/emby` : '/emby';

  const content = (
    <div className="flex h-full flex-col bg-sidebar border-r border-border-subtle">
      {/* Brand header */}
      <div className="flex h-[56px] items-center justify-between gap-2 border-b border-border-subtle px-4 shrink-0">
        <NavLink
          to="/"
          end
          onClick={onCloseMobile}
          className="flex min-w-0 items-center gap-2.5 text-ink-primary"
        >
          <BrandMark />
          <span className="truncate text-[15px] font-semibold tracking-[-0.015em]">
            CloudEmby
          </span>
          <span className="rounded border border-border-default bg-surface-subtle px-1.5 py-0.5 font-mono text-[10.5px] leading-none text-ink-muted tabular-nums">
            v{version}
          </span>
        </NavLink>
        <button
          type="button"
          onClick={onCloseMobile}
          aria-label="关闭导航菜单"
          title="关闭导航菜单"
          className="inline-flex h-7 w-7 items-center justify-center rounded-md text-ink-muted hover:bg-surface-hover hover:text-ink-primary lg:hidden"
        >
          <X className="h-4 w-4" strokeWidth={1.75} />
        </button>
      </div>

      {/* Navigation groups */}
      <nav aria-label="主导航" className="flex-1 overflow-y-auto px-3 py-4 space-y-5">
        {NAV_GROUPS.map((group) => (
          <div key={group.label} className="space-y-1">
            <div className="px-2.5 pb-1 text-[11.5px] font-medium tracking-[0.04em] text-ink-muted">
              {group.label}
            </div>
            {group.items.map((item) => {
              const Icon = item.icon;
              return (
                <NavLink
                  key={item.to}
                  to={item.to}
                  end={item.end}
                  onClick={onCloseMobile}
                  className={({ isActive }) =>
                    cn(
                      'group relative flex h-[36px] items-center gap-2.5 rounded-md px-2.5 text-[13.5px] transition-colors duration-150',
                      isActive
                        ? 'bg-accent-soft font-medium text-ink-primary'
                        : 'font-normal text-ink-secondary hover:bg-surface-hover hover:text-ink-primary',
                    )
                  }
                >
                  {({ isActive }) => (
                    <>
                      {isActive && (
                        <span
                          aria-hidden="true"
                          className="absolute left-0 top-1.5 bottom-1.5 w-[2px] rounded-full bg-accent"
                        />
                      )}
                      <Icon
                        className={cn(
                          'h-4 w-4 shrink-0 transition-colors',
                          isActive ? 'text-accent-text' : 'text-ink-muted group-hover:text-ink-secondary',
                        )}
                        strokeWidth={1.75}
                      />
                      <span className="truncate">{item.label}</span>
                    </>
                  )}
                </NavLink>
              );
            })}
          </div>
        ))}
      </nav>

      {/* Bottom Emby endpoint slot */}
      <div className="border-t border-border-subtle p-3 shrink-0">
        <div className="flex items-center justify-between gap-2 rounded-lg border border-border-default bg-surface-subtle px-3 py-2">
          <div className="min-w-0">
            <div className="text-[11px] font-medium text-ink-muted">Emby 直连入口</div>
            <div className="truncate font-mono text-[12px] text-ink-secondary">/emby</div>
          </div>
          <CopyButton
            value={embyUrl}
            ariaLabel="复制 Emby 完整服务地址"
            size="xs"
            variant="ghost"
          />
        </div>
      </div>
    </div>
  );

  return (
    <>
      {/* Desktop fixed sidebar */}
      <aside className="hidden lg:fixed lg:inset-y-0 lg:left-0 lg:z-30 lg:block lg:w-[228px]">
        {content}
      </aside>

      {/* Mobile drawer */}
      {mobileOpen && (
        <div
          className="fixed inset-0 z-40 flex lg:hidden"
          role="dialog"
          aria-modal="true"
          aria-labelledby={mobileTitleId}
        >
          <div
            className="animate-fade-in fixed inset-0 bg-overlay"
            onClick={onCloseMobile}
            aria-hidden="true"
          />
          <aside
            ref={mobilePanelRef}
            tabIndex={-1}
            className="relative z-10 h-full w-[240px] max-w-[80vw] shadow-lg focus:outline-none"
          >
            <h2 id={mobileTitleId} className="sr-only">
              导航菜单
            </h2>
            {content}
          </aside>
        </div>
      )}
    </>
  );
}
