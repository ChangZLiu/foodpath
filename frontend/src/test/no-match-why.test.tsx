import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { server } from './server';
import { presetStart } from './start';

afterEach(() => { vi.unstubAllEnvs(); vi.resetModules(); });

const SID = 'c'.repeat(32);
const sse = (event: string, body: Record<string, unknown>) => new HttpResponse(
  `event: session\ndata: ${JSON.stringify({ type: 'session', session_id: SID, trace_id: 't' })}\n\n`
  + `event: ${event}\ndata: ${JSON.stringify({ type: event, ...body })}\n\n`,
  { headers: { 'content-type': 'text/event-stream' } });
const EMPTY = {
  items: [{ need_id: 'need-1', category: 'Food Assistance', site: null, program: {}, note: 'Nothing that matches is within anywhere in your county.',
    trace: { limit: 20,
      steps: [{ label: 'Food Assistance in your area', count: 20 }, { label: 'open Sunday', count: 3 }, { label: 'apply by walk in', count: 1 },
        { label: 'within anywhere in your county', count: 0 }],
      relax: [{ field: 'schedule', label: 'any day or time', count: 9 }, { field: 'intake_methods', label: 'any way of applying', count: 0 },
        { field: 'travel', label: 'go farther: Pantry in Mishawaka', count: 1 }] } }],
  message: 'I could not find a place that matches all of your requirements.', site_data_version: 'v', complete: false,
  farther: 'the nearby counties, about 30 miles from you',
};

describe('a search that found nothing', () => {
  it('shows why, what one change would find, and a button that looks farther', async () => {
    vi.stubEnv('VITE_API_MODE', 'live');
    vi.stubEnv('VITE_AUTH_MODE', 'none');
    vi.resetModules();
    const sent: string[] = [];
    server.use(http.post('*/api/turn', async ({ request }) => {
      sent.push(((await request.json()) as { text: string }).text);
      return sse('plan', { plan: EMPTY });
    }));
    presetStart();
    const { renderApp } = await import('./renderApp');
    renderApp();
    await userEvent.click(await screen.findByRole('button', { name: 'I need food' }));      // today: the day picked above
    expect(await screen.findByText('Why nothing matched: Food Assistance')).toBeInTheDocument();
    expect(screen.getByText('20+ places')).toBeInTheDocument();             // the repository's cap reads "or more"
    expect(screen.getByText('+ apply by walk in')).toBeInTheDocument();
    expect(screen.getByText('any day or time: 9 places')).toBeInTheDocument();
    expect(screen.queryByText(/any way of applying/)).not.toBeInTheDocument();   // finds nothing: not offered
    await userEvent.click(screen.getByRole('button', { name: 'Look farther: the nearby counties, about 30 miles from you' }));
    expect(sent).toEqual(['I need food today', 'Yes, look farther']);
  });
});

describe('planning ahead', () => {
  it('the example request follows the day picked', async () => {
    vi.stubEnv('VITE_API_MODE', 'live');
    vi.stubEnv('VITE_AUTH_MODE', 'none');
    vi.resetModules();
    presetStart();
    const { renderApp } = await import('./renderApp');
    renderApp();
    await userEvent.click(await screen.findByRole('button', { name: 'Tomorrow' }));
    expect(screen.getByRole('button', { name: 'I need food' })).toBeInTheDocument();     // the day goes in the message, not the label
    const { foodRequest } = await import('../pages/ChatPage');
    const t = (k: string, o?: Record<string, string>) => (k === 'chat.quick.food_on' ? `on ${o?.day}` : k);
    expect(foodRequest(t, 'en-US', '2026-11-12', new Date(2026, 10, 8))).toBe('on Thursday, November 12');
    expect(foodRequest(t, 'en-US', '2026-11-08', new Date(2026, 10, 8))).toBe('chat.quick.food_today');
  });
});
