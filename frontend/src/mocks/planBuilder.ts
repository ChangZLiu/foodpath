/** Builds the Plan, inspect record and opaque record state (design.md §11.4). */
import type { InspectRecord, LatLng, Need, Plan, Site, Source, Unresolved } from '../api/types';
import { distanceMeters, formatMiles } from '../lib/geo';
import type { Conversation } from './engine';
import { MockSite, SITES, siteById } from './data/sites';
import { daysAgo, formatClock, formatRange, parseClientTime, toMinutes } from './time';

export interface RecordState { plans: number; plan_id?: string; site_id?: string; needs?: string[] }

const OSM: Source = { name: 'OpenStreetMap', url: 'https://www.openstreetmap.org/' };
const INDYGO: Source = { name: 'IndyGo', url: 'https://www.indygo.net/' };
const NWS: Source = { name: 'National Weather Service', url: 'https://forecast.weather.gov/MapClick.php?lat=39.7684&lon=-86.1581' };
const COMPASS = 'Community Compass';
const COMPASS_URL = 'https://www.indyhunger.org/';
const DAY_NAMES = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

const openToday = (s: MockSite, day: number) => s.schedule.days.includes(day);
const groceries = (s: { service_type: Site['service_type'] }) => s.service_type !== 'hot_meal';

export function toSite(s: MockSite, origin: LatLng, nowIso: string): Site {
  const { day, minutes } = parseClientTime(nowIso);
  const open = toMinutes(s.schedule.open), close = toMinutes(s.schedule.close);
  const today = openToday(s, day);
  const { schedule: _s, hours_confirmed: _h, requires_id: _r, bus_route: _b, documents: _d, appointment: _a, eligibility: _e,
    health_options: _o, ...site } = s;
  return {
    ...site,
    distance_m: distanceMeters(origin, s),
    open_now: today && minutes >= open && minutes < close,
    hours_today: today ? formatRange(open, close)
      : `Closed today · ${s.schedule.days.map((d) => DAY_NAMES[d]).join(', ')} ${formatRange(open, close)}`,
  };
}

function windowLabel(s: MockSite, day: number): string {
  if (!openToday(s, day)) return 'Closed today';
  const open = toMinutes(s.schedule.open);
  const kind = s.service_type !== 'hot_meal' ? 'Open' : open >= 960 ? 'Dinner' : open < 600 ? 'Breakfast' : 'Lunch';
  return `${kind} ${formatRange(open, toMinutes(s.schedule.close))}`;
}

function pick(c: Conversation): { site: MockSite; rejected?: MockSite } {
  const f = c.facts;
  const noId = f.hasId === false || c.skipped.includes('photo_id');
  const ids = c.flow === 'dinner' ? ['downtown_evening', 'eastside_supper']
    : f.canCook === true ? ['market_pantry', 'fountain_pantry'] : ['circle_kitchen', 'massave_lunch'];
  const excluded = (s: MockSite) => c.excluded.some((e) => e.site_id === s.id);
  const candidates = ids.map((id) => siteById(id)!);
  let rejected: MockSite | undefined;
  for (const s of candidates) {
    if (excluded(s)) continue;
    if (noId && s.requires_id) { rejected = rejected ?? s; continue; }
    return { site: s, rejected };
  }
  const fallback = SITES.find((s) => s.service_type === 'hot_meal' && !excluded(s) && !(noId && s.requires_id));
  return { site: fallback ?? candidates[0], rejected };
}

function buildNeeds(c: Conversation): Need[] {
  const f = c.facts;
  const needs: Need[] = [];
  const add = (id: string, label: string, status: Need['status'] = 'stated', sensitive = false) => needs.push({ id, label, status, sensitive });
  if (c.skipped.includes('can_cook')) add('can_cook', "Can't cook", 'assumed');
  else if (f.canCook === false) add('can_cook', "Can't cook today");
  else if (f.canCook === true) add('can_cook', 'Can cook');
  const names: Record<string, string> = { diabetes: 'Diabetes', high_bp: 'High blood pressure', allergy: 'Food allergy', low_sodium: 'Low sodium' };
  for (const h of f.health) add(`health:${h}`, names[h], 'stated', true);
  if (c.skipped.includes('health')) add('health', 'Health needs', 'skipped', true);
  if (c.skipped.includes('photo_id')) add('photo_id', 'No photo ID', 'assumed');
  else if (f.hasId === false) add('photo_id', 'No photo ID');
  else if (f.hasId === true) add('photo_id', 'Has photo ID');
  return needs;
}

