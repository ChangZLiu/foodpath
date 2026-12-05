import { FormEvent, ReactNode, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate } from 'react-router-dom';
import { API_MODE } from '../api/client';
import type { Answer, NoMatchWhy, Option, Question } from '../api/types';
import { formatMiles } from '../lib/geo';
import { searchPreset } from '../lib/mapPreset';
import { useSession } from '../state/session';
import type { Entry } from '../state/session';
import { AlertIcon, HelpIcon, CheckIcon, ChevronIcon, InfoIcon, MapIcon, PencilIcon, PlanIcon, RefreshIcon } from './icons';

export const optionClass = 'min-h-tap rounded-btn border border-border-strong bg-surface px-4 font-bold text-primary disabled:opacity-50';

export function Bubble({ role, children }: { role: 'user' | 'assistant'; children: ReactNode }) {
  return role === 'user'
    ? <div className="flex justify-end"><div className="max-w-[85%] rounded-card rounded-br-md bg-primary px-4 py-2.5 text-white">{children}</div></div>
    : <div className="flex justify-start"><div className="max-w-[90%] rounded-card rounded-bl-md border border-border bg-surface px-4 py-2.5">{children}</div></div>;
}

/** Inline editor for an earlier typed message: sending it redoes the conversation from that point. */
export function EditText({ initial, label, onSend, onCancel, disabled }: {
  initial: string; label: string; onSend: (text: string) => void; onCancel: () => void; disabled: boolean;
}) {
  const { t } = useTranslation();
  const [text, setText] = useState(initial);
  const send = (e: FormEvent) => { e.preventDefault(); if (text.trim()) onSend(text.trim()); };
  return (
    <form onSubmit={send} className="space-y-2 rounded-card border-2 border-primary bg-surface p-3">
      <label htmlFor="edit-text" className="block font-bold">{label}</label>
      <input id="edit-text" value={text} autoFocus autoComplete="off" onChange={(e) => setText(e.target.value)}
        className="min-h-tap w-full rounded-btn border border-border-strong bg-bg px-3" />
      <p className="text-sm text-ink-muted">{t(API_MODE === 'live' ? 'chat.editHint' : 'chat.editHintMock')}</p>
      <div className="flex flex-wrap gap-2">
        <button type="submit" disabled={disabled || !text.trim()} className="min-h-tap rounded-btn bg-primary px-4 font-bold text-white disabled:opacity-50">{t('chat.editSend')}</button>
        <button type="button" onClick={onCancel} className="min-h-tap rounded-btn px-4 text-ink-muted underline">{t('chat.cancel')}</button>
      </div>
    </form>
  );
}

export function EditButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button type="button" aria-label={label} onClick={onClick}
      className="flex min-h-tap min-w-tap shrink-0 items-center justify-center rounded-full text-ink-muted hover:bg-surface"><PencilIcon size={18} /></button>
  );
}

export function WhyChip({ why }: { why: string }) {
  const { t } = useTranslation();
  return (
    <p className="mt-2 inline-flex items-start gap-1.5 rounded-[999px] bg-info-soft px-3 py-1.5 text-sm text-info">
      <InfoIcon size={18} className="mt-px" />
      <span><span className="font-bold">{t('chat.whyAsking')}</span>{why}</span>
    </p>
  );
}

/** After "Listed places don't work for me": the answers that narrow the search, each one tap away from its editor. A
 * loosened answer re-runs the search with everything else kept. */
