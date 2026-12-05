import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate } from 'react-router-dom';
import type { Need, Plan, Site, Unresolved } from '../api/types';
import { NoPlanNotice, PlanFailed } from '../components/chat';
import { PageHeader } from '../components/Header';
import { AlertIcon, BikeIcon, BusIcon, CarIcon, CloudIcon, EatIcon, ExternalIcon, PlanIcon, PrepareIcon, RefreshIcon, WalkIcon } from '../components/icons';
import { PickList, PlanStep, PrepareList, ReplanActions, SourceLink, UncertaintyBox } from '../components/plan';
import { DEMO_CITY } from '../config/app';
import { API_MODE } from '../api/client';
import { directionsUrl, formatMiles } from '../lib/geo';
import { canRetry, errorMessage } from '../lib/errors';
import { useSession } from '../state/session';
import { intakeLabel, weekdayOf } from '../api/live';
import { parseClock } from '../lib/hours';
import { MapSite, MapView } from '../components/MapView';
import { SiteFacts } from '../components/SiteFacts';

const STEP_OF: Record<Unresolved['section'], number> = { prepare: 1, go: 2, travel: 2, eat: 3, other: 0 };

function NeedChip({ need }: { need: Need }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const label = need.status === 'assumed' ? t('plan.assumed', { label: need.label })
    : need.status === 'skipped' ? t('plan.skippedNeed', { label: need.label }) : need.label;
  const style = need.status === 'assumed' ? 'border-dashed border-primary bg-surface text-primary'
    : need.status === 'skipped' ? 'border-dashed border-border-strong bg-neutral-soft text-ink-muted' : 'border-transparent bg-primary-soft text-primary';
  return (
    <button type="button" aria-label={t('plan.changeNeed', { label })} onClick={() => navigate('/chat', { state: { reopen: need.id.split(':')[0] } })}
      className={`inline-flex min-h-[28px] items-center rounded-[999px] border px-2.5 text-xs font-bold ${style}`}>{label}</button>
  );
}

export function EmptyPlan({ compact }: { compact?: boolean }) {
  const { t } = useTranslation();
  return (
    <main className="flex min-h-0 flex-1 flex-col items-center justify-center px-6 text-center">
      {!compact && <span className="flex h-16 w-16 items-center justify-center rounded-full bg-primary-soft text-primary"><PlanIcon size={32} /></span>}
      <h2 className="mt-4 text-xl font-bold">{t('plan.emptyTitle')}</h2>
      {!compact && <p className="mt-1 text-ink-muted">{t('plan.emptyBody')}</p>}
      <Link to="/chat" className="mt-6 flex min-h-[52px] items-center rounded-btn bg-primary px-6 font-bold text-white">{t('plan.goChat')}</Link>
    </main>
  );
}

