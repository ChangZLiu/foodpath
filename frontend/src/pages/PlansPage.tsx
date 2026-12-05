import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link, useParams } from 'react-router-dom';
import { getProfile } from '../api/account';
import { AUTH_MODE, hasAccount } from '../api/auth';
import { GuestNote, useGuest } from '../components/GuestNote';
import { API_MODE } from '../api/client';
import { deletePlan, getPlans, PastPlan } from '../api/plans';
import { PageHeader } from '../components/Header';
import { errorMessage } from '../lib/errors';
import { PlanHero, Steps } from './PlanPage';

const accounts = API_MODE === 'live' && AUTH_MODE !== 'none';

/** "Thu, Nov 12" for a YYYY-MM-DD day (read as that calendar day, not as UTC midnight). */
export function dayLabel(day: string, lang: string): string {
  const [y, m, d] = day.split('-').map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(lang, { weekday: 'short', month: 'short', day: 'numeric' });
}
const madeLabel = (iso: string, lang: string) => new Date(iso).toLocaleString(lang, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
const isPast = (day: string, now = new Date()) => day < new Date(now.getFullYear(), now.getMonth(), now.getDate()).toLocaleDateString('en-CA');

function usePlans() {
  const live = accounts && hasAccount();
  const profile = useQuery({ queryKey: ['profile'], queryFn: getProfile, enabled: live });
  const plans = useQuery({ queryKey: ['plans'], queryFn: getPlans, enabled: live });
  return { profile, plans };
}

/** Every plan made for the person, newest first: the day it is for, the place, and when it was made. */
export default function PlansPage() {
  const { t, i18n } = useTranslation();
  const { profile, plans } = usePlans();
  const guest = useGuest();
  const off = profile.data && !profile.data.consents.history;
  return (
    <>
      <PageHeader title={t('plans.title')} subtitle={t('plans.subtitle')} backTo="/plan" />
      <main className="min-h-0 flex-1 overflow-y-auto px-4 pb-4">
        {!accounts && <p className="mt-2 text-ink-muted">{t('plans.signIn')}</p>}
        {guest && <GuestNote text={t('guest.plans')} />}
        {off && (
          <p role="note" className="mb-3 rounded-card border border-info/30 bg-info-soft p-3 text-info">
            {t('plans.historyOff')} <Link to="/account/privacy" className="inline-flex min-h-tap items-center font-bold underline">{t('plans.turnOn')}</Link>
          </p>
        )}
        {plans.isLoading && <p className="mt-2 text-ink-muted" role="status">{t('plans.loading')}</p>}
        {plans.isError && <p className="mt-2" role="alert">{errorMessage(plans.error, t)}</p>}
        {plans.isSuccess && plans.data.length === 0 && <p className="mt-2 text-ink-muted">{t('plans.empty')}</p>}
        {plans.isSuccess && plans.data.length > 0 && (
          <ol className="space-y-2">
            {plans.data.map((p) => (
              <li key={p.id}>
                <Link to={`/plans/${p.id}`} className={`block rounded-card border border-border bg-surface p-3 ${isPast(p.target_date) ? 'opacity-80' : ''}`}>
                  <span className="flex items-center justify-between gap-2">
                    <span className="font-bold">{t('plans.for', { day: dayLabel(p.target_date, i18n.language) })}</span>
                    {isPast(p.target_date) ? <span className="text-xs text-ink-muted">{t('plans.past')}</span>
                      : <span className="rounded-[999px] bg-primary-soft px-2 text-xs font-bold text-primary">{t('plans.upcoming')}</span>}
                  </span>
                  <span className="block">{p.title || p.plan.go.site?.name || t('plan.noSite')}</span>
                  {p.plan.go.site?.address && <span className="block text-sm text-ink-muted">{p.plan.go.site.address}</span>}
                  <span className="mt-1 block text-xs text-ink-muted">{t('plans.made', { when: madeLabel(p.created_at, i18n.language) })}</span>
                </Link>
              </li>
            ))}
          </ol>
        )}
      </main>
    </>
  );
}

/** One kept plan, as it was made: read-only (changing it is a new plan from the chat). */
export function PastPlanPage() {
  const { t, i18n } = useTranslation();
  const { id } = useParams();
  const client = useQueryClient();
  const { plans } = usePlans();
  const remove = useMutation({ mutationFn: (p: PastPlan) => deletePlan(p.id), onSuccess: () => client.invalidateQueries({ queryKey: ['plans'] }) });
  const p = plans.data?.find((x) => x.id === id);
  const header = p ? t('plans.for', { day: dayLabel(p.target_date, i18n.language) }) : t('plans.title');
  return (
    <>
      <PageHeader title={header} subtitle={p ? t('plans.made', { when: madeLabel(p.created_at, i18n.language) }) : undefined} backTo="/plans" />
      <main className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 pb-4">
        {plans.isLoading && <p className="text-ink-muted" role="status">{t('plans.loading')}</p>}
        {plans.isSuccess && !p && <p>{t('plans.gone')}</p>}
        {p && remove.isSuccess && <p role="status">{t('plans.deleted')}</p>}
        {p && !remove.isSuccess && (
          <>
            <PlanHero plan={p.plan} label={header} />
            <Steps plan={p.plan} origin={p.plan.origin} />
            <button type="button" disabled={remove.isPending} onClick={() => { if (window.confirm(t('plans.deleteConfirm'))) remove.mutate(p); }}
              className="min-h-[48px] w-full rounded-btn border border-border-strong px-4 font-bold text-warn">{t('plans.delete')}</button>
          </>
        )}
      </main>
    </>
  );
}