export function LoosenCard({ answers, start, onPick, onStart, onClose }: {
  answers: { id: string; label: string; text: string }[]; start?: string; onPick: (id: string) => void; onStart?: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const chip = 'flex min-h-tap w-full items-center gap-2 rounded-btn border border-border-strong bg-surface px-3 py-1 text-left text-sm';
  return (
    <section aria-labelledby="loosen-title" className="space-y-2 rounded-card border-2 border-primary bg-primary-soft p-3">
      <h2 id="loosen-title" className="font-bold">{t('chat.loosen.title')}</h2>
      <p className="text-sm">{t('chat.loosen.body')}</p>
      <ul className="space-y-2">
        {onStart && start && (
          <li><button type="button" onClick={onStart} className={chip}>
            <span className="text-ink-muted">{t('chat.loosen.start')}</span><span className="font-bold">{start}</span>
            <span className="flex-1" /><PencilIcon size={18} className="text-primary" />
          </button></li>
        )}
        {answers.map((a) => (
          <li key={a.id}><button type="button" onClick={() => onPick(a.id)} className={chip}>
            <span className="text-ink-muted">{a.label}</span><span className="font-bold">{a.text}</span>
            <span className="flex-1" /><PencilIcon size={18} className="text-primary" /><span className="sr-only">{t('chat.loosen.change')}</span>
          </button></li>
        ))}
      </ul>
      <button type="button" onClick={onClose} className="min-h-tap rounded-btn px-2 text-ink-muted underline">{t('chat.loosen.close')}</button>
    </section>
  );
}

/** The answer options of a multi-choice question, as one string ("Walking, Bus or train"); "Not sure" stands alone. */
const ALONE = new Set(['unsure']);
const joinLabels = (labels: string[]) => labels.join(', ');

/** Tap every option that applies, then Done. An option that stands alone ("Not sure") is sent at once. `initial`: the
 * answer being changed. */
/** `onSave`: with saving off, "Save for future use" next to Done: turns saving on and sends the picks, in one tap. */
function MultiPick({ question, disabled, initial = '', onDone, onSave, saving }: {
  question: Question; disabled: boolean; initial?: string; onDone: (o: Option) => void; onSave?: (o: Option) => void; saving?: boolean;
}) {
  const { t } = useTranslation();
  const said = initial.split(/[;,]/).map((x) => x.trim());
  const [picked, setPicked] = useState<string[]>(question.options.filter((o) => !ALONE.has(o.id) && said.includes(o.label)).map((o) => o.id));
  // grouped chips (documents, situation): each group is answered on its own, and its "None" chip stands alone in it
  const groups = [...new Set(question.options.map((o) => o.group ?? ''))];
  const inGroup = (g: string) => question.options.filter((o) => (o.group ?? '') === g);
  const isNone = (o: Option) => o.id.startsWith('none_');
  const toggle = (o: Option) => setPicked((p) => {
    if (p.includes(o.id)) return p.filter((x) => x !== o.id);
    const group = inGroup(o.group ?? '').map((x) => x.id);
    return [...p.filter((x) => !group.includes(x) || (!isNone(o) && !question.options.find((y) => y.id === x && isNone(y)))), o.id];
  });
  const chosen = (g: string) => inGroup(g).filter((o) => picked.includes(o.id));
  const ready = groups.every((g) => chosen(g).length > 0);
  const join = (f: (o: Option) => string) => groups.map((g) => joinLabels(chosen(g).map(f))).join('; ');
  const answer = (): Option => ({ id: picked.join(','), label: join((o) => o.label), sent: join((o) => o.sent ?? o.label) });
  const chip = (o: Option) => ALONE.has(o.id) ? (
    <button key={o.id} type="button" disabled={disabled} onClick={() => onDone(o)} className={optionClass}>{o.label}</button>
  ) : (
    <button key={o.id} type="button" disabled={disabled} aria-pressed={picked.includes(o.id)} onClick={() => toggle(o)}
      className={`${optionClass} ${picked.includes(o.id) ? '!border-primary !bg-primary !text-white' : ''}`}>
      {picked.includes(o.id) && <CheckIcon size={16} bold className="mr-1 inline" aria-hidden="true" />}{o.label}
    </button>
  );
  return (
    <div className="space-y-2">
      {groups.map((g) => g ? (
        <fieldset key={g}>
          <legend className="text-sm font-bold">{t(`chat.group.${g}`)}</legend>
          <div className="mt-1 flex flex-wrap gap-2">{inGroup(g).map(chip)}</div>
        </fieldset>
      ) : <div key="all" className="flex flex-wrap gap-2">{inGroup(g).map(chip)}</div>)}
      <div className="flex flex-wrap gap-2">
        <button type="button" disabled={disabled || !ready || saving} onClick={() => onDone(answer())}
          className="min-h-tap rounded-btn bg-primary px-4 font-bold text-white disabled:opacity-50">{t('chat.done')}</button>
        {onSave && (
          <button type="button" disabled={disabled || !ready || saving} onClick={() => onSave(answer())}
            className="min-h-tap rounded-btn border-2 border-primary bg-surface px-4 font-bold text-primary disabled:opacity-50">
            {t(saving ? 'account.saving' : 'chat.saveNote.button')}
          </button>
        )}
      </div>
    </div>
  );
}

/** `note`: under the answers, e.g. that they are saved so the person answers only once (or a button to save them). */
export function SaveNote({ on, busy, failed, onSave }: { on: boolean; busy: boolean; failed: boolean; onSave?: () => void }) {
  const { t } = useTranslation();
  if (on) return <p className="flex items-start gap-1.5 pl-1 text-sm text-ink-muted"><InfoIcon size={16} className="mt-0.5 shrink-0" />{t('chat.saveNote.on')}</p>;
  return (
    <div className="flex flex-wrap items-center gap-2 pl-1 text-sm text-ink-muted">
      <span className="flex items-start gap-1.5"><InfoIcon size={16} className="mt-0.5 shrink-0" />{t('chat.saveNote.off')}</span>
      {onSave && (
        <button type="button" disabled={busy} onClick={onSave}
          className="min-h-tap rounded-btn border border-primary px-3 font-bold text-primary disabled:opacity-60">
          {t(busy ? 'account.saving' : 'chat.saveNote.button')}
        </button>
      )}
      {failed && <span role="alert" className="text-warn">{t('consent.error')}</span>}
    </div>
  );
}

/** `note`: a line under the answers, e.g. that they are saved so the person answers only once. */
export function QuestionCard({ question, disabled, onOption, onSkip, note, onSave, saving }: {
  question: Question; disabled: boolean; onOption: (o: Option) => void; onSkip: () => void; note?: ReactNode;
  onSave?: (o: Option) => void; saving?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <div className="space-y-2">
      <Bubble role="assistant">
        <p className="whitespace-pre-line font-bold">{question.text}</p>
        {question.why && <WhyChip why={question.why} />}
      </Bubble>
      {question.multi && <p className="pl-1 text-sm text-ink-muted">{t('chat.pickAll')}</p>}
      {question.multi && <div className="pl-1"><MultiPick question={question} disabled={disabled} onDone={onOption} onSave={onSave} saving={saving} /></div>}
      {note}
      {!question.multi && (question.options.length > 0 || question.skippable) && (
        <div className="flex flex-wrap gap-2 pl-1">
          {question.options.map((o) => (
            <button key={o.id} type="button" disabled={disabled} onClick={() => onOption(o)} className={optionClass}>{o.label}</button>
          ))}
          {question.skippable && (
            <button type="button" disabled={disabled} onClick={onSkip} className="min-h-tap rounded-btn px-4 text-ink-muted underline underline-offset-2 disabled:opacity-50">{t('chat.skip')}</button>
          )}
        </div>
      )}
      {question.allow_free_text && <p className="pl-1 text-sm text-ink-muted">{t(question.options.length ? 'chat.orType' : 'chat.typeAnswer')}</p>}
    </div>
  );
}

/** `unread`: the next question asked this again because the answer could not be read, so it gets no check mark. */
export function AnsweredRow({ question, answer, canEdit, editing, onEdit, onPick, onCancel, onEditText, disabled, unread }: {
  question: Question; answer: NonNullable<Extract<Entry, { type: 'question' }>['answer']>; canEdit: boolean; editing: boolean;
  unread?: boolean;
  onEdit: () => void; onPick: (o: Option) => void; onCancel: () => void; disabled: boolean;
  onEditText?: (text: string, engineText?: string) => void;
}) {
  const { t } = useTranslation();
  if (editing && question.multi && onEditText) return (
    <div className="space-y-2 rounded-card border-2 border-primary bg-surface p-3">
      <p className="whitespace-pre-line font-bold">{question.text}</p>
      <p className="text-sm text-ink-muted">{t('chat.pickAll')}</p>
      <MultiPick question={question} disabled={disabled} initial={answer.skipped ? '' : answer.text} onDone={(o) => onEditText(o.label, o.sent)} />
      <button type="button" onClick={onCancel} className="min-h-tap rounded-btn px-4 text-ink-muted underline">{t('chat.cancel')}</button>
    </div>
  );
  if (editing && !question.options.length && onEditText) return (
    <EditText initial={answer.skipped ? '' : answer.text} label={question.short_label || t('chat.yourAnswer')} disabled={disabled}
      onSend={onEditText} onCancel={onCancel} />
  );
  if (editing) return (
    <div className="space-y-2 rounded-card border-2 border-primary bg-surface p-3">
      <p className="whitespace-pre-line font-bold">{question.text}</p>
      {question.why && <WhyChip why={question.why} />}
      <p className="text-sm text-ink-muted">{t('chat.pickNew')}</p>
      <div className="flex flex-wrap gap-2">
        {question.options.map((o) => <button key={o.id} type="button" disabled={disabled} onClick={() => onPick(o)} className={optionClass}>{o.label}</button>)}
        <button type="button" onClick={onCancel} className="min-h-tap rounded-btn px-4 text-ink-muted underline">{t('chat.cancel')}</button>
      </div>
    </div>
  );
  return (
    <div className={`flex items-center gap-2 rounded-btn py-1 pl-3 pr-1 text-sm ${unread ? 'bg-warn-soft' : 'bg-neutral-soft'} ${canEdit ? '' : 'min-h-tap'}`}>
      {unread ? <AlertIcon size={18} bold className="shrink-0 text-warn" aria-hidden="true" />
        : answer.skipped ? <span className="h-[18px] w-[18px] shrink-0" aria-hidden="true" /> : <CheckIcon size={18} bold className="text-primary" />}
      <span className="text-ink-muted">{question.short_label}</span>
      {answer.skipped ? <span className="italic text-ink-muted">{t('chat.skipped')}</span> : <span className="font-bold">{answer.text}</span>}
      {unread && <span className="font-bold text-warn">{t('chat.notUnderstood')}</span>}
      {answer.corrected && <span className="text-ink-muted">{t('chat.corrected')}</span>}
      <span className="flex-1" />
      {canEdit && (
        <button type="button" aria-label={t('chat.change', { label: question.short_label })} onClick={onEdit}
          className="flex min-h-tap min-w-tap items-center justify-center rounded-full text-ink-muted hover:bg-surface"><PencilIcon size={18} /></button>
      )}
    </div>
  );
}

/** What a nutrition answer checked the food against, and a way to check it against something else instead (the reply
 * the server reads: "Check it for … instead"). */
function CheckedAgainst({ answer, disabled, onSend }: { answer: Answer; disabled: boolean; onSend: (text: string) => void }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  if (!answer.condition_options?.length) return null;
  const none = !answer.conditions?.length;     // a general list: offer to tailor it
  return (
    <div className="pl-1 text-sm">
      <p className="flex flex-wrap items-center gap-x-2">
        <span className="text-ink-muted">{t(none ? 'chat.checked.untailored' : 'chat.checked.label')}</span>
        {!none && <span className="font-bold">{answer.conditions!.map((c) => c.label).join(', ')}</span>}
        <button type="button" disabled={disabled} aria-expanded={open} onClick={() => setOpen(!open)}
          className="inline-flex min-h-tap items-center gap-1 px-1 font-bold text-primary"><PencilIcon size={16} />{t(none ? 'chat.checked.tailor' : 'chat.checked.change')}</button>
      </p>
      {open && (
        <div className="mt-1 flex flex-wrap gap-2">
          {(answer.condition_options ?? []).map((o) => (
            <button key={o.id} type="button" disabled={disabled} className={optionClass}
              onClick={() => { setOpen(false); onSend(t(o.id === 'none' ? 'chat.checked.none' : 'chat.checked.instead', { label: o.label })); }}>{o.label}</button>
          ))}
        </div>
      )}
    </div>
  );
}

/** The standing warning that goes with every nutrition answer, shown only when asked for. */
function AnswerNote({ note }: { note: string }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  return (
    <div className="shrink-0">
      <button type="button" aria-expanded={open} aria-label={t('chat.note')} onClick={() => setOpen(!open)}
        className="inline-flex min-h-tap min-w-tap items-center justify-center rounded-full text-ink-muted"><HelpIcon size={20} /></button>
      {open && <p role="note" className="mt-1 max-w-[16rem] rounded-btn border border-border bg-surface p-2 text-sm">{note}</p>}
    </div>
  );
}

function FindFood({ disabled, onSend }: { disabled: boolean; onSend: (text: string) => void }) {
  const { t } = useTranslation();
  return (
    <div className="pl-1"><button type="button" disabled={disabled} className={optionClass} onClick={() => onSend(t('chat.quick.food_today'))}>{t('chat.checked.findFood')}</button></div>
  );
}

export function AnswerBubble({ answer, disabled, onFollowUp }: { answer: Answer; disabled: boolean; onFollowUp: (text: string) => void }) {
  return (
    <div className="space-y-2">
      <div className="flex items-start gap-1">
        <Bubble role="assistant"><p className="whitespace-pre-line">{answer.text}</p></Bubble>
        {answer.note && <AnswerNote note={answer.note} />}
      </div>
      <CheckedAgainst answer={answer} disabled={disabled} onSend={onFollowUp} />
      {answer.lists && <FindFood disabled={disabled} onSend={onFollowUp} />}
      {answer.resume && <p className="pl-1 text-sm text-ink-muted">{answer.resume}</p>}
      {!!answer.follow_ups?.length && (
        <div className="flex flex-wrap gap-2 pl-1">
          {answer.follow_ups.map((f) => <button key={f} type="button" disabled={disabled} onClick={() => onFollowUp(f)} className={optionClass}>{f}</button>)}
        </div>
      )}
    </div>
  );
}

export function LoadingBubble({ progress }: { progress?: string }) {
  const { t } = useTranslation();
  const lines = t('chat.loading', { returnObjects: true }) as unknown as string[];
  const [i, setI] = useState(0);
  useEffect(() => {
    if (progress) return undefined;
    const id = setInterval(() => setI((n) => (n + 1) % lines.length), 4000);
    return () => clearInterval(id);
  }, [progress, lines.length]);
  return (
    <Bubble role="assistant">
      <span className="flex items-center gap-3" role="status">
        <span className="flex gap-1" aria-hidden="true">
          {[0, 150, 300].map((d) => <span key={d} className="h-2 w-2 animate-bounce rounded-full bg-primary" style={{ animationDelay: `${d}ms` }} />)}
        </span>
        <span className="text-ink-muted">{progress ?? lines[i]}</span>
      </span>
    </Bubble>
  );
}

const startOverClass = 'inline-flex min-h-tap items-center gap-1.5 rounded-btn px-3 font-bold text-primary';

/** No plan came back: the outcome is unknown, so the plan shows greyed out with a way to try again or start over. */
/** When no plan came out (nothing fit, or the service was busy): the map, filtered by what the person already said. */
export function MapFromSearch() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { record } = useSession();
  const [busy, setBusy] = useState(false);
  const open = async () => {
    setBusy(true);
    try {
      navigate('/map', { state: { preset: await searchPreset(record) } });
    } finally {
      setBusy(false);
    }
  };
  return (
    <button type="button" disabled={busy} onClick={() => void open()}
      className="flex min-h-[52px] w-full items-center justify-center gap-2 rounded-btn bg-primary px-4 font-bold text-white disabled:opacity-60">
      <MapIcon size={18} />{t(busy ? 'chat.mapOpening' : 'chat.seeMap')}
    </button>
  );
}

