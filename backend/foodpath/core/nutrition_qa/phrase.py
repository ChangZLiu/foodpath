"""Answer text (spec "Answer generation and safety"): a template built from the kept facts, optionally re-phrased by one
LLM call. The verdict always comes from code. The phrased answer is used only when it passes the post-check; any failure,
timeout or unavailable model falls back to the template."""
from __future__ import annotations

import asyncio
import json
import re

from foodpath.core.meals.recent import prompt_block
from foodpath.core.models import LLMRequest

from .graph import UNIT, by_condition, tag_phrase
from .text import STOP, tokens
from .types import PrunedGraph, QAKnowledge, Verdict

VERDICT_TEXT = {"good_fit": "a good fit", "not_recommended": "not a good fit", "mixed": "a mixed fit",
                "no_specific_concern": "no specific concern"}
RANK = {"not_recommended": 0, "mixed": 1, "no_specific_concern": 2, "good_fit": 3}
PHRASE_TIMEOUT_S = 8.0
_NUTRIENT_WORDS = {"sodium": "sodium", "salt": "sodium", "salty": "sodium", "sugar": "sugar", "sugary": "sugar", "sweet": "sugar",
                   "carb": "carb", "carbohydrate": "carb", "calorie": "calorie", "calory": "calorie", "kcal": "calorie", "protein": "protein",
                   "fat": "saturated_fat", "saturated": "saturated_fat", "cholesterol": "cholesterol", "fiber": "fiber",
                   "fibre": "fiber", "potassium": "potassium", "phosphorus": "phosphorus", "iron": "iron", "calcium": "calcium",
                   "folate": "folic_acid", "folic": "folic_acid", "vitamin": "vitamin"}


def display(desc: str) -> str:
    """FNDDS name without its 'unspecified' parts: "Rice, white, cooked, NS as to fat" -> "Rice, white, cooked"."""
    out = re.sub(r",?\s*\bNS as to\b.*$", "", desc)
    out = re.sub(r",\s*NFS\b", "", out).strip(" ,")
    return out or desc


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def food_sentences(pruned: PrunedGraph, kb: QAKnowledge, condition_ids: list[str]) -> list[str]:
    """One sentence per condition with a kept tag; one 'no specific concern' sentence for the rest."""
    food = display(pruned.food)     # the FNDDS name, so the person sees what was looked up
    out, quiet = [], []
    groups = by_condition(pruned)
    for c in condition_ids:
        g = groups.get(c)
        if not g:
            quiet.append(kb.requirements[c]["label"])
            continue
        bad = [tag_phrase(t, pruned.tag_evidence[t], kb, only=t.startswith("low_")) for t in g["contradict"]]
        bad += [tag_phrase(t, pruned.tag_evidence[t], kb, unmet=True) for t in g["need"]]
        good = [tag_phrase(t, pruned.tag_evidence[t], kb) for t in g["match"]]
        if g["contradict"]:
            fit = VERDICT_TEXT["mixed" if good else "not_recommended"]
        else:
            fit = "only partly a fit" if g["need"] else VERDICT_TEXT["good_fit"]
        facts = " and ".join(bad) + (", but " if bad and good else "") + " and ".join(good)
        out.append(f"{_cap(food)} is {fit} for {kb.requirements[c]['label']}: it has {facts}.")
    if quiet:
        out.append(f"For {' and '.join(quiet)}, {food} has no specific concern: its nutrients fall between the low and high marks we check.")
    return out


def template(pruned_list: list[PrunedGraph], verdicts: list[Verdict], kb: QAKnowledge, condition_ids: list[str]) -> str:
    parts = []
    for p in pruned_list:
        parts += food_sentences(p, kb, condition_ids)
    if len(pruned_list) == 2:
        a, b = pruned_list
        ra, rb = RANK[verdicts[0]], RANK[verdicts[1]]
        if ra != rb:
            better = a if ra > rb else b
            parts.append(f"Of the two, {display(better.food)} fits better.")
        else:
            parts.append("Neither one fits clearly better by these checks.")
    return " ".join(parts)


# ----- what they already ate (meal history), worked out by the rules -----
def _round(x: float, unit: str) -> float:
    """Shown as "about": sodium 2,134 mg -> 2,100; 486 mg -> 490; grams and kcal to the unit (kcal to 10)."""
    step = 100 if x >= 1000 else 10 if (x >= 100 or unit == "kcal") else 1
    return round(x / step) * step


