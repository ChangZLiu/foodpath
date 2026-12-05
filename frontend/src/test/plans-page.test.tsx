import { describe, expect, it } from 'vitest';
import { asPastPlan } from '../api/plans';
import { dayLabel } from '../pages/PlansPage';

// a plan kept by the backend (GET /api/plans): made Wednesday afternoon for Thursday
const kept = {
  plan_id: '01JC', created_at: '2026-11-11T20:00:00+00:00', made_local: '2026-11-11T15:00:00-05:00', target_date: '2026-11-12', source: 'auto',
  plan: { items: [{ need_id: 'n', category: 'Food Assistance', program: { schedule: { day: 'thu' }, eligibility: [] },
    site: { site_id: 'lf', name: 'Little Flower', categories: ['Food Assistance'], windows: [['thu', 600, 720]], intake_methods: ['walk_in'],
      document_requirements: ['photo_id'], eligibility: [], address: '54191 N Ironwood Dr' } }] },
};

describe('kept plans', () => {
  it('reads a kept plan with its day, when it was made, and that day’s hours', () => {
    const p = asPastPlan(kept)!;
    expect(p).toMatchObject({ id: '01JC', target_date: '2026-11-12', source: 'auto', created_at: kept.created_at });
    expect(p.plan.go.site?.name).toBe('Little Flower');
    expect(p.plan.go.window).toBe('10:00 AM – 12:00 PM');
    expect(p.plan.prepare.documents).toEqual(['Photo ID']);
    expect(asPastPlan({ plan_id: 'x' })).toBeUndefined();
  });

  it('labels the day as that calendar day', () => {
    expect(dayLabel('2026-11-12', 'en-US')).toBe('Thu, Nov 12');
  });
});
