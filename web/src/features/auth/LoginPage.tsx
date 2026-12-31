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
  if (
    /[\u0000-\u001f\u007f]/.test(redirectParam) ||
    !redirectParam.startsWith('/console') ||
    redirectParam.startsWith('//') ||
    redirectParam.includes('\\')
  ) {
    return '/';
  }
  const nextChar = redirectParam.charAt('/console'.length);
  if (nextChar && nextChar !== '/' && nextChar !== '?' && nextChar !== '#') {
    return '/';
  }
  const stripped = redirectParam.slice('/console'.length) || '/';
  const normalized = stripped.startsWith('/') ? stripped : `/${stripped}`;
  if (normalized.startsWith('//')) return '/';
  const pathOnly = normalized.split(/[?#]/)[0].toLowerCase();
  if (pathOnly === '/login' || pathOnly.startsWith('/login/')) return '/';
  return normalized;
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
      setErrorMessage(getErrorMessage(err, '登录失败，请检查用户名和密码'));
    } finally {
      setSubmitting(false);
    }
  };

  const serverName = authInfo?.server_name ?? 'CloudEmby';

  return (
    <main className="relative flex h-screen w-screen items-center justify-center overflow-hidden bg-canvas">
      <div className="fixed top-5 right-5">
        <ThemeToggle />
      </div>

      <div className="w-full max-w-[320px] px-4">
        <div className="mb-7 text-center">
          <BrandMark className="mx-auto h-8 w-8" />
          <h1 className="mt-3.5 truncate text-[18px] leading-[24px] font-semibold tracking-[-0.02em] text-ink-primary">
            {serverName}
          </h1>
          <p className="mt-1 text-[12.5px] leading-[18px] text-ink-muted">
            登录控制台
          </p>
        </div>

        <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
          <Input
            label="用户名"
            name="username"
            autoComplete="username"
            autoFocus
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            placeholder="请输入用户名"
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

          <div className="space-y-2.5 pt-1">
            {errorMessage && (
              <div
                role="alert"
                className="flex items-center gap-1.5 text-[12px] leading-[16px] text-status-danger-text"
              >
                <AlertCircle className="h-3.5 w-3.5 shrink-0" strokeWidth={1.65} />
                <span className="min-w-0 truncate" title={errorMessage}>
                  {errorMessage}
                </span>
              </div>
            )}

            <Button
              type="submit"
              variant="primary"
              loading={submitting}
              className="w-full"
            >
              {submitting ? '验证中…' : '登录'}
            </Button>
          </div>
        </form>
      </div>
    </main>
  );
}
