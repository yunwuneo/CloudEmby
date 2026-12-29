import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus } from 'lucide-react';
import { apiRequest, getErrorMessage } from '../../lib/api-client';
import type {
  DriveCreateRequest,
  DriveItem,
  DriveListResponse,
  DriveTestResponse,
  DriveUpdateRequest,
} from '../../types/admin';
import { PageHeader } from '../../components/layout/PageHeader';
import { Button } from '../../components/ui/Button';
import { ConfirmDialog } from '../../components/ui/ConfirmDialog';
import { QueryErrorState } from '../../components/ui/QueryErrorState';
import { Skeleton } from '../../components/ui/Skeleton';
import { useToast } from '../../components/ui/Toast';
import { DriveCard } from './DriveCard';
import { Drive115PlaceholderCard } from './Drive115PlaceholderCard';
import { DriveFormDrawer } from './DriveFormDrawer';

export function DrivesPage() {
  const queryClient = useQueryClient();
  const toast = useToast();

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [editingDrive, setEditingDrive] = useState<DriveItem | null>(null);
  const [deletingDrive, setDeletingDrive] = useState<DriveItem | null>(null);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [togglingId, setTogglingId] = useState<string | null>(null);
  const [testResults, setTestResults] = useState<Record<string, DriveTestResponse>>({});

  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['drives'],
    queryFn: () => apiRequest<DriveListResponse>('/api/admin/drives'),
  });

  const invalidateRelated = () => {
    void queryClient.invalidateQueries({ queryKey: ['drives'] });
    void queryClient.invalidateQueries({ queryKey: ['dashboard'] });
    void queryClient.invalidateQueries({ queryKey: ['libraries'] });
  };

  const saveMutation = useMutation({
    mutationFn: async ({
      payload,
      driveId,
    }: {
      payload: DriveCreateRequest | DriveUpdateRequest;
      driveId?: string;
    }) => {
      if (driveId) {
        return apiRequest<DriveItem>(`/api/admin/drives/${driveId}`, {
          method: 'PUT',
          body: payload,
        });
      }
      return apiRequest<DriveItem>('/api/admin/drives', {
        method: 'POST',
        body: payload,
      });
    },
    onSuccess: (saved, vars) => {
      invalidateRelated();
      setDrawerOpen(false);
      setEditingDrive(null);
      toast.success(vars.driveId ? '网盘配置已更新' : '网盘已添加', saved.name);
    },
    onError: (err) => {
      toast.error('保存网盘失败', getErrorMessage(err));
    },
  });

  const toggleMutation = useMutation({
    mutationFn: async ({ id, is_enabled }: { id: string; is_enabled: boolean }) => {
      setTogglingId(id);
      return apiRequest<DriveItem>(`/api/admin/drives/${id}`, {
        method: 'PUT',
        body: { is_enabled },
      });
    },
    onSuccess: (updated) => {
      invalidateRelated();
      toast.success(updated.is_enabled ? `已启用「${updated.name}」` : `已停用「${updated.name}」`);
    },
    onError: (err) => {
      toast.error('更新状态失败', getErrorMessage(err));
    },
    onSettled: () => setTogglingId(null),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) =>
      apiRequest(`/api/admin/drives/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      const removed = deletingDrive?.name ?? '';
      setDeletingDrive(null);
      invalidateRelated();
      toast.success('网盘已删除', removed);
    },
    onError: (err) => {
      toast.error('删除网盘失败', getErrorMessage(err));
    },
  });

  const handleTestCard = async (drive: DriveItem) => {
    setTestingId(drive.id);
    try {
      const result = await apiRequest<DriveTestResponse>(`/api/admin/drives/${drive.id}/test`, {
        method: 'POST',
      });
      setTestResults((prev) => ({ ...prev, [drive.id]: result }));
      if (result.ok) {
        toast.success(`「${drive.name}」连通正常`, `响应 ${result.latency_ms}ms`);
      } else {
        toast.error(`「${drive.name}」连接失败`, result.message);
      }
    } catch (err) {
      const fallback: DriveTestResponse = {
        ok: false,
        latency_ms: 0,
        message: getErrorMessage(err, '连接测试请求失败'),
      };
      setTestResults((prev) => ({ ...prev, [drive.id]: fallback }));
      toast.error(`「${drive.name}」测试失败`, fallback.message);
    } finally {
      setTestingId(null);
    }
  };

  const drives = data?.items ?? [];

  return (
    <div className="space-y-5">
      <PageHeader
        title="网盘管理"
        description="配置只读扫描与 302 换链网盘实例，凭证保存后严格加密脱敏。"
        actions={
          <Button
            variant="primary"
            icon={<Plus className="h-4 w-4" strokeWidth={2} />}
            onClick={() => {
              setEditingDrive(null);
              setDrawerOpen(true);
            }}
          >
            添加 OpenList 网盘
          </Button>
        }
      />

      {isLoading ? (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 3 }).map((_, i) => (
            <Skeleton key={i} className="h-[248px] rounded-xl" />
          ))}
        </div>
      ) : isError ? (
        <QueryErrorState error={error} onRetry={() => void refetch()} title="加载网盘列表失败" />
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {drives.map((drive) => (
            <DriveCard
              key={drive.id}
              drive={drive}
              testing={testingId === drive.id}
              toggling={togglingId === drive.id}
              testResult={testResults[drive.id]}
              onTest={() => void handleTestCard(drive)}
              onToggle={(enabled) => toggleMutation.mutate({ id: drive.id, is_enabled: enabled })}
              onEdit={() => {
                setEditingDrive(drive);
                setDrawerOpen(true);
              }}
              onDelete={() => setDeletingDrive(drive)}
            />
          ))}
          <Drive115PlaceholderCard />
        </div>
      )}

      <DriveFormDrawer
        open={drawerOpen}
        editingDrive={editingDrive}
        saving={saveMutation.isPending}
        onClose={() => {
          setDrawerOpen(false);
          setEditingDrive(null);
        }}
        onSubmit={async (payload, driveId) => {
          await saveMutation.mutateAsync({ payload, driveId });
        }}
      />

      <ConfirmDialog
        open={Boolean(deletingDrive)}
        onClose={() => setDeletingDrive(null)}
        onConfirm={() => deletingDrive && deleteMutation.mutate(deletingDrive.id)}
        loading={deleteMutation.isPending}
        title="确认删除网盘实例？"
        description={
          deletingDrive ? (
            <p>
              即将删除网盘 <span className="font-medium text-ink-primary">{deletingDrive.name}</span>。
              {deletingDrive.mount_count > 0 && (
                <>
                  {' '}
                  其下关联的 <span className="font-mono">{deletingDrive.mount_count}</span> 个挂载目录及未绑定物理源也将同步移除。
                </>
              )}
              此操作不可撤销。
            </p>
          ) : null
        }
      />
    </div>
  );
}
