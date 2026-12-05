import type { StartPoint } from './start';
export type Locale = 'en' | 'es';
export type When = 'now' | 'today' | 'week';
export type SiteTypeFilter = 'meals' | 'groceries' | 'all';
export interface LatLng { lat: number; lng: number }

export type TurnKind = 'message' | 'option' | 'skip' | 'correction' | 'feedback';
export type FeedbackReason = 'closed' | 'unreachable' | 'other';

export interface Turn {
  role: 'user' | 'assistant';
  kind?: TurnKind;
  text?: string;
  question_id?: string;
  option_id?: string;
  feedback?: { site_id: string; reason: FeedbackReason; note?: string };
  /** Editing an earlier message: keep this many user turns, drop the rest of the conversation, then send this one. */
  rewind_to?: number;
  /** Correcting an earlier message in place (live backend): replaces user message number edit_index (1-based). */
  edit_index?: number;
  /** What the engine reads when it differs from what is shown: tapped chips go as the server's own (English) labels. */
  engine_text?: string;
  /** The day picked in the calendar (YYYY-MM-DD): the server places the search on that date; a past date is refused. */
  visit_date?: string;
}

/** An answer to tap. `group`: chips shown under one heading ("documents", "situation"); `sent`: the server's label. */
export interface Option { id: string; label: string; group?: string; sent?: string }

export interface Source { name: string; url?: string; updated_at?: string }

export interface Question {
  id: string; text: string; short_label: string;
  why?: string;
  options: Option[];
  allow_free_text: boolean; skippable: boolean;
  /** Search fields the question asks about (live backend), e.g. ["location"]. */
  fields?: string[];
  /** Fields this question asks again because the answer to the earlier question could not be read. */
  unread?: string[];
  /** Several options can be picked together ("Walking" and "Bus or train"), then sent as one answer. */
  multi?: boolean;
}

export interface Answer {
  text: string; sources: Source[]; follow_ups?: string[];
  /** The search question still waiting after a nutrition answer ("Back to finding help: …"); shown, not sent. */
  resume?: string;
  /** Nutrition answers: the conditions the food was checked against, and the ones it can be checked against instead. */
  conditions?: { id: string; label: string }[];
  condition_options?: { id: string; label: string }[];
  /** "What should I eat?": recommended / not recommended lists rather than one food's verdict. */
  lists?: boolean;
  /** The standing "general information, not medical advice" line: behind a "?" next to the answer. */
  note?: string;
}

export interface Unresolved {
  id: string;
  section: 'eat' | 'go' | 'prepare' | 'travel' | 'other';
  kind: 'ask' | 'verify';
  text: string;
  consequence: string;
  source?: Source;
  phone?: string;
  question_id?: string;
}

export interface SiteDetails {
  organization: string;
  /** "Mon 9:00 AM – 11:00 AM", "2nd and 4th Tue 10:00 AM – 12:00 PM", "Nov 20 10:00 AM – 12:00 PM", or the provider's words. */
  schedule: string[];
  hoursNote?: string;
  /** Who it serves, what to bring, how to get in, limits: [] when none are listed. */
  requirements: string[];
  /** YYYY-MM-DD the record was checked (researched) or last updated (211). */
  verified?: string;
  verifiedBy?: 'research' | 'directory';
}

export interface Site {
  id: string; name: string; address?: string; phone?: string;
  /** The live directory may have no coordinates yet; such sites are listed but not drawn on the map. */
  lat?: number; lng?: number; distance_m?: number;
  service_type: 'hot_meal' | 'pantry' | 'mobile' | 'grocery_program' | 'other';
  hours_today?: string; open_now?: boolean;
  /** With the map's search range: the trip's minutes by the chosen ways (the list's order when sorting by time). */
  travel_min?: number;
  /** What every place card shows (live directory): who runs it, when it actually serves, who can get food and what
   * they need, and when the information was last checked. */
  details?: SiteDetails;
  cost?: 'free' | 'low_cost' | 'fee';
  summary?: string;
  fit?: 'in_plan' | 'unsure' | 'poor_fit'; fit_reason?: string;
  city?: string; county?: string; zipcode?: string;
  /** Live backend: how long it takes to get there from the starting point, e.g. "25 min by bus · 1 transfer". */
  travel_text?: string; by_transit?: boolean;
  /** How the travel time is worked out: the fastest way the person said they can use. */
  travel_by?: TravelBy;
  /** What the place hands out, as it publishes it (researched records only; absent = not published, not "nothing"). */
  foods?: string[]; food_format?: string;
  /** 'donations': the place publishes no list of what it hands out, so `foods` is what it asks donors for. */
  foods_source?: 'donations';
  website?: string;
  /** How the place takes people in (walk_in, call, appointment, online...): tags the person can pick places by. */
  intake?: string[];
}

