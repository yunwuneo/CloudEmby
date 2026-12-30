import {
  Cloud,
  HardDrive,
  MoreHorizontal,
  PlugZap,
  Power,
  QrCode,
  Settings2,
  Trash2,
} from 'lucide-react';
import type { DriveItem, DriveProviderType, DriveTestResponse } from '../../types/admin';
import { DropdownMenu, type DropdownMenuEntry } from '../../components/ui/DropdownMenu';
import { Button } from '../../components/ui/Button';
import { ListRow } from '../../components/ui/List';
import { StatusDot, type StatusDotTone } from '../../components/ui/StatusDot';

export function getProviderLabel(type: DriveProviderType): string {
  switch (type) {
    case 'openlist':
      return 'OpenList';
    case '115_open':
      return '115 网盘';
    case 'baidu_netdisk':
      return '百度网盘';
    case 'mock':
      return '演示源';
  }
}

export function formatTokenExpiry(expiresAt: string | null | undefined): string {
  if (!expiresAt) return '长期有效';
  const ts = Date.parse(expiresAt);
  if (Number.isNaN(ts)) return '—';
  const diffMs = ts - Date.now();
  if (diffMs <= 0) return '已过期';
  const diffHours = diffMs / (1000 * 60 * 60);
  if (diffHours < 24) return '不足 1 天';
  return `剩余 ${Math.ceil(diffHours / 24)} 天`;
}

function getDriveRowStatus(
  drive: DriveItem,
  testing: boolean,
  testResult?: DriveTestResponse,
): { tone: StatusDotTone; pulse?: boolean; label: string; title?: string } {
  if (testing) {
    return { tone: 'accent', pulse: true, label: '测试中…' };
  }
  if (testResult) {
    if (testResult.ok) {
      return {
        tone: 'ok',
        label: `正常 · ${testResult.latency_ms}ms`,
        title: testResult.message || undefined,
      };
    }
    return {
      tone: 'danger',
      label: '连接失败',
      title: testResult.message || '连接测试失败',
    };
  }

  const isOAuth = drive.provider_type === '115_open' || drive.provider_type === 'baidu_netdisk';
  if (!drive.is_enabled) {
    return { tone: 'muted', label: '已停用' };
  }
  if (isOAuth && drive.auth_status === 'reauth_required') {
    return { tone: 'danger', label: '需重新授权' };
  }
  if (isOAuth && drive.auth_status === 'expiring_soon') {
    return { tone: 'warn', label: '即将过期' };
  }
  return { tone: 'ok', label: '已启用' };
}

interface DriveRowProps {
  drive: DriveItem;
  testing: boolean;
  toggling: boolean;
  testResult?: DriveTestResponse;
  onOpen: () => void;
  onTest: () => void;
  onToggle: (enabled: boolean) => void;
  onReauth: () => void;
  onEdit: () => void;
  onDelete: () => void;
}

export function DriveRow({
  drive,
  testing,
  toggling,
  testResult,
  onOpen,
  onTest,
  onToggle,
  onReauth,
  onEdit,
  onDelete,
}: DriveRowProps) {
  const isMock = drive.provider_type === 'mock';
  const isCloud = drive.provider_type === '115_open' || drive.provider_type === 'baidu_netdisk';
  const status = getDriveRowStatus(drive, testing, testResult);

  const menuItems: DropdownMenuEntry[] = [
    {
      id: 'test',
      label: '测试连接',
      icon: <PlugZap className="h-3.5 w-3.5" strokeWidth={1.65} />,
      disabled: testing,
      onSelect: onTest,
    },
  ];

  if (isCloud) {
    menuItems.push({
      id: 'reauth',
      label: '重新扫码授权',
      icon: <QrCode className="h-3.5 w-3.5" strokeWidth={1.65} />,
      onSelect: onReauth,
    });
  }

  if (!isMock) {
    menuItems.push(
      {
        id: 'toggle',
        label: drive.is_enabled ? '停用' : '启用',
        icon: <Power className="h-3.5 w-3.5" strokeWidth={1.65} />,
        disabled: toggling,
        onSelect: () => onToggle(!drive.is_enabled),
      },
      {
        id: 'edit',
        label: '编辑配置',
        icon: <Settings2 className="h-3.5 w-3.5" strokeWidth={1.65} />,
        onSelect: onEdit,
      },
      { type: 'divider' },
      {
        id: 'delete',
        label: '删除网盘',
        icon: <Trash2 className="h-3.5 w-3.5" strokeWidth={1.65} />,
        danger: true,
        onSelect: onDelete,
      },
    );
  }

  return (
    <ListRow onClick={onOpen} className="min-h-[58px] py-2.5">
      {/* Column 1: Icon + Name + Provider */}
      <div className="flex min-w-0 flex-1 items-center gap-3">
        <span
          aria-hidden="true"
          className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-surface-subtle text-ink-secondary"
        >
          {isCloud ? (
            <Cloud className="h-4 w-4" strokeWidth={1.65} />
          ) : (
            <HardDrive className="h-4 w-4" strokeWidth={1.65} />
          )}
        </span>

        <div className="min-w-0">
          <div className="truncate text-[13.5px] leading-[20px] font-medium text-ink-primary">
            {drive.name}
          </div>
          <div className="flex items-center gap-2 text-[12px] leading-[16px] text-ink-muted">
            <span className="truncate">{getProviderLabel(drive.provider_type)}</span>
            <span className="inline-flex items-center sm:hidden">
              <StatusDot
                tone={status.tone}
                pulse={status.pulse}
                label={status.label}
                title={status.title}
                labelClassName="text-[12px] leading-[16px] tabular-nums"
              />
            </span>
          </div>
        </div>
      </div>

      {/* Column 2: Status */}
      <div className="hidden w-[132px] shrink-0 items-center sm:flex">
        <StatusDot
          tone={status.tone}
          pulse={status.pulse}
          label={status.label}
          title={status.title}
          labelClassName="tabular-nums"
        />
      </div>

      {/* Column 3: Mount count */}
      <span className="w-[72px] shrink-0 whitespace-nowrap text-right text-[12.5px] text-ink-muted tabular-nums">
        {drive.mount_count} 个目录
      </span>

      {/* Trailing menu */}
      <div className="shrink-0">
        <DropdownMenu
          align="end"
          items={menuItems}
          renderTrigger={(triggerProps) => (
            <Button
              {...triggerProps}
              variant="ghost"
              size="icon-sm"
              aria-label={`管理 ${drive.name}`}
              title="更多操作"
            >
              <MoreHorizontal className="h-4 w-4" strokeWidth={1.65} />
            </Button>
          )}
        />
      </div>
    </ListRow>
  );
}
