import { QueryClient } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { AppRoutes, Providers } from '../App';
import { nextDate } from '../lib/mapPreset';

describe('the map from a search without a plan', () => {
  it('turns the day asked for into its next date', () => {
    const sat = new Date(2026, 10, 14, 15, 0);                 // Saturday 14 November 2026
    expect(nextDate('sat', sat)).toBe('2026-11-14');           // today
    expect(nextDate('mon', sat)).toBe('2026-11-16');
    expect(nextDate('someday', sat)).toBeUndefined();
  });

  it('opens with the filters the answers set', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const preset = { day: '2026-11-16', documents: ['photo_id', 'proof_of_address'], eligibility: ['senior'], mode: 'transit' };
    render(<MemoryRouter initialEntries={[{ pathname: '/map', search: '?now=2026-10-15T10:30', state: { preset } }]}>
      <Providers client={client}><AppRoutes /></Providers></MemoryRouter>);
    expect(await screen.findByText('Filtered by your answers in the chat. Change any filter to see more.')).toBeInTheDocument();
    expect(screen.getByLabelText('Day')).toHaveValue('2026-11-16');
    expect(screen.getByLabelText('Documents you have: Photo ID (license, passport), Proof of address')).toBeInTheDocument();
    expect(screen.getByLabelText('Open to: Senior (60+)')).toBeInTheDocument();
    expect(screen.getByLabelText('Getting there')).toHaveDisplayValue('Bus or train');
  });

  it('none of the documents is an answer too', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<MemoryRouter initialEntries={[{ pathname: '/map', search: '?now=2026-10-15T10:30', state: { preset: { documents: ['nothing'] } } }]}>
      <Providers client={client}><AppRoutes /></Providers></MemoryRouter>);
    expect(await screen.findByLabelText('Documents you have: I have none')).toBeInTheDocument();
  });
});

describe('the "See places on the map" button', () => {
  it('is on the no-plan notice and the busy notice, and opens the map', async () => {
    const { Route, Routes } = await import('react-router-dom');
    const { default: userEvent } = await import('@testing-library/user-event');
    const { NoPlanNotice, PlanFailed } = await import('../components/chat');
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const page = (el: JSX.Element) => render(
      <MemoryRouter initialEntries={['/']}><Providers client={client}>
        <Routes><Route path="/" element={el} /><Route path="/map" element={<p>the map</p>} /></Routes>
      </Providers></MemoryRouter>);
    const a = page(<NoPlanNotice reason="Nothing fit." details={[]} onStartOver={() => {}} />);
    await userEvent.click(screen.getByRole('button', { name: 'See places on the map' }));
    expect(await screen.findByText('the map')).toBeInTheDocument();
    a.unmount();
    page(<PlanFailed message="FoodPath is busy." hasPlan={false} retryable onRetry={() => {}} onStartOver={() => {}} />);
    expect(screen.getByRole('button', { name: 'See places on the map' })).toBeInTheDocument();
  });
});
