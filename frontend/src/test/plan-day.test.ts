import { describe, expect, it } from 'vitest';
import { adaptLivePlan, liveAdaptSites, liveSitesPath, visitTime } from '../api/live';
import type { TurnRequest } from '../api/types';

// Wednesday 11 November 2026, 15:00; the person asked for tomorrow (the backend's schedule.day "thu")
const WEDNESDAY = '2026-11-11T15:00:00-05:00';
const site = (id: string, windows: unknown[]) => ({ site_id: id, name: id, categories: ['Food Assistance'], windows,
  intake_methods: ['walk_in'], document_requirements: [], eligibility: [] });
const program = { service_categories: ['Food Assistance'], schedule: { day: 'thu' }, eligibility: [] };
const req: Pick<TurnRequest, 'turn' | 'client_time' | 'history'> = { history: [], client_time: WEDNESDAY, turn: { role: 'user', kind: 'message', text: 'food tomorrow' } };

describe('a plan for another day', () => {
  it('works out the visit: the next such day at 10:00, nothing for today', () => {
    expect(visitTime(WEDNESDAY, 'thu')).toMatch(/^2026-11-12T10:00/);
    expect(visitTime(WEDNESDAY, 'mon', '09:30')).toMatch(/^2026-11-16T09:30/);
    expect(visitTime(WEDNESDAY, 'wed')).toBeUndefined();
    expect(visitTime(WEDNESDAY, undefined)).toBeUndefined();
  });

  it('shows the plan place and the other places with that day’s hours, and no "not open today" warning', () => {
    const raw = { items: [{ need_id: 'n', category: 'Food Assistance', program,
      site: site('Little Flower', [['thu', 600, 720]]),
      options: [{ site: site('Other', [['thu', 780, 900]]) }, { site: site('Mondays', [['mon', 600, 720]]) }] }] };
    const plan = adaptLivePlan(raw, req, 'p');
    expect(plan.visit).toMatch(/^2026-11-12T10:00/);
    expect(plan.go.window).toBe('10:00 AM – 12:00 PM');
    expect(plan.unresolved.map((u) => u.id)).not.toContain('not_today_Little Flower');
    const [, other, mondays] = plan.choices!;
    expect(other.site.hours_today).toBe('1:00 PM – 3:00 PM');
    expect(other.site.open_now).toBeUndefined();
    expect(mondays.site.hours_today).toBe('Closed Thursday · Mon');
    expect(mondays.checks[0].text).toBe("Mondays isn't listed as open on Thursday.");
  });

  it('a plan for today is unchanged', () => {
    const raw = { items: [{ need_id: 'n', category: 'Food Assistance', program: { ...program, schedule: { day: 'wed' } }, site: site('A', [['wed', 600, 1200]]) }] };
    const plan = adaptLivePlan(raw, req, 'p');
    expect(plan.visit).toBeUndefined();
    expect(plan.go.site?.open_now).toBe(true);
  });

  it('the map asks for the plan’s day and shows that day’s hours', () => {
    const visit = visitTime(WEDNESDAY, 'thu')!;
    expect(new URLSearchParams(liveSitesPath('today', 'meals', 'ST. JOSEPH', visit).split('?')[1]).get('day')).toBe('thu');
    const [s] = liveAdaptSites({ sites: [site('A', [['thu', 600, 720]])] }, visit);
    expect(s).toMatchObject({ hours_today: '10:00 AM – 12:00 PM', open_now: undefined });
  });
});

describe('the plan title', () => {
  const t = (k: string, o?: Record<string, string>) => (o?.day ? `${k}:${o.day}` : k);
  const now = new Date(2026, 10, 11, 15, 0);   // Wednesday
  it('names the day the plan is for', async () => {
    const { planTitle } = await import('../pages/PlanPage');
    expect(planTitle(t, {}, now)).toBe('plan.title');
    expect(planTitle(t, { visit: '2026-11-12T10:00:00-05:00' }, now)).toBe('plan.titleTomorrow');
    expect(planTitle(t, { visit: '2026-11-13T10:00:00-05:00' }, now)).toBe('plan.titleOn:Friday');
  });
});
