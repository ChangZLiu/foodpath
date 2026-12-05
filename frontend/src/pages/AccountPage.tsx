import { useQuery, useQueryClient } from '@tanstack/react-query';
import { FormEvent, ReactNode, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { MealHistory } from '../components/MealHistory';
import { Link, useParams } from 'react-router-dom';
import { ALLERGENS, COOKING, CONDITION_TAGS, MAX_OTHER_ALLERGIES, conditionWord, deleteAccount, DIETARY, DOCUMENT_TAGS, ELIGIBILITY_TAGS, getCounties, getProfile, Profile, saveProfile,
  setTag, toggle, TRAVEL_MODES } from '../api/account';
import { appView } from '../platform';
import { AUTH_MODE, AuthErrorCode, changeEmail, changePassword, getContact, resendEmailCode, setPhone, SignInError, signOut, toE164,
  verifyEmail } from '../api/auth';
import { ApiError } from '../api/client';
import { BrandHeader, PageHeader } from '../components/Header';
import { GuestNote, useGuest } from '../components/GuestNote';
import { ChevronIcon } from '../components/icons';

const input = 'min-h-[48px] w-full rounded-btn border border-border-strong bg-surface px-3';
const primaryBtn = 'min-h-[48px] rounded-btn bg-primary px-5 font-bold text-white disabled:opacity-60';
const linkBtn = 'min-h-tap font-bold text-primary underline underline-offset-2 disabled:opacity-60';

function Section({ title, body, children }: { title: string; body?: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="rounded-card border border-border bg-surface p-4">
      <h2 className="text-lg font-bold">{title}</h2>
      {body && <p className="mt-0.5 text-sm text-ink-muted">{body}</p>}
      <div className="mt-3 space-y-3">{children}</div>
    </section>
  );
}

function Check({ id, label, checked, onChange, hint }: { id: string; label: string; checked: boolean; onChange: (v: boolean) => void; hint?: string }) {
  return (
    <label htmlFor={id} className="flex min-h-tap items-start gap-3">
      <input id={id} type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} className="mt-1 h-5 w-5 accent-primary" />
      <span>{label}{hint && <span className="block text-sm text-ink-muted">{hint}</span>}</span>
    </label>
  );
}

const authMessage = (e: unknown): AuthErrorCode => (e instanceof SignInError ? e.code : 'network');

