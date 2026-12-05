import { forwardRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import type { Site } from '../api/types';
import { directionsUrl, formatMiles } from '../lib/geo';
import { useSession } from '../state/session';
import { CheckIcon, ExternalIcon, InfoIcon } from './icons';
import { SiteFacts } from './SiteFacts';

export function FitBadge({ fit }: { fit: NonNullable<Site['fit']> }) {
  const { t } = useTranslation();
  const style = fit === 'in_plan' ? 'bg-primary text-white' : fit === 'unsure' ? 'bg-info-soft text-info' : 'bg-neutral-soft text-ink-muted';
  return (
    <span className={`inline-flex items-center gap-1 rounded-[999px] px-2.5 py-0.5 text-sm font-bold ${style}`}>
      {fit === 'in_plan' && <CheckIcon size={14} bold />}{fit === 'unsure' && <InfoIcon size={14} />}{t(`map.fit.${fit}`)}
    </span>
  );
}

export const SiteCard = forwardRef<HTMLLIElement, { site: Site; n: number; selected: boolean; onSelect: () => void }>(
  function SiteCard({ site, n, selected, onSelect }, ref) {
    const { origin } = useSession();
    const { t } = useTranslation();
    const inPlan = site.fit === 'in_plan';
    const expanded = selected || inPlan;
    const border = selected ? 'border-2 border-ink' : inPlan ? 'border-2 border-primary' : 'border border-border';
    const meta = [site.travel_text ?? (site.distance_m !== undefined ? formatMiles(site.distance_m) : undefined), site.hours_today ?? t('plan.noHours'),
      site.cost ? t(`plan.cost.${site.cost}`) : undefined].filter(Boolean).join(' · ');
    return (
      <li ref={ref} className="scroll-mt-2">
        <div className={`rounded-card bg-surface ${border}`}>
          <button type="button" aria-pressed={selected} onClick={onSelect} className="flex w-full gap-3 p-4 text-left">
            <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full font-bold ${inPlan || selected ? 'bg-primary text-white' : 'bg-neutral-soft text-ink'}`} aria-hidden="true">{n}</span>
            <span className="min-w-0 flex-1">
              <span className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1"><span className="font-bold">{site.name}</span>{site.fit && <FitBadge fit={site.fit} />}</span>
              <span className="block text-sm text-ink-muted">{meta}</span>
              {site.open_now && <span className="block text-sm font-bold text-primary">{t('map.openNow')}</span>}
              {site.summary && <span className="mt-1 block">{site.summary}</span>}
              {!!site.foods?.length && <span className="mt-1 block text-sm"><span className="font-bold">{t(site.foods_source === 'donations' ? 'plan.foodsDonations' : 'plan.foods')}</span>{site.foods.join(', ')}</span>}
              {site.fit_reason && <span className={`mt-1 block text-sm ${site.fit === 'unsure' ? 'text-info' : 'text-ink-muted'}`}>{site.fit_reason}</span>}
            </span>
          </button>
          <div className="px-4 pb-3 pl-[3.75rem]"><SiteFacts site={site} /></div>
          {expanded && (
            <div className="flex gap-2 px-4 pb-4">
              <a href={directionsUrl(site, 'walking', origin)} target="_blank" rel="noopener noreferrer" className="flex min-h-tap flex-1 items-center justify-center gap-1.5 rounded-btn bg-primary px-3 font-bold text-white">
                {t('plan.directions')}<ExternalIcon size={16} /><span className="sr-only">{t('plan.opensNewTab')}</span>
              </a>
              {inPlan && <Link to="/plan" className="flex min-h-tap flex-1 items-center justify-center rounded-btn border border-border-strong px-3 font-bold text-primary">{t('map.details')}</Link>}
            </div>
          )}
        </div>
      </li>
    );
  },
);
