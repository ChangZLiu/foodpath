import { FormEvent, Fragment, ReactNode, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { useTranslation } from 'react-i18next';
import { AUTH_MODE, AuthErrorCode, confirmSignUp, forgotPassword, getToken, GUEST_ENABLED, isGuest, NewPasswordRequired, PROVIDER_SIGN_IN, providerForgotPassword,
  providerNewPassword, providerResetPassword, providerSignIn, resendCode, resetPassword, SIGN_UP_ENABLED, signIn, SignInError, signUp,
  startGuest, subscribeToken, takeWantedStep } from '../api/auth';
import { BASE_URL } from '../api/client';
import { ACCESS_CODE } from '../config/app';
import { storage } from '../platform';
import { LangButton } from './Header';
import { LogoIcon } from './icons';

function GatePage({ title, body, children }: { title: string; body: string; children: ReactNode }) {
  const { t } = useTranslation();
  return (
    // clear of the phone's status bar and home indicator (the app's own screens get this from the page frame)
    <main className="mx-auto flex min-h-dvh max-w-md flex-col justify-center px-6 pt-[max(1.5rem,env(safe-area-inset-top))] pb-[max(1.5rem,env(safe-area-inset-bottom))]">
      <div className="mb-8 flex items-center justify-between"><LogoIcon size={48} /><LangButton /></div>
      <h1 className="text-2xl font-bold">{title}</h1>
      <p className="mt-1 text-ink-muted">{body}</p>
      {children}
      <p className="mt-4 text-center text-sm text-ink-muted">{t('app.disclaimer')}</p>
    </main>
  );
}

const inputClass = 'min-h-[52px] w-full rounded-btn border border-border-strong bg-surface px-3';

/** Cosmetic invite code (design.md §10.6). Real protection is the backend's sign-in, or nginx basic auth for the demo. */
export function AccessGate({ children }: { children: ReactNode }) {
  const { t } = useTranslation();
  const [ok, setOk] = useState(() => !ACCESS_CODE || storage.get('fp_access') === '1');
  const [code, setCode] = useState('');
  const [wrong, setWrong] = useState(false);
  if (ok) return <>{children}</>;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (code.trim() === ACCESS_CODE) { storage.set('fp_access', '1'); setOk(true); } else setWrong(true);
  };
  return (
    <GatePage title={t('gate.title')} body={t('gate.body')}>
      <form className="mt-6 space-y-3" onSubmit={submit}>
        <label htmlFor="gate-code" className="block font-bold">{t('gate.label')}</label>
        <input id="gate-code" value={code} autoComplete="off" aria-invalid={wrong} aria-describedby={wrong ? 'gate-error' : undefined}
          onChange={(e) => { setCode(e.target.value); setWrong(false); }} className={inputClass} />
        {wrong && <p id="gate-error" role="alert" className="text-warn">{t('gate.wrong')}</p>}
        <button type="submit" className="min-h-[52px] w-full rounded-btn bg-primary font-bold text-white">{t('gate.submit')}</button>
      </form>
    </GatePage>
  );
}

type GateStep = 'signin' | 'signup' | 'confirm' | 'forgot' | 'reset' | 'newpw';
type Role = 'user' | 'provider';

/** ?as=provider (the CMS sends signed-out pantry staff here) opens the provider sign-in; ?notice= carries
 * the CMS's reason when it refused an account. Both are read once and taken out of the address. */
function readLanding(): { provider: boolean; notice: string } {
  const q = new URLSearchParams(window.location.search);
  const out = { provider: PROVIDER_SIGN_IN && q.get('as') === 'provider', notice: (q.get('notice') ?? '').slice(0, 300) };
  if (q.has('as') || q.has('notice')) window.history.replaceState(null, '', window.location.pathname + window.location.hash);
  return out;
}

/** Sign in, create an account, or try the app as a guest (GUEST_ENABLED: the backend then runs without REQUIRE_SIGN_IN
 * and answers guests' chat and map requests, keeping nothing for them). */