function buildEat(c: Conversation, s: MockSite): Plan['eat'] {
  const { health, canCook } = c.facts;
  const diabetes = health.includes('diabetes');
  const lowSalt = health.includes('high_bp') || health.includes('low_sodium');
  const sugarAvoid = 'Sweet drinks, desserts, white bread', saltAvoid = 'Salty soups, chips, processed meats';
  if (groceries(s)) {
    if (diabetes) return { title: 'Groceries for low-sugar meals', reason: 'You can cook, so groceries last for several days. Choose beans, eggs and fresh vegetables.', avoid: sugarAvoid };
    if (lowSalt) return { title: 'Groceries for low-salt meals', reason: 'You can cook, so you control the salt. Choose fresh produce, eggs and dried beans.', avoid: saltAvoid };
    return { title: 'Groceries for several days', reason: 'You can cook, so a pantry can give you food for several days.' };
  }
  const dinner = c.flow === 'dinner';
  const skipped = c.skipped.includes('can_cook');
  const cooking = skipped ? "I assumed you can't cook, so I picked a ready-to-eat meal."
    : canCook === false ? "You can't cook today, so a ready-to-eat meal makes sense." : undefined;
  if (diabetes) {
    const extra = s.health_options ? 'This kitchen lists low-sugar options. Ask for the plate without dessert.' : "This place doesn't list low-sugar options. Ask staff what fits.";
    return { title: 'Low-sugar hot meal', reason: [cooking, extra].filter(Boolean).join(' '), avoid: sugarAvoid };
  }
  if (lowSalt) {
    const extra = s.health_options ? 'This kitchen lists low-salt options. Ask for no added salt.' : "This place doesn't list low-salt options. Ask staff what fits.";
    return { title: 'Low-salt hot meal', reason: [cooking, extra].filter(Boolean).join(' '), avoid: saltAvoid };
  }
  return { title: dinner ? 'Hot dinner' : 'Hot lunch', reason: cooking };
}

function fitFor(s: MockSite, chosen: MockSite, c: Conversation, nowIso: string): Pick<Site, 'fit' | 'fit_reason'> {
  const { day, minutes } = parseClientTime(nowIso);
  const f = c.facts;
  const ex = c.excluded.find((e) => e.site_id === s.id);
  if (s.id === chosen.id) return { fit: 'in_plan' };
  if (ex) return { fit: 'poor_fit', fit_reason: ex.reason === 'closed' ? "You said it's closed" : "You said you can't get there" };
  if ((f.canCook === false || c.skipped.includes('can_cook')) && groceries(s)) return { fit: 'poor_fit', fit_reason: 'Groceries · needs a kitchen' };
  if (f.hasId === false && s.requires_id) return { fit: 'poor_fit', fit_reason: 'Photo ID required' };
  if (!openToday(s, day)) return { fit: 'poor_fit', fit_reason: 'Closed today' };
  if (minutes >= toMinutes(s.schedule.close)) return { fit: 'poor_fit', fit_reason: 'Closed for the rest of today' };
  if (!s.hours_confirmed) return { fit: 'unsure', fit_reason: 'Hours not confirmed' };
  if (f.health.length && s.service_type === 'hot_meal' && !s.health_options) return { fit: 'unsure', fit_reason: 'Menu not listed' };
  return {};
}

function buildChanges(c: Conversation, prev: RecordState, site: MockSite, needs: Need[]): string[] {
  const changes: string[] = [];
  const old = prev.site_id ? siteById(prev.site_id) : undefined;
  if (old && old.id !== site.id) {
    const ex = c.excluded.find((e) => e.site_id === old.id);
    changes.push(ex?.reason === 'closed' ? `Switched to ${site.name}: ${old.name} is closed`
      : ex?.reason === 'unreachable' ? `Switched to ${site.name}: you can't get to ${old.name}`
      : `Switched to ${site.name} to fit what you told me`);
  }
  const labels = needs.map((n) => n.label), before = prev.needs ?? [];
  for (const l of labels) if (!before.includes(l)) changes.push(`Added: ${l}`);
  for (const l of before) if (!labels.includes(l)) changes.push(`Removed: ${l}`);
  if (c.otherFeedback.length) changes.push('Added a check before you go, based on what you told me');
  return changes.length ? changes : ['Nothing else changed. This is still the best option I found'];
}

