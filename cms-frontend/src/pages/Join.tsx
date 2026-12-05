import { FormEvent, useEffect, useState } from 'react';
import { api, ApiError, InvitePreview } from '../api';
import { AuthError, clearSession, signIn } from '../auth';
import { Banner, Spinner } from '../ui';

const CAN = {
  owner: 'As its owner you update its food list each day and invite your own staff.',
  staff: 'As staff you update its food list each day.',
};

/** Opened from an invite link (#/invite/<token>): the only way to get a pantry inventory account. The email is the
 * one the invite was made for and cannot be changed. A new person chooses a password; someone who already has a
 * pantry account (another pantry) signs in with it to add this pantry. */
export default function Join({ token, signedIn, onJoined }: { token: string; signedIn: boolean; onJoined: (pantryId: string) => void }) {
  const [invite, setInvite] = useState<InvitePreview | null>(null);
  const [loadError, setLoadError] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState('');
  const [wrongAccount, setWrongAccount] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => { api.previewInvite(token).then(setInvite).catch((e) => setLoadError(e.message)); }, [token]);

  async function run(fn: () => Promise<void>) {
    setBusy(true);
    setError('');
    try {
      await fn();
    } catch (e) {
      if (e instanceof ApiError && e.status === 403) setWrongAccount(true);
      setError(e instanceof ApiError || e instanceof AuthError ? e.message : 'Something went wrong. Try again.');
    } finally {
      setBusy(false);
    }
  }

  const create = (e: FormEvent) => {
    e.preventDefault();
    if (password !== confirm) { setError('The two passwords are not the same.'); return; }
    run(async () => {
      const r = await api.register(token, password);
      await signIn(r.email, password);
      onJoined(r.pantry_id);
    });
  };

  const addToAccount = (e: FormEvent) => {
    e.preventDefault();
    run(async () => {
      if (!signedIn) await signIn(invite!.email, password);
      const r = await api.acceptInvite(token);
      onJoined(r.pantry_id);
    });
  };

  const shell = (body: React.ReactNode) => (
    <main className="mx-auto flex min-h-screen max-w-lg flex-col justify-center px-4 py-10">
      <p className="text-sm font-semibold uppercase tracking-wide text-primary">FoodPath · Pantry inventory</p>
      {body}
    </main>
  );

  if (loadError) return shell(<div className="mt-4 space-y-3"><h1 className="text-2xl font-bold">This invite link doesn't work</h1><Banner kind="warn">{loadError}</Banner></div>);
  if (!invite) return shell(<div className="mt-6"><Spinner /></div>);

  const emailBox = (
    <div>
      <label className="label" htmlFor="jemail">Email</label>
      <input id="jemail" className="input cursor-not-allowed bg-neutral-soft text-ink-muted" type="email" value={invite.email} readOnly
             aria-readonly="true" tabIndex={-1} />
      <p className="mt-1 text-sm text-ink-muted">The account is for the address this invitation was sent to.</p>
    </div>
  );

  return shell(
    <div className="mt-2 space-y-5">
      <header>
        <h1 className="text-2xl font-bold">
          {invite.has_account ? `Add ${invite.pantry_name} to your pantry account` : `Create your account to manage ${invite.pantry_name}`}
        </h1>
        <div className="card mt-4 space-y-1">
          <p className="text-lg font-semibold">{invite.pantry_name}</p>
          {invite.pantry_place && <p className="text-ink-muted">{invite.pantry_place}</p>}
          <p>You've been invited as {invite.role === 'owner' ? 'the pantry owner' : 'pantry staff'}. {CAN[invite.role]}</p>
        </div>
        <p className="mt-3 text-sm text-ink-muted">
          This account is only for managing your pantry's food on FoodPath. It is separate from the FoodPath app: an app
          account does not work here, and this account does not work in the app.
        </p>
      </header>

      {invite.has_account ? (
        <form onSubmit={addToAccount} className="card space-y-4">
          <h2 className="text-lg font-semibold">{signedIn ? 'Confirm' : 'Sign in to accept'}</h2>
          {error && <Banner kind="warn">{error}</Banner>}
          {emailBox}
          {!signedIn && (
            <div>
              <label className="label" htmlFor="jpw">Your pantry account password</label>
              <input id="jpw" className="input" type="password" required autoComplete="current-password" value={password}
                     onChange={(e) => setPassword(e.target.value)} />
            </div>
          )}
          <button className="btn-primary w-full" disabled={busy}>{busy ? 'Please wait…' : `Add ${invite.pantry_name}`}</button>
          {wrongAccount && signedIn && (
            <button type="button" className="btn-ghost w-full" onClick={() => { clearSession(); window.location.reload(); }}>
              Sign out, then sign in as {invite.email}
            </button>
          )}
        </form>
      ) : (
        <form onSubmit={create} className="card space-y-4">
          <h2 className="text-lg font-semibold">Choose your password</h2>
          {error && <Banner kind="warn">{error}</Banner>}
          {emailBox}
          <div>
            <label className="label" htmlFor="jpw">Password</label>
            <input id="jpw" className="input" type="password" required minLength={10} autoComplete="new-password" value={password}
                   onChange={(e) => setPassword(e.target.value)} />
            <p className="mt-1 text-sm text-ink-muted">At least 10 characters, with upper and lower case letters and a number.</p>
          </div>
          <div>
            <label className="label" htmlFor="jpw2">Type it again</label>
            <input id="jpw2" className="input" type="password" required autoComplete="new-password" value={confirm}
                   onChange={(e) => setConfirm(e.target.value)} />
          </div>
          <button className="btn-primary w-full" disabled={busy}>{busy ? 'Creating your account…' : 'Create account'}</button>
        </form>
      )}
      <p className="text-sm text-ink-muted">This link works once.</p>
    </div>,
  );
}
