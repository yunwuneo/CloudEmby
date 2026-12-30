import { useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  KeyRound,
  MonitorSmartphone,
  MoreHorizontal,
  Plus,
  Power,
  Shield,
  ShieldOff,
  Trash2,
  UserCheck,
  Users,
} from 'lucide-react';
import { apiRequest, getErrorMessage } from '../../lib/api-client';
import { cn } from '../../lib/cn';
import { formatDateTime } from '../../lib/format';
import type {
  SessionItem,
  SessionListResponse,
  UserCreateRequest,
  UserItem,
  UserListResponse,
  UserResetPasswordRequest,
  UserUpdateRequest,
} from '../../types/admin';
import { useAuth } from '../../app/providers';
import { ViewHeader } from '../../components/layout/ViewHeader';
import { Button } from '../../components/ui/Button';
import { ConfirmDialog } from '../../components/ui/ConfirmDialog';
import { DropdownMenu, type DropdownMenuEntry } from '../../components/ui/DropdownMenu';
import { EmptyState } from '../../components/ui/EmptyState';
import { ListContainer, ListRow } from '../../components/ui/List';
import { QueryErrorState } from '../../components/ui/QueryErrorState';
import { Select } from '../../components/ui/Select';
import { Skeleton } from '../../components/ui/Skeleton';
import { StatusDot } from '../../components/ui/StatusDot';
import { useToast } from '../../components/ui/Toast';
import { ViewTabs } from '../../components/ui/ViewTabs';
import { UserFormModal } from './UserFormModal';
import { ResetPasswordModal } from './ResetPasswordModal';
import { DeviceSessionsTable } from './DeviceSessionsTable';

type UsersTab = 'members' | 'sessions';

function UsersListSkeleton() {
  return (
    <div className="divide-y divide-border-subtle">
      {Array.from({ length: 4 }).map((_, i) => (
        <div key={i} className="flex min-h-[54px] items-center justify-between gap-4 py-2">
          <div className="flex items-center gap-3">
            <Skeleton className="h-7 w-7 rounded-full" />
            <Skeleton className="h-4 w-28" />
            <Skeleton className="h-3.5 w-16" />
          </div>
          <div className="flex items-center gap-5">
            <Skeleton className="h-3.5 w-14" />
            <Skeleton className="hidden h-3.5 w-32 sm:block" />
            <Skeleton className="h-7 w-7 rounded-md" />
          </div>
        </div>
      ))}
    </div>
  );
}

