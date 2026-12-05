/** Deterministic conversation engine (design.md §11.3). Replays the whole history on every turn. */
import type { Answer, FeedbackReason, Question, Turn } from '../api/types';

export type Flow = 'lunch' | 'dinner';
export interface Facts {
  canCook?: boolean;
  health: string[];
  healthKnown: boolean;
  hasId?: boolean;
  how: Record<string, string>;
}
export interface Conversation {
  facts: Facts;
  flow?: Flow;
  asked: string[];
  skipped: string[];
  excluded: { site_id: string; reason: FeedbackReason }[];
  otherFeedback: string[];
  answeredCount: number;
  knowledge?: string;
}

const yesNo = [{ id: 'yes', label: 'Yes' }, { id: 'no', label: 'No' }];
export const QUESTIONS: Record<string, Question> = {
  can_cook: { id: 'can_cook', text: 'Can you cook or heat food today?', short_label: 'Can cook today?',
    why: 'If you can cook, a pantry can give you food for several days. If not, a hot meal is better.',
    options: yesNo, allow_free_text: true, skippable: true },
  health: { id: 'health', text: 'Is there a health need I should plan around?', short_label: 'Health needs',
    why: 'Some free meals are high in sugar or salt. This changes which place and food I suggest.',
    options: [{ id: 'diabetes', label: 'Diabetes' }, { id: 'high_bp', label: 'High blood pressure' },
      { id: 'allergy', label: 'Food allergy' }, { id: 'none', label: 'None of these' }],
    allow_free_text: true, skippable: true },
  photo_id: { id: 'photo_id', text: 'Do you have a photo ID with you?', short_label: 'Photo ID?',
    why: "The closest dinner tonight checks ID at the door. Without one, I'll find a place that doesn't.",
    options: yesNo, allow_free_text: true, skippable: true },
};
const FLOWS: Record<Flow, string[]> = { lunch: ['can_cook', 'health'], dinner: ['photo_id'] };