/** Email and phone are Cognito attributes of the signed-in account, edited with its access token. */
function ContactSection() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const contact = useQuery({ queryKey: ['contact'], queryFn: getContact, enabled: AUTH_MODE === 'cognito' });
  const [email, setEmail] = useState('');
  const [pendingEmail, setPendingEmail] = useState<string>();
  const [code, setCode] = useState('');
  const [phone, setPhoneText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [notice, setNotice] = useState<string>();
  useEffect(() => { if (contact.data) setPhoneText(contact.data.phone); }, [contact.data]);

  if (AUTH_MODE !== 'cognito') {
    return <Section title={t('account.contact')}><p className="text-ink-muted">{t(AUTH_MODE === 'local' ? 'account.contactLocal' : 'account.contactDemo')}</p></Section>;
  }
  const act = async (e: FormEvent | null, fn: () => Promise<string | undefined>) => {
    e?.preventDefault();
    setBusy(true); setError(undefined); setNotice(undefined);
    try {
      const done = await fn();
      if (done) setNotice(done);
      await qc.invalidateQueries({ queryKey: ['contact'] });
    } catch (err) {
      setError(t(`auth.${authMessage(err)}`));
    } finally {
      setBusy(false);
    }
  };
  const submitEmail = (e: FormEvent) => act(e, async () => {
    const next = email.trim().toLowerCase();
    await changeEmail(next);
    setPendingEmail(next); setEmail('');
    return t('auth.codeSent', { email: next });
  });
  const submitCode = (e: FormEvent) => act(e, async () => {
    await verifyEmail(code.trim());
    setPendingEmail(undefined); setCode('');
    return t('account.emailChanged');
  });
  const submitPhone = (e: FormEvent) => act(e, async () => {
    const value = toE164(phone);
    if (value === null) throw new SignInError('invalid');
    await setPhone(value);
    return t(value ? 'account.phoneSaved' : 'account.phoneRemoved');
  });

  const c = contact.data;
  return (
    <Section title={t('account.contact')} body={t('account.contactBody')}>
      {contact.isLoading && <p className="text-ink-muted">{t('account.loading')}</p>}
      {contact.isError && <p role="alert" className="text-warn">{t('auth.network')}</p>}
      {c && (
        <>
          <div>
            <p className="font-bold">{t('auth.email')}</p>
            <p className="break-all">{c.email} {!c.emailVerified && <span className="text-sm text-warn">({t('account.notVerified')})</span>}</p>
          </div>
          {pendingEmail ? (
            <form onSubmit={submitCode} className="space-y-2">
              <label htmlFor="acct-code" className="block font-bold">{t('account.codeFor', { email: pendingEmail })}</label>
              <input id="acct-code" value={code} required inputMode="numeric" autoComplete="one-time-code" onChange={(e) => setCode(e.target.value)} className={input} />
              <div className="flex flex-wrap items-center gap-4">
                <button type="submit" disabled={busy} className={primaryBtn}>{t('auth.confirm')}</button>
                <button type="button" disabled={busy} className={linkBtn}
                  onClick={() => act(null, async () => { await resendEmailCode(); return t('auth.codeSent', { email: pendingEmail }); })}>{t('auth.resend')}</button>
                <button type="button" disabled={busy} className={linkBtn} onClick={() => { setPendingEmail(undefined); setCode(''); }}>{t('account.cancel')}</button>
              </div>
              <p className="text-sm text-ink-muted">{t('account.oldEmailStays')}</p>
            </form>
          ) : (
            <form onSubmit={submitEmail} className="space-y-2">
              <label htmlFor="acct-email" className="block font-bold">{t('account.newEmail')}</label>
              <input id="acct-email" type="email" value={email} required autoComplete="email" autoCapitalize="none" onChange={(e) => setEmail(e.target.value)} className={input} />
              <button type="submit" disabled={busy} className={primaryBtn}>{t('account.changeEmail')}</button>
            </form>
          )}
          <form onSubmit={submitPhone} className="space-y-2 border-t border-border pt-3">
            <label htmlFor="acct-phone" className="block font-bold">{t('account.phone')}</label>
            <input id="acct-phone" type="tel" value={phone} autoComplete="tel" placeholder="317-555-0142" aria-describedby="acct-phone-hint"
              onChange={(e) => setPhoneText(e.target.value)} className={input} />
            <p id="acct-phone-hint" className="text-sm text-ink-muted">{t('account.phoneHint')}</p>
            <button type="submit" disabled={busy} className={primaryBtn}>{t('account.savePhone')}</button>
          </form>
        </>
      )}
      {notice && <p role="status" className="text-primary">{notice}</p>}
      {error && <p role="alert" className="text-warn">{error}</p>}
    </Section>
  );
}

/** Cognito ChangePassword with the signed-in token. Local test accounts have fixed passwords (backend/local.env). */
function PasswordSection() {
  const { t } = useTranslation();
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [again, setAgain] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [done, setDone] = useState(false);
  if (AUTH_MODE !== 'cognito') return null;
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(undefined); setDone(false);
    if (next !== again) { setError(t('account.passwordMismatch')); return; }
    setBusy(true);
    try {
      await changePassword(current, next);
      setCurrent(''); setNext(''); setAgain(''); setDone(true);
    } catch (err) {
      const code = authMessage(err);
      setError(t(code === 'wrong' ? 'account.passwordWrong' : `auth.${code}`));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Section title={t('account.password')}>
      <form onSubmit={submit} className="space-y-2">
        <label htmlFor="acct-pw-current" className="block font-bold">{t('account.passwordCurrent')}</label>
        <input id="acct-pw-current" type="password" required value={current} autoComplete="current-password" onChange={(e) => setCurrent(e.target.value)} className={input} />
        <label htmlFor="acct-pw-new" className="block font-bold">{t('account.passwordNew')}</label>
        <input id="acct-pw-new" type="password" required minLength={10} value={next} autoComplete="new-password" aria-describedby="acct-pw-hint"
          onChange={(e) => setNext(e.target.value)} className={input} />
        <p id="acct-pw-hint" className="text-sm text-ink-muted">{t('auth.passwordHint')}</p>
        <label htmlFor="acct-pw-again" className="block font-bold">{t('account.passwordAgain')}</label>
        <input id="acct-pw-again" type="password" required value={again} autoComplete="new-password" onChange={(e) => setAgain(e.target.value)} className={input} />
        <button type="submit" disabled={busy} className={primaryBtn}>{t('account.passwordChange')}</button>
        {done && <p role="status" className="text-primary">{t('account.passwordChanged')}</p>}
        {error && <p role="alert" className="text-warn">{error}</p>}
      </form>
    </Section>
  );
}

