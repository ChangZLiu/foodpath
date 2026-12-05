import '@fontsource/atkinson-hyperlegible/400.css';
import '@fontsource/atkinson-hyperlegible/700.css';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { API_MODE } from './api/client';
import App from './App';
import './i18n';
import { appView, isNative } from './platform';
import './styles/index.css';

async function start() {
  if (appView()) document.documentElement.classList.add('app-view');     // styles/index.css: the phone-app touches
  if (API_MODE === 'mock') (await import('./mocks/browser')).installMockFetch();
  // The native shell ships its assets in the app bundle, so it has no use for a service worker.
  if (import.meta.env.PROD && !isNative()) {
    const { registerSW } = await import('virtual:pwa-register');
    registerSW({ immediate: true });
  }
  createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>);
}

void start();