export function PlanFailed({ message, hasPlan, retryable, onRetry, onStartOver }: {
  message: string; hasPlan: boolean; retryable: boolean; onRetry: () => void; onStartOver: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="space-y-2">
      <Bubble role="assistant"><p role="alert">{message}</p></Bubble>
      <div className="flex min-h-tap items-center gap-3 rounded-card border border-border bg-neutral-soft p-4 text-ink-muted">
        <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-surface"><PlanIcon /></span>
        <span className="min-w-0 flex-1">
          <span className="block font-bold">{t(hasPlan ? 'chat.planStale' : 'chat.planUnknown')}</span>
          <span className="block text-sm">{t(hasPlan ? 'chat.planStaleBody' : 'chat.planUnknownBody')}</span>
        </span>
      </div>
      <MapFromSearch />
      <div className="flex flex-wrap items-center justify-between gap-2 px-1">
        {retryable && (
          <button type="button" onClick={onRetry} className="inline-flex min-h-tap items-center gap-2 rounded-btn border border-border-strong bg-surface px-4 font-bold text-primary">
            <RefreshIcon size={18} />{t('chat.tryAgain')}
          </button>
        )}
        <button type="button" onClick={onStartOver} className={startOverClass}>{t('chat.startOver')}</button>
      </div>
    </div>
  );
}

