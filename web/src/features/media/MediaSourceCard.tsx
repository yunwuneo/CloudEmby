import { Subtitles } from 'lucide-react';
import type { MediaFileItem } from '../../types/admin';
import { formatBytes, formatResolutionBadge, ticksToDuration } from '../../lib/format';
import { Badge } from '../../components/ui/Badge';
import { CopyButton } from '../../components/ui/CopyButton';

export function MediaSourceCard({ file }: { file: MediaFileItem }) {
  const specs = [
    formatResolutionBadge(file.resolution),
    file.video_codec?.toUpperCase(),
    file.hdr_type?.toUpperCase(),
    file.audio_codec?.toUpperCase(),
    file.container?.toUpperCase(),
  ].filter(Boolean) as string[];

  return (
    <div className="rounded-lg border border-border-default bg-surface-subtle p-3.5 space-y-2.5">
      {/* Top row: drive badge + name + filename + availability */}
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge
              variant={
                file.drive_type === 'openlist' || file.drive_type === 'baidu_netdisk'
                  ? 'info'
                  : file.drive_type === '115_open'
                    ? 'accent'
                    : 'mono'
              }
            >
              {file.drive_type === 'openlist'
                ? 'OpenList'
                : file.drive_type === 'baidu_netdisk'
                  ? 'BAIDU'
                  : file.drive_type === 'mock'
                    ? 'Mock'
                    : '115'}
            </Badge>
            <span className="text-[12px] text-ink-secondary">{file.drive_name}</span>
          </div>
          <p className="break-all font-mono text-[12px] font-medium text-ink-primary leading-snug">
            {file.file_name}
          </p>
        </div>
        <Badge variant={file.is_available ? 'ok' : 'danger'} dot>
          {file.is_available ? '可用' : '已离线'}
        </Badge>
      </div>

      {/* Spec tags */}
      <div className="flex flex-wrap items-center gap-1.5">
        {specs.map((spec) => (
          <Badge key={spec} variant="mono">
            {spec}
          </Badge>
        ))}
        <Badge variant="mono">{formatBytes(file.file_size)}</Badge>
        {file.runtime_ticks !== null && file.runtime_ticks > 0 && (
          <Badge variant="mono" title={`RunTimeTicks: ${file.runtime_ticks}`}>
            {ticksToDuration(file.runtime_ticks)}
          </Badge>
        )}
        <Badge variant="accent">DirectPlay</Badge>
      </div>

      {/* Path & Source ID */}
      <div className="space-y-1 border-t border-border-subtle pt-2 text-[11.5px]">
        <div className="flex items-center justify-between gap-2">
          <span
            title={file.file_path}
            className="min-w-0 truncate font-mono text-ink-muted"
          >
            {file.file_path}
          </span>
          <CopyButton value={file.file_path} size="xs" variant="ghost" ariaLabel="复制远端路径" />
        </div>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 font-mono text-[11px] text-ink-muted">
          <span>
            MediaSourceId: <span className="text-ink-secondary">{file.id}</span>
          </span>
          {file.scrape_status && (
            <span>
              状态: <span className="text-ink-secondary">{file.scrape_status}</span>
            </span>
          )}
        </div>
      </div>

      {/* Inline subtitles if present */}
      {file.subtitles.length > 0 && (
        <div className="border-t border-border-subtle pt-2 space-y-1.5">
          <div className="flex items-center gap-1.5 text-[11.5px] font-medium text-ink-secondary">
            <Subtitles className="h-3.5 w-3.5 text-ink-muted" strokeWidth={1.75} />
            同目录外挂字幕 ({file.subtitles.length})
            <span className="font-normal text-ink-muted">· 服务端磁盘代理缓存</span>
          </div>
          <div className="space-y-1">
            {file.subtitles.map((sub) => (
              <div
                key={sub.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border-subtle bg-surface px-2.5 py-1.5"
              >
                <span className="min-w-0 truncate font-mono text-[11.5px] text-ink-primary">
                  {sub.file_name}
                </span>
                <div className="flex shrink-0 items-center gap-1">
                  <Badge variant="mono">{sub.codec.toUpperCase()}</Badge>
                  {sub.language && <Badge variant="neutral">{sub.language}</Badge>}
                  {sub.is_default && <Badge variant="accent">默认</Badge>}
                  {sub.is_forced && <Badge variant="warn">强制</Badge>}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
