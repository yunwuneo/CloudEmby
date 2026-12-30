import { useMemo, useRef } from 'react';
import { NavLink, useNavigate } from 'react-router-dom';
import {
  Film,
  FolderClosed,
  HardDrive,
  KeyRound,
  LayoutGrid,
  Link2,
  LogOut,
  Settings,
  Users,
  X,
} from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { useAuth } from '../../app/providers';
import { cn } from '../../lib/cn';
import { apiRequest } from '../../lib/api-client';
import { useDialogA11y } from '../../lib/useDialogA11y';
import type { HealthResponse } from '../../types/admin';
import { writeClipboard } from '../ui/CopyButton';
import { DropdownMenu, type DropdownMenuEntry } from '../ui/DropdownMenu';
import { StatusDot } from '../ui/StatusDot';
import { useToast } from '../ui/Toast';
import { BrandMark } from './BrandMark';
import { ThemeToggle } from './ThemeToggle';

interface NavItem {
  to: string;
  label: string;
  end?: boolean;
  icon: typeof LayoutGrid;
}

const PRIMARY_NAV: NavItem[] = [
  { to: '/', label: '概览', end: true, icon: LayoutGrid },
  { to: '/drives', label: '网盘', icon: HardDrive },
  { to: '/libraries', label: '媒体库', icon: FolderClosed },
  { to: '/media', label: '片库', icon: Film },
];

const SECONDARY_NAV: NavItem[] = [
  { to: '/users', label: '成员', icon: Users },
  { to: '/settings', label: '设置', icon: Settings },
];

interface SidebarProps {
  mobileOpen: boolean;
  onCloseMobile: () => void;
}

function SidebarNavItem({
  item,
  onNavigate,
}: {
  item: NavItem;
  onNavigate: () => void;
}) {
  const Icon = item.icon;
  return (
    <NavLink
      to={item.to}
      end={item.end}
      onClick={onNavigate}
      className={({ isActive }) =>
        cn(
          'group flex h-[32px] items-center gap-2.5 rounded-md px-2.5 text-[13px] transition-colors duration-120',
          isActive
            ? 'bg-surface-active font-medium text-ink-primary'
            : 'font-normal text-ink-secondary hover:bg-surface-hover hover:text-ink-primary',
        )
      }
    >
      {({ isActive }) => (
        <>
          <Icon
            className={cn(
              'h-4 w-4 shrink-0 transition-colors',
              isActive
                ? 'text-accent-text'
                : 'text-ink-muted group-hover:text-ink-secondary',
            )}
            strokeWidth={1.65}
          />
          <span className="truncate">{item.label}</span>
        </>
      )}
    </NavLink>
  );
}