/** Why one need found nothing: how many places were left after each requirement, and what one change would find. */
function WhyNoMatch({ why }: { why: NoMatchWhy }) {
  const { t } = useTranslation();
  const n = (c: number) => (c >= why.limit ? t('chat.why.orMore', { count: c }) : t('chat.why.places', { count: c }));
  const helps = why.relax.filter((r) => r.count > 0);
  return (
    <details className="mt-2 rounded-btn border border-border bg-surface p-2 text-sm" open>
      <summary className="min-h-tap cursor-pointer font-bold">{t('chat.why.title', { category: why.category })}</summary>
      <ol className="mt-1 space-y-0.5">
        {why.steps.map((s, i) => (
          <li key={s.label} className="flex justify-between gap-3">
            <span>{i > 0 && '+ '}{s.label}</span>
            <span className={`shrink-0 font-bold ${s.count === 0 ? 'text-warn' : ''}`}>{n(s.count)}</span>
          </li>
        ))}
      </ol>
      <p className="mt-2 font-bold">{t('chat.why.relaxTitle')}</p>
      {helps.length
        ? <ul className="mt-1 list-disc space-y-0.5 pl-5">{helps.map((r) => <li key={r.field}>{r.label}: {n(r.count)}</li>)}</ul>
        : <p className="mt-1 text-ink-muted">{t('chat.why.relaxNone')}</p>}
    </details>
  );
}

