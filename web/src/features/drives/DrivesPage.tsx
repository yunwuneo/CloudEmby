import { useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronDown, Cloud, HardDrive, Plus } from 'lucide-react';
import { api, getErrorMessage } from '../../lib/api-client';
import type {
  DriveCreateRequest,
  DriveItem,
  DriveTestResponse,
  DriveUpdateRequest,
} from '../../types/admin';
import { ViewHeader } from '../../components/layout/ViewHeader';
import { Button } from '../../components/ui/Button';
import { ConfirmDialog } from '../../components/ui/ConfirmDialog';
import { DropdownMenu } from '../../components/ui/DropdownMenu';
import { EmptyState } from '../../components/ui/EmptyState';
import { ListContainer } from '../../components/ui/List';
import { QueryErrorState } from '../../components/ui/QueryErrorState';
import { Skeleton } from '../../components/ui/Skeleton';
import { useToast } from '../../components/ui/Toast';
import { DriveRow } from './DriveRow';
import { Drive115AuthModal } from './Drive115AuthModal';
import { DriveBaiduAuthModal } from './DriveBaiduAuthModal';
import { DriveFormDrawer } from './DriveFormDrawer';

export function DrivesPage() {
  const queryClient = useQueryClient();
  const toast = useToast();
  const [searchParams, setSearchParams] = useSearchParams();

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [editingDrive, setEditingDrive] = useState<DriveItem | null>(null);
  const [deletingDrive, setDeletingDrive] = useState<DriveItem | null>(null);
  const [auth115Modal, setAuth115Modal] = useState<{
    open: boolean;
    mode: 'create' | 'reauth';
    drive: DriveItem | null;
  }>({ open: false, mode: 'create', drive: null });
  const [authBaiduModal, setAuthBaiduModal] = useState<{
    open: boolean;
    mode: 'create' | 'reauth';
    drive: DriveItem | null;
  }>({ open: false, mode: 'create', drive: null });
  const [testingIds, setTestingIds] = useState<Set<string>>(() => new Set());
  const [togglingIds, setTogglingIds] = useState<Set<string>>(() => new Set());
  const [testResults, setTestResults] = useState<Record<string, DriveTestResponse>>({});

  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['drives'],
    queryFn: () => api.drives.list(),
  });

  const drives = data?.items ?? [];
  const driveIdParam = searchParams.get('id');
  const handledDeepLinkRef = useRef<string | null>(null);

  // Deep-link: ?id=<driveId> auto-opens the matching drive drawer once per param value
  useEffect(() => {
    if (!driveIdParam) {
      handledDeepLinkRef.current = null;
      return;
    }
    if (handledDeepLinkRef.current === driveIdParam || drives.length === 0) return;
    const matched = drives.find((d) => d.id === driveIdParam);
    if (matched) {
      handledDeepLinkRef.current = driveIdParam;
      setEditingDrive(matched);
      setDrawerOpen(true);
    }
  }, [driveIdParam, drives]);

  const clearDriveIdQuery = () => {
    if (!searchParams.has('id')) return;
    const next = new URLSearchParams(searchParams);
    next.delete('id');
    setSearchParams(next, { replace: true });
  };

  const closeDrawer = () => {
    setDrawerOpen(false);
    setEditingDrive(null);
    clearDriveIdQuery();
  };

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
        return api.drives.update(driveId, payload as DriveUpdateRequest);
      }
      return api.drives.create(payload as DriveCreateRequest);
    },
    onSuccess: (saved, vars) => {
      invalidateRelated();
      closeDrawer();
      toast.success(vars.driveId ? '网盘配置已更新' : '网盘已添加', saved.name);
    },
    onError: (err) => {
      toast.error('保存网盘失败', getErrorMessage(err));
    },
  });

  const toggleMutation = useMutation({
    mutationFn: async ({ id, is_enabled }: { id: string; is_enabled: boolean }) => {
      setTogglingIds((prev) => {
        const next = new Set(prev);
        next.add(id);
        return next;
      });
      return api.drives.update(id, { is_enabled });
    },
    onSuccess: (updated) => {
      invalidateRelated();
      toast.success(updated.is_enabled ? `已启用「${updated.name}」` : `已停用「${updated.name}」`);
    },
    onError: (err) => {
      toast.error('更新状态失败', getErrorMessage(err));
    },
    onSettled: (_data, _error, vars) => {
      setTogglingIds((prev) => {
        const next = new Set(prev);
        next.delete(vars.id);
        return next;
      });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => api.drives.delete(id),
    onSuccess: () => {
      const removed = deletingDrive;
      setDeletingDrive(null);
      if (removed && editingDrive?.id === removed.id) {
        closeDrawer();
      }
      invalidateRelated();
      toast.success('网盘已删除', removed?.name ?? '');
    },
    onError: (err) => {
      toast.error('删除网盘失败', getErrorMessage(err));
    },
  });

  const handleTestRow = async (drive: DriveItem) => {
    setTestingIds((prev) => {
      const next = new Set(prev);
      next.add(drive.id);
      return next;
    });
    try {
      const result = await api.drives.testById(drive.id);
      setTestResults((prev) => ({ ...prev, [drive.id]: result }));
      if (result.ok) {
        toast.success(`「${drive.name}」连接正常`, `响应 ${result.latency_ms}ms`);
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
      setTestingIds((prev) => {
        const next = new Set(prev);
        next.delete(drive.id);
        return next;
      });
    }
  };

  const openReauth = (drive: DriveItem) => {
    if (drive.provider_type === 'baidu_netdisk') {
      setAuthBaiduModal({ open: true, mode: 'reauth', drive });
    } else {
      setAuth115Modal({ open: true, mode: 'reauth', drive });
    }
  };

  const openDriveDrawer = (drive: DriveItem) => {
    setEditingDrive(drive);
    setDrawerOpen(true);
  };

  const clearCachedTest = (driveId: string) => {
    setTestResults((prev) => {
      if (!(driveId in prev)) return prev;
      const next = { ...prev };
      delete next[driveId];
      return next;
    });
  };

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden">
      <ViewHeader
        title="网盘"
        count={isLoading || isError ? undefined : drives.length}
        actions={
          <DropdownMenu
            align="end"
            menuClassName="min-w-[216px]"
            items={[
              {
                id: 'add-openlist',
                label: 'OpenList / AList',
                description: '自建聚合网盘服务',
                icon: <HardDrive className="h-4 w-4" strokeWidth={1.65} />,
                onSelect: () => {
                  clearDriveIdQuery();
                  setEditingDrive(null);
                  setDrawerOpen(true);
                },
              },
              {
                id: 'add-115',
                label: '115 网盘',
                description: '手机扫码授权接入',
                icon: <Cloud className="h-4 w-4" strokeWidth={1.65} />,
                onSelect: () => setAuth115Modal({ open: true, mode: 'create', drive: null }),
              },
              {
                id: 'add-baidu',
                label: '百度网盘',
                description: '扫码或令牌接入',
                icon: <Cloud className="h-4 w-4" strokeWidth={1.65} />,
                onSelect: () => setAuthBaiduModal({ open: true, mode: 'create', drive: null }),
              },
            ]}
            renderTrigger={(triggerProps) => (
              <Button
                {...triggerProps}
                variant="primary"
                size="sm"
              >
                <Plus className="h-3.5 w-3.5" strokeWidth={1.65} />
                <span>添加网盘</span>
                <ChevronDown className="h-3.5 w-3.5 opacity-75" strokeWidth={1.65} />
              </Button>
            )}
          />
        }
      />

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-[1040px] px-4 py-5 md:px-6">
          {isLoading ? (
            <div className="divide-y divide-border-subtle">
              {Array.from({ length: 4 }).map((_, i) => (
                <div key={i} className="flex min-h-[58px] items-center justify-between gap-3 py-2.5">
                  <div className="flex items-center gap-3">
                    <Skeleton className="h-8 w-8 rounded-md" />
                    <div className="space-y-1.5">
                      <Skeleton className="h-3.5 w-36" />
                      <Skeleton className="h-3 w-20" />
                    </div>
                  </div>
                  <Skeleton className="h-3.5 w-16" />
                </div>
              ))}
            </div>
          ) : isError ? (
            <QueryErrorState
              error={error}
              onRetry={() => void refetch()}
              title="加载网盘列表失败"
            />
          ) : drives.length === 0 ? (
            <EmptyState
              icon={<HardDrive strokeWidth={1.65} />}
              title="尚未添加网盘"
              description="点击右上角「添加网盘」接入 OpenList、115 或百度网盘。"
            />
          ) : (
            <ListContainer>
              {drives.map((drive) => (
                <DriveRow
                  key={drive.id}
                  drive={drive}
                  testing={testingIds.has(drive.id)}
                  toggling={togglingIds.has(drive.id)}
                  testResult={testResults[drive.id]}
                  onOpen={() => openDriveDrawer(drive)}
                  onTest={() => void handleTestRow(drive)}
                  onToggle={(enabled) =>
                    toggleMutation.mutate({ id: drive.id, is_enabled: enabled })
                  }
                  onReauth={() => openReauth(drive)}
                  onEdit={() => openDriveDrawer(drive)}
                  onDelete={() => setDeletingDrive(drive)}
                />
              ))}
            </ListContainer>
          )}
        </div>
      </div>

      <DriveFormDrawer
        open={drawerOpen}
        editingDrive={editingDrive}
        saving={saveMutation.isPending}
        onClose={closeDrawer}
        onReauth={(drive) => {
          closeDrawer();
          openReauth(drive);
        }}
        onSubmit={async (payload, driveId) => {
          await saveMutation.mutateAsync({ payload, driveId });
        }}
      />

      <Drive115AuthModal
        open={auth115Modal.open}
        mode={auth115Modal.mode}
        drive={auth115Modal.drive}
        onClose={() => setAuth115Modal((prev) => ({ ...prev, open: false }))}
        onAuthorized={(savedDrive) => clearCachedTest(savedDrive.id)}
      />

      <DriveBaiduAuthModal
        open={authBaiduModal.open}
        mode={authBaiduModal.mode}
        drive={authBaiduModal.drive}
        onClose={() => setAuthBaiduModal((prev) => ({ ...prev, open: false }))}
        onAuthorized={(savedDrive) => clearCachedTest(savedDrive.id)}
      />

      <ConfirmDialog
        open={Boolean(deletingDrive)}
        onClose={() => setDeletingDrive(null)}
        onConfirm={() => deletingDrive && deleteMutation.mutate(deletingDrive.id)}
        loading={deleteMutation.isPending}
        title="删除网盘"
        description={
          deletingDrive ? (
            <p>
              确定删除 <span className="font-medium text-ink-primary">{deletingDrive.name}</span>{' '}
              吗？
              {deletingDrive.mount_count > 0 && (
                <>
                  {' '}
                  其关联的 <span className="font-mono tabular-nums">{deletingDrive.mount_count}</span>{' '}
                  个目录及对应视频文件记录将一并移除。
                </>
              )}
              此操作无法撤销。
            </p>
          ) : null
        }
      />
    </div>
  );
}