function Tag({ label, on, onToggle, disabled }: { label: string; on: boolean; onToggle: () => void; disabled?: boolean }) {
  return (
    <button type="button" aria-pressed={on} onClick={onToggle} disabled={disabled}
      className={`min-h-tap rounded-[999px] border-2 px-3 text-sm font-bold disabled:opacity-50 ${on ? 'border-primary bg-primary text-white' : 'border-border-strong bg-surface text-ink'}`}>
      {label}
    </button>
  );
}

/** A group of choices to tap, like the options when customizing an order. */
function TagGroup({ id, title, hint, disabled, children }: { id: string; title: string; hint: string; disabled?: boolean; children: ReactNode }) {
  return (
    <fieldset aria-describedby={`${id}-hint`} disabled={disabled}>
      <legend className="font-bold">{title}</legend>
      <p id={`${id}-hint`} className="text-sm text-ink-muted">{hint}</p>
      <div className="mt-2 flex flex-wrap gap-2">{children}</div>
    </fieldset>
  );
}

type FormPart = 'basics' | 'customize' | 'home' | 'health' | 'privacy';

/** The profile form, showing only `only`'s sections (each account page shows its own); Save saves the whole profile. */
function ProfileForm({ initial, counties, only }: { initial: Profile; counties: string[]; only: FormPart[] }) {
  const has = (part: FormPart) => only.includes(part);
  const { t, i18n } = useTranslation();
  const qc = useQueryClient();
  const [p, setP] = useState(initial);
  // typed as one comma-separated line; saved as a list
  const [otherAllergies, setOtherAllergies] = useState((initial.health.allergies_other ?? []).join(', '));
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<'saved' | 'conflict' | 'error'>();
  const set = (patch: Partial<Profile>) => { setP((cur) => ({ ...cur, ...patch })); setStatus(undefined); };
  const toggleDiet = (d: string, on: boolean) => {
    const list = new Set(p.health.dietary ?? []);
    if (on) list.add(d); else list.delete(d);
    set({ health: { ...p.health, dietary: [...list] } });
  };
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      const version = await saveProfile(p);
      setP((cur) => ({ ...cur, version, health: cur.consents.health ? cur.health : {}, location: cur.consents.location ? cur.location : {} }));
      if (p.language !== i18n.language) void i18n.changeLanguage(p.language);
      setStatus('saved');
      // stale, not refetched here (a new version would reset this form): the chat's "I'll save" note reloads it
      void qc.invalidateQueries({ queryKey: ['profile'], refetchType: 'none' });
    } catch (err) {
      setStatus(err instanceof ApiError && err.code === 'HTTP_409' ? 'conflict' : 'error');
    } finally {
      setBusy(false);
    }
  };
  return (
    <form onSubmit={submit} className="space-y-3">
      {has('basics') && (
      <Section title={t('account.basics')} body={t('account.basicsBody')}>
        <div>
          <label htmlFor="acct-lang" className="block font-bold">{t('account.language')}</label>
          <select id="acct-lang" value={p.language} onChange={(e) => set({ language: e.target.value })} className={input}>
            <option value="en">English</option><option value="es">Español</option>
          </select>
        </div>
        <div>
          <label htmlFor="acct-household" className="block font-bold">{t('account.household')}</label>
          <input id="acct-household" type="number" min={1} max={20} inputMode="numeric" value={p.prefs.household_size ?? ''}
            onChange={(e) => set({ prefs: { ...p.prefs, household_size: e.target.value ? Math.max(1, Math.min(20, Number(e.target.value))) : undefined } })}
            className={input} />
        </div>
      </Section>
      )}

      {has('customize') && (
      <Section title={t('account.customize')} body={t('account.customizeBody')}>
        <TagGroup id="acct-modes" title={t('account.travelModes')} hint={t('account.travelModesHint')}>
          {TRAVEL_MODES.map((m) => {
            const on = (p.prefs.travel_modes ?? []).includes(m);
            // the old one-choice field is replaced by these
            return <Tag key={m} label={t(`account.modes.${m}`)} on={on}
              onToggle={() => set({ prefs: { ...p.prefs, transport: undefined, travel_modes: toggle(TRAVEL_MODES, p.prefs.travel_modes, m, !on) } })} />;
          })}
        </TagGroup>
        {!p.consents.health && <p className="text-sm text-ink-muted">{t('account.needHealthConsent')}</p>}
        <TagGroup id="acct-documents" title={t('account.documents')} hint={t('account.documentsHint')} disabled={!p.consents.health}>
          {DOCUMENT_TAGS.map((d) => {
            const on = (p.health.documents ?? []).includes(d);
            return <Tag key={d} label={t(`account.documentNames.${d}`)} on={on} disabled={!p.consents.health}
              onToggle={() => set({ health: { ...p.health, documents: toggle(DOCUMENT_TAGS, p.health.documents, d, !on) } })} />;
          })}
        </TagGroup>
        <TagGroup id="acct-cooking" title={t('account.cooking')} hint={t('account.cookingHint')} disabled={!p.consents.health}>
          {COOKING.map((c) => {
            const on = p.health.cooking === c;      // one answer: tapping another replaces it
            return <Tag key={c} label={t(`account.cookingNames.${c}`)} on={on} disabled={!p.consents.health}
              onToggle={() => set({ health: { ...p.health, cooking: on ? undefined : c } })} />;
          })}
        </TagGroup>
        <TagGroup id="acct-conditions" title={t('account.conditions')} hint={t('account.conditionsHint')} disabled={!p.consents.health}>
          {CONDITION_TAGS.map((c) => {
            const words = (p.health.conditions ?? []).map((w) => w.toLowerCase());
            const on = words.includes(conditionWord(c));
            const next = on ? (p.health.conditions ?? []).filter((w) => w.toLowerCase() !== conditionWord(c)) : [...(p.health.conditions ?? []), conditionWord(c)];
            return <Tag key={c} label={t(`account.conditionNames.${c}`)} on={on} disabled={!p.consents.health}
              onToggle={() => set({ health: { ...p.health, conditions: next } })} />;
          })}
        </TagGroup>
      </Section>
      )}

      {has('home') && (
      <Section title={t('account.home')} body={t('account.homeBody')}>
        <Check id="acct-consent-location" label={t('account.consentLocation')} checked={p.consents.location}
          onChange={(v) => set({ consents: { ...p.consents, location: v } })} />
        {p.consents.location && (
          <>
            <div>
              <label htmlFor="acct-county" className="block font-bold">{t('account.county')}</label>
              <select id="acct-county" value={p.location.county ?? ''} className={input}
                onChange={(e) => set({ location: { ...p.location, county: e.target.value || undefined } })}>
                <option value="">{t('account.notSet')}</option>
                {counties.map((c) => <option key={c} value={c}>{c.charAt(0) + c.slice(1).toLowerCase()}</option>)}
              </select>
            </div>
            <div>
              <label htmlFor="acct-city" className="block font-bold">{t('account.city')}</label>
              <input id="acct-city" value={p.location.city ?? ''} maxLength={64} autoComplete="address-level2"
                onChange={(e) => set({ location: { ...p.location, city: e.target.value || undefined } })} className={input} />
            </div>
            <div>
              <label htmlFor="acct-zip" className="block font-bold">{t('account.zip')}</label>
              <input id="acct-zip" value={p.location.zipcode ?? ''} inputMode="numeric" pattern="\d{5}" maxLength={5} autoComplete="postal-code"
                onChange={(e) => set({ location: { ...p.location, zipcode: e.target.value || undefined } })} className={input} />
            </div>
          </>
        )}
      </Section>
      )}

      {has('health') && (
      <Section title={t('account.health')} body={t('account.healthBody')}>
        <Check id="acct-consent-health" label={t('account.consentHealth')} checked={p.consents.health}
          onChange={(v) => set({ consents: { ...p.consents, health: v } })} />
        {p.consents.health && (
          <fieldset className="space-y-1">
            <legend className="font-bold">{t('account.dietary')}</legend>
            {DIETARY.map((d) => (
              <Check key={d} id={`acct-diet-${d}`} label={t(`account.diets.${d}`)} checked={(p.health.dietary ?? []).includes(d)} onChange={(v) => toggleDiet(d, v)} />
            ))}
          </fieldset>
        )}
        {p.consents.health && (
          <TagGroup id="acct-allergies" title={t('account.allergies')} hint={t('account.allergiesHint')}>
            {ALLERGENS.map((a) => {
              const on = (p.health.allergies ?? []).includes(a);
              return <Tag key={a} label={t(`account.allergenNames.${a}`)} on={on}
                onToggle={() => set({ health: { ...p.health, allergies: toggle(ALLERGENS, p.health.allergies, a, !on) } })} />;
            })}
          </TagGroup>
        )}
        {p.consents.health && (
          <div>
            <label htmlFor="acct-allergies-other" className="block font-bold">{t('account.allergiesOther')}</label>
            <input id="acct-allergies-other" className={input} maxLength={400} aria-describedby="acct-allergies-other-hint"
              value={otherAllergies} onChange={(e) => {
                setOtherAllergies(e.target.value);
                const list = e.target.value.split(',').map((x) => x.trim().slice(0, 40)).filter(Boolean).slice(0, MAX_OTHER_ALLERGIES);
                set({ health: { ...p.health, allergies_other: list } });
              }} />
            <p id="acct-allergies-other-hint" className="text-sm text-ink-muted">{t('account.allergiesOtherHint')}</p>
          </div>
        )}
        {p.consents.health && (
          <fieldset>
            <legend className="font-bold">{t('account.tags')}</legend>
            <p className="text-sm text-ink-muted">{t('account.tagsHint')}</p>
            <div className="mt-2 flex flex-wrap gap-2">
              {ELIGIBILITY_TAGS.map((tag) => {
                const on = (p.health.eligibility ?? []).includes(tag);
                return <Tag key={tag} label={t(`account.tagNames.${tag}`)} on={on} onToggle={() => set({ health: setTag(p.health, tag, !on) })} />;
              })}
            </div>
          </fieldset>
        )}
      </Section>
      )}

      {has('privacy') && (
      <Section title={t('account.privacy')}>
        <Check id="acct-consent-storage" label={t('account.consentStorage')} hint={t('account.consentStorageHint')} checked={p.consents.storage}
          onChange={(v) => set({ consents: { ...p.consents, storage: v } })} />
        <Check id="acct-consent-history" label={t('account.consentHistory')} hint={t('account.consentHistoryHint')} checked={p.consents.history}
          onChange={(v) => set({ consents: { ...p.consents, history: v } })} />
        <Link to="/plans" className="flex min-h-tap items-center font-bold text-primary underline underline-offset-2">{t('plans.link')}</Link>
        <Check id="acct-consent-meals" label={t('account.consentMeals')} hint={t('account.consentMealsHint')} checked={p.consents.meals}
          onChange={(v) => set({ consents: { ...p.consents, meals: v } })} />
      </Section>
      )}

      <div className="sticky bottom-0 -mx-4 border-t border-border bg-bg px-4 py-3">
        {!p.consents.storage && <p className="mb-2 text-sm text-warn">{t('account.needStorageConsent')}</p>}
        <button type="submit" disabled={busy} className={`${primaryBtn} w-full`}>{t(busy ? 'account.saving' : 'account.save')}</button>
        {status && (
          <p role={status === 'saved' ? 'status' : 'alert'} className={`mt-2 text-center ${status === 'saved' ? 'text-primary' : 'text-warn'}`}>
            {t(`account.${status}`)}
          </p>
        )}
      </div>
    </form>
  );
}

