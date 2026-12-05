import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { getProfile, Profile, saveProfile } from '../api/account';
import { hasAccount } from '../api/auth';
import { API_MODE } from '../api/client';

const POINTS = ['what', 'use', 'never', 'control'] as const;
export interface SetupChoices { storage: boolean; health: boolean; history: boolean; meals: boolean }

/** Turns saving choices on for the signed-in account (from the latest version, so a save elsewhere is not lost). */
export async function saveChoices(choices: Partial<Profile['consents']>): Promise<void> {
  const fresh = await getProfile();
  await saveProfile({ ...fresh, consents: { ...fresh.consents, asked: true, ...choices } });
}

function Choice({ id, label, hint, checked, disabled, onChange }: {
  id: string; label: string; hint?: string; checked: boolean; disabled?: boolean; onChange: (v: boolean) => void;
}) {
  return (
    <label htmlFor={id} className={`flex min-h-tap items-start gap-3 rounded-btn border border-border-strong p-3 ${disabled ? 'opacity-50' : ''}`}>
      <input id={id} type="checkbox" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)}
        className="mt-1 h-5 w-5 shrink-0 accent-primary" />
      <span><span className="font-bold">{label}</span>{hint && <span className="block text-sm text-ink-muted">{hint}</span>}</span>
    </label>
  );
}

/** The one-time setup after registering: what an account keeps (for the person's own use only, never for anything
 * else) and the choices to save, asked together once. Nothing ticked is an answer too: nothing is saved, and it isn't
 * asked again (the chat's "Save for future use" or Account turn it on later). */
export function ConsentDialog({ busy, failed, onDone }: { busy: boolean; failed: boolean; onDone: (c: SetupChoices) => void }) {
  const { t } = useTranslation();
  const [c, setC] = useState<SetupChoices>({ storage: false, health: false, history: false, meals: false });
  const title = useRef<HTMLHeadingElement>(null);
  useEffect(() => { title.current?.focus(); }, []);
  const set = (patch: Partial<SetupChoices>) => setC((cur) => {
    const next = { ...cur, ...patch };
    return next.storage ? next : { storage: false, health: false, history: false, meals: false };   // the others need the first
  });
  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/50 sm:items-center">
      <div role="dialog" aria-modal="true" aria-labelledby="consent-title" className="max-h-[90dvh] w-full max-w-md overflow-y-auto overscroll-contain rounded-t-card bg-surface p-5 pb-[calc(1.25rem+env(safe-area-inset-bottom))] sm:rounded-card">
        <h2 id="consent-title" ref={title} tabIndex={-1} className="text-xl font-bold outline-none">{t('consent.title')}</h2>
        <p className="mt-1">{t('consent.intro')}</p>
        <ul className="mt-3 list-disc space-y-2 pl-5">
          {POINTS.map((p) => <li key={p} className={p === 'never' ? 'font-bold' : undefined}>{t(`consent.points.${p}`)}</li>)}
        </ul>
        <fieldset className="mt-4 space-y-2">
          <legend className="font-bold">{t('consent.choose')}</legend>
          <Choice id="consent-agree" label={t('consent.agree')} checked={c.storage} onChange={(v) => set({ storage: v })} />
          <Choice id="consent-health" label={t('account.consentHealth')} hint={t('consent.healthHint')} checked={c.health}
            disabled={!c.storage} onChange={(v) => set({ health: v })} />
          <Choice id="consent-history" label={t('account.consentHistory')} hint={t('account.consentHistoryHint')} checked={c.history}
            disabled={!c.storage} onChange={(v) => set({ history: v })} />
          <Choice id="consent-meals" label={t('account.consentMeals')} hint={t('account.consentMealsHint')} checked={c.meals}
            disabled={!c.storage} onChange={(v) => set({ meals: v })} />
        </fieldset>
        {failed && <p role="alert" className="mt-2 text-warn">{t('consent.error')}</p>}
        <button type="button" disabled={busy} onClick={() => onDone(c)}
          className="mt-4 min-h-[48px] w-full rounded-btn bg-primary px-5 font-bold text-white disabled:opacity-60">
          {t(busy ? 'account.saving' : 'consent.continue')}
        </button>
        <p className="mt-2 text-center text-sm text-ink-muted">{t(c.storage ? 'consent.changeLater' : 'consent.nothingSaved')}</p>
      </div>
    </div>
  );
}

/** Asked once per account, at its first sign-in (accounts from before it get it once too). The server enforces the
 * same rule: without the storage consent it keeps nothing for the account. */
export function ConsentForm() {
  const client = useQueryClient();
  const enabled = API_MODE === 'live' && hasAccount();
  const profile = useQuery({ queryKey: ['profile'], queryFn: getProfile, enabled });
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  if (!enabled || !profile.data || profile.data.consents.asked) return null;
  const done = async (c: SetupChoices) => {
    setBusy(true);
    setFailed(false);
    try {
      await saveChoices(c);
      await client.invalidateQueries({ queryKey: ['profile'] });
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  };
  return <ConsentDialog busy={busy} failed={failed} onDone={(c) => void done(c)} />;
}
