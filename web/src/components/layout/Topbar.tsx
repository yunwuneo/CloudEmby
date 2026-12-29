import { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { ChevronDown, KeyRound, LogOut, Menu, RefreshCw, ShieldCheck } from 'lucide-react';
import { useAuth } from '../../app/providers';
import { useToast } from '../ui/Toast';
import { cn } from '../../lib/cn';
import { HealthIndicator } from './HealthIndicator';
import { ThemeToggle } from './ThemeToggle';

const ROUTE_TITLES: Record<string, string> = {
  '/': '总览仪表盘',
  '/drives': '网盘管理',
  '/libraries': '媒体库与挂载',
  '/media': '片库检视',
  '/users': '用户与设备',
  '/settings': '系统设置',
};

interface TopbarProps {
  onOpenMobileNav: () => void;
}

export function Topbar({ onOpenMobileNav }: TopbarProps) {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { user, logout } = useAuth();
  const toast = useToast();

  const [refreshing, setRefreshing] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  const title = ROUTE_TITLES[pathname] ?? 'CloudEmby 控制台';

  useEffect(() => {
    if (!menuOpen) return;
    const handleOutside = (event: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) {
        setMenuOpen(false);
      }
    };
    const handleEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setMenuOpen(false);
    };
    document.addEventListener('mousedown', handleOutside);
    document.addEventListener('keydown', handleEscape);
    return () => {
      document.removeEventListener('mousedown', handleOutside);
      document.removeEventListener('keydown', handleEscape);
    };
  }, [menuOpen]);

  const handleRefresh = async () => {
    if (refreshing) return;
    setRefreshing(true);
    try {
      await queryClient.invalidateQueries();
    } finally {
      window.setTimeout(() => setRefreshing(false), 350);
    }
  };

  const handleLogout = async () => {
    setMenuOpen(false);
    await logout();
    toast.info('已退出登录');
    navigate('/login', { replace: true });
  };

  const initial = user?.username?.charAt(0).toUpperCase() || 'A';

  return (
    <header className="sticky top-0 z-20 flex h-[56px] items-center justify-between gap-3 border-b border-border-subtle bg-canvas-header px-4 backdrop-blur-sm sm:px-6">
      <div className="flex min-w-0 items-center gap-2.5">
        <button
          type="button"
          onClick={onOpenMobileNav}
          aria-label="打开导航菜单"
          className="inline-flex h-[32px] w-[32px] shrink-0 items-center justify-center rounded-md border border-border-default bg-surface text-ink-secondary hover:bg-surface-hover hover:text-ink-primary lg:hidden"
        >
          <Menu className="h-4 w-4" strokeWidth={1.75} />
        </button>
        <span className="truncate text-[15px] font-medium tracking-[-0.01em] text-ink-secondary sm:text-[16px]">
          {title}
        </span>
      </div>

      <div className="flex shrink-0 items-center gap-1.5 sm:gap-2">
        <HealthIndicator />

        <button
          type="button"
          onClick={() => void handleRefresh()}
          title="刷新当前页数据"
          aria-label="刷新当前页数据"
          className="inline-flex h-[32px] w-[32px] shrink-0 items-center justify-center rounded-md border border-transparent text-ink-secondary hover:border-border-default hover:bg-surface-hover hover:text-ink-primary transition-colors"
        >
          <RefreshCw
            className={cn('h-4 w-4', refreshing && 'animate-spin')}
            strokeWidth={1.75}
          />
        </button>

        <ThemeToggle />

        {/* Admin profile dropdown */}
        <div className="relative" ref={menuRef}>
          <button
            type="button"
            onClick={() => setMenuOpen((prev) => !prev)}
            aria-expanded={menuOpen}
            aria-haspopup="menu"
            className="inline-flex h-[32px] items-center gap-2 rounded-md border border-border-default bg-surface pl-1.5 pr-2 text-[12.5px] font-medium text-ink-primary hover:border-border-strong hover:bg-surface-hover transition-colors"
          >
            <span className="inline-flex h-[22px] w-[22px] items-center justify-center rounded-full bg-accent-soft text-[11px] font-semibold text-accent-text">
              {initial}
            </span>
            <span className="hidden max-w-[100px] truncate sm:inline">
              {user?.username ?? 'admin'}
            </span>
            <ChevronDown className="h-3.5 w-3.5 text-ink-muted" strokeWidth={1.75} />
          </button>

          {menuOpen && (
            <div
              role="menu"
              className="animate-modal-in absolute right-0 mt-1.5 w-[200px] overflow-hidden rounded-lg border border-border-default bg-surface-elevated p-1 shadow-md"
            >
              <div className="border-b border-border-subtle px-2.5 py-2">
                <div className="truncate text-[13px] font-medium text-ink-primary">
                  {user?.username ?? 'admin'}
                </div>
                <div className="mt-0.5 inline-flex items-center gap-1 text-[11.5px] text-accent-text">
                  <ShieldCheck className="h-3.5 w-3.5" strokeWidth={1.75} />
                  管理员
                </div>
              </div>
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setMenuOpen(false);
                  navigate('/users');
                }}
                className="mt-1 flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-[12.5px] text-ink-secondary hover:bg-surface-hover hover:text-ink-primary"
              >
                <KeyRound className="h-3.5 w-3.5" strokeWidth={1.75} />
                修改密码 / 用户管理
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => void handleLogout()}
                className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-[12.5px] text-status-danger-text hover:bg-status-danger-bg"
              >
                <LogOut className="h-3.5 w-3.5" strokeWidth={1.75} />
                退出登录
              </button>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
