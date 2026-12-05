import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterAll, afterEach, beforeAll } from 'vitest';
import '../i18n';
import { server } from './server';

beforeAll(() => {
  server.listen({ onUnhandledRequest: 'error' });
  // jsdom's AbortSignal is not accepted by Node's fetch.
  const patched = globalThis.fetch;
  globalThis.fetch = (input, init) => { const { signal: _s, ...rest } = init ?? {}; return patched(input, rest); };
});
afterEach(() => { cleanup(); sessionStorage.clear(); server.resetHandlers(); });
afterAll(() => server.close());