export function Sidebar({ mobileOpen, onCloseMobile }: SidebarProps) {
  const navigate = useNavigate();
  const { user, logout } = useAuth();
  const toast = useToast();
  const mobilePanelRef = useRef<HTMLElement>(null);
  const { titleId: mobileTitleId } = useDialogA11y({
    open: mobileOpen,
    onClose: onCloseMobile,
    panelRef: mobilePanelRef,
  });

  const { data: health, isError, isLoading } = useQuery({
    queryKey: ['health'],
    queryFn: () => apiRequest<HealthResponse>('/health', { auth: false }),
    refetchInterval: 30_000,
    staleTime: 15_000,
  });

  const healthy = !isError && health?.status === 'ok';
  const username = user?.username ?? 'admin';
  const initial = username.charAt(0).toUpperCase() || 'A';

  const accountMenuItems = useMemo<DropdownMenuEntry[]>(
    () => [
      {
        type: 'header',
        label: username,
        description: '管理员',
      },
      { type: 'divider' },
      {
        id: 'copy-emby-url',
        label: '复制播放器地址',
        icon: <Link2 className="h-3.5 w-3.5" strokeWidth={1.65} />,
        onSelect: () => {
          const url = `${window.location.origin}/emby`;
          void writeClipboard(url).then((ok) => {
            if (ok) toast.success('已复制播放器地址');
            else toast.error('复制失败', '请手动复制播放器地址');
          });
        },
      },
      {
        id: 'change-password',
        label: '修改密码',
        icon: <KeyRound className="h-3.5 w-3.5" strokeWidth={1.65} />,
        onSelect: () => {
          onCloseMobile();
          navigate('/users');
        },
      },
      { type: 'divider' },
      {
        id: 'logout',
        label: '退出登录',
        icon: <LogOut className="h-3.5 w-3.5" strokeWidth={1.65} />,
        danger: true,
        onSelect: () => {
          onCloseMobile();
          void logout().then(() => {
            toast.info('已退出登录');
            navigate('/login', { replace: true });
          });
        },
      },
    ],
    [username, toast, navigate, logout, onCloseMobile],
  );

  const renderHealthDot = () => {
    if (isLoading) {
      return <StatusDot tone="muted" title="正在检测服务状态" />;
    }
    if (healthy) {
      return (
        <StatusDot
          tone="ok"
          title={`运行正常${health?.version ? ` · v${health.version}` : ''}`}
        />
      );
    }
    return (
      <StatusDot
        tone="danger"
        label="离线"
        title="无法连接服务端"
        labelClassName="text-[11.5px] font-medium"
      />
    );
  };

  const content = (
    <div className="flex h-full flex-col border-r border-border-subtle bg-sidebar">
      {/* Brand header */}
      <div className="flex h-[52px] shrink-0 items-center justify-between gap-2 px-4">
        <NavLink
          to="/"
          end
          onClick={onCloseMobile}
          className="flex min-w-0 items-center gap-2 text-ink-primary"
        >
          <BrandMark className="h-5 w-5" />
          <span className="truncate text-[14px] leading-[20px] font-semibold tracking-[-0.02em]">
            CloudEmby
          </span>
        </NavLink>

        <div className="flex shrink-0 items-center gap-1.5">
          {renderHealthDot()}
          <button
            type="button"
            onClick={onCloseMobile}
            aria-label="关闭导航菜单"
            title="关闭导航菜单"
            className="ml-1 inline-flex h-7 w-7 items-center justify-center rounded-md text-ink-muted hover:bg-surface-hover hover:text-ink-primary md:hidden"
          >
            <X className="h-4 w-4" strokeWidth={1.65} />
          </button>
        </div>
      </div>

      {/* Navigation list (zero group labels, single 1px divider) */}
      <nav aria-label="主导航" className="min-h-0 flex-1 overflow-y-auto px-2.5 py-2">
        <div className="space-y-0.5">
          {PRIMARY_NAV.map((item) => (
            <SidebarNavItem key={item.to} item={item} onNavigate={onCloseMobile} />
          ))}
        </div>

        <div className="mx-2 my-2.5 h-px bg-border-subtle" role="separator" />

        <div className="space-y-0.5">
          {SECONDARY_NAV.map((item) => (
            <SidebarNavItem key={item.to} item={item} onNavigate={onCloseMobile} />
          ))}
        </div>
      </nav>

      {/* Bottom account & theme bar */}
      <div className="flex h-[52px] shrink-0 items-center justify-between gap-1 border-t border-border-subtle px-3">
        <DropdownMenu
          items={accountMenuItems}
          side="top"
          align="start"
          triggerAriaLabel="账号菜单"
          triggerClassName="flex min-w-0 flex-1 h-8 items-center justify-start gap-2 rounded-md px-1.5 hover:bg-surface-hover"
          trigger={
            <>
              <span className="inline-flex h-[22px] w-[22px] shrink-0 items-center justify-center rounded-full bg-surface-active text-[11px] font-medium text-ink-primary">
                {initial}
              </span>
              <span className="truncate text-[12.5px] font-medium text-ink-secondary">
                {username}
              </span>
            </>
          }
        />
        <ThemeToggle />
      </div>
    </div>
  );

  return (
    <>
      {/* Desktop fixed sidebar */}
      <aside className="hidden h-full w-[212px] shrink-0 md:flex md:flex-col">
        {content}
      </aside>

      {/* Mobile slide-over drawer */}
      {mobileOpen && (
        <div
          className="fixed inset-0 z-40 flex md:hidden"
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
            className="animate-drawer-in-left relative z-10 h-full w-[236px] max-w-[82vw] shadow-panel focus:outline-none"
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
