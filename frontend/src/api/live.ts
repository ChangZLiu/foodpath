/**
 * The real backend (backend/README.md, "API reference") mapped onto the app's model in types.ts. Pages and state only see
 * that model, so this file is the whole contract with the server.
 *
 *   POST /api/turn {session_id?, text} → SSE: session, status*, then one of question | plan | answer | error
 *   (answer: a nutrition question; a search question that was waiting comes back in follow_ups and is shown as `resume`)
 *   GET  /api/sites?category&county&day&time&limit → {sites: [...]}
 *
 * What the backend doesn't have, and how it is bridged here:
 * - Conversation record: `session_id` is carried in the model's opaque `record`.
 * - Structured turns: option, skip, correction and feedback turns are sent as plain text the engine can read.
 * - Search questions have no options, so they are answered by typing; "which food?" (qid nutrition_food) has buttons. Skip sends "No preference", which every question invites.
 * - A plan event where no need found a site isn't a plan: it becomes `no_plan`, carrying the backend's reason. One with no items
 *   at all says nothing, so it is treated as a failed turn the person can retry.
 * - Plans have one site per need and no meal or travel advice: the first site becomes `go`, others `also`. Hours, open-now and
 *   the checks are worked out here from the site record, and "What changed" by comparing with the previous plan.
 */
import { originBody } from './start';
import i18n from '../i18n';
import { DAY_KEYS, DayKey, formatRange, parseClock } from '../lib/hours';
import { arr, num, str, strs } from './adapters';
import { SITES_STATE } from '../config/app';
import { clientTime } from './client';
import type { SiteDetails, Choice, FeedbackReason, TravelBy, InspectRecord, Need, NoMatchWhy, PickGroup, PickList, Plan, Question, Site, SiteTypeFilter, Source, TurnRequest, TurnResponse,
  Unresolved, When } from './types';

type Raw = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any
type Window = [string, number, number];

const t = (key: string, opts?: Record<string, unknown>) => i18n.t(`live.${key}`, opts ?? {}) as string;
const FOOD = 'Food Assistance';
const SESSION_ID = /^[0-9a-f]{32}$/;
/** Categories whose very name reveals a health detail (same idea as the backend's HEALTH_ELIGIBILITY). */
const SENSITIVE_CATEGORIES = new Set(['Health Care', 'Medical Support Services', 'Mental Health Care', 'Substance Use Services',
  'Pregnancy and Reproductive Health', 'Disability and Rehabilitation']);

const humanize = (v: string) => v.replace(/_/g, ' ');
const label = (group: string, v: string) => t(`${group}.${v}`, { defaultValue: humanize(v) });
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

function windowsOf(raw: Raw): Window[] {
  return arr(raw.windows).flatMap((w) => {
    const [day, start, end] = arr(w);
    return typeof day === 'string' && typeof start === 'number' && typeof end === 'number' ? [[day, start, end] as Window] : [];
  });
}

/** The hours on `day`; `on` names that day when it isn't today (a plan for Thursday says "Closed Thursday"). */
function hoursToday(windows: Window[], day: string, on?: string): string | undefined {
  const today = windows.filter((w) => w[0] === day).sort((a, b) => a[1] - b[1]);
  if (today.length) return today.map(([, s, e]) => (s === 0 && e === 1440 ? t('allDay') : formatRange(s, e))).join(', ');
  if (!windows.length) return undefined;
  return on ? t('closedOn', { day: on, days: listedDays(windows) }) : t('closedToday', { days: listedDays(windows) });
}

/** "Thursday": the weekday of a client time, in the reader's language. */
export const weekdayOf = (time: string) => parseClock(time).date.toLocaleDateString(i18n.language, { weekday: 'long' });

/** When the person plans to go: the next `day` (mon..sun, the backend's schedule.day) at `hhmm`, else 10:00, the same
 * moment the backend looks up buses for (core/travel.departure). Undefined for today or no day: the plan is for now. */
export function visitTime(now: string, day?: string, hhmm?: string): string | undefined {
  const i = DAY_KEYS.indexOf(day as DayKey);
  const { date } = parseClock(now);
  const ahead = (i - date.getDay() + 7) % 7;
  if (i < 0 || ahead === 0) return undefined;
  const [h, m] = /^\d{1,2}:\d{2}$/.test(hhmm ?? '') ? hhmm!.split(':').map(Number) : [10, 0];
  return clientTime(new Date(date.getFullYear(), date.getMonth(), date.getDate() + ahead, h, m));
}

