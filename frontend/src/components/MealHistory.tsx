import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { getProfile } from '../api/account';
import { ApiError } from '../api/client';
import { deleteMeal, listMeals, Meal, MealEntry, MealItem, MEALS, parseMeal, parsePhoto, saveMeal, shrinkPhoto, totals, yesterday } from '../api/meals';
import { saveChoices } from './ConsentForm';

const SERVINGS = [0.5, 1, 1.5, 2, 3, 4];
const btn = 'min-h-tap rounded-btn px-4 font-bold disabled:opacity-60';
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const amount = (n: number) => (n === 0.5 ? '½' : n === 1.5 ? '1½' : String(n));

/** One food to confirm: which food it is (when the words fit several), how much, which meal; or take it out. */
function DraftRow({ item, onChange, onRemove }: { item: MealItem; onChange: (i: MealItem) => void; onRemove: () => void }) {
  const { t } = useTranslation();
  return (
    <li className="rounded-btn border border-border p-2">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="font-bold">{cap(item.food)}</p>
          <p className="text-xs text-ink-muted">{item.category ?? t('meals.notInData')}{item.approx ? ` · ${t('meals.about')}` : ''}</p>
        </div>
        <button type="button" aria-label={t('meals.remove', { food: item.food })} onClick={onRemove} className="min-h-tap min-w-tap text-lg text-ink-muted">✕</button>
      </div>
      <div className="mt-1 flex flex-wrap gap-2 text-sm">
        <label className="flex items-center gap-1">{t('meals.servings')}
          <select value={item.servings} onChange={(e) => onChange({ ...item, servings: Number(e.target.value) })}
            className="min-h-tap rounded-btn border border-border-strong bg-surface px-2">
            {[...new Set([...SERVINGS, item.servings])].sort((a, b) => a - b).map((n) => <option key={n} value={n}>{amount(n)}</option>)}
          </select>
        </label>
        <label className="flex items-center gap-1">{t('meals.meal')}
          <select value={item.meal} onChange={(e) => onChange({ ...item, meal: e.target.value as Meal })}
            className="min-h-tap rounded-btn border border-border-strong bg-surface px-2">
            {MEALS.map((m) => <option key={m} value={m}>{t(`meals.meals.${m}`)}</option>)}
          </select>
        </label>
        {!!item.options?.length && (
          <label className="flex min-w-0 items-center gap-1">{t('meals.which')}
            <select value={item.code ?? ''} onChange={(e) => onChange({ ...item, code: e.target.value,
              matched: item.options?.find((o) => o.code === e.target.value)?.label })}
              className="min-h-tap min-w-0 max-w-[14rem] rounded-btn border border-border-strong bg-surface px-2">
              {item.options.map((o) => <option key={o.code} value={o.code}>{o.label}</option>)}
            </select>
          </label>
        )}
      </div>
    </li>
  );
}

function Day({ date, entries, onDelete, busy }: { date: string; entries: MealEntry[]; onDelete: (id: string) => void; busy: boolean }) {
  const { t, i18n } = useTranslation();
  const all = entries.flatMap((e) => e.items);
  const sum = totals(all);
  const [y, m, d] = date.split('-').map(Number);
  return (
    <li className="rounded-btn border border-border p-3">
      <p className="font-bold">{new Date(y, m - 1, d).toLocaleDateString(i18n.language, { weekday: 'long', month: 'short', day: 'numeric' })}</p>
      <p className="text-xs text-ink-muted">{t('meals.totals', { kcal: sum.calorie.toLocaleString(i18n.language), sodium: sum.sodium.toLocaleString(i18n.language), sugar: sum.sugar })}</p>
      {entries.map((e) => (
        <div key={e.entry_id} className="mt-2 flex items-start justify-between gap-2 border-t border-border pt-2">
          <ul className="min-w-0 space-y-0.5 text-sm">
            {MEALS.filter((ml) => e.items.some((i) => i.meal === ml)).map((ml) => (
              <li key={ml}><span className="font-bold">{t(`meals.meals.${ml}`)}:</span>{' '}
                {e.items.filter((i) => i.meal === ml).map((i) => `${cap(i.food)}${i.servings !== 1 ? ` ×${amount(i.servings)}` : ''}`).join(' · ')}</li>
            ))}
          </ul>
          <button type="button" disabled={busy} onClick={() => { if (window.confirm(t('meals.deleteConfirm'))) onDelete(e.entry_id); }}
            className="shrink-0 text-sm font-bold text-warn underline underline-offset-2">{t('meals.delete')}</button>
        </div>
      ))}
    </li>
  );
}

