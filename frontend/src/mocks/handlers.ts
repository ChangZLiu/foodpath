import { http, HttpResponse } from 'msw';
import type { SiteTypeFilter, TurnRequest, When } from '../api/types';
import { SITES } from './data/sites';
import { knowledgeAnswer, nextQuestion, readConversation } from './engine';
import { buildPlan, RecordState, toSite } from './planBuilder';
import { clientNow, parseClientTime, toMinutes } from './time';

const params = () => new URLSearchParams(window.location.search);
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
const instant = () => import.meta.env.MODE === 'test' || params().has('fast');
const latency = (min: number, max: number) => (instant() ? 0 : min + Math.random() * (max - min));
const STATUS = ['Reading your message…', 'Checking places and hours…', 'Putting your plan together…'];

const encodeRecord = (r: RecordState) => `${btoa(JSON.stringify(r))}.mock-signature`;
function decodeRecord(record?: string): RecordState {
  try { return JSON.parse(atob((record ?? '').split('.')[0])); } catch { return { plans: 0 }; }
}

function respond(req: TurnRequest, latency_ms: number) {
  const conv = readConversation(req.history, req.turn);
  const prev = decodeRecord(req.record);
  const meta = { request_id: crypto.randomUUID(), assistant_impl: 'mock-multi-agent', prompt_version: 'mock-p0.2', rules_version: 'mock-r0.2', latency_ms };
  const keep = req.record ?? encodeRecord(prev);
  if (conv.knowledge) return {
    type: 'answer', answer: knowledgeAnswer(conv.knowledge), record: keep, meta,
    ...(req.inspect ? { inspect: { note: 'Knowledge answer: the plan record is unchanged.' } } : {}),
  };
  const question = req.turn.kind === 'feedback' ? undefined : nextQuestion(conv);
  if (question) return {
    type: 'question', question, record: keep, meta,
    ...(req.inspect ? { inspect: { note: 'Asking the next question that changes the plan.' } } : {}),
  };
  if (params().get('fail') === 'noplan') return {
    type: 'no_plan', reason: 'I could not find a place that matches all of your requirements.',
    details: ['Food Assistance: No place matched these requirements.'], record: keep, meta,
  };
  const { plan, inspect, record } = buildPlan(conv, prev, req.location, req.client_time);
  return {
    type: 'plan', message: prev.plan_id ? 'I updated your plan.' : 'Here’s your plan.', plan, record: encodeRecord(record), meta,
    ...(req.inspect ? { inspect } : {}),
  };
}

function stream(body: () => unknown, ms: number) {
  const enc = new TextEncoder();
  return new ReadableStream({
    async start(c) {
      for (const text of STATUS) {
        c.enqueue(enc.encode(`event: status\ndata: ${JSON.stringify({ text })}\n\n`));
        await wait(ms / STATUS.length);
      }
      c.enqueue(enc.encode(`event: result\ndata: ${JSON.stringify(body())}\n\n`));
      c.close();
    },
  });
}

// The demo's profile lives in sessionStorage, like the rest of the demo, so it is gone when the tab closes.
const PROFILE_KEY = 'fp_mock_profile';
const blankProfile = () => ({ user_id: 'demo', role: 'user', language: 'en', consents: { asked: null, storage: null, history: null, health: null, location: null },
  prefs: {}, health: {}, location: {}, created_at: '', version: 0 });
const readProfile = () => { try { return JSON.parse(sessionStorage.getItem(PROFILE_KEY) ?? ''); } catch { return blankProfile(); } };

export const handlers = [
  http.get('*/api/me', () => HttpResponse.json(readProfile())),

  http.put('*/api/me', async ({ request }) => {
    const body = (await request.json()) as Record<string, any>;
    const cur = readProfile();
    if ((body.version ?? 0) !== cur.version) return HttpResponse.json({ detail: 'Your profile changed elsewhere.' }, { status: 409 });
    const now = new Date().toISOString();
    const consents = Object.fromEntries(['history', 'health', 'location'].map((k) => [k, body.consents?.[k] ? cur.consents[k] ?? now : null]));
    const next = { ...cur, language: body.language, prefs: body.prefs ?? {}, consents, version: cur.version + 1,
      health: consents.health ? body.health ?? cur.health : {}, location: consents.location ? body.location ?? cur.location : {},
      created_at: cur.created_at || now };
    sessionStorage.setItem(PROFILE_KEY, JSON.stringify(next));
    return HttpResponse.json({ version: next.version, consents, history_entries_deleted: 0 });
  }),

  http.get('*/api/vocabulary', () => HttpResponse.json({ categories: ['Food Assistance'], counties: ['MARION'], fields: [] })),

  http.delete('*/api/account', () => { sessionStorage.removeItem(PROFILE_KEY); return HttpResponse.json({ deleted: true, user_id: 'demo' }); }),

  http.post('*/api/turn', async ({ request }) => {
    const fail = params().get('fail');
    if (fail === 'timeout') await wait(65_000);
    if (fail === 'once' && !sessionStorage.getItem('fp_failed_once')) {
      sessionStorage.setItem('fp_failed_once', '1');
      return HttpResponse.json({ error: { code: 'UNAVAILABLE', message: 'FoodPath is busy right now. Please try again.' } }, { status: 503 });
    }
    const req = (await request.json()) as TurnRequest;
    const ms = latency(1500, 3000);
    if (params().get('stream') === '1' && request.headers.get('accept')?.includes('text/event-stream')) {
      return new HttpResponse(stream(() => respond(req, Math.round(ms)), ms), { headers: { 'Content-Type': 'text/event-stream' } });
    }
    await wait(ms);
    return HttpResponse.json(respond(req, Math.round(ms)));
  }),

  http.get('*/api/sites', async ({ request }) => {
    await wait(latency(400, 1000));
    const url = new URL(request.url);
    const origin = { lat: Number(url.searchParams.get('lat')), lng: Number(url.searchParams.get('lng')) };
    const when = (url.searchParams.get('when') ?? 'today') as When;
    const type = (url.searchParams.get('type') ?? 'all') as SiteTypeFilter;
    const now = clientNow();
    const { day, minutes } = parseClientTime(now);
    const sites = SITES.filter((s) => {
      if (when === 'week') return true;
      if (!s.schedule.days.includes(day)) return false;
      return when !== 'now' || (minutes >= toMinutes(s.schedule.open) && minutes < toMinutes(s.schedule.close));
    }).filter((s) => (type === 'all' ? true : type === 'meals' ? s.service_type === 'hot_meal' : s.service_type !== 'hot_meal'))
      .map((s) => toSite(s, origin, now))
      .sort((a, b) => (a.distance_m ?? 0) - (b.distance_m ?? 0));
    return HttpResponse.json({ sites });
  }),
];
