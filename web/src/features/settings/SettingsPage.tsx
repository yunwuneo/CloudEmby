import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CheckCircle2, PlugZap, RotateCcw, XCircle } from 'lucide-react';
import { api, getErrorMessage } from '../../lib/api-client';
import { cn } from '../../lib/cn';
import type {
  ConnectionTestResponse,
  SettingsResponse,
  SettingsUpdateRequest,
  TmdbAuthMode,
} from '../../types/admin';
import { ViewHeader } from '../../components/layout/ViewHeader';
import { Button } from '../../components/ui/Button';
import { CopyButton } from '../../components/ui/CopyButton';
import { Input } from '../../components/ui/Input';
import { QueryErrorState } from '../../components/ui/QueryErrorState';
import { SegmentedControl } from '../../components/ui/SegmentedControl';
import { Select } from '../../components/ui/Select';
import { Skeleton } from '../../components/ui/Skeleton';
import { Slider } from '../../components/ui/Slider';
import { Switch } from '../../components/ui/Switch';
import { useToast } from '../../components/ui/Toast';
import { ViewTabs } from '../../components/ui/ViewTabs';

type SettingsTab = 'general' | 'scraper' | 'advanced';

const DEFAULT_MOCK_STREAM_URL = '';

const MIN_TTL_MINUTES = 15;
const MAX_TTL_MINUTES = 30;
const MIN_TTL_SECONDS = MIN_TTL_MINUTES * 60;
const MAX_TTL_SECONDS = MAX_TTL_MINUTES * 60;

interface SettingsErrors {
  serverName?: string;
  ttl?: string;
  mockStreamUrl?: string;
  tmdbCredential?: string;
  llmBaseUrl?: string;
  llmModel?: string;
}

function resolveTabParam(raw: string | null): SettingsTab {
  if (raw === 'scraper' || raw === 'advanced') return raw;
  return 'general';
}

function SettingsSkeleton() {
  return (
    <div className="mx-auto w-full max-w-[640px] space-y-6 px-4 py-7 md:px-6">
      <div className="space-y-4">
        <Skeleton className="h-4 w-20" />
        <Skeleton className="h-[34px] w-full" />
        <Skeleton className="h-4 w-3/4" />
        <Skeleton className="h-4 w-2/3" />
      </div>
      <div className="space-y-3 border-t border-border-subtle pt-7">
        <Skeleton className="h-4 w-28" />
        <Skeleton className="h-4 w-64" />
      </div>
    </div>
  );
}

function InlineTestResult({
  result,
  okPrefix,
  fallbackError,
}: {
  result: ConnectionTestResponse;
  okPrefix: string;
  fallbackError: string;
}) {
  return (
    <div
      className={cn(
        'flex min-w-0 items-center gap-1.5 text-[12px] leading-snug',
        result.ok ? 'text-status-ok-text' : 'text-status-danger-text',
      )}
    >
      {result.ok ? (
        <CheckCircle2 className="h-3.5 w-3.5 shrink-0" strokeWidth={1.65} />
      ) : (
        <XCircle className="h-3.5 w-3.5 shrink-0" strokeWidth={1.65} />
      )}
      <span className="min-w-0 break-words">
        {result.ok ? (
          <>
            {okPrefix} · <span className="font-mono tabular-nums">{result.latency_ms}ms</span>
            {result.message ? ` · ${result.message}` : ''}
          </>
        ) : (
          result.message || fallbackError
        )}
      </span>
    </div>
  );
}

