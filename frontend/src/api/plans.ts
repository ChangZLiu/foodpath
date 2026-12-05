import { request } from './client';
import { adaptLivePlan } from './live';
import type { Plan } from './types';

/** One plan the backend kept: every plan made for the person (with the history consent), and the ones they saved. */
export interface PastPlan {
  id: string;
  /** When it was made (UTC, ISO). */
  created_at: string;
  /** The day it is for, YYYY-MM-DD. */
  target_date: string;
  source: 'auto' | 'saved';
  title?: string;
  plan: Plan;
}

type Raw = Record<string, any>;   // eslint-disable-line @typescript-eslint/no-explicit-any

/** The backend's plan, read as the app reads a new one, at the moment it was made (so its hours are for its day). */
export function asPastPlan(r: Raw): PastPlan | undefined {
  if (!r?.plan_id || !r.plan) return undefined;
  const made = typeof r.made_local === 'string' && r.made_local ? r.made_local : String(r.created_at ?? '');
  const plan = adaptLivePlan(r.plan, { history: [], client_time: made, turn: { role: 'user', kind: 'message', text: '' } }, String(r.plan_id));
  const target = typeof r.target_date === 'string' && r.target_date ? r.target_date : made.slice(0, 10);
  return { id: String(r.plan_id), created_at: String(r.created_at ?? ''), target_date: target, source: r.source === 'auto' ? 'auto' : 'saved',
    ...(r.title ? { title: String(r.title) } : {}), plan };
}

/** Newest first. With the health parts (the pick lists): only the owner can read this. */
export const getPlans = () => request('/api/plans?include_health=true&limit=100', { method: 'GET' },
  (raw) => ((raw as Raw)?.plans ?? []).flatMap((r: Raw) => { const p = asPastPlan(r); return p ? [p] : []; }) as PastPlan[]);

/** Keeps this conversation's latest plan in My plans. `already`: it was kept before (plan history, or saved earlier). */
export const savePlan = (sessionId: string) => request('/api/plans', { method: 'POST', body: JSON.stringify({ session_id: sessionId }),
  headers: { 'Content-Type': 'application/json' } }, (raw) => ({ id: String((raw as Raw)?.plan_id ?? ''), already: (raw as Raw)?.already === true }));

export const deletePlan = (id: string) => request(`/api/plans/${encodeURIComponent(id)}`, { method: 'DELETE' }, () => undefined);