/** `origin`: a kept plan's own starting point (PastPlanPage); else the current conversation's. */
export function Steps({ plan, origin: own }: { plan: Plan; origin?: string }) {
  const { t } = useTranslation();
  const session = useSession();
  const origin = own ?? session.origin;
  const [done, setDone] = useState<Record<string, boolean>>({});
  const stepDone = (n: number) => !!done[`${plan.id}:${n}`];
  const toggle = (n: number) => setDone((d) => ({ ...d, [`${plan.id}:${n}`]: !d[`${plan.id}:${n}`] }));
  const issues = (n: number) => plan.unresolved.filter((u) => STEP_OF[u.section] === n).map((u) => <UncertaintyBox key={u.id} issue={u} />);
  const { site } = plan.go, { travel, prepare } = plan;
  const cost = site?.cost ? t(`plan.cost.${site.cost}`) : undefined;
  const place = [site?.address, plan.go.window ?? site?.hours_today ?? (site ? t('plan.noHours') : undefined), cost].filter(Boolean).join(' · ');
  const Travel = { transit: BusIcon, bicycling: BikeIcon, driving: CarIcon, walking: WalkIcon }[travel.mode] ?? WalkIcon;
  return (
    <ol className="space-y-3">
      <PlanStep n={1} name={t('plan.prepare')} icon={<PrepareIcon size={16} />} pill={t('plan.now')} done={stepDone(1)} onToggle={() => toggle(1)}>
        {/* always said, either way: what to bring decides whether the trip works */}
        <PrepareList site={site} documents={prepare.documents} eligibility={prepare.eligibility} />
        {travel.weather_note && <p className="flex items-start gap-2"><CloudIcon size={20} className="mt-0.5 text-ink-muted" />{travel.weather_note}</p>}
        {issues(1)}
      </PlanStep>
      <PlanStep n={2} name={t('plan.go')} title={site ? t('plan.step.go', { site: site.name }) : t('plan.step.goNoSite')} icon={<Travel size={16} />} pill={travel.leave_by} done={stepDone(2)} onToggle={() => toggle(2)}>
        {travel.summary ? <p className="font-bold">{travel.summary}</p> : !site && <p>{t('plan.noTravel')}</p>}
        {travel.leave_by && travel.arrive_by && <p>{t('plan.leaveBy', { leave: travel.leave_by, arrive: travel.arrive_by })}</p>}
        {place && <p className="text-ink-muted">{place}</p>}
        {site?.summary && <p className="text-ink-muted">{site.summary}</p>}
        {site && <Foods site={site} />}
        {plan.go.why && <p>{plan.go.why}</p>}
        {issues(2)}
        {site && (
          <a href={directionsUrl(site, travel.mode, origin)} target="_blank" rel="noopener noreferrer" className="flex min-h-[52px] items-center justify-center gap-2 rounded-btn bg-primary px-4 font-bold text-white">
            {t('plan.directions')}<ExternalIcon size={18} /><span className="sr-only">{t('plan.opensNewTab')}</span>
          </a>
        )}
        {!!plan.also?.length && (
          <div className="border-t border-border pt-2">
            <p className="font-bold">{t('plan.alsoTitle')}</p>
            <ul className="mt-1 space-y-2">
              {plan.also.map((a) => (
                <li key={a.site.id}>
                  <p className="font-bold">{a.category}: {a.site.name}</p>
                  <p className="text-ink-muted">{[a.site.address, a.window].filter(Boolean).join(' · ')}</p>
                  {a.note && <p>{a.note}</p>}
                  <a href={directionsUrl(a.site, 'walking', origin)} target="_blank" rel="noopener noreferrer" className="inline-flex min-h-tap items-center gap-1.5 font-bold text-primary underline underline-offset-2">
                    {t('plan.directions')}<ExternalIcon size={16} /><span className="sr-only">{t('plan.opensNewTab')}</span>
                  </a>
                </li>
              ))}
            </ul>
          </div>
        )}
        {!!travel.sources?.length && (
          <p className="text-sm text-ink-muted">{t('plan.sources')}{travel.sources.map((s, i) => <span key={s.name}>{i > 0 && ', '}<SourceLink source={s} /></span>)}</p>
        )}
      </PlanStep>
      <PlanStep n={3} last name={t(plan.eat.service ? 'plan.help' : 'plan.eat')} title={t(plan.eat.service ? 'plan.step.help' : 'plan.step.eat')} icon={<EatIcon size={16} />} done={stepDone(3)} onToggle={() => toggle(3)}>
        <p className="font-bold">{plan.eat.title || t('plan.noEat')}</p>
        {plan.eat.reason && <p>{plan.eat.reason}</p>}
        {plan.eat.avoid && <p className="rounded-btn bg-warn-soft px-3 py-2 text-warn"><span className="font-bold">{t('plan.limit')}</span>{plan.eat.avoid}</p>}
        {plan.eat.picks && <PickList picks={plan.eat.picks} site={plan.go.site?.name ?? ''} donations={plan.go.site?.foods_source === 'donations'} />}
        {issues(3)}
      </PlanStep>
    </ol>
  );
}

