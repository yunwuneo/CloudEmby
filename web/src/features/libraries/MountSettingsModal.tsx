import { useEffect, useState, type FormEvent } from 'react';
import { Folder } from 'lucide-react';
import { formatDateTime } from '../../lib/format';
import type { MountItem, MountUpdateRequest, ScanIntervalMinutes, ScanMode } from '../../types/admin';
import { Button } from '../../components/ui/Button';
import { Modal } from '../../components/ui/Modal';
import { SegmentedControl } from '../../components/ui/SegmentedControl';
import { Select } from '../../components/ui/Select';
import {
  SCAN_INTERVAL_OPTIONS,
  SCAN_MODE_DESCRIPTIONS,
  SCAN_MODE_OPTIONS,
} from './scanStrategy';

interface MountSettingsModalProps {
  open: boolean;
  mount: MountItem | null;
  saving: boolean;
  onClose: () => void;
  onSubmit: (mountId: string, payload: MountUpdateRequest) => Promise<void>;
}

export function MountSettingsModal({
  open,
  mount,
  saving,
  onClose,
  onSubmit,
}: MountSettingsModalProps) {
  const [scanMode, setScanMode] = useState<ScanMode>('incremental');
  const [scanInterval, setScanInterval] = useState<ScanIntervalMinutes>(0);

  useEffect(() => {
    if (!open || !mount) return;
    setScanMode(mount.scan_mode ?? 'incremental');
    setScanInterval(mount.scan_interval_minutes ?? 0);
  }, [open, mount]);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!mount) return;
    await onSubmit(mount.id, {
      scan_mode: scanMode,
      scan_interval_minutes: scanInterval,
    });
  };

  const is115 = mount?.drive_type === '115_open';

  return (
    <Modal
      open={open}
      onClose={saving ? () => undefined : onClose}
      size="sm"
      title="扫描策略"
      footer={
        <>
          <Button variant="ghost" size="sm" onClick={onClose} disabled={saving}>
            取消
          </Button>
          <Button
            type="submit"
            form="mount-settings-form"
            variant="primary"
            size="sm"
            loading={saving}
          >
            保存
          </Button>
        </>
      }
    >
      {mount && (
        <form id="mount-settings-form" onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
          <div className="flex items-start gap-2.5 border-b border-border-subtle pb-3.5">
            <Folder
              className="mt-0.5 h-4 w-4 shrink-0 text-ink-muted"
              strokeWidth={1.65}
              aria-hidden="true"
            />
            <div className="min-w-0 flex-1">
              <div
                title={
                  is115 ? `${mount.root_path} (CID: ${mount.root_external_id})` : mount.root_path
                }
                className="truncate font-mono text-[12.5px] font-medium text-ink-primary"
              >
                {mount.root_path}
              </div>
              <div className="mt-0.5 text-[12px] text-ink-muted">{mount.drive_name}</div>
            </div>
          </div>

          <div className="space-y-2">
            <div className="text-[12.5px] font-medium text-ink-secondary">扫描模式</div>
            <SegmentedControl<ScanMode>
              ariaLabel="扫描模式"
              value={scanMode}
              onChange={setScanMode}
              options={SCAN_MODE_OPTIONS}
            />
            <p className="text-[12px] leading-snug text-ink-muted">
              {SCAN_MODE_DESCRIPTIONS[scanMode]}
            </p>
          </div>

          <div className="space-y-1.5">
            <Select
              label="定时自动扫描"
              value={String(scanInterval)}
              onChange={(e) => setScanInterval(Number(e.target.value) as ScanIntervalMinutes)}
              options={SCAN_INTERVAL_OPTIONS}
            />
            {scanInterval > 0 && (
              <p className="text-[12px] text-ink-muted tabular-nums">
                {mount.next_scheduled_scan_at && scanInterval === mount.scan_interval_minutes
                  ? `下次预计同步：${formatDateTime(mount.next_scheduled_scan_at)}`
                  : '保存后将自动计算下次同步时间。'}
              </p>
            )}
          </div>
        </form>
      )}
    </Modal>
  );
}
