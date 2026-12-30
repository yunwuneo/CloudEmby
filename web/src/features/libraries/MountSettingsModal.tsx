import { useEffect, useState, type FormEvent } from 'react';
import { formatDateTime } from '../../lib/format';
import type { MountItem, MountUpdateRequest, ScanIntervalMinutes, ScanMode } from '../../types/admin';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Modal } from '../../components/ui/Modal';
import { SegmentedControl } from '../../components/ui/SegmentedControl';
import { Select } from '../../components/ui/Select';
import { SCAN_INTERVAL_OPTIONS, SCAN_MODE_OPTIONS } from './scanStrategy';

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
  const isBaidu = mount?.drive_type === 'baidu_netdisk';
  const isOpenList = mount?.drive_type === 'openlist';
  const providerLabel = isOpenList
    ? 'OpenList'
    : isBaidu
      ? '百度网盘'
      : is115
        ? '115 开放平台'
        : 'Mock';

  return (
    <Modal
      open={open}
      onClose={saving ? () => undefined : onClose}
      size="sm"
      title="挂载扫描策略"
      description="配置该挂载目录的默认扫描模式与定时自动扫描周期。"
      footer={
        <div className="flex w-full items-center justify-end gap-2">
          <Button variant="secondary" onClick={onClose} disabled={saving}>
            取消
          </Button>
          <Button
            type="submit"
            form="mount-settings-form"
            variant="primary"
            loading={saving}
          >
            保存策略
          </Button>
        </div>
      }
    >
      {mount && (
        <form id="mount-settings-form" onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
          {/* Read-only mount summary */}
          <div className="space-y-1.5 rounded-lg border border-border-subtle bg-surface-subtle px-3 py-2.5">
            <div className="flex items-center gap-2">
              <Badge variant={isOpenList || isBaidu ? 'info' : is115 ? 'accent' : 'mono'}>
                {providerLabel}
              </Badge>
              <span className="truncate text-[13px] font-medium text-ink-primary">
                {mount.drive_name}
              </span>
            </div>
            <div className="font-mono text-[12px] text-ink-secondary break-all">
              {mount.root_path}
              {is115 && (
                <span className="ml-1.5 text-[11px] text-ink-muted">
                  (CID: {mount.root_external_id})
                </span>
              )}
            </div>
          </div>

          {/* Scan mode */}
          <div className="space-y-2">
            <div className="text-[12.5px] font-medium text-ink-secondary">默认扫描模式</div>
            <SegmentedControl<ScanMode>
              ariaLabel="默认扫描模式"
              value={scanMode}
              onChange={setScanMode}
              options={SCAN_MODE_OPTIONS}
            />
            <div className="rounded-lg border border-border-subtle bg-surface-subtle/50 px-3 py-2 text-[12px] leading-relaxed text-ink-secondary">
              {scanMode === 'incremental'
                ? '依据目录修改时间（remote_mtime）跳过未变动目录与未变更文件，显著降低 115 / OpenList 接口限流风险（推荐日常使用）。'
                : '忽略目录跳过缓存，完整递归遍历该挂载下全部目录与文件，适用于排查漏扫或目录元信息异常。'}
            </div>
          </div>

          {/* Scheduled interval */}
          <div className="space-y-1.5">
            <Select
              label="定时自动扫描周期"
              value={String(scanInterval)}
              onChange={(e) => setScanInterval(Number(e.target.value) as ScanIntervalMinutes)}
              options={SCAN_INTERVAL_OPTIONS}
            />
            {scanInterval > 0 && (
              <p className="font-mono text-[11.5px] text-ink-muted tabular-nums">
                {mount.next_scheduled_scan_at && scanInterval === mount.scan_interval_minutes
                  ? `下次预计扫描：${formatDateTime(mount.next_scheduled_scan_at)}`
                  : '保存策略后将立即重算下次定时扫描时间'}
              </p>
            )}
          </div>
        </form>
      )}
    </Modal>
  );
}
