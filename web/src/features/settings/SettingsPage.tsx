import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CheckCircle2, PlugZap, RotateCcw, Save, Sparkles, XCircle } from 'lucide-react';
import { api, getErrorMessage } from '../../lib/api-client';
import { cn } from '../../lib/cn';
import type {
  ConnectionTestResponse,
  SettingsResponse,
  SettingsUpdateRequest,
  TmdbAuthMode,
} from '../../types/admin';
import { PageHeader } from '../../components/layout/PageHeader';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Card, CardHeader } from '../../components/ui/Card';
import { CopyButton } from '../../components/ui/CopyButton';
import { Input } from '../../components/ui/Input';
import { QueryErrorState } from '../../components/ui/QueryErrorState';
import { SegmentedControl } from '../../components/ui/SegmentedControl';
import { Select } from '../../components/ui/Select';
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
    queryFn: () => api.settings.get(),
  });

  const [serverName, setServerName] = useState('');
  const [enablePublicUsers, setEnablePublicUsers] = useState(true);
  const [ttlMinutes, setTtlMinutes] = useState(20);
  const [mockStreamUrl, setMockStreamUrl] = useState('');

  // Phase 3: TMDB & LLM settings
  const [tmdbEnabled, setTmdbEnabled] = useState(false);
  const [tmdbAuthMode, setTmdbAuthMode] = useState<TmdbAuthMode>('bearer');
  const [tmdbCredential, setTmdbCredential] = useState('');
  const [tmdbLanguage, setTmdbLanguage] = useState('zh-CN');
  const [tmdbFallbackEn, setTmdbFallbackEn] = useState(true);
  const [autoScrapeOnScan, setAutoScrapeOnScan] = useState(false);

  const [llmEnabled, setLlmEnabled] = useState(false);
  const [llmBaseUrl, setLlmBaseUrl] = useState('');
  const [llmApiKey, setLlmApiKey] = useState('');
  const [llmModel, setLlmModel] = useState('gpt-4o-mini');

  const [tmdbTestResult, setTmdbTestResult] = useState<ConnectionTestResponse | null>(null);
  const [llmTestResult, setLlmTestResult] = useState<ConnectionTestResponse | null>(null);

  const [errors, setErrors] = useState<{
    serverName?: string;
    ttl?: string;
    mockStreamUrl?: string;
    tmdbCredential?: string;
    llmBaseUrl?: string;
    llmModel?: string;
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
    (settings: SettingsResponse) => {
      setServerName(settings.server_name);
      setEnablePublicUsers(settings.enable_public_users);
      setTtlMinutes(clampTtlMinutes(settings.redirect_cache_ttl));
      setMockStreamUrl(settings.mock_stream_url);
      setTmdbEnabled(settings.tmdb_enabled);
      setTmdbAuthMode(settings.tmdb_auth_mode);
      setTmdbCredential('');
      setTmdbLanguage(settings.tmdb_language || 'zh-CN');
      setTmdbFallbackEn(settings.tmdb_fallback_en);
      setAutoScrapeOnScan(settings.auto_scrape_on_scan);
      setLlmEnabled(settings.llm_enabled);
      setLlmBaseUrl(settings.llm_base_url);
      setLlmApiKey('');
      setLlmModel(settings.llm_model || 'gpt-4o-mini');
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
      mockStreamUrl !== data.mock_stream_url ||
      tmdbEnabled !== data.tmdb_enabled ||
      tmdbAuthMode !== data.tmdb_auth_mode ||
      tmdbCredential !== '' ||
      tmdbLanguage !== data.tmdb_language ||
      tmdbFallbackEn !== data.tmdb_fallback_en ||
      autoScrapeOnScan !== data.auto_scrape_on_scan ||
      llmEnabled !== data.llm_enabled ||
      llmBaseUrl !== data.llm_base_url ||
      llmApiKey !== '' ||
      llmModel !== data.llm_model
    );
  }, [
    data,
    serverName,
    enablePublicUsers,
    ttlSeconds,
    mockStreamUrl,
    tmdbEnabled,
    tmdbAuthMode,
    tmdbCredential,
    tmdbLanguage,
    tmdbFallbackEn,
    autoScrapeOnScan,
    llmEnabled,
    llmBaseUrl,
    llmApiKey,
    llmModel,
  ]);

  isDirtyRef.current = isDirty;

  useEffect(() => {
    if (!data) return;
    if (!initializedRef.current || !isDirtyRef.current) {
      syncFromServer(data);
      initializedRef.current = true;
    }
  }, [data, syncFromServer]);

  const saveMutation = useMutation({
    mutationFn: (payload: SettingsUpdateRequest) => api.settings.update(payload),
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

  const testTmdbMutation = useMutation({
    mutationFn: () =>
      api.settings.testTmdb({
        auth_mode: tmdbAuthMode,
        credential: tmdbCredential.trim() || null,
        language: tmdbLanguage,
      }),
    onSuccess: (res) => {
      setTmdbTestResult(res);
    },
    onError: (err) => {
      setTmdbTestResult({
        ok: false,
        latency_ms: 0,
        message: getErrorMessage(err, 'TMDB 连接测试失败'),
      });
    },
  });

  const testLlmMutation = useMutation({
    mutationFn: (normalizedBaseUrl: string) =>
      api.settings.testLlm({
        base_url: normalizedBaseUrl,
        api_key: llmApiKey.trim() || null,
        model: llmModel.trim(),
      }),
    onSuccess: (res) => {
      setLlmTestResult(res);
    },
    onError: (err) => {
      setLlmTestResult({
        ok: false,
        latency_ms: 0,
        message: getErrorMessage(err, 'LLM 连接测试失败'),
      });
    },
  });

  const handleReset = () => {
    if (!data) return;
    syncFromServer(data);
    setTmdbTestResult(null);
    setLlmTestResult(null);
  };

  const validateHttpUrl = (raw: string): string | null => {
    try {
      const u = new URL(raw);
      if (u.protocol !== 'http:' && u.protocol !== 'https:') {
        return 'URL 必须以 http:// 或 https:// 开头';
      }
      return null;
    } catch {
      return '请输入有效的 URL 地址';
    }
  };

  const handleTestTmdb = () => {
    if (!tmdbCredential.trim() && !data?.tmdb_has_credential) {
      setErrors((p) => ({ ...p, tmdbCredential: '请先输入 TMDB 凭据后再测试连接' }));
      return;
    }
    setErrors((p) => ({ ...p, tmdbCredential: undefined }));
    testTmdbMutation.mutate();
  };

  const handleTestLlm = () => {
    const trimmedUrl = llmBaseUrl.trim().replace(/\/+$/, '');
    const trimmedModel = llmModel.trim();
    const nextErr: { llmBaseUrl?: string; llmModel?: string } = {};
    if (!trimmedUrl) {
      nextErr.llmBaseUrl = '请输入 API Base URL';
    } else {
      const urlErr = validateHttpUrl(trimmedUrl);
      if (urlErr) nextErr.llmBaseUrl = urlErr;
    }
    if (!trimmedModel) {
      nextErr.llmModel = '请输入 Model 名称';
    }
    if (nextErr.llmBaseUrl || nextErr.llmModel) {
      setErrors((p) => ({ ...p, ...nextErr }));
      return;
    }
    setErrors((p) => ({ ...p, llmBaseUrl: undefined, llmModel: undefined }));
    testLlmMutation.mutate(trimmedUrl);
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (saveMutation.isPending) return;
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
      const urlErr = validateHttpUrl(trimmedUrl);
      if (urlErr) {
        next.mockStreamUrl =
          urlErr === 'URL 必须以 http:// 或 https:// 开头'
            ? '测试流地址必须以 http:// 或 https:// 开头'
            : urlErr;
      }
    }

    if (tmdbEnabled && !tmdbCredential.trim() && !data?.tmdb_has_credential) {
      next.tmdbCredential = '启用 TMDB 刮削时请填写认证凭据';
    }

    const trimmedLlmBaseUrl = llmBaseUrl.trim().replace(/\/+$/, '');
    const trimmedLlmModel = llmModel.trim();
    if (llmEnabled) {
      if (!trimmedLlmBaseUrl) {
        next.llmBaseUrl = '启用 LLM 兜底识别时请填写 API Base URL';
      } else {
        const urlErr = validateHttpUrl(trimmedLlmBaseUrl);
        if (urlErr) next.llmBaseUrl = urlErr;
      }
      if (!trimmedLlmModel) {
        next.llmModel = '启用 LLM 兜底识别时请填写 Model 名称';
      }
    } else if (trimmedLlmBaseUrl) {
      const urlErr = validateHttpUrl(trimmedLlmBaseUrl);
      if (urlErr) next.llmBaseUrl = urlErr;
    }

    setErrors(next);
    if (Object.keys(next).length > 0) return;

    saveMutation.mutate({
      server_name: trimmedName,
      enable_public_users: enablePublicUsers,
      redirect_cache_ttl: ttlSeconds,
      mock_stream_url: trimmedUrl,
      tmdb_enabled: tmdbEnabled,
      tmdb_auth_mode: tmdbAuthMode,
      tmdb_credential: tmdbCredential.trim() ? tmdbCredential.trim() : null,
      tmdb_language: tmdbLanguage,
      tmdb_fallback_en: tmdbFallbackEn,
      auto_scrape_on_scan: autoScrapeOnScan,
      llm_enabled: llmEnabled,
      llm_base_url: trimmedLlmBaseUrl,
      llm_api_key: llmApiKey.trim() ? llmApiKey.trim() : null,
      llm_model: trimmedLlmModel || 'gpt-4o-mini',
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

      {/* Metadata Scraping Section (TMDB & LLM) */}
      <div className="pt-2 space-y-0.5">
        <h2 className="text-[13px] font-semibold text-ink-primary">
          元数据刮削配置（TMDB &amp; LLM）
        </h2>
        <p className="text-[12px] text-ink-muted">
          三层漏斗架构：第一层 NFO / 规则 → 第二层轻量 LLM 兜底 → 第三层 TMDB 官方元数据与代理海报
        </p>
      </div>

      {/* Card 3: TMDB Metadata Scraping */}
      <Card>
        <CardHeader
          title="TMDB 元数据刮削"
          description="对接 TMDB API v3 拉取中文片名、剧情简介、演职员、分级与代理缓存海报。"
          actions={
            tmdbEnabled ? (
              <Badge variant="ok" dot>
                已启用
              </Badge>
            ) : (
              <Badge variant="neutral">未启用</Badge>
            )
          }
        />
        <div className="space-y-4 p-5">
          <Switch
            label="启用 TMDB 元数据刮削"
            description="开启后支持手动/批量刮削，并可在入库扫描后自动补全官方元数据。"
            checked={tmdbEnabled}
            onChange={(val) => {
              setTmdbEnabled(val);
              if (!val && errors.tmdbCredential) {
                setErrors((p) => ({ ...p, tmdbCredential: undefined }));
              }
            }}
          />

          <div
            className={cn(
              'space-y-4 border-t border-border-subtle pt-4 transition-opacity',
              !tmdbEnabled && 'opacity-65',
            )}
          >
            <div className="space-y-1.5">
              <label className="block text-[12.5px] font-medium text-ink-secondary">
                认证方式
              </label>
              <SegmentedControl<TmdbAuthMode>
                ariaLabel="TMDB 认证方式"
                value={tmdbAuthMode}
                onChange={(val) => {
                  setTmdbAuthMode(val);
                  setTmdbTestResult(null);
                }}
                options={[
                  { value: 'bearer', label: 'Read Access Token (推荐)' },
                  { value: 'api_key', label: 'API Key (v3)' },
                ]}
              />
            </div>

            <Input
              type="password"
              mono
              autoComplete="new-password"
              required={tmdbEnabled && !data.tmdb_has_credential}
              label={
                tmdbAuthMode === 'bearer'
                  ? 'TMDB Read Access Token (v4 Bearer)'
                  : 'TMDB API Key (v3)'
              }
              value={tmdbCredential}
              onChange={(e) => {
                setTmdbCredential(e.target.value);
                setTmdbTestResult(null);
                if (errors.tmdbCredential) {
                  setErrors((p) => ({ ...p, tmdbCredential: undefined }));
                }
              }}
              placeholder={
                data.tmdb_has_credential
                  ? `已保存（${data.tmdb_credential_mask || '••••••••'}），留空则保留原密文`
                  : tmdbAuthMode === 'bearer'
                    ? '粘贴 TMDB v4 Read Access Token'
                    : '粘贴 TMDB v3 API Key'
              }
              hint="凭据采用 Fernet 加密存储，接口永不下发明文；留空保存将保留原有密文。"
              error={errors.tmdbCredential}
            />

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <Select
                label="首选元数据语言"
                value={tmdbLanguage}
                onChange={(e) => {
                  setTmdbLanguage(e.target.value);
                  setTmdbTestResult(null);
                }}
                options={[
                  { value: 'zh-CN', label: '简体中文 (zh-CN)' },
                  { value: 'en-US', label: 'English (en-US)' },
                  { value: 'ja-JP', label: '日本語 (ja-JP)' },
                ]}
              />

              <div className="flex items-center sm:pt-5">
                <Switch
                  label="英文简介回退"
                  description="当首选语言暂无剧情简介时，自动回退拉取 en-US 简介补全。"
                  checked={tmdbFallbackEn}
                  onChange={setTmdbFallbackEn}
                />
              </div>
            </div>

            <div className="border-t border-border-subtle pt-4">
              <Switch
                label="扫描入库后自动刮削"
                description="目录扫描新增逻辑条目后自动后台异步排队刮削，不阻塞网盘入库流程。"
                checked={autoScrapeOnScan}
                onChange={setAutoScrapeOnScan}
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3 border-t border-border-subtle pt-4">
            <Button
              variant="secondary"
              size="sm"
              loading={testTmdbMutation.isPending}
              icon={<PlugZap className="h-3.5 w-3.5" strokeWidth={1.75} />}
              onClick={handleTestTmdb}
            >
              测试 TMDB 连接
            </Button>

            {tmdbTestResult && (
              <div
                className={cn(
                  'animate-fade-in flex min-w-0 flex-1 items-center gap-2 rounded-lg border px-3 py-1.5 text-[12px]',
                  tmdbTestResult.ok
                    ? 'border-status-ok-border bg-status-ok-bg text-status-ok-text'
                    : 'border-status-danger-border bg-status-danger-bg text-status-danger-text',
                )}
              >
                {tmdbTestResult.ok ? (
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0" strokeWidth={2} />
                ) : (
                  <XCircle className="h-3.5 w-3.5 shrink-0" strokeWidth={2} />
                )}
                <span className="min-w-0 break-words leading-snug">
                  {tmdbTestResult.ok ? (
                    <>
                      连通正常 ·{' '}
                      <span className="font-mono tabular-nums">
                        {tmdbTestResult.latency_ms}ms
                      </span>
                      {tmdbTestResult.message ? ` · ${tmdbTestResult.message}` : ''}
                    </>
                  ) : (
                    tmdbTestResult.message || 'TMDB 连接测试失败'
                  )}
                </span>
              </div>
            )}
          </div>
        </div>
      </Card>

      {/* Card 4: Lightweight LLM Fallback */}
      <Card>
        <CardHeader
          title="轻量 LLM 兜底识别（OpenAI 兼容）"
          description="兼容 OpenAI Chat Completions 协议（GPT-4o-mini / DeepSeek / Ollama）。"
          actions={
            llmEnabled ? (
              <Badge variant="ok" dot>
                已启用
              </Badge>
            ) : (
              <Badge variant="neutral">可选增强</Badge>
            )
          }
        />
        <div className="space-y-4 p-5">
          <div className="flex items-start gap-2.5 rounded-lg border border-border-subtle bg-surface-subtle px-3.5 py-2.5 text-[12px] leading-relaxed text-ink-secondary">
            <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-accent-text" strokeWidth={1.75} />
            <span>
              <strong className="font-medium text-ink-primary">省 Token 触发机制：</strong>
              仅在第一层 NFO / 文件名规则与 guessit 无法匹配 TMDB 时，按目录粒度调用一次 LLM
              提取标准片名并写入目录级缓存（<code className="font-mono text-[11.5px]">scrape_directory_cache</code>），常规规范命名零 Token 消耗。
            </span>
          </div>

          <Switch
            label="启用 LLM 兜底识别"
            description="对命名不规范、含大量字幕组标签的杂乱目录启用智能片名提取。"
            checked={llmEnabled}
            onChange={(val) => {
              setLlmEnabled(val);
              if (!val) {
                setErrors((p) => ({ ...p, llmBaseUrl: undefined, llmModel: undefined }));
              }
            }}
          />

          <div
            className={cn(
              'space-y-4 border-t border-border-subtle pt-4 transition-opacity',
              !llmEnabled && 'opacity-65',
            )}
          >
            <Input
              mono
              required={llmEnabled}
              label="API Base URL"
              value={llmBaseUrl}
              onChange={(e) => {
                setLlmBaseUrl(e.target.value);
                setLlmTestResult(null);
                if (errors.llmBaseUrl) setErrors((p) => ({ ...p, llmBaseUrl: undefined }));
              }}
              placeholder="https://api.example.com/v1"
              hint="兼容标准 OpenAI /v1 端点，提交前自动去除末尾 /。"
              error={errors.llmBaseUrl}
            />

            <Input
              type="password"
              mono
              autoComplete="new-password"
              label="API Key"
              value={llmApiKey}
              onChange={(e) => {
                setLlmApiKey(e.target.value);
                setLlmTestResult(null);
              }}
              placeholder={
                data.llm_has_api_key
                  ? `已保存（${data.llm_api_key_mask || '••••••••'}），留空则保留原密文`
                  : '输入 API Key（本地 Ollama 可留空）'
              }
              hint="留空保留库内原密文；本地免密 Ollama 场景允许显式留空。"
            />

            <Input
              mono
              required={llmEnabled}
              label="Model 名称"
              value={llmModel}
              onChange={(e) => {
                setLlmModel(e.target.value);
                setLlmTestResult(null);
                if (errors.llmModel) setErrors((p) => ({ ...p, llmModel: undefined }));
              }}
              placeholder="gpt-4o-mini"
              hint="推荐轻量高性价比模型，如 gpt-4o-mini、deepseek-chat。"
              error={errors.llmModel}
            />
          </div>

          <div className="flex flex-wrap items-center gap-3 border-t border-border-subtle pt-4">
            <Button
              variant="secondary"
              size="sm"
              loading={testLlmMutation.isPending}
              icon={<PlugZap className="h-3.5 w-3.5" strokeWidth={1.75} />}
              onClick={handleTestLlm}
            >
              测试 LLM 连接
            </Button>

            {llmTestResult && (
              <div
                className={cn(
                  'animate-fade-in flex min-w-0 flex-1 items-center gap-2 rounded-lg border px-3 py-1.5 text-[12px]',
                  llmTestResult.ok
                    ? 'border-status-ok-border bg-status-ok-bg text-status-ok-text'
                    : 'border-status-danger-border bg-status-danger-bg text-status-danger-text',
                )}
              >
                {llmTestResult.ok ? (
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0" strokeWidth={2} />
                ) : (
                  <XCircle className="h-3.5 w-3.5 shrink-0" strokeWidth={2} />
                )}
                <span className="min-w-0 break-words leading-snug">
                  {llmTestResult.ok ? (
                    <>
                      模型可用 ·{' '}
                      <span className="font-mono tabular-nums">
                        {llmTestResult.latency_ms}ms
                      </span>
                      {llmTestResult.message ? ` · ${llmTestResult.message}` : ''}
                    </>
                  ) : (
                    llmTestResult.message || 'LLM 连接测试失败'
                  )}
                </span>
              </div>
            )}
          </div>
        </div>
      </Card>

      {/* Card 5: Read-only runtime info */}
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
