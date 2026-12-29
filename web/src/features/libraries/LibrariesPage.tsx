import { useEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { FolderTree, Plus } from 'lucide-react';
import { api, getErrorMessage } from '../../lib/api-client';
import type {
  LibraryCreateRequest,
  LibraryItem,
  LibraryUpdateRequest,
  MountCreateRequest,
  MountItem,
  MountUpdateRequest,
  ScanTaskItem,
} from '../../types/admin';
import { PageHeader } from '../../components/layout/PageHeader';
import { Button } from '../../components/ui/Button';
import { ConfirmDialog } from '../../components/ui/ConfirmDialog';
import { EmptyState } from '../../components/ui/EmptyState';
import { QueryErrorState } from '../../components/ui/QueryErrorState';
import { Skeleton } from '../../components/ui/Skeleton';
import { useToast } from '../../components/ui/Toast';
import { LibraryCard } from './LibraryCard';
import { LibraryFormModal } from './LibraryFormModal';
import { MountSettingsModal } from './MountSettingsModal';
import { RemoteDirectoryPickerModal } from './RemoteDirectoryPickerModal';

export function LibrariesPage() {
  const queryClient = useQueryClient();
  const toast = useToast();

  const [libModalOpen, setLibModalOpen] = useState(false);
  const [editingLibrary, setEditingLibrary] = useState<LibraryItem | null>(null);
  const [deletingLibrary, setDeletingLibrary] = useState<LibraryItem | null>(null);

  const [pickerLibrary, setPickerLibrary] = useState<LibraryItem | null>(null);
  const [editingMountSettings, setEditingMountSettings] = useState<MountItem | null>(null);
  const [unbindingMount, setUnbindingMount] = useState<MountItem | null>(null);

  const [triggeringMountId, setTriggeringMountId] = useState<string | null>(null);
  const [scanningLibraryId, setScanningLibraryId] = useState<string | null>(null);

  const prevActiveIdsRef = useRef<Set<string>>(new Set());

  const {
    data: librariesData,
    isLoading,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: ['libraries'],
    queryFn: () => api.libraries.list(),
  });

  const { data: drivesData } = useQuery({
    queryKey: ['drives'],
    queryFn: () => api.drives.list(),
  });

  const { data: scanTasksData } = useQuery({
    queryKey: ['scan-tasks'],
    queryFn: () => api.libraries.listScanTasks(30),
    refetchInterval: (query) => {
      const items = query.state.data?.items ?? [];
      const hasActive = items.some((t) => t.status === 'pending' || t.status === 'running');
      return hasActive ? 1500 : false;
    },
  });

  const latestTaskByMountId = useMemo(() => {
    const map = new Map<string, ScanTaskItem>();
    for (const task of scanTasksData?.items ?? []) {
      if (!task.library_mount_id) continue;
      const existing = map.get(task.library_mount_id);
      if (!existing) {
        map.set(task.library_mount_id, task);
      }
    }
    return map;
  }, [scanTasksData?.items]);

  // Detect active -> terminal transitions and notify + refresh related queries
  useEffect(() => {
    const tasks = scanTasksData?.items ?? [];
    const currentActive = new Set<string>();
    const byId = new Map<string, ScanTaskItem>();
    for (const task of tasks) {
      byId.set(task.id, task);
      if (task.status === 'pending' || task.status === 'running') {
        currentActive.add(task.id);
      }
    }

    let anyFinished = false;
    for (const prevId of prevActiveIdsRef.current) {
      if (!currentActive.has(prevId)) {
        const finished = byId.get(prevId);
        if (finished) {
          anyFinished = true;
          if (finished.status === 'succeeded') {
            const skipPart =
              finished.skipped_dirs > 0 ? ` · 跳过 ${finished.skipped_dirs} 目录` : '';
            toast.success(
              `「${finished.library_name ?? '已移除媒体库'} ${finished.mount_path ?? ''}」扫描完成`,
              `新增 ${finished.added_files} 个文件 · 更新 ${finished.updated_files} 个${skipPart}`,
            );
          } else if (finished.status === 'failed') {
            toast.error(
              `「${finished.library_name ?? '已移除媒体库'} ${finished.mount_path ?? ''}」扫描失败`,
              finished.error_message ?? '请展开错误详情排查',
            );
          }
        }
      }
    }

    if (anyFinished) {
      void queryClient.invalidateQueries({ queryKey: ['libraries'] });
      void queryClient.invalidateQueries({ queryKey: ['media'] });
      void queryClient.invalidateQueries({ queryKey: ['dashboard'] });
    }

    prevActiveIdsRef.current = currentActive;
  }, [scanTasksData?.items, queryClient, toast]);

  const invalidateAll = () => {
    void queryClient.invalidateQueries({ queryKey: ['libraries'] });
    void queryClient.invalidateQueries({ queryKey: ['dashboard'] });
    void queryClient.invalidateQueries({ queryKey: ['media'] });
  };

  const saveLibraryMutation = useMutation({
    mutationFn: async ({
      payload,
      libraryId,
    }: {
      payload: LibraryCreateRequest | LibraryUpdateRequest;
      libraryId?: string;
    }) => {
      if (libraryId) {
        return api.libraries.update(libraryId, payload as LibraryUpdateRequest);
      }
      return api.libraries.create(payload as LibraryCreateRequest);
    },
    onSuccess: (saved, vars) => {
      setLibModalOpen(false);
      setEditingLibrary(null);
      invalidateAll();
      toast.success(vars.libraryId ? '媒体库已更新' : '媒体库已创建', saved.name);
    },
    onError: (err) => {
      toast.error('保存媒体库失败', getErrorMessage(err));
    },
  });

  const deleteLibraryMutation = useMutation({
    mutationFn: (id: string) => api.libraries.delete(id),
    onSuccess: () => {
      const name = deletingLibrary?.name ?? '';
      setDeletingLibrary(null);
      invalidateAll();
      toast.success('媒体库已删除', name);
    },
    onError: (err) => {
      toast.error('删除媒体库失败', getErrorMessage(err));
    },
  });

  const createMountMutation = useMutation({
    mutationFn: ({
      libraryId,
      payload,
    }: {
      libraryId: string;
      payload: MountCreateRequest;
    }) => api.libraries.createMount(libraryId, payload),
    onSuccess: (mount) => {
      setPickerLibrary(null);
      invalidateAll();
      void queryClient.invalidateQueries({ queryKey: ['drives'] });
      toast.success('目录挂载成功', `${mount.drive_name}: ${mount.root_path}`);
    },
    onError: (err) => {
      toast.error('挂载目录失败', getErrorMessage(err));
    },
  });

  const updateMountMutation = useMutation({
    mutationFn: ({
      mountId,
      payload,
    }: {
      mountId: string;
      payload: MountUpdateRequest;
    }) => api.libraries.updateMount(mountId, payload),
    onSuccess: (mount) => {
      setEditingMountSettings(null);
      invalidateAll();
      toast.success('挂载策略已更新', `${mount.drive_name}: ${mount.root_path}`);
    },
    onError: (err) => {
      toast.error('更新挂载策略失败', getErrorMessage(err));
    },
  });

  const unbindMountMutation = useMutation({
    mutationFn: (mountId: string) => api.libraries.deleteMount(mountId),
    onSuccess: () => {
      const path = unbindingMount?.root_path ?? '';
      setUnbindingMount(null);
      invalidateAll();
      void queryClient.invalidateQueries({ queryKey: ['drives'] });
      toast.success('已解绑远端目录', path);
    },
    onError: (err) => {
      toast.error('解绑失败', getErrorMessage(err));
    },
  });

  const handleScanMount = async (mount: MountItem) => {
    setTriggeringMountId(mount.id);
    try {
      const task = await api.libraries.triggerMountScan(mount.id);
      prevActiveIdsRef.current.add(task.id);
      toast.info('已启动扫描任务', `${mount.drive_name}: ${mount.root_path}`);
      await queryClient.invalidateQueries({ queryKey: ['scan-tasks'] });
      await queryClient.invalidateQueries({ queryKey: ['libraries'] });
    } catch (err) {
      toast.error('启动扫描失败', getErrorMessage(err));
    } finally {
      setTriggeringMountId(null);
    }
  };

  const handleScanLibrary = async (library: LibraryItem) => {
    setScanningLibraryId(library.id);
    try {
      const res = await api.libraries.triggerLibraryScan(library.id);
      for (const task of res.tasks) {
        prevActiveIdsRef.current.add(task.id);
      }
      if (res.tasks.length === 0) {
        toast.warning('没有可扫描的挂载（可能网盘已停用或正在扫描中）');
      } else {
        toast.info(`已触发「${library.name}」整库扫描`, `共提交 ${res.tasks.length} 个任务`);
      }
      await queryClient.invalidateQueries({ queryKey: ['scan-tasks'] });
      await queryClient.invalidateQueries({ queryKey: ['libraries'] });
    } catch (err) {
      toast.error('触发整库扫描失败', getErrorMessage(err));
    } finally {
      setScanningLibraryId(null);
    }
  };

  const libraries = librariesData?.items ?? [];
  const drives = drivesData?.items ?? [];

  return (
    <div className="space-y-5">
      <PageHeader
        title="媒体库与目录挂载"
        description="定义 Emby 媒体库视图，将多个网盘远端目录聚合挂载并触发增量扫描。"
        actions={
          <Button
            variant="primary"
            icon={<Plus className="h-4 w-4" strokeWidth={2} />}
            onClick={() => {
              setEditingLibrary(null);
              setLibModalOpen(true);
            }}
          >
            新建媒体库
          </Button>
        }
      />

      {isLoading ? (
        <div className="space-y-4">
          <Skeleton className="h-[180px] rounded-xl" />
          <Skeleton className="h-[180px] rounded-xl" />
        </div>
      ) : isError ? (
        <QueryErrorState error={error} onRetry={() => void refetch()} title="加载媒体库失败" />
      ) : libraries.length === 0 ? (
        <EmptyState
          icon={<FolderTree className="h-6 w-6" strokeWidth={1.6} />}
          title="尚未创建媒体库"
          description="创建电影或剧集媒体库后，可通过可视化目录选择器挂载网盘路径并自动扫描入库。"
          action={
            <Button
              variant="primary"
              icon={<Plus className="h-4 w-4" />}
              onClick={() => {
                setEditingLibrary(null);
                setLibModalOpen(true);
              }}
            >
              创建首个媒体库
            </Button>
          }
        />
      ) : (
        <div className="space-y-4">
          {libraries.map((library) => (
            <LibraryCard
              key={library.id}
              library={library}
              activeTaskByMountId={latestTaskByMountId}
              triggeringMountId={triggeringMountId}
              scanningLibraryId={scanningLibraryId}
              onAddMount={() => setPickerLibrary(library)}
              onScanLibrary={() => void handleScanLibrary(library)}
              onEditLibrary={() => {
                setEditingLibrary(library);
                setLibModalOpen(true);
              }}
              onDeleteLibrary={() => setDeletingLibrary(library)}
              onScanMount={(mount) => void handleScanMount(mount)}
              onEditMountSettings={(mount) => setEditingMountSettings(mount)}
              onUnbindMount={(mount) => setUnbindingMount(mount)}
            />
          ))}
        </div>
      )}

      <LibraryFormModal
        open={libModalOpen}
        editingLibrary={editingLibrary}
        saving={saveLibraryMutation.isPending}
        onClose={() => {
          setLibModalOpen(false);
          setEditingLibrary(null);
        }}
        onSubmit={async (payload, libraryId) => {
          await saveLibraryMutation.mutateAsync({ payload, libraryId });
        }}
      />

      <RemoteDirectoryPickerModal
        open={Boolean(pickerLibrary)}
        libraryName={pickerLibrary?.name ?? ''}
        drives={drives}
        mounting={createMountMutation.isPending}
        onClose={() => setPickerLibrary(null)}
        onConfirm={async (payload) => {
          if (!pickerLibrary) return;
          await createMountMutation.mutateAsync({ libraryId: pickerLibrary.id, payload });
        }}
      />

      <MountSettingsModal
        open={Boolean(editingMountSettings)}
        mount={editingMountSettings}
        saving={updateMountMutation.isPending}
        onClose={() => setEditingMountSettings(null)}
        onSubmit={async (mountId, payload) => {
          await updateMountMutation.mutateAsync({ mountId, payload });
        }}
      />

      <ConfirmDialog
        open={Boolean(deletingLibrary)}
        onClose={() => setDeletingLibrary(null)}
        onConfirm={() => deletingLibrary && deleteLibraryMutation.mutate(deletingLibrary.id)}
        loading={deleteLibraryMutation.isPending}
        title="确认删除媒体库？"
        description={
          deletingLibrary ? (
            <p>
              即将删除媒体库 <span className="font-medium text-ink-primary">{deletingLibrary.name}</span>
              ，其下关联的挂载记录与逻辑条目索引也将移除（不会删除网盘源文件）。
            </p>
          ) : null
        }
      />

      <ConfirmDialog
        open={Boolean(unbindingMount)}
        onClose={() => setUnbindingMount(null)}
        onConfirm={() => unbindingMount && unbindMountMutation.mutate(unbindingMount.id)}
        loading={unbindMountMutation.isPending}
        confirmLabel="确认解绑"
        title="确认解绑远端目录？"
        description={
          unbindingMount ? (
            <p>
              将从媒体库移除挂载路径{' '}
              <span className="font-mono text-ink-primary">{unbindingMount.root_path}</span>
              （所属网盘：{unbindingMount.drive_name}）。网盘上的原始文件不会受到影响。
            </p>
          ) : null
        }
      />
    </div>
  );
}