function DangerZone() {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const remove = async () => {
    if (!window.confirm(t('account.deleteConfirm'))) return;
    setBusy(true); setFailed(false);
    try {
      await deleteAccount();
      signOut();
    } catch {
      setFailed(true);
      setBusy(false);
    }
  };
  return (
    <Section title={t('account.manage')}>
      {AUTH_MODE !== 'none' && <button type="button" onClick={signOut} className={linkBtn}>{t('app.signOut')}</button>}
      <div>
        <button type="button" disabled={busy} onClick={remove} className="min-h-tap font-bold text-warn underline underline-offset-2 disabled:opacity-60">
          {t('account.delete')}
        </button>
        <p className="text-sm text-ink-muted">{t('account.deleteHint')}</p>
        {failed && <p role="alert" className="text-warn">{t('auth.network')}</p>}
      </div>
    </Section>
  );
}

/** The account's pages: the Account tab is a short menu of these, each opening its own page. */
const PAGES = ['about', 'health', 'meals', 'plans', 'privacy', 'signin', 'manage'] as const;
type AccountSection = (typeof PAGES)[number];
// the documents, situation and cooking choices need the health consent, so they share its page
const FORM_PARTS: Partial<Record<AccountSection, FormPart[]>> = { about: ['basics', 'home'], health: ['customize', 'health'], privacy: ['privacy'] };

