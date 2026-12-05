import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import '../i18n';
import type { MealItem } from '../api/meals';

const consents = { asked: true, storage: true, history: false, health: false, location: false, meals: true };
const item = (food: string, meal: MealItem['meal'], over: Partial<MealItem> = {}): MealItem => ({
  meal, food, code: '1', matched: food, category: 'Eggs and omelets', group: 'protein', servings: 1, grams_per_serving: 50, grams: 50,
  approx: false, nutrients: { calorie: 70, sodium: 60, sugar: 0 }, ...over,
});
const api = vi.hoisted(() => ({ parseMeal: vi.fn(), parsePhoto: vi.fn(), saveMeal: vi.fn(), listMeals: vi.fn(), deleteMeal: vi.fn(), getProfile: vi.fn() }));
vi.mock('../api/meals', async (orig) => ({ ...(await orig<typeof import('../api/meals')>()), parseMeal: api.parseMeal, parsePhoto: api.parsePhoto,
  saveMeal: api.saveMeal, listMeals: api.listMeals, deleteMeal: api.deleteMeal }));
vi.mock('../api/account', async (orig) => ({ ...(await orig<typeof import('../api/account')>()), getProfile: api.getProfile }));

const { MealHistory } = await import('../components/MealHistory');
const { yesterday, totals } = await import('../api/meals');

function show() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><MealHistory /></QueryClientProvider>);
}

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
  api.getProfile.mockResolvedValue({ consents });
  api.listMeals.mockResolvedValue([]);
});

describe('meal history', () => {
  it('reads what was eaten, lets the person fix it, and keeps only what they confirm', async () => {
    api.parseMeal.mockResolvedValue([item('eggs', 'breakfast', { servings: 2 }), item('toast', 'breakfast', { approx: true }), item('soda', 'lunch')]);
    api.saveMeal.mockResolvedValue({});
    show();
    const box = await screen.findByRole('textbox', { name: 'What you ate' });
    fireEvent.change(box, { target: { value: 'two eggs and toast for breakfast, a soda at lunch' } });
    fireEvent.click(screen.getByRole('button', { name: 'Read it' }));
    expect(await screen.findByText('Is this right?')).toBeInTheDocument();
    expect(api.parseMeal).toHaveBeenCalledWith('two eggs and toast for breakfast, a soda at lunch', 'other');
    expect(screen.getByText(/about one serving/)).toBeInTheDocument();                          // toast: amount not said
    fireEvent.click(screen.getByRole('button', { name: 'Take out soda' }));
    fireEvent.change(screen.getAllByRole('combobox', { name: 'Servings' })[0], { target: { value: '3' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.saveMeal).toHaveBeenCalledOnce());
    const [day, saved, source] = api.saveMeal.mock.calls[0];
    expect(day).toBe(yesterday());
    expect(saved.map((i: MealItem) => [i.food, i.servings])).toEqual([['eggs', 3], ['toast', 1]]);
    expect(source).toBe('text');
    expect(await screen.findByText('Saved.')).toBeInTheDocument();
  });

  it('lets the person add foods a photo missed before saving', async () => {
    // the photo step needs a canvas (jsdom has none), so the list starts from typed text; adding works the same way
    api.parseMeal.mockResolvedValue([item('apples', 'dinner', { servings: 2 })]);
    api.saveMeal.mockResolvedValue({});
    show();
    await screen.findByRole('textbox', { name: 'What you ate' });
    fireEvent.change(screen.getByRole('textbox', { name: 'What you ate' }), { target: { value: 'mac and cheese' } });
    api.parseMeal.mockResolvedValueOnce([item('macaroni and cheese', 'dinner', { approx: true })]);
    fireEvent.click(screen.getByRole('button', { name: 'Read it' }));
    expect(await screen.findByText('Is this right?')).toBeInTheDocument();
    fireEvent.change(screen.getByRole('textbox', { name: 'Add another food' }), { target: { value: '2 apples' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    expect(await screen.findByText('Apples')).toBeInTheDocument();
    expect(api.parseMeal).toHaveBeenLastCalledWith('2 apples', 'other');
    expect(screen.getByText('Macaroni and cheese')).toBeInTheDocument();          // the first foods stay
    api.parseMeal.mockResolvedValueOnce([]);
    fireEvent.change(screen.getByRole('textbox', { name: 'Add another food' }), { target: { value: 'hmm' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    expect(await screen.findByRole('alert')).toHaveTextContent("I couldn't find a food in that.");
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.saveMeal).toHaveBeenCalledOnce());
    expect(api.saveMeal.mock.calls[0][1].map((i: MealItem) => i.food)).toEqual(['macaroni and cheese', 'apples']);
  });

  it('shows past days with their meals and rough totals', async () => {
    api.listMeals.mockResolvedValue([{ entry_id: 'e1', date: '2026-11-13', created_at: '', source: 'text',
      items: [item('eggs', 'breakfast', { servings: 2 }), item('soda', 'lunch', { nutrients: { calorie: 140, sodium: 45, sugar: 37 } })] }]);
    show();
    expect(await screen.findByText('Friday, Nov 13')).toBeInTheDocument();
    expect(screen.getByText('About 210 kcal · sodium 105 mg · sugar 37 g')).toBeInTheDocument();
    expect(screen.getByText('Eggs ×2')).toBeInTheDocument();
  });

  it('asks to turn meal history on first', async () => {
    api.getProfile.mockResolvedValue({ consents: { ...consents, meals: false } });
    show();
    expect(await screen.findByRole('button', { name: 'Turn on meal history' })).toBeInTheDocument();
    expect(screen.queryByRole('textbox')).toBeNull();
    expect(api.listMeals).not.toHaveBeenCalled();
  });

  it('adds up a day', () => {
    expect(totals([item('a', 'lunch'), item('b', 'lunch')])).toEqual({ calorie: 140, sodium: 120, sugar: 0 });
  });
});
