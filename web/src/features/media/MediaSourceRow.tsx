import { CornerDownRight, Subtitles } from 'lucide-react';
import type { MediaFileItem } from '../../types/admin';
import { formatBytes, formatResolutionBadge, ticksToDuration } from '../../lib/format';
import { CopyButton } from '../../components/ui/CopyButton';
import { StatusDot } from '../../components/ui/StatusDot';

const SUBTITLE_LANG_MAP: Record<string, string> = {
  chi: '中文',
  zho: '中文',
  zh: '中文',
  eng: '英文',
  en: '英文',
  jpn: '日文',
  ja: '日文',
  kor: '韩文',
  ko: '韩文',
  fre: '法文',
  fra: '法文',
  fr: '法文',
  ger: '德文',
  deu: '德文',
  de: '德文',
};

function formatSubtitleLanguage(lang: string | null | undefined): string | null {
  if (!lang) return null;
  const trimmed = lang.trim();
  if (!trimmed) return null;
  return SUBTITLE_LANG_MAP[trimmed.toLowerCase()] ?? trimmed;
}

export function MediaSourceRow({ file }: { file: MediaFileItem }) {
  const metaParts = [
    file.drive_name,
    formatResolutionBadge(file.resolution),
    file.video_codec?.toUpperCase(),
    file.hdr_type?.toUpperCase(),
    file.audio_codec?.toUpperCase(),
    file.container?.toUpperCase(),
    formatBytes(file.file_size),
    file.runtime_ticks !== null && file.runtime_ticks > 0
      ? ticksToDuration(file.runtime_ticks)
      : '',
  ].filter(Boolean) as string[];

  return (
    <div className="space-y-1.5 py-3">
      {/* File name & availability */}
      <div className="flex items-start justify-between gap-2">
        <p className="min-w-0 flex-1 break-all font-mono text-[12.5px] leading-[18px] font-medium text-ink-primary">
          {file.file_name}
        </p>
        {!file.is_available && (
          <StatusDot
            tone="danger"
            label="已离线"
            className="mt-0.5 shrink-0"
            labelClassName="text-[11.5px]"
          />
        )}
      </div>

      {/* Drive + video specs */}
      <p className="text-[12px] leading-[17px] text-ink-muted tabular-nums">
        {metaParts.join(' · ')}
      </p>

      {/* Path + copy */}
      <div className="flex items-center justify-between gap-2">
        <span
          title={file.file_path}
          className="min-w-0 flex-1 truncate font-mono text-[11.5px] text-ink-muted"
        >
          {file.file_path}
        </span>
        <CopyButton value={file.file_path} size="xs" variant="ghost" ariaLabel="复制文件路径" />
      </div>

      {/* External subtitles */}
      {file.subtitles.length > 0 && (
        <div className="space-y-1 pt-0.5">
          {file.subtitles.map((sub) => {
            const subMeta = [
              sub.codec.toUpperCase(),
              formatSubtitleLanguage(sub.language),
              sub.is_default ? '默认' : null,
              sub.is_forced ? '强制' : null,
            ].filter(Boolean) as string[];

            return (
              <div
                key={sub.id}
                className="flex min-w-0 items-center justify-between gap-2 pl-1 text-[11.5px] leading-[16px]"
              >
                <div className="flex min-w-0 flex-1 items-center gap-1.5 text-ink-secondary">
                  <CornerDownRight
                    className="h-3 w-3 shrink-0 text-ink-disabled"
                    strokeWidth={1.65}
                    aria-hidden="true"
                  />
                  <Subtitles
                    className="h-3.5 w-3.5 shrink-0 text-ink-muted"
                    strokeWidth={1.65}
                    aria-hidden="true"
                  />
                  <span className="truncate font-mono" title={sub.file_name}>
                    {sub.file_name}
                  </span>
                </div>
                <span className="shrink-0 text-[11px] text-ink-muted whitespace-nowrap">
                  {subMeta.join(' · ')}
                </span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
