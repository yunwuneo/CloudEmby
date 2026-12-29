import { CheckCircle2, Zap } from 'lucide-react';
import { Badge } from '../../components/ui/Badge';
import { Card } from '../../components/ui/Card';
import { CopyButton } from '../../components/ui/CopyButton';

interface QuickConnectCardProps {
  serverId: string;
}

export function QuickConnectCard({ serverId }: QuickConnectCardProps) {
  const embyEndpoint =
    typeof window !== 'undefined' ? `${window.location.origin}/emby` : '/emby';

  return (
    <Card className="relative overflow-hidden border-l-2 border-l-accent p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Zap className="h-4 w-4 text-accent-text" strokeWidth={1.85} />
          <h3 className="text-[14px] font-semibold text-ink-primary">
            Rex / Infuse 快速接入
          </h3>
          <Badge variant="accent">302 直连 · 无需转码</Badge>
        </div>
        <div className="flex items-center gap-1.5">
          <Badge variant="mono">Rex</Badge>
          <Badge variant="mono">Infuse</Badge>
        </div>
      </div>

      <p className="mt-1.5 text-[12.5px] text-ink-secondary">
        服务端原样透传播放器 User-Agent 实时换取网盘直链，客户端开启「直连模式」本地硬解播放。
      </p>

      <div className="mt-4 grid grid-cols-1 gap-3 lg:grid-cols-12">
        <div className="space-y-1.5 lg:col-span-7">
          <label className="block text-[11.5px] font-medium text-ink-muted">
            Emby 服务地址
          </label>
          <div className="flex items-center gap-2">
            <input
              type="text"
              readOnly
              value={embyEndpoint}
              aria-label="Emby 服务地址"
              onFocus={(e) => e.currentTarget.select()}
              className="h-[36px] flex-1 rounded-md border border-border-default bg-surface-subtle px-3 font-mono text-[12.5px] text-ink-primary select-all focus:border-accent-border"
            />
            <CopyButton
              value={embyEndpoint}
              label="复制"
              ariaLabel="复制 Emby 服务地址"
              size="md"
            />
          </div>
        </div>

        <div className="space-y-1.5 lg:col-span-5">
          <label className="block text-[11.5px] font-medium text-ink-muted">
            ServerId（32 位 Hex）
          </label>
          <div className="flex items-center gap-2">
            <input
              type="text"
              readOnly
              value={serverId}
              aria-label="ServerId"
              onFocus={(e) => e.currentTarget.select()}
              className="h-[36px] min-w-0 flex-1 rounded-md border border-border-default bg-surface-subtle px-3 font-mono text-[12px] text-ink-secondary select-all focus:border-accent-border"
            />
            <CopyButton
              value={serverId}
              label="复制"
              ariaLabel="复制 ServerId"
              size="md"
            />
          </div>
        </div>
      </div>

      <div className="mt-3.5 flex flex-wrap items-center gap-x-5 gap-y-1.5 text-[12px] text-ink-muted">
        <span className="inline-flex items-center gap-1.5">
          <CheckCircle2 className="h-3.5 w-3.5 text-status-ok-text" strokeWidth={1.85} />
          支持 Direct Play / Direct Stream
        </span>
        <span className="inline-flex items-center gap-1.5">
          <CheckCircle2 className="h-3.5 w-3.5 text-status-ok-text" strokeWidth={1.85} />
          同时兼容 <span className="font-mono text-ink-secondary">/emby</span> 与根路径接入
        </span>
        <span className="inline-flex items-center gap-1.5">
          <CheckCircle2 className="h-3.5 w-3.5 text-status-ok-text" strokeWidth={1.85} />
          Singleflight 防并发击穿限流
        </span>
      </div>
    </Card>
  );
}
