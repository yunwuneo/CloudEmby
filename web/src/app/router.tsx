import { Navigate, createBrowserRouter, useLocation } from 'react-router-dom';
import { useAuth } from './providers';
import { AppShell } from '../components/layout/AppShell';
import { BrandMark } from '../components/layout/BrandMark';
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
      <div className="flex h-screen w-screen items-center justify-center overflow-hidden bg-canvas">
        <div className="flex flex-col items-center gap-4">
          <BrandMark className="h-8 w-8 animate-pulse" />
          <div className="flex flex-col items-center gap-2">
            <Skeleton className="h-2.5 w-28" />
            <Skeleton className="h-2 w-16" />
          </div>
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
