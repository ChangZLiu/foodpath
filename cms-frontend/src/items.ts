/** Pure list helpers (tested in items.test.ts). */
import type { Item, Suggestion } from './api';

export const key = (i: Pick<Item, 'name' | 'category'>) => (i.category === 'other' ? `${i.name.trim().toLowerCase()}|other` : i.category);

/** "Black beans" + "pinto" -> "Black beans, pinto": what staff said about a food, without repeats. */
export function withDetail(notes: string, detail: string): string {
  const d = detail.trim();
  if (!d || notes.toLowerCase().includes(d.toLowerCase())) return notes;
  return (notes ? `${notes}, ${d}` : d).slice(0, 200);
}

/** FoodPath's foods are the items: ticking one adds it once under its own name; ticking it again only adds detail. */
export function tickFood(items: Item[], food: string, label: string, detail = '', quantity = '', source: Item['source'] = 'manual'): Item[] {
  const at = items.findIndex((i) => i.category === food);
  if (at >= 0) {
    return items.map((i, n) => (n === at ? { ...i, notes: withDetail(i.notes, detail), quantity: i.quantity || quantity } : i));
  }
  const d = detail.trim().toLowerCase() === label.toLowerCase() ? '' : detail;
  return [...items, { name: label, category: food, quantity, notes: withDetail('', d), source }];
}

/** Accepted photo suggestions tick their foods (what the photo showed goes into details); "other" items are added by
 * name. A food already ticked, or an "other" item already listed, counts as skipped. */
export function mergeSuggestions(items: Item[], accepted: Suggestion[], labelOf: (id: string) => string): { items: Item[]; added: number; skipped: number } {
  let out = [...items];
  let added = 0;
  for (const s of accepted) {
    if (!s.name.trim()) continue;
    if (s.category === 'other') {
      if (out.some((i) => key(i) === key(s))) continue;
      out.push({ name: s.name.trim(), category: 'other', quantity: s.quantity, notes: s.notes, source: 'photo' });
      added++;
      continue;
    }
    const had = out.some((i) => i.category === s.category);
    out = tickFood(out, s.category, labelOf(s.category), withDetail(s.name, s.notes), s.quantity, 'photo');
    if (!had) added++;
  }
  return { items: out, added, skipped: accepted.length - added };
}

/** Groups by category in the categories' order, so the list reads like the pantry's shelves. */
export function grouped(items: Item[], order: string[]): [string, { item: Item; index: number }[]][] {
  const by = new Map<string, { item: Item; index: number }[]>();
  items.forEach((item, index) => {
    const g = by.get(item.category) ?? [];
    g.push({ item, index });
    by.set(item.category, g);
  });
  return [...by.entries()].sort((a, b) => order.indexOf(a[0]) - order.indexOf(b[0]));
}

export function problems(items: Item[]): string[] {
  const out: string[] = [];
  if (items.some((i) => !i.name.trim())) out.push('Every item needs a name.');
  if (items.length > 300) out.push('A list can have at most 300 items.');
  return out;
}

export function ago(iso: string, now = Date.now()): string {
  if (!iso) return 'never';
  const min = Math.round((now - Date.parse(iso)) / 60000);
  if (min < 1) return 'just now';
  if (min < 60) return `${min} min ago`;
  const h = Math.round(min / 60);
  if (h < 24) return `${h} h ago`;
  const d = Math.round(h / 24);
  return d === 1 ? 'yesterday' : `${d} days ago`;
}

/** Which FoodPath food a typed name is ("canned green beans" -> canned_vegetables), so something typed under
 * "Other items" lands on its food instead. Order matters: the first rule that matches wins. "" = no idea. */
