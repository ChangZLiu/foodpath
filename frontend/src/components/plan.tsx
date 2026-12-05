import { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import type { PickGroup, PickList as Picks, Site, Source, Unresolved } from '../api/types';
import { CheckIcon, ChatIcon, ExternalIcon, InfoIcon, PhoneIcon } from './icons';

export function formatDate(iso: string, locale: string): string {
  const d = new Date(`${iso.slice(0, 10)}T12:00:00`);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString(locale === 'es' ? 'es-US' : 'en-US', { month: 'short', day: 'numeric' });
}

export function SourceLink({ source }: { source: Source }) {
  const { t } = useTranslation();
  if (!source.url) return <>{source.name}</>;
  return (
    <a href={source.url} target="_blank" rel="noopener noreferrer" className="underline underline-offset-2">
      {source.name}<span className="sr-only">{t('plan.opensNewTab')}</span>
    </a>
  );
}

const actionClass = 'inline-flex min-h-tap items-center gap-1.5 rounded-btn font-bold underline underline-offset-2';

/** What a place needs before a visit, made something to do: it does not take walk-ins and asks for a call, an
 * appointment or an online application first. A place that also takes walk-ins needs none of it (undefined). */
export function prepareKind(site: Site): 'call' | 'appointment' | 'online' | undefined {
  const ways = site.intake ?? [];
  if (!ways.length || ways.includes('walk_in')) return undefined;
  return ways.includes('appointment') ? 'appointment' : ways.includes('call') ? 'call' : ways.includes('online') ? 'online' : undefined;
}

function PrepareItem({ n, title, children }: { n: number; title: string; children?: ReactNode }) {
  return (
    <li className="flex items-start gap-3 rounded-btn bg-primary-soft p-3">
      <span aria-hidden="true" className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-primary text-sm font-bold text-white">{n}</span>
      <div className="min-w-0 flex-1">
        <p className="font-bold">{title}</p>
        {children}
      </div>
    </li>
  );
}

/** The things to do before going, as a numbered list: the documents to bring (or that none are needed), then the call,
 * appointment or online application the place asks for first. Walking in needs nothing done, so it is no step; who the
 * place is for is said under the list. */
export function PrepareList({ site, documents, eligibility }: { site?: Site; documents: string[]; eligibility?: string }) {
  const { t } = useTranslation();
  if (!site) return <p className="font-bold">{t('plan.step.prepareNothing')}</p>;
  const kind = prepareKind(site);
  const phone = site.phone, web = site.website;
  const call = kind && phone && kind !== 'online' && (
    <a href={`tel:${phone.replace(/\D/g, '')}`} className={actionBtn}><PhoneIcon size={18} />
      {t(kind === 'appointment' ? 'plan.action.apptCall' : 'plan.action.call', { phone })}</a>
  );
  const online = kind && web && kind !== 'call' && (
    <a href={web} target="_blank" rel="noopener noreferrer" className={actionBtn}>
      {t(kind === 'online' ? 'plan.action.online' : 'plan.action.apptOnline')}<ExternalIcon size={18} /><span className="sr-only">{t('plan.opensNewTab')}</span></a>
  );
  const items: { title: string; body?: ReactNode }[] = [
    documents.length ? { title: t('plan.bring', { list: documents.join(', ') }) } : { title: t('plan.bringNone') },
  ];
  if (kind) {
    items.push({ title: t(`plan.action.${kind}Title`), body: (
      <>
        <p>{t(`plan.action.${kind}Body`)}</p>
        {(call || online) ? <div className="mt-2 flex flex-wrap gap-2">{call}{online}</div> : <p className="mt-1 text-sm">{t('plan.action.noContact')}</p>}
      </>
    ) });
  }
  return (
    <>
      <ol aria-label={t('plan.prepare')} className="space-y-2">
        {items.map((it, i) => <PrepareItem key={it.title} n={i + 1} title={it.title}>{it.body}</PrepareItem>)}
      </ol>
      {eligibility && <p className="text-sm">{t('plan.eligibility', { text: eligibility })}</p>}
    </>
  );
}

const PICK_ORDER: PickGroup[] = ['allergy', 'take', 'pick', 'go_easy', 'skip', 'unchecked'];
const PICK_TONE: Record<PickGroup, string> = { allergy: 'text-warn', take: 'text-primary', pick: 'text-info', go_easy: 'text-warn', skip: 'text-ink-muted', unchecked: 'text-ink-muted' };

/** "Recommend to take": the foods the place lists, grouped by how they fit the person's health conditions (checked with
 * the NGQA rules), each with its reason when there is one. */
export function PickList({ picks, site, donations }: { picks: Picks; site: string; donations?: boolean }) {
  const { t } = useTranslation();
  const groups = PICK_ORDER.map((g) => ({ g, items: picks.items.filter((i) => i.group === g) })).filter((x) => x.items.length);
  return (
    <section aria-labelledby="picks-title" className="rounded-btn border border-border p-3">
      <h4 id="picks-title" className="font-bold">{t(picks.conditions.length ? 'plan.picks.title' : 'plan.picks.titlePlain', { site })}</h4>
      {groups.map(({ g, items }) => (
        <div key={g} className="mt-2">
          <h5 className={`font-bold ${PICK_TONE[g]}`}>{t(`plan.picks.group.${g}`)}</h5>
          <ul className="mt-1 list-disc space-y-1 pl-5">
            {items.map((i) => (
              <li key={i.food}>
                {i.food.charAt(0).toUpperCase() + i.food.slice(1)}
                {i.reason && (g === 'allergy'
                  ? <span role="alert" className="mt-1 block rounded-btn bg-warn-soft p-2 text-sm font-bold text-warn">{i.reason}</span>
                  : <span className="block text-sm text-ink-muted">{i.reason}</span>)}
              </li>
            ))}
          </ul>
        </div>
      ))}
      <p className="mt-2 text-sm text-ink-muted">{t(donations ? 'plan.picks.donations' : 'plan.picks.inventory')}</p>
      {picks.note && picks.conditions.length > 0 && <p className="mt-1 text-sm text-ink-muted">{picks.note}</p>}
    </section>
  );
}

const actionBtn = 'inline-flex min-h-tap items-center gap-2 rounded-btn bg-primary px-4 font-bold text-white';

export function UncertaintyBox({ issue }: { issue: Unresolved }) {
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const { source, phone } = issue;
  const hasActions = !!source || !!phone || issue.kind === 'ask';
  return (
    <div className="rounded-btn bg-info-soft p-3 text-info">
      <p className="flex items-start gap-2 font-bold"><InfoIcon size={20} className="mt-0.5" /><span><span className="sr-only">{t('plan.unconfirmed')}</span>{issue.text}</span></p>
      {issue.consequence && <p className="mt-1 pl-7">{issue.consequence}</p>}
      {hasActions && (
        <div className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-0 pl-7 text-sm">
          {source && <span>{source.name}{source.updated_at ? ` · ${t('plan.updated', { date: formatDate(source.updated_at, i18n.language) })}` : ''}</span>}
          {issue.kind === 'verify' && source?.url && (
            <a href={source.url} target="_blank" rel="noopener noreferrer" className={actionClass}>{t('plan.checkSource')}<ExternalIcon size={16} /><span className="sr-only">{t('plan.opensNewTab')}</span></a>
          )}
          {issue.kind === 'verify' && phone && (
            <a href={`tel:${phone.replace(/\D/g, '')}`} className={actionClass}><PhoneIcon size={16} />{t('plan.call', { phone })}</a>
          )}
          {issue.kind === 'ask' && (
            <button type="button" className={actionClass} onClick={() => navigate('/chat', { state: { reopen: issue.question_id } })}><ChatIcon size={16} />{t('plan.answerInChat')}</button>
          )}
        </div>
      )}
    </div>
  );
}

const replanClass = 'min-h-tap rounded-btn border border-border-strong bg-surface px-3 font-bold text-primary disabled:opacity-50';

/** "None of these places work for me": back to the chat, where the person loosens one of their answers (the search is
 * run again from the corrected conversation, nothing else is lost). Never a new search. */
export function ReplanActions({ disabled, onLoosen }: { disabled: boolean; onLoosen: () => void }) {
  const { t } = useTranslation();
  return (
    <section aria-label={t('plan.replanTitle')} className="no-print">
      <h2 className="mb-2 font-bold">{t('plan.replanTitle')}</h2>
      <button type="button" disabled={disabled} className={replanClass} onClick={onLoosen}>{t('plan.replan.notForMe')}</button>
    </section>
  );
}

export function PlanStep({ n, name, title, icon, pill, last, done, onToggle, children }: {
  n: number; name: string; title?: string; icon: ReactNode; pill?: string; last?: boolean; done: boolean; onToggle: () => void; children: ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <li id={`step-${n}`} className="relative scroll-mt-4 pl-12">
      {!last && <span aria-hidden="true" className="absolute bottom-[-12px] left-[17px] top-10 w-0.5 bg-border-strong" />}
      <span aria-hidden="true" className={`absolute left-0 top-0 flex h-9 w-9 items-center justify-center rounded-full font-bold ${done ? 'bg-primary text-white' : 'border-2 border-primary bg-surface text-primary'}`}>
        {done ? <CheckIcon size={18} bold /> : n}
      </span>
      <section aria-label={t('plan.stepOf', { n, name })} className={`rounded-card border bg-surface p-4 ${done ? 'border-border opacity-70' : 'border-border-strong'}`}>
        <div className="flex items-center justify-between gap-2">
          <span className="flex items-center gap-1.5 text-sm font-bold uppercase tracking-wider text-ink-muted"><span className="text-primary">{icon}</span>{name}</span>
          {pill && <span className="rounded-[999px] bg-neutral-soft px-2.5 py-0.5 text-sm font-bold">{pill}</span>}
        </div>
        {title && <h3 className={`mt-1 text-lg font-bold ${done ? 'line-through decoration-2' : ''}`}>{title}</h3>}
        <div className="mt-1 space-y-2">{children}</div>
        <button type="button" aria-pressed={done} onClick={onToggle} className="no-print mt-3 inline-flex min-h-tap items-center gap-2 rounded-btn border border-border-strong px-3 text-sm font-bold">
          <span aria-hidden="true" className={`flex h-5 w-5 items-center justify-center rounded border-2 ${done ? 'border-primary bg-primary text-white' : 'border-border-strong'}`}>
            {done && <CheckIcon size={14} bold />}
          </span>
          {t(done ? 'plan.done' : 'plan.markDone')}
        </button>
      </section>
    </li>
  );
}
