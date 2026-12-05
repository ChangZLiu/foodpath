import { QueryClient } from '@tanstack/react-query';
import { render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { AppRoutes, Providers } from '../App';

export function renderApp(path = '/chat', params = '?now=2026-10-15T10:30') {
  window.history.replaceState(null, '', `${path}${params}`);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<MemoryRouter initialEntries={[`${path}${params}`]}><Providers client={client}><AppRoutes /></Providers></MemoryRouter>);
}
