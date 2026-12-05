import { FormEvent, useState } from 'react';
import { api, ApiError } from '../api';
import { AUTH_MODE, AuthError, clearSession, completeNewPassword, forgotPassword, NewPasswordRequired, resetPassword, signIn } from '../auth';
import { Banner } from '../ui';

type Step = { kind: 'signin' } | { kind: 'newpw'; challenge: NewPasswordRequired } | { kind: 'forgot' } | { kind: 'reset'; email: string };

/** Sign-in with a pantry inventory account (the CMS's own accounts; a FoodPath app account does not work here). An
 * account with no pantry left is signed straight back out with the reason. */
export default function Login({ onDone, notice = '' }: { onDone: () => void; notice?: string }) {
  const [step, setStep] = useState<Step>({ kind: 'signin' });
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [code, setCode] = useState('');
  const [error, setError] = useState(notice);
  const [info, setInfo] = useState('');
  const [busy, setBusy] = useState(false);

  async function admitted(): Promise<void> {
    try {
      await api.me();
    } catch (e) {
      clearSession();
      throw new AuthError(e instanceof ApiError && e.status === 403 ? e.message : 'Could not check your account. Try again.');
    }
  }

  async function run(fn: () => Promise<void>) {
    setBusy(true);
    setError('');
    try {
      await fn();
    } catch (e) {
      if (e instanceof NewPasswordRequired) {
        setPassword('');
        setStep({ kind: 'newpw', challenge: e });
        setInfo('Welcome! Choose your own password to finish setting up your account.');
      } else setError(e instanceof AuthError ? e.message : 'Something went wrong. Try again.');
    } finally {
      setBusy(false);
    }
  }

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (step.kind === 'signin') run(async () => { await signIn(email.trim(), password); await admitted(); onDone(); });
    if (step.kind === 'newpw') run(async () => { await completeNewPassword(step.challenge, password); await admitted(); onDone(); });
    if (step.kind === 'forgot') run(async () => {
      await forgotPassword(email.trim());
      setStep({ kind: 'reset', email: email.trim() });
      setInfo('If that email has an account, a code is on its way. Enter it below with a new password.');
    });
    if (step.kind === 'reset') run(async () => {
      await resetPassword(step.email, code.trim(), password);
      setStep({ kind: 'signin' });
      setPassword('');
      setInfo('Password changed. Sign in with your new password.');
    });
  };

  const title = { signin: 'Sign in', newpw: 'Choose a new password', forgot: 'Reset your password', reset: 'Enter the code' }[step.kind];
  const local = AUTH_MODE === 'local';

  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center px-4 py-10">
      <p className="text-sm font-semibold uppercase tracking-wide text-primary">FoodPath</p>
      <h1 className="mb-1 text-2xl font-bold">Pantry inventory</h1>
      <p className="mb-6 text-ink-muted">For food pantry owners and staff: share what you have today so FoodPath can point people to it.
        This is a separate account from the FoodPath app.</p>
      <form onSubmit={submit} className="card space-y-4">
        <h2 className="text-lg font-semibold">{title}</h2>
        {info && <Banner kind="ok">{info}</Banner>}
        {error && <Banner kind="warn">{error}</Banner>}
        {(step.kind === 'signin' || step.kind === 'forgot') && (
          <div>
            <label className="label" htmlFor="email">Email</label>
            <input id="email" className="input" type="email" autoComplete="username" required
                   value={email} onChange={(e) => setEmail(e.target.value)} />
          </div>
        )}
        {step.kind === 'reset' && (
          <div>
            <label className="label" htmlFor="code">Code from the email</label>
            <input id="code" className="input" inputMode="numeric" autoComplete="one-time-code" required value={code} onChange={(e) => setCode(e.target.value)} />
          </div>
        )}
        {step.kind !== 'forgot' && (
          <div>
            <label className="label" htmlFor="pw">{step.kind === 'signin' ? 'Password' : 'New password'}</label>
            <input id="pw" className="input" type="password" required minLength={step.kind === 'signin' ? 1 : 10}
                   autoComplete={step.kind === 'signin' ? 'current-password' : 'new-password'}
                   value={password} onChange={(e) => setPassword(e.target.value)} />
            {step.kind !== 'signin' && <p className="mt-1 text-sm text-ink-muted">At least 10 characters, with upper and lower case letters and a number.</p>}
          </div>
        )}
        <button className="btn-primary w-full" disabled={busy}>
          {busy ? 'Please wait…' : step.kind === 'forgot' ? 'Send code' : step.kind === 'signin' ? 'Sign in' : 'Save password'}
        </button>
        {!local && step.kind === 'signin' && (
          <button type="button" className="text-sm font-semibold text-primary underline" onClick={() => { setInfo(''); setError(''); setStep({ kind: 'forgot' }); }}>
            Forgot password?
          </button>
        )}
        {step.kind !== 'signin' && step.kind !== 'newpw' && (
          <button type="button" className="text-sm font-semibold text-primary underline" onClick={() => { setInfo(''); setError(''); setStep({ kind: 'signin' }); }}>
            Back to sign in
          </button>
        )}
      </form>
      <p className="mt-6 text-sm text-ink-muted">No account yet? Accounts are created only from an invite link. Ask your pantry's owner, or
        FoodPath, to send you one.</p>
    </main>
  );
}