function listedDays(windows: Window[]): string {
  const days = new Set(windows.map((w) => w[0]));
  return DAY_KEYS.filter((d) => days.has(d)).map((d) => t(`day.${d}`)).join(', ');
}

function serviceType(raw: Raw): Site['service_type'] {
  if (!strs(raw.categories).includes(FOOD)) return 'other';
  const name = (str(raw.name) ?? '').toLowerCase();
  if (/meal|kitchen|supper|lunch|dinner|breakfast|caf[eé]/.test(name)) return 'hot_meal';
  if (/deliver|mobile|truck/.test(name)) return 'mobile';
  if (/pantry|food bank/.test(name)) return 'pantry';
  return 'other';
}

/** "12 Main St, South Bend, IN 46601": street when listed, then city, state and ZIP, so map links find the right place. */
export function siteAddress(raw: Raw): string | undefined {
  const region = [SITES_STATE, str(raw.zipcode)].filter(Boolean).join(' ');
  const parts = [str(raw.address), str(raw.city), str(raw.city) || str(raw.zipcode) ? region : undefined].filter(Boolean);
  return parts.length ? parts.join(', ') : undefined;
}

const title = (s: string) => s.toLowerCase().replace(/\b\w/g, (c) => c.toUpperCase());

/** The location the search used: "46556", "South Bend" or "St. Joseph County" (directions add the state). */
export function originOf(program: Raw): string | undefined {
  const zip = strs(program.zipcodes)[0], city = strs(program.cities)[0], county = strs(program.counties)[0];
  return zip ?? (city ? title(city) : county ? `${title(county)} County` : undefined);
}

/** `planned`: `time` is a day the person plans to go, not now, so hours are for that day and nothing is "open now". */
const ORDINAL = ['', '1st', '2nd', '3rd', '4th', '5th'];

/** When a place actually serves: its weekly hours by day, its monthly days ("2nd Tue"), one-off dates, else the
 * provider's own words; and its note (holidays, closed weeks). */
export function scheduleOf(raw: Raw): { schedule: string[]; note?: string } {
  const hours = (s: number, e: number) => (s === 0 && e === 1440 ? t('allDay') : formatRange(s, e));
  const weekly = DAY_KEYS.flatMap((d) => {
    const w = windowsOf(raw).filter((x) => x[0] === d).sort((a, b) => a[1] - b[1]);
    return w.length ? [`${t(`day.${d}`)} ${w.map(([, s, e]) => hours(s, e)).join(', ')}`] : [];
  });
  const monthly = arr(raw.monthly).flatMap((m) => {
    const [d, s, e, weeks] = arr(m);
    if (typeof d !== 'string' || typeof s !== 'number' || typeof e !== 'number') return [];
    const which = arr(weeks).map((n) => (n === -1 ? t('lastWeek') : ORDINAL[Number(n)] ?? '')).filter(Boolean);
    return [`${which.join(t('and'))} ${t(`day.${d}`)} ${hours(s, e)}`.trim()];
  });
  const dated = arr(raw.dates).flatMap((x) => {
    const [d, s, e] = arr(x);
    if (typeof d !== 'string' || typeof s !== 'number' || typeof e !== 'number') return [];
    const [y, mo, da] = d.split('-').map(Number);
    return [`${new Date(y, mo - 1, da).toLocaleDateString(i18n.language, { month: 'short', day: 'numeric' })} ${hours(s, e)}`];
  });
  const schedule = [...weekly, ...monthly, ...dated];
  if (!schedule.length && str(raw.hours_text)) schedule.push(str(raw.hours_text)!);
  return { schedule, note: str(raw.hours_note) };
}

/** Who can get food there and what it takes, in the order a person needs it. */
export function requirementsOf(raw: Raw): string[] {
  const out: string[] = [];
  const who = strs(raw.eligibility).filter((e) => !['none', 'unknown'].includes(e));
  if (who.length) out.push(t('details.for', { who: who.map((e) => label('eligibility', e)).join(', ') }));
  const docs = strs(raw.document_requirements).filter((d) => !['none', 'unknown'].includes(d));
  if (docs.length) out.push(t('details.bring', { docs: docs.map((d) => label('document', d)).join(', ') }));
  const how = intakeOf(raw).filter((m) => m !== 'walk_in');
  if (how.length) out.push(how.map((m) => label('intake', m)).join(' · '));
  if (str(raw.visit_limit)) out.push(t('details.limit', { limit: str(raw.visit_limit) }));
  if (strs(raw.zip_limits).length) out.push(t('details.zips', { zips: strs(raw.zip_limits).join(', ') }));
  out.push(...strs(raw.rules));
  return [...new Set(out)];
}