const RULES: [RegExp, string][] = [
  [/\b(formula|diapers?|wipes?|soap|shampoo|toothpaste|tissue|toilet paper|detergent|pads|tampons?)\b/, 'other'],
  [/\b(peanut butter|pb)\b/, 'peanut_butter'],
  [/\b(shelf[- ]stable|uht|almond|soy|oat|plant|powdered|evaporated|condensed)\b.*\bmilk\b|\bmilk\b.*\b(shelf[- ]stable|uht|powder)\b/, 'shelf_stable_milk'],
  [/\b(dry|dried)\b.*\b(beans?|lentils?|peas)\b|\blentils?\b|\bsplit peas\b/, 'dry_beans'],
  [/\b(raisins?|prunes?|dried (fruit|apricots?|cranberr\w*|mango))\b/, 'dried_fruit'],
  [/\b(soup|chili|stew|ramen cup)\b/, 'canned_soup'],
  [/\b(tuna|salmon|sardines?|spam|vienna sausages?)\b|\bcanned (chicken|meat|ham)\b/, 'canned_fish_chicken'],
  [/\b(canned|can of|cans?|tinned)\b.*\b(peach\w*|pears?|pineapple|fruit|mandarin\w*|cherr\w*)\b|\b(fruit cocktail|applesauce|apple sauce|fruit cups?)\b/, 'canned_fruit'],
  [/\b(canned|can of|cans?|tinned)\b.*\b(green|string|wax) beans\b/, 'canned_vegetables'],
  [/\b(canned|can of|cans?|tinned)\b.*\bbeans?\b|\b(black|pinto|kidney|garbanzo|navy|baked|refried) beans\b|\bchickpeas\b/, 'canned_beans'],
  [/\b(canned|can of|cans?|tinned)\b|\b(green beans|corn|peas|carrots?)\b.*\bcans?\b/, 'canned_vegetables'],
  [/\b(oatmeal|oats|grits|cream of wheat)\b/, 'oatmeal'],
  [/\b(cereal|cheerios|corn flakes|granola|frosted flakes)\b/, 'cereal'],
  [/\b(rice|quinoa|barley|couscous|grains?|cornmeal|flour)\b/, 'rice_grains'],
  [/\b(pasta|spaghetti|macaroni|mac and cheese|mac & cheese|noodles?|penne|ramen|lasagna)\b/, 'pasta'],
  [/\b(bread|buns?|rolls?|bagels?|tortillas?|pita|loaf|loaves)\b/, 'bread'],
  [/\b(crackers?|saltines?|graham)\b/, 'crackers'],
  [/\b(nuts?|almonds|peanuts|cashews|walnuts|pecans|seeds|trail mix)\b/, 'nuts_seeds'],
  [/\b(cheese|yogh?urt|cottage)\b/, 'cheese_yogurt'],
  [/\beggs?\b/, 'eggs'],
  [/\bmilk\b/, 'milk'],
  [/\b(juice)\b/, 'juice'],
  [/\b(soda|pop|cola|lemonade|fruit (drink|punch)|sports drink|gatorade|kool[- ]aid)\b/, 'sweet_drinks'],
  [/\b(chips|cookies?|candy|chocolate|cake|donuts?|pastr\w*|snacks?|sweets|pretzels?|popcorn)\b/, 'snacks_sweets'],
  [/\b(chicken|beef|pork|turkey|ham|sausages?|hot dogs?|ground|meat|fish|bacon)\b/, 'fresh_meat'],
  [/\b(apples?|bananas?|oranges?|grapes?|pears?|peach\w*|berr\w*|strawberr\w*|melons?|watermelon|lemons?|limes?|plums?|mangos?|mangoes|kiwis?|fruit)\b/, 'fresh_fruit'],
  [/\b(potato\w*|onions?|carrots?|lettuce|cabbage|tomato\w*|peppers?|broccoli|celery|green beans|cucumbers?|squash|greens|spinach|kale|corn|zucchini|vegetables?|veggies|produce|salad)\b/, 'fresh_vegetables'],
];

export function guessCategory(name: string, known: string[]): string {
  const n = name.toLowerCase().replace(/\s+/g, ' ').trim();
  if (n.length < 3) return '';
  const hit = RULES.find(([re, id]) => re.test(n) && known.includes(id));
  return hit ? hit[1] : '';
}

/** Type-ahead over FoodPath's foods: names starting with what was typed first, then the food a name means ("pinto
 * beans" -> Canned beans), then names containing it, then descriptions. */
export function matchFoods<T extends { id: string; label: string; hint: string }>(q: string, foods: T[], max = 6): T[] {
  const n = q.toLowerCase().trim();
  if (!n) return [];
  const guess = guessCategory(n, foods.map((f) => f.id));
  const words = n.split(/\s+/);
  const score = (f: T) => {
    const l = f.label.toLowerCase();
    if (l.startsWith(n)) return 0;
    if (f.id === guess) return 1;
    if (words.every((w) => l.includes(w))) return 2;
    if (words.every((w) => `${l} ${f.hint.toLowerCase()}`.includes(w))) return 3;
    return 9;
  };
  return foods.map((f) => [score(f), f] as const).filter(([s]) => s < 9).sort((a, b) => a[0] - b[0]).slice(0, max).map(([, f]) => f);
}
