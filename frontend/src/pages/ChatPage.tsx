import { useQuery, useQueryClient } from '@tanstack/react-query';
import { FormEvent, useEffect, useRef, useState } from 'react';
import { getProfile } from '../api/account';
import { saveChoices } from '../components/ConsentForm';
import { hasAccount } from '../api/auth';
import { useTranslation } from 'react-i18next';
import { useLocation, useNavigate } from 'react-router-dom';
import { API_MODE } from '../api/client';
import { AnsweredRow, AnswerBubble, Bubble, EditButton, EditText, LoadingBubble, LoosenCard, NoPlanNotice, PlanFailed, PlanReadyCard, QuestionCard, SaveNote } from '../components/chat';
import { BrandHeader } from '../components/Header';
import { appView } from '../platform';
import { StartPointCard, StartPointRow } from '../components/StartPoint';
import { InfoIcon, MicIcon, SendIcon } from '../components/icons';
import { canRetry, errorMessage } from '../lib/errors';
import { unreadAnswer, useSession } from '../state/session';

const SCENARIOS = import.meta.glob('../mocks/scenarios/index.ts');

function ScenarioHint() {
  const { t } = useTranslation();
  const id = new URLSearchParams(window.location.search).get('scenario')?.toUpperCase();
  const [scenario, setScenario] = useState<{ title: string; steps: string[] }>();
  useEffect(() => {
    if (API_MODE !== 'mock' || !id) return;
    Object.values(SCENARIOS)[0]?.().then((m) => setScenario((m as { SCENARIOS: Record<string, { title: string; steps: string[] }> }).SCENARIOS[id]));
  }, [id]);
  if (!scenario) return null;
  return (
    <div className="mt-4 rounded-btn border border-dashed border-border-strong p-3 text-sm text-ink-muted">
      <p className="font-bold">{t('chat.scenario', { id, title: scenario.title })}</p>
      <ol className="mt-1 list-decimal pl-5">{scenario.steps.map((s) => <li key={s}>{s}</li>)}</ol>
    </div>
  );
}

const PLAN_AHEAD_DAYS = 30;
const isoDay = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const addDays = (d: Date, n: number) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);

/** "I need food today", or for the day picked to plan ahead: "tomorrow", else the weekday and date, with the year when
 * it is not this year. The date itself goes with the message as `visit_date`, which the server uses for the search. */
export function foodRequest(t: (k: string, o?: Record<string, string>) => string, lang: string, day: string, now = new Date()): string {
  const ahead = Math.round((new Date(`${day}T12:00`).getTime() - new Date(`${isoDay(now)}T12:00`).getTime()) / 86400000);
  if (ahead <= 0) return t('chat.quick.food_today');
  if (ahead === 1) return t('chat.quick.food_tomorrow');
  const d = new Date(`${day}T12:00`);
  const year = d.getFullYear() !== now.getFullYear() ? { year: 'numeric' as const } : {};
  return t('chat.quick.food_on', { day: d.toLocaleDateString(lang, { weekday: 'long', month: 'long', day: 'numeric', ...year }) });
}

/** Which day the example request is for: today, tomorrow or a date up to a month ahead. */
function DayPicker({ day, onChange }: { day: string; onChange: (day: string) => void }) {
  const { t } = useTranslation();
  const now = new Date(), today = isoDay(now), tomorrow = isoDay(addDays(now, 1));
  const chip = (on: boolean) => `min-h-tap rounded-btn border px-3 font-bold ${on ? 'border-primary bg-primary-soft text-primary' : 'border-border-strong bg-surface text-ink'}`;
  return (
    <fieldset className="mt-4">
      <legend className="text-sm font-bold text-ink-muted">{t('chat.day.label')}</legend>
      <div className="mt-1 flex flex-wrap items-center gap-2">
        <button type="button" aria-pressed={day === today} className={chip(day === today)} onClick={() => onChange(today)}>{t('chat.day.today')}</button>
        <button type="button" aria-pressed={day === tomorrow} className={chip(day === tomorrow)} onClick={() => onChange(tomorrow)}>{t('chat.day.tomorrow')}</button>
        <label className="flex items-center gap-2 text-sm">
          <span className="sr-only">{t('chat.day.pick')}</span>
          <input type="date" value={day} min={today} max={isoDay(addDays(now, PLAN_AHEAD_DAYS))} aria-label={t('chat.day.pick')}
            onChange={(e) => e.target.value && onChange(e.target.value)}
            className={chip(day !== today && day !== tomorrow)} />
        </label>
      </div>
    </fieldset>
  );
}

