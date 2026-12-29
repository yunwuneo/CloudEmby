import { useEffect, useState, type FormEvent } from 'react';
import { Navigate, useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { AlertCircle } from 'lucide-react';
import { apiRequest, getErrorMessage } from '../../lib/api-client';
import type { AuthInfoResponse } from '../../types/admin';
import { useAuth } from '../../app/providers';
import { BrandMark } from '../../components/layout/BrandMark';
import { ThemeToggle } from '../../components/layout/ThemeToggle';
import { Button } from '../../components/ui/Button';
import { Input } from '../../components/ui/Input';

function resolveSafeTarget(redirectParam: string | null): string {
  if (!redirectParam) return '/';
  if (!redirectParam.startsWith('/') || redirectParam.startsWith('//')) return '/';
  const pathOnly = redirectParam.split(/[?#]/)[0];
  if (pathOnly === '/login' || pathOnly.startsWith('/login/')) return '/';
  if (pathOnly === '/console/login' || pathOnly.startsWith('/console/login/')) return '/';
  if (pathOnly === '/console' || pathOnly === '/console/') return '/';
  if (redirectParam.startsWith('/console/')) {
    const stripped = redirectParam.slice('/console'.length) || '/';
    const strippedPath = stripped.split(/[?#]/)[0];
    if (strippedPath === '/login' || strippedPath.startsWith('/login/')) return '/';
    return stripped;
  }
  return redirectParam;
}

export function LoginPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const { isAuthenticated, isChecking, login } = useAuth();

  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const { data: authInfo } = useQuery({
    queryKey: ['auth-info'],
    queryFn: () => apiRequest<AuthInfoResponse>('/api/admin/auth/info', { auth: false }),
    staleTime: 60_000,
    retry: 1,
  });

  const redirectTarget = resolveSafeTarget(searchParams.get('redirect'));

  useEffect(() => {
    if (errorMessage) {
      setErrorMessage(null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [username, password]);

  if (!isChecking && isAuthenticated) {
    return <Navigate to={redirectTarget} replace />;
  }

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = username.trim();
    if (!trimmed || !password) {
      setErrorMessage('请输入用户名和密码');
      return;
    }

    setSubmitting(true);
    setErrorMessage(null);
    try {
      await login(trimmed, password);
      navigate(redirectTarget, { replace: true });
    } catch (err) {
      setErrorMessage(getErrorMessage(err, '登录失败，请检查账号和密码'));
    } finally {
      setSubmitting(false);
    }
  };

  const serverName = authInfo?.server_name ?? 'CloudEmby';
  const version = authInfo?.version ?? '0.1.0';

  return (
    <div className="login-dot-grid relative flex min-h-screen flex-col items-center justify-center bg-canvas p-4">
      <div className="fixed right-4 top-4">
        <ThemeToggle className="border-border-default bg-surface shadow-sm" />
      </div>

      <div className="w-full max-w-[400px] rounded-xl border border-border-default bg-surface p-7 shadow-md">
        <div className="mb-6 flex items-start justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <BrandMark className="h-9 w-9" />
            <div className="min-w-0">
              <h1 className="truncate text-[18px] leading-[24px] font-semibold tracking-[-0.015em] text-ink-primary">
                {serverName}
              </h1>
              <p className="mt-0.5 text-[12px] text-ink-muted">
                私人影音云盘网关 · 管理控制台
              </p>
            </div>
          </div>
          <span className="shrink-0 rounded border border-border-default bg-surface-subtle px-1.5 py-0.5 font-mono text-[11px] text-ink-muted tabular-nums">
            v{version}
          </span>
        </div>

        {errorMessage && (
          <div
            role="alert"
            className="animate-fade-in mb-4 flex items-start gap-2 rounded-lg border border-status-danger-border bg-status-danger-bg px-3 py-2.5 text-[12.5px] text-status-danger-text"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" strokeWidth={1.85} />
            <span className="leading-snug">{errorMessage}</span>
          </div>
        )}

        <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
          <Input
            label="用户名"
            name="username"
            autoComplete="username"
            autoFocus
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            placeholder="请输入管理员用户名"
            disabled={submitting}
          />
          <Input
            label="密码"
            name="password"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="请输入密码"
            disabled={submitting}
          />
          <Button
            type="submit"
            variant="primary"
            loading={submitting}
            className="mt-2 w-full"
          >
            {submitting ? '正在验证...' : '登录控制台'}
          </Button>
        </form>

        <p className="mt-5 border-t border-border-subtle pt-4 text-center text-[12px] text-ink-muted">
          Emby 客户端请直接通过 <span className="font-mono text-ink-secondary">/emby</span> 入口连接
        </p>
      </div>
    </div>
  );
}
