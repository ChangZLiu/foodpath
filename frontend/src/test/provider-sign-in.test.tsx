import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { server } from './server';

afterEach(() => { vi.unstubAllEnvs(); vi.resetModules(); vi.restoreAllMocks(); sessionStorage.clear(); window.history.replaceState(null, '', '/'); });

/** One sign-in page, two kinds of account: FoodPath's pool for people looking for food, the CMS's pool for pantries. */
async function setup(responses: (target: string, body: Record<string, any>) => Response) {
  vi.stubEnv('VITE_API_MODE', 'live');
  vi.stubEnv('VITE_AUTH_MODE', 'cognito');
  vi.stubEnv('VITE_COGNITO_REGION', 'us-east-1');
  vi.stubEnv('VITE_COGNITO_CLIENT_ID', 'app-client');
  vi.stubEnv('VITE_CMS_COGNITO_CLIENT_ID', 'cms-client');
  vi.stubEnv('VITE_COGNITO_SIGN_UP', '1');
  vi.resetModules();
  const calls: { target: string; body: Record<string, any> }[] = [];
  server.use(http.post('https://cognito-idp.us-east-1.amazonaws.com/', async ({ request }) => {
    const target = (request.headers.get('x-amz-target') ?? '').split('.').pop() ?? '';
    const body = (await request.json()) as Record<string, any>;
    calls.push({ target, body });
    return responses(target, body);
  }));
  const auth = await import('../api/auth');
  const opened: string[] = [];
  auth.leave.open = (u: string) => { opened.push(u); };
  const { SignInGate } = await import('../components/AccessGate');
  return { calls, opened, auth, SignInGate };
}

describe('sign in as a food pantry', () => {
  it('signs in with the pantry account pool and opens the CMS', async () => {
    const { calls, opened, SignInGate } = await setup(() => HttpResponse.json({ AuthenticationResult: { AccessToken: 'cms-tok' } }));
    render(<SignInGate><p>inside the app</p></SignInGate>);
    await userEvent.click(await screen.findByRole('button', { name: 'Sign in as a food provider' }));
    expect(screen.getByRole('heading', { name: 'Welcome, food provider' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Create an account/ })).not.toBeInTheDocument();   // invite only
    await userEvent.type(screen.getByLabelText('Email'), 'staff@pantry.org');
    await userEvent.type(screen.getByLabelText('Password'), 'Secret12345');
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    await vi.waitFor(() => expect(opened).toEqual(['/cms/index.html']));
    expect(calls[0].body).toMatchObject({ ClientId: 'cms-client', AuthParameters: { USERNAME: 'staff@pantry.org' } });
    expect(sessionStorage.getItem('fpcms_token')).toBe('cms-tok');       // where the CMS reads it
    expect(sessionStorage.getItem('fp_token')).toBeNull();               // never a FoodPath sign-in
    expect(screen.queryByText('inside the app')).not.toBeInTheDocument();
  });

  it('asks for a new password on the first sign-in with a temporary one', async () => {
    const { calls, opened, SignInGate } = await setup((target) => target === 'InitiateAuth'
      ? HttpResponse.json({ ChallengeName: 'NEW_PASSWORD_REQUIRED', Session: 'sess' })
      : HttpResponse.json({ AuthenticationResult: { AccessToken: 'cms-tok' } }));
    window.history.replaceState(null, '', '/?as=provider');           // where the CMS sends signed-out staff
    render(<SignInGate><p>inside the app</p></SignInGate>);
    expect(await screen.findByRole('heading', { name: 'Welcome, food provider' })).toBeInTheDocument();
    expect(window.location.search).toBe('');
    await userEvent.type(screen.getByLabelText('Email'), 'admin@foodpath.org');
    await userEvent.type(screen.getByLabelText('Password'), 'Temp-pass-1');
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    await userEvent.type(await screen.findByLabelText('New password'), 'MyOwnPassword1');
    await userEvent.click(screen.getByRole('button', { name: 'Set new password' }));
    await vi.waitFor(() => expect(opened).toEqual(['/cms/index.html']));
    expect(calls[1]).toMatchObject({ target: 'RespondToAuthChallenge',
      body: { ClientId: 'cms-client', Session: 'sess', ChallengeResponses: { USERNAME: 'admin@foodpath.org', NEW_PASSWORD: 'MyOwnPassword1' } } });
  });

  it('people looking for food still sign in to the app with its own pool', async () => {
    const { calls, opened, SignInGate } = await setup(() => HttpResponse.json({ AuthenticationResult: { AccessToken: 'app-tok' } }));
    window.history.replaceState(null, '', '/?as=provider&notice=This%20account%20has%20no%20pantry.');
    render(<SignInGate><p>inside the app</p></SignInGate>);
    expect(await screen.findByText('This account has no pantry.')).toBeInTheDocument();      // the CMS's reason
    await userEvent.click(screen.getByRole('button', { name: 'Looking for food help? Sign in here' }));
    expect(screen.getByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Create an account/ })).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText('Email'), 'pat@example.com');
    await userEvent.type(screen.getByLabelText('Password'), 'Secret12345');
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByText('inside the app')).toBeInTheDocument();
    expect(calls[0].body.ClientId).toBe('app-client');
    expect(opened).toEqual([]);
  });
});