/** A guest sees the same menu greyed out: every page in it belongs to an account. */
function Menu({ locked }: { locked?: boolean }) {
  const { t } = useTranslation();
  return (
    <nav aria-label={t('account.menuLabel')} className={`overflow-hidden rounded-card border border-border ${locked ? 'bg-bg' : 'bg-surface'}`}>
      <ul className="divide-y divide-border">
        {PAGES.map((page) => (
          <li key={page}>
            {locked ? (
              <div aria-disabled="true" className="flex min-h-[56px] items-center gap-3 px-4 py-2 text-ink-muted">
                <span className="min-w-0 flex-1 opacity-70">
                  <span className="block font-bold">{t(`account.menu.${page}.title`)}</span>
                  <span className="block text-sm">{t(`account.menu.${page}.hint`)}</span>
                </span>
                <span className="flex shrink-0 items-center gap-1 text-xs font-bold"><LockIcon />{t('guest.locked')}</span>
              </div>
            ) : (
            <Link to={page === 'plans' ? '/plans' : `/account/${page}`} className="flex min-h-[56px] items-center gap-3 px-4 py-2">
              <span className="min-w-0 flex-1">
                <span className="block font-bold">{t(`account.menu.${page}.title`)}</span>
                <span className="block text-sm text-ink-muted">{t(`account.menu.${page}.hint`)}</span>
              </span>
              <ChevronIcon size={18} />
            </Link>
            )}
          </li>
        ))}
      </ul>
    </nav>
  );
}

