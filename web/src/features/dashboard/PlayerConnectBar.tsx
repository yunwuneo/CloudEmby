import { Tv } from 'lucide-react';
import { CopyButton } from '../../components/ui/CopyButton';

interface PlayerConnectBarProps {
  serverId: string;
}

export function PlayerConnectBar({ serverId }: PlayerConnectBarProps) {
  const embyEndpoint =
    typeof window !== 'undefined' ? `${window.location.origin}/emby` : '/emby';

  return (
    <section
      aria-label="播放器连接信息"
      className="flex flex-col gap-2.5 rounded-lg bg-surface-subtle/70 px-4 py-2.5 sm:flex-row sm:items-center sm:justify-between sm:gap-3"
    >
      <div className="flex min-w-0 items-center gap-2.5 sm:flex-1">
        <Tv className="h-4 w-4 shrink-0 text-ink-muted" strokeWidth={1.65} aria-hidden="true" />
        <span className="shrink-0 whitespace-nowrap text-[12.5px] font-medium text-ink-secondary">
          播放器地址
        </span>
        <span
          title={embyEndpoint}
          className="min-w-0 truncate font-mono text-[13px] text-ink-primary select-all tabular-nums"
        >
          {embyEndpoint}
        </span>
      </div>

      <div className="flex shrink-0 items-center gap-1.5">
        <CopyButton
          value={embyEndpoint}
          label="复制地址"
          ariaLabel="复制播放器地址"
          variant="secondary"
          size="sm"
        />
        <CopyButton
          value={serverId}
          label="服务器 ID"
          ariaLabel="复制服务器 ID"
          variant="ghost"
          size="sm"
        />
      </div>
    </section>
  );
}