/** Answers the server keeps on the account (with the health consent) and only checks in later searches. */
const SAVED_FIELDS = ['available_documents', 'eligibility', 'cooking'];

/** Answers the server reads without the model (cooking): changed in place, like a typed answer, never as a new message. */
const IN_PLACE = new Set(['cooking']);

export default function ChatPage() {
  const { t, i18n } = useTranslation();
  const session = useSession();
  const { entries, plan, status, error, progress, openQuestion, sendMessage, answerOption, skip, correct, editMessage, retry, startOver,
    start, setStart } = session;
  const location = useLocation();
  // whether the answers above are saved for next time: only signed in, with the health consent (as the server does)
  const profile = useQuery({ queryKey: ['profile'], queryFn: getProfile, enabled: API_MODE === 'live' && hasAccount(),
    retry: false, staleTime: 60_000 });
  const consents = profile.data?.consents;
  // the home area saved on the account (only with that consent), offered as a starting point
  const home = consents?.location ? profile.data?.location : undefined;
  const qc = useQueryClient();
  const [saving, setSaving] = useState<'busy' | 'failed'>();
  const turnOnSaving = async (): Promise<boolean> => {      // "Save for future use": right here, no trip to the account page
    setSaving('busy');
    try {
      await saveChoices({ storage: true, health: true });
      await qc.invalidateQueries({ queryKey: ['profile'] });
      setSaving(undefined);
      return true;
    } catch {
      setSaving('failed');
      return false;
    }
  };
  const savingOn = !!consents && consents.storage && consents.health;
  // multi-select questions get the button next to Done (saves and sends); single ones under the answers (saves only)
  const saveNote = (multi?: boolean) => !consents ? undefined : <SaveNote on={savingOn} busy={saving === 'busy'}
    failed={saving === 'failed'} onSave={multi ? undefined : () => void turnOnSaving()} />;
  const navigate = useNavigate();
  const [text, setText] = useState('');
  const [editing, setEditing] = useState<string>();
  const [voiceHint, setVoiceHint] = useState(false);
  // the phone app keeps the space under the message box for the conversation: the privacy hint shows while typing
  const app = appView();
  const [typing, setTyping] = useState(false);
  const [day, setDay] = useState(() => isoDay(new Date()));
  const [editingStart, setEditingStart] = useState(false);
  // live mode asks where the person starts only when a food search needs it (the server's "start" question; nutrition
  // questions never do); until it is set, nothing else can be sent
  const needsStart = API_MODE === 'live' && !start && openQuestion?.question.id === 'start';
  const end = useRef<HTMLDivElement>(null);
  const pending = status === 'pending';
  const failed = status === 'error';

  // "Listed places don't work for me" on the plan: ask which answer to loosen
  const [loosen, setLoosen] = useState(false);
  const wantsLoosen = (location.state as { loosen?: boolean } | null)?.loosen;
  useEffect(() => {
    if (!wantsLoosen) return;
    setLoosen(true);
    navigate({ pathname: location.pathname, search: location.search }, { replace: true, state: null });
  }, [wantsLoosen]); // eslint-disable-line react-hooks/exhaustive-deps
  const openEditor = (id: string) => {
    setLoosen(false);
    if (id === 'start') setEditingStart(true); else setEditing(id);
    // after the log scrolls to its end: bring the answer being changed into view
    setTimeout(() => document.getElementById(id === 'start' ? 'start-point' : `entry-${id}`)?.scrollIntoView?.({ block: 'center' }), 0);
  };

  const reopen = (location.state as { reopen?: string } | null)?.reopen;
  useEffect(() => {
    if (!reopen) return;
    const hit = [...entries].reverse().find((e) => e.type === 'question' && e.question.id === reopen && e.answer);
    if (hit) setEditing(hit.id);
    navigate({ pathname: location.pathname, search: location.search }, { replace: true, state: null });
  }, [reopen]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { end.current?.scrollIntoView?.({ block: 'end' }); }, [entries.length, status, editing]);

  useEffect(() => {
    if (!voiceHint) return undefined;
    const id = setTimeout(() => setVoiceHint(false), 2500);
    return () => clearTimeout(id);
  }, [voiceHint]);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const value = text.trim();
    if (!value || pending) return;
    sendMessage(value);
    setText('');
  };

  const latestPlan = entries.reduce((acc, e, i) => (e.type === 'plan' ? i : acc), -1);
  const latestForQuestion = (qid: string, index: number) =>
    !entries.some((e, i) => i > index && e.type === 'question' && e.question.id === qid);
  const quick = API_MODE === 'live' ? ['food_today', 'nutrition'] : ['food_today', 'eat_tonight', 'low_sodium'];

  return (
    <>
      <BrandHeader />
      <main className="min-h-0 flex-1 overflow-y-auto px-4 pb-4">
        <h1 className="sr-only">{t('app.name')}</h1>
        {start && (editingStart
          ? <div id="start-point" className="pt-2"><StartPointCard home={home} onSet={(s) => { setEditingStart(false); setStart(s); }} onCancel={() => setEditingStart(false)} /></div>
          : <div id="start-point" className="pt-2"><StartPointRow start={start} disabled={pending} onEdit={() => setEditingStart(true)} /></div>)}
        {entries.length === 0 && (
          <div className="pt-4">
            <h2 className="text-2xl font-bold">{t('chat.heading')}</h2>
            {API_MODE !== 'live' && <p className="mt-2 text-ink-muted">{t('chat.intro')}</p>}
            <p className="mt-3 flex items-start gap-2 rounded-btn border border-border bg-surface p-3 text-sm"><InfoIcon size={18} className="mt-0.5 text-ink-muted" />{t('app.aiNote')}</p>
            {API_MODE === 'live' && <DayPicker day={day} onChange={setDay} />}
            <div className="mt-4 flex flex-col gap-2">
              {quick.map((q) => {
                // the day is chosen above ("Planning for"), so the button just says "I need food"; the message sent adds the day
                const dated = q === 'food_today' && API_MODE === 'live';
                const say = dated ? foodRequest(t, i18n.language, day) : t(`chat.quick.${q}`);
                return (
                  <button key={q} type="button" disabled={pending} onClick={() => sendMessage(say, dated ? day : undefined)}
                    className="min-h-[52px] rounded-btn border border-border-strong bg-surface px-4 text-left font-bold text-primary">
                    {dated ? t('chat.quick.food') : say}</button>
                );
              })}
            </div>
            <ScenarioHint />
            {app && <p className="mt-6 text-center text-sm text-ink-muted">{t('app.disclaimer')}</p>}
          </div>
        )}
        <div role="log" aria-live="polite" aria-label={t('chat.messages')} className="flex flex-col gap-3 pt-2">
          {entries.map((e, i) => {
            if (e.type === 'user') {
              if (editing === e.id) return (
                <EditText key={e.id} initial={e.text} label={t('chat.yourMessage')} disabled={pending}
                  onSend={(v) => { setEditing(undefined); editMessage(e.id, v); }} onCancel={() => setEditing(undefined)} />
              );
              return (
                <div key={e.id} className="flex items-center justify-end gap-1">
                  {!pending && e.turn !== undefined && <EditButton label={t('chat.editMessage')} onClick={() => setEditing(e.id)} />}
                  <Bubble role="user">{e.text}{e.edited && <span className="ml-2 text-sm opacity-80">{t('chat.corrected')}</span>}</Bubble>
                </div>
              );
            }
            if (e.type === 'answer') return <AnswerBubble key={e.id} answer={e.answer} disabled={pending} onFollowUp={sendMessage} />;
            if (e.type === 'no_plan') return <NoPlanNotice key={e.id} reason={e.reason} details={e.details} why={e.why} onStartOver={startOver}
              farther={i === entries.length - 1 && !pending ? e.farther : undefined} onFarther={() => sendMessage(t('chat.why.fartherMessage'))} />;
            if (e.type === 'plan') return (
              <PlanReadyCard key={e.id} entry={e} latest={i === latestPlan && !failed && !!plan} grey={failed || !plan} linked={!!plan} onStartOver={startOver} />
            );
            if (!e.answer && e.question.id === 'start') return start ? null : <div key={e.id}><StartPointCard home={home} onSet={setStart} /></div>;
            if (!e.answer) return (
              <QuestionCard key={e.id} question={e.question} disabled={pending} onOption={(o) => answerOption(e.question, o)} onSkip={() => skip(e.question)}
                note={SAVED_FIELDS.some((f) => e.question.fields?.includes(f)) ? saveNote(e.question.multi) : undefined}
                saving={saving === 'busy'}
                onSave={consents && !savingOn && SAVED_FIELDS.some((f) => e.question.fields?.includes(f))
                  ? (o) => void turnOnSaving().then((ok) => { if (ok) answerOption(e.question, o); }) : undefined} />
            );
            const latest = latestForQuestion(e.question.id, i);
            return (
              <div key={e.id} id={`entry-${e.id}`}><AnsweredRow question={e.question} answer={e.answer} disabled={pending} unread={unreadAnswer(entries, i)}
                canEdit={!pending && (e.question.options.length > 0 && !e.question.multi && !IN_PLACE.has(e.question.id)
                  ? !openQuestion && latest : e.answer.turn !== undefined)}
                editing={editing === e.id}
                onEdit={() => setEditing(e.id)} onCancel={() => setEditing(undefined)}
                onPick={(o) => { setEditing(undefined); if (IN_PLACE.has(e.question.id)) editMessage(e.id, o.label, false, o.sent); else correct(e.question, o); }}
                onEditText={(v, sent) => { setEditing(undefined); editMessage(e.id, v, false, sent); }} /></div>
            );
          })}
          {loosen && !pending && (
            <LoosenCard start={start?.label} onStart={start ? () => openEditor('start') : undefined} onClose={() => setLoosen(false)}
              answers={entries.flatMap((e) => (e.type === 'question' && e.answer && e.question.id !== 'start'
                && latestForQuestion(e.question.id, entries.indexOf(e)) && (e.answer.turn !== undefined || e.question.options.length > 0)
                ? [{ id: e.id, label: e.question.short_label, text: e.answer.skipped ? t('chat.skipped') : e.answer.text }] : []))}
              onPick={openEditor} />
          )}
          {pending && <LoadingBubble progress={progress} />}
          {failed && <PlanFailed message={errorMessage(error, t)} hasPlan={!!plan} retryable={canRetry(error)} onRetry={retry} onStartOver={startOver} />}
        </div>
        <div ref={end} />
      </main>
      <form className="border-t border-border bg-surface px-3 pt-2 pb-1" onSubmit={submit}>
        <div className="flex items-center gap-2">
          <button type="button" aria-label={t('chat.voice')} onClick={() => setVoiceHint(true)}
            className="flex min-h-tap min-w-tap items-center justify-center rounded-full text-ink-muted hover:bg-neutral-soft"><MicIcon /></button>
          <label htmlFor="chat-input" className="sr-only">{t('chat.inputLabel')}</label>
          <input id="chat-input" value={text} disabled={pending || needsStart} onChange={(e) => setText(e.target.value)} placeholder={t(needsStart ? 'start.inputFirst' : 'chat.inputPlaceholder')}
            aria-describedby="chat-hint" autoComplete="off" onFocus={() => setTyping(true)} onBlur={() => setTyping(false)} className="min-h-tap min-w-0 flex-1 rounded-btn border border-border-strong bg-bg px-3 disabled:opacity-60" />
          <button type="submit" disabled={!text.trim() || pending} aria-label={t('chat.send')}
            className="flex min-h-tap min-w-tap items-center justify-center rounded-full bg-primary text-white disabled:opacity-40"><SendIcon /></button>
        </div>
        <p id="chat-hint" className={`px-1 pt-1 text-sm text-ink-muted ${app && !typing && !voiceHint ? 'sr-only' : ''}`} aria-live="polite">{t(voiceHint ? 'chat.voiceSoon' : 'chat.privacyHint')}</p>
      </form>
    </>
  );
}
