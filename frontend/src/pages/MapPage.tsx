import { useQuery } from '@tanstack/react-query';
import { createRef, ReactNode, RefObject, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useLocation } from 'react-router-dom';
import type { MapPreset } from '../lib/mapPreset';
import { DOCUMENT_TAGS, TRAVEL_MODES, TravelMode, getProfile } from '../api/account';
import { hasAccount } from '../api/auth';
import { appView } from '../platform';
import { API_MODE, clientTime, getSites } from '../api/client';
import { SiteFilters } from '../api/live';
import type { Site, SiteTypeFilter } from '../api/types';
import { PageHeader } from '../components/Header';
import { InfoIcon } from '../components/icons';
import { MapSite, MapView } from '../components/MapView';
import { SiteCard } from '../components/SiteCard';
import { DEMO_CITY } from '../config/app';
import { errorMessage } from '../lib/errors';
import { distanceMeters } from '../lib/geo';
import { useLocationCtx } from '../state/location';
import { useSession } from '../state/session';

const FIT_RANK: Record<string, number> = { in_plan: 0, none: 1, unsure: 2, poor_fit: 3 };
const WITHIN = [0, 20, 40, 60, 90];          // minutes; 0 = any distance. 40 is the plan's first reach (core/travel.LEVEL_MIN)
const ANY_TIME_MIN = 180;                    // sorting by time needs trips: the backend's longest range
type Sort = 'distance' | 'time';
const SORTS: Sort[] = ['distance', 'time'];
// who a place is for, as the account's tags: the groups people most often ask about first
const OPEN_TO = ['senior', 'family', 'youth', 'pregnant', 'veteran', 'disability', 'homeless', 'low_income'] as const;
// the map is for food only (live: the Food Assistance category; the demo data is all food)
const TYPE: SiteTypeFilter = API_MODE === 'live' ? 'meals' : 'all';

// one fixed height for every filter control: iOS draws selects and date fields at its own height and ignores min-height
const field = 'h-[44px] w-full rounded-btn border border-border-strong bg-surface px-2 text-[16px] leading-none';
const select = `${field} fa-select`;
const isoDay = (d: Date) => d.toLocaleDateString('en-CA');

/** The same arrow as the filter dropdowns (styles/index.css, select.fa-select). */
const Chevron = () => (
  <svg aria-hidden width="12" height="8" viewBox="0 0 12 8" className="mr-1 shrink-0"><path d="M1 1l5 5 5-5" fill="none" stroke="currentColor" strokeWidth="2" /></svg>
);

/** A labelled filter: a small caption over its control. */
function Filter({ label, htmlFor, children }: { label: string; htmlFor?: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <label htmlFor={htmlFor} className="block truncate text-xs font-bold text-ink-muted">{label}</label>
      {children}
    </div>
  );
}

/** A dropdown of checkboxes (several can apply: the documents you have, who you are), summarised on its button. */
function MultiSelect({ id, label, summary, options, chosen, onChange, all, alignEnd }: {
  id: string; label: string; summary: string; options: { value: string; label: string }[]; chosen: string[]; onChange: (v: string[]) => void;
  /** A first choice that means "no filter" ("Everyone"): ticked when nothing else is, and ticking it clears the rest. */
  all?: string;
  /** In the right-hand column: the list opens leftwards, so it never runs off a phone's screen. */
  alignEnd?: boolean;
}) {
  const box = useRef<HTMLDetailsElement>(null);
  useEffect(() => {                                    // a tap outside closes it
    const close = (e: MouseEvent) => { if (box.current?.open && !box.current.contains(e.target as Node)) box.current.open = false; };
    document.addEventListener('click', close);
    return () => document.removeEventListener('click', close);
  }, []);
  return (
    <Filter label={label}>
      <details ref={box} className="relative">
        <summary id={id} aria-label={`${label}: ${summary}`} className={`${field} flex cursor-pointer list-none items-center justify-between gap-1`}>
          <span className="truncate">{summary}</span><Chevron />
        </summary>
        <fieldset className={`absolute ${alignEnd ? 'right-0' : 'left-0'} z-20 mt-1 max-h-72 w-[min(16rem,calc(100vw-3rem))] overflow-y-auto rounded-btn border border-border bg-surface p-2 shadow-lg`}>
          <legend className="sr-only">{label}</legend>
          {all && (
            <label className="flex min-h-tap items-center gap-2 border-b border-border text-sm font-bold">
              <input type="checkbox" className="h-5 w-5 accent-primary" checked={!chosen.length} onChange={() => onChange([])} />
              {all}
            </label>
          )}
          {options.map((o) => (
            <label key={o.value} className="flex min-h-tap items-center gap-2 text-sm">
              <input type="checkbox" className="h-5 w-5 accent-primary" checked={chosen.includes(o.value)}
                onChange={(e) => onChange(e.target.checked ? [...chosen, o.value] : chosen.filter((v) => v !== o.value))} />
              {o.label}
            </label>
          ))}
        </fieldset>
      </details>
    </Filter>
  );
}

