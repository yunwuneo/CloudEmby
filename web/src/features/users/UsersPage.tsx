import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { KeyRound, Plus, ShieldCheck, Trash2 } from 'lucide-react';
import { apiRequest, getErrorMessage } from '../../lib/api-client';
import { formatDateTime } from '../../lib/format';
import type {
  SessionItem,
  SessionListResponse,
  UserCreateRequest,
  UserItem,
  UserListResponse,
  UserResetPasswordRequest,
} from '../../types/admin';
import { useAuth } from '../../app/providers';
import { PageHeader } from '../../components/layout/PageHeader';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card, CardHeader } from '../../components/ui/Card';
import { ConfirmDialog } from '../../components/ui/ConfirmDialog';
import { QueryErrorState } from '../../components/ui/QueryErrorState';
import { Skeleton } from '../../components/ui/Skeleton';
import { Switch } from '../../components/ui/Switch';
import {
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableHeaderCell,
  TableRow,
} from '../../components/ui/Table';
import { useToast } from '../../components/ui/Toast';
import { UserFormModal } from './UserFormModal';
import { ResetPasswordModal } from './ResetPasswordModal';
import { DeviceSessionsTable } from './DeviceSessionsTable';

export function UsersPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { user: currentUser, clearLocalSession, logout } = useAuth();
  const toast = useToast();

  const [createOpen, setCreateOpen] = useState(false);
  const [resetTarget, setResetTarget] = useState<UserItem | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<UserItem | null>(null);
  const [revokeTarget, setRevokeTarget] = useState<SessionItem | null>(null);
  const [togglingUserId, setTogglingUserId] = useState<string | null>(null);
  const [loggingOutCurrent, setLoggingOutCurrent] = useState(false);

  const usersQuery = useQuery({
    queryKey: ['users'],
    queryFn: () => apiRequest<UserListResponse>('/api/admin/users'),
  });

  const sessionsQuery = useQuery({
    queryKey: ['sessions'],
    queryFn: () => apiRequest<SessionListResponse>('/api/admin/sessions'),
  });

  const users = usersQuery.data?.items ?? [];
  const sessions = sessionsQuery.data?.items ?? [];
  const activeAdminCount = users.filter((u) => u.is_admin && u.is_active).length;

  const invalidateAll = () => {
    void queryClient.invalidateQueries({ queryKey: ['users'] });
    void queryClient.invalidateQueries({ queryKey: ['sessions'] });
    void queryClient.invalidateQueries({ queryKey: ['dashboard'] });
  };

  const createMutation = useMutation({
    mutationFn: async (payload: UserCreateRequest & { is_active: boolean }) => {
      const created = await apiRequest<UserItem>('/api/admin/users', {
        method: 'POST',
        body: {
          username: payload.username,
          password: payload.password,
          is_admin: payload.is_admin,
        },
      });
      if (!payload.is_active) {
        return apiRequest<UserItem>(`/api/admin/users/${created.id}`, {
          method: 'PATCH',
          body: { is_active: false },
        });
      }
      return created;
    },
    onSuccess: (created) => {
      setCreateOpen(false);
      invalidateAll();
      toast.success('用户创建成功', created.username);
    },
    onError: (err) => {
      void queryClient.invalidateQueries({ queryKey: ['users'] });
      toast.error('创建用户失败', getErrorMessage(err));
    },
  });

  const toggleActiveMutation = useMutation({
    mutationFn: async ({ id, is_active }: { id: string; is_active: boolean }) => {
      setTogglingUserId(id);
      return apiRequest<UserItem>(`/api/admin/users/${id}`, {
        method: 'PATCH',
        body: { is_active },
      });
    },
    onSuccess: (updated) => {
      invalidateAll();
      toast.success(updated.is_active ? `已启用「${updated.username}」` : `已禁用「${updated.username}」`);
    },
    onError: (err) => {
      toast.error('更新账号状态失败', getErrorMessage(err));
    },
    onSettled: () => setTogglingUserId(null),
  });

  const resetPasswordMutation = useMutation({
    mutationFn: ({ userId, payload }: { userId: string; payload: UserResetPasswordRequest }) =>
      apiRequest(`/api/admin/users/${userId}/reset-password`, {
        method: 'POST',
        body: payload,
      }),
    onSuccess: (_res, vars) => {
      const targetName = resetTarget?.username ?? '';
      const resetSelfWithRevoke = vars.userId === currentUser?.id && vars.payload.revoke_tokens;
      setResetTarget(null);
      if (resetSelfWithRevoke) {
        clearLocalSession();
        toast.success('密码已重置，请重新登录');
        navigate('/login', { replace: true });
        return;
      }
      invalidateAll();
      toast.success('密码已重置', targetName);
    },
    onError: (err) => {
      toast.error('重置密码失败', getErrorMessage(err));
    },
  });

  const deleteUserMutation = useMutation({
    mutationFn: (id: string) =>
      apiRequest(`/api/admin/users/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      const name = deleteTarget?.username ?? '';
      setDeleteTarget(null);
      invalidateAll();
      toast.success('用户已删除', name);
    },
    onError: (err) => {
      toast.error('删除用户失败', getErrorMessage(err));
    },
  });

  const revokeMutation = useMutation({
    mutationFn: (tokenId: string) =>
      apiRequest(`/api/admin/sessions/${tokenId}`, { method: 'DELETE' }),
    onSuccess: () => {
      const hint = revokeTarget?.token_hint ?? '';
      setRevokeTarget(null);
      invalidateAll();
      toast.success('会话令牌已吊销', hint);
    },
    onError: (err) => {
      toast.error('吊销会话失败', getErrorMessage(err));
    },
  });

  const handleConfirmRevoke = async () => {
    if (!revokeTarget) return;
    if (revokeTarget.is_current) {
      setLoggingOutCurrent(true);
      try {
        await logout();
        setRevokeTarget(null);
        toast.info('已退出当前登录');
        navigate('/login', { replace: true });
      } finally {
        setLoggingOutCurrent(false);
      }
      return;
    }
    revokeMutation.mutate(revokeTarget.id);
  };

  return (
    <div className="space-y-5">
      <PageHeader
        title="用户与设备"
        description="管理 Emby 登录账号与客户端持久会话令牌，保障多端安全访问。"
        actions={
          <Button
            variant="primary"
            icon={<Plus className="h-4 w-4" strokeWidth={2} />}
            onClick={() => setCreateOpen(true)}
          >
            创建用户
          </Button>
        }
      />

      {/* Section 1: Users */}
      {usersQuery.isLoading ? (
        <Skeleton className="h-[220px] rounded-xl" />
      ) : usersQuery.isError ? (
        <QueryErrorState
          error={usersQuery.error}
          onRetry={() => void usersQuery.refetch()}
          title="加载用户列表失败"
        />
      ) : (
        <Card className="overflow-hidden">
          <CardHeader
            title="用户管理"
            description="账号同时用于 Rex / Infuse 登录；仅管理员可访问本控制台。"
          />
          <TableContainer>
            <Table>
              <TableHead>
                <tr>
                  <TableHeaderCell>用户名</TableHeaderCell>
                  <TableHeaderCell>账号状态</TableHeaderCell>
                  <TableHeaderCell className="text-right">活跃设备</TableHeaderCell>
                  <TableHeaderCell className="text-right">创建时间</TableHeaderCell>
                  <TableHeaderCell className="text-right">操作</TableHeaderCell>
                </tr>
              </TableHead>
              <TableBody>
                {users.map((user) => {
                  const isSelf = user.id === currentUser?.id;
                  const isSoleActiveAdmin =
                    user.is_admin && user.is_active && activeAdminCount <= 1;
                  const protectReason = isSelf
                    ? '不能禁用或删除当前登录的管理员账号'
                    : isSoleActiveAdmin
                      ? '系统至少需要保留一个启用的管理员账号'
                      : undefined;
                  const isProtected = Boolean(protectReason);

                  return (
                    <TableRow key={user.id}>
                      <TableCell className="min-w-[200px]">
                        <div className="flex items-center gap-2.5">
                          <span className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-border-default bg-surface-subtle text-[12px] font-semibold text-ink-secondary">
                            {user.username.charAt(0).toUpperCase()}
                          </span>
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-medium text-ink-primary">{user.username}</span>
                            {user.is_admin ? (
                              <Badge variant="accent">
                                <ShieldCheck className="h-3 w-3" strokeWidth={2} />
                                管理员
                              </Badge>
                            ) : (
                              <Badge variant="neutral">普通用户</Badge>
                            )}
                            {isSelf && <Badge variant="mono">当前</Badge>}
                          </div>
                        </div>
                      </TableCell>

                      <TableCell>
                        <div className="flex items-center gap-2.5" title={protectReason}>
                          <Switch
                            checked={user.is_active}
                            disabled={isProtected || togglingUserId === user.id}
                            title={protectReason ?? (user.is_active ? '禁用账号' : '启用账号')}
                            onChange={(checked) =>
                              toggleActiveMutation.mutate({ id: user.id, is_active: checked })
                            }
                          />
                          <span className="text-[12.5px] text-ink-secondary">
                            {user.is_active ? '启用' : '已禁用'}
                          </span>
                        </div>
                      </TableCell>

                      <TableCell className="text-right font-mono text-[12px] text-ink-secondary tabular-nums whitespace-nowrap">
                        {user.session_count} 台设备
                      </TableCell>

                      <TableCell className="text-right font-mono text-[12px] text-ink-muted tabular-nums whitespace-nowrap">
                        {formatDateTime(user.created_at, false)}
                      </TableCell>

                      <TableCell className="text-right whitespace-nowrap">
                        <div className="inline-flex items-center gap-1">
                          <Button
                            variant="secondary"
                            size="sm"
                            icon={<KeyRound className="h-3.5 w-3.5" strokeWidth={1.75} />}
                            onClick={() => setResetTarget(user)}
                          >
                            重置密码
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon-sm"
                            disabled={isProtected}
                            title={protectReason ?? '删除用户'}
                            aria-label={`删除用户 ${user.username}`}
                            className="hover:bg-status-danger-bg hover:text-status-danger-text"
                            onClick={() => setDeleteTarget(user)}
                          >
                            <Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} />
                          </Button>
                        </div>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </TableContainer>
        </Card>
      )}

      {/* Section 2: Active Sessions */}
      {sessionsQuery.isLoading ? (
        <Skeleton className="h-[220px] rounded-xl" />
      ) : sessionsQuery.isError ? (
        <QueryErrorState
          error={sessionsQuery.error}
          onRetry={() => void sessionsQuery.refetch()}
          title="加载设备会话失败"
        />
      ) : (
        <DeviceSessionsTable
          sessions={sessions}
          users={users}
          revokingId={
            revokeMutation.isPending || loggingOutCurrent ? revokeTarget?.id ?? null : null
          }
          onRevoke={(session) => setRevokeTarget(session)}
        />
      )}

      <UserFormModal
        open={createOpen}
        saving={createMutation.isPending}
        onClose={() => setCreateOpen(false)}
        onSubmit={async (payload) => {
          await createMutation.mutateAsync(payload);
        }}
      />

      <ResetPasswordModal
        user={resetTarget}
        saving={resetPasswordMutation.isPending}
        onClose={() => setResetTarget(null)}
        onSubmit={async (userId, payload) => {
          await resetPasswordMutation.mutateAsync({ userId, payload });
        }}
      />

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        onClose={() => setDeleteTarget(null)}
        onConfirm={() => deleteTarget && deleteUserMutation.mutate(deleteTarget.id)}
        loading={deleteUserMutation.isPending}
        title="确认删除用户？"
        description={
          deleteTarget ? (
            <p>
              即将删除账号 <span className="font-medium text-ink-primary">{deleteTarget.username}</span>
              ，其名下所有设备令牌与观看记录将被清理，此操作不可恢复。
            </p>
          ) : null
        }
      />

      <ConfirmDialog
        open={Boolean(revokeTarget)}
        onClose={() => setRevokeTarget(null)}
        onConfirm={() => void handleConfirmRevoke()}
        loading={revokeMutation.isPending || loggingOutCurrent}
        confirmLabel={revokeTarget?.is_current ? '退出登录' : '确认吊销'}
        title={revokeTarget?.is_current ? '确认退出当前控制台会话？' : '确认吊销会话令牌？'}
        description={
          revokeTarget ? (
            <p>
              {revokeTarget.is_current
                ? '这是您当前正在使用的控制台登录会话，确认后将退出登录并返回登录页。'
                : (
                  <>
                    即将吊销用户 <span className="font-medium text-ink-primary">{revokeTarget.username}</span>{' '}
                    在 <span className="font-medium text-ink-primary">{revokeTarget.device_name || revokeTarget.client_name}</span>{' '}
                    上的会话令牌（<span className="font-mono">{revokeTarget.token_hint}</span>），对应客户端需重新登录。
                  </>
                )}
            </p>
          ) : null
        }
      />
    </div>
  );
}
