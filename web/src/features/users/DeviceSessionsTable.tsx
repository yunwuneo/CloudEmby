import { useMemo, useState } from 'react';
import { LogOut, MonitorSmartphone } from 'lucide-react';
import type { SessionItem, UserItem } from '../../types/admin';
import { formatDateTime, formatRelativeTime, truncateMiddleId } from '../../lib/format';
import { Badge, type BadgeVariant } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card, CardHeader } from '../../components/ui/Card';
import { Select } from '../../components/ui/Select';
import {
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableHeaderCell,
  TableRow,
} from '../../components/ui/Table';

interface DeviceSessionsTableProps {
  sessions: SessionItem[];
  users: UserItem[];
  revokingId: string | null;
  onRevoke: (session: SessionItem) => void;
}

function classifyClient(clientName: string | null | undefined): { label: string; variant: BadgeVariant } {
  const safeName = (clientName ?? '').trim();
  const lower = safeName.toLowerCase();
  if (lower.includes('infuse')) return { label: 'Infuse', variant: 'info' };
  if (lower.includes('rex')) return { label: 'Rex', variant: 'accent' };
  if (lower.includes('console') || lower.includes('cloudemby')) {
    return { label: 'Console', variant: 'neutral' };
  }
  return { label: safeName || 'Emby Client', variant: 'mono' };
}

export function DeviceSessionsTable({
  sessions,
  users,
  revokingId,
  onRevoke,
}: DeviceSessionsTableProps) {
  const [userFilter, setUserFilter] = useState('');

  const filtered = useMemo(() => {
    if (!userFilter) return sessions;
    return sessions.filter((s) => s.user_id === userFilter);
  }, [sessions, userFilter]);

  return (
    <Card className="overflow-hidden">
      <CardHeader
        title="已登录设备会话"
        description="实时展示通过 Emby 协议或控制台签发的持久会话令牌，支持按设备吊销。"
        actions={
          <div className="w-[160px]">
            <Select
              aria-label="按用户筛选会话"
              value={userFilter}
              onChange={(e) => setUserFilter(e.target.value)}
              options={[
                { value: '', label: '全部用户' },
                ...users.map((u) => ({ value: u.id, label: u.username })),
              ]}
            />
          </div>
        }
      />

      {filtered.length === 0 ? (
        <div className="flex flex-col items-center justify-center px-6 py-10 text-center">
          <MonitorSmartphone className="mb-2 h-6 w-6 text-ink-muted" strokeWidth={1.6} />
          <p className="text-[13px] text-ink-secondary">暂无匹配的活跃会话令牌</p>
        </div>
      ) : (
        <TableContainer>
          <Table>
            <TableHead>
              <tr>
                <TableHeaderCell>客户端 / 设备</TableHeaderCell>
                <TableHeaderCell>所属用户</TableHeaderCell>
                <TableHeaderCell>作用域</TableHeaderCell>
                <TableHeaderCell>DeviceId</TableHeaderCell>
                <TableHeaderCell>令牌标识</TableHeaderCell>
                <TableHeaderCell>最近活跃</TableHeaderCell>
                <TableHeaderCell className="text-right">操作</TableHeaderCell>
              </tr>
            </TableHead>
            <TableBody>
              {filtered.map((session) => {
                const clientMeta = classifyClient(session.client_name);
                return (
                  <TableRow key={session.id}>
                    <TableCell className="min-w-[200px] max-w-[280px]">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Badge variant={clientMeta.variant}>{clientMeta.label}</Badge>
                        {session.app_version && (
                          <Badge variant="mono">{session.app_version}</Badge>
                        )}
                        {session.is_current && <Badge variant="ok">当前会话</Badge>}
                      </div>
                      <div
                        title={session.device_name || session.client_name || undefined}
                        className="mt-0.5 truncate text-[12px] text-ink-secondary"
                      >
                        {session.device_name || session.client_name || '未知设备'}
                      </div>
                    </TableCell>
                    <TableCell className="font-medium text-ink-primary whitespace-nowrap">
                      {session.username}
                    </TableCell>
                    <TableCell className="whitespace-nowrap">
                      <Badge variant={session.token_scope === 'admin' ? 'accent' : 'mono'}>
                        {session.token_scope}
                      </Badge>
                    </TableCell>
                    <TableCell>
                      <span
                        title={session.device_id ?? undefined}
                        className="font-mono text-[12px] text-ink-muted"
                      >
                        {truncateMiddleId(session.device_id, 10, 4)}
                      </span>
                    </TableCell>
                    <TableCell className="font-mono text-[12px] text-ink-secondary whitespace-nowrap">
                      {session.token_hint}
                    </TableCell>
                    <TableCell
                      title={formatDateTime(session.last_used_at ?? session.created_at)}
                      className="font-mono text-[12px] text-ink-muted tabular-nums whitespace-nowrap"
                    >
                      {formatRelativeTime(session.last_used_at ?? session.created_at)}
                    </TableCell>
                    <TableCell className="text-right whitespace-nowrap">
                      <Button
                        variant="ghost"
                        size="sm"
                        loading={revokingId === session.id}
                        icon={<LogOut className="h-3.5 w-3.5" strokeWidth={1.75} />}
                        className="hover:bg-status-danger-bg hover:text-status-danger-text"
                        onClick={() => onRevoke(session)}
                      >
                        {session.is_current ? '退出登录' : '吊销'}
                      </Button>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </TableContainer>
      )}
    </Card>
  );
}
