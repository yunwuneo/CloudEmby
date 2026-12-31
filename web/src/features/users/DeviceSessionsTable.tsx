import { useMemo } from 'react';
import { Monitor, MonitorSmartphone, Smartphone, Tv } from 'lucide-react';
import type { SessionItem } from '../../types/admin';
import { formatDateTime, formatRelativeTime } from '../../lib/format';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { EmptyState } from '../../components/ui/EmptyState';
import { ListContainer, ListRow } from '../../components/ui/List';

interface DeviceSessionsTableProps {
  sessions: SessionItem[];
  userFilter: string;
  revokingId: string | null;
  onRevoke: (session: SessionItem) => void;
  onClearFilter?: () => void;
}

function getDeviceKind(session: SessionItem): 'tv' | 'mobile' | 'desktop' {
  const haystack = `${session.device_name ?? ''} ${session.client_name ?? ''}`.toLowerCase();
  if (
    haystack.includes('apple tv') ||
    haystack.includes('android tv') ||
    haystack.includes('fire tv') ||
    haystack.includes('shield') ||
    haystack.includes('kodi') ||
    haystack.includes('atv') ||
    haystack.includes('tvos') ||
    /\btv\b/.test(haystack) ||
    haystack.includes('电视') ||
    haystack.includes('盒子')
  ) {
    return 'tv';
  }
  if (
    haystack.includes('iphone') ||
    haystack.includes('ipad') ||
    haystack.includes('ios') ||
    haystack.includes('android') ||
    haystack.includes('phone') ||
    haystack.includes('mobile') ||
    haystack.includes('pixel') ||
    haystack.includes('手机') ||
    haystack.includes('平板')
  ) {
    return 'mobile';
  }
  return 'desktop';
}

function formatClientLabel(session: SessionItem): string {
  const safeName = (session.client_name ?? '').trim();
  const lower = safeName.toLowerCase();
  let baseName = safeName;
  if (lower.includes('console') || lower.includes('cloudemby')) {
    baseName = '控制台';
  } else if (lower.includes('infuse')) {
    baseName = 'Infuse';
  } else if (lower.includes('rex')) {
    baseName = 'Rex';
  } else if (!baseName) {
    baseName = '播放器';
  }
  if (session.app_version && baseName !== '控制台') {
    return `${baseName} ${session.app_version}`;
  }
  return baseName;
}

function formatDeviceName(raw: string | null | undefined): string | null {
  const trimmed = (raw ?? '').trim();
  if (!trimmed) return null;
  if (!trimmed.includes('Mozilla/') && !trimmed.includes('AppleWebKit/')) {
    return trimmed;
  }

  let browser = '';
  if (/Edg\//i.test(trimmed)) browser = 'Edge';
  else if (/OPR\/|Opera/i.test(trimmed)) browser = 'Opera';
  else if (/Chrome\/|CriOS\//i.test(trimmed)) browser = 'Chrome';
  else if (/Firefox\/|FxiOS\//i.test(trimmed)) browser = 'Firefox';
  else if (/Safari\//i.test(trimmed)) browser = 'Safari';

  let os = '';
  if (/iPhone|iPad|iPod|CPU OS/i.test(trimmed)) os = 'iOS';
  else if (/Android/i.test(trimmed)) os = 'Android';
  else if (/Macintosh|Mac OS X/i.test(trimmed)) os = 'macOS';
  else if (/Windows/i.test(trimmed)) os = 'Windows';
  else if (/Linux/i.test(trimmed)) os = 'Linux';

  if (browser && os) return `${browser} · ${os}`;
  return browser || os || 'Web 浏览器';
}

function DeviceIcon({ kind }: { kind: 'tv' | 'mobile' | 'desktop' }) {
  if (kind === 'tv') {
    return <Tv className="h-4 w-4" strokeWidth={1.65} />;
  }
  if (kind === 'mobile') {
    return <Smartphone className="h-4 w-4" strokeWidth={1.65} />;
  }
  return <Monitor className="h-4 w-4" strokeWidth={1.65} />;
}

export function DeviceSessionsTable({
  sessions,
  userFilter,
  revokingId,
  onRevoke,
  onClearFilter,
}: DeviceSessionsTableProps) {
  const filtered = useMemo(() => {
    if (!userFilter) return sessions;
    return sessions.filter((s) => s.user_id === userFilter);
  }, [sessions, userFilter]);

  if (filtered.length === 0) {
    return (
      <EmptyState
        icon={<MonitorSmartphone strokeWidth={1.65} />}
        title={userFilter ? '该成员暂无已登录设备' : '暂无已登录设备'}
        description={
          userFilter
            ? '可切换筛选条件查看其他成员的设备。'
            : '通过播放器或控制台登录后将在此显示。'
        }
        action={
          userFilter && onClearFilter ? (
            <Button variant="secondary" size="sm" onClick={onClearFilter}>
              查看全部成员
            </Button>
          ) : undefined
        }
      />
    );
  }

  return (
    <ListContainer>
      {filtered.map((session) => {
        const deviceKind = getDeviceKind(session);
        const clientLabel = formatClientLabel(session);
        const rawDeviceName = (session.device_name ?? '').trim();
        const deviceTitle = formatDeviceName(rawDeviceName) || clientLabel;
        const deviceTooltip = rawDeviceName || deviceTitle;
        const lastActiveIso = session.last_used_at ?? session.created_at;
        const detailTooltip = [
          `最近活跃：${formatDateTime(lastActiveIso)}`,
          `DeviceId：${session.device_id || '—'}`,
          `令牌尾号：${session.token_hint || '—'}`,
        ].join('\n');

        return (
          <ListRow key={session.id} className="min-h-[58px] gap-4 sm:gap-5">
            <div className="flex min-w-0 flex-1 items-center gap-3">
              <span
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-surface-subtle text-ink-secondary"
                aria-hidden="true"
              >
                <DeviceIcon kind={deviceKind} />
              </span>

              <div className="min-w-0 flex-1 space-y-0.5">
                <div className="flex min-w-0 items-center gap-2">
                  <span
                    title={deviceTooltip}
                    className="min-w-0 truncate text-[13.5px] leading-[19px] font-medium text-ink-primary"
                  >
                    {deviceTitle}
                  </span>
                  {session.is_current && (
                    <Badge variant="neutral" className="shrink-0">
                      当前设备
                    </Badge>
                  )}
                </div>
                <div className="flex min-w-0 items-center gap-1.5 text-[12px] leading-[16px] text-ink-muted">
                  <span className="whitespace-nowrap">{clientLabel}</span>
                  <span className="truncate sm:hidden">· {session.username}</span>
                </div>
              </div>
            </div>

            <div className="flex shrink-0 items-center gap-3 sm:gap-5">
              <span className="hidden w-[112px] shrink-0 truncate text-right text-[12.5px] text-ink-secondary sm:block">
                {session.username}
              </span>

              <span
                title={detailTooltip}
                className="shrink-0 whitespace-nowrap text-right text-[12px] text-ink-muted tabular-nums sm:min-w-[68px]"
              >
                {formatRelativeTime(lastActiveIso)}
              </span>

              <Button
                variant="ghost"
                size="sm"
                loading={revokingId === session.id}
                className="shrink-0 hover:bg-status-danger-bg hover:text-status-danger-text"
                onClick={() => onRevoke(session)}
              >
                {session.is_current ? '退出登录' : '下线'}
              </Button>
            </div>
          </ListRow>
        );
      })}
    </ListContainer>
  );
}
