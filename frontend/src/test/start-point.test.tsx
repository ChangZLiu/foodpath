import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { server } from './server';
import { SOUTH_BEND } from './start';

afterEach(() => { vi.unstubAllEnvs(); vi.resetModules(); vi.unstubAllGlobals(); });

const SID = 'c'.repeat(32);
const question = (q: Record<string, unknown>) => new HttpResponse(
  `event: session\ndata: ${JSON.stringify({ type: 'session', session_id: SID, trace_id: 't' })}\n\n`
  + `event: question\ndata: ${JSON.stringify({ type: 'question', reason: 'r', ...q })}\n\n`,
  { headers: { 'content-type': 'text/event-stream' } });
// the server's reply to a search message without a starting point, and once there is one
const START = { qid: 'start', text: 'Where are you starting from?', fields: ['start'] };
const INTAKE = { qid: 'q', text: 'How do you want to get help?', fields: ['intake_methods'] };

async function live() {
  vi.stubEnv('VITE_API_MODE', 'live');
  vi.stubEnv('VITE_AUTH_MODE', 'none');
  vi.resetModules();
  const turns: Record<string, unknown>[] = [];
  const located: Record<string, unknown>[] = [];
  server.use(
    http.post('*/api/turn', async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      turns.push(body);
      return question(body.origin ? INTAKE : START);
    }),
    http.post('*/api/location', async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      located.push(body);
      if (body.text === 'the big oak tree') return HttpResponse.json({ detail: "I couldn't find that place in Indiana." }, { status: 422 });
      if (body.lat !== undefined) return HttpResponse.json({ ...SOUTH_BEND, label: 'Your current location (ZIP 46601)', precision: 'gps', map_query: '41.675000,-86.253000' });
      return HttpResponse.json(SOUTH_BEND);
    }),
  );
  const { renderApp } = await import('./renderApp');
  renderApp();
  return { turns, located };
}

describe('the starting point (live mode)', () => {
  it('says "I need food" on the button and sends the day picked above it', async () => {
    const { turns } = await live();
    expect(await screen.findByRole('button', { name: 'I need food' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'I need food today' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Tomorrow' }));
    await userEvent.click(screen.getByRole('button', { name: 'I need food' }));
    await screen.findByRole('heading', { name: 'Where are you starting from?' });
    expect(turns[0]).toMatchObject({ text: 'I need food tomorrow' });
  });

  it('is asked only when a food search needs it, a typed address is confirmed, and the message goes again with it', async () => {
    const { turns } = await live();
    const input = await screen.findByLabelText(/message/i, { selector: '#chat-input' });
    expect(input).toBeEnabled();                                   // nothing asked up front: a nutrition question needs no start
    expect(screen.queryByRole('heading', { name: 'Where are you starting from?' })).not.toBeInTheDocument();
    await userEvent.type(input, 'I need food today');
    await userEvent.click(screen.getByRole('button', { name: 'Send' }));
    expect(await screen.findByRole('heading', { name: 'Where are you starting from?' })).toBeInTheDocument();
    expect(turns[0]).toMatchObject({ text: 'I need food today', ask_start: true });
    expect(turns[0].origin).toBeUndefined();
    expect(screen.getByLabelText(/message/i, { selector: '#chat-input' })).toBeDisabled();

    await userEvent.click(screen.getByRole('button', { name: 'Type an address instead' }));
    await userEvent.type(screen.getByLabelText(/Your address/), 'the big oak tree');
    await userEvent.click(screen.getByRole('button', { name: 'Find this place' }));
    expect(await screen.findByRole('alert')).toHaveTextContent("couldn't find that place");

    const box = screen.getByLabelText(/Your address/);
    await userEvent.clear(box);
    await userEvent.type(box, '227 W Jefferson Blvd, South Bend');
    await userEvent.click(screen.getByRole('button', { name: 'Find this place' }));
    expect(await screen.findByText(SOUTH_BEND.label)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Check on the map/ })).toHaveAttribute('href', expect.stringContaining('227%20W%20Jefferson'));
    await userEvent.click(screen.getByRole('button', { name: 'Yes, start here' }));

    expect(screen.getByRole('button', { name: 'Change starting point' })).toBeInTheDocument();
    await screen.findByText('How do you want to get help?');        // the same message, sent again from there
    expect(turns[1]).toMatchObject({ text: 'I need food today' });
    expect(turns[1].origin).toEqual({ lat: 41.675, lon: -86.253, label: SOUTH_BEND.label, precision: 'address', map_query: SOUTH_BEND.map_query });
  });

  it('uses the phone location in one tap, and a refused permission falls back to typing', async () => {
    const getCurrentPosition = vi.fn((ok: PositionCallback) => ok({ coords: { latitude: 41.675, longitude: -86.253 } } as GeolocationPosition));
    vi.stubGlobal('navigator', { ...navigator, geolocation: { getCurrentPosition } });
    const { located } = await live();
    await userEvent.type(await screen.findByLabelText(/message/i, { selector: '#chat-input' }), 'I need food today');
    await userEvent.click(screen.getByRole('button', { name: 'Send' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Use my current location' }));
    expect(await screen.findByText('Your current location (ZIP 46601)')).toBeInTheDocument();
    expect(located[0]).toEqual({ lat: 41.675, lon: -86.253 });

    await userEvent.click(screen.getByRole('button', { name: 'Change starting point' }));
    getCurrentPosition.mockImplementation(((_ok: PositionCallback, fail: PositionErrorCallback) => fail({ code: 1 } as GeolocationPositionError)) as never);
    const card = screen.getByRole('region', { name: 'Where are you starting from?' });
    await userEvent.click(within(card).getByRole('button', { name: 'Use my current location' }));
    expect(await within(card).findByRole('alert')).toHaveTextContent('Location access is off');
    expect(within(card).getByLabelText(/Your address/)).toBeInTheDocument();
  });
});