export type TravelBy = 'walking' | 'transit' | 'bicycling' | 'driving';

export interface Need { id: string; label: string; status: 'stated' | 'assumed' | 'skipped'; sensitive: boolean }

/** One place that fits the main need, with what it asks for, so the person can pick (live backend). */
export interface Choice {
  site: Site; documents: string[]; appointment?: string;
  /** Who the place is for ("Seniors, Veterans"); undefined = open to everyone. */
  eligibility?: string;
  checks: Unresolved[];
}

/** 'allergy': its standard recipe shows one of the person's saved allergies (listed first). */
export type PickGroup = 'allergy' | 'take' | 'pick' | 'go_easy' | 'skip' | 'unchecked';
/** Which of the foods the place lists to take, checked against the person's conditions with the NGQA rules. */
export interface PickList {
  items: { food: string; matched?: string; group: PickGroup; reason: string }[];
  conditions: string[];
  note?: string;
}

export interface Plan {
  id: string;
  needs: Need[];
  /** service: the need isn't food (the backend also covers housing, utilities...), so step 3 says "Get help". */
  eat: { title: string; reason?: string; avoid?: string; service?: boolean; picks?: PickList };
  go: { site?: Site; window?: string; why?: string };
  /** The backend picks one site per need; the first is `go`, any others are listed here. */
  also?: { category: string; site: Site; window?: string; note?: string }[];
  prepare: { documents: string[]; appointment?: string; eligibility?: string; none_listed: boolean };
  travel: { summary?: string; mode: TravelBy; leave_by?: string; arrive_by?: string;
            weather_note?: string; sources?: Source[] };
  unresolved: Unresolved[];
  changes?: string[];
  alternatives: Site[];
  questions_asked: number;
  area?: string;
  /** Where the person said they are (the location the search used), as text for a directions link's starting point. */
  origin?: string;
  /** Places that fit the main need, the backend's pick first; choosePlace() makes another one the plan's place. */
  choices?: Choice[];
  /** The day the person plans to go when it isn't today (a client time, e.g. tomorrow 10:00): the map and the other
   * places show that day's hours. */
  visit?: string;
}

export interface TurnMeta {
  request_id: string; assistant_impl: string; latency_ms: number;
  prompt_version?: string; rules_version?: string; site_data_version?: string;
}

export interface InspectRecord {
  needs?: { id: string; label: string; status: string; how?: string }[];
  evidence?: { fact: string; source?: Source }[];
  unresolved?: { id: string; kind: string; text: string; consequence?: string }[];
  plan_id?: string;
  last_changes?: string[];
  [k: string]: unknown;
}

export type TurnBody =
  | { type: 'question'; message?: string; question: Question }
  | { type: 'answer'; answer: Answer }
  | { type: 'plan'; message?: string; plan: Plan }
  /** The search ran and nothing fit. Not a failure, so there is nothing to retry: `reason` says why. */
  | ({ type: 'no_plan' } & NoPlanBody);

/** Why one need found nothing (live backend): the filters one at a time with how many places were left after each
 * (`count` reaching `limit` means "that many or more"), and what one change would find. */
export interface NoMatchWhy {
  category: string;
  steps: { label: string; count: number }[];
  relax: { field: string; label: string; count: number }[];
  limit: number;
}

/** `farther`: a place exists farther than the person agreed to go; replying yes searches out to there. */
export interface NoPlanBody { reason: string; details: string[]; why?: NoMatchWhy[]; farther?: string }

export type TurnResponse = { record: string; meta: TurnMeta; inspect?: InspectRecord } & TurnBody;

export interface TurnRequest {
  history: Turn[]; turn: Turn; record?: string;
  location: LatLng; locale: Locale; client_time: string; inspect?: boolean;
  /** Live backend: the person's starting point (POST /api/location). */
  start?: StartPoint;
}