export function buildPlan(c: Conversation, prev: RecordState, origin: LatLng, nowIso: string) {
  const { day, minutes, date } = parseClientTime(nowIso);
  const { site: s, rejected } = pick(c);
  const site = toSite(s, origin, nowIso);
  const d = site.distance_m ?? 0;
  const walking = d <= 1200;
  const dur = walking ? Math.max(1, Math.ceil(d / 80)) : Math.max(8, Math.round(d / 350) + 4);
  const open = toMinutes(s.schedule.open), close = toMinutes(s.schedule.close);
  const today = openToday(s, day);
  const viable = today && minutes + dur < close - 15;
  const arrive = Math.max(open + 15, minutes + dur);

  const compass = (ago: number): Source => ({ name: COMPASS, url: COMPASS_URL, updated_at: daysAgo(date, ago) });
  const unresolved: Unresolved[] = [];
  const add = (u: Unresolved) => unresolved.push(u);
  if (!s.hours_confirmed) add({ id: 'hours', section: 'go', kind: 'verify', text: 'Today’s hours aren’t confirmed.',
    consequence: 'If it’s closed when you get there, you could miss this meal. Call before you leave.', source: compass(13), phone: s.phone });
  if (today && !viable) add({ id: 'too_late', section: 'go', kind: 'verify', text: 'This may be over for today by the time you arrive.',
    consequence: 'You may need to go tomorrow at the same time, or pick another place.', phone: s.phone });
  if (s.id === 'market_pantry') add({ id: 'proof_address', section: 'prepare', kind: 'verify', text: 'They may also ask for proof of address.',
    consequence: 'Without it you might only get a small emergency bag. Bring a piece of mail if you can.', source: compass(21), phone: s.phone });
  if (c.facts.health.includes('allergy')) add({ id: 'allergens', section: 'eat', kind: 'verify', text: 'Allergen information isn’t listed for this meal.',
    consequence: 'It may not be safe for your allergy. Ask staff before you eat, or call ahead.', phone: s.phone });
  if (c.skipped.includes('can_cook')) add({ id: 'cook_unknown', section: 'eat', kind: 'ask', text: 'I don’t know if you can cook.',
    consequence: 'I assumed you can’t and picked a hot meal. If you can, a pantry could give you food for several days.', question_id: 'can_cook' });
  if (c.skipped.includes('health')) add({ id: 'health_unknown', section: 'eat', kind: 'ask', text: 'I don’t know your health needs.',
    consequence: 'This meal might be high in sugar or salt.', question_id: 'health' });
  if (c.skipped.includes('photo_id')) add({ id: 'id_unknown', section: 'prepare', kind: 'ask', text: 'I don’t know if you have a photo ID.',
    consequence: 'I picked a place that doesn’t check ID, even though a closer one does.', question_id: 'photo_id' });
  c.otherFeedback.forEach((note, i) => add({ id: `feedback_${i}`, section: 'other', kind: 'verify', text: `You said: “${note}”`,
    consequence: 'I can’t check this myself. Call the site to confirm before you go.', phone: s.phone }));

  const summary = walking ? `${dur}-minute walk (${formatMiles(d)})` : `Bus ${s.bus_route} · about ${dur} min, including a short walk`;
  const weather = c.flow === 'dinner' ? 'Clear and cool tonight, around 50°F. Bring a jacket.' : 'Rain likely after 12 PM. Bring an umbrella or a rain jacket.';
  const needs = buildNeeds(c);
  const plans = prev.plans + 1;
  const planId = `plan-${plans}`;
  const plan: Plan = {
    id: planId, needs, eat: buildEat(c, s),
    go: { site, window: windowLabel(s, day), why: rejected ? `${rejected.name} is closer but checks photo ID, so I picked a place that doesn’t.` : undefined },
    prepare: { documents: s.documents, appointment: s.appointment, eligibility: s.eligibility,
      none_listed: !s.documents.length && !s.appointment && !s.eligibility },
    travel: { summary, mode: walking ? 'walking' : 'transit', leave_by: viable ? formatClock(arrive - dur) : undefined,
      arrive_by: viable ? formatClock(arrive) : undefined, weather_note: weather, sources: [walking ? OSM : INDYGO, NWS] },
    unresolved,
    changes: prev.plan_id ? buildChanges(c, prev, s, needs) : [],
    alternatives: SITES.map((o) => ({ ...toSite(o, origin, nowIso), ...fitFor(o, s, c, nowIso) })),
    questions_asked: c.answeredCount,
  };
  const inspect: InspectRecord = {
    needs: needs.map((n) => ({ id: n.id, label: n.label, status: n.status, how: c.facts.how[n.id] })),
    evidence: [
      { fact: `${s.name}: ${plan.go.window}${s.hours_confirmed ? '' : ' (not confirmed)'}`, source: compass(13) },
      { fact: `${s.name}: photo ID ${s.requires_id ? 'required' : 'not required'}`, source: { name: 'FoodPath demo site data', updated_at: daysAgo(date, 2) } },
      { fact: `Distance ${formatMiles(d)}, ${walking ? 'walking' : 'transit'} about ${dur} min`, source: walking ? OSM : INDYGO },
      { fact: weather, source: { ...NWS, updated_at: daysAgo(date, 0) } },
    ],
    unresolved: unresolved.map((u) => ({ id: u.id, kind: u.kind, text: u.text, consequence: u.consequence })),
    plan_id: planId,
    last_changes: plan.changes,
  };
  const record: RecordState = { plans, plan_id: planId, site_id: s.id, needs: needs.map((n) => n.label) };
  return { plan, inspect, record };
}
