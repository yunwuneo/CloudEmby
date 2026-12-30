import { useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Film, FolderClosed, Plus, Tv } from 'lucide-react';
import { ApiError, api, getErrorMessage } from '../../lib/api-client';
import { cn } from '../../lib/cn';
import type {
  LibraryCreateRequest,
  LibraryItem,
  LibraryListResponse,
  LibraryUpdateRequest,
  MountCreateRequest,
  MountItem,
  MountUpdateRequest,
  ScanMode,
  ScanTaskItem,
  ScrapeTaskItem,
  ScrapeTaskListResponse,
} from '../../types/admin';
import { ViewHeader } from '../../components/layout/ViewHeader';
import { Button } from '../../components/ui/Button';
import { ConfirmDialog } from '../../components/ui/ConfirmDialog';
import { EmptyState } from '../../components/ui/EmptyState';
import { QueryErrorState } from '../../components/ui/QueryErrorState';
import { Skeleton } from '../../components/ui/Skeleton';
import { StatusDot } from '../../components/ui/StatusDot';
import { useToast } from '../../components/ui/Toast';
import { LibraryDetailPane } from './LibraryDetailPane';
import { LibraryFormModal } from './LibraryFormModal';
import { LibraryListPane, isLibraryActive } from './LibraryListPane';
import { MountSettingsModal } from './MountSettingsModal';
import { RemoteDirectoryPickerModal } from './RemoteDirectoryPickerModal';

