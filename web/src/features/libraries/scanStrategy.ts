import type { SelectOption } from '../../components/ui/Select';
import type { DriveProviderType, ScanIntervalMinutes, ScanMode } from '../../types/admin';

export const SCAN_MODE_OPTIONS: { value: ScanMode; label: string }[] = [
  { value: 'incremental', label: '增量' },
  { value: 'full', label: '全量' },
];

export const SCAN_MODE_DESCRIPTIONS: Record<ScanMode, string> = {
  incremental: '增量（仅检查变动目录）',
  full: '全量（检查全部目录）',
};

export const SCAN_INTERVAL_OPTIONS: SelectOption[] = [
  { value: '0', label: '仅手动' },
  { value: '15', label: '每 15 分钟' },
  { value: '30', label: '每 30 分钟' },
  { value: '60', label: '每 1 小时' },
  { value: '360', label: '每 6 小时' },
  { value: '1440', label: '每 24 小时' },
];

const SHORT_INTERVAL_LABELS: Record<ScanIntervalMinutes, string> = {
  0: '仅手动',
  15: '每 15m',
  30: '每 30m',
  60: '每 1h',
  360: '每 6h',
  1440: '每 24h',
};

export function formatScanIntervalShort(minutes: ScanIntervalMinutes): string {
  return SHORT_INTERVAL_LABELS[minutes] ?? `每 ${minutes}m`;
}

export function formatDriveProviderLabel(type: DriveProviderType): string {
  switch (type) {
    case 'openlist':
      return 'OpenList';
    case '115_open':
      return '115 网盘';
    case 'baidu_netdisk':
      return '百度网盘';
    case 'mock':
    default:
      return '演示源';
  }
}