export function detailsOf(raw: Raw): SiteDetails {
  const { schedule, note } = scheduleOf(raw);
  const checked = str(raw.checked_at), updated = str(raw.updated_at);
  return { organization: str(raw.provider) || str(raw.name) || '', schedule, ...(note ? { hoursNote: note } : {}), requirements: requirementsOf(raw),
    ...(checked ? { verified: checked.slice(0, 10), verifiedBy: 'research' as const } : updated ? { verified: updated.slice(0, 10), verifiedBy: 'directory' as const } : {}) };
}

export function adaptLiveSite(raw: Raw, time: string = clientTime(), planned = false): Site {
  const { day, minutes } = parseClock(time);
  const key = DAY_KEYS[day];
  const windows = windowsOf(raw);
  return {
    id: str(raw.site_id) ?? '',
    name: str(raw.name) ?? '',
    address: siteAddress(raw),
    phone: str(raw.phone),
    // only a point that is the place itself is a directions target; a ZIP code or town centre is for distance only
    ...(['site', 'address', ''].includes(str(raw.geo_precision) ?? '') ? { lat: num(raw.lat), lng: num(raw.lon) } : {}),
    service_type: serviceType(raw),
    hours_today: hoursToday(windows, key, planned ? weekdayOf(time) : undefined),
    open_now: planned ? undefined : windows.length ? windows.some(([d, s, e]) => d === key && s <= minutes && minutes < e) : undefined,
    summary: strs(raw.categories).join(' · ') || undefined,
    city: str(raw.city),
    county: strs(raw.counties)[0],
    zipcode: str(raw.zipcode),
    ...(strs(raw.foods).length ? { foods: strs(raw.foods) } : {}),
    ...(strs(raw.foods).length && str(raw.foods_source) === 'donations' ? { foods_source: 'donations' as const } : {}),
    ...(str(raw.food_format) ? { food_format: str(raw.food_format) } : {}),
    ...(/^https?:\/\//.test(str(raw.website) ?? '') ? { website: str(raw.website) } : {}),
    details: detailsOf(raw),
  };
}

/** `visit`: the plan's day (visitTime), when the list is for that day rather than today. */
export const liveAdaptSites = (raw: unknown, visit?: string): Site[] => arr((raw as Raw)?.sites).map((s) => {
  const site = visit ? adaptLiveSite(s as Raw, visit, true) : adaptLiveSite(s as Raw), miles = num((s as Raw).distance_miles);     // from the starting point, when sent
  const trip = travelText((s as Raw).travel as Raw | undefined);                     // with a search range: the timed trip
  const took = num((s as Raw).minutes);                                              // its minutes by the range's ways
  return { ...site, ...(miles !== undefined ? { distance_m: miles * 1609.34 } : {}), ...(took !== undefined ? { travel_min: took } : {}),
    ...(trip.text ? { travel_text: trip.text, by_transit: trip.transit, travel_by: trip.by } : {}) };
});

/** The map's search range: places within `minutes` by the fastest of `modes`, timed from the starting point. */
export interface SearchRange { modes: string[]; minutes: number }
/** The map's filters: the documents the person has ("nothing": only places that ask for none), and who they are
 * (places open to everyone, plus those for these groups). */
export interface SiteFilters { documents?: string[]; eligibility?: string[] }

/** `near`: the starting point; the places nearest it come first (the county is then not needed). */
export function liveSitesPath(when: When, type: SiteTypeFilter, county?: string, time: string = clientTime(),
  near?: { lat: number; lon: number }, range?: SearchRange, filters?: SiteFilters): string {
  const q = new URLSearchParams({ limit: '20' });
  const { day, minutes } = parseClock(time);
  if (when !== 'week') q.set('day', DAY_KEYS[day]);
  if (when === 'now') q.set('time', `${String(Math.floor(minutes / 60)).padStart(2, '0')}:${String(minutes % 60).padStart(2, '0')}`);
  if (type !== 'all') q.set('category', FOOD);
  if (near) { q.set('lat', String(near.lat)); q.set('lon', String(near.lon)); } else if (county) q.set('county', county);
  filters?.documents?.forEach((d) => q.append('document', d));
  filters?.eligibility?.forEach((e) => q.append('eligibility', e));
  if (near && range) {
    range.modes.forEach((m) => q.append('mode', m));
    q.set('within', String(range.minutes));
  }
  return `/api/sites?${q}`;
}

/** 25 -> "25", 209 -> "3 h 29": the {{min}} in the travel strings. */
const mins = (m: number) => { const r = Math.round(m); return r < 60 ? `${r}` : `${Math.floor(r / 60)} h ${r % 60}`; };

/** The backend's trace of a need that found nothing (PlanItem.trace). */
export function whyOf(item: Raw): NoMatchWhy {
  const tr: Raw = item.trace ?? {};
  const rows = (v: unknown) => arr(v).flatMap((r) => (str((r as Raw).label) ? [r as Raw] : []));
  return {
    category: str(item.category) ?? '',
    steps: rows(tr.steps).map((r) => ({ label: r.label, count: num(r.count) ?? 0 })),
    relax: rows(tr.relax).map((r) => ({ field: str(r.field) ?? '', label: r.label, count: num(r.count) ?? 0 })),
    limit: num(tr.limit) ?? 20,
  };
}

/** "18 min walk" or "25 min by bus · Route 7 · 1 transfer · 6 min walking"; "About …" when only estimated. A walk over
 * 30 min also gets a bus time: that day's, else the next day with a bus, else a distance estimate (core/travel.Trip). */
const WEEK = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
/** The backend's English day name in the reader's language (9 November 2026 was a Monday). */
const dayName = (d: string) => (WEEK.includes(d)
  ? new Date(2026, 10, 9 + WEEK.indexOf(d)).toLocaleDateString(i18n.language, { weekday: 'long' }) : d);

const BY: Record<string, TravelBy> = { bike: 'bicycling', drive: 'driving' };

export function travelText(trip: Raw | undefined): { text?: string; transit: boolean; by?: TravelBy } {
  const out = travelTextBare(trip);
  // times from Google's Routes API are shown with its credit (Google Maps Platform terms)
  return out.text && trip && str(trip.source) === 'google' ? { ...out, text: `${out.text} · ${t('travel.google')}` } : out;
}

function travelTextBare(trip: Raw | undefined): { text?: string; transit: boolean; by?: TravelBy } {
  if (!trip) return { transit: false };
  // a bike or car time counts when the person can use it and it is the fastest (backend core/travel.Trip.best)
  const modes = strs(trip.modes);
  const own = (['bike', 'drive'] as const).filter((m) => modes.includes(m) && num(trip[`${m}_min`]) !== undefined)
    .sort((a, b) => (num(trip[`${a}_min`]) ?? 0) - (num(trip[`${b}_min`]) ?? 0))[0];
  const usableBus = trip.transit_day || trip.transit_estimated ? undefined : num(trip.transit_min);   // a bus on another day does not count
  const others = [num(trip.walk_min), usableBus].filter((m): m is number => m !== undefined);
  if (own && (num(trip[`${own}_min`]) ?? 0) <= Math.min(Infinity, ...others)) {
    return { text: (trip.estimated ? t('travel.about') : '') + t(`travel.${own}`, { min: mins(num(trip[`${own}_min`]) ?? 0) }), transit: false, by: BY[own] };
  }
  const walk = num(trip.walk_min), ride = num(trip.transit_min);
  const later = str(trip.transit_day), guessed = !!trip.transit_estimated;
  const transit = ride !== undefined && !later && !guessed && (walk === undefined || ride < walk);
  const about = trip.estimated ? t('travel.about') : '';
  if (transit) {
    const routes = strs(trip.routes), transfers = num(trip.transfers) ?? 0, walking = num(trip.walk_min_in_transit) ?? 0;
    const bits = [t('travel.transit', { min: mins(ride) }),
      ...(trip.estimated ? [t('travel.ifBus')] : [
        routes.length ? t('travel.routes', { count: routes.length, routes: routes.join(', ') }) : '',
        t('travel.transfers', { count: transfers }), walking ? t('travel.walking', { min: Math.round(walking) }) : '',
        (num(trip.wait_min) ?? 0) >= 5 ? t('travel.wait', { min: Math.round(num(trip.wait_min) ?? 0) }) : ''])];
    return { text: about + bits.filter(Boolean).join(' · '), transit, by: 'transit' };
  }
  if (walk === undefined) return { transit: false };
  const bus = ride === undefined || walk <= 30 ? ''
    : later ? t('travel.laterBus', { min: mins(ride), day: dayName(later) }) + (strs(trip.routes).length ? ` (${t('travel.routes', { count: strs(trip.routes).length, routes: strs(trip.routes).join(', ') })})` : '')
    : guessed ? t('travel.guessBus', { min: mins(ride) }) : '';
  return { text: about + t('travel.walk', { min: mins(walk) }) + (bus ? ` · ${bus}` : ''), transit, by: 'walking' };
}

/** An option's label in the person's language: documents and situation chips share the account page's names. */
function optionLabel(o: Raw): string {
  const id = str(o.id) ?? '', group = str(o.group), fallback = str(o.label) ?? '';
  if (group === 'documents' && !id.startsWith('none_')) return i18n.t(`account.documentNames.${id}`, { defaultValue: fallback });
  if (group === 'situation' && !id.startsWith('none_')) return i18n.t(`account.tagNames.${id}`, { defaultValue: fallback });
  return t(`travel.option.${id}`, { defaultValue: fallback });
}

function adaptQuestion(raw: Raw): Question {
  const fields = strs(raw.fields);
  const food = raw.qid === 'nutrition_food';      // "Which one do you mean? 1. … 2. …": the options become buttons
  return {
    id: str(raw.qid) || 'question',
    text: food ? (str(raw.text) ?? '').split(/ 1\. /)[0] : str(raw.text) ?? '',
    short_label: fields.length ? fields.map((f) => label('field', f)).join(', ') : str(raw.text) ?? '',
    why: str(raw.reason),
    options: (arr(raw.options) as Raw[]).map((o) => ({ id: str(o.id) ?? '', label: optionLabel(o), sent: str(o.label),
      ...(str(o.group) ? { group: str(o.group) } : {}) })),
    allow_free_text: true,
    skippable: !food,
    fields,
    unread: strs(raw.unread),
    multi: raw.multi === true,
  };
}

/** How a place takes people in, every way it lists ("Walk in · Call first"): never a search filter, the person picks by it. */
const INTAKE_ORDER = ['walk_in', 'call', 'appointment', 'online', 'text', 'email', 'mail'];
const intakeOf = (raw: Raw) => strs(raw.intake_methods).sort((a, b) => INTAKE_ORDER.indexOf(a) - INTAKE_ORDER.indexOf(b));

function howToStart(methods: string[]): string | undefined {
  return methods.length ? methods.map((m) => label('intake', m)).join(' · ') : undefined;
}

export const intakeLabel = (m: string) => label('intake', m);

function needsOf(items: Raw[]): Need[] {
  const needs: Need[] = [];
  for (const item of items) {
    const id = str(item.need_id) ?? `need-${needs.length}`, category = str(item.category) ?? '';
    const program: Raw = item.program ?? {};
    needs.push({ id, label: category, status: 'stated', sensitive: SENSITIVE_CATEGORIES.has(category) });
    for (const d of strs(program.available_documents))
      needs.push({ id: `${id}:document:${d}`, label: cap(label('document', d)), status: 'stated', sensitive: false });
    // Eligibility can reveal income, housing or health, so all of it stays off the card by default.
    for (const e of strs(program.eligibility))
      needs.push({ id: `${id}:eligibility:${e}`, label: cap(label('eligibility', e)), status: 'stated', sensitive: true });
  }
  return needs.filter((n, i) => needs.findIndex((o) => o.label === n.label) === i);
}

/** `on`: the plan's weekday when it isn't today ("isn't listed as open on Thursday"). */
function checksFor(site: Site, raw: Raw, program: Raw, day: string, on?: string): Unresolved[] {
  const source: Source | undefined = str(raw.source) ? { name: raw.source, updated_at: str(raw.updated_at) } : undefined;
  const windows = windowsOf(raw);
  const checks: Unresolved[] = [];
  const check = (id: string, text: string, consequence: string, section: Unresolved['section']) =>
    checks.push({ id: `${id}_${site.id}`, section, kind: 'verify', text, consequence, source, phone: site.phone });
  if (!windows.length) check('hours', t('checks.noHours'), t('checks.noHoursThen'), 'go');
  else if (!windows.some((w) => w[0] === day))
    check('not_today', on ? t('checks.notOnDay', { name: site.name, day: on }) : t('checks.notToday', { name: site.name }), t('checks.notTodayThen', { days: listedDays(windows) }), 'go');
  const stated = strs(program.eligibility);
  const unmet = strs(raw.eligibility).filter((e) => !stated.includes(e));
  if (unmet.length)
    check('eligibility', t('checks.eligibility', { who: unmet.map((e) => label('eligibility', e)).join(', ') }), t('checks.eligibilityThen'), 'prepare');
  return checks;
}

function changesFrom(previous: Plan, next: Plan, feedback: { reason: FeedbackReason } | undefined): string[] {
  const from = previous.go.site, to = next.go.site;
  if (from && to && from.id !== to.id) {
    if (feedback?.reason === 'closed') return [t('changes.closed', { to: to.name, from: from.name })];
    if (feedback?.reason === 'unreachable') return [t('changes.unreachable', { to: to.name, from: from.name })];
    return [t('changes.fit', { to: to.name })];
  }
  if (feedback?.reason === 'closed' || feedback?.reason === 'unreachable') return [t('changes.noOther')];
  return [t('changes.none')];
}

export function adaptLivePlan(raw: Raw, req: Pick<TurnRequest, 'turn' | 'client_time' | 'history'>, id: string, previous?: Plan): Plan {
  const items: Raw[] = arr(raw.items) as Raw[];
  // the day asked for ("tomorrow", "on Friday"): hours, checks and the other places are for that day, not today
  const schedule = ((items.find((i) => i.site) ?? items[0])?.program?.schedule ?? {}) as Raw;
  const visit = visitTime(req.client_time, str(schedule.day), str(schedule.time) ?? str(schedule.start_time));
  const time = visit ?? req.client_time;
  const on = visit && weekdayOf(visit);
  const key = DAY_KEYS[parseClock(time).day];
  const found = items.filter((i) => i.site).map((item) => ({
    item, raw: item.site as Raw, site: placeOf(item.site as Raw, item.travel as Raw, num(item.distance_miles), time, !!visit),
  }));
  const primary = found[0];
  const site = primary?.site;
  const window = (s: Site) => s.hours_today;
  const program = (primary?.item.program ?? {}) as Raw;
  const choices = primary ? [choiceOf(primary.site, primary.raw, program, key, on),
    ...(arr(primary.item.options) as Raw[]).filter((o) => o.site).map((o) =>
      choiceOf(placeOf(o.site as Raw, o.travel as Raw, num(o.distance_miles), time, !!visit), o.site as Raw, program, key, on))] : [];
  const { documents, eligibility, appointment } = choices[0] ?? { documents: [] };
  const category = str(primary?.item.category) ?? str(items[0]?.category) ?? '';
  const note = req.turn.feedback?.reason === 'other' ? req.turn.feedback.note : undefined;

  const unresolved: Unresolved[] = [
    ...(choices[0]?.checks ?? []),
    ...found.slice(1).flatMap((f) => checksFor(f.site, f.raw, f.item.program ?? {}, key, on)),
    ...items.filter((i) => !i.site).map((i, n) => ({
      id: `missing_${str(i.need_id) ?? n}`, section: 'other' as const, kind: 'verify' as const,
      text: t('checks.missing', { category: str(i.category) ?? '' }), consequence: str(i.note) ?? t('checks.missingThen'),
    })),
    ...(note ? [{ id: 'feedback_0', section: 'other' as const, kind: 'verify' as const, phone: site?.phone,
      text: t('checks.said', { note }), consequence: t('checks.saidThen') }] : []),
  ];

  const plan: Plan = {
    id,
    needs: needsOf(items),
    eat: { title: category, reason: str(primary?.item.note), service: category !== FOOD, picks: picksOf(primary?.item.guide as Raw | undefined) },
    go: { site: site && { ...site, fit: 'in_plan' }, window: site && window(site) },
    also: found.slice(1).map((f) => ({ category: str(f.item.category) ?? '', site: f.site, window: window(f.site), note: str(f.item.note) })),
    prepare: { documents, appointment, eligibility, none_listed: !documents.length && !appointment && !eligibility },
    travel: { mode: site?.travel_by ?? (site?.by_transit ? 'transit' : 'walking'), summary: site?.travel_text },
    unresolved,
    alternatives: found.map((f) => ({ ...f.site, fit: 'in_plan' as const })),
    questions_asked: req.history.filter((h) => h.role === 'assistant' && h.question_id).length,
    area: site?.city,
    origin: originOf((primary?.item.program ?? items[0]?.program ?? {}) as Raw),
    ...(choices.length > 1 ? { choices } : {}),
    ...(visit ? { visit } : {}),
  };
  if (previous) plan.changes = changesFrom(previous, plan, req.turn.feedback);
  return plan;
}

const PICK_GROUPS: PickGroup[] = ['allergy', 'take', 'pick', 'go_easy', 'skip', 'unchecked'];

/** The guide's pick list (a pantry that lists its foods); undefined without one. */
function picksOf(guide: Raw | undefined): PickList | undefined {
  const raw = guide?.picks as Raw | undefined;
  const items = (arr(raw?.items) as Raw[]).flatMap((i) => {
    const group = PICK_GROUPS.find((g) => g === i.group), food = str(i.food);
    return group && food ? [{ food, matched: str(i.matched), group, reason: str(i.reason) ?? '' }] : [];
  });
  return items.length ? { items, conditions: strs(raw?.conditions), note: str(guide?.note) } : undefined;
}

/** A plan site with its distance and travel time from the starting point. */
function placeOf(raw: Raw, travel: Raw | undefined, miles: number | undefined, time: string, planned = false): Site {
  const site = adaptLiveSite(raw, time, planned);
  const trip = travelText(travel);
  return { ...site, intake: intakeOf(raw), ...(miles !== undefined ? { distance_m: miles * 1609.34 } : {}),
    ...(trip.text ? { travel_text: trip.text, by_transit: trip.transit, travel_by: trip.by } : {}) };
}

function choiceOf(site: Site, raw: Raw, program: Raw, day: string, on?: string): Choice {
  return { site, documents: strs(raw.document_requirements).map((d) => cap(label('document', d))),
    eligibility: strs(raw.eligibility).map((e) => label('eligibility', e)).join(', ') || undefined,
    appointment: howToStart(intakeOf(raw)), checks: checksFor(site, raw, program, day, on) };
}

/** Make another of the plan's choices its place: what to bring, how to get there and what to check follow it. */
export function choosePlace(plan: Plan, siteId: string): Plan {
  const next = plan.choices?.find((c) => c.site.id === siteId);
  const current = plan.choices?.find((c) => c.site.id === plan.go.site?.id);
  if (!next || !current || next === current) return plan;
  const stale = new Set(current.checks.map((u) => u.id));
  const { documents, appointment, eligibility } = next;
  return {
    ...plan,
    go: { site: { ...next.site, fit: 'in_plan' }, window: next.site.hours_today },
    prepare: { documents, appointment, eligibility, none_listed: !documents.length && !appointment && !eligibility },
    travel: { ...plan.travel, mode: next.site.travel_by ?? (next.site.by_transit ? 'transit' : 'walking'), summary: next.site.travel_text },
    unresolved: [...next.checks, ...plan.unresolved.filter((u) => !stale.has(u.id))],
    alternatives: plan.alternatives.map((s) => (s.id === current.site.id ? { ...next.site, fit: 'in_plan' as const } : s)),
    area: next.site.city,
  };
}

function inspectOf(plan: Plan): InspectRecord {
  return {
    plan_id: plan.id,
    needs: plan.needs.map((n) => ({ id: n.id, label: n.label, status: n.status })),
    evidence: plan.alternatives.map((s) => ({ fact: `${s.name}: ${s.hours_today ?? ''}` })),
    unresolved: plan.unresolved.map((u) => ({ id: u.id, kind: u.kind, text: u.text, consequence: u.consequence })),
    last_changes: plan.changes,
  };
}

/** Text the engine reads for a turn. Fixed English on purpose: these are for the engine, not shown to the person. */
export function turnText(req: Pick<TurnRequest, 'turn'>, previous?: Plan): string {
  const { turn } = req;
  if (turn.kind === 'skip') return 'No preference';
  if (turn.kind === 'feedback' && turn.feedback) {
    const place = previous?.go.site?.name ?? 'That place';
    const said = turn.feedback.reason === 'closed' ? `${place} is closed.`
      : turn.feedback.reason === 'unreachable' ? `I can't get to ${place}.`
      : `There is a problem with ${place}: ${turn.feedback.note ?? turn.text ?? ''}`;
    return `${said} Please suggest a different place.`;
  }
  return turn.engine_text ?? turn.text ?? '';
}

export type LiveResult = { response: TurnResponse } | { error: { code: string; message?: string } };

/** One `POST /api/turn`: builds the body, then collects the SSE events into a TurnResponse. */
export class LiveTurn {
  private sessionId?: string;
  private traceId = '';
  private final?: { event: string; data: Raw };
  private readonly started = Date.now();

  constructor(private readonly req: TurnRequest, private readonly previous?: Plan) {}

  body(): { session_id?: string; text: string; rewind_to?: number; edit_index?: number; origin?: ReturnType<typeof originBody>;
    visit_date?: string; ask_start: true } {
    const { record, start } = this.req;
    const { rewind_to: rewind, edit_index: edit, visit_date: visit } = this.req.turn;
    const sid = record && SESSION_ID.test(record) ? record : undefined;
    return { ...(sid ? { session_id: sid } : {}), text: turnText(this.req, this.previous),
             ...(rewind !== undefined && sid ? { rewind_to: rewind } : {}), ...(edit !== undefined && sid ? { edit_index: edit } : {}),
             ...(start ? { origin: originBody(start) } : {}), ...(visit ? { visit_date: visit } : {}), ask_start: true };
  }

  onEvent(event: string, data: Raw, onStatus?: (text: string) => void): void {
    if (event === 'session') { this.sessionId = str(data.session_id); this.traceId = str(data.trace_id) ?? ''; }
    else if (event === 'status') { if (str(data.text)) onStatus?.(data.text); }
    else if (['question', 'plan', 'answer', 'error'].includes(event)) this.final = { event, data };
  }

  result(): LiveResult {
    const { final } = this;
    if (!final) return { error: { code: 'BAD_RESPONSE' } };
    if (final.event === 'error') return { error: { code: str(final.data.code) ?? 'internal', message: str(final.data.message) } };
    const record = this.sessionId ?? this.req.record ?? '';
    const planRaw: Raw = final.data.plan ?? {};
    const meta = {
      request_id: this.traceId, assistant_impl: 'foodpath-backend', latency_ms: Date.now() - this.started,
      ...(str(planRaw.site_data_version) ? { site_data_version: planRaw.site_data_version } : {}),
    };
    if (final.event === 'question')
      return { response: { type: 'question', question: adaptQuestion(final.data), record, meta } };
    if (final.event === 'answer') {
      const sources = arr(final.data.sources).flatMap((s) => (str((s as Raw).name) ? [{ name: (s as Raw).name, url: str((s as Raw).url) }] : []));
      const resume = (arr(final.data.follow_ups) as Raw[]).map((f) => str(f.text)).find(Boolean);
      const pairs = (v: unknown) => (arr(v) as Raw[]).flatMap((c) => (str(c.id) && str(c.label) ? [{ id: str(c.id)!, label: str(c.label)! }] : []));
      const conditions = pairs(final.data.conditions), options = pairs(final.data.condition_options);
      return { response: { type: 'answer', answer: { text: str(final.data.text) ?? '', sources, ...(resume ? { resume } : {}),
        ...(options.length ? { conditions, condition_options: options } : {}),
        ...(final.data.question_type === 'general_advice' && options.length ? { lists: true } : {}),
        ...(str(final.data.note) ? { note: str(final.data.note) } : {}) }, record, meta } };
    }
    const items = arr(planRaw.items) as Raw[];
    if (!items.length) return { error: { code: 'BAD_RESPONSE' } };
    if (!items.some((i) => i.site)) {
      const details = items.flatMap((i) => (str(i.note) ? [`${str(i.category) ?? ''}: ${i.note}`.replace(/^: /, '')] : []));
      const why = items.flatMap((i) => (i.trace ? [whyOf(i)] : []));
      return { response: { type: 'no_plan', reason: str(planRaw.message) ?? t('noPlan'), details, record, meta,
        ...(why.length ? { why } : {}), ...(str(planRaw.farther) ? { farther: str(planRaw.farther) } : {}) } };
    }
    const plan = adaptLivePlan(planRaw, this.req, `plan-${this.traceId || Date.now()}`, this.previous);
    const message = plan.changes?.length ? t('updated') : str(planRaw.message);
    return { response: { type: 'plan', message, plan, record, meta, inspect: this.req.inspect ? inspectOf(plan) : undefined } };
  }
}
