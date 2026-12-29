import { Navigate, createBrowserRouter, useLocation } from 'react-router-dom';
import { useAuth } from './providers';
import { AppShell } from '../components/layout/AppShell';
import { LoginPage } from '../features/auth/LoginPage';
import { DashboardPage } from '../features/dashboard/DashboardPage';
import { DrivesPage } from '../features/drives/DrivesPage';
import { LibrariesPage } from '../features/libraries/LibrariesPage';
import { MediaPage } from '../features/media/MediaPage';
import { UsersPage } from '../features/users/UsersPage';
import { SettingsPage } from '../features/settings/SettingsPage';
import { Skeleton } from '../components/ui/Skeleton';

function RequireAdmin() {
  const { isAuthenticated, isChecking } = useAuth();
  const location = useLocation();

  if (isChecking) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-canvas p-6">
        <div className="w-full max-w-sm space-y-3 rounded-xl border border-border-default bg-surface p-6">
          <Skeleton className="h-5 w-36" />
          <Skeleton className="h-4 w-56" />
          <Skeleton className="h-9 w-full" />
        </div>
      </div>
    );
  }

  if (!isAuthenticated) {
    const fullPath = `/console${location.pathname}${location.search}`;
    return <Navigate to={`/login?redirect=${encodeURIComponent(fullPath)}`} replace />;
  }

  return <AppShell />;
}

export const router = createBrowserRouter(
  [
    {
      path: '/login',
      element: <LoginPage />,
    },
    {
      path: '/',
      element: <RequireAdmin />,
      children: [
        { index: true, element: <DashboardPage /> },
        { path: 'drives', element: <DrivesPage /> },
        { path: 'libraries', element: <LibrariesPage /> },
        { path: 'media', element: <MediaPage /> },
        { path: 'users', element: <UsersPage /> },
        { path: 'settings', element: <SettingsPage /> },
      ],
    },
    {
      path: '*',
      element: <Navigate to="/" replace />,
    },
  ],
  { basename: '/console' },
);
