import { request } from './client';

/** What someone ate (backend core/meals): a food in their words, linked to a USDA (FNDDS) food and food category. */
export const MEALS = ['breakfast', 'lunch', 'dinner', 'snack', 'other'] as const;
export type Meal = (typeof MEALS)[number];

export interface MealItem {
  meal: Meal;
  food: string;
  code: string | null;
  matched?: string | null;
  category?: string | null;
  group: string;
  servings: number;
  grams_per_serving: number;
  grams: number;
  /** The amount wasn't said (or a photo didn't show it): one usual serving. */
  approx: boolean;
  /** Close matches to choose from, when the words fit several foods. */
  options?: { code: string; label: string }[];
  nutrients: Partial<Record<'calorie' | 'protein' | 'carb' | 'sugar' | 'fiber' | 'saturated_fat' | 'sodium', number>>;
  photo_label?: string;
}

export interface MealEntry { entry_id: string; date: string; created_at: string; source: 'text' | 'photo'; items: MealItem[] }

type Raw = Record<string, any>;   // eslint-disable-line @typescript-eslint/no-explicit-any
const items = (raw: unknown) => (((raw as Raw)?.items ?? []) as MealItem[]);

const post = (body: unknown) => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

/** Reads a few sentences into foods; saves nothing. */
export const parseMeal = (text: string, meal: Meal) => request('/api/meals/parse', post({ text, meal }), items);

/** Suggests the foods a photo shows (the photo is read and dropped); saves nothing. */
export const parsePhoto = (image: string, meal: Meal) => request('/api/meals/photo', post({ image, meal }), items);

export const saveMeal = (date: string, list: MealItem[], source: 'text' | 'photo') =>
  request('/api/meals', post({ date, items: list, source }), (raw) => (raw as Raw).entry as MealEntry);

export const listMeals = (days = 30) => request(`/api/meals?days=${days}`, { method: 'GET' }, (raw) => ((raw as Raw)?.entries ?? []) as MealEntry[]);

export const deleteMeal = (id: string) => request(`/api/meals/${encodeURIComponent(id)}`, { method: 'DELETE' }, () => undefined);

/** A phone photo made small before it is sent: 768 px on the long side (~100 KB) is enough for the photo reader to see
 * the foods and read labels, and keeps the upload quick on a slow connection. */
export async function shrinkPhoto(file: File, side = 768): Promise<string> {
  const url = URL.createObjectURL(file);
  try {
    const img = await new Promise<HTMLImageElement>((ok, fail) => {
      const i = new Image();
      i.onload = () => ok(i);
      i.onerror = () => fail(new Error('image'));
      i.src = url;
    });
    const s = Math.min(1, side / Math.max(img.naturalWidth, img.naturalHeight));
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(img.naturalWidth * s);
    canvas.height = Math.round(img.naturalHeight * s);
    canvas.getContext('2d')?.drawImage(img, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL('image/jpeg', 0.8);
  } finally {
    URL.revokeObjectURL(url);
  }
}

/** Day totals of the nutrients the history shows (estimates). */
export function totals(list: MealItem[]): { calorie: number; sodium: number; sugar: number } {
  const sum = (k: 'calorie' | 'sodium' | 'sugar') => Math.round(list.reduce((a, i) => a + (i.nutrients?.[k] ?? 0), 0));
  return { calorie: sum('calorie'), sodium: sum('sodium'), sugar: sum('sugar') };
}

/** The local calendar day before `now`, YYYY-MM-DD. */
export const yesterday = (now = new Date()) => new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1).toLocaleDateString('en-CA');
