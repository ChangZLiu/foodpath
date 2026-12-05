/** Defensive raw → model mapping for responses shaped like types.ts (the mock). The real backend's shape is in live.ts. */
import type { Answer, InspectRecord, Need, Plan, Question, Site, Source, TurnMeta, TurnResponse, Unresolved } from './types';

type Raw = Record<string, unknown>;
const obj = (v: unknown): Raw => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Raw) : {});
export const str = (v: unknown): string | undefined => (typeof v === 'string' && v !== '' ? v : undefined);
export const num = (v: unknown): number | undefined => (typeof v === 'number' && Number.isFinite(v) ? v : undefined);
export const arr = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
export const strs = (v: unknown): string[] => arr(v).filter((x): x is string => typeof x === 'string' && x !== '');
export function oneOf<T extends string>(v: unknown, allowed: readonly T[]): T | undefined;
export function oneOf<T extends string>(v: unknown, allowed: readonly T[], fallback: T): T;
export function oneOf<T extends string>(v: unknown, allowed: readonly T[], fallback?: T) {
  return allowed.includes(v as T) ? (v as T) : fallback;
}

export function adaptSource(raw: unknown): Source | undefined {
  const r = obj(raw);
  const name = str(r.name);
  return name ? { name, url: str(r.url), updated_at: str(r.updated_at) } : undefined;
}
const sources = (v: unknown) => arr(v).map(adaptSource).filter((s): s is Source => !!s);

export function adaptSite(raw: unknown): Site {
  const r = obj(raw);
  return {
    id: str(r.id) ?? '', name: str(r.name) ?? '', address: str(r.address), phone: str(r.phone),
    lat: num(r.lat), lng: num(r.lng), distance_m: num(r.distance_m),
    service_type: oneOf(r.service_type, ['hot_meal', 'pantry', 'mobile', 'grocery_program', 'other'] as const, 'other'),
    hours_today: str(r.hours_today),
    open_now: typeof r.open_now === 'boolean' ? r.open_now : undefined,
    cost: oneOf(r.cost, ['free', 'low_cost', 'fee'] as const),
    summary: str(r.summary),
    fit: oneOf(r.fit, ['in_plan', 'unsure', 'poor_fit'] as const),
    fit_reason: str(r.fit_reason),
  };
}

export function adaptQuestion(raw: unknown): Question {
  const r = obj(raw);
  const text = str(r.text) ?? '';
  const options = arr(r.options).flatMap((o) => {
    const label = str(obj(o).label);
    return label ? [{ id: str(obj(o).id) ?? label, label }] : [];
  });
  return {
    id: str(r.id) ?? '', text, short_label: str(r.short_label) ?? text, why: str(r.why), options,
    allow_free_text: r.allow_free_text !== false, skippable: r.skippable !== false,
  };
}

export function adaptUnresolved(raw: unknown, i: number): Unresolved | undefined {
  const r = obj(raw);
  const text = str(r.text);
  if (!text) return undefined;
  return {
    id: str(r.id) ?? `u${i}`,
    section: oneOf(r.section, ['eat', 'go', 'prepare', 'travel', 'other'] as const, 'other'),
    kind: oneOf(r.kind, ['ask', 'verify'] as const, 'verify'),
    text, consequence: str(r.consequence) ?? '', source: adaptSource(r.source), phone: str(r.phone),
    question_id: str(r.question_id),
  };
}

export function adaptNeed(raw: unknown, i: number): Need | undefined {
  const r = obj(raw);
  const label = str(r.label);
  if (!label) return undefined;
  return {
    id: str(r.id) ?? `n${i}`, label,
    status: oneOf(r.status, ['stated', 'assumed', 'skipped'] as const, 'stated'),
    sensitive: r.sensitive !== false,   // unknown sensitivity is treated as sensitive
  };
}

export function adaptPlan(raw: unknown): Plan {
  const r = obj(raw);
  const eat = obj(r.eat), go = obj(r.go), prepare = obj(r.prepare), travel = obj(r.travel);
  const documents = strs(prepare.documents);
  const appointment = str(prepare.appointment), eligibility = str(prepare.eligibility);
  return {
    id: str(r.id) ?? 'plan',
    needs: arr(r.needs).map(adaptNeed).filter((n): n is Need => !!n),
    eat: { title: str(eat.title) ?? '', reason: str(eat.reason), avoid: str(eat.avoid) },
    go: { site: go.site ? adaptSite(go.site) : undefined, window: str(go.window), why: str(go.why) },
    prepare: {
      documents, appointment, eligibility,
      none_listed: typeof prepare.none_listed === 'boolean' ? prepare.none_listed : !documents.length && !appointment && !eligibility,
    },
    travel: {
      summary: str(travel.summary), mode: travel.mode === 'transit' ? 'transit' : 'walking',
      leave_by: str(travel.leave_by), arrive_by: str(travel.arrive_by), weather_note: str(travel.weather_note),
      sources: sources(travel.sources),
    },
    unresolved: arr(r.unresolved).map(adaptUnresolved).filter((u): u is Unresolved => !!u),
    changes: strs(r.changes),
    alternatives: arr(r.alternatives).map(adaptSite),
    questions_asked: num(r.questions_asked) ?? 0,
  };
}

function adaptAnswer(raw: unknown): Answer {
  const r = obj(raw);
  return { text: str(r.text) ?? '', sources: sources(r.sources), follow_ups: strs(r.follow_ups) };
}

export function adaptTurnResponse(raw: unknown): TurnResponse {
  const r = obj(raw);
  const base = {
    record: str(r.record) ?? '',
    meta: obj(r.meta) as unknown as TurnMeta,
    inspect: r.inspect && typeof r.inspect === 'object' ? (r.inspect as InspectRecord) : undefined,
  };
  if (r.type === 'question' && r.question) return { ...base, type: 'question', message: str(r.message), question: adaptQuestion(r.question) };
  if (r.type === 'answer' && r.answer) return { ...base, type: 'answer', answer: adaptAnswer(r.answer) };
  if (r.type === 'plan' && r.plan) return { ...base, type: 'plan', message: str(r.message), plan: adaptPlan(r.plan) };
  if (r.type === 'no_plan') return { ...base, type: 'no_plan', reason: str(r.reason) ?? '', details: strs(r.details) };
  throw new Error('Unknown turn response');
}

export const adaptSites = (raw: unknown): Site[] => arr(obj(raw).sites).map(adaptSite);