/** The search ran and nothing fit: no plan to choose, just the reason. Retrying would give the same answer.
 * `farther`/`onFarther`: a match exists farther away than agreed, and one tap looks there. */
export function NoPlanNotice({ reason, details, why = [], farther, onFarther, onStartOver }: {
  reason: string; details: string[]; why?: NoMatchWhy[]; farther?: string; onFarther?: () => void; onStartOver: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="space-y-2">
      <Bubble role="assistant">
        <p className="font-bold">{t('chat.noPlanTitle')}</p>
        <p className="mt-1">{reason}</p>
        {details.length > 0 && <ul className="mt-1 list-disc space-y-0.5 pl-5 text-sm">{details.map((d) => <li key={d}>{d}</li>)}</ul>}
        {why.map((w) => <WhyNoMatch key={w.category} why={w} />)}
      </Bubble>
      {farther && onFarther && (
        <button type="button" onClick={onFarther}
          className="min-h-[52px] w-full rounded-btn border border-border-strong bg-surface px-4 text-left font-bold text-primary">
          {t('chat.why.farther', { where: farther })}
        </button>
      )}
      <MapFromSearch />
      <div className="flex items-center justify-between gap-2 px-1">
        <span className="text-sm text-ink-muted">{t('chat.noPlanHint')}</span>
        <button type="button" onClick={onStartOver} className={`${startOverClass} shrink-0`}><RefreshIcon size={18} />{t('chat.startOver')}</button>
      </div>
    </div>
  );
}

