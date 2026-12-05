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
const TRAVEL = { qid: 'travel_mode', text: 'How will you get to the food site?', fields: ['travel_mode'], multi: true,
  options: [{ id: 'walk', label: 'Walking' }, { id: 'bike', label: 'Biking' }, { id: 'transit', label: 'Bus or train' },
    { id: 'drive', label: 'Driving or a ride' }, { id: 'unsure', label: 'Not sure' }] };
const DOCS = { qid: '*:group2:0', text: 'Which documents can you bring?', fields: ['available_documents'] };

describe('the travel question', () => {
  it('takes several ways at once, and the answer can be changed later', async () => {
    vi.stubEnv('VITE_API_MODE', 'live');
    vi.stubEnv('VITE_AUTH_MODE', 'none');
    vi.resetModules();
    const bodies: Record<string, unknown>[] = [];
    server.use(http.post('*/api/turn', async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      bodies.push(body);
      return sse(bodies.length === 1 ? TRAVEL : DOCS);
    }));
    presetStart();
    const { renderApp } = await import('./renderApp');
    renderApp();
    await userEvent.type(screen.getByLabelText(/message/i, { selector: '#chat-input' }), 'I need food today');
    await userEvent.click(screen.getByRole('button', { name: 'Send' }));
    await screen.findByText('How will you get to the food site?');

    const done = screen.getByRole('button', { name: 'Done' });
    expect(done).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Walking' }));
    await userEvent.click(screen.getByRole('button', { name: 'Bus or train' }));
    expect(screen.getByRole('button', { name: 'Walking' })).toHaveAttribute('aria-pressed', 'true');
    await userEvent.click(done);
    await screen.findByText('Which documents can you bring?');
    expect(bodies[1]).toMatchObject({ text: 'Walking, Bus or train' });

    const log = screen.getByRole('log');
    await userEvent.click(within(log).getByRole('button', { name: /Change answer/ }));      // the pencil, like other answers
    expect(screen.getByRole('button', { name: 'Bus or train' })).toHaveAttribute('aria-pressed', 'true');   // starts from the answer
    await userEvent.click(screen.getByRole('button', { name: 'Walking' }));
    await userEvent.click(screen.getByRole('button', { name: 'Driving or a ride' }));
    await userEvent.click(screen.getByRole('button', { name: 'Done' }));
    await within(log).findByText('Bus or train, Driving or a ride');
    expect(bodies[bodies.length - 1]).toMatchObject({ session_id: SID, text: 'Bus or train, Driving or a ride', edit_index: 2 });
  });
});

const CHIPS = { qid: '*:group2:0', text: 'Two quick questions, some places ask for these:', fields: ['available_documents', 'eligibility'], multi: true,
  options: [{ id: 'photo_id', label: 'Photo ID', group: 'documents' }, { id: 'lease', label: 'Lease', group: 'documents' },
    { id: 'none_documents', label: 'No documents', group: 'documents' }, { id: 'senior', label: 'Senior', group: 'situation' },
    { id: 'none_situation', label: 'None of these', group: 'situation' }] };

describe('documents and situation chips', () => {
  it('answer each group, with "None" on its own, and send the server labels', async () => {
    vi.stubEnv('VITE_API_MODE', 'live');
    vi.stubEnv('VITE_AUTH_MODE', 'none');
    vi.resetModules();
    const bodies: Record<string, unknown>[] = [];
    server.use(http.post('*/api/turn', async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      bodies.push(body);
      return sse(bodies.length === 1 ? CHIPS : DOCS);
    }));
    presetStart();
    const { renderApp } = await import('./renderApp');
    renderApp();
    await userEvent.type(screen.getByLabelText(/message/i, { selector: '#chat-input' }), 'I need food today');
    await userEvent.click(screen.getByRole('button', { name: 'Send' }));
    const docs = await screen.findByRole('group', { name: 'Documents you can bring' });
    const done = screen.getByRole('button', { name: 'Done' });
    await userEvent.click(within(docs).getByRole('button', { name: 'Photo ID' }));
    await userEvent.click(within(docs).getByRole('button', { name: 'Lease' }));
    expect(done).toBeDisabled();                                                    // the situation group is not answered yet
    await userEvent.click(within(docs).getByRole('button', { name: 'No documents' }));
    expect(within(docs).getByRole('button', { name: 'Photo ID' })).toHaveAttribute('aria-pressed', 'false');   // "None" stands alone
    await userEvent.click(within(docs).getByRole('button', { name: 'Photo ID' }));
    expect(within(docs).getByRole('button', { name: 'No documents' })).toHaveAttribute('aria-pressed', 'false');
    await userEvent.click(screen.getByRole('button', { name: 'Senior (60+)' }));   // shown in the account page's words
    await userEvent.click(done);
    await screen.findByText('Which documents can you bring?');
    expect(bodies[1]).toMatchObject({ text: 'Photo ID; Senior' });
  });
});
