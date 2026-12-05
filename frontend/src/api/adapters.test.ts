import { describe, expect, it } from 'vitest';
import { adaptNeed, adaptPlan, adaptQuestion, adaptSite, adaptTurnResponse, adaptUnresolved } from './adapters';

describe('adapters', () => {
  it('site: unknown values fall back', () => {
    const s = adaptSite({ id: 'a', name: 'A', service_type: 'spaceship', cost: 'gold', fit: 'great', open_now: 'yes', lat: 1, lng: 2 });
    expect(s).toMatchObject({ service_type: 'other', cost: undefined, fit: undefined, open_now: undefined });
  });
  it('question: defaults and dropped options', () => {
    const q = adaptQuestion({ id: 'q', text: 'T', options: [{ label: 'x' }, { id: 'n' }] });
    expect(q).toMatchObject({ short_label: 'T', allow_free_text: true, skippable: true });
    expect(q.options).toEqual([{ id: 'x', label: 'x' }]);
    expect(adaptQuestion({ skippable: false }).skippable).toBe(false);
  });
  it('unresolved: drops empty, defaults the rest', () => {
    expect(adaptUnresolved({}, 0)).toBeUndefined();
    expect(adaptUnresolved({ text: 'x' }, 3)).toMatchObject({ id: 'u3', kind: 'verify', section: 'other' });
  });
  it('unknown sensitivity is treated as sensitive', () => {
    expect(adaptNeed({ label: 'x' }, 0)?.sensitive).toBe(true);
    expect(adaptNeed({ label: 'x', sensitive: false }, 0)?.sensitive).toBe(false);
  });
  it('plan: none_listed and travel defaults', () => {
    const p = adaptPlan({ prepare: { documents: ['ID'] }, travel: { mode: 'boat' } });
    expect(p.prepare.none_listed).toBe(false);
    expect(adaptPlan({}).prepare.none_listed).toBe(true);
    expect(p.travel.mode).toBe('walking');
    expect(p.questions_asked).toBe(0);
  });
  it('turn response: throws on unknown type, keeps only object inspect', () => {
    expect(() => adaptTurnResponse({ type: 'dance' })).toThrow();
    const r = adaptTurnResponse({ type: 'answer', answer: { text: 'x' }, inspect: 'nope', record: 'r' });
    expect(r.inspect).toBeUndefined();
  });
});
