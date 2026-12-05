/** The signed-in person's FoodPath profile: `GET/PUT /api/me`, `DELETE /api/account`. Contact details live in auth.ts (Cognito). */
import { request } from './client';

/** The account page's old one-choice field; read as the travel modes below when those are not set. */
export type Transport = 'walk' | 'bus' | 'car' | 'ride';
const FROM_TRANSPORT: Record<Transport, TravelMode> = { walk: 'walk', bus: 'transit', car: 'drive', ride: 'drive' };
/** How the person can get to a place (backend core/travel MODES): the search times the fastest one they can use.
 * Answering the chat's travel question saves these too. */
export type TravelMode = 'walk' | 'bike' | 'transit' | 'drive';
export const TRAVEL_MODES: TravelMode[] = ['walk', 'bike', 'transit', 'drive'];
/** The IDs and papers the site data asks for (backend vocab DOCUMENTS): saved ones answer the documents question. */
/** A utility bill or lease is proof of address: one choice (older profiles' separate ones are read as it). */
export const DOCUMENT_TAGS = ['photo_id', 'proof_of_address', 'proof_of_income', 'birth_certificate',
  'social_security', 'insurance_card'] as const;
/** Conditions the nutrition answers and the pantry guide know, stored as the words the backend reads ("high blood pressure"). */
export const CONDITION_TAGS = ['diabetes', 'prediabetes', 'high_blood_pressure', 'overweight', 'high_cholesterol', 'heart_disease',
  'kidney_disease'] as const;
export const conditionWord = (tag: string) => tag.replace(/_/g, ' ');
/** Whether the person can cook or heat food (backend core/cooking): hot meals come first for "none". */
export type Cooking = 'cook' | 'heat' | 'none';
export const COOKING: Cooking[] = ['cook', 'heat', 'none'];
/** Food allergies (backend core/allergy ALLERGENS): food answers and the plan's food list warn when a food's standard
 * recipe shows one. `allergies_other` holds the person's own words for anything else ("strawberries"). */
export const ALLERGENS = ['milk', 'egg', 'fish', 'shellfish', 'tree_nuts', 'peanuts', 'wheat', 'soy', 'sesame', 'gluten'] as const;
export const MAX_OTHER_ALLERGIES = 10;
export const DIETARY = ['vegetarian', 'halal', 'kosher', 'diabetic', 'gluten_free', 'low_sodium', 'baby_food'] as const;
/** The eligibility values the site data uses (backend vocab ELIGIBILITY). Saved tags filter every search. */
export const ELIGIBILITY_TAGS = ['senior', 'veteran', 'family', 'youth', 'pregnant', 'disability', 'homeless', 'low_income', 'medicaid',
  'uninsured', 'resident'] as const;

export interface Profile {
  user_id: string;
  role: 'user' | 'admin';
  language: string;
  consents: { asked: boolean; storage: boolean; history: boolean; health: boolean; location: boolean; meals: boolean };
  prefs: { household_size?: number; transport?: Transport; travel_modes?: TravelMode[] };
  health: { dietary?: string[]; pregnant?: boolean; disability?: boolean; eligibility?: string[]; documents?: string[]; conditions?: string[];
    cooking?: Cooking; allergies?: string[]; allergies_other?: string[] };
  location: { county?: string; city?: string; zipcode?: string };
  version: number;
}

const asProfile = (raw: unknown): Profile => {
  const r = raw as Record<string, any>;
  const c = r.consents ?? {};
  return {
    user_id: String(r.user_id), role: r.role === 'admin' ? 'admin' : 'user', language: r.language || 'en',
    consents: { asked: !!c.asked, storage: !!c.storage, history: !!c.history, health: !!c.health, location: !!c.location, meals: !!c.meals },
    prefs: withModes(r.prefs ?? {}), health: withDocuments(withTags(r.health ?? {})), location: r.location ?? {}, version: Number(r.version ?? 0),
  };
};

function withModes(prefs: Profile['prefs']): Profile['prefs'] {
  if (Array.isArray(prefs.travel_modes)) return { ...prefs, travel_modes: TRAVEL_MODES.filter((m) => prefs.travel_modes?.includes(m)) };
  return prefs.transport && FROM_TRANSPORT[prefs.transport] ? { ...prefs, travel_modes: [FROM_TRANSPORT[prefs.transport]] } : prefs;
}

/** Turn one choice in a list on or off, keeping the order of `all`. */
export function toggle<T extends string>(all: readonly T[], list: readonly string[] | undefined, value: T, on: boolean): T[] {
  const set = new Set(list ?? []);
  if (on) set.add(value); else set.delete(value);
  return all.filter((v) => set.has(v));
}

function withDocuments(h: Profile['health']): Profile['health'] {
  if (!h.documents) return h;
  const docs = new Set(h.documents.map((d) => (d === 'utility_bill' || d === 'lease' ? 'proof_of_address' : d)));
  return { ...h, documents: DOCUMENT_TAGS.filter((d) => docs.has(d)) };
}

/** Profiles saved before the tags have only the pregnant / disability flags: show those as tags too. */
function withTags(h: Profile['health']): Profile['health'] {
  const tags = new Set((h.eligibility ?? []).filter((t) => (ELIGIBILITY_TAGS as readonly string[]).includes(t)));
  if (h.pregnant) tags.add('pregnant');
  if (h.disability) tags.add('disability');
  return { ...h, eligibility: ELIGIBILITY_TAGS.filter((t) => tags.has(t)) };
}

/** The tags are the source of truth; the two older flags follow them. */
export function setTag(h: Profile['health'], tag: string, on: boolean): Profile['health'] {
  const tags = new Set(h.eligibility ?? []);
  if (on) tags.add(tag); else tags.delete(tag);
  const eligibility = ELIGIBILITY_TAGS.filter((t) => tags.has(t));
  return { ...h, eligibility, pregnant: eligibility.includes('pregnant') || undefined, disability: eligibility.includes('disability') || undefined };
}

export const getProfile = () => request('/api/me', { method: 'GET' }, asProfile);

/** Version 0 means no profile is stored yet, so the server is asked to create one. A 409 means it changed elsewhere. */
export const saveProfile = (p: Profile) => request('/api/me', {
  method: 'PUT',
  body: JSON.stringify({
    language: p.language, consents: p.consents, prefs: p.prefs, version: p.version || null,
    health: p.consents.health ? p.health : null, location: p.consents.location ? p.location : null,
  }),
}, (raw) => Number((raw as { version: number }).version));

export const getCounties = () => request('/api/vocabulary', { method: 'GET' }, (raw) => ((raw as { counties?: string[] }).counties ?? []).map(String));

export const deleteAccount = () => request('/api/account', { method: 'DELETE' }, () => undefined);