export function SignInGate({ children }: { children: ReactNode }) {
  const { t } = useTranslation();
  const token = useSyncExternalStore(subscribeToken, getToken);
  const guest = useSyncExternalStore(subscribeToken, isGuest);
  // the app is remounted (fresh caches, pages re-read the account) when it changes between a guest and an account;
  // while the sign-in page covers it, it stays as it was
  const kind = useRef<'user' | 'guest'>('user');
  if (token) kind.current = 'user'; else if (guest) kind.current = 'guest';
  const [step, setStep] = useState<GateStep>('signin');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<AuthErrorCode>();
  const [notice, setNotice] = useState<'codeSent' | 'confirmed' | 'resetCodeSent' | 'passwordReset'>();
  const signedIn = useRef(false);
  const [landing] = useState(readLanding);
  const [role, setRole] = useState<Role>(landing.provider ? 'provider' : 'user');
  // pantry staff sent here from the CMS see the sign-in page even when this browser also holds a FoodPath sign-in
  const [providerFirst, setProviderFirst] = useState(landing.provider);
  const [cmsNotice, setCmsNotice] = useState(landing.notice);
  const [challenge, setChallenge] = useState<NewPasswordRequired>();
  useEffect(() => subscribeToken(() => {      // a guest's "Create an account" / "Sign in" opens that page
    const want = takeWantedStep();
    if (want) { setRole('user'); setProviderFirst(false); setStep(want === 'signup' && !SIGN_UP_ENABLED ? 'signin' : want); setError(undefined); setNotice(undefined); }
  }), []);
  if (AUTH_MODE === 'none') return <>{children}</>;
  const provider = role === 'provider';
  const inside = (!!token || guest) && !providerFirst;
  if (inside) signedIn.current = true;
  const go = (next: GateStep) => { setStep(next); setError(undefined); setNotice(undefined); setCode(''); };
  const run = async (e: { preventDefault(): void }, action: () => Promise<void>) => {
    e.preventDefault();
    setBusy(true);
    setError(undefined);
    setNotice(undefined);
    setCmsNotice('');
    try {
      await action();
    } catch (err) {
      if (err instanceof NewPasswordRequired) { setChallenge(err); setPassword(''); go('newpw'); return; }
      const c = err instanceof SignInError ? err.code : 'network';
      if (c === 'unconfirmed' && SIGN_UP_ENABLED) go('confirm');
      setError(c);
    } finally {
      setBusy(false);
    }
  };
  const email = username.trim();
  const submitSignIn = (e: FormEvent) => run(e, async () => {
    if (provider) { await providerSignIn(BASE_URL, email, password); return; }     // leaves for the CMS
    await signIn(BASE_URL, email, password);
    setPassword('');
    setProviderFirst(false);
  });
  const submitNewPassword = (e: FormEvent) => run(e, async () => { if (challenge) await providerNewPassword(challenge, password); });
  const submitSignUp = (e: FormEvent) => run(e, async () => { await signUp(email, password); go('confirm'); setNotice('codeSent'); });
  const submitConfirm = (e: FormEvent) => run(e, async () => {
    await confirmSignUp(email, code.trim());
    if (password) {
      await signIn(BASE_URL, email, password);
      setPassword('');
    } else {
      go('signin');
      setNotice('confirmed');
    }
  });
  const resend = (e: { preventDefault(): void }) => run(e, async () => { await resendCode(email); setNotice('codeSent'); });
  const forgot = provider ? providerForgotPassword : forgotPassword;
  const submitForgot = (e: FormEvent) => run(e, async () => { await forgot(email); setPassword(''); go('reset'); setNotice('resetCodeSent'); });
  const submitReset = (e: FormEvent) => run(e, async () => {
    if (provider) {
      await providerResetPassword(email, code.trim(), password);
      await providerSignIn(BASE_URL, email, password);     // straight in with the new password
      return;
    }
    await resetPassword(email, code.trim(), password);
    await signIn(BASE_URL, email, password);
    setPassword('');
    setProviderFirst(false);
  });
  const resendReset = (e: { preventDefault(): void }) => run(e, async () => { await forgot(email); setNotice('resetCodeSent'); });
  const choose = (next: Role) => {
    setRole(next);
    go('signin');
    setCmsNotice('');
    if (next === 'user' && token) setProviderFirst(false);     // already signed in to FoodPath: straight back to the app
  };
  const userField = (
    <>
      <label htmlFor="auth-user" className="block font-bold">{t(AUTH_MODE === 'cognito' ? 'auth.email' : 'auth.username')}</label>
      <input id="auth-user" value={username} required autoCapitalize="none" autoCorrect="off" spellCheck={false}
        autoComplete="username" type={AUTH_MODE === 'cognito' ? 'email' : 'text'} onChange={(e) => setUsername(e.target.value)} className={inputClass} />
    </>
  );
  const messages = (
    <>
      {cmsNotice && <p role="alert" className="text-warn">{cmsNotice}</p>}
      {notice && <p role="status" className="text-primary">{t(`auth.${notice}`, { email })}</p>}
      {error && <p id="auth-error" role="alert" className="text-warn">{t(`auth.${error}`)}</p>}
    </>
  );
  const submitButton = (label: string) => (
    <button type="submit" disabled={busy} className="min-h-[52px] w-full rounded-btn bg-primary font-bold text-white disabled:opacity-60">
      {t(busy ? 'auth.submitting' : label)}
    </button>
  );
  const linkButton = (label: string, onClick: () => void) => (
    <button type="button" onClick={onClick} className="min-h-[44px] w-full font-bold text-primary underline">{t(label)}</button>
  );

  const guestButton = (
    <div className="pt-4">
      <div className="flex items-center gap-3 text-sm text-ink-muted" aria-hidden><span className="h-px flex-1 bg-border" />{t('auth.or')}<span className="h-px flex-1 bg-border" /></div>
      <button type="button" onClick={() => { setPassword(''); setProviderFirst(false); startGuest(); }}
        className="mt-3 min-h-[52px] w-full rounded-btn border-2 border-primary bg-surface font-bold text-primary">{t('auth.guest')}</button>
      <p className="mt-1 text-center text-sm text-ink-muted">{t('auth.guestHint')}</p>
    </div>
  );

  const forms: Record<GateStep, ReactNode> = {
    signin: (
      <form className="mt-6 space-y-3" onSubmit={submitSignIn}>
        {userField}
        <label htmlFor="auth-password" className="block font-bold">{t('auth.passwordLabel')}</label>
        <input id="auth-password" value={password} required type="password" autoComplete="current-password"
          aria-invalid={!!error} aria-describedby={error ? 'auth-error' : undefined} onChange={(e) => setPassword(e.target.value)} className={inputClass} />
        {messages}
        {submitButton('auth.submit')}
        {AUTH_MODE === 'cognito' && linkButton('auth.toForgot', () => { setPassword(''); go('forgot'); })}
        {SIGN_UP_ENABLED && !provider && linkButton('auth.toSignUp', () => go('signup'))}
        {provider && <p className="pt-2 text-sm text-ink-muted">{t('auth.providerInvite')}</p>}
        {PROVIDER_SIGN_IN && linkButton(provider ? 'auth.toUser' : 'auth.toProvider', () => choose(provider ? 'user' : 'provider'))}
        {GUEST_ENABLED && !provider && guestButton}
      </form>
    ),
    newpw: (
      <form className="mt-6 space-y-3" onSubmit={submitNewPassword}>
        <label htmlFor="auth-first-password" className="block font-bold">{t('auth.newPassword')}</label>
        <input id="auth-first-password" value={password} required minLength={10} type="password" autoComplete="new-password"
          aria-describedby="auth-first-hint" onChange={(e) => setPassword(e.target.value)} className={inputClass} />
        <p id="auth-first-hint" className="text-sm text-ink-muted">{t('auth.passwordHint')}</p>
        {messages}
        {submitButton('auth.setNewPassword')}
        {linkButton('auth.toSignIn', () => go('signin'))}
      </form>
    ),
    forgot: (
      <form className="mt-6 space-y-3" onSubmit={submitForgot}>
        {userField}
        {messages}
        {submitButton('auth.sendResetCode')}
        {linkButton('auth.toSignIn', () => go('signin'))}
      </form>
    ),
    reset: (
      <form className="mt-6 space-y-3" onSubmit={submitReset}>
        {userField}
        <label htmlFor="auth-reset-code" className="block font-bold">{t('auth.code')}</label>
        <input id="auth-reset-code" value={code} required inputMode="numeric" autoComplete="one-time-code"
          aria-invalid={!!error} aria-describedby={error ? 'auth-error' : undefined} onChange={(e) => setCode(e.target.value)} className={inputClass} />
        <label htmlFor="auth-reset-password" className="block font-bold">{t('auth.newPassword')}</label>
        <input id="auth-reset-password" value={password} required minLength={10} type="password" autoComplete="new-password"
          aria-describedby="auth-reset-hint" onChange={(e) => setPassword(e.target.value)} className={inputClass} />
        <p id="auth-reset-hint" className="text-sm text-ink-muted">{t('auth.passwordHint')}</p>
        {messages}
        {submitButton('auth.setNewPassword')}
        <button type="button" disabled={busy || !email} onClick={resendReset} className="min-h-[44px] w-full font-bold text-primary underline disabled:opacity-60">
          {t('auth.resend')}
        </button>
        {linkButton('auth.toSignIn', () => go('signin'))}
      </form>
    ),
    signup: (
      <form className="mt-6 space-y-3" onSubmit={submitSignUp}>
        {userField}
        <label htmlFor="auth-new-password" className="block font-bold">{t('auth.passwordLabel')}</label>
        <input id="auth-new-password" value={password} required minLength={10} type="password" autoComplete="new-password"
          aria-invalid={!!error} aria-describedby="auth-password-hint" onChange={(e) => setPassword(e.target.value)} className={inputClass} />
        <p id="auth-password-hint" className="text-sm text-ink-muted">{t('auth.passwordHint')}</p>
        {messages}
        {submitButton('auth.signUp')}
        {linkButton('auth.toSignIn', () => go('signin'))}
        {GUEST_ENABLED && guestButton}
      </form>
    ),
    confirm: (
      <form className="mt-6 space-y-3" onSubmit={submitConfirm}>
        {userField}
        <label htmlFor="auth-code" className="block font-bold">{t('auth.code')}</label>
        <input id="auth-code" value={code} required inputMode="numeric" autoComplete="one-time-code"
          aria-invalid={!!error} aria-describedby={error ? 'auth-error' : undefined} onChange={(e) => setCode(e.target.value)} className={inputClass} />
        {messages}
        {submitButton('auth.confirm')}
        <button type="button" disabled={busy || !email} onClick={resend} className="min-h-[44px] w-full font-bold text-primary underline disabled:opacity-60">
          {t('auth.resend')}
        </button>
        {linkButton('auth.toSignIn', () => go('signin'))}
      </form>
    ),
  };
  const titles: Record<GateStep, [string, string]> = {
    signin: ['auth.title', 'auth.body'], signup: ['auth.signUpTitle', 'auth.signUpBody'], confirm: ['auth.confirmTitle', 'auth.confirmBody'],
    forgot: ['auth.forgotTitle', 'auth.forgotBody'], reset: ['auth.resetTitle', 'auth.resetBody'],
    newpw: ['auth.firstPasswordTitle', 'auth.firstPasswordBody'],
  };
  if (provider) titles.signin = ['auth.providerTitle', 'auth.providerBody'];     // "Welcome, food provider"
  const body = titles[step][1];
  const gate = !inside && (
    <GatePage title={t(titles[step][0])} body={t(body)}>{forms[step]}</GatePage>
  );
  if (!signedIn.current) return <>{gate}</>;
  // A guest who chose "Sign in" or "Create an account", or a token that expires mid-conversation: the app stays mounted
  // underneath, so the conversation (and a failed turn's retry) is still there afterwards.
  return (
    <>
      <div className="contents" {...(inside ? {} : { inert: '' })}><Fragment key={kind.current}>{children}</Fragment></div>
      {gate && <div className="fixed inset-0 z-[2000] overflow-y-auto bg-bg">{gate}</div>}
    </>
  );
}