def history_notes(pruned_list: list[PrunedGraph], kb: QAKnowledge, eaten) -> tuple[list[str], list[str], list[str]]:
    """(sentences, fact lines, numbers the reply must keep) for the nutrients that count against this food for the
    person's conditions (a high tag that contradicts, or a low one it doesn't meet) and that the logged meals since
    yesterday were high in. Example: "You've already had about 2,100 mg of sodium from the meals you logged since
    yesterday, including pizza and ramen." Nothing when no eaten food was high in it (per 100 g, the same high mark)."""
    wanted = []
    for p in pruned_list:
        for g in by_condition(p).values():
            wanted += [t.split("_", 1)[1] for t in g["contradict"] if t.startswith("high_")]
            wanted += [t.split("_", 1)[1] for t in g["need"] if t.startswith("low_")]
    sentences, facts, keep = [], [], []
    for nutrient in dict.fromkeys(wanted):
        th = kb.thresholds.get(nutrient)
        have = [e for e in eaten if isinstance(e.nutrients.get(nutrient), float)]
        if not th or not have:
            continue
        high = [e for e in have if e.grams > 0 and e.nutrients[nutrient] * 100 / e.grams > th["high"]]
        if not high:
            continue
        unit = UNIT.get(th["unit"], th["unit"])
        total = _round(sum(e.nutrients[nutrient] for e in have), unit)
        if total <= 0:
            continue
        top = sorted(high, key=lambda e: -e.nutrients[nutrient])
        names = list(dict.fromkeys(e.food for e in top))[:2]
        amount = f"{total:,.0f} {unit}" + ("" if unit == "kcal" else f" of {th['label']}")
        sentences.append(f"You've already had about {amount} from the meals you logged since yesterday, including "
                         f"{' and '.join(names)}.")
        facts.append(f"h{len(facts) + 1}: (user, already ate since yesterday, {th['label']}) "
                     f"[about {amount} in all from the meals logged, including {' and '.join(names)}]")
        keep.append(f"{total:.0f}")
    return sentences, facts, keep


# ----- the phrasing call -----
SYSTEM = """You turn checked nutrition facts into a short, plain-language reply for a person using a food-assistance app.
Rules:
- At most three short sentences, at a 6th-grade reading level.
- Use only the facts given. Do not add numbers, foods, nutrients, advice or medical claims.
- Do not change the verdict.
- When the person already ate some foods (listed below), take them into account. When a fact (id h1, h2, ...) says how
  much they already had, keep that sentence and its number, and say it in the same reply. Do not judge those foods
  beyond the facts.
- Write in this language: {lang}.
Reply with JSON only: {{"answer": "<your reply>", "facts_used": ["t1", ...]}} listing the fact ids you used."""


def prompt(question: str, verdict: str, facts: list[str], lang: str, draft: str, eaten=()) -> list[dict]:
    """`eaten`: meals/recent.Eaten, what the person ate in the last two days."""
    user = (f"Question: {question}\nVerdict: {verdict}\nFacts:\n" + "\n".join(facts)
            + (f"\n\n{prompt_block(list(eaten))}" if eaten else "")
            + f"\n\nA correct draft you may keep or simplify:\n{draft}")
    return [{"role": "system", "content": SYSTEM.format(lang=lang)}, {"role": "user", "content": user}]


_NUM = re.compile(r"\d+(?:\.\d+)?")


def _numbers(text: str) -> set[str]:
    return {n.rstrip("0").rstrip(".") if "." in n else n for n in _NUM.findall(re.sub(r"(?<=\d),(?=\d{3})", "", text))}


def post_check(raw: str, facts: list[str], fact_ids: list[str], allowed_nodes: set[str], nutrients: set[str],
               required: list[list[str]], index, food_names: list[str] = (), eaten=(), keep=()) -> str | None:
    """The phrased answer when it passes every check, else None (use the template). `eaten` (meals/recent.Eaten): the
    foods the person already ate may be named, with the numbers in their lines (days, times, servings). `keep`: numbers
    the reply must still have (the amount already eaten, history_notes)."""
    eaten_names = [e.food for e in eaten]
    food_names = [*food_names, *eaten_names]
    m = re.search(r"\{.*\}", raw or "", re.S)
    try:
        obj = json.loads(m.group(0)) if m else None
    except ValueError:
        return None
    if not isinstance(obj, dict) or not isinstance(obj.get("answer"), str) or not obj["answer"].strip():
        return None
    answer = obj["answer"].strip()
    used = obj.get("facts_used")
    if not isinstance(used, list) or not used or not set(map(str, used)) <= set(fact_ids):
        return None
    if not _numbers(answer) <= _numbers("\n".join([*facts, *(e.line() for e in eaten)])) | {"100"}:
        return None                                                   # an invented number
    if not set(keep) <= _numbers(answer):
        return None                                                   # dropped what they already ate
    rest = answer
    for name in sorted({n for f in food_names for n in (f, display(f))}, key=len, reverse=True):
        rest = re.sub(re.escape(name), " ", rest, flags=re.I)        # "NS as to fat" in a food's name is not a nutrient
    words = tokens(rest)
    for w in words:
        n = _NUTRIENT_WORDS.get(w)
        if n and n != "vitamin" and n not in nutrients:
            return None                                               # a nutrient the facts do not mention
    allowed = {w for node in [*allowed_nodes, *eaten_names] for w in tokens(node)}
    text = " " + " ".join(words) + " "
    for head in index.head_words:
        if f" {' '.join(tokens(head))} " in text and not set(tokens(head)) <= allowed | STOP:
            return None                                               # a food that is not in the kept graph
    low = answer.lower().replace("-", " ")
    if any(not any(name.lower().replace("-", " ") in low for name in names) for names in required):
        return None                                                   # every condition with a verdict must be named
    return answer


