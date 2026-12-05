import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { server } from './server';

afterEach(() => { vi.unstubAllEnvs(); vi.resetModules(); });

describe('forgot password (Cognito mode)', () => {
  it('sends a code, sets the new password and signs straight in', async () => {
    vi.stubEnv('VITE_API_MODE', 'live');
    vi.stubEnv('VITE_AUTH_MODE', 'cognito');
    vi.stubEnv('VITE_COGNITO_REGION', 'us-east-1');
    vi.stubEnv('VITE_COGNITO_CLIENT_ID', 'client-123');
    vi.resetModules();
    const calls: { target: string; body: Record<string, any> }[] = [];
    server.use(http.post('https://cognito-idp.us-east-1.amazonaws.com/', async ({ request }) => {
      const target = (request.headers.get('x-amz-target') ?? '').split('.').pop() ?? '';
      calls.push({ target, body: (await request.json()) as Record<string, any> });
      if (target === 'ConfirmForgotPassword' && calls.filter((c) => c.target === target).length === 1)
        return HttpResponse.json({ __type: 'CodeMismatchException', message: 'Invalid code' }, { status: 400 });
      if (target === 'InitiateAuth') return HttpResponse.json({ AuthenticationResult: { AccessToken: 'tok' } });
      return HttpResponse.json({});
    }));
    const { SignInGate } = await import('../components/AccessGate');
    render(<SignInGate><p>inside the app</p></SignInGate>);

    await userEvent.click(await screen.findByRole('button', { name: 'Forgot your password?' }));
    await userEvent.type(screen.getByLabelText('Email'), 'pat@example.com');
    await userEvent.click(screen.getByRole('button', { name: 'Send code' }));
    expect(await screen.findByText(/If pat@example.com has an account, we sent it a code/)).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText('Confirmation code'), '111111');
    await userEvent.type(screen.getByLabelText('New password'), 'NewPassword123');
    await userEvent.click(screen.getByRole('button', { name: 'Set new password' }));
    expect(await screen.findByText("That code didn't work. Check it and try again.")).toBeInTheDocument();

    await userEvent.clear(screen.getByLabelText('Confirmation code'));
    await userEvent.type(screen.getByLabelText('Confirmation code'), '222222');
    await userEvent.click(screen.getByRole('button', { name: 'Set new password' }));
    expect(await screen.findByText('inside the app')).toBeInTheDocument();

    expect(calls.map((c) => c.target)).toEqual(['ForgotPassword', 'ConfirmForgotPassword', 'ConfirmForgotPassword', 'InitiateAuth']);
    expect(calls[0].body).toEqual({ ClientId: 'client-123', Username: 'pat@example.com' });
    expect(calls[2].body).toMatchObject({ Username: 'pat@example.com', ConfirmationCode: '222222', Password: 'NewPassword123' });
  });
});
