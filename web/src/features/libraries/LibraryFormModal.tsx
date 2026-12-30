import { useEffect, useState, type FormEvent } from 'react';
import { Film, Tv } from 'lucide-react';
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

    const normalizedSortOrder = Number.isFinite(sortOrder) ? Math.trunc(sortOrder) : 0;

    if (isEditing && editingLibrary) {
      await onSubmit(
        { name: trimmed, sort_order: normalizedSortOrder },
        editingLibrary.id,
      );
    } else {
      await onSubmit({
        name: trimmed,
        collection_type: collectionType,
        sort_order: normalizedSortOrder,
      });
    }
  };

  return (
    <Modal
      open={open}
      onClose={saving ? () => undefined : onClose}
      title={isEditing ? '编辑媒体库' : '新建媒体库'}
      size="sm"
      footer={
        <>
          <Button variant="ghost" size="sm" onClick={onClose} disabled={saving}>
            取消
          </Button>
          <Button type="submit" form="library-form" variant="primary" size="sm" loading={saving}>
            {isEditing ? '保存' : '创建'}
          </Button>
        </>
      }
    >
      <form id="library-form" noValidate onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
        <Input
          label="名称"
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
            内容类型
            {isEditing && <span className="ml-1.5 text-[11.5px] font-normal text-ink-muted">不可更改</span>}
          </div>
          <div className="grid grid-cols-2 gap-2">
            {(
              [
                { type: 'movies' as const, title: '电影', icon: Film },
                { type: 'tvshows' as const, title: '剧集', icon: Tv },
              ] as const
            ).map((opt) => {
              const Icon = opt.icon;
              const selected = collectionType === opt.type;
              return (
                <button
                  key={opt.type}
                  type="button"
                  disabled={isEditing}
                  aria-pressed={selected}
                  onClick={() => setCollectionType(opt.type)}
                  className={cn(
                    'flex items-center gap-2 rounded-md border px-3 py-2.5 text-left text-[13px] transition-colors',
                    selected
                      ? 'border-border-strong bg-surface-active font-medium text-ink-primary'
                      : 'border-border-default bg-surface-subtle text-ink-secondary hover:border-border-strong hover:text-ink-primary',
                    isEditing && 'opacity-65',
                  )}
                >
                  <Icon
                    className={cn('h-4 w-4 shrink-0', selected ? 'text-accent-text' : 'text-ink-muted')}
                    strokeWidth={1.65}
                    aria-hidden="true"
                  />
                  <span>{opt.title}</span>
                </button>
              );
            })}
          </div>
        </div>

        <Input
          label="排序权重"
          type="number"
          step={1}
          mono
          value={sortOrder}
          onChange={(e) => setSortOrder(Number(e.target.value))}
          hint="数值越小，在播放器中排列越靠前。"
        />
      </form>
    </Modal>
  );
}