const KNOWLEDGE = /^(what|whats|what's|how|why|is|are|does|do|can)\b.*(mean|is|are|\?)|\bmeaning\b|\bexplain\b/i;
const FOOD_SEEKING = /\b(need food|hungry|eat|meal|food near|find|pantry|groceries|where)\b/i;
export const isKnowledge = (text: string) => KNOWLEDGE.test(text) && !FOOD_SEEKING.test(text);

const HEALTH_PATTERNS: [string, RegExp][] = [
  ['diabetes', /diabet|blood sugar|low[- ]sugar/i], ['high_bp', /blood pressure|hypertension/i],
  ['allergy', /allerg/i], ['low_sodium', /low[- ]sodium|low[- ]salt/i],
];

function addHealth(f: Facts, id: string, how: string) {
  if (!f.health.includes(id)) f.health.push(id);
  f.healthKnown = true;
  f.how[`health:${id}`] = how;
}

function extract(f: Facts, text: string) {
  const how = `said “${text}”`;
  if (/can'?t cook|cannot cook|no kitchen|no stove|no way to (cook|heat)/i.test(text)) { f.canCook = false; f.how.can_cook = how; }
  else if (/can cook|have a (kitchen|stove)/i.test(text)) { f.canCook = true; f.how.can_cook = how; }
  for (const [id, re] of HEALTH_PATTERNS) if (re.test(text)) addHealth(f, id, how);
  if (/\bno (photo )?id\b|don'?t have a?(ny)? ?(photo )?id\b/i.test(text)) { f.hasId = false; f.how.photo_id = how; }
}

const typedYes = /^(y|yes|yeah|yep|sure|i can|i do|s[ií])\b/i;
const typedNo = /^(n|no|nope|nah|can'?t|cannot|i can'?t|i don'?t)\b/i;

function applyYesNo(value: 'yes' | 'no' | undefined, set: (v: boolean) => void) {
  if (value) set(value === 'yes');
}

function applyAnswer(c: Conversation, qid: string, optionId: string | undefined, text: string, correction: boolean) {
  const f = c.facts;
  const how = optionId ? `answered “${text}”` : `said “${text}”`;
  const yn = optionId === 'yes' || typedYes.test(text) ? 'yes' : optionId === 'no' || typedNo.test(text) ? 'no' : undefined;
  c.skipped = c.skipped.filter((q) => q !== qid);
  if (qid === 'can_cook') applyYesNo(yn, (v) => { f.canCook = v; f.how.can_cook = how; });
  if (qid === 'photo_id') applyYesNo(yn, (v) => { f.hasId = v; f.how.photo_id = how; });
  if (qid === 'health') {
    if (correction) f.health = [];
    f.healthKnown = true;
    if (optionId && optionId !== 'none') addHealth(f, optionId, how);
    else if (!optionId) for (const [id, re] of HEALTH_PATTERNS) if (re.test(text)) addHealth(f, id, how);
  }
  if (!optionId) extract(f, text);
}

export function readConversation(history: Turn[], turn: Turn): Conversation {
  const c: Conversation = {
    facts: { health: [], healthKnown: false, how: {} }, asked: [], skipped: [], excluded: [], otherFeedback: [], answeredCount: 0,
  };
  let pending: string | undefined;
  for (const t of [...history, turn]) {
    if (t.role === 'assistant') {
      pending = t.question_id;
      if (t.question_id && !c.asked.includes(t.question_id)) c.asked.push(t.question_id);
      continue;
    }
    const text = t.text ?? '';
    switch (t.kind) {
      case 'option':
        if (t.question_id) { applyAnswer(c, t.question_id, t.option_id, text, false); c.answeredCount += 1; }
        pending = undefined;
        break;
      case 'correction':
        if (t.question_id) {
          applyAnswer(c, t.question_id, t.option_id, text, true);
        }
        pending = undefined;
        break;
      case 'skip':
        if (t.question_id) { c.skipped.push(t.question_id); c.answeredCount += 1; }
        pending = undefined;
        break;
      case 'feedback':
        if (t.feedback?.reason === 'other') c.otherFeedback.push(t.feedback.note || text);
        else if (t.feedback) c.excluded.push({ site_id: t.feedback.site_id, reason: t.feedback.reason });
        break;
      default:
        if (pending) {
          applyAnswer(c, pending, undefined, text, false);
          c.answeredCount += 1;
          pending = undefined;
        } else if (isKnowledge(text)) {
          if (t === turn) c.knowledge = text;
        } else {
          extract(c.facts, text);
          if (/tonight|dinner|evening|supper/i.test(text)) c.flow = 'dinner';
          else c.flow = c.flow ?? 'lunch';
        }
    }
  }
  return c;
}

const known = (c: Conversation, q: string) => (q === 'can_cook' ? c.facts.canCook !== undefined
  : q === 'health' ? c.facts.healthKnown : c.facts.hasId !== undefined);

export function nextQuestion(c: Conversation): Question | undefined {
  const id = FLOWS[c.flow ?? 'lunch'].find((q) => !known(c, q) && !c.skipped.includes(q) && !c.asked.includes(q));
  return id ? QUESTIONS[id] : undefined;
}

export function knowledgeAnswer(text: string): Answer {
  if (/sodium|salt/i.test(text)) return {
    text: '“Low sodium” means 140 mg of sodium or less per serving. Sodium mostly comes from salt. Eating less can help keep blood pressure down. On a label, 5% Daily Value or less is low; 20% or more is high.',
    sources: [
      { name: 'U.S. FDA: Sodium in your diet', url: 'https://www.fda.gov/food/nutrition-education-resources-materials/sodium-your-diet' },
      { name: 'American Heart Association', url: 'https://www.heart.org/en/healthy-living/healthy-eating/eat-smart/sodium' },
    ],
    follow_ups: ['Find low-sodium meals near me'],
  };
  if (/sugar|diabet|carb/i.test(text)) return {
    text: '“Low sugar” usually means a food has little added sugar. On a label, 5% Daily Value or less of added sugars is low; 20% or more is high. Whole foods like vegetables, beans and whole grains are good choices.',
    sources: [
      { name: 'CDC: Diabetes meal planning', url: 'https://www.cdc.gov/diabetes/healthy-eating/diabetes-meal-planning.html' },
      { name: 'U.S. FDA: Added sugars', url: 'https://www.fda.gov/food/nutrition-facts-label/added-sugars-nutrition-facts-label' },
    ],
    follow_ups: ['Find low-sugar meals near me'],
  };
  return {
    text: "I couldn't find a reliable answer to that. I can help you find food near you, or you can look at MyPlate for general nutrition advice.",
    sources: [{ name: 'MyPlate (USDA)', url: 'https://www.myplate.gov/' }],
    follow_ups: ['I need food today'],
  };
}
