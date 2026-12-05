import { adaptSites, adaptTurnResponse } from './adapters';
import { clearToken, getToken } from './auth';
import { liveSitesPath, LiveTurn, liveAdaptSites, SearchRange, SiteFilters } from './live';
import type { LatLng, Plan, Site, SiteTypeFilter, TurnRequest, TurnResponse, When } from './types';

export const API_MODE: 'mock' | 'live' = import.meta.env.VITE_API_MODE === 'live' ? 'live' : 'mock';
export const BASE_URL: string = API_MODE === 'live' ? (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/+$/, '') : '';
const TIMEOUT_MS = 60_000;

export class ApiError extends Error {
  constructor(readonly code: string, message?: string) { super(message ?? ''); }
}

export const roundLocation = (l: LatLng): LatLng => ({ lat: Math.round(l.lat * 1000) / 1000, lng: Math.round(l.lng * 1000) / 1000 });

export function clientTime(d = new Date()): string {
  const p = (n: number) => String(Math.abs(Math.trunc(n))).padStart(2, '0');
  const off = -d.getTimezoneOffset();
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
    + `${off < 0 ? '-' : '+'}${p(off / 60)}:${p(off % 60)}`;
}

export type SseHandler = (event: string, data: string) => void;

/** Parses `event:` / `data:` blocks. Comment lines (the backend's `: keep-alive`) are ignored. Works without streaming too. */
export async function readEventStream(res: Response, onEvent: SseHandler, onActivity?: () => void): Promise<void> {
  let buffer = '';
  const flush = (final: boolean) => {
    const blocks = buffer.split(/\r?\n\r?\n/);
    buffer = final ? '' : blocks.pop() ?? '';
    for (const block of blocks) {
      let event = 'message';
      const data: string[] = [];
      for (const line of block.split(/\r?\n/)) {
        if (line.startsWith('event:')) event = line.slice(6).trim();
        else if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''));
      }
      if (data.length) onEvent(event, data.join('\n'));
    }
  };
  if (!res.body) {   // a client that can't stream still gets the whole turn, just without progress text
    buffer = await res.text();
    flush(true);
    return;
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    onActivity?.();
    buffer += decoder.decode(value, { stream: true });
    flush(false);
  }
  buffer += decoder.decode();
  flush(true);
}

function errorFrom(status: number, body: unknown): ApiError {
  const b = (body ?? {}) as { error?: { code?: string; message?: string }; detail?: unknown };
  return new ApiError(b.error?.code ?? `HTTP_${status}`, b.error?.message ?? (typeof b.detail === 'string' ? b.detail : undefined));
}

/** Opens a request whose timeout restarts on every chunk: a long turn is fine while the server keeps sending. */
async function open(path: string, init: RequestInit): Promise<{ res: Response; arm: () => void; done: () => void; signalled: () => boolean }> {
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout>;
  const arm = () => { clearTimeout(timer); timer = setTimeout(() => controller.abort(), TIMEOUT_MS); };
  const done = () => clearTimeout(timer);
  arm();
  const token = API_MODE === 'live' ? getToken() : null;
  try {
    const res = await fetch(BASE_URL + path, {
      ...init,
      signal: controller.signal,
      headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}), ...init.headers },
    });
    return { res, arm, done, signalled: () => controller.signal.aborted };
  } catch {
    done();
    throw new ApiError(controller.signal.aborted ? 'TIMEOUT' : 'NETWORK');
  }
}

async function failed(res: Response): Promise<ApiError> {
  if (res.status === 401 && API_MODE === 'live') clearToken();
  return errorFrom(res.status, await res.json().catch(() => null));
}

const isStream = (res: Response) => (res.headers.get('content-type') ?? '').includes('text/event-stream');

export async function request<T>(path: string, init: RequestInit, adapt: (raw: unknown) => T, onStatus?: (text: string) => void): Promise<T> {
  const { res, arm, done, signalled } = await open(path, init);
  try {
    if (!res.ok) throw await failed(res);
    let raw: unknown;
    if (isStream(res)) {
      let streamError: ApiError | undefined;
      await readEventStream(res, (event, data) => {
        if (event === 'status') onStatus?.(JSON.parse(data).text);
        else if (event === 'result') raw = JSON.parse(data);
        else if (event === 'error') { const b = JSON.parse(data); streamError = errorFrom(500, b.error ? b : { error: b }); }
      }, arm);
      if (streamError) throw streamError;
      if (raw === undefined) throw new ApiError('BAD_RESPONSE');
    } else {
      raw = await res.json();
    }
    try { return adapt(raw); } catch { throw new ApiError('BAD_RESPONSE'); }
  } catch (e) {
    if (e instanceof ApiError) throw e;
    throw new ApiError(signalled() ? 'TIMEOUT' : 'NETWORK');
  } finally {
    done();
  }
}

/** `POST /api/turn` on the real backend always streams; see live.ts for the mapping. */
async function postLiveTurn(req: TurnRequest, onStatus: ((text: string) => void) | undefined, previous: Plan | undefined): Promise<TurnResponse> {
  const live = new LiveTurn(req, previous);
  const { res, arm, done, signalled } = await open('/api/turn', {
    method: 'POST', headers: { Accept: 'text/event-stream' }, body: JSON.stringify(live.body()),
  });
  try {
    if (!res.ok) throw await failed(res);
    await readEventStream(res, (event, data) => live.onEvent(event, JSON.parse(data), onStatus), arm);
    const out = live.result();
    if ('error' in out) throw new ApiError(out.error.code, out.error.message);
    return out.response;
  } catch (e) {
    if (e instanceof ApiError) throw e;
    throw new ApiError(signalled() ? 'TIMEOUT' : e instanceof SyntaxError ? 'BAD_RESPONSE' : 'NETWORK');
  } finally {
    done();
  }
}

export function postTurn(req: TurnRequest, onStatus?: (text: string) => void, previous?: Plan): Promise<TurnResponse> {
  const body = { ...req, location: roundLocation(req.location) };
  if (API_MODE === 'live') return postLiveTurn(body, onStatus, previous);
  return request('/api/turn', {
    method: 'POST', headers: { Accept: 'text/event-stream, application/json' }, body: JSON.stringify(body),
  }, adaptTurnResponse, onStatus);
}

export function getSites(location: LatLng, when: When, type: SiteTypeFilter, county?: string,
  near?: { lat: number; lon: number }, range?: SearchRange, visit?: string, filters?: SiteFilters): Promise<Site[]> {
  // visit: the plan's day (Plan.visit); the places open that day, with that day's hours and buses
  if (API_MODE === 'live') return request(liveSitesPath(when, type, county, visit ?? clientTime(), near, range, filters), {},
    (raw) => liveAdaptSites(raw, visit));
  const l = roundLocation(location);
  return request(`/api/sites?lat=${l.lat}&lng=${l.lng}&when=${when}&type=${type}`, {}, adaptSites);
}
