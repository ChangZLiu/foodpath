import { DOCUMENT_TAGS, ELIGIBILITY_TAGS, getProfile, TRAVEL_MODES, TravelMode } from '../api/account';
import { hasAccount } from '../api/auth';
import { API_MODE, request } from '../api/client';
import { DAY_KEYS } from './hours';

/** The map's filters set from a search that ended without a plan: the day asked for (YYYY-MM-DD), the documents the
 * person has (["nothing"] for none), who they are, and how they get there. Missing = not known (no filter). */
export interface MapPreset { day?: string; documents?: string[]; eligibility?: string[]; mode?: TravelMode }

type Answers = { documents?: string[] | null; eligibility?: string[] | null; day?: string | null; modes?: string[] | null };

/** The next date that is `day` (mon..sun), today included. */
export function nextDate(day: string, now = new Date()): string | undefined {
  const i = DAY_KEYS.indexOf(day as (typeof DAY_KEYS)[number]);
  if (i < 0) return undefined;
  return new Date(now.getFullYear(), now.getMonth(), now.getDate() + ((i - now.getDay() + 7) % 7)).toLocaleDateString('en-CA');
}

/** The conversation's answers (backend GET /api/sessions/{id}/search), else what the account has saved. */
export async function searchPreset(record?: string, now = new Date()): Promise<MapPreset> {
  const live = API_MODE === 'live';
  const said: Answers = live && record
    ? await request(`/api/sessions/${encodeURIComponent(record)}/search`, { method: 'GET' }, (r) => r as Answers).catch(() => ({}))
    : {};
  const profile = live && hasAccount() ? await getProfile().catch(() => undefined) : undefined;
  const ok = !!profile?.consents.storage;
  const health = ok && profile?.consents.health ? profile.health : undefined;
  const docs = said.documents ?? health?.documents;
  const elig = said.eligibility ?? health?.eligibility;
  const modes = said.modes ?? (ok ? profile?.prefs.travel_modes : undefined);
  const mode = modes?.find((m): m is TravelMode => (TRAVEL_MODES as readonly string[]).includes(m));
  const day = said.day ? nextDate(said.day, now) : undefined;
  return {
    ...(day ? { day } : {}),
    ...(docs ? { documents: docs.length ? docs.filter((d) => (DOCUMENT_TAGS as readonly string[]).includes(d)) : ['nothing'] } : {}),
    ...(elig?.length ? { eligibility: elig.filter((e) => (ELIGIBILITY_TAGS as readonly string[]).includes(e)) } : {}),
    ...(mode ? { mode } : {}),
  };
}
