import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { server } from './server';

afterEach(() => { vi.unstubAllEnvs(); vi.resetModules(); vi.restoreAllMocks(); sessionStorage.clear(); window.history.replaceState(null, '', '/'); });

/** "Try as a guest": the app without an account, which keeps nothing (no profile, saved plans, meals or settings). */
async function live() {
  vi.stubEnv('VITE_API_MODE', 'live');
  vi.stubEnv('VITE_AUTH_MODE', 'cognito');
  vi.stubEnv('VITE_COGNITO_REGION', 'us-east-1');
  vi.stubEnv('VITE_COGNITO_CLIENT_ID', 'app-client');
  vi.stubEnv('VITE_COGNITO_SIGN_UP', '1');
  vi.resetModules();
  const asked: string[] = [];
  server.use(
    http.get('*/api/me', () => { asked.push('/api/me'); return HttpResponse.json({}, { status: 401 }); }),
    http.get('*/api/plans', () => { asked.push('/api/plans'); return HttpResponse.json({}, { status: 401 }); }),
    http.post('https://cognito-idp.us-east-1.amazonaws.com/', () => HttpResponse.json({ AuthenticationResult: { AccessToken: 'tok' } })),
  );
  return { asked, auth: await import('../api/auth') };
}

describe('try as a guest', () => {
  it('opens the app without an account, and goes back to create one', async () => {
    const { auth } = await live();
    const { SignInGate } = await import('../components/AccessGate');
    const { GuestNote } = await import('../components/GuestNote');
    render(<SignInGate><p>inside the app</p><GuestNote /></SignInGate>);
    expect(screen.queryByText('inside the app')).not.toBeInTheDocument();
    await userEvent.click(await screen.findByRole('button', { name: 'Try as a guest' }));
    expect(screen.getByText('inside the app')).toBeInTheDocument();
    expect(auth.isGuest()).toBe(true);
    expect(auth.hasAccount()).toBe(false);

    await userEvent.click(screen.getByRole('button', { name: 'Create a free account' }));
    expect(auth.isGuest()).toBe(false);
    // the sign-in page covers the app, which stays underneath (inert) so the conversation is still there
    const gate = within(document.querySelector<HTMLElement>('.fixed')!);
    expect(gate.getByRole('heading', { name: 'Create an account' })).toBeInTheDocument();
    expect(gate.getByRole('button', { name: 'Try as a guest' })).toBeInTheDocument();
    await userEvent.click(gate.getByRole('button', { name: 'Back to sign in' }));
    await userEvent.type(gate.getByLabelText('Email'), 'me@example.com');
    await userEvent.type(gate.getByLabelText('Password'), 'Secret12345');
    await userEvent.click(gate.getByRole('button', { name: 'Sign in' }));
    await vi.waitFor(() => expect(auth.getToken()).toBe('tok'));
    expect(screen.getByText('inside the app')).toBeInTheDocument();
    expect(document.querySelector('.fixed')).toBeNull();           // the sign-in page is gone
    expect(auth.isGuest()).toBe(false);
  });

  it('shows the account settings greyed out and asks the server for no account data', async () => {
    const { asked, auth } = await live();
    auth.startGuest();
    const { renderApp } = await import('./renderApp');
    renderApp('/account', '');
    expect(await screen.findByRole('heading', { name: "You're using FoodPath as a guest" })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /About you/ })).not.toBeInTheDocument();
    expect(screen.getAllByText('Needs an account')).toHaveLength(7);
    expect(screen.queryByRole('button', { name: 'Sign out' })).not.toBeInTheDocument();
    renderApp('/account/privacy', '');
    expect(await screen.findAllByRole('heading', { name: "You're using FoodPath as a guest" })).toHaveLength(2);
    expect(screen.queryByLabelText(/Keep my answers/)).not.toBeInTheDocument();
    renderApp('/plans', '');
    expect(await screen.findByText(/Plans aren't kept for guests/)).toBeInTheDocument();
    expect(asked).toEqual([]);
  });
});
