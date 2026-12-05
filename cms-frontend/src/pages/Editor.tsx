import { KeyboardEvent, useEffect, useMemo, useRef, useState } from 'react';
import { api, ApiError, Category, Item, ListSummary, Pantry, Suggestion, uploadPhoto } from '../api';
import { shrink } from '../image';
import { ago, key, matchFoods, mergeSuggestions, problems, tickFood } from '../items';
import { Banner, prettyDate, Spinner } from '../ui';

interface PhotoJob { id: string; name: string; status: 'shrinking' | 'uploading' | 'reading' | 'done' | 'error'; message?: string;
  photoId?: string; preview?: string; note?: string; suggestions?: (Suggestion & { pick: boolean })[] }

/** The day a list is for: today if the pantry is open today, else its next open day, else its most recent one. */
function defaultDate(open: string[], today: string): string {
  if (open.includes(today)) return today;
  return open.find((d) => d > today) ?? open[open.length - 1] ?? today;
}

export default function Editor({ pantryId, today, categories }: { pantryId: string; today: string; categories: Category[] }) {
  const foods = useMemo(() => categories.filter((c) => c.id !== 'other'), [categories]);
  const order = useMemo(() => categories.map((c) => c.id), [categories]);
  const label = (id: string) => categories.find((c) => c.id === id)?.label ?? id;

  const [pantry, setPantry] = useState<Pantry | null>(null);
  const [history, setHistory] = useState<ListSummary[]>([]);
  const [openDates, setOpenDates] = useState<string[]>([]);
  const [hoursKnown, setHoursKnown] = useState(true);
  const [hours, setHours] = useState<string[]>([]);
  const [date, setDate] = useState('');
  const [items, setItems] = useState<Item[]>([]);
  const [note, setNote] = useState('');
  const [photoIds, setPhotoIds] = useState<string[]>([]);
  const [published, setPublished] = useState(false);         // this date already has a published list
  const [loading, setLoading] = useState(true);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [copying, setCopying] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState('');
  const [q, setQ] = useState('');
  const [active, setActive] = useState(0);
  const [hint, setHint] = useState('');
  const [jobs, setJobs] = useState<PhotoJob[]>([]);
  const fileRef = useRef<HTMLInputElement>(null);
  const addRef = useRef<HTMLInputElement>(null);

  // the pantry, its open days and its recent lists; then the day to edit
  useEffect(() => {
    let live = true;
    api.lists(pantryId).then((l) => {
      if (!live) return;
      setPantry(l.pantry);
      setHistory(l.lists);
      setOpenDates(l.open_dates);
      setHoursKnown(l.hours_known);
      setHours(l.hours);
      setDate(defaultDate(l.open_dates, today));
    }).catch((e) => live && (setError(e.message), setLoading(false)));
    return () => { live = false; };
  }, [pantryId, today]);

  // the chosen day's own list (an empty list if there is none yet: "Copy from last list" fills it)
  useEffect(() => {
    if (!date) return;
    let live = true;
    setLoading(true);
    setError('');
    setSaved('');
    api.getList(pantryId, date).catch((e) => { if (e instanceof ApiError && e.status === 404) return null; throw e; })
      .then((got) => {
        if (!live) return;
        setItems(got?.list.items ?? []);
        setNote(got?.list.note ?? '');
        setPhotoIds(got?.list.photo_ids ?? []);
        setPublished(!!got);
        setDirty(false);
      })
      .catch((e) => live && setError(e instanceof Error ? e.message : 'Could not load the list.'))
      .finally(() => live && setLoading(false));
    return () => { live = false; };
  }, [pantryId, date]);

  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty]);

  const change = (next: Item[]) => { setItems(next); setDirty(true); setSaved(''); };
  const update = (i: number, patch: Partial<Item>) => change(items.map((it, j) => (j === i ? { ...it, ...patch } : it)));
  const remove = (i: number) => change(items.filter((_, j) => j !== i));

  // ----- copy from the last list -----
  const last = history.find((h) => h.date !== date);
  async function copyLast() {
    if (!last) return;
    if (items.length && !confirm(`Replace the ${items.length} items on this list with the ${last.items} from ${prettyDate(last.date)}?`)) return;
    setCopying(true);
    setError('');
    try {
      const got = await api.getList(pantryId, last.date);
      change(got.list.items.map((i) => ({ ...i })));
      setSaved(`Copied ${got.list.items.length} items from ${prettyDate(last.date)}. Remove what ran out, add what came in, then publish.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not copy that list.');
    } finally {
      setCopying(false);
    }
  }

  // ----- type-ahead: FoodPath's foods, or anything else as an "other" item -----
  const matches = useMemo(() => matchFoods(q, foods), [q, foods]);
  const choices = q.trim() ? [...matches.map((f) => ({ kind: 'food' as const, f })), { kind: 'other' as const }] : [];
  useEffect(() => { setActive(0); }, [q]);

  function choose(n: number) {
    const c = choices[n];
    if (!c) return;
    const typed = q.trim();
    if (c.kind === 'food') {
      const had = items.some((i) => i.category === c.f.id);
      // what was typed, if more specific than the food's own name, is kept as its details ("pinto beans")
      const l = c.f.label.toLowerCase();
      const detail = typed.toLowerCase().split(/\s+/).every((w) => l.includes(w)) ? '' : typed;
      change(tickFood(items, c.f.id, c.f.label, detail));
      if (had) setSaved(`${c.f.label} is already on the list${detail ? `: added "${detail}" to its details` : ''}.`);
    } else {
      if (items.some((i) => key(i) === key({ name: typed, category: 'other' }))) { setError(`"${typed}" is already on the list.`); return; }
      change([...items, { name: typed[0].toUpperCase() + typed.slice(1), category: 'other', quantity: '', notes: '', source: 'manual' }]);
    }
    setError('');
    setQ('');
    addRef.current?.focus();
  }

  function onKey(e: KeyboardEvent<HTMLInputElement>) {
    if (!choices.length) return;
    if (e.key === 'ArrowDown') { e.preventDefault(); setActive((a) => (a + 1) % choices.length); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setActive((a) => (a - 1 + choices.length) % choices.length); }
    else if (e.key === 'Enter') { e.preventDefault(); choose(active); }
    else if (e.key === 'Escape') setQ('');
  }

  // ----- photos -----
  const setJob = (id: string, patch: Partial<PhotoJob>) => setJobs((js) => js.map((j) => (j.id === id ? { ...j, ...patch } : j)));

  async function addPhotos(files: FileList | null) {
    if (!files?.length) return;
    const picked = Array.from(files).slice(0, 10);
    const fresh = picked.map((f, n) => ({ id: `${Date.now()}-${n}`, name: f.name, status: 'shrinking' as const }));
    setJobs((js) => [...fresh, ...js]);
    // one at a time: each review panel appears as soon as its photo is done
    for (const [n, file] of picked.entries()) {
      const id = fresh[n].id;
      try {
        const blob = await shrink(file);
        setJob(id, { status: 'uploading', preview: URL.createObjectURL(blob) });
        const { photo_id, upload } = await api.newPhoto(pantryId, 'image/jpeg');
        await uploadPhoto(upload, blob);
        setJob(id, { status: 'reading', photoId: photo_id });
        const r = await api.extract(pantryId, photo_id, hint);
        setPhotoIds((ids) => [...ids, photo_id].slice(-20));
        setJob(id, { status: 'done', note: r.photo_note, suggestions: r.items.map((s) => ({ ...s, pick: s.confidence !== 'low' })) });
      } catch (e) {
        setJob(id, { status: 'error', message: e instanceof Error ? e.message : 'This photo could not be read.' });
      }
    }
    if (fileRef.current) fileRef.current.value = '';
  }

  function accept(job: PhotoJob) {
    const r = mergeSuggestions(items, (job.suggestions ?? []).filter((s) => s.pick), label);
    change(r.items);
    setJobs((js) => js.filter((j) => j.id !== job.id));
    setSaved(`${r.added} item${r.added === 1 ? '' : 's'} added from the photo${r.skipped ? ` (${r.skipped} already on the list: details added)` : ''}. Review, then publish.`);
  }

  const editSuggestion = (job: PhotoJob, n: number, patch: Partial<Suggestion & { pick: boolean }>) =>
    setJob(job.id, { suggestions: job.suggestions!.map((s, i) => (i === n ? { ...s, ...patch } : s)) });

  async function publish() {
    const issues = problems(items);
    if (issues.length) { setError(issues.join(' ')); return; }
    setSaving(true);
    setError('');
    try {
      const r = await api.putList(pantryId, date, { items, note, photo_ids: photoIds });
      setPantry(r.pantry);
      setItems(r.list.items);
      setPublished(true);
      setDirty(false);
      setSaved(`Published ${r.list.items.length} items for ${prettyDate(date)}. FoodPath will use this list.`);
      setHistory((h) => [{ date, items: r.list.items.length, updated_at: r.list.updated_at, categories: [] }, ...h.filter((x) => x.date !== date)]
        .sort((a, b) => b.date.localeCompare(a.date)));
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not publish.');
    } finally {
      setSaving(false);
    }
  }

  if (!pantry) return <div className="p-6">{error ? <Banner kind="warn">{error}</Banner> : <Spinner />}</div>;

  const reading = jobs.some((j) => ['shrinking', 'uploading', 'reading'].includes(j.status));
  const listed = [...items.map((item, index) => ({ item, index }))]
    .sort((a, b) => order.indexOf(a.item.category) - order.indexOf(b.item.category));
  const dayName = (d: string) => (d === today ? `Today, ${prettyDate(d)}` : prettyDate(d));

  return (
    <div className="mx-auto max-w-4xl space-y-5 px-4 pb-32 pt-5">
      <header className="space-y-2">
        <h1 className="text-2xl font-bold">{pantry.name}</h1>
        <div className="flex flex-wrap items-center gap-3 text-sm text-ink-muted">
          <label className="flex items-center gap-2">
            List for
            <select className="input min-h-0 w-auto py-1" value={date} disabled={!openDates.length} onChange={(e) => {
              if (dirty && !confirm('You have unpublished changes. Switch days and discard them?')) return;
              setDate(e.target.value);
            }}>
              {[...openDates].reverse().map((d) => (
                <option key={d} value={d}>{dayName(d)}{history.some((h) => h.date === d) ? ' · published' : ''}</option>
              ))}
            </select>
          </label>
          {pantry.updated_today
            ? <span className="chip bg-primary-soft text-primary">Published today</span>
            : pantry.open_today === false ? <span className="chip bg-neutral-soft">Closed today</span>
            : <span className="chip bg-warn-soft text-warn">Not updated today</span>}
          {pantry.last_updated_at && <span>Last published {ago(pantry.last_updated_at)}</span>}
        </div>
        {hoursKnown && hours.length > 0 && (
          <p className="text-sm text-ink-muted">Open {hours.join(' · ')}. Lists can be published for open days only.</p>
        )}
        {!hoursKnown && (
          <Banner>FoodPath doesn't have this pantry's opening hours, so any day this week can be chosen. Ask a FoodPath administrator to
            link the pantry to its FoodPath listing.</Banner>
        )}
        {hoursKnown && !openDates.length && (
          <Banner kind="warn">This pantry has no open days between last week and two weeks from now, so there is no list to publish.</Banner>
        )}
      </header>

      {error && <Banner kind="warn">{error}</Banner>}
      {saved && <Banner kind="ok">{saved}</Banner>}

      {openDates.length > 0 && (<>
        {/* ----- the list ----- */}
        <section className="card space-y-4" aria-labelledby="list-h">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 id="list-h" className="text-lg font-semibold">{dayName(date)}: {items.length} item{items.length === 1 ? '' : 's'}</h2>
              {!published && !dirty && <p className="text-sm text-ink-muted">Nothing published for this day yet.</p>}
            </div>
            <div className="flex flex-wrap gap-2">
              {last && (
                <button className="btn-ghost min-h-0 px-3 py-1.5 text-sm" disabled={copying || loading} onClick={copyLast}>
                  {copying ? 'Copying…' : `Copy from last list (${prettyDate(last.date)}, ${last.items} items)`}
                </button>
              )}
              {items.length > 0 && (
                <button className="btn-ghost min-h-0 px-3 py-1.5 text-sm" onClick={() => confirm('Remove every item from this list?') && change([])}>Clear all</button>
              )}
            </div>
          </div>

          {/* type-ahead */}
          <div className="relative">
            <label className="label" htmlFor="add">Add an item</label>
            <input id="add" ref={addRef} className="input" autoComplete="off" role="combobox" aria-expanded={choices.length > 0}
                   aria-controls="add-list" aria-activedescendant={choices.length ? `add-opt-${active}` : undefined}
                   placeholder="Start typing, e.g. beans, oatmeal, diapers" maxLength={120} value={q}
                   onChange={(e) => setQ(e.target.value)} onKeyDown={onKey} />
            {choices.length > 0 && (
              <ul id="add-list" role="listbox" className="absolute z-20 mt-1 w-full overflow-hidden rounded-btn border border-border bg-surface shadow-lg">
                {choices.map((c, n) => {
                  const on = c.kind === 'food' && items.some((i) => i.category === c.f.id);
                  return (
                    <li key={c.kind === 'food' ? c.f.id : 'other'} id={`add-opt-${n}`} role="option" aria-selected={n === active}
                        className={`cursor-pointer px-3 py-2 ${n === active ? 'bg-primary-soft' : ''}`}
                        onMouseEnter={() => setActive(n)} onMouseDown={(e) => { e.preventDefault(); choose(n); }}>
                      {c.kind === 'food' ? (
                        <><span className="font-semibold">{c.f.label}</span>{on && <span className="chip ml-2 bg-neutral-soft">on the list</span>}
                          {c.f.hint && <span className="block text-sm text-ink-muted">{c.f.hint}</span>}</>
                      ) : (
                        <span>Add “<b>{q.trim()}</b>” as another item <span className="text-sm text-ink-muted">(not one of FoodPath's foods)</span></span>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>

          {loading ? <Spinner /> : items.length === 0 ? (
            <p className="text-ink-muted">No items yet. Type above{last ? ', or copy your last list' : ''}.</p>
          ) : (
            <>
              <div className="hidden px-2 text-xs font-semibold uppercase tracking-wide text-ink-muted sm:grid sm:grid-cols-[2fr_1fr_2fr_auto] sm:gap-2">
                <span>Item</span><span>Quantity</span><span>Details</span><span className="w-[4.5rem]" />
              </div>
              <ul className="divide-y divide-border rounded-btn border border-border">
                {listed.map(({ item, index }) => (
                  <li key={`${item.category}|${index}`} className="grid gap-2 p-2 sm:grid-cols-[2fr_1fr_2fr_auto] sm:items-center">
                    {item.category === 'other'
                      ? <input className="input min-h-0 py-1.5" value={item.name} maxLength={120} aria-label="Item" onChange={(e) => update(index, { name: e.target.value })} />
                      : <span className="px-1 font-semibold">{item.name}</span>}
                    <input className="input min-h-0 py-1.5" value={item.quantity} maxLength={40} placeholder="e.g. 24 cans" aria-label={`${item.name}: quantity`}
                           onChange={(e) => update(index, { quantity: e.target.value })} />
                    <input className="input min-h-0 py-1.5" value={item.notes} maxLength={200} placeholder={item.category === 'other' ? 'e.g. size 4, limit 1 per family' : 'e.g. black beans, low sodium'} aria-label={`${item.name}: details`}
                           onChange={(e) => update(index, { notes: e.target.value })} />
                    <button className="btn-ghost min-h-0 px-3 py-1.5 text-sm" onClick={() => remove(index)} aria-label={`Remove ${item.name}`}>Remove</button>
                  </li>
                ))}
              </ul>
            </>
          )}
          <div>
            <label className="label" htmlFor="note">Note for this day (optional)</label>
            <textarea id="note" className="input min-h-[72px] py-2" maxLength={500} placeholder="e.g. Fresh produce delivery arrives at 2 pm"
                      value={note} onChange={(e) => { setNote(e.target.value); setDirty(true); }} />
          </div>
        </section>

        {/* ----- photos ----- */}
        <section className="card space-y-3" aria-labelledby="photos-h">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 id="photos-h" className="text-lg font-semibold">Add from photos</h2>
              <p className="text-sm text-ink-muted">Photograph shelves, a delivery, or a written list. You review every item before it is added.</p>
            </div>
            <label className={`btn-primary cursor-pointer ${reading ? 'pointer-events-none opacity-50' : ''}`}>
              <input ref={fileRef} type="file" accept="image/*" capture="environment" multiple className="sr-only"
                     disabled={reading} onChange={(e) => addPhotos(e.target.files)} />
              Take or choose photos
            </label>
          </div>
          <input className="input" placeholder="Optional note for the photo reader, e.g. “the top shelf is all low-sodium”" maxLength={300}
                 value={hint} onChange={(e) => setHint(e.target.value)} />
          {jobs.map((job) => (
            <div key={job.id} className="rounded-btn border border-border p-3">
              <div className="flex items-start gap-3">
                {job.preview && <img src={job.preview} alt="" className="h-16 w-16 flex-none rounded object-cover" />}
                <div className="min-w-0 flex-1">
                  <p className="truncate font-semibold">{job.name}</p>
                  {job.status !== 'done' && job.status !== 'error' && (
                    <Spinner label={{ shrinking: 'Preparing photo…', uploading: 'Uploading…', reading: 'Reading the photo… (up to a minute)' }[job.status]} />
                  )}
                  {job.status === 'error' && <p className="text-sm text-warn">{job.message}</p>}
                  {job.note && <p className="text-sm text-ink-muted">{job.note}</p>}
                </div>
                {(job.status === 'done' || job.status === 'error') && (
                  <button className="btn-ghost min-h-0 px-3 py-1 text-sm" onClick={() => setJobs((js) => js.filter((j) => j.id !== job.id))}>Dismiss</button>
                )}
              </div>
              {job.status === 'done' && job.suggestions && (
                job.suggestions.length === 0 ? <p className="mt-2 text-sm">No food items found in this photo.</p> : (
                  <div className="mt-3 space-y-2">
                    <p className="text-sm font-semibold">Found {job.suggestions.length} items. Untick anything wrong, fix the item it is, then add.</p>
                    <ul className="divide-y divide-border">
                      {job.suggestions.map((s, n) => (
                        <li key={n} className="flex flex-wrap items-center gap-2 py-2">
                          <input type="checkbox" className="h-5 w-5 accent-primary" checked={s.pick} aria-label={`Add ${s.name}`}
                                 onChange={(e) => editSuggestion(job, n, { pick: e.target.checked })} />
                          <select className="input min-h-0 w-56 py-1" value={s.category} aria-label={`Item for ${s.name}`} onChange={(e) => editSuggestion(job, n, { category: e.target.value })}>
                            {categories.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
                          </select>
                          <input className="input min-h-0 flex-1 py-1" value={s.name} aria-label="What the photo shows" title="What the photo shows (kept as details)"
                                 onChange={(e) => editSuggestion(job, n, { name: e.target.value })} />
                          <input className="input min-h-0 w-28 py-1" value={s.quantity} placeholder="Qty" aria-label="Quantity" onChange={(e) => editSuggestion(job, n, { quantity: e.target.value })} />
                          {s.confidence !== 'high' && <span className={`chip ${s.confidence === 'low' ? 'bg-warn-soft text-warn' : 'bg-info-soft text-info'}`}>{s.confidence === 'low' ? 'unsure' : 'check'}</span>}
                        </li>
                      ))}
                    </ul>
                    <button className="btn-primary" onClick={() => accept(job)}>Add {job.suggestions.filter((s) => s.pick).length} to the list</button>
                  </div>
                )
              )}
            </div>
          ))}
        </section>
      </>)}

      {history.length > 0 && (
        <section className="card" aria-labelledby="hist-h">
          <h2 id="hist-h" className="mb-2 text-lg font-semibold">Recent lists</h2>
          <ul className="divide-y divide-border text-sm">
            {history.map((h) => (
              <li key={h.date} className="flex justify-between py-2">
                <span>{prettyDate(h.date)}</span>
                <span className="text-ink-muted">{h.items} items · published {ago(h.updated_at)}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {openDates.length > 0 && (
        <div className="fixed inset-x-0 bottom-0 border-t border-border bg-surface/95 backdrop-blur">
          <div className="mx-auto flex max-w-4xl items-center justify-between gap-3 px-4 py-3">
            <span className="text-sm text-ink-muted">{dirty ? 'Not published yet' : published ? 'All changes published' : ''}</span>
            <button className="btn-primary px-6" disabled={saving || reading || loading || !dirty} onClick={publish}>
              {saving ? 'Publishing…' : `Publish list for ${date === today ? 'today' : prettyDate(date)} (${items.length} item${items.length === 1 ? '' : 's'})`}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
