import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { server } from './server';
import { presetStart } from './start';

afterEach(() => { vi.unstubAllEnvs(); vi.resetModules(); });

const SID = 'a'.repeat(32);
const sse = (q: { qid: string; text: string; fields: string[] }) => new HttpResponse(
  `event: session\ndata: ${JSON.stringify({ type: 'session', session_id: SID, trace_id: 't' })}\n\n`
  + `event: question\ndata: ${JSON.stringify({ type: 'question', reason: 'r', ...q })}\n\n`,
  { headers: { 'content-type': 'text/event-stream' } });
const QUESTIONS = [
  { qid: '*:group0:0', text: 'Where should I look?', fields: ['location'] },
  { qid: '*:group1:0', text: 'How do you want to get help?', fields: ['intake_methods'] },
  { qid: '*:group2:0', text: 'Which documents can you bring?', fields: ['available_documents'] },
];

describe('editing an earlier answer in live mode', () => {
  it('keeps the later answers and sends edit_index', async () => {
    vi.stubEnv('VITE_API_MODE', 'live');
    vi.stubEnv('VITE_AUTH_MODE', 'none');
    vi.resetModules();
    const bodies: Record<string, unknown>[] = [];
    server.use(http.post('*/api/turn', async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      bodies.push(body);
      return sse(body.edit_index ? QUESTIONS[2] : QUESTIONS[Math.min(bodies.length - 1, 2)]);
    }));
    presetStart();
    const { renderApp } = await import('./renderApp');
    renderApp();
    const say = async (text: string) => {
      await userEvent.type(screen.getByLabelText(/message/i, { selector: '#chat-input' }), text);
      await userEvent.click(screen.getByRole('button', { name: 'Send' }));
    };
    await say('I need food today');
    await screen.findByText('Where should I look?');
    await say('Notre Dame');
    await screen.findByText('How do you want to get help?');
    await say('walk in');
    await screen.findByText('Which documents can you bring?');

    const log = screen.getByRole('log');
    await userEvent.click(within(log).getAllByRole('button', { name: /Change answer/ })[0]);       // the location answer
    const box = await screen.findByDisplayValue('Notre Dame');
    await userEvent.clear(box);
    await userEvent.type(box, 'South Bend');
    await userEvent.click(screen.getByRole('button', { name: 'Send change' }));
    await within(log).findByText('South Bend');

    expect(bodies[bodies.length - 1]).toMatchObject({ session_id: SID, text: 'South Bend', edit_index: 2 });
    expect(within(log).getByText('walk in')).toBeInTheDocument();                                  // the later answer is kept
    expect(within(log).queryByText('Notre Dame')).not.toBeInTheDocument();
    expect(within(log).getAllByText('Which documents can you bring?')).toHaveLength(1);           // the open one was replaced
  });
});
