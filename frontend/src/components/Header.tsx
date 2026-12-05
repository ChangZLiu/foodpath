import { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useLocation, useNavigate } from 'react-router-dom';
import { AUTH_MODE, leaveGuest, signOut } from '../api/auth';
import { useGuest } from './GuestNote';
import { useSession } from '../state/session';
import { appView } from '../platform';
import { BackIcon, LogoIcon, RefreshIcon } from './icons';
import { useInspectorLongPress } from './Inspector';

export function LangButton() {
  const { t, i18n } = useTranslation();
  const es = i18n.language === 'es';
  return (
    <button type="button" aria-label={t('app.switchLanguage', { lang: es ? 'Español' : 'English' })}
      onClick={() => i18n.changeLanguage(es ? 'en' : 'es')}
      className="no-print min-h-tap whitespace-nowrap rounded-full border border-border-strong bg-surface px-3 text-sm">
      <span className={es ? 'text-ink-muted' : 'font-bold'}>EN</span><span className="text-ink-muted"> · </span>
      <span className={es ? 'font-bold' : 'text-ink-muted'}>ES</span>
    </button>
  );
}

/** Always on offer once a conversation exists: clears it here and, with a new session id, on the server too. */
function StartOverButton() {
  const { t } = useTranslation();
  const { entries, startOver } = useSession();
  const navigate = useNavigate();
  if (!entries.length) return null;
  const onClick = () => {
    if (!window.confirm(t('chat.startOverConfirm'))) return;
    startOver();
    navigate('/chat');
  };
  return (
    <button type="button" onClick={onClick} aria-label={t('chat.startOverHeader')} title={t('chat.startOverHeader')}
      className="no-print inline-flex min-h-tap min-w-tap items-center justify-center gap-1 whitespace-nowrap rounded-btn px-2 text-sm font-bold text-primary">
      <RefreshIcon size={18} /><span className="hidden min-[480px]:inline" aria-hidden="true">{t('chat.startOver')}</span>
    </button>
  );
}

export function BrandHeader() {
  const { t } = useTranslation();
  const guest = useGuest();
  const longPress = useInspectorLongPress();
  return (
    <header className="flex items-center justify-between px-4 pt-3 pb-2">
      <div className="flex select-none items-center gap-2" {...longPress} onContextMenu={(e) => e.preventDefault()}>
        <LogoIcon size={32} /><span className="text-lg font-bold">{t('app.name')}</span>
      </div>
      <div className="flex items-center gap-1">
        <StartOverButton />
        {/* the app keeps Sign out on the Account tab; a guest always sees the way to an account */}
        {AUTH_MODE !== 'none' && (guest || !appView()) && (
          <button type="button" onClick={guest ? () => leaveGuest('signin') : signOut}
            className="no-print min-h-tap whitespace-nowrap rounded-btn px-2 text-sm text-ink-muted underline underline-offset-2">
            {t(guest ? 'guest.signIn' : 'app.signOut')}
          </button>
        )}
        <LangButton />
      </div>
    </header>
  );
}

export function PageHeader({ title, subtitle, backTo }: { title: string; subtitle?: ReactNode; backTo: string }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const location = useLocation();
  return (
    <header className="flex items-start gap-2 px-2 pt-3 pb-2">
      <button type="button" aria-label={t('plan.back')}
        onClick={() => (location.key === 'default' ? navigate(backTo) : navigate(-1))}
        className="no-print flex min-h-tap min-w-tap items-center justify-center rounded-full hover:bg-neutral-soft"><BackIcon /></button>
      <div className="min-w-0 flex-1 pt-1.5">
        <h1 className="text-xl font-bold">{title}</h1>
        {subtitle && <p className="text-sm text-ink-muted">{subtitle}</p>}
      </div>
      <StartOverButton />
    </header>
  );
}
