import { useTranslation } from 'react-i18next';
import { Link, useLocation } from 'react-router-dom';
import { useSession } from '../state/session';
import { ChatIcon, MapIcon, PlanIcon, UserIcon } from './icons';

const TABS = [
  { to: '/chat', key: 'nav.chat', Icon: ChatIcon },
  { to: '/plan', key: 'nav.plan', Icon: PlanIcon },
  { to: '/map', key: 'nav.map', Icon: MapIcon },
  { to: '/account', key: 'nav.account', Icon: UserIcon },
];

export function BottomNav() {
  const { t } = useTranslation();
  const { pathname } = useLocation();
  const { status, noPlan } = useSession();
  return (
    <nav aria-label={t('nav.label')} className="no-print border-t border-border bg-surface pb-[env(safe-area-inset-bottom)]">
      <ul className="grid grid-cols-4">
        {TABS.map(({ to, key, Icon }) => {
          const active = pathname === to || pathname.startsWith(`${to}/`) || (to === '/account' && pathname.startsWith('/plans'));
          // Greyed, not disabled: the Plan page is where the person finds out why and what to do next.
          const grey = to === '/plan' && (status === 'error' || !!noPlan);
          return (
            <li key={to}>
              <Link to={to} aria-current={active ? 'page' : undefined}
                className={`flex min-h-[56px] flex-col items-center justify-center gap-0.5 text-sm ${grey ? 'text-[#6B736E]' : active ? 'font-bold text-primary' : 'text-ink-muted'}`}>
                <Icon size={22} bold={active && !grey} />{t(key)}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
