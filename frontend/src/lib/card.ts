import type { TFunction } from 'i18next';
import type { Plan } from '../api/types';

export interface CardContent {
  seekTitle: string; seekDetail?: string;
  where: string[];                // first line is the name
  also: string[];
  bring: string[];
  travel: string[];
  checks: string[];
  needs: string[];
  healthHidden: boolean;
}

/** Health stays off the card unless the person turns it on. With it off, a plan with a sensitive need gets a generic
 * title, and eat checks and free-text notes (which could mention a condition) are dropped. */
export function cardContent(plan: Plan, includeHealth: boolean, t: TFunction): CardContent {
  const anySensitive = plan.needs.some((n) => n.sensitive);
  const hide = !includeHealth && anySensitive;
  const site = plan.go.site;
  const detail = [plan.eat.reason, plan.eat.avoid ? `${t('plan.limit')}${plan.eat.avoid}` : undefined].filter(Boolean).join(' ');
  const p = plan.prepare;
  return {
    seekTitle: hide ? t(`card.generic.${site?.service_type ?? 'other'}`) : plan.eat.title,
    seekDetail: hide ? undefined : detail || undefined,
    where: site ? [site.name, site.address, plan.go.window ?? site.hours_today, site.phone].filter((x): x is string => !!x) : [],
    also: (plan.also ?? []).map((a) => [a.site.name, a.site.address, a.site.phone].filter(Boolean).join(' · ')),
    bring: [...p.documents, p.appointment && t('plan.appointment', { text: p.appointment }),
      p.eligibility && t('plan.eligibility', { text: p.eligibility })].filter((x): x is string => !!x),
    travel: [plan.travel.summary,
      plan.travel.leave_by && plan.travel.arrive_by ? t('plan.leaveBy', { leave: plan.travel.leave_by, arrive: plan.travel.arrive_by }) : undefined,
      plan.travel.weather_note].filter((x): x is string => !!x),
    checks: plan.unresolved.filter((u) => !(hide && (u.section === 'eat' || u.section === 'other'))).map((u) => `${u.text} ${u.consequence}`.trim()),
    needs: plan.needs.filter((n) => !hide || !n.sensitive).map((n) => n.label),
    healthHidden: hide,
  };
}

export function cardText(c: CardContent, date: string, t: TFunction): string {
  const section = (title: string, lines: string[]) => (lines.length ? [`${title}:`, ...lines, ''] : []);
  return [
    t('card.heading'), '',
    ...section(t('card.seek'), [c.seekTitle, ...(c.seekDetail ? [c.seekDetail] : [])]),
    ...section(t('card.where'), [...c.where, ...c.also]),
    ...section(t('card.prepare'), c.bring.length ? c.bring : [t('card.noneListed')]),
    ...section(t('card.getThere'), c.travel),
    ...section(t('card.check'), c.checks.map((x) => `- ${x}`)),
    ...section(t('card.needs'), c.needs.length ? [c.needs.join(', ')] : []),
    ...(c.healthHidden ? [t('card.healthHidden'), ''] : []),
    `${t('card.generated', { date })} · ${t('app.disclaimer')}`,
  ].join('\n');
}
