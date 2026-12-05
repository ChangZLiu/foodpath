import { useMutation } from '@tanstack/react-query';
import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { API_MODE, clientTime, postTurn } from '../api/client';
import type { Answer, FeedbackReason, InspectRecord, NoPlanBody, Option, Plan, Question, Turn, TurnMeta, TurnRequest, TurnResponse } from '../api/types';
import { DEMO_CENTER } from '../config/app';
import { currentLocale } from '../i18n';
import { storage } from '../platform';
import { choosePlace } from '../api/live';
import type { StartPoint } from '../api/start';
import { useLocationCtx } from './location';

export type Entry =
  // `turn`: index of this user turn in `history`, so the message can be edited later (older sessions have none)
  | { id: string; type: 'user'; text: string; turn?: number; edited?: boolean }
  | { id: string; type: 'question'; question: Question; answer?: { text: string; skipped?: boolean; corrected?: boolean; turn?: number } }
  | { id: string; type: 'answer'; answer: Answer }
  | ({ id: string; type: 'no_plan' } & NoPlanBody)
  | { id: string; type: 'plan'; message?: string; revised: boolean; changes: string[];
      summary: { title: string; site?: string; distance_m?: number; questions_asked: number } };

export type NoPlan = NoPlanBody;
interface Stored { history: Turn[]; entries: Entry[]; record?: string; plan?: Plan; noPlan?: NoPlan; meta?: TurnMeta; inspect?: InspectRecord; inspectOn: boolean;
  /** Live backend: where the person starts (phone location or a checked address); asked before anything else. */
  start?: StartPoint }
interface Pending { history: Turn[]; turn: Turn; record?: string; epoch: number }
type Display = (entries: Entry[], turn: number) => Entry[];

interface Ctx extends Stored {
  openQuestion?: Extract<Entry, { type: 'question' }>;
  /** `visitDate`: the day picked in the calendar (YYYY-MM-DD), sent with the message so the search uses that date. */
  sendMessage: (text: string, visitDate?: string) => void;
  answerOption: (q: Question, o: { id: string; label: string }) => void;
  skip: (q: Question) => void;
  correct: (q: Question, o: { id: string; label: string }) => void;
  /** Change an earlier message (a typed answer or a user message) and redo the conversation from there. */
  editMessage: (entryId: string, text: string, rerun?: boolean, engineText?: string) => void;
  /** Set or change the starting point; with a conversation going, its latest message is read again from there. */
  setStart: (start: StartPoint) => void;
  /** Make another of the plan's choices its place (no new search). */
  choose: (siteId: string) => void;
  feedback: (siteId: string, reason: FeedbackReason, label: string, note?: string) => Promise<TurnResponse['type'] | undefined>;
  retry: () => Promise<TurnResponse['type'] | undefined>;
  startOver: () => void;
  /** Where directions start: the starting point, else the latest location answer, else the location the plan used. */
  origin?: string;
  setInspectOn: (on: boolean) => void;
  status: 'idle' | 'pending' | 'error';
  error: unknown;
  progress?: string;
}

const KEY = 'fp_session';
const SessionContext = createContext<Ctx | null>(null);
const uid = () => Math.random().toString(36).slice(2, 10);

function load(): Stored {
  const inspectParam = new URLSearchParams(window.location.search).get('inspect') === '1';
  try {
    const raw = storage.get(KEY);
    if (raw) { const s = JSON.parse(raw) as Stored; return { ...s, inspectOn: inspectParam || s.inspectOn }; }
  } catch { /* corrupted session: start clean */ }
  return { history: [], entries: [], inspectOn: inspectParam };
}

