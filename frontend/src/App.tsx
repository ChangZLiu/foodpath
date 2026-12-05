import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { lazy, ReactNode, Suspense, useEffect, useMemo, useRef } from 'react';
import { useKeyboardOpen } from './lib/useKeyboardOpen';
import { appView } from './platform';
import { BrowserRouter, Navigate, Outlet, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { AccessGate, SignInGate } from './components/AccessGate';
import { ConsentForm } from './components/ConsentForm';
import { Disclaimer, OfflineBanner } from './components/Banners';
import { BottomNav } from './components/BottomNav';
import { Inspector, InspectorProvider } from './components/Inspector';
import { STICKY_PARAMS } from './config/app';
import CardPage from './pages/CardPage';
import ChatPage from './pages/ChatPage';
import PlanPage from './pages/PlanPage';
import PlansPage, { PastPlanPage } from './pages/PlansPage';
import { LocationProvider } from './state/location';
import { SessionProvider } from './state/session';

const MapPage = lazy(() => import('./pages/MapPage'));
const AccountPage = lazy(() => import('./pages/AccountPage'));

/** Demo params stay in the URL across in-app navigation. */
function UrlSync() {
  const location = useLocation();
  const navigate = useNavigate();
  const sticky = useRef(new URLSearchParams(window.location.search));
  useEffect(() => {
    const current = new URLSearchParams(location.search);
    let changed = false;
    for (const p of STICKY_PARAMS) {
      const v = sticky.current.get(p);
      if (v !== null && !current.has(p)) { current.set(p, v); changed = true; }
    }
    if (changed) navigate({ pathname: location.pathname, search: `?${current}` }, { replace: true, state: location.state });
  }, [location.pathname, location.search]); // eslint-disable-line react-hooks/exhaustive-deps
  return null;
}

function Shell() {
  const app = appView();
  const typing = useKeyboardOpen(app);
  return (
    <div className="flex h-dvh justify-center bg-bg">
      <div className="flex h-full w-full max-w-md flex-col pt-[env(safe-area-inset-top)] shadow-[0_0_0_1px_#DCE0DA]">
        <UrlSync />
        <Inspector />
        <OfflineBanner />
        <Suspense fallback={<main className="min-h-0 flex-1" />}><Outlet /></Suspense>
        {/* the phone app shows the disclaimer on the chat's first screen and in Account instead of under every page */}
        {!app && <Disclaimer />}
        {!typing && <BottomNav />}
        <ConsentForm />
      </div>
    </div>
  );
}

function RootRedirect() {
  const { search } = useLocation();
  return <Navigate to={{ pathname: '/chat', search }} replace />;
}

export function AppRoutes() {
  return (
    <Routes>
      <Route element={<Shell />}>
        <Route path="/chat" element={<ChatPage />} />
        <Route path="/plan" element={<PlanPage />} />
        <Route path="/map" element={<MapPage />} />
        <Route path="/plans" element={<PlansPage />} />
        <Route path="/plans/:id" element={<PastPlanPage />} />
        <Route path="/card" element={<CardPage />} />
        <Route path="/account" element={<AccountPage />} />
        <Route path="/account/:section" element={<AccountPage />} />
      </Route>
      <Route path="*" element={<RootRedirect />} />
    </Routes>
  );
}

export function Providers({ children, client }: { children: ReactNode; client?: QueryClient }) {
  const queryClient = useMemo(() => client ?? new QueryClient({ defaultOptions: { queries: { retry: 1, staleTime: 60_000 } } }), [client]);
  return (
    <QueryClientProvider client={queryClient}>
      <LocationProvider><SessionProvider><InspectorProvider>{children}</InspectorProvider></SessionProvider></LocationProvider>
    </QueryClientProvider>
  );
}

export default function App() {
  return (
    <AccessGate>
      <SignInGate>
        <BrowserRouter><Providers><AppRoutes /></Providers></BrowserRouter>
      </SignInGate>
    </AccessGate>
  );
}
