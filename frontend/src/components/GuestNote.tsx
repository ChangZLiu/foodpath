import { useSyncExternalStore } from 'react';
import { useTranslation } from 'react-i18next';
import { isGuest, leaveGuest, SIGN_UP_ENABLED, subscribeToken } from '../api/auth';

/** Trying the app without an account; re-renders when that changes. */
export const useGuest = () => useSyncExternalStore(subscribeToken, isGuest);

/** What a guest can't do, and the way to an account. `text` replaces the general explanation. */
export function GuestNote({ text, compact }: { text?: string; compact?: boolean }) {
  const { t } = useTranslation();
  const signIn = (
    <button type="button" onClick={() => leaveGuest('signin')} className="inline-flex min-h-tap items-center font-bold text-primary underline underline-offset-2">
      {t('guest.signIn')}
    </button>
  );
  if (compact) {
    return (
      <p role="note" className="text-center text-sm">
        {text ?? t('guest.body')}{' '}
        {SIGN_UP_ENABLED
          ? <button type="button" onClick={() => leaveGuest('signup')} className="inline-flex min-h-tap items-center font-bold text-primary underline underline-offset-2">{t('guest.create')}</button>
          : signIn}
      </p>
    );
  }
  return (
    <section role="note" aria-labelledby="guest-title" className="rounded-card border border-info/30 bg-info-soft p-4">
      <h2 id="guest-title" className="font-bold">{t('guest.title')}</h2>
      <p className="mt-0.5 text-sm">{text ?? t('guest.body')}</p>
      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1">
        {SIGN_UP_ENABLED && (
          <button type="button" onClick={() => leaveGuest('signup')} className="min-h-[48px] rounded-btn bg-primary px-5 font-bold text-white">
            {t('guest.create')}
          </button>
        )}
        {signIn}
      </div>
    </section>
  );
}