/** What a place hands out, when it publishes that ("Soup, bread, salad · hot meal served"); nothing is said otherwise. */
function Foods({ site, small }: { site: Site; small?: boolean }) {
  const { t } = useTranslation();
  if (!site.foods?.length) return null;
  const list = site.foods.join(', ');
  return (
    <p className={small ? 'text-sm' : ''}><span className="font-bold">{t(site.foods_source === 'donations' ? 'plan.foodsDonations' : 'plan.foods')}</span>
      {list.charAt(0).toUpperCase() + list.slice(1)}{site.food_format ? ` · ${site.food_format}` : ''}</p>
  );
}

/** The other places that fit, each with what it asks for, so the person can pick one that suits them; how each place takes
 * people in (walk in, call first, appointment...) is a tag to narrow the list by, never a search filter. */
function Choices({ plan }: { plan: Plan }) {
  const { t } = useTranslation();
  const { choose, start } = useSession();
  const [way, setWay] = useState<string>();
  const [selected, setSelected] = useState<string>();
  const all = plan.choices ?? [];
  const others = all.filter((c) => c.site.id !== plan.go.site?.id);
  if (!others.length) return null;
  const ways = [...new Set(all.flatMap((c) => c.site.intake ?? []))];
  const shown = way ? others.filter((c) => c.site.intake?.includes(way)) : others;
  // the plan's place and the others shown, as numbered pins: tap one to find it in the list
  const current = all.find((c) => c.site.id === plan.go.site?.id);
  const pins: MapSite[] = [current, ...shown].flatMap((c, i) => (
    c && c.site.lat !== undefined && c.site.lng !== undefined
      ? [{ ...c.site, lat: c.site.lat, lng: c.site.lng, n: i, fit: c.site.id === plan.go.site?.id ? 'in_plan' as const : undefined }] : []));
  const you = start ? { lat: start.lat, lng: start.lon } : undefined;
  const pick = (id: string) => {
    setSelected(id);
    document.getElementById(`choice-${id}`)?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' });
  };
  return (
    <section aria-labelledby="choices-title" className="rounded-card border border-border bg-surface p-4">
      <h2 id="choices-title" className="text-lg font-bold">{t('plan.choices.title')}</h2>
      <p className="text-sm text-ink-muted">{t('plan.choices.intro')}</p>
      {ways.length > 0 && (
        <fieldset className="mt-2">
          <legend className="text-sm font-bold">{t('plan.choices.intakeFilter')}</legend>
          <p className="text-sm text-ink-muted">{t('plan.choices.intakeHint')}</p>
          <div className="mt-1 flex flex-wrap gap-2">
            {ways.map((w) => (
              <button key={w} type="button" aria-pressed={way === w} onClick={() => setWay(way === w ? undefined : w)}
                className={`min-h-tap rounded-[999px] border-2 px-3 text-sm font-bold ${way === w ? 'border-primary bg-primary text-white' : 'border-border-strong bg-surface text-ink'}`}>
                {intakeLabel(w)}
              </button>
            ))}
          </div>
        </fieldset>
      )}
      {way && !shown.length && <p role="status" className="mt-2 text-sm">{t('plan.choices.noneWith')}</p>}
      {pins.length > 1 && (
        <div className="mt-3">
          <p className="mb-1 text-sm text-ink-muted">{t('plan.choices.mapHint')}</p>
          <MapView you={you} sites={pins} selected={selected} onSelect={pick} />
        </div>
      )}
      <ul className="mt-2 divide-y divide-border">
        {/* pin 0, the plan's own place, heads the list too: its details are worth comparing with the others */}
        {[...(current ? [current] : []), ...shown].map((c) => (
          <li key={c.site.id} id={`choice-${c.site.id}`}
            className={`space-y-1 py-3 ${selected === c.site.id ? '-mx-2 rounded-btn bg-primary-soft px-2' : ''}`}>
            <p className="font-bold">{pins.find((p) => p.id === c.site.id) ? `${pins.find((p) => p.id === c.site.id)?.n}. ` : ''}{c.site.name}</p>
            {c === current && <p className="text-sm font-bold text-primary">{t('plan.choices.current')}</p>}
            <p className="text-sm text-ink-muted">{[c.site.travel_text, c.site.hours_today ?? t('plan.noHours')].filter(Boolean).join(' · ')}</p>
            <Foods site={c.site} small />
            <p className="text-sm"><span className="font-bold">{t('plan.choices.bring')}</span>{c.documents.length ? c.documents.join(', ') : t('plan.choices.noDocuments')}</p>
            <p className="text-sm"><span className="font-bold">{t('plan.choices.for')}</span>{c.eligibility ?? t('plan.choices.everyone')}</p>
            <p className="text-sm"><span className="font-bold">{t('plan.choices.how')}</span>{c.appointment ?? t('plan.choices.intakeNone')}</p>
            {/* the address, every serving time and where the facts come from: one tap away, so the list stays easy to compare */}
            {c.site.details && (
              <details className="group text-sm">
                <summary className="flex min-h-tap cursor-pointer list-none items-center gap-1 font-bold text-primary underline underline-offset-2">
                  {t('plan.choices.more')}<span aria-hidden className="no-underline transition-transform group-open:rotate-180">▾</span>
                </summary>
                <SiteFacts site={c.site} requirements={false} />
              </details>
            )}
            {c !== current && (
              <button type="button" onClick={() => { choose(c.site.id); window.scrollTo?.({ top: 0 }); }}
                className="mt-1 min-h-tap rounded-btn border border-border-strong px-4 font-bold text-primary">
                {t('plan.choices.pick')}<span className="sr-only">: {c.site.name}</span>
              </button>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** "Your plan for today", or for the day the person asked for: "tomorrow", else the weekday (Plan.visit). */
export function planTitle(t: (k: string, o?: Record<string, string>) => string, plan: Pick<Plan, 'visit'>, now = new Date()): string {
  if (!plan.visit) return t('plan.title');
  const day = parseClock(plan.visit).date;
  const tomorrow = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
  return day.toDateString() === tomorrow.toDateString() ? t('plan.titleTomorrow') : t('plan.titleOn', { day: weekdayOf(plan.visit) });
}

/** The plan's headline: what, where, and that day's hours. */
export function PlanHero({ plan, label, failed }: { plan: Plan; label: string; failed?: boolean }) {
  const { t } = useTranslation();
  const site = plan.go.site;
  const hero = [plan.go.window ?? site?.hours_today, site?.distance_m !== undefined ? formatMiles(site.distance_m) : undefined,
    site?.cost ? t(`plan.cost.${site.cost}`) : undefined].filter(Boolean).join(' · ');
  return (
    <section aria-label={label} className={`rounded-card p-4 ${failed ? 'border border-border bg-neutral-soft text-ink-muted' : 'bg-primary text-white'}`}>
      <p className="text-2xl font-bold">{plan.eat.title || t('plan.noEat')}</p>
      <p className="text-lg">{site ? t('plan.at', { site: site.name }) : t('plan.noSite')}</p>
      {hero && <p className={`mt-1 ${failed ? '' : 'text-white/90'}`}>{hero}</p>}
    </section>
  );
}

export default function PlanPage() {
  const { t } = useTranslation();
  const { plan, noPlan, status, error, retry, startOver } = useSession();
  const navigate = useNavigate();
  const main = useRef<HTMLElement>(null);
  const pending = status === 'pending';
  const failed = status === 'error';

  const leaveAfter = (type?: string) => { if (type === 'question' || type === 'answer') navigate('/chat'); };
  const again = async () => leaveAfter(await retry());
  const restart = () => { startOver(); navigate('/chat'); };
  const failure = failed && (
    <PlanFailed message={errorMessage(error, t)} hasPlan={!!plan} retryable={canRetry(error)} onRetry={again} onStartOver={restart} />
  );

  if (!plan && (failed || noPlan)) return (
    <>
      <PageHeader title={t('plan.title')} backTo="/chat" />
      <main className="min-h-0 flex-1 overflow-y-auto px-4 pb-4 pt-2">
        {failure || (noPlan && <NoPlanNotice reason={noPlan.reason} details={noPlan.details} why={noPlan.why} onStartOver={restart} />)}
      </main>
    </>
  );
  if (!plan) return (
    <>
      <PageHeader title={t('plan.title')} backTo="/chat" /><EmptyPlan />
      {API_MODE === 'live' && <Link to="/plans" className="mb-4 flex min-h-tap items-center justify-center font-bold text-primary underline underline-offset-2">{t('plans.link')}</Link>}
    </>
  );

  const title = planTitle(t, plan);
  const city = plan.area ?? (API_MODE === 'mock' ? DEMO_CITY : undefined);
  const subtitle = t(city ? 'plan.subtitle' : 'plan.subtitleNoCity', { city, count: plan.questions_asked });
  const stepIssues = plan.unresolved.filter((u) => u.section !== 'other');
  const otherIssues = plan.unresolved.filter((u) => u.section === 'other');

  const loosen = () => navigate('/chat', { state: { loosen: true } });

  return (
    <>
      <PageHeader title={title} subtitle={subtitle} backTo="/chat" />
      <main ref={main} className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 pb-4" aria-busy={pending}>
        {failure}
        {!failed && !!plan.changes?.length && (
          <section aria-label={t('plan.whatChanged')} aria-live="polite" className="rounded-card border-2 border-primary bg-primary-soft p-3">
            <h2 className="flex items-center gap-2 font-bold text-primary"><RefreshIcon size={18} />{t('plan.whatChanged')}</h2>
            <ul className="mt-1 list-disc pl-6">{plan.changes.map((c) => <li key={c}>{c}</li>)}</ul>
          </section>
        )}
        <PlanHero plan={plan} label={title} failed={failed} />
        {plan.needs.length > 0 && (
          <section aria-label={t('plan.needs')} className="flex flex-wrap items-center gap-1.5">
            <span className="text-xs text-ink-muted">{t('plan.basedOn')}</span>
            {plan.needs.map((n) => <NeedChip key={n.id} need={n} />)}
          </section>
        )}
        {plan.unresolved.length > 0 && (
          <div role="note" className="rounded-card border border-info/30 bg-info-soft p-3 text-info">
            <p className="flex items-center gap-2 font-bold"><AlertIcon size={20} />{t('plan.checkBanner', { count: plan.unresolved.length })}</p>
            <ul className="mt-1 space-y-0.5">
              {stepIssues.map((u) => (
                <li key={u.id} className="flex items-center justify-between gap-2">
                  <span>{u.text}</span>
                  <button type="button" onClick={() => document.getElementById(`step-${STEP_OF[u.section]}`)?.scrollIntoView?.({ behavior: 'smooth' })}
                    className="min-h-tap shrink-0 px-1 text-sm font-bold underline">{t('plan.stepN', { n: STEP_OF[u.section] })}</button>
                </li>
              ))}
            </ul>
            {otherIssues.length > 0 && <div className="mt-2 space-y-2">{otherIssues.map((u) => <UncertaintyBox key={u.id} issue={u} />)}</div>}
          </div>
        )}
        <h2 className="pt-2 text-lg font-bold">{t('plan.steps')}</h2>
        <Steps plan={plan} />
        <Choices plan={plan} />
        <div className="pt-2">
          <ReplanActions disabled={pending} onLoosen={loosen} />
        </div>
        <div className="no-print grid grid-cols-2 gap-2 pt-1">
          <Link to="/card" className="flex min-h-[52px] items-center justify-center rounded-btn border border-border-strong bg-surface px-3 font-bold text-primary">{t('plan.share')}</Link>
          <Link to="/map" className="flex min-h-[52px] items-center justify-center rounded-btn border border-border-strong bg-surface px-3 font-bold text-primary">{t('plan.otherPlaces')}</Link>
        </div>
        {API_MODE === 'live' && <Link to="/plans" className="no-print flex min-h-tap items-center justify-center font-bold text-primary underline underline-offset-2">{t('plans.link')}</Link>}
      </main>
    </>
  );
}