export function PlanReadyCard({ entry, latest, grey, linked, onStartOver }: {
  entry: Extract<Entry, { type: 'plan' }>; latest: boolean; grey: boolean; linked: boolean; onStartOver: () => void;
}) {
  const { t } = useTranslation();
  const { summary } = entry;
  const place = [summary.site, summary.distance_m !== undefined ? formatMiles(summary.distance_m) : undefined].filter(Boolean).join(' · ');
  const style = grey ? 'border border-border bg-neutral-soft text-ink-muted' : `bg-surface ${latest ? 'border-2 border-primary' : 'border border-border opacity-80'}`;
  const body = (
    <>
      <span className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-full ${grey ? 'bg-surface' : 'bg-primary-soft text-primary'}`}><PlanIcon /></span>
      <span className="min-w-0 flex-1">
        <span className={`block text-sm font-bold uppercase tracking-wide ${grey ? '' : 'text-primary'}`}>{t(linked ? 'chat.seePlan' : 'chat.planGone')}</span>
        <span className="block font-bold">{summary.title}</span>
        {place && <span className={`block text-sm ${grey ? '' : 'text-ink-muted'}`}>{place}</span>}
      </span>
    </>
  );
  return (
    <div className="space-y-2">
      <Bubble role="assistant">
        <p>{entry.message ?? t(entry.revised ? 'chat.planRevised' : 'chat.planReady')}</p>
        {entry.revised && entry.changes.length > 0 && (
          <ul className="mt-1 list-disc space-y-0.5 pl-5 text-sm">{entry.changes.map((c) => <li key={c}>{c}</li>)}</ul>
        )}
      </Bubble>
      {linked
        ? <Link to="/plan" className={`flex min-h-tap items-center gap-3 rounded-card p-4 ${style}`}>{body}<ChevronIcon className="text-ink-muted" /></Link>
        : <div className={`flex min-h-tap items-center gap-3 rounded-card p-4 ${style}`}>{body}</div>}
      {latest && (
        <div className="flex items-center justify-between px-1">
          <span className="text-sm text-ink-muted">{t('chat.questionsAsked', { count: summary.questions_asked })}</span>
          <button type="button" onClick={onStartOver} className={startOverClass}><RefreshIcon size={18} />{t('chat.startOver')}</button>
        </div>
      )}
    </div>
  );
}