/** Account: what the person ate. They say it in a few sentences or send a photo; we read the foods and rough amounts,
 * they confirm, and only then is it kept (with the meal-history consent). The photo itself is never kept. */
export function MealHistory() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const profile = useQuery({ queryKey: ['profile'], queryFn: getProfile });
  const on = !!profile.data?.consents.storage && !!profile.data?.consents.meals;
  const history = useQuery({ queryKey: ['meals'], queryFn: () => listMeals(30), enabled: on });
  const [day, setDay] = useState(yesterday);
  const [meal, setMeal] = useState<Meal>('other');
  const [text, setText] = useState('');
  const [draft, setDraft] = useState<MealItem[]>();
  const [source, setSource] = useState<'text' | 'photo'>('text');
  const [busy, setBusy] = useState<'read' | 'photo' | 'add' | 'save' | 'on' | 'delete'>();
  const [more, setMore] = useState('');
  const [error, setError] = useState<string>();
  const [saved, setSaved] = useState(false);
  const file = useRef<HTMLInputElement>(null);

  const fail = (e: unknown) => setError(e instanceof ApiError && e.message ? e.message : t('meals.failed'));
  const run = async (what: typeof busy, fn: () => Promise<void>) => {
    setBusy(what); setError(undefined); setSaved(false);
    try { await fn(); } catch (e) { fail(e); } finally { setBusy(undefined); }
  };
  const read = () => run('read', async () => { setSource('text'); setDraft(await parseMeal(text, meal)); });
  // the list may be incomplete (a photo misses what it can't see): more foods, read the same way as typed text
  const add = () => run('add', async () => {
    const found = await parseMeal(more, meal);
    if (!found.length) { setError(t('meals.addNone')); return; }
    setDraft((cur) => [...(cur ?? []), ...found]);
    setMore('');
  });
  const photo = (f?: File) => f && run('photo', async () => {
    const found = await parsePhoto(await shrinkPhoto(f), meal);
    setSource('photo');
    setDraft((cur) => [...(cur ?? []), ...found]);
  });
  const save = () => run('save', async () => {
    await saveMeal(day, draft ?? [], source);
    setDraft(undefined); setText(''); setSaved(true);
    await qc.invalidateQueries({ queryKey: ['meals'] });
  });
  const turnOn = () => run('on', async () => { await saveChoices({ storage: true, meals: true }); await qc.invalidateQueries({ queryKey: ['profile'] }); });
  const remove = (id: string) => run('delete', async () => { await deleteMeal(id); await qc.invalidateQueries({ queryKey: ['meals'] }); });

  const byDay = new Map<string, MealEntry[]>();
  for (const e of history.data ?? []) byDay.set(e.date, [...(byDay.get(e.date) ?? []), e]);
  const today = new Date().toLocaleDateString('en-CA');
  const min = new Date(Date.now() - 60 * 86400000).toLocaleDateString('en-CA');

  return (
    <section aria-labelledby="meals-title" className="rounded-card border border-border bg-surface p-4">
      <h2 id="meals-title" className="text-lg font-bold">{t('meals.title')}</h2>
      <p className="mt-0.5 text-sm text-ink-muted">{t('meals.body')}</p>
      {profile.data && !on && (
        <div className="mt-3 rounded-btn bg-primary-soft p-3">
          <p className="text-sm">{t('meals.consent')}</p>
          <button type="button" disabled={!!busy} onClick={turnOn} className={`${btn} mt-2 bg-primary text-white`}>{t(busy === 'on' ? 'meals.turningOn' : 'meals.turnOn')}</button>
        </div>
      )}
      {on && (
        <div className="mt-3 space-y-3">
          <div className="flex flex-wrap gap-2">
            <label className="flex items-center gap-1 text-sm">{t('meals.day')}
              <input type="date" value={day} min={min} max={today} onChange={(e) => setDay(e.target.value || yesterday())}
                className="min-h-tap rounded-btn border border-border-strong bg-surface px-2" />
            </label>
            <label className="flex items-center gap-1 text-sm">{t('meals.meal')}
              <select value={meal} onChange={(e) => setMeal(e.target.value as Meal)} className="min-h-tap rounded-btn border border-border-strong bg-surface px-2">
                {MEALS.map((m) => <option key={m} value={m}>{t(`meals.meals.${m}`)}</option>)}
              </select>
            </label>
          </div>
          <label htmlFor="meal-text" className="sr-only">{t('meals.textLabel')}</label>
          <textarea id="meal-text" rows={3} maxLength={1000} value={text} onChange={(e) => setText(e.target.value)} placeholder={t('meals.placeholder')}
            className="w-full rounded-btn border border-border-strong bg-surface p-2" />
          <div className="flex flex-wrap gap-2">
            <button type="button" disabled={!!busy || !text.trim()} onClick={read} className={`${btn} bg-primary text-white`}>{t(busy === 'read' ? 'meals.reading' : 'meals.read')}</button>
            <button type="button" disabled={!!busy} onClick={() => file.current?.click()} className={`${btn} border border-border-strong text-primary`}>
              {t(busy === 'photo' ? 'meals.looking' : 'meals.photo')}
            </button>
            <input ref={file} type="file" accept="image/*" capture="environment" className="hidden" aria-label={t('meals.photo')}
              onChange={(e) => { void photo(e.target.files?.[0]); e.target.value = ''; }} />
          </div>
          <p className="text-xs text-ink-muted">{t('meals.photoNote')}</p>
          {error && <p role="alert" className="text-warn">{error}</p>}
          {saved && <p role="status" className="text-primary">{t('meals.saved')}</p>}
          {draft && (
            <div className="rounded-btn border-2 border-primary p-3">
              <p className="font-bold">{t('meals.check')}</p>
              {draft.length === 0 ? <p className="mt-1 text-sm">{t(source === 'photo' ? 'meals.noneInPhoto' : 'meals.noneFound')}</p> : (
                <ul className="mt-2 space-y-2">
                  {draft.map((it, n) => (
                    <DraftRow key={`${n}-${it.food}`} item={it} onChange={(i) => setDraft(draft.map((x, k) => (k === n ? i : x)))}
                      onRemove={() => setDraft(draft.filter((_, k) => k !== n))} />
                  ))}
                </ul>
              )}
              <form className="mt-3 flex gap-2" onSubmit={(e) => { e.preventDefault(); if (more.trim() && !busy) void add(); }}>
                <label htmlFor="meal-more" className="sr-only">{t('meals.addLabel')}</label>
                <input id="meal-more" value={more} maxLength={300} onChange={(e) => setMore(e.target.value)} placeholder={t('meals.addPlaceholder')}
                  className="min-h-tap min-w-0 flex-1 rounded-btn border border-border-strong bg-surface px-2" />
                <button type="submit" disabled={!!busy || !more.trim()} className={`${btn} border border-border-strong text-primary`}>
                  {t(busy === 'add' ? 'meals.adding' : 'meals.add')}
                </button>
              </form>
              <div className="mt-3 flex gap-2">
                <button type="button" disabled={!!busy || !draft.length} onClick={save} className={`${btn} flex-1 bg-primary text-white`}>{t(busy === 'save' ? 'meals.saving' : 'meals.save')}</button>
                <button type="button" onClick={() => setDraft(undefined)} className={`${btn} border border-border-strong`}>{t('meals.cancel')}</button>
              </div>
            </div>
          )}
          <h3 className="pt-1 font-bold">{t('meals.past')}</h3>
          {history.isLoading && <p className="text-sm text-ink-muted">{t('meals.loading')}</p>}
          {history.isSuccess && history.data.length === 0 && <p className="text-sm text-ink-muted">{t('meals.empty')}</p>}
          {byDay.size > 0 && (
            <ol className="space-y-2">{[...byDay].map(([d, es]) => <Day key={d} date={d} entries={es} onDelete={remove} busy={!!busy} />)}</ol>
          )}
          <p className="text-xs text-ink-muted">{t('meals.estimate')}</p>
        </div>
      )}
    </section>
  );
}
