import type { TFunction } from 'i18next';
import { describe, expect, it } from 'vitest';
import i18n from '../i18n';
import { readConversation } from '../mocks/engine';
import { buildPlan } from '../mocks/planBuilder';
import type { Turn } from '../api/types';
import { cardContent, cardText } from './card';

const t = i18n.t.bind(i18n) as TFunction;
const history: Turn[] = [{ role: 'user', kind: 'message', text: 'I need food today' }, { role: 'assistant', question_id: 'can_cook' },
  { role: 'user', kind: 'option', question_id: 'can_cook', option_id: 'no', text: 'No' }, { role: 'assistant', question_id: 'health' }];
const { plan } = buildPlan(readConversation(history, { role: 'user', kind: 'option', question_id: 'health', option_id: 'diabetes', text: 'Diabetes' }),
  { plans: 0 }, { lat: 39.7684, lng: -86.1581 }, '2026-10-15T10:30');

describe('action card', () => {
  it('leaves health out by default', () => {
    const text = cardText(cardContent(plan, false, t), 'Oct 15, 2026', t);
    expect(text).not.toMatch(/Diabetes|sugar|Desserts|Allergen/i);
    expect(text).toContain('A free hot meal');
    expect(text).toContain("Can't cook today");
    expect(text).toContain('Today’s hours aren’t confirmed.');
    expect(text).toContain('Not medical or nutrition advice.');
  });
  it('includes it when asked', () => {
    const text = cardText(cardContent(plan, true, t), 'Oct 15, 2026', t);
    expect(text).toContain('Low-sugar hot meal');
    expect(text).toContain('Diabetes');
  });
  it('drops free-text notes when hiding health', () => {
    const noted = { ...plan, unresolved: [...plan.unresolved, { id: 'f', section: 'other' as const, kind: 'verify' as const, text: 'You said: “my insulin”', consequence: '' }] };
    expect(cardText(cardContent(noted, false, t), 'd', t)).not.toContain('insulin');
  });
});
