import type { BadgeVariant } from '../../components/ui/Badge';
import type { MatchSource } from '../../types/admin';

export interface MatchSourceMeta {
  label: string;
  variant: BadgeVariant;
}

const MATCH_SOURCE_MAP: Record<MatchSource, MatchSourceMeta> = {
  nfo: { label: 'NFO 文件', variant: 'info' },
  rule: { label: '文件名规则', variant: 'neutral' },
  filename: { label: '文件名规则', variant: 'neutral' },
  llm: { label: 'AI 识别', variant: 'accent' },
  tmdb: { label: 'TMDB 检索', variant: 'ok' },
  manual: { label: '手动指定', variant: 'warn' },
};

export function getMatchSourceMeta(
  source: MatchSource | string | null | undefined,
): MatchSourceMeta | null {
  if (!source) return null;
  if (source in MATCH_SOURCE_MAP) {
    return MATCH_SOURCE_MAP[source as MatchSource];
  }
  return { label: source, variant: 'neutral' };
}
