import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { server } from './server';
import { SOUTH_BEND } from './start';

afterEach(() => { vi.unstubAllEnvs(); vi.resetModules(); });

/** "Use my saved home area": the home area saved on the account, offered as the starting point. */
describe('starting point from the saved home area', () => {
  async function card(home?: Record<string, string>) {
    vi.stubEnv('VITE_API_MODE', 'live');
    vi.resetModules();
    const located: Record<string, unknown>[] = [];
    server.use(http.post('*/api/location', async ({ request }) => {
      located.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ ...SOUTH_BEND, label: 'ZIP 46601, Indiana', precision: 'zip' });
    }));
    const { StartPointCard } = await import('../components/StartPoint');
    const onSet = vi.fn();
    render(<StartPointCard onSet={onSet} home={home} />);
    return { located, onSet };
  }

  it('uses the saved ZIP code at once, without asking to confirm', async () => {
    const { located, onSet } = await card({ zipcode: '46601', city: 'South Bend', county: 'St. Joseph' });
    const button = screen.getByRole('button', { name: /Use my saved home area/ });
    expect(button).toHaveTextContent('South Bend 46601');
    await userEvent.click(button);
    await vi.waitFor(() => expect(onSet).toHaveBeenCalledWith(expect.objectContaining({ label: 'ZIP 46601, Indiana' })));
    expect(located).toEqual([{ text: '46601' }]);
    expect(screen.queryByText('Is this right?')).not.toBeInTheDocument();
  });

  it('falls back to the town, then the county', async () => {
    const { located } = await card({ city: 'Goshen' });
    await userEvent.click(screen.getByRole('button', { name: /Use my saved home area/ }));
    await vi.waitFor(() => expect(located).toEqual([{ text: 'Goshen, IN' }]));
    const { homeQuery } = await import('../components/StartPoint');
    expect(homeQuery({ county: 'Monroe' })).toEqual({ text: 'Monroe County, IN', name: 'Monroe County' });
  });

  it('is not offered without a saved home area', async () => {
    await card({});
    expect(screen.queryByRole('button', { name: /saved home area/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Use my current location' })).toBeInTheDocument();
  });
});