const hasCoords = (s: Site): s is Site & { lat: number; lng: number } => s.lat !== undefined && s.lng !== undefined;

export default function MapPage() {
  const { t, i18n } = useTranslation();
  const { plan, start } = useSession();
  const { location, source, ensureLocation } = useLocationCtx();
  const live = API_MODE === 'live';
  const today = isoDay(new Date());
  const planDay = live && plan?.visit ? plan.visit.slice(0, 10) : undefined;
  // from a search that ended without a plan: the filters its answers set ("See places on the map")
  const preset = (useLocation().state as { preset?: MapPreset } | null)?.preset;
  const [day, setDay] = useState<string>(preset?.day ?? planDay ?? today);       // '' = any day
  const [documents, setDocuments] = useState<string[]>(preset?.documents ?? []);
  const [openTo, setOpenTo] = useState<string[]>(preset?.eligibility ?? []);
  const [sort, setSort] = useState<Sort>('distance');
  const [within, setWithin] = useState(0);
  const [selected, setSelected] = useState<string>();
  // the phone app folds the filters behind one button, so the map and the places get the screen
  const app = appView();
  const [showFilters, setShowFilters] = useState(!app);

  useEffect(() => { if (!live) void ensureLocation(); }, [live, ensureLocation]);

  const county = live ? plan?.go.site?.county : undefined;
  const near = live && start ? { lat: start.lat, lon: start.lon } : undefined;     // nearest to where the person starts
  // how the person gets there, for "within" and for sorting by time: the first way saved on the account, until picked
  const profile = useQuery({ queryKey: ['profile'], queryFn: getProfile, enabled: live && hasAccount() });
  const saved = profile.data?.consents.storage ? profile.data.prefs.travel_modes : undefined;
  const [picked, setMode] = useState<TravelMode | undefined>(preset?.mode);
  const mode: TravelMode = picked ?? saved?.[0] ?? 'walk';
  const ways: TravelMode[] = [mode];
  const timed = within > 0 || sort === 'time';
  const range = near && timed ? { modes: ways, minutes: within || ANY_TIME_MIN } : undefined;
  // the day: today's hours (and "open now") for today; that day's hours for another; any day, every listed day
  const when = day === '' ? 'week' as const : 'today' as const;
  const visit = day && day !== today ? clientTime(new Date(`${day}T10:00`)) : undefined;
  const filters: SiteFilters = { documents, eligibility: openTo };
  const query = useQuery({
    queryKey: ['sites', location.lat, location.lng, day, county, near?.lat, near?.lon, range?.modes.join(), range?.minutes,
      documents.join(), openTo.join()],
    queryFn: () => getSites(location, when, TYPE, county, near, range, visit, filters),
    enabled: live || source !== 'pending',
  });

  const raw = query.data;
  const anyCoords = !!raw?.some(hasCoords);
  // Live mode only asks for the device position if the directory has coordinates to compare it with.
  useEffect(() => { if (live && anyCoords && !near) void ensureLocation(); }, [live, anyCoords, near, ensureLocation]);

  const sites = useMemo(() => {
    const fits = new Map((plan?.alternatives ?? []).map((a) => [a.id, a]));
    const device = live && !near && source === 'device';   // with a starting point, distances are from it (server)
    const merged = (raw ?? []).map((s) => {
      const alt = fits.get(s.id);
      const distance_m = device && hasCoords(s) ? distanceMeters(location, s) : s.distance_m;
      return { ...s, distance_m, fit: alt?.fit, fit_reason: alt?.fit_reason };
    });
    const by = (s: Site) => (sort === 'distance' ? s.distance_m : s.travel_min ?? s.distance_m) ?? Number.MAX_VALUE;
    return merged.sort((a, b) => (plan ? FIT_RANK[a.fit ?? 'none'] - FIT_RANK[b.fit ?? 'none'] : 0) || by(a) - by(b));
  }, [raw, plan, live, source, location, near, sort]);

  const refs = useMemo(() => new Map<string, RefObject<HTMLLIElement>>(sites.map((s) => [s.id, createRef<HTMLLIElement>()])), [sites]);
  const pickFromMap = (id: string) => {
    setSelected(id);
    refs.get(id)?.current?.scrollIntoView?.({ block: 'nearest' });
  };
  const mapSites: MapSite[] = sites.flatMap((s, i) => (hasCoords(s) ? [{ ...s, n: i + 1 }] : []));
  // the dot: the chat's starting point, else the phone's position; never the default centre used when neither is known
  const you = start ? { lat: start.lat, lng: start.lon } : source === 'device' ? location : undefined;

  const subtitle = live ? t('map.subtitleLive') : t(plan ? 'map.subtitleRanked' : 'map.subtitleDistance', { city: DEMO_CITY });
  const note = live ? (raw && raw.length > 0 && !anyCoords ? t('map.noPositions') : undefined)
    : source === 'fallback' ? t('map.fallback') : source === 'far' ? t('map.fallbackFar') : undefined;
  const clear = () => { setDay(''); setDocuments([]); setOpenTo([]); setWithin(0); };
  const docSummary = documents.includes('nothing') ? t('map.docs.nothing')
    : documents.length ? documents.map((d) => t(`map.docs.${d}`)).join(', ') : t('map.docs.any');
  const openSummary = openTo.length ? openTo.map((e) => t(`account.tagNames.${e}`)).join(', ') : t('map.openTo.everyone');
  const activeFilters = [day !== (planDay ?? today), documents.length > 0, openTo.length > 0, within > 0, sort !== 'distance'].filter(Boolean).length;
  const dayLabel = (d: string) => new Date(`${d}T12:00`).toLocaleDateString(i18n.language, { weekday: 'short', month: 'short', day: 'numeric' });

  const filterSummary = [day ? dayLabel(day) : t('map.noDate'), documents.length ? docSummary : '', openTo.length ? openSummary : '',
    within ? t('map.within.minutes', { minutes: within }) : ''].filter(Boolean).join(' · ');
  return (
    <>
      <PageHeader title={t('map.title')} subtitle={subtitle} backTo={plan ? '/plan' : '/chat'} />
      <main className="min-h-0 flex-1 overflow-y-auto px-4 pb-4">
        {note && <p className="mb-2 flex items-center gap-1.5 text-sm text-ink-muted" role="status"><InfoIcon size={16} />{note}</p>}
        {!live && source === 'pending' && (
          <div className="flex h-[210px] items-center justify-center rounded-card border border-border bg-surface text-ink-muted" role="status">{t('map.locating')}</div>
        )}
        {(live ? anyCoords : source !== 'pending') && <MapView you={you} sites={mapSites} selected={selected} onSelect={pickFromMap} />}

        {preset && <p role="status" className="mt-3 rounded-btn bg-primary-soft p-2 text-sm">{t('chat.mapFromAnswers')}</p>}
        {app && (
          <button type="button" aria-expanded={showFilters} aria-controls="map-filters" onClick={() => setShowFilters(!showFilters)}
            className="mt-3 flex min-h-tap w-full items-center justify-between gap-2 rounded-btn border border-border-strong bg-surface px-3 text-left">
            <span className="min-w-0">
              <span className="font-bold">{activeFilters ? t('map.filters', { count: activeFilters }) : t('map.filtersNone')}</span>
              {!showFilters && <span className="block truncate text-sm text-ink-muted">{filterSummary}</span>}
            </span>
            <span aria-hidden className={`transition-transform ${showFilters ? 'rotate-180' : ''}`}>▾</span>
          </button>
        )}
        {showFilters && <section id="map-filters" aria-label={t('map.filterLabel')} className="mt-3 grid grid-cols-2 gap-2 rounded-card border border-border bg-surface p-3">
          <Filter label={t('map.day')} htmlFor="map-day">
            <input id="map-day" type="date" value={day} min={today} onChange={(e) => setDay(e.target.value)} className={`${field} min-w-0`} />
            <button type="button" onClick={() => setDay(day ? '' : planDay ?? today)} className="min-h-[36px] text-xs font-bold text-primary underline underline-offset-2">
              {day ? t('map.clearDate') : t('map.setDate')}
            </button>
          </Filter>
          <MultiSelect id="map-docs" alignEnd label={t('map.docs.label')} summary={docSummary} chosen={documents}
            onChange={(v) => setDocuments(v.includes('nothing') && !documents.includes('nothing') ? ['nothing'] : v.filter((d) => d !== 'nothing'))}
            options={[{ value: 'nothing', label: t('map.docs.nothing') }, ...DOCUMENT_TAGS.map((d) => ({ value: d, label: t(`map.docs.${d}`) }))]} />
          <MultiSelect id="map-open" label={t('map.openTo.label')} summary={openSummary} chosen={openTo} onChange={setOpenTo} all={t('map.openTo.everyone')}
            options={[...new Set([...OPEN_TO, ...openTo])].map((e) => ({ value: e, label: t(`account.tagNames.${e}`) }))} />
          <Filter label={t('map.sort.label')} htmlFor="map-sort">
            <select id="map-sort" value={sort} onChange={(e) => setSort(e.target.value as Sort)} className={select} disabled={!near && live}>
              {SORTS.map((s) => <option key={s} value={s} disabled={s !== 'distance' && !near && live}>{t(`map.sort.${s}`)}</option>)}
            </select>
          </Filter>
          <div className="col-span-2 grid grid-cols-2 gap-2">
            {/* how first, then how long: "Walking · up to 20 min" */}
            <Filter label={t('map.within.by')} htmlFor="map-mode">
              <select id="map-mode" value={mode} onChange={(e) => setMode(e.target.value as TravelMode)} className={select} disabled={!near && live}>
                {TRAVEL_MODES.map((m) => <option key={m} value={m}>{t(`map.within.mode.${m}`)}</option>)}
              </select>
            </Filter>
            <Filter label={t('map.within.label')} htmlFor="map-within">
              <select id="map-within" value={within} onChange={(e) => setWithin(Number(e.target.value))} className={select} disabled={!near && live}>
                {WITHIN.map((m) => <option key={m} value={m}>{m ? t('map.within.minutes', { minutes: m }) : t('map.within.any')}</option>)}
              </select>
            </Filter>
          </div>
          <p className="col-span-2 text-xs text-ink-muted">
            {live && !near ? t('map.range.needStart')
              : range ? t(within ? 'map.range.title' : 'map.range.sortedBy', { minutes: range.minutes,
                ways: ways.map((m) => t(`map.range.mode.${m}`)).join(t('map.range.or')) })
                : day ? t('map.showingDay', { day: dayLabel(day) }) : t('map.showingAnyDay')}
          </p>
        </section>}

        <h2 className="sr-only">{t('map.list')}</h2>
        {query.isLoading && <p className="mt-4 text-ink-muted" role="status">{t('map.loading')}</p>}
        {query.isError && <p className="mt-4" role="alert">{errorMessage(query.error, t)}</p>}
        {query.isSuccess && sites.length === 0 && (
          <div className="mt-4 rounded-card border border-border bg-surface p-4 text-center">
            <p>{range ? t('map.range.empty') : t('map.empty')}</p>
            <button type="button" onClick={clear} className="mt-2 min-h-tap rounded-btn border border-border-strong px-4 font-bold text-primary">{t('map.clearFilters')}</button>
          </div>
        )}
        {sites.length > 0 && (
          <ol className="mt-3 space-y-2">
            {sites.map((s, i) => <SiteCard key={s.id} ref={refs.get(s.id)} site={s} n={i + 1} selected={selected === s.id} onSelect={() => setSelected(s.id)} />)}
          </ol>
        )}
      </main>
    </>
  );
}
