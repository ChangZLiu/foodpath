import { describe, expect, it } from 'vitest';
import type { Turn } from '../api/types';
import { isKnowledge, nextQuestion, readConversation } from './engine';

const user = (text: string): Turn => ({ role: 'user', kind: 'message', text });

describe('knowledge detection', () => {
  it('separates questions from food requests', () => {
    expect(isKnowledge('What does low sodium mean?')).toBe(true);
    expect(isKnowledge('Can you explain carbs')).toBe(true);
    expect(isKnowledge('Where can I eat tonight?')).toBe(false);
    expect(isKnowledge('I need food today')).toBe(false);
    expect(isKnowledge('What is the closest pantry?')).toBe(false);
  });
  it('never infers needs from a knowledge question', () => {
    const c = readConversation([], user('What does diabetes mean?'));
    expect(c.knowledge).toBeTruthy();
    expect(c.facts.health).toEqual([]);
  });
});

describe('flows', () => {
  it('lunch asks can_cook then health', () => {
    expect(nextQuestion(readConversation([], user('I need food today')))?.id).toBe('can_cook');
    const c = readConversation([user('I need food'), { role: 'assistant', question_id: 'can_cook' }],
      { role: 'user', kind: 'option', question_id: 'can_cook', option_id: 'no', text: 'No' });
    expect(nextQuestion(c)?.id).toBe('health');
  });
  it('dinner asks only photo_id', () => {
    expect(nextQuestion(readConversation([], user('Where can I eat tonight?')))?.id).toBe('photo_id');
  });
  it('never asks a question twice', () => {
    const c = readConversation([user('I need food'), { role: 'assistant', question_id: 'can_cook' }], user('hmm, not sure'));
    expect(nextQuestion(c)?.id).toBe('health');
  });
  it('a typed answer goes to the open question', () => {
    const c = readConversation([user('I need food'), { role: 'assistant', question_id: 'can_cook' }], user('no'));
    expect(c.facts.canCook).toBe(false);
  });
  it('a health correction replaces the list', () => {
    const history: Turn[] = [user('I need food'), { role: 'assistant', question_id: 'health' },
      { role: 'user', kind: 'option', question_id: 'health', option_id: 'diabetes', text: 'Diabetes' }, { role: 'assistant' }];
    const c = readConversation(history, { role: 'user', kind: 'correction', question_id: 'health', option_id: 'high_bp', text: 'High blood pressure' });
    expect(c.facts.health).toEqual(['high_bp']);
  });
});