export function UsersPage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const { user: currentUser, clearLocalSession, logout } = useAuth();
  const toast = useToast();

  const activeTab: UsersTab = searchParams.get('tab') === 'sessions' ? 'sessions' : 'members';

  const [sessionUserFilter, setSessionUserFilter] = useState('');
  const [createOpen, setCreateOpen] = useState(false);
  const [resetTarget, setResetTarget] = useState<UserItem | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<UserItem | null>(null);
  const [revokeTarget, setRevokeTarget] = useState<SessionItem | null>(null);
  const [updatingUserIds, setUpdatingUserIds] = useState<Set<string>>(() => new Set());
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
  const activeAdminCount = useMemo(
    () => users.filter((u) => u.is_admin && u.is_active).length,
    [users],
  );

  const setActiveTab = (next: UsersTab) => {
    const nextParams = new URLSearchParams(searchParams);
    if (next === 'sessions') {
      nextParams.set('tab', 'sessions');
    } else {
      nextParams.delete('tab');
    }
    setSearchParams(nextParams, { replace: true });
  };

  const handleViewUserSessions = (userId: string) => {
    setSessionUserFilter(userId);
    setActiveTab('sessions');
  };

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
      toast.success('成员已添加', created.username);
    },
    onError: (err) => {
      void queryClient.invalidateQueries({ queryKey: ['users'] });
      toast.error('添加成员失败', getErrorMessage(err));
    },
  });

  const updateUserMutation = useMutation({
    mutationFn: async ({ id, payload }: { id: string; payload: UserUpdateRequest }) => {
      setUpdatingUserIds((prev) => {
        const next = new Set(prev);
        next.add(id);
        return next;
      });
      return apiRequest<UserItem>(`/api/admin/users/${id}`, {
        method: 'PATCH',
        body: payload,
      });
    },
    onSuccess: (updated, vars) => {
      invalidateAll();
      if (vars.payload.is_active !== undefined) {
        toast.success(
          updated.is_active ? `已启用「${updated.username}」` : `已停用「${updated.username}」`,
        );
      } else if (vars.payload.is_admin !== undefined) {
        toast.success(
          updated.is_admin
            ? `已将「${updated.username}」设为管理员`
            : `已取消「${updated.username}」的管理员权限`,
        );
      }
    },
    onError: (err) => {
      toast.error('更新成员失败', getErrorMessage(err));
    },
    onSettled: (_data, _error, vars) => {
      setUpdatingUserIds((prev) => {
        const next = new Set(prev);
        next.delete(vars.id);
        return next;
      });
    },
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
        toast.success('密码已修改，请重新登录');
        navigate('/login', { replace: true });
        return;
      }
      invalidateAll();
      toast.success('密码已修改', targetName);
    },
    onError: (err) => {
      toast.error('修改密码失败', getErrorMessage(err));
    },
  });

  const deleteUserMutation = useMutation({
    mutationFn: (id: string) =>
      apiRequest(`/api/admin/users/${id}`, { method: 'DELETE' }),
    onSuccess: (_res, deletedId) => {
      const name = deleteTarget?.username ?? '';
      setDeleteTarget(null);
      if (sessionUserFilter === deletedId) {
        setSessionUserFilter('');
      }
      invalidateAll();
      toast.success('成员已删除', name);
    },
    onError: (err) => {
      toast.error('删除成员失败', getErrorMessage(err));
    },
  });

  const revokeMutation = useMutation({
    mutationFn: (tokenId: string) =>
      apiRequest(`/api/admin/sessions/${tokenId}`, { method: 'DELETE' }),
    onSuccess: () => {
      const label = revokeTarget?.device_name || revokeTarget?.client_name || '';
      setRevokeTarget(null);
      invalidateAll();
      toast.success('设备已下线', label || undefined);
    },
    onError: (err) => {
      toast.error('下线设备失败', getErrorMessage(err));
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

  const buildUserMenuItems = (user: UserItem): DropdownMenuEntry[] => {
    const isSelf = user.id === currentUser?.id;
    const isSoleActiveAdmin = user.is_admin && user.is_active && activeAdminCount <= 1;
    const isBusy = updatingUserIds.has(user.id);

    const disableActiveReason = user.is_active
      ? isSelf
        ? '不能停用当前登录的管理员账号'
        : isSoleActiveAdmin
          ? '系统至少需要保留一个启用的管理员账号'
          : undefined
      : undefined;

    const disableAdminReason = user.is_admin
      ? isSelf
        ? '不能取消当前登录账号的管理员权限'
        : isSoleActiveAdmin
          ? '系统至少需要保留一个启用的管理员账号'
          : undefined
      : undefined;

    const deleteReason = isSelf
      ? '不能删除当前登录的管理员账号'
      : isSoleActiveAdmin
        ? '系统至少需要保留一个启用的管理员账号'
        : undefined;

    return [
      {
        id: 'reset-password',
        label: '修改密码',
        icon: <KeyRound className="h-3.5 w-3.5" strokeWidth={1.65} />,
        onSelect: () => setResetTarget(user),
      },
      {
        id: 'view-sessions',
        label: '查看已登录设备',
        icon: <MonitorSmartphone className="h-3.5 w-3.5" strokeWidth={1.65} />,
        onSelect: () => handleViewUserSessions(user.id),
      },
      {
        id: 'toggle-active',
        label: user.is_active ? '停用账号' : '启用账号',
        icon: user.is_active ? (
          <Power className="h-3.5 w-3.5" strokeWidth={1.65} />
        ) : (
          <UserCheck className="h-3.5 w-3.5" strokeWidth={1.65} />
        ),
        disabled: isBusy || Boolean(disableActiveReason),
        title: disableActiveReason,
        onSelect: () =>
          updateUserMutation.mutate({
            id: user.id,
            payload: { is_active: !user.is_active },
          }),
      },
      {
        id: 'toggle-admin',
        label: user.is_admin ? '取消管理员' : '设为管理员',
        icon: user.is_admin ? (
          <ShieldOff className="h-3.5 w-3.5" strokeWidth={1.65} />
        ) : (
          <Shield className="h-3.5 w-3.5" strokeWidth={1.65} />
        ),
        disabled: isBusy || Boolean(disableAdminReason),
        title: disableAdminReason,
        onSelect: () =>
          updateUserMutation.mutate({
            id: user.id,
            payload: { is_admin: !user.is_admin },
          }),
      },
      { type: 'divider' },
      {
        id: 'delete',
        label: '删除成员',
        icon: <Trash2 className="h-3.5 w-3.5" strokeWidth={1.65} />,
        danger: true,
        disabled: Boolean(deleteReason),
        title: deleteReason,
        onSelect: () => setDeleteTarget(user),
      },
    ];
  };

  const sessionFilterOptions = useMemo(
    () => [
      { value: '', label: '全部成员' },
      ...users.map((u) => ({ value: u.id, label: u.username })),
    ],
    [users],
  );

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden">
      <ViewHeader
        title="成员"
        tabs={
          <ViewTabs<UsersTab>
            ariaLabel="成员视图切换"
            value={activeTab}
            onChange={setActiveTab}
            items={[
              {
                value: 'members',
                label: '账号',
                count: usersQuery.data ? users.length : undefined,
              },
              {
                value: 'sessions',
                label: '已登录设备',
                count: sessionsQuery.data ? sessions.length : undefined,
              },
            ]}
          />
        }
        actions={
          activeTab === 'members' ? (
            <Button
              variant="primary"
              size="sm"
              icon={<Plus className="h-3.5 w-3.5" strokeWidth={1.65} />}
              onClick={() => setCreateOpen(true)}
            >
              添加成员
            </Button>
          ) : (
            <Select
              size="sm"
              aria-label="按成员筛选设备"
              containerClassName="w-[128px] sm:w-[152px]"
              value={sessionUserFilter}
              onChange={(e) => setSessionUserFilter(e.target.value)}
              options={sessionFilterOptions}
            />
          )
        }
      />

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-[1040px] px-4 py-4 md:px-6">
          {activeTab === 'members' ? (
            usersQuery.isLoading ? (
              <UsersListSkeleton />
            ) : usersQuery.isError ? (
              <QueryErrorState
                error={usersQuery.error}
                onRetry={() => void usersQuery.refetch()}
                title="加载成员列表失败"
              />
            ) : users.length === 0 ? (
              <EmptyState
                icon={<Users strokeWidth={1.65} />}
                title="暂无成员"
                description="添加账号后即可用于播放器登录与播放进度同步。"
              />
            ) : (
              <ListContainer>
                {users.map((user) => {
                  const isSelf = user.id === currentUser?.id;
                  const roleText = `${user.is_admin ? '管理员' : '普通成员'}${isSelf ? ' · 当前' : ''}`;
                  const createdDate = formatDateTime(user.created_at, false);

                  return (
                    <ListRow key={user.id} className="min-h-[54px] gap-4">
                      <div className="flex min-w-0 flex-1 items-center gap-3">
                        <span
                          className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-border-default bg-surface-subtle text-[12px] font-medium text-ink-secondary"
                          aria-hidden="true"
                        >
                          {user.username.charAt(0).toUpperCase()}
                        </span>
                        <div className="flex min-w-0 flex-col sm:flex-row sm:items-baseline sm:gap-2.5">
                          <span className="truncate text-[13.5px] font-medium text-ink-primary">
                            {user.username}
                          </span>
                          <span className="truncate text-[12px] text-ink-muted sm:shrink-0 sm:whitespace-nowrap">
                            {roleText}
                            <span className="tabular-nums sm:hidden">
                              {' '}· {user.session_count} 台设备
                            </span>
                          </span>
                        </div>
                      </div>

                      <div className="flex w-[76px] shrink-0 items-center">
                        <StatusDot
                          tone={user.is_active ? 'ok' : 'muted'}
                          label={user.is_active ? '正常' : '已停用'}
                        />
                      </div>

                      <span className="hidden shrink-0 whitespace-nowrap text-right text-[12.5px] text-ink-muted tabular-nums sm:block sm:min-w-[164px]">
                        {user.session_count} 台设备 · {createdDate}
                      </span>

                      <DropdownMenu
                        align="end"
                        items={buildUserMenuItems(user)}
                        renderTrigger={(triggerProps, { open: menuOpen }) => (
                          <Button
                            {...triggerProps}
                            variant="ghost"
                            size="icon-sm"
                            aria-label={`更多操作 ${user.username}`}
                            title="更多操作"
                            className={cn(
                              menuOpen && 'bg-surface-hover text-ink-primary',
                            )}
                          >
                            <MoreHorizontal className="h-4 w-4" strokeWidth={1.65} />
                          </Button>
                        )}
                      />
                    </ListRow>
                  );
                })}
              </ListContainer>
            )
          ) : sessionsQuery.isLoading ? (
            <UsersListSkeleton />
          ) : sessionsQuery.isError ? (
            <QueryErrorState
              error={sessionsQuery.error}
              onRetry={() => void sessionsQuery.refetch()}
              title="加载已登录设备失败"
            />
          ) : (
            <DeviceSessionsTable
              sessions={sessions}
              userFilter={sessionUserFilter}
              revokingId={
                revokeMutation.isPending || loggingOutCurrent ? revokeTarget?.id ?? null : null
              }
              onRevoke={(session) => setRevokeTarget(session)}
              onClearFilter={() => setSessionUserFilter('')}
            />
          )}
        </div>
      </div>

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
        title="确认删除成员？"
        description={
          deleteTarget ? (
            <p>
              即将删除账号{' '}
              <span className="font-medium text-ink-primary">{deleteTarget.username}</span>
              ，其名下的登录设备与观看记录将被清理，此操作不可恢复。
            </p>
          ) : null
        }
      />

      <ConfirmDialog
        open={Boolean(revokeTarget)}
        onClose={() => setRevokeTarget(null)}
        onConfirm={() => void handleConfirmRevoke()}
        loading={revokeMutation.isPending || loggingOutCurrent}
        confirmLabel={revokeTarget?.is_current ? '退出登录' : '确认下线'}
        title={revokeTarget?.is_current ? '确认退出当前登录？' : '确认下线该设备？'}
        description={
          revokeTarget ? (
            <p>
              {revokeTarget.is_current ? (
                '这是当前正在使用的控制台设备，确认后将退出登录并返回登录页。'
              ) : (
                <>
                  即将下线成员{' '}
                  <span className="font-medium text-ink-primary">{revokeTarget.username}</span> 的设备{' '}
                  <span className="font-medium text-ink-primary">
                    {revokeTarget.device_name || revokeTarget.client_name || '未知设备'}
                  </span>
                  ，该设备需重新登录。
                </>
              )}
            </p>
          ) : null
        }
      />
    </div>
  );
}
