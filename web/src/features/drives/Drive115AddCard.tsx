import { Cloud, QrCode } from 'lucide-react';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';

interface Drive115AddCardProps {
  onAdd: () => void;
}

export function Drive115AddCard({ onAdd }: Drive115AddCardProps) {
  return (
    <div className="flex flex-col justify-between rounded-xl border border-dashed border-border-default bg-surface-subtle/60 p-5 transition-colors hover:border-accent-border hover:bg-surface-hover/40">
      <div>
        <div className="flex items-start justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <span className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-accent-border bg-accent-soft text-accent-text">
              <Cloud className="h-4 w-4" strokeWidth={1.75} />
            </span>
            <div>
              <h3 className="text-[14px] font-semibold text-ink-primary">
                115 开放平台
              </h3>
              <p className="text-[11.5px] text-ink-muted">官方 OAuth 驱动</p>
            </div>
          </div>
          <Badge variant="accent">官方 PKCE OAuth</Badge>
        </div>
        <p className="mt-3.5 text-[12.5px] leading-relaxed text-ink-secondary">
          支持官方 PKCE OAuth 扫码授权与 <span className="font-mono">pick_code</span> 透传 UA 直链换取，安全合规免 Cookie。
        </p>
      </div>

      <div className="mt-5 border-t border-border-subtle pt-3">
        <Button
          variant="secondary"
          size="sm"
          icon={<QrCode className="h-3.5 w-3.5" strokeWidth={1.75} />}
          className="w-full"
          onClick={onAdd}
        >
          扫码绑定 115 开放平台
        </Button>
      </div>
    </div>
  );
}
