import { describe, expect, it } from 'vitest';
import type { Item, Suggestion } from './api';
import { fitWithin } from './image';
import { ago, grouped, guessCategory, matchFoods, mergeSuggestions, problems, tickFood } from './items';

const item = (name: string, category = 'pasta'): Item => ({ name, category, quantity: '', notes: '', source: 'manual' });
const sug = (name: string, category = 'pasta'): Suggestion => ({ ...item(name, category), source: 'photo', confidence: 'high' });

describe('foods are the items', () => {
  const labelOf = (id: string) => ({ canned_beans: 'Canned beans', rice_grains: 'Rice and grains' }[id] ?? id);
  it('ticks each food once, under its own name, collecting details', () => {
    let l = tickFood([], 'canned_beans', 'Canned beans', 'Black beans', '24 cans');
    l = tickFood(l, 'canned_beans', 'Canned beans', 'pinto');
    l = tickFood(l, 'canned_beans', 'Canned beans', 'black beans');
    expect(l).toEqual([{ name: 'Canned beans', category: 'canned_beans', quantity: '24 cans', notes: 'Black beans, pinto', source: 'manual' }]);
    expect(tickFood([], 'canned_beans', 'Canned beans', 'canned beans')[0].notes).toBe('');
  });
  it('merges photo suggestions into foods, and other items by name', () => {
    const r = mergeSuggestions([item('Diapers', 'other')],
      [sug('Black beans', 'canned_beans'), sug('Kidney beans', 'canned_beans'), sug('Brown rice', 'rice_grains'), sug(' diapers ', 'other'), sug('')],
      labelOf);
    expect(r.items.map((i) => [i.name, i.notes])).toEqual([['Diapers', ''], ['Canned beans', 'Black beans, Kidney beans'], ['Rice and grains', 'Brown rice']]);
    expect(r.added).toBe(2);
    expect(r.items[1].source).toBe('photo');
  });
});

describe('grouped', () => {
  it('follows the category order and keeps original indexes', () => {
    const g = grouped([item('Rice', 'rice_grains'), item('Beans', 'canned_beans'), item('Penne')], ['canned_beans', 'rice_grains', 'pasta']);
    expect(g.map(([c]) => c)).toEqual(['canned_beans', 'rice_grains', 'pasta']);
    expect(g[1][1][0].index).toBe(0);
  });
});

describe('helpers', () => {
  it('flags unnamed items', () => expect(problems([item(' ')])).toHaveLength(1));
  it('shrinks the long edge only', () => {
    expect(fitWithin(4032, 3024)).toEqual({ w: 1568, h: 1176 });
    expect(fitWithin(800, 600)).toEqual({ w: 800, h: 600 });
  });
  it('says how long ago', () => {
    const now = Date.parse('2026-11-14T12:00:00Z');
    expect(ago('2026-11-14T11:30:00Z', now)).toBe('30 min ago');
    expect(ago('2026-11-13T10:00:00Z', now)).toBe('yesterday');
    expect(ago('', now)).toBe('never');
  });
});

describe('guessCategory', () => {
  const known = ['canned_beans', 'canned_fish_chicken', 'peanut_butter', 'nuts_seeds', 'canned_vegetables', 'canned_fruit', 'fresh_fruit',
    'fresh_vegetables', 'dried_fruit', 'canned_soup', 'cereal', 'oatmeal', 'rice_grains', 'pasta', 'dry_beans', 'bread', 'crackers', 'milk',
    'shelf_stable_milk', 'cheese_yogurt', 'eggs', 'fresh_meat', 'juice', 'snacks_sweets', 'sweet_drinks', 'other'];
  it.each([
    ['Canned green beans', 'canned_vegetables'], ['Black beans', 'canned_beans'], ['can of pinto beans', 'canned_beans'],
    ['Dry pinto beans', 'dry_beans'], ['Lentils', 'dry_beans'], ['Tuna', 'canned_fish_chicken'], ['Chicken noodle soup', 'canned_soup'],
    ['Canned peaches', 'canned_fruit'], ['Applesauce', 'canned_fruit'], ['Apples', 'fresh_fruit'], ['Potatoes', 'fresh_vegetables'],
    ['Peanut butter', 'peanut_butter'], ['Almond milk', 'shelf_stable_milk'], ['2% milk', 'milk'], ['Frozen chicken', 'fresh_meat'],
    ['Brown rice', 'rice_grains'], ['Spaghetti', 'pasta'], ['Whole wheat bread', 'bread'], ['Baby formula', 'other'],
    ['Diapers', 'other'], ['Eggs', 'eggs'], ['Orange juice', 'juice'], ['Mac and cheese', 'pasta'],
  ])('%s -> %s', (name, want) => expect(guessCategory(name, known)).toBe(want));
  it('gives up rather than guessing wildly', () => {
    expect(guessCategory('Misc donations', known)).toBe('');
    expect(guessCategory('ab', known)).toBe('');
  });
});

describe('matchFoods', () => {
  const foods = [{ id: 'canned_beans', label: 'Canned beans', hint: 'protein and fiber' }, { id: 'oatmeal', label: 'Oatmeal', hint: 'needs hot water' },
    { id: 'canned_vegetables', label: 'Canned vegetables', hint: 'keep for months' }, { id: 'milk', label: 'Milk', hint: 'protein and calcium' },
    { id: 'shelf_stable_milk', label: 'Shelf-stable or plant milk', hint: 'calcium' }];
  const ids = (q: string) => matchFoods(q, foods).map((f) => f.id);
  it('ranks what the name means, then the start of a name, then anywhere', () => {
    expect(ids('pinto beans')[0]).toBe('canned_beans');
    expect(ids('oat')).toEqual(['oatmeal']);
    expect(ids('canned')).toEqual(['canned_beans', 'canned_vegetables']);
    expect(ids('milk')).toEqual(['milk', 'shelf_stable_milk']);
    expect(ids('calcium')).toEqual(['milk', 'shelf_stable_milk']);
    expect(ids('diapers')).toEqual([]);
    expect(ids('  ')).toEqual([]);
  });
});
