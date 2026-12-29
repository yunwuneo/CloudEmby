import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import { QueryClient, QueryClientProvider, useQueryClient } from '@tanstack/react-query';
import {
  apiRequest,
  clearAdminToken,
  getAdminToken,
  setAdminToken,
  setUnauthorizedHandler,
} from '../lib/api-client';
import {
  applyTheme,
  getStoredTheme,
  getSystemTheme,
  persistTheme,
  resolveInitialTheme,
  type Theme,
} from '../lib/theme';
import type { AuthUser, LoginResponse } from '../types/admin';
import { ToastProvider } from '../components/ui/Toast';
import { ErrorBoundary } from '../components/ui/ErrorBoundary';

// Theme Context
interface ThemeContextValue {
  theme: Theme;
  toggleTheme: () => void;
  setTheme: (theme: Theme) => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setThemeState] = useState<Theme>(() => resolveInitialTheme());

  useEffect(() => {
    applyTheme(theme);
  }, [theme]);

  useEffect(() => {
    if (!window.matchMedia) return;
    const media = window.matchMedia('(prefers-color-scheme: light)');
    const handleChange = () => {
      if (getStoredTheme() === null) {
        setThemeState(getSystemTheme());
      }
    };
    media.addEventListener('change', handleChange);
    return () => media.removeEventListener('change', handleChange);
  }, []);

  const setTheme = useCallback((next: Theme) => {
    persistTheme(next);
    setThemeState(next);
  }, []);

  const toggleTheme = useCallback(() => {
    setThemeState((prev) => {
      const next: Theme = prev === 'dark' ? 'light' : 'dark';
      persistTheme(next);
      return next;
    });
  }, []);

  const value = useMemo(
    () => ({ theme, toggleTheme, setTheme }),
    [theme, toggleTheme, setTheme],
  );

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useTheme(): ThemeContextValue {
  const ctx = useContext(ThemeContext);
  if (!ctx) throw new Error('useTheme must be used within ThemeProvider');
  return ctx;
}

// Auth Context
interface AuthContextValue {
  user: AuthUser | null;
  isChecking: boolean;
  isAuthenticated: boolean;
  login: (username: string, password: string) => Promise<AuthUser>;
  logout: () => Promise<void>;
  clearLocalSession: () => void;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

function AuthProviderInner({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [user, setUser] = useState<AuthUser | null>(null);
  const [isChecking, setIsChecking] = useState<boolean>(() => Boolean(getAdminToken()));

  const handleUnauthorized = useCallback(() => {
    setUser(null);
    queryClient.clear();
    const pathname = window.location.pathname;
    if (!pathname.startsWith('/console/login')) {
      const redirect = `${window.location.pathname}${window.location.search}`;
      const encoded = encodeURIComponent(redirect);
      window.location.replace(`/console/login?redirect=${encoded}`);
    }
  }, [queryClient]);

  useEffect(() => {
    setUnauthorizedHandler(handleUnauthorized);
    return () => setUnauthorizedHandler(null);
  }, [handleUnauthorized]);

  const refreshUser = useCallback(async () => {
    const token = getAdminToken();
    if (!token) {
      setUser(null);
      setIsChecking(false);
      return;
    }
    try {
      const me = await apiRequest<AuthUser>('/api/admin/auth/me');
      setUser(me);
    } catch {
      clearAdminToken();
      setUser(null);
    } finally {
      setIsChecking(false);
    }
  }, []);

  useEffect(() => {
    if (getAdminToken()) {
      void refreshUser();
    } else {
      setIsChecking(false);
    }
  }, [refreshUser]);

  const login = useCallback(
    async (username: string, password: string): Promise<AuthUser> => {
      const res = await apiRequest<LoginResponse>('/api/admin/auth/login', {
        method: 'POST',
        auth: false,
        body: { username, password },
      });
      if (!res.user.is_admin) {
        throw new Error('该账号无管理员权限');
      }
      setAdminToken(res.token);
      setUser(res.user);
      queryClient.clear();
      return res.user;
    },
    [queryClient],
  );

  const clearLocalSession = useCallback(() => {
    clearAdminToken();
    setUser(null);
    queryClient.clear();
  }, [queryClient]);

  const logout = useCallback(async () => {
    try {
      if (getAdminToken()) {
        await apiRequest('/api/admin/auth/logout', { method: 'POST' });
      }
    } catch {
      // Ignore logout network error and still clear local state
    } finally {
      clearLocalSession();
    }
  }, [clearLocalSession]);

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      isChecking,
      isAuthenticated: Boolean(user),
      login,
      logout,
      clearLocalSession,
      refreshUser,
    }),
    [user, isChecking, login, logout, clearLocalSession, refreshUser],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used within AuthProvider');
  return ctx;
}

const queryClientInstance = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      refetchOnWindowFocus: true,
      retry: (failureCount, error) => {
        if (error && typeof error === 'object' && 'status' in error) {
          const status = (error as { status: number }).status;
          if (status === 401 || status === 403 || status === 404) return false;
        }
        return failureCount < 1;
      },
    },
  },
});

export function AppProviders({ children }: { children: ReactNode }) {
  return (
    <ErrorBoundary>
      <ThemeProvider>
        <QueryClientProvider client={queryClientInstance}>
          <ToastProvider>
            <AuthProviderInner>{children}</AuthProviderInner>
          </ToastProvider>
        </QueryClientProvider>
      </ThemeProvider>
    </ErrorBoundary>
  );
}