export function SettingsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const toast = useToast();

  const activeTab = resolveTabParam(searchParams.get('tab'));

  const setActiveTab = (next: SettingsTab) => {
    const nextParams = new URLSearchParams(searchParams);
    if (next === 'general') {
      nextParams.delete('tab');
    } else {
      nextParams.set('tab', next);
    }
    setSearchParams(nextParams, { replace: true });
  };

  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['settings'],
    queryFn: () => api.settings.get(),
  });

  const [serverName, setServerName] = useState('');
  const [enablePublicUsers, setEnablePublicUsers] = useState(true);
  const [ttlMinutes, setTtlMinutes] = useState(20);
  const [mockStreamUrl, setMockStreamUrl] = useState('');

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

  const [errors, setErrors] = useState<SettingsErrors>({});
  const initializedRef = useRef(false);
  const isDirtyRef = useRef(false);
  const tmdbTestSeqRef = useRef(0);
  const llmTestSeqRef = useRef(0);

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
      (llmEnabled && llmBaseUrl !== data.llm_base_url) ||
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
      tmdbTestSeqRef.current += 1;
      llmTestSeqRef.current += 1;
      syncFromServer(updated);
      queryClient.setQueryData(['settings'], updated);
      void queryClient.invalidateQueries({ queryKey: ['auth-info'] });
      void queryClient.invalidateQueries({ queryKey: ['dashboard'] });
      toast.success('设置已保存');
    },
    onError: (err) => {
      toast.error('保存设置失败', getErrorMessage(err));
    },
  });

  const testTmdbMutation = useMutation({
    mutationFn: ({ seq: _seq }: { seq: number }) =>
      api.settings.testTmdb({
        auth_mode: tmdbAuthMode,
        credential: tmdbCredential.trim() || null,
        language: tmdbLanguage,
      }),
    onSuccess: (res, vars) => {
      if (vars.seq !== tmdbTestSeqRef.current) return;
      setTmdbTestResult(res);
    },
    onError: (err, vars) => {
      if (vars.seq !== tmdbTestSeqRef.current) return;
      setTmdbTestResult({
        ok: false,
        latency_ms: 0,
        message: getErrorMessage(err, 'TMDB 连接测试失败'),
      });
    },
  });

  const testLlmMutation = useMutation({
    mutationFn: ({ normalizedBaseUrl }: { normalizedBaseUrl: string; seq: number }) =>
      api.settings.testLlm({
        base_url: normalizedBaseUrl,
        api_key: llmApiKey.trim() || null,
        model: llmModel.trim(),
      }),
    onSuccess: (res, vars) => {
      if (vars.seq !== llmTestSeqRef.current) return;
      setLlmTestResult(res);
    },
    onError: (err, vars) => {
      if (vars.seq !== llmTestSeqRef.current) return;
      setLlmTestResult({
        ok: false,
        latency_ms: 0,
        message: getErrorMessage(err, 'AI 接口连接测试失败'),
      });
    },
  });

  const handleReset = () => {
    if (!data) return;
    tmdbTestSeqRef.current += 1;
    llmTestSeqRef.current += 1;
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
    const seq = ++tmdbTestSeqRef.current;
    testTmdbMutation.mutate({ seq });
  };

  const handleTestLlm = () => {
    const trimmedUrl = llmBaseUrl.trim().replace(/\/+$/, '');
    const trimmedModel = llmModel.trim();
    const nextErr: Pick<SettingsErrors, 'llmBaseUrl' | 'llmModel'> = {};
    if (!trimmedUrl) {
      nextErr.llmBaseUrl = '请输入接口地址';
    } else {
      const urlErr = validateHttpUrl(trimmedUrl);
      if (urlErr) nextErr.llmBaseUrl = urlErr;
    }
    if (!trimmedModel) {
      nextErr.llmModel = '请输入模型名称';
    }
    if (nextErr.llmBaseUrl || nextErr.llmModel) {
      setErrors((p) => ({ ...p, ...nextErr }));
      return;
    }
    setErrors((p) => ({ ...p, llmBaseUrl: undefined, llmModel: undefined }));
    const seq = ++llmTestSeqRef.current;
    testLlmMutation.mutate({ normalizedBaseUrl: trimmedUrl, seq });
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (!data || !isDirty || saveMutation.isPending) return;

    const next: SettingsErrors = {};
    const trimmedName = serverName.trim();
    if (!trimmedName) {
      next.serverName = '请输入服务器名称';
    }
    if (ttlSeconds < MIN_TTL_SECONDS || ttlSeconds > MAX_TTL_SECONDS) {
      next.ttl = `缓存时长需介于 ${MIN_TTL_MINUTES}–${MAX_TTL_MINUTES} 分钟`;
    }
    const trimmedUrl = mockStreamUrl.trim();
    if (trimmedUrl) {
      const urlErr = validateHttpUrl(trimmedUrl);
      if (urlErr) {
        next.mockStreamUrl =
          urlErr === 'URL 必须以 http:// 或 https:// 开头'
            ? '演示流地址必须以 http:// 或 https:// 开头'
            : urlErr;
      }
    }

    if (tmdbEnabled && !tmdbCredential.trim() && !data.tmdb_has_credential) {
      next.tmdbCredential = '启用 TMDB 元数据时请填写凭据';
    }

    const trimmedLlmBaseUrl = llmBaseUrl.trim().replace(/\/+$/, '');
    const trimmedLlmModel = llmModel.trim();
    if (llmEnabled) {
      if (!trimmedLlmBaseUrl) {
        next.llmBaseUrl = '启用 AI 辅助识别时请填写接口地址';
      } else {
        const urlErr = validateHttpUrl(trimmedLlmBaseUrl);
        if (urlErr) next.llmBaseUrl = urlErr;
      }
      if (!trimmedLlmModel) {
        next.llmModel = '启用 AI 辅助识别时请填写模型名称';
      }
    }

    setErrors(next);
    if (Object.keys(next).length > 0) {
      const generalHasError = Boolean(next.serverName);
      const scraperHasError = Boolean(next.tmdbCredential || next.llmBaseUrl || next.llmModel);
      const advancedHasError = Boolean(next.ttl || next.mockStreamUrl);

      if (generalHasError) {
        setActiveTab('general');
      } else if (scraperHasError) {
        setActiveTab('scraper');
      } else if (advancedHasError) {
        setActiveTab('advanced');
      }
      return;
    }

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
      llm_base_url: llmEnabled ? trimmedLlmBaseUrl : data.llm_base_url,
      llm_api_key: llmApiKey.trim() ? llmApiKey.trim() : null,
      llm_model: trimmedLlmModel || 'gpt-4o-mini',
    });
  };

  const generalHasError = Boolean(errors.serverName);
  const scraperHasError = Boolean(errors.tmdbCredential || errors.llmBaseUrl || errors.llmModel);
  const advancedHasError = Boolean(errors.ttl || errors.mockStreamUrl);

  const playerAddress =
    typeof window !== 'undefined' ? `${window.location.origin}/emby` : '/emby';

  const headerTabs = (
    <ViewTabs<SettingsTab>
      ariaLabel="设置分区"
      value={activeTab}
      onChange={setActiveTab}
      items={[
        { value: 'general', label: '常规', hasError: generalHasError },
        { value: 'scraper', label: '元数据刮削', hasError: scraperHasError },
        { value: 'advanced', label: '高级', hasError: advancedHasError },
      ]}
    />
  );

  const headerActions = (
    <>
      {isDirty && (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          disabled={saveMutation.isPending}
          onClick={handleReset}
        >
          放弃
        </Button>
      )}
      <Button
        type="submit"
        variant="primary"
        size="sm"
        disabled={!data || !isDirty || saveMutation.isPending}
        loading={saveMutation.isPending}
      >
        保存更改
      </Button>
    </>
  );

  const dbLabel = data
    ? data.db_backend.toLowerCase() === 'sqlite'
      ? 'SQLite'
      : data.db_backend.toLowerCase() === 'postgresql'
        ? 'PostgreSQL'
        : data.db_backend
    : '';

  return (
    <form
      noValidate
      onSubmit={handleSubmit}
      className="flex h-full min-h-0 flex-col overflow-hidden"
    >
      <ViewHeader title="设置" tabs={headerTabs} actions={headerActions} />

      <div className="min-h-0 flex-1 overflow-y-auto">
        {isLoading ? (
          <SettingsSkeleton />
        ) : isError || !data ? (
          <QueryErrorState
            error={error}
            onRetry={() => void refetch()}
            title="加载设置失败"
          />
        ) : (
          <div className="mx-auto w-full max-w-[640px] px-4 py-7 md:px-6">
            {activeTab === 'general' && (
              <div>
                <section className="space-y-5">
                  <h2 className="text-[13px] font-semibold text-ink-primary">服务信息</h2>

                  <Input
                    label="服务器名称"
                    required
                    value={serverName}
                    onChange={(e) => {
                      setServerName(e.target.value);
                      if (errors.serverName) {
                        setErrors((p) => ({ ...p, serverName: undefined }));
                      }
                    }}
                    error={errors.serverName}
                  />

                  <dl className="divide-y divide-border-subtle border-t border-border-subtle">
                    <div className="flex flex-col gap-1 py-3 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
                      <dt className="shrink-0 text-[12.5px] text-ink-secondary">服务器 ID</dt>
                      <dd className="flex min-w-0 items-center justify-between gap-2 sm:justify-end">
                        <span className="min-w-0 truncate font-mono text-[12px] text-ink-primary select-all tabular-nums">
                          {data.server_id}
                        </span>
                        <CopyButton
                          value={data.server_id}
                          variant="ghost"
                          size="sm"
                          ariaLabel="复制服务器 ID"
                        />
                      </dd>
                    </div>

                    <div className="flex flex-col gap-1 py-3 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
                      <dt className="shrink-0 text-[12.5px] text-ink-secondary">播放器接入地址</dt>
                      <dd className="flex min-w-0 items-center justify-between gap-2 sm:justify-end">
                        <span className="min-w-0 truncate font-mono text-[12px] text-ink-primary select-all">
                          {playerAddress}
                        </span>
                        <CopyButton
                          value={playerAddress}
                          variant="ghost"
                          size="sm"
                          ariaLabel="复制播放器接入地址"
                        />
                      </dd>
                    </div>
                  </dl>
                </section>

                <section className="mt-7 border-t border-border-subtle pt-7">
                  <h2 className="mb-4 text-[13px] font-semibold text-ink-primary">登录与访问</h2>
                  <Switch
                    label="公开用户列表"
                    description="局域网内方便客户端快速选择账号，公网部署建议关闭。"
                    checked={enablePublicUsers}
                    onChange={setEnablePublicUsers}
                  />
                </section>
              </div>
            )}

            {activeTab === 'scraper' && (
              <div>
                <section className="space-y-5">
                  <Switch
                    label="TMDB 元数据"
                    description="自动获取片名、简介、评分与海报封面。"
                    checked={tmdbEnabled}
                    onChange={(val) => {
                      setTmdbEnabled(val);
                      if (!val && errors.tmdbCredential) {
                        setErrors((p) => ({ ...p, tmdbCredential: undefined }));
                      }
                    }}
                  />

                  {tmdbEnabled && (
                    <div className="space-y-4 pt-1">
                      <div className="space-y-1.5">
                        <div className="text-[12.5px] font-medium text-ink-secondary">
                          鉴权方式
                        </div>
                        <SegmentedControl<TmdbAuthMode>
                          ariaLabel="TMDB 鉴权方式"
                          value={tmdbAuthMode}
                          onChange={(val) => {
                            tmdbTestSeqRef.current += 1;
                            setTmdbAuthMode(val);
                            setTmdbTestResult(null);
                          }}
                          options={[
                            { value: 'bearer', label: 'Read Access Token' },
                            { value: 'api_key', label: 'API Key' },
                          ]}
                        />
                      </div>

                      <Input
                        type="password"
                        mono
                        autoComplete="new-password"
                        required={!data.tmdb_has_credential}
                        label={
                          tmdbAuthMode === 'bearer' ? 'Read Access Token' : 'API Key'
                        }
                        value={tmdbCredential}
                        onChange={(e) => {
                          tmdbTestSeqRef.current += 1;
                          setTmdbCredential(e.target.value);
                          setTmdbTestResult(null);
                          if (errors.tmdbCredential) {
                            setErrors((p) => ({ ...p, tmdbCredential: undefined }));
                          }
                        }}
                        placeholder={
                          data.tmdb_has_credential
                            ? `已保存（${data.tmdb_credential_mask || '••••••••'}），留空保持不变`
                            : tmdbAuthMode === 'bearer'
                              ? '输入 Read Access Token'
                              : '输入 API Key'
                        }
                        error={errors.tmdbCredential}
                      />

                      <Select
                        label="首选语言"
                        value={tmdbLanguage}
                        onChange={(e) => {
                          tmdbTestSeqRef.current += 1;
                          setTmdbLanguage(e.target.value);
                          setTmdbTestResult(null);
                        }}
                        options={[
                          { value: 'zh-CN', label: '简体中文 (zh-CN)' },
                          { value: 'en-US', label: 'English (en-US)' },
                          { value: 'ja-JP', label: '日本語 (ja-JP)' },
                        ]}
                      />

                      <div className="space-y-4 border-t border-border-subtle pt-4">
                        <Switch
                          label="英文简介回退"
                          description="首选语言缺少简介时使用英文补全。"
                          checked={tmdbFallbackEn}
                          onChange={setTmdbFallbackEn}
                        />
                        <Switch
                          label="扫描后自动补全元数据"
                          description="新增影片入库后在后台自动匹配信息。"
                          checked={autoScrapeOnScan}
                          onChange={setAutoScrapeOnScan}
                        />
                      </div>

                      <div className="flex flex-wrap items-center gap-3 pt-1">
                        <Button
                          variant="secondary"
                          size="sm"
                          loading={testTmdbMutation.isPending}
                          icon={<PlugZap className="h-3.5 w-3.5" strokeWidth={1.65} />}
                          onClick={handleTestTmdb}
                        >
                          测试连接
                        </Button>
                        {tmdbTestResult && (
                          <InlineTestResult
                            result={tmdbTestResult}
                            okPrefix="连通正常"
                            fallbackError="连接失败"
                          />
                        )}
                      </div>
                    </div>
                  )}
                </section>

                <section className="mt-7 space-y-5 border-t border-border-subtle pt-7">
                  <Switch
                    label="AI 辅助识别"
                    description="仅在文件名无法匹配时按目录调用一次。"
                    checked={llmEnabled}
                    onChange={(val) => {
                      setLlmEnabled(val);
                      if (!val) {
                        setErrors((p) => ({
                          ...p,
                          llmBaseUrl: undefined,
                          llmModel: undefined,
                        }));
                      }
                    }}
                  />

                  {llmEnabled && (
                    <div className="space-y-4 pt-1">
                      <Input
                        mono
                        required
                        label="接口地址"
                        value={llmBaseUrl}
                        onChange={(e) => {
                          llmTestSeqRef.current += 1;
                          setLlmBaseUrl(e.target.value);
                          setLlmTestResult(null);
                          if (errors.llmBaseUrl) {
                            setErrors((p) => ({ ...p, llmBaseUrl: undefined }));
                          }
                        }}
                        placeholder="https://api.example.com/v1"
                        hint="兼容 OpenAI 格式接口。"
                        error={errors.llmBaseUrl}
                      />

                      <Input
                        type="password"
                        mono
                        autoComplete="new-password"
                        label="API Key"
                        value={llmApiKey}
                        onChange={(e) => {
                          llmTestSeqRef.current += 1;
                          setLlmApiKey(e.target.value);
                          setLlmTestResult(null);
                        }}
                        placeholder={
                          data.llm_has_api_key
                            ? `已保存（${data.llm_api_key_mask || '••••••••'}），留空保持不变`
                            : '本地免密服务可留空'
                        }
                      />

                      <Input
                        mono
                        required
                        label="模型名称"
                        value={llmModel}
                        onChange={(e) => {
                          llmTestSeqRef.current += 1;
                          setLlmModel(e.target.value);
                          setLlmTestResult(null);
                          if (errors.llmModel) {
                            setErrors((p) => ({ ...p, llmModel: undefined }));
                          }
                        }}
                        placeholder="gpt-4o-mini"
                        error={errors.llmModel}
                      />

                      <div className="flex flex-wrap items-center gap-3 pt-1">
                        <Button
                          variant="secondary"
                          size="sm"
                          loading={testLlmMutation.isPending}
                          icon={<PlugZap className="h-3.5 w-3.5" strokeWidth={1.65} />}
                          onClick={handleTestLlm}
                        >
                          测试连接
                        </Button>
                        {llmTestResult && (
                          <InlineTestResult
                            result={llmTestResult}
                            okPrefix="模型可用"
                            fallbackError="连接失败"
                          />
                        )}
                      </div>
                    </div>
                  )}
                </section>
              </div>
            )}

            {activeTab === 'advanced' && (
              <div>
                <section className="space-y-4">
                  <h2 className="text-[13px] font-semibold text-ink-primary">播放缓存</h2>
                  <Slider
                    label="直链缓存时长"
                    value={ttlMinutes}
                    min={MIN_TTL_MINUTES}
                    max={MAX_TTL_MINUTES}
                    step={1}
                    unit="分钟"
                    hint="范围 15–30 分钟，兼顾播放响应与链接有效期。"
                    error={errors.ttl}
                    onChange={(val) => {
                      setTtlMinutes(val);
                      if (errors.ttl) setErrors((p) => ({ ...p, ttl: undefined }));
                    }}
                  />
                </section>

                <section className="mt-7 space-y-3 border-t border-border-subtle pt-7">
                  <div className="flex items-center justify-between gap-2">
                    <h2 className="text-[13px] font-semibold text-ink-primary">演示源</h2>
                    <Button
                      variant="ghost"
                      size="xs"
                      icon={<RotateCcw className="h-3 w-3" strokeWidth={1.65} />}
                      onClick={() => {
                        setMockStreamUrl(DEFAULT_MOCK_STREAM_URL);
                        setErrors((p) => ({ ...p, mockStreamUrl: undefined }));
                      }}
                    >
                      恢复默认
                    </Button>
                  </div>
                  <Input
                    label="内置演示流地址"
                    mono
                    value={mockStreamUrl}
                    onChange={(e) => {
                      setMockStreamUrl(e.target.value);
                      if (errors.mockStreamUrl) {
                        setErrors((p) => ({ ...p, mockStreamUrl: undefined }));
                      }
                    }}
                    placeholder="留空使用内置演示视频"
                    hint="填入 http(s):// 地址可覆盖默认演示流。"
                    error={errors.mockStreamUrl}
                  />
                </section>

                <section className="mt-7 space-y-3 border-t border-border-subtle pt-7">
                  <h2 className="text-[13px] font-semibold text-ink-primary">运行信息</h2>
                  <dl className="divide-y divide-border-subtle border-y border-border-subtle">
                    <div className="flex flex-col gap-0.5 py-2.5 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
                      <dt className="shrink-0 text-[12.5px] text-ink-secondary">服务版本</dt>
                      <dd className="font-mono text-[12px] text-ink-primary tabular-nums sm:text-right">
                        v{data.version}
                      </dd>
                    </div>
                    <div className="flex flex-col gap-0.5 py-2.5 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
                      <dt className="shrink-0 text-[12.5px] text-ink-secondary">数据库类型</dt>
                      <dd className="font-mono text-[12px] text-ink-primary sm:text-right">
                        {dbLabel}
                      </dd>
                    </div>
                    <div className="flex flex-col gap-0.5 py-2.5 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
                      <dt className="shrink-0 text-[12.5px] text-ink-secondary">数据库位置</dt>
                      <dd className="min-w-0 break-all font-mono text-[12px] text-ink-secondary sm:text-right">
                        {data.database_location}
                      </dd>
                    </div>
                    <div className="flex flex-col gap-0.5 py-2.5 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
                      <dt className="shrink-0 text-[12.5px] text-ink-secondary">数据目录</dt>
                      <dd className="min-w-0 break-all font-mono text-[12px] text-ink-secondary sm:text-right">
                        {data.data_dir}
                      </dd>
                    </div>
                    <div className="flex flex-col gap-0.5 py-2.5 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
                      <dt className="shrink-0 text-[12.5px] text-ink-secondary">缓存目录</dt>
                      <dd className="min-w-0 break-all font-mono text-[12px] text-ink-secondary sm:text-right">
                        {data.cache_dir}
                      </dd>
                    </div>
                  </dl>
                </section>
              </div>
            )}
          </div>
        )}
      </div>
    </form>
  );
}
