import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { server } from './server';
import { presetStart } from './start';

afterEach(() => { vi.unstubAllEnvs(); vi.resetModules(); });

const SID = 'd'.repeat(32);
const answer = (text: string, conditions: { id: string; label: string }[]) => new HttpResponse(
  `event: session\ndata: ${JSON.stringify({ type: 'session', session_id: SID, trace_id: 't' })}\n\n`
  + `event: answer\ndata: ${JSON.stringify({ type: 'answer', text, sources: [], follow_ups: [], conditions,
    condition_options: [{ id: 'diabetes', label: 'Diabetes' }, { id: 'hypertension', label: 'High blood pressure' }, { id: 'none', label: 'None of these' }] })}\n\n`,
  { headers: { 'content-type': 'text/event-stream' } });

describe('a nutrition answer', () => {
  it('says what it checked against and can check against something else instead', async () => {
    vi.stubEnv('VITE_API_MODE', 'live');
    vi.stubEnv('VITE_AUTH_MODE', 'none');
    vi.resetModules();
    const sent: string[] = [];
    server.use(http.post('*/api/turn', async ({ request }) => {
      sent.push(((await request.json()) as { text: string }).text);
      return sent.length === 1 ? answer('Chili is okay for diabetes.', [{ id: 'diabetes', label: 'Diabetes' }])
        : answer('Chili is high in sodium.', [{ id: 'hypertension', label: 'High blood pressure' }]);
    }));
    presetStart();
    const { renderApp } = await import('./renderApp');
    renderApp();
    await userEvent.type(screen.getByLabelText(/message/i, { selector: '#chat-input' }), 'can I have chili? my sugar runs high');
    await userEvent.click(screen.getByRole('button', { name: 'Send' }));
    expect(await screen.findByText('Checked against:')).toBeInTheDocument();
    expect(screen.getByText('Diabetes')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Change' }));
    await userEvent.click(screen.getByRole('button', { name: 'High blood pressure' }));
    expect(await screen.findByText('Chili is high in sodium.')).toBeInTheDocument();
    expect(sent[1]).toBe('Check it for High blood pressure instead');
  });
});
