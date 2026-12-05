import { getResponse } from 'msw';
import { handlers } from './handlers';

/** Routes /api/* through the MSW handlers in the page. No service worker: it needs a secure context and would clash with the PWA's. */
export function installMockFetch(): void {
  const real = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const url = new URL(input instanceof Request ? input.url : String(input), window.location.href);
    if (!url.pathname.startsWith('/api/')) return real(input, init);
    const request = new Request(url, init ?? (input as Request));
    const aborted = new Promise<never>((_, reject) => {
      const stop = () => reject(new DOMException('Aborted', 'AbortError'));
      if (request.signal.aborted) stop();
      request.signal.addEventListener('abort', stop);
    });
    const response = await Promise.race([getResponse(handlers, request), aborted]);
    return response ?? new Response(null, { status: 404 });
  };
}