/** The answer at `index` was not understood: the next question asks one of its fields again (`unread`). */
export function unreadAnswer(entries: Entry[], index: number): boolean {
  const e = entries[index];
  if (e?.type !== 'question' || !e.answer) return false;
  const next = entries.slice(index + 1).find((x) => x.type === 'question');
  return next?.type === 'question' && !!next.question.unread?.some((f) => e.question.fields?.includes(f));
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const { ensureLocation } = useLocationCtx();
  const [stored, setStored] = useState<Stored>(load);
  const [progress, setProgress] = useState<string>();
  const storedRef = useRef(stored);
  const epoch = useRef(0);
  const last = useRef<Pending>();

  const update = useCallback((fn: (s: Stored) => Stored) => {
    storedRef.current = fn(storedRef.current);
    setStored(storedRef.current);
  }, []);

  useEffect(() => { storage.set(KEY, JSON.stringify(stored)); }, [stored]);

  const mutation = useMutation({
    mutationFn: async (p: Pending) => {
      setProgress(undefined);
      const { location } = API_MODE === 'live' ? { location: DEMO_CENTER } : await ensureLocation();   // the backend takes no location
      const now = API_MODE === 'mock' ? new URLSearchParams(window.location.search).get('now') : null;
      const req: TurnRequest = {
        history: p.history, turn: p.turn, record: p.record, location, locale: currentLocale(), client_time: now || clientTime(),
        ...(storedRef.current.inspectOn ? { inspect: true } : {}),
        ...(API_MODE === 'live' && storedRef.current.start ? { start: storedRef.current.start } : {}),
      };
      return postTurn(req, setProgress, storedRef.current.plan);
    },
  });

  const run = useCallback(async (p: Pending): Promise<TurnResponse | undefined> => {
    const res = await mutation.mutateAsync(p);
    if (p.epoch !== epoch.current) return undefined;   // Start over was pressed in the meantime
    const assistant: Turn = { role: 'assistant', ...(res.type === 'question' ? { question_id: res.question.id, text: res.question.text } : {}) };
    const entry: Entry = res.type === 'question' ? { id: uid(), type: 'question', question: res.question }
      : res.type === 'answer' ? { id: uid(), type: 'answer', answer: res.answer }
      : res.type === 'no_plan' ? { id: uid(), type: 'no_plan', reason: res.reason, details: res.details, why: res.why, farther: res.farther }
      : { id: uid(), type: 'plan', message: res.message, revised: !!res.plan.changes?.length, changes: res.plan.changes ?? [],
          summary: { title: res.plan.eat.title, site: res.plan.go.site?.name, distance_m: res.plan.go.site?.distance_m, questions_asked: res.plan.questions_asked } };
    update((s) => ({
      // an in-place edit changed a turn that is already in the history; nothing new to add for the person
      ...s, history: [...s.history, ...(p.turn.edit_index ? [] : [p.turn]), assistant], entries: [...s.entries, entry], record: res.record || s.record,
      // After a no-match the server has no current plan either, so the old one must not stay on offer.
      plan: res.type === 'plan' ? res.plan : res.type === 'no_plan' ? undefined : s.plan,
      noPlan: res.type === 'no_plan' ? { reason: res.reason, details: res.details, why: res.why, farther: res.farther } : undefined,
      meta: res.meta, inspect: res.inspect,
    }));
    return res;
  }, [mutation, update]);

  const submit = useCallback(async (turn: Turn, display: Display) => {
    if (mutation.isPending) return undefined;
    const s = storedRef.current;
    const p: Pending = { history: s.history, turn, record: s.record, epoch: epoch.current };
    last.current = p;
    update((c) => ({ ...c, entries: display(c.entries, s.history.length) }));
    return run(p).catch(() => undefined);
  }, [mutation.isPending, run, update]);

  // `rerun`: send the message again unchanged (the starting point changed), so it is not marked as changed
  const editMessage = useCallback((entryId: string, text: string, rerun = false, engineText?: string) => {
    if (mutation.isPending) return;
    const s = storedRef.current;
    const i = s.entries.findIndex((e) => e.id === entryId);
    const e = s.entries[i];
    const at = e?.type === 'user' ? e.turn : e?.type === 'question' ? e.answer?.turn : undefined;
    if (at === undefined) return;
    const changed: Entry | undefined = rerun ? e : e.type === 'user' ? { ...e, text, edited: true }
      : e.type === 'question' ? { ...e, answer: { text, corrected: true, turn: at } } : undefined;
    if (!changed) return;
    let history: Turn[], entries: Entry[], turn: Turn;
    if (API_MODE === 'live') {
      // corrected in place: later answers stay and the server reads the whole conversation again. A question still
      // waiting for an answer, or a "nothing found", came from the old answer: whatever comes back replaces it.
      turn = { role: 'user', kind: 'message', text, ...(engineText ? { engine_text: engineText } : {}),
        edit_index: s.history.slice(0, at + 1).filter((h) => h.role === 'user').length };
      history = s.history.map((h, k) => (k === at ? { ...h, text } : h));
      entries = s.entries.map((x, k) => (k === i ? changed : x));
      const tail = entries[entries.length - 1];
      if ((tail?.type === 'question' && !tail.answer) || tail?.type === 'no_plan') {
        entries = entries.slice(0, -1);
        if (history[history.length - 1]?.role === 'assistant') history = history.slice(0, -1);
      }
    } else {
      // the mock engine cannot re-read a conversation: go back to that message and continue from the new text
      history = s.history.slice(0, at);
      turn = { role: 'user', kind: 'message', text, rewind_to: history.filter((h) => h.role === 'user').length };
      entries = [...s.entries.slice(0, i), changed];
    }
    const p: Pending = { history, turn, record: s.record, epoch: epoch.current };
    last.current = p;
    update((c) => ({ ...c, history, entries, plan: undefined, noPlan: undefined }));
    void run(p).catch(() => undefined);
  }, [mutation.isPending, run, update]);

  const setStart = useCallback((start: StartPoint) => {
    update((s) => ({ ...s, start }));
    const latest = [...storedRef.current.entries].reverse().find((e) => (e.type === 'user' && e.turn !== undefined)
      || (e.type === 'question' && e.answer?.turn !== undefined && !e.answer.skipped));
    if (latest) editMessage(latest.id, latest.type === 'user' ? latest.text : latest.type === 'question' ? latest.answer?.text ?? '' : '', true);
  }, [editMessage, update]);

  const choose = useCallback((siteId: string) => {
    update((s) => (s.plan ? { ...s, plan: choosePlace(s.plan, siteId) } : s));
  }, [update]);

  const origin = useMemo(() => {
    if (stored.start) return stored.start.map_query;
    for (let k = stored.entries.length - 1; k >= 0; k -= 1) {
      const e = stored.entries[k];
      if (e.type === 'question' && e.question.fields?.includes('location') && e.answer && !e.answer.skipped && !unreadAnswer(stored.entries, k)
          && !/\b(no preference|anywhere|doesn'?t matter|any ?where|none)\b/i.test(e.answer.text)) return e.answer.text;
    }
    return stored.plan?.origin;
  }, [stored.entries, stored.plan, stored.start]);

  const openQuestion = useMemo(() => {
    const e = stored.entries[stored.entries.length - 1];
    return e?.type === 'question' && !e.answer ? e : undefined;
  }, [stored.entries]);

  const markAnswered = (qid: string, answer: NonNullable<Extract<Entry, { type: 'question' }>['answer']>): Display => (entries, turn) => {
    let index = -1;
    entries.forEach((e, i) => { if (e.type === 'question' && e.question.id === qid) index = i; });
    return entries.map((e, i) => (i === index && e.type === 'question' ? { ...e, answer: { ...answer, turn } } : e));
  };

  const sendMessage = useCallback((text: string, visitDate?: string) => {
    const open = openQuestion;
    submit({ role: 'user', kind: 'message', text, ...(visitDate ? { visit_date: visitDate } : {}) },
      open ? markAnswered(open.question.id, { text }) : (e, turn) => [...e, { id: uid(), type: 'user', text, turn }]);
  }, [openQuestion, submit]);

  const answerOption = useCallback((q: Question, o: Option) => {
    submit({ role: 'user', kind: 'option', question_id: q.id, option_id: o.id, text: o.label, ...(o.sent ? { engine_text: o.sent } : {}) },
      markAnswered(q.id, { text: o.label }));
  }, [submit]);

  const skip = useCallback((q: Question) => {
    submit({ role: 'user', kind: 'skip', question_id: q.id }, markAnswered(q.id, { text: '', skipped: true }));
  }, [submit]);

  const correct = useCallback((q: Question, o: { id: string; label: string }) => {
    submit({ role: 'user', kind: 'correction', question_id: q.id, option_id: o.id, text: o.label },
      markAnswered(q.id, { text: o.label, corrected: true }));
  }, [submit]);

  const feedback = useCallback(async (siteId: string, reason: FeedbackReason, label: string, note?: string) => {
    const res = await submit({ role: 'user', kind: 'feedback', text: note || label, feedback: { site_id: siteId, reason, ...(note ? { note } : {}) } },
      (e, turn) => [...e, { id: uid(), type: 'user', text: note ? `${label}: ${note}` : label, turn }]);
    return res?.type;
  }, [submit]);

  const retry = useCallback(async () => {
    if (!last.current) return undefined;
    return (await run({ ...last.current, epoch: epoch.current }).catch(() => undefined))?.type;
  }, [run]);

  const startOver = useCallback(() => {
    epoch.current += 1;
    last.current = undefined;
    mutation.reset();
    setProgress(undefined);
    update((s) => ({ history: [], entries: [], inspectOn: s.inspectOn }));
  }, [mutation, update]);

  const setInspectOn = useCallback((on: boolean) => update((s) => ({ ...s, inspectOn: on })), [update]);

  const value: Ctx = {
    ...stored, origin, openQuestion, sendMessage, answerOption, skip, correct, editMessage, setStart, choose, feedback, retry, startOver, setInspectOn,
    status: mutation.isPending ? 'pending' : mutation.isError ? 'error' : 'idle', error: mutation.error, progress,
  };
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): Ctx {
  const ctx = useContext(SessionContext);
  if (!ctx) throw new Error('SessionProvider missing');
  return ctx;
}
