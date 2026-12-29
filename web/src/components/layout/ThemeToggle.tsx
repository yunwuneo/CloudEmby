import { Moon, Sun } from 'lucide-react';
import { useTheme } from '../../app/providers';
import { cn } from '../../lib/cn';

export function ThemeToggle({ className }: { className?: string }) {
  const { theme, toggleTheme } = useTheme();
  const isDark = theme === 'dark';
  const label = isDark ? '切换为浅色主题' : '切换为深色主题';

  return (
    <button
      type="button"
      onClick={toggleTheme}
      title={label}
      aria-label={label}
      className={cn(
        'inline-flex h-[32px] w-[32px] shrink-0 items-center justify-center rounded-md border border-transparent text-ink-secondary hover:border-border-default hover:bg-surface-hover hover:text-ink-primary transition-colors',
        className,
      )}
    >
      {isDark ? (
        <Sun className="h-4 w-4" strokeWidth={1.75} />
      ) : (
        <Moon className="h-4 w-4" strokeWidth={1.75} />
      )}
    </button>
  );
}
