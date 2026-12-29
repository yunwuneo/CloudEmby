import { Clapperboard, FolderPlus, Pencil, ScanSearch, Trash2, Tv } from 'lucide-react';
import type { LibraryItem, MountItem, ScanTaskItem } from '../../types/admin';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import {
  Table,
  TableBody,
  TableContainer,
  TableHead,
  TableHeaderCell,
} from '../../components/ui/Table';
import { MountRow } from './MountRow';

interface LibraryCardProps {
  library: LibraryItem;
  activeTaskByMountId: Map<string, ScanTaskItem>;
  triggeringMountId: string | null;
  scanningLibraryId: string | null;
  onAddMount: () => void;
  onScanLibrary: () => void;
  onEditLibrary: () => void;
  onDeleteLibrary: () => void;
  onScanMount: (mount: MountItem) => void;
  onEditMountSettings: (mount: MountItem) => void;
  onUnbindMount: (mount: MountItem) => void;
}

export function LibraryCard({
  library,
  activeTaskByMountId,
  triggeringMountId,
  scanningLibraryId,
  onAddMount,
  onScanLibrary,
  onEditLibrary,
  onDeleteLibrary,
  onScanMount,
  onEditMountSettings,
  onUnbindMount,
}: LibraryCardProps) {
  const isMovie = library.collection_type === 'movies';
  const Icon = isMovie ? Clapperboard : Tv;
  const anyMountRunning = library.mounts.some((m) => {
    const task = activeTaskByMountId.get(m.id) ?? m.latest_scan;
    return task?.status === 'pending' || task?.status === 'running';
  });
  const libraryBusy = scanningLibraryId === library.id || anyMountRunning;

  return (
    <Card className="overflow-hidden">
      {/* Header */}
      <div className="flex flex-col gap-3 border-b border-border-subtle px-5 py-3.5 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex min-w-0 items-center gap-3">
          <span className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-border-default bg-surface-subtle text-accent-text">
            <Icon className="h-4 w-4" strokeWidth={1.75} />
          </span>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="truncate text-[14.5px] font-semibold text-ink-primary">
                {library.name}
              </h3>
              <Badge variant="mono">{library.collection_type}</Badge>
              <span className="font-mono text-[11px] text-ink-muted tabular-nums">
                #{library.sort_order}
              </span>
            </div>
            <p className="mt-0.5 text-[12px] text-ink-muted tabular-nums">
              {library.mounts.length} 个挂载 · {library.item_count} 个逻辑条目 · {library.file_count} 个物理文件
            </p>
          </div>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-1.5">
          <Button
            variant="secondary"
            size="sm"
            icon={<FolderPlus className="h-3.5 w-3.5" strokeWidth={1.75} />}
            onClick={onAddMount}
          >
            挂载目录
          </Button>
          <Button
            variant="secondary"
            size="sm"
            loading={libraryBusy}
            disabled={library.mounts.length === 0}
            icon={<ScanSearch className="h-3.5 w-3.5" strokeWidth={1.75} />}
            onClick={onScanLibrary}
          >
            扫描此库
          </Button>
          <Button
            variant="ghost"
            size="icon-sm"
            title="编辑媒体库"
            aria-label={`编辑媒体库 ${library.name}`}
            onClick={onEditLibrary}
          >
            <Pencil className="h-3.5 w-3.5" strokeWidth={1.75} />
          </Button>
          <Button
            variant="ghost"
            size="icon-sm"
            title="删除媒体库"
            aria-label={`删除媒体库 ${library.name}`}
            className="hover:bg-status-danger-bg hover:text-status-danger-text"
            onClick={onDeleteLibrary}
          >
            <Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} />
          </Button>
        </div>
      </div>

      {/* Mounts */}
      {library.mounts.length === 0 ? (
        <div className="flex flex-col items-center justify-center gap-2 px-5 py-7 text-center">
          <p className="text-[12.5px] text-ink-muted">尚未绑定网盘远端目录</p>
          <Button
            variant="secondary"
            size="sm"
            icon={<FolderPlus className="h-3.5 w-3.5" strokeWidth={1.75} />}
            onClick={onAddMount}
          >
            浏览并挂载远端目录
          </Button>
        </div>
      ) : (
        <TableContainer>
          <Table>
            <TableHead>
              <tr>
                <TableHeaderCell>所属网盘</TableHeaderCell>
                <TableHeaderCell>远端路径</TableHeaderCell>
                <TableHeaderCell>扫描策略</TableHeaderCell>
                <TableHeaderCell>扫描状态与进度</TableHeaderCell>
                <TableHeaderCell className="text-right">操作</TableHeaderCell>
              </tr>
            </TableHead>
            <TableBody>
              {library.mounts.map((mount) => (
                <MountRow
                  key={mount.id}
                  mount={mount}
                  activeTask={activeTaskByMountId.get(mount.id) ?? null}
                  triggering={triggeringMountId === mount.id}
                  onScan={() => onScanMount(mount)}
                  onEditSettings={() => onEditMountSettings(mount)}
                  onUnbind={() => onUnbindMount(mount)}
                />
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      )}
    </Card>
  );
}
