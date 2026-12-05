import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { Site } from '../api/types';

/** The five facts every place shows: who runs it, where, when it actually serves, what it takes to get food there,
 * and when the information was last checked (so the person knows how far to trust it). */
export function SiteFacts({ site, requirements = true }: { site: Site; requirements?: boolean }) {
  const { t, i18n } = useTranslation();
  const d = site.details;
  if (!d) return null;
  const checked = d.verified ? (() => {
    const [y, m, day] = d.verified.split('-').map(Number);
    return new Date(y, m - 1, day || 1).toLocaleDateString(i18n.language, { year: 'numeric', month: 'short', day: 'numeric' });
  })() : undefined;
  const rows: [string, ReactNode][] = [
    [t('facts.organization'), d.organization],
    [t('facts.address'), site.address ?? t('facts.noAddress')],
    [t('facts.hours'), d.schedule.length ? (
      <>{d.schedule.map((h) => <span key={h} className="block">{h}</span>)}{d.hoursNote && <span className="block text-ink-muted">{d.hoursNote}</span>}</>
    ) : t('plan.noHours')],
    ...(requirements ? [[t('facts.requirements'), d.requirements.length
      ? <>{d.requirements.map((r) => <span key={r} className="block">{r}</span>)}</> : t('facts.noRequirements')] as [string, ReactNode]] : []),
    [t('facts.checked'), checked ? t(d.verifiedBy === 'research' ? 'facts.checkedResearch' : 'facts.checkedDirectory', { date: checked }) : t('facts.notChecked')],
  ];
  return (
    <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="font-bold text-ink-muted">{k}</dt>
          <dd className="min-w-0 break-words">{v}</dd>
        </div>
      ))}
    </dl>
  );
}