export function LibrariesPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const toast = useToast();

  const [libModalOpen, setLibModalOpen] = useState(false);
  const [editingLibrary, setEditingLibrary] = useState<LibraryItem | null>(null);
  const [deletingLibrary, setDeletingLibrary] = useState<LibraryItem | null>(null);

  const [pickerLibrary, setPickerLibrary] = useState<LibraryItem | null>(null);
  const [editingMountSettings, setEditingMountSettings] = useState<MountItem | null>(null);
  const [unbindingMount, setUnbindingMount] = useState<MountItem | null>(null);

  const [triggeringMountIds, setTriggeringMountIds] = useState<Set<string>>(() => new Set());
  const [scanningLibraryIds, setScanningLibraryIds] = useState<Set<string>>(() => new Set());
  const [scrapingLibraryIds, setScrapingLibraryIds] = useState<Set<string>>(() => new Set());

  const prevActiveIdsRef = useRef<Set<string>>(new Set());
  const prevActiveScrapeIdsRef = useRef<Set<string>>(new Set());
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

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

  const { data: scrapeTasksData, dataUpdatedAt: scrapeTasksUpdatedAt } = useQuery({
    queryKey: ['scrape-tasks'],
    queryFn: () => api.scrapeTasks.list({ active_only: true }),
    refetchInterval: (query) => {
      const items = query.state.data?.items ?? [];
      const hasActive = items.some((t) => t.status === 'pending' || t.status === 'running');
      return hasActive ? 1500 : false;
    },
  });

  const libraries = librariesData?.items ?? [];
  const drives = drivesData?.items ?? [];

  const requestedId = searchParams.get('id');
  const selectedLibrary = useMemo(() => {
    if (libraries.length === 0) return null;
    if (requestedId) {
      const match = libraries.find((lib) => lib.id === requestedId);
      if (match) return match;
    }
    return libraries[0];
  }, [libraries, requestedId]);

  const selectLibrary = (id: string) => {
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.set('id', id);
        return next;
      },
      { replace: true },
    );
  };

  const activeScrapeTaskByLibraryId = useMemo(() => {
    const map = new Map<string, ScrapeTaskItem>();
    for (const task of scrapeTasksData?.items ?? []) {
      if (task.status === 'pending' || task.status === 'running') {
        if (!map.has(task.library_id)) {
          map.set(task.library_id, task);
        }
      }
    }
    return map;
  }, [scrapeTasksData?.items]);

  const latestTaskByMountId = useMemo(() => {
    const map = new Map<string, ScanTaskItem>();
    for (const task of scanTasksData?.items ?? []) {
      if (!task.library_mount_id) continue;
      if (!map.has(task.library_mount_id)) {
        map.set(task.library_mount_id, task);
      }
    }
    return map;
  }, [scanTasksData?.items]);

  // Detect active -> terminal scan transitions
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
              `「${finished.library_name ?? '媒体库'}」同步完成`,
              `新增 ${finished.added_files} · 更新 ${finished.updated_files}${skipPart}`,
            );
          } else if (finished.status === 'failed') {
            toast.error(
              `「${finished.library_name ?? '媒体库'}」同步失败`,
              finished.error_message ?? '可展开目录行查看失败原因',
            );
          }
        }
      }
    }

    if (anyFinished) {
      void queryClient.invalidateQueries({ queryKey: ['libraries'] });
      void queryClient.invalidateQueries({ queryKey: ['media'] });
      void queryClient.invalidateQueries({ queryKey: ['dashboard'] });
      void queryClient.invalidateQueries({ queryKey: ['scrape-tasks'] });
    }

    prevActiveIdsRef.current = currentActive;
  }, [scanTasksData?.items, queryClient, toast]);

  // Detect active -> terminal scrape transitions
  useEffect(() => {
    const tasks = scrapeTasksData?.items ?? [];
    const currentActive = new Set<string>();
    for (const task of tasks) {
      if (task.status === 'pending' || task.status === 'running') {
        currentActive.add(task.id);
      }
    }

    const finishedIds: string[] = [];
    for (const prevId of prevActiveScrapeIdsRef.current) {
      if (!currentActive.has(prevId)) {
        finishedIds.push(prevId);
      }
    }

    prevActiveScrapeIdsRef.current = currentActive;

    if (finishedIds.length === 0) return;

    void (async () => {
      const results = await Promise.all(
        finishedIds.map((id) => api.scrapeTasks.get(id).catch(() => null)),
      );
      if (!mountedRef.current) return;

      for (const task of results) {
        if (!task) continue;
        const libName = task.library_name ?? '媒体库';
        if (task.status === 'succeeded') {
          if (task.failed_items > 0) {
            toast.warning(
              `「${libName}」识别完成`,
              `成功 ${task.succeeded_items} 项，失败 ${task.failed_items} 项（前往「片库」筛选失败项可手动匹配）`,
            );
          } else {
            toast.success(
              `「${libName}」元数据识别完成`,
              `成功 ${task.succeeded_items} 项，跳过锁定 ${task.skipped_locked_items} 项`,
            );
          }
        } else if (task.status === 'failed') {
          toast.error(
            `「${libName}」元数据识别失败`,
            task.error_message ?? '请检查设置中的 TMDB 配置与网络连通性',
          );
        }
      }

      void queryClient.invalidateQueries({ queryKey: ['libraries'] });
      void queryClient.invalidateQueries({ queryKey: ['media'] });
      void queryClient.invalidateQueries({ queryKey: ['media-detail'] });
      void queryClient.invalidateQueries({ queryKey: ['dashboard'] });
    })();
  }, [scrapeTasksData?.items, scrapeTasksUpdatedAt, queryClient, toast]);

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
      if (!vars.libraryId) {
        selectLibrary(saved.id);
      }
      invalidateAll();
      toast.success(vars.libraryId ? '媒体库已更新' : '媒体库已创建', saved.name);
    },
    onError: (err) => {
      toast.error('保存媒体库失败', getErrorMessage(err));
    },
  });

  const deleteLibraryMutation = useMutation({
    mutationFn: (id: string) => api.libraries.delete(id),
    onSuccess: (_, deletedId) => {
      const name = deletingLibrary?.name ?? '';
      setDeletingLibrary(null);
      queryClient.setQueryData<LibraryListResponse>(['libraries'], (old) =>
        old ? { ...old, items: old.items.filter((lib) => lib.id !== deletedId) } : old,
      );
      if (requestedId === deletedId) {
        setSearchParams(
          (prev) => {
            const next = new URLSearchParams(prev);
            next.delete('id');
            return next;
          },
          { replace: true },
        );
      }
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
      toast.success('已添加目录', `${mount.drive_name} · ${mount.root_path}`);
    },
    onError: (err) => {
      toast.error('添加目录失败', getErrorMessage(err));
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
      toast.success('扫描策略已更新', mount.root_path);
    },
    onError: (err) => {
      toast.error('更新扫描策略失败', getErrorMessage(err));
    },
  });

  const unbindMountMutation = useMutation({
    mutationFn: (mountId: string) => api.libraries.deleteMount(mountId),
    onSuccess: () => {
      const path = unbindingMount?.root_path ?? '';
      setUnbindingMount(null);
      invalidateAll();
      void queryClient.invalidateQueries({ queryKey: ['drives'] });
      toast.success('已移除目录', path);
    },
    onError: (err) => {
      toast.error('移除目录失败', getErrorMessage(err));
    },
  });

  const handleScanMount = async (mount: MountItem, scanMode?: ScanMode) => {
    setTriggeringMountIds((prev) => {
      const next = new Set(prev);
      next.add(mount.id);
      return next;
    });
    try {
      const task = await api.libraries.triggerMountScan(
        mount.id,
        scanMode ? { scan_mode: scanMode } : undefined,
      );
      prevActiveIdsRef.current.add(task.id);
      toast.info(
        scanMode === 'full' ? '已启动全量扫描' : '已启动扫描',
        `${mount.drive_name} · ${mount.root_path}`,
      );
      await queryClient.invalidateQueries({ queryKey: ['scan-tasks'] });
      await queryClient.invalidateQueries({ queryKey: ['libraries'] });
    } catch (err) {
      toast.error('启动扫描失败', getErrorMessage(err));
    } finally {
      setTriggeringMountIds((prev) => {
        const next = new Set(prev);
        next.delete(mount.id);
        return next;
      });
    }
  };

  const handleScanLibrary = async (library: LibraryItem, scanMode?: ScanMode) => {
    setScanningLibraryIds((prev) => {
      const next = new Set(prev);
      next.add(library.id);
      return next;
    });
    try {
      const res = await api.libraries.triggerLibraryScan(
        library.id,
        scanMode ? { scan_mode: scanMode } : undefined,
      );
      for (const task of res.tasks) {
        prevActiveIdsRef.current.add(task.id);
      }
      if (res.tasks.length === 0) {
        toast.warning('没有可扫描的目录（网盘可能已停用或正在同步中）');
      } else {
        toast.info(
          scanMode === 'full'
            ? `已启动「${library.name}」全量扫描`
            : `已启动「${library.name}」扫描`,
          `共 ${res.tasks.length} 个目录任务`,
        );
      }
      await queryClient.invalidateQueries({ queryKey: ['scan-tasks'] });
      await queryClient.invalidateQueries({ queryKey: ['libraries'] });
    } catch (err) {
      toast.error('启动扫描失败', getErrorMessage(err));
    } finally {
      setScanningLibraryIds((prev) => {
        const next = new Set(prev);
        next.delete(library.id);
        return next;
      });
    }
  };

  const handleScrapeLibrary = async (library: LibraryItem, force = false) => {
    setScrapingLibraryIds((prev) => {
      const next = new Set(prev);
      next.add(library.id);
      return next;
    });
    try {
      const task = await api.libraries.triggerScrape(
        library.id,
        force ? { force: true } : undefined,
      );
      if (task.status === 'pending' || task.status === 'running') {
        prevActiveScrapeIdsRef.current.add(task.id);
        queryClient.setQueryData<ScrapeTaskListResponse>(['scrape-tasks'], (old) => {
          const existing = old?.items ?? [];
          if (existing.some((t) => t.id === task.id)) {
            return {
              items: existing.map((t) => (t.id === task.id ? task : t)),
            };
          }
          return { items: [task, ...existing] };
        });
        toast.info(
          force ? `已启动「${library.name}」强制重新识别` : `已启动「${library.name}」元数据识别`,
          task.total_items > 0 ? `待处理 ${task.total_items} 项` : '正在后台准备任务…',
        );
        await queryClient.invalidateQueries({ queryKey: ['scrape-tasks'] });
      } else if (task.status === 'succeeded') {
        if (task.failed_items > 0) {
          toast.warning(
            `「${library.name}」识别完成`,
            `成功 ${task.succeeded_items} 项，失败 ${task.failed_items} 项（前往「片库」筛选失败项可手动匹配）`,
          );
        } else {
          toast.success(
            `「${library.name}」元数据识别完成`,
            `成功 ${task.succeeded_items} 项，跳过锁定 ${task.skipped_locked_items} 项`,
          );
        }
        void queryClient.invalidateQueries({ queryKey: ['libraries'] });
        void queryClient.invalidateQueries({ queryKey: ['media'] });
        void queryClient.invalidateQueries({ queryKey: ['media-detail'] });
        void queryClient.invalidateQueries({ queryKey: ['dashboard'] });
      } else if (task.status === 'failed') {
        toast.error(
          `「${library.name}」元数据识别失败`,
          task.error_message ?? '请检查设置中的 TMDB 配置与网络连通性',
        );
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 400) {
        toast.warning('尚未启用 TMDB，请先前往「设置」完成配置', err.detail);
      } else {
        if (err instanceof ApiError && err.status === 409) {
          void queryClient.invalidateQueries({ queryKey: ['scrape-tasks'] });
        }
        toast.error('启动识别失败', getErrorMessage(err));
      }
    } finally {
      setScrapingLibraryIds((prev) => {
        const next = new Set(prev);
        next.delete(library.id);
        return next;
      });
    }
  };

  const openCreateModal = () => {
    setEditingLibrary(null);
    setLibModalOpen(true);
  };

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden">
      <ViewHeader
        title="媒体库"
        count={!isLoading && !isError ? libraries.length : undefined}
        actions={
          <Button
            variant="primary"
            size="sm"
            icon={<Plus className="h-3.5 w-3.5" strokeWidth={1.65} />}
            onClick={openCreateModal}
          >
            新建媒体库
          </Button>
        }
      />

      {isLoading ? (
        <div className="flex min-h-0 flex-1 overflow-hidden">
          <div className="hidden w-[248px] shrink-0 space-y-2 border-r border-border-subtle p-3 md:block">
            <Skeleton className="h-12 w-full" />
            <Skeleton className="h-12 w-full" />
            <Skeleton className="h-12 w-full" />
          </div>
          <div className="flex-1 space-y-3 p-6">
            <Skeleton className="h-8 w-48" />
            <Skeleton className="h-14 w-full" />
            <Skeleton className="h-14 w-full" />
          </div>
        </div>
      ) : isError ? (
        <div className="flex min-h-0 flex-1 items-center justify-center overflow-y-auto">
          <QueryErrorState error={error} onRetry={() => void refetch()} title="加载媒体库失败" />
        </div>
      ) : libraries.length === 0 ? (
        <div className="flex min-h-0 flex-1 items-center justify-center overflow-y-auto">
          <EmptyState
            icon={<FolderClosed className="h-6 w-6" strokeWidth={1.65} />}
            title="还没有媒体库"
            description="创建电影或剧集媒体库后，添加网盘目录即可自动同步。"
            action={
              <Button
                variant="secondary"
                size="sm"
                icon={<Plus className="h-3.5 w-3.5" strokeWidth={1.65} />}
                onClick={openCreateModal}
              >
                新建媒体库
              </Button>
            }
          />
        </div>
      ) : (
        <>
          {/* Mobile horizontal library selector strip */}
          <nav
            aria-label="切换媒体库"
            className="flex h-[42px] shrink-0 items-center gap-1.5 overflow-x-auto border-b border-border-subtle px-4 md:hidden"
          >
            {libraries.map((library) => {
              const selected = library.id === selectedLibrary?.id;
              const active = isLibraryActive(
                library,
                latestTaskByMountId,
                activeScrapeTaskByLibraryId,
              );
              const Icon = library.collection_type === 'movies' ? Film : Tv;

              return (
                <button
                  key={library.id}
                  type="button"
                  aria-current={selected ? 'true' : undefined}
                  onClick={() => selectLibrary(library.id)}
                  className={cn(
                    'inline-flex h-[28px] shrink-0 items-center gap-1.5 rounded-md px-2.5 text-[12.5px] whitespace-nowrap transition-colors',
                    selected
                      ? 'bg-surface-active font-medium text-ink-primary'
                      : 'text-ink-secondary hover:bg-surface-hover hover:text-ink-primary',
                  )}
                >
                  <Icon
                    className={cn('h-3.5 w-3.5 shrink-0', selected ? 'text-accent-text' : 'text-ink-muted')}
                    strokeWidth={1.65}
                    aria-hidden="true"
                  />
                  <span>{library.name}</span>
                  {active && <StatusDot tone="accent" pulse />}
                </button>
              );
            })}
          </nav>

          {/* Desktop Master-Detail split workbench */}
          <div className="flex min-h-0 flex-1 overflow-hidden">
            <LibraryListPane
              libraries={libraries}
              selectedLibraryId={selectedLibrary?.id ?? null}
              latestTaskByMountId={latestTaskByMountId}
              activeScrapeTaskByLibraryId={activeScrapeTaskByLibraryId}
              onSelect={selectLibrary}
            />
            {selectedLibrary && (
              <LibraryDetailPane
                library={selectedLibrary}
                latestTaskByMountId={latestTaskByMountId}
                activeScrapeTask={activeScrapeTaskByLibraryId.get(selectedLibrary.id) ?? null}
                triggeringMountIds={triggeringMountIds}
                scanningLibraryIds={scanningLibraryIds}
                scrapingLibraryIds={scrapingLibraryIds}
                onAddMount={() => setPickerLibrary(selectedLibrary)}
                onScanLibrary={(scanMode) => void handleScanLibrary(selectedLibrary, scanMode)}
                onScrapeLibrary={(force) => void handleScrapeLibrary(selectedLibrary, force)}
                onEditLibrary={() => {
                  setEditingLibrary(selectedLibrary);
                  setLibModalOpen(true);
                }}
                onDeleteLibrary={() => setDeletingLibrary(selectedLibrary)}
                onScanMount={(mount, scanMode) => void handleScanMount(mount, scanMode)}
                onEditMountSettings={(mount) => setEditingMountSettings(mount)}
                onUnbindMount={(mount) => setUnbindingMount(mount)}
              />
            )}
          </div>
        </>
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
        title="删除媒体库？"
        description={
          deletingLibrary ? (
            <p>
              即将删除媒体库{' '}
              <span className="font-medium text-ink-primary">{deletingLibrary.name}</span>
              ，其目录关联与片库索引将一并移除，不会删除网盘中的原始文件。
            </p>
          ) : null
        }
      />

      <ConfirmDialog
        open={Boolean(unbindingMount)}
        onClose={() => setUnbindingMount(null)}
        onConfirm={() => unbindingMount && unbindMountMutation.mutate(unbindingMount.id)}
        loading={unbindMountMutation.isPending}
        confirmLabel="确认移除"
        title="移除此目录？"
        description={
          unbindingMount ? (
            <p>
              将从媒体库移除目录{' '}
              <span className="font-mono text-ink-primary">{unbindingMount.root_path}</span>
              （{unbindingMount.drive_name}），网盘上的原始文件不受影响。
            </p>
          ) : null
        }
      />
    </div>
  );
}
