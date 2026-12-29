import { useEffect, useState, type FormEvent } from 'react';
import { Clapperboard, Tv } from 'lucide-react';
import type {
  CollectionType,
  LibraryCreateRequest,
  LibraryItem,
  LibraryUpdateRequest,
} from '../../types/admin';
import { cn } from '../../lib/cn';
import { Modal } from '../../components/ui/Modal';
import { Button } from '../../components/ui/Button';
import { Input } from '../../components/ui/Input';

interface LibraryFormModalProps {
  open: boolean;
  editingLibrary: LibraryItem | null;
  saving: boolean;
  onClose: () => void;
  onSubmit: (
    payload: LibraryCreateRequest | LibraryUpdateRequest,
    libraryId?: string,
  ) => Promise<void>;
}

export function LibraryFormModal({
  open,
  editingLibrary,
  saving,
  onClose,
  onSubmit,
}: LibraryFormModalProps) {
  const isEditing = Boolean(editingLibrary);

  const [name, setName] = useState('');
  const [collectionType, setCollectionType] = useState<CollectionType>('movies');
  const [sortOrder, setSortOrder] = useState(0);
  const [nameError, setNameError] = useState<string | undefined>();

  useEffect(() => {
    if (!open) return;
    if (editingLibrary) {
      setName(editingLibrary.name);
      setCollectionType(editingLibrary.collection_type);
      setSortOrder(editingLibrary.sort_order);
    } else {
      setName('');
      setCollectionType('movies');
      setSortOrder(0);
    }
    setNameError(undefined);
  }, [open, editingLibrary]);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const trimmed = name.trim();
    if (!trimmed) {
      setNameError('请输入媒体库名称');
      return;
    }
    setNameError(undefined);

    if (isEditing && editingLibrary) {
      await onSubmit(
        { name: trimmed, sort_order: Number.isFinite(sortOrder) ? sortOrder : 0 },
        editingLibrary.id,
      );
    } else {
      await onSubmit({
        name: trimmed,
        collection_type: collectionType,
        sort_order: Number.isFinite(sortOrder) ? sortOrder : 0,
      });
    }
  };

  return (
    <Modal
      open={open}
      onClose={saving ? () => undefined : onClose}
      title={isEditing ? '编辑媒体库' : '新建媒体库'}
      description="定义 Emby 客户端可见的媒体库视图，可挂载多个网盘目录聚合扫描。"
      size="sm"
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={saving}>
            取消
          </Button>
          <Button type="submit" form="library-form" variant="primary" loading={saving}>
            {isEditing ? '保存修改' : '创建媒体库'}
          </Button>
        </>
      }
    >
      <form id="library-form" noValidate onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
        <Input
          label="媒体库名称"
          required
          data-autofocus
          value={name}
          onChange={(e) => {
            setName(e.target.value);
            if (nameError) setNameError(undefined);
          }}
          placeholder="例如：电影、4K 精选、美剧"
          error={nameError}
        />

        <div className="space-y-2">
          <div className="text-[12.5px] font-medium text-ink-secondary">
            内容类型 {isEditing && <span className="text-[11.5px] text-ink-muted">（创建后不可更改）</span>}
          </div>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            {(
              [
                {
                  type: 'movies' as const,
                  title: '电影 (movies)',
                  desc: '独立影片，自动支持多版本物理源聚合。',
                  icon: Clapperboard,
                },
                {
                  type: 'tvshows' as const,
                  title: '剧集 (tvshows)',
                  desc: '按「剧集 → 季 → 单集」三层结构入库。',
                  icon: Tv,
                },
              ] as const
            ).map((opt) => {
              const Icon = opt.icon;
              const selected = collectionType === opt.type;
              return (
                <button
                  key={opt.type}
                  type="button"
                  disabled={isEditing}
                  onClick={() => setCollectionType(opt.type)}
                  className={cn(
                    'flex flex-col items-start rounded-lg border p-3 text-left transition-colors',
                    selected
                      ? 'border-accent-border bg-accent-soft'
                      : 'border-border-default bg-surface-subtle hover:border-border-strong',
                    isEditing && 'opacity-70',
                  )}
                >
                  <div className="flex items-center gap-2 text-[13px] font-medium text-ink-primary">
                    <Icon
                      className={cn('h-4 w-4', selected ? 'text-accent-text' : 'text-ink-muted')}
                      strokeWidth={1.75}
                    />
                    {opt.title}
                  </div>
                  <p className="mt-1 text-[11.5px] leading-snug text-ink-secondary">
                    {opt.desc}
                  </p>
                </button>
              );
            })}
          </div>
        </div>

        <Input
          label="排序权重"
          type="number"
          mono
          value={sortOrder}
          onChange={(e) => setSortOrder(Number(e.target.value))}
          hint="数值越小，在 Rex / Infuse 首页排列越靠前。"
        />
      </form>
    </Modal>
  );
}
