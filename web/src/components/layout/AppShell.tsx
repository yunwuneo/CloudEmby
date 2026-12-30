import { useCallback, useMemo, useState } from 'react';
import { Outlet } from 'react-router-dom';
import { Sidebar } from './Sidebar';
import { WorkbenchProvider } from './ViewHeader';

export function AppShell() {
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  const openMobileNav = useCallback(() => setMobileNavOpen(true), []);
  const closeMobileNav = useCallback(() => setMobileNavOpen(false), []);

  const workbenchValue = useMemo(() => ({ openMobileNav }), [openMobileNav]);

  return (
    <WorkbenchProvider value={workbenchValue}>
      <div className="flex h-screen w-screen overflow-hidden bg-canvas text-ink-primary">
        <Sidebar mobileOpen={mobileNavOpen} onCloseMobile={closeMobileNav} />
        <main className="flex min-w-0 flex-1 flex-col overflow-hidden">
          <Outlet />
        </main>
      </div>
    </WorkbenchProvider>
  );
}