const LockIcon = () => (
  <svg aria-hidden width={14} height={14} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
    <rect x="5" y="11" width="14" height="10" rx="2" /><path d="M8 11V7a4 4 0 0 1 8 0v4" />
  </svg>
);

function SectionPage({ page }: { page: AccountSection }) {
  const { t } = useTranslation();
  const guest = useGuest();
  if (guest) {      // a link from elsewhere ("Turn it on") to a page a guest doesn't have
    return (
      <>
        <PageHeader title={t(`account.menu.${page}.title`)} backTo="/account" />
        <main className="min-h-0 flex-1 overflow-y-auto px-4 pt-1"><GuestNote /></main>
      </>
    );
  }
  return <AccountSectionPage page={page} />;
}

function AccountSectionPage({ page }: { page: AccountSection }) {
  const { t } = useTranslation();
  const profile = useQuery({ queryKey: ['profile'], queryFn: getProfile, staleTime: 0 });
  const counties = useQuery({ queryKey: ['counties'], queryFn: getCounties, enabled: page === 'about' });
  const parts = FORM_PARTS[page];
  return (
    <>
      <PageHeader title={t(`account.menu.${page}.title`)} backTo="/account" />
      <main className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 pt-1">
        {page === 'signin' && <><ContactSection /><PasswordSection /></>}
        {page === 'manage' && <DangerZone />}
        {(parts || page === 'meals') && profile.isLoading && <p className="text-ink-muted">{t('account.loading')}</p>}
        {(parts || page === 'meals') && profile.isError && <p role="alert" className="text-warn">{t('account.loadFailed')}</p>}
        {parts && profile.data && <ProfileForm key={profile.data.version} initial={profile.data} counties={counties.data ?? []} only={parts} />}
        {page === 'meals' && profile.data && <MealHistory />}
        <div className="h-2" />
      </main>
    </>
  );
}

export default function AccountPage() {
  const { t } = useTranslation();
  const { section } = useParams();
  const guest = useGuest();
  const page = PAGES.find((p) => p === section && p !== 'plans');
  if (page) return <SectionPage page={page} />;
  return (
    <>
      <BrandHeader />
      <main className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 pt-1">
        <h1 className="text-xl font-bold">{t('account.title')}</h1>
        {guest && <GuestNote />}
        <Menu locked={guest} />
        {AUTH_MODE !== 'none' && !guest && <button type="button" onClick={signOut} className={linkBtn}>{t('app.signOut')}</button>}
        {appView() && <p className="pt-2 text-center text-sm text-ink-muted">{t('app.disclaimer')}</p>}
        <div className="h-2" />
      </main>
    </>
  );
}
