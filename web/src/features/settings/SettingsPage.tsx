import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { RotateCcw, Save } from 'lucide-react';
import { apiRequest, getErrorMessage } from '../../lib/api-client';
import type { SettingsItem, SettingsUpdateRequest } from '../../types/admin';
import { PageHeader } from '../../components/layout/PageHeader';
import { Button } from '../../components/ui/Button';
import { Card, CardHeader } from '../../components/ui/Card';
import { CopyButton } from '../../components/ui/CopyButton';
import { Input } from '../../components/ui/Input';
import { QueryErrorState } from '../../components/ui/QueryErrorState';
import { Skeleton } from '../../components/ui/Skeleton';
import { Slider } from '../../components/ui/Slider';
import { Switch } from '../../components/ui/Switch';
import { useToast } from '../../components/ui/Toast';

const DEFAULT_MOCK_STREAM_URL = '';

const MIN_TTL_MINUTES = 15;
const MAX_TTL_MINUTES = 30;
const MIN_TTL_SECONDS = MIN_TTL_MINUTES * 60;
const MAX_TTL_SECONDS = MAX_TTL_MINUTES * 60;

export function SettingsPage() {
  const queryClient = useQueryClient();
  const toast = useToast();

  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['settings'],
    queryFn: () => apiRequest<SettingsItem>('/api/admin/settings'),
  });

  const [serverName, setServerName] = useState('');
  const [enablePublicUsers, setEnablePublicUsers] = useState(true);
  const [ttlMinutes, setTtlMinutes] = useState(20);
  const [mockStreamUrl, setMockStreamUrl] = useState('');
  const [errors, setErrors] = useState<{
    serverName?: string;
    ttl?: string;
    mockStreamUrl?: string;
  }>({});
  const initializedRef = useRef(false);
  const isDirtyRef = useRef(false);

  const clampTtlMinutes = useCallback((seconds: number) => {
    return Math.min(
      MAX_TTL_MINUTES,
      Math.max(MIN_TTL_MINUTES, Math.round(seconds / 60)),
    );
  }, []);

  const syncFromServer = useCallback(
    (settings: SettingsItem) => {
      setServerName(settings.server_name);
      setEnablePublicUsers(settings.enable_public_users);
      setTtlMinutes(clampTtlMinutes(settings.redirect_cache_ttl));
      setMockStreamUrl(settings.mock_stream_url);
      setErrors({});
    },
    [clampTtlMinutes],
  );

  const ttlSeconds = Math.round(ttlMinutes * 60);

  const isDirty = useMemo(() => {
    if (!data) return false;
    return (
      serverName !== data.server_name ||
      enablePublicUsers !== data.enable_public_users ||
      ttlSeconds !== data.redirect_cache_ttl ||
      mockStreamUrl !== data.mock_stream_url
    );
  }, [data, serverName, enablePublicUsers, ttlSeconds, mockStreamUrl]);

  isDirtyRef.current = isDirty;

  useEffect(() => {
    if (!data) return;
    if (!initializedRef.current || !isDirtyRef.current) {
      syncFromServer(data);
      initializedRef.current = true;
    }
  }, [data, syncFromServer]);

  const saveMutation = useMutation({
    mutationFn: (payload: SettingsUpdateRequest) =>
      apiRequest<SettingsItem>('/api/admin/settings', {
        method: 'PUT',
        body: payload,
      }),
    onSuccess: (updated) => {
      syncFromServer(updated);
      queryClient.setQueryData(['settings'], updated);
      void queryClient.invalidateQueries({ queryKey: ['auth-info'] });
      void queryClient.invalidateQueries({ queryKey: ['dashboard'] });
      toast.success('系统设置已保存');
    },
    onError: (err) => {
      toast.error('保存设置失败', getErrorMessage(err));
    },
  });

  const handleReset = () => {
    if (!data) return;
    syncFromServer(data);
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    const next: typeof errors = {};
    const trimmedName = serverName.trim();
    if (!trimmedName) {
      next.serverName = '请输入服务器名称';
    }
    if (ttlSeconds < MIN_TTL_SECONDS || ttlSeconds > MAX_TTL_SECONDS) {
      next.ttl = `TTL 必须介于 ${MIN_TTL_MINUTES}–${MAX_TTL_MINUTES} 分钟（${MIN_TTL_SECONDS}–${MAX_TTL_SECONDS} 秒）`;
    }
    const trimmedUrl = mockStreamUrl.trim();
    if (trimmedUrl) {
      try {
        const u = new URL(trimmedUrl);
        if (u.protocol !== 'http:' && u.protocol !== 'https:') {
          next.mockStreamUrl = '测试流地址必须以 http:// 或 https:// 开头';
        }
      } catch {
        next.mockStreamUrl = '请输入有效的 URL 地址';
      }
    }
    setErrors(next);
    if (Object.keys(next).length > 0) return;

    saveMutation.mutate({
      server_name: trimmedName,
      enable_public_users: enablePublicUsers,
      redirect_cache_ttl: ttlSeconds,
      mock_stream_url: trimmedUrl,
    });
  };

  if (isLoading) {
    return (
      <div className="max-w-[780px] space-y-5">
        <Skeleton className="h-12 w-64" />
        <Skeleton className="h-[220px] rounded-xl" />
        <Skeleton className="h-[220px] rounded-xl" />
        <Skeleton className="h-[180px] rounded-xl" />
      </div>
    );
  }

  if (isError || !data) {
    return (
      <QueryErrorState
        error={error}
        onRetry={() => void refetch()}
        title="加载系统设置失败"
      />
    );
  }

  const dbLabel =
    data.db_backend.toLowerCase() === 'sqlite'
      ? 'SQLite (aiosqlite · WAL)'
      : data.db_backend.toLowerCase() === 'postgresql'
        ? 'PostgreSQL (asyncpg)'
        : data.db_backend;

  return (
    <form noValidate onSubmit={handleSubmit} className="max-w-[780px] space-y-5 pb-20">
      <PageHeader
        title="系统设置"
        description="管理 Emby 服务身份、302 直链缓存策略与运行环境参数。"
      />

      {/* Card 1: Identity & Access */}
      <Card>
        <CardHeader title="Emby 服务身份与访问控制" />
        <div className="space-y-4 p-5">
          <Input
            label="服务器名称"
            required
            value={serverName}
            onChange={(e) => {
              setServerName(e.target.value);
              if (errors.serverName) setErrors((p) => ({ ...p, serverName: undefined }));
            }}
            hint="用于 Emby 客户端服务器列表及本控制台登录页标题显示。"
            error={errors.serverName}
          />

          <div className="space-y-1.5">
            <label className="block text-[12.5px] font-medium text-ink-secondary">
              服务器唯一标识（ServerId）
            </label>
            <div className="flex items-center gap-2">
              <input
                type="text"
                readOnly
                value={data.server_id}
                aria-label="ServerId"
                className="h-[36px] flex-1 rounded-md border border-border-default bg-surface-subtle px-3 font-mono text-[12px] text-ink-secondary select-all"
              />
              <CopyButton value={data.server_id} size="md" label="复制" ariaLabel="复制 ServerId" />
            </div>
            <p className="text-[12px] text-ink-muted">
              首次启动生成并持久化，变更将导致 Rex / Infuse 识别为全新服务器。
            </p>
          </div>

          <div className="border-t border-border-subtle pt-4">
            <Switch
              label="允许公开用户列表"
              description="控制 /Users/Public 接口是否返回用户清单。局域网内开启方便客户端点选；公网部署强烈建议关闭。"
              checked={enablePublicUsers}
              onChange={setEnablePublicUsers}
            />
          </div>
        </div>
      </Card>

      {/* Card 2: 302 cache & Mock stream */}
      <Card>
        <CardHeader title="302 播放与直链缓存策略" />
        <div className="space-y-4 p-5">
          <Slider
            label="302 直链缓存 TTL"
            value={ttlMinutes}
            min={MIN_TTL_MINUTES}
            max={MAX_TTL_MINUTES}
            step={1}
            unit="分钟"
            extraMeta={`${ttlSeconds} 秒（强约束 900–1800s）`}
            hint="换取的网盘直链将在内存中按上述 TTL 缓存，建议保持 15–30 分钟以兼顾命中率与直链有效期。"
            error={errors.ttl}
            onChange={(val) => {
              setTtlMinutes(val);
              if (errors.ttl) setErrors((p) => ({ ...p, ttl: undefined }));
            }}
          />

          <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 rounded-lg border border-border-subtle bg-surface-subtle px-3.5 py-2.5 text-[12px] text-ink-secondary">
            <span>
              UA 原样透传：<strong className="font-medium text-status-ok-text">已启用</strong>
            </span>
            <span className="text-ink-disabled">·</span>
            <span>
              缓存键：<code className="font-mono text-[11.5px] text-ink-primary">(DriveId, FileId, User-Agent)</code>
            </span>
            <span className="text-ink-disabled">·</span>
            <span>防击穿：Singleflight 并发合并</span>
          </div>

          <div className="border-t border-border-subtle pt-4 space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <label
                htmlFor="mock-stream-url"
                className="text-[12.5px] font-medium text-ink-secondary"
              >
                Mock 测试流直链 URL
              </label>
              <button
                type="button"
                onClick={() => {
                  setMockStreamUrl(DEFAULT_MOCK_STREAM_URL);
                  setErrors((p) => ({ ...p, mockStreamUrl: undefined }));
                }}
                className="inline-flex items-center gap-1 text-[11.5px] font-medium text-accent-text hover:underline"
              >
                <RotateCcw className="h-3 w-3" strokeWidth={1.85} />
                恢复默认
              </button>
            </div>
            <Input
              id="mock-stream-url"
              mono
              value={mockStreamUrl}
              onChange={(e) => {
                setMockStreamUrl(e.target.value);
                if (errors.mockStreamUrl) setErrors((p) => ({ ...p, mockStreamUrl: undefined }));
              }}
              placeholder="留空默认使用本机内置 Mock 视频 /mock-media/*"
              hint="留空时默认使用本机内置 Mock 视频 /mock-media/*，填入 http(s):// 可覆盖为自定义直链。"
              error={errors.mockStreamUrl}
            />
          </div>
        </div>
      </Card>

      {/* Card 3: Read-only runtime info */}
      <Card>
        <CardHeader title="运行环境与持久化存储" description="只读观测信息，变更需通过环境变量或配置文件重启生效。" />
        <dl className="grid grid-cols-1 gap-x-6 gap-y-3.5 p-5 sm:grid-cols-2">
          <div className="space-y-0.5">
            <dt className="text-[11.5px] font-medium text-ink-muted">服务版本</dt>
            <dd className="font-mono text-[12.5px] text-ink-primary">v{data.version}</dd>
          </div>
          <div className="space-y-0.5">
            <dt className="text-[11.5px] font-medium text-ink-muted">数据库后端</dt>
            <dd className="font-mono text-[12.5px] text-ink-primary">{dbLabel}</dd>
          </div>
          <div className="space-y-0.5">
            <dt className="text-[11.5px] font-medium text-ink-muted">数据库位置</dt>
            <dd className="break-all font-mono text-[12px] text-ink-secondary">
              {data.database_location}
            </dd>
          </div>
          <div className="space-y-0.5">
            <dt className="text-[11.5px] font-medium text-ink-muted">数据根目录</dt>
            <dd className="break-all font-mono text-[12px] text-ink-secondary">{data.data_dir}</dd>
          </div>
          <div className="space-y-0.5">
            <dt className="text-[11.5px] font-medium text-ink-muted">代理缓存目录（海报 / 字幕）</dt>
            <dd className="break-all font-mono text-[12px] text-ink-secondary">{data.cache_dir}</dd>
          </div>
          <div className="space-y-0.5">
            <dt className="text-[11.5px] font-medium text-ink-muted">Emby 协议入口</dt>
            <dd className="font-mono text-[12px] text-ink-secondary">
              /emby/* 与根路径白名单别名
            </dd>
          </div>
        </dl>
      </Card>

      {/* Dirty-state sticky save bar */}
      {isDirty && (
        <div className="animate-modal-in sticky bottom-4 z-10 flex items-center justify-between gap-3 rounded-xl border border-accent-border bg-surface-elevated/95 px-4 py-3 shadow-md backdrop-blur-sm">
          <span className="text-[13px] font-medium text-ink-primary">
            检测到未保存的设置更改
          </span>
          <div className="flex items-center gap-2">
            <Button
              variant="ghost"
              size="sm"
              disabled={saveMutation.isPending}
              onClick={handleReset}
            >
              放弃修改
            </Button>
            <Button
              type="submit"
              variant="primary"
              size="sm"
              loading={saveMutation.isPending}
              icon={<Save className="h-3.5 w-3.5" strokeWidth={1.75} />}
            >
              保存设置
            </Button>
          </div>
        </div>
      )}
    </form>
  );
}