async def phrase(question: str, verdict: str, facts: list[str], lang: str, draft: str, llm, check, eaten=()):
    """(answer text, used_template, LLMResult | None). `check(raw, eaten=...) -> str | None` is the post-check bound to
    this question's graph. `eaten`: what the person ate in the last two days (meals/recent), told to the model. The only
    model call the module makes."""
    if llm is None or not facts:
        return draft, True, None
    req = LLMRequest(role="nutrition_qa", messages=prompt(question, verdict, facts, lang, draft, eaten), max_tokens=220,
                     temperature=0.0, top_p=1.0, purpose="nutrition_qa")
    try:
        res = await asyncio.wait_for(llm.complete(req), timeout=PHRASE_TIMEOUT_S)
    except Exception:          # timeout, throttled, endpoint down: the template is always a valid reply
        return draft, True, False
    answer = check(res.text, eaten=tuple(eaten)) if eaten else check(res.text)
    return (answer, False, res) if answer else (draft, True, res)


# ----- many foods in one call (the plan's pick list, "can I eat A, B, C and D?") -----
SYSTEM_MANY = """You turn checked nutrition facts into short, plain-language replies for a person using a food-assistance
app. There are several foods, each with its own id, verdict and facts. Write one reply per food.
Rules for every reply:
- At most two short sentences, at a 6th-grade reading level.
- Use only that food's facts. Do not add numbers, foods, nutrients, advice or medical claims.
- Do not change the verdict.
- When a fact (id h1, h2, ...) says how much the person already ate, keep that sentence and its number in that reply.
- Write in this language: {lang}.
Reply with JSON only: {{"items": [{{"id": "1", "answer": "<reply>", "facts_used": ["t1", ...]}}, ...]}}"""
MANY_TIMEOUT_S = 15.0


async def phrase_many(jobs: list[tuple], lang: str, llm, eaten=()) -> list[str]:
    """One reply per job (question, verdict, facts, draft, check), worded by one model call. Each reply passes its own
    post-check or falls back to its draft; with no model, or when the call fails, every job keeps its draft."""
    drafts = [j[3] for j in jobs]
    if llm is None or not jobs:
        return drafts
    parts = []
    for i, (question, verdict, facts, draft, _) in enumerate(jobs, 1):
        parts.append(f"[{i}] {question}\nVerdict: {verdict}\nFacts:\n" + "\n".join(facts) + f"\nA correct draft: {draft}")
    user = "\n\n".join(parts) + (f"\n\n{prompt_block(list(eaten))}" if eaten else "")
    req = LLMRequest(role="nutrition_qa", messages=[{"role": "system", "content": SYSTEM_MANY.format(lang=lang)},
                                                    {"role": "user", "content": user}],
                     max_tokens=min(4000, 120 * len(jobs) + 100), temperature=0.0, top_p=1.0, purpose="nutrition_qa_many")
    try:
        res = await asyncio.wait_for(llm.complete(req), timeout=MANY_TIMEOUT_S)
        m = re.search(r"\{.*\}", res.text or "", re.S)
        items = json.loads(m.group(0)).get("items") if m else None
    except Exception:          # noqa: BLE001 - every food keeps its draft
        return drafts
    by_id = {str(it.get("id")): it for it in items or [] if isinstance(it, dict)}
    out = []
    for i, (_, _, _, draft, check) in enumerate(jobs, 1):
        it = by_id.get(str(i))
        raw = json.dumps({"answer": it.get("answer"), "facts_used": it.get("facts_used")}) if it else ""
        answer = (check(raw, eaten=tuple(eaten)) if eaten else check(raw)) if it else None
        out.append(answer or draft)
    return out
