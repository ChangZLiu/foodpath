import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { server } from './server';
import { presetStart } from './start';

afterEach(() => { vi.unstubAllEnvs(); vi.resetModules(); });

const SID = 'b'.repeat(32);
const sse = (q: Record<string, unknown>) => new HttpResponse(
  `event: session\ndata: ${JSON.stringify({ type: 'session', session_id: SID, trace_id: 't' })}\n\n`
  + `event: question\ndata: ${JSON.stringify({ type: 'question', reason: 'r', ...q })}\n\n`,
  { headers: { 'content-type': 'text/event-stream' } });
const QUESTIONS = [
  { qid: '*:group0:0', text: 'Where should I look?', fields: ['location'], unread: [] },
  { qid: '*:group0:0', text: 'Sorry, I couldn\'t match "the big oak tree". Could you send your ZIP code?', fields: ['location'], unread: ['location'] },
];

describe('an answer the server could not read', () => {
  it('is marked not understood instead of checked', async () => {
    vi.stubEnv('VITE_API_MODE', 'live');
    vi.stubEnv('VITE_AUTH_MODE', 'none');
    vi.resetModules();
    let n = 0;
    server.use(http.post('*/api/turn', () => sse(QUESTIONS[Math.min(n++, 1)])));
    presetStart();
    const { renderApp } = await import('./renderApp');
    renderApp();
    const say = async (text: string) => {
      await userEvent.type(screen.getByLabelText(/message/i, { selector: '#chat-input' }), text);
      await userEvent.click(screen.getByRole('button', { name: 'Send' }));
    };
    await say('I need food today');
    await screen.findByText('Where should I look?');
    await say('the big oak tree');
    await screen.findByText(/couldn't match/);
    const log = screen.getByRole('log');
    const row = within(log).getByText('the big oak tree').parentElement!;
    expect(within(row).getByText('Not understood')).toBeInTheDocument();
    expect(within(row).getByRole('button', { name: /Change answer/ })).toBeInTheDocument();   // still editable
  });
});
