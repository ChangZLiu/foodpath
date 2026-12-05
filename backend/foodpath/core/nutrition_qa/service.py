"""answer_nutrition_question(): the only entry point the chat layer calls (spec pipeline steps 1-8).

At most one LLM call per question (inside phrase.phrase), and none for out-of-scope, general-advice and intro questions,
for questions without a known condition, or when a food must be clarified first."""
from __future__ import annotations

from functools import partial

from foodpath.core import allergy as AL

from . import text as X
from .graph import build_graph, by_condition, category_node, check_suitability, linearize, prune
from .link import link_food
from . import match as MT
from .phrase import display, food_sentences, history_notes, phrase, phrase_many, post_check, template
from .types import FoodLink, QAKnowledge, QAResult


def _finish(answer: str, kb: QAKnowledge, unknown: list[str]) -> str:
    """Unknown conditions are always named; every answer ends with the fixed disclaimer line."""
    if unknown:
        answer += " " + kb.texts["unknown_condition"].format(conditions=" or ".join(unknown))
    return answer.strip() + "\n\n" + kb.texts["disclaimer"]


def _fixed(qtype, text: str, kb: QAKnowledge, unknown=(), **kw) -> QAResult:
    return QAResult(question_type=qtype, verdict=None, answer=_finish(text, kb, list(unknown)), used_template=True,
                    unknown_conditions=list(unknown), sources=kb.sources, **kw)


def _recommend(kb: QAKnowledge, unknown) -> QAResult:
    """No food named: the chat layer answers with recommended / not recommended lists (recommend.build); `answer` is
    what to say without the pantry guide's tables."""
    return QAResult("general_advice", None, _finish(kb.texts["general_advice"], kb, []), True, list(unknown),
                    sources=kb.sources, recommend=True)


async def answer_nutrition_question(question: str, kb: QAKnowledge, conditions: list[str], unknown: list[str],
                                    lang: str = "en", llm=None, chosen: dict | None = None, foods: list[str] | None = None,
                                    mode: str | None = None, eaten=(), allergies=None) -> QAResult:
    """`conditions`: known requirement ids the person stated in this session; `unknown`: labels of stated conditions the
    rules cannot advise on. `chosen`: {mention number: FNDDS code} the person picked after a clarification question.
    `foods`: the food names, already read (conditions.read_conditions spells out typos), instead of the words'.
    `mode`: the kind of question when the message reader decided it ("check" a food | "list" what to eat | "intro");
    the medicine and symptom words still send it to the referral.
    `eaten`: meals/recent.Eaten, what the person ate in the last two days (meal history), for the phrasing call.
    `allergies`: core/allergy.Allergies from the account: an allergy alert (or "no ingredient list") leads the answer
    for each linked food, whatever the conditions; it is written by code, never by the phrasing call."""
    kind = X.question_kind(question)
    if kind != "out_of_scope" and mode:
        kind = {"list": "general", "intro": "intro"}.get(mode, "suitability" if kind in ("general", "intro") else kind)
    if kind == "out_of_scope":
        return QAResult("out_of_scope", None, _finish(kb.texts["referral"], kb, []), True)
    if kind == "intro":
        return _fixed("general_advice", kb.texts["intro"], kb, intro=True)
    found = list(foods) if foods else X.mentions(question, kb, compare=kind == "compare")
    if kind == "general" and not any(link_food(m, kb).resolved or link_food(m, kb).candidates for m in found):
        found = []      # "i feel unhappy recently, what should i eat": the leftover words are not a food
    if not found:
        if kind == "general":
            return _recommend(kb, unknown)
        return _fixed("suitability", kb.texts["no_mention"], kb, unknown)
    if len(found) > 2:   # "can I eat A, B, C and D?": each food answered, none asked about one by one
        return await _answer_many(found, kb, conditions, unknown, lang, llm, eaten, allergies)
    qtype = "comparison" if len(found) == 2 else ("which_nutrients" if kind == "which" else "suitability")
    if kind == "general" and qtype == "suitability" and (mode == "list" or not X.asks_about_a_food(question)):
        return _recommend(kb, unknown)

    # step 2: link foods; an ambiguous one goes back to the person, never guessed
    chosen = chosen or {}
    links: list[FoodLink] = []
    for i, m in enumerate(found):
        link = link_food(m, kb)
        if str(i) in chosen:
            link = FoodLink(m, chosen[str(i)], [], link.category)
        link.slot = i
        links.append(link)
    for link in links:
        if link.resolved is None and not link.candidates:
            return _fixed(qtype, kb.texts["no_food"].format(mention=link.mention), kb, unknown)
    pending = [link for link in links if link.resolved is None]
    if pending:
        return QAResult(qtype, None, kb.texts["clarify_food"], True, list(unknown), needs_clarification=pending,
                        sources=kb.sources)
    descs = [kb.foods[link.resolved].desc for link in links]
    alerts = _allergy_alerts(links, kb, allergies)
    if not conditions:   # step 3: nothing to check against; ask rather than guess a condition
        ask = "" if unknown else kb.texts["no_conditions"].format(food=" and ".join(display(d) for d in descs))
        return _with_alerts(_fixed(qtype, ask, kb, unknown, foods=descs, needs_condition=not unknown), alerts)

    # steps 4-7: graph, prune, verdict, facts
    pruned, verdicts = [], []
    for link in links:
        g = build_graph(link.resolved, conditions, kb, link.category)
        named = [category_node(kb.categories[link.category]["name"])] if link.category else []
        p = prune(g, kb, named)
        pruned.append(p)
        verdicts.append(check_suitability(p.triples))
    facts, ids = [], []
    for p in pruned:
        lines = linearize(p, kb)
        if len(pruned) > 1:       # ids stay unique across the two foods
            k = len(ids)
            lines = [f"t{k + j + 1}:" + ln.split(":", 1)[1] for j, ln in enumerate(lines)]
        facts += lines
        ids += [ln.split(":", 1)[0] for ln in lines]
    draft = template(pruned, verdicts, kb, conditions)
    notes, note_facts, keep = history_notes(pruned, kb, eaten)          # what they already ate, added up by the rules
    if notes:
        draft = " ".join([draft, *notes])
        facts += note_facts
        ids += [ln.split(":", 1)[0] for ln in note_facts]
    verdict = verdicts[0] if len(verdicts) == 1 else ("mixed" if len(set(verdicts)) > 1 else verdicts[0])

    # step 8: one phrasing call, then the post-check
    kept_conditions = {c for p in pruned for c in by_condition(p)}
    allowed = {n for p in pruned for t in p.triples for n in (t.head, t.tail)} | set(found) | {question}
    nutrients = {tag.split("_", 1)[1] for p in pruned for tag in p.tag_evidence}
    required = [[kb.requirements[c]["label"].removeprefix("a "), *kb.requirements[c]["aliases"]] for c in kept_conditions]
    check = partial(post_check, facts=facts, fact_ids=ids, allowed_nodes=allowed, nutrients=nutrients, required=required,
                    index=kb.index, food_names=descs, keep=keep)
    verdict_line = "; ".join(f"{p.food}: {v}" for p, v in zip(pruned, verdicts))
    text, used_template, res = await phrase(question, verdict_line, facts, lang, draft, llm, check, eaten)
    result = QAResult(qtype, verdict, _finish(text, kb, unknown), used_template, list(unknown), foods=descs, sources=kb.sources,
                      llm_calls=0 if res is None else 1, nodes_before=sum(p.nodes_before for p in pruned),
                      nodes_after=sum(p.nodes_after for p in pruned), llm_result=res or None)
    return _with_alerts(result, alerts)


def _allergy_alerts(links, kb: QAKnowledge, allergies) -> list[str]:
    """One line per linked food: its allergy alert, or that its ingredients are not known (only with allergies saved)."""
    if not allergies:
        return []
    out = []
    for link in links:
        name = display(kb.foods[link.resolved].desc)
        hit = AL.check(link.resolved, allergies)
        out.append(AL.alert(name, hit) if hit else ("" if hit.known else AL.unknown(name)))
    return [a for a in out if a]


def _with_alerts(result: QAResult, alerts: list[str]) -> QAResult:
    if alerts:
        result.answer = "\n\n".join([*alerts, result.answer])
        result.allergy_alerts = alerts
    return result


async def _answer_many(found: list[str], kb: QAKnowledge, conditions: list[str], unknown: list[str], lang: str, llm,
                       eaten=(), allergies=None) -> QAResult:
    """Three or more foods: each matched (match.resolve: the word rules, then one model call for the unsure ones), then
    one paragraph each: its allergy alert, then its fit for the conditions (worded by one call, each reply post-checked).
    A name no food fits is said plainly, never guessed."""
    linked, match_res = await MT.resolve(found, kb, llm)
    rows = []          # (name, code or None, draft, job or None)
    for name in found:
        code = linked.get(name)
        if not code:
            rows.append((name, None, f"I couldn't tell which food \u201c{name}\u201d is, so I didn't check it.", None))
            continue
        food = display(kb.foods[code].desc)
        if not conditions:
            rows.append((name, code, "", None))
            continue
        p = prune(build_graph(code, conditions, kb), kb)
        kept = by_condition(p)
        facts = linearize(p, kb)
        draft = " ".join(food_sentences(p, kb, conditions))
        required = [[kb.requirements[c]["label"].removeprefix("a "), *kb.requirements[c]["aliases"]] for c in kept]
        check = partial(post_check, facts=facts, fact_ids=[ln.split(":", 1)[0] for ln in facts],
                        allowed_nodes={n for t in p.triples for n in (t.head, t.tail)} | {name},
                        nutrients={tag.split("_", 1)[1] for tag in p.tag_evidence}, required=required, index=kb.index,
                        food_names=[p.food])
        verdict = check_suitability(p.triples)
        rows.append((name, code, draft, (f"Can I eat {food}?", verdict, facts, draft, check) if kept and facts else None))
    jobs = [r[3] for r in rows if r[3]]
    worded = iter(await phrase_many(jobs, lang, llm, eaten)) if jobs else iter(())
    paragraphs, alerts = [], []
    for name, code, draft, job in rows:
        text = next(worded) if job else draft
        alert = ""
        if code and allergies:
            hit = AL.check(code, allergies)
            alert = AL.alert(display(kb.foods[code].desc), hit) if hit else ("" if hit.known else AL.unknown(display(kb.foods[code].desc)))
        if alert and AL.check(code, allergies):
            alerts.append(alert)
        paragraphs.append(" ".join(x for x in (alert, text) if x) or f"{display(kb.foods[code].desc)}: no allergy or health concern found.")
    descs = [kb.foods[c].desc for _, c, _, _ in rows if c]
    if not conditions and not unknown:
        paragraphs.append(kb.texts["no_conditions"].format(food=", ".join(display(d) for d in descs) or "these foods"))
    answer = _finish("\n\n".join(paragraphs), kb, unknown)
    calls = (1 if match_res else 0) + (1 if jobs and llm is not None else 0)
    return QAResult("suitability", None, answer, not jobs, list(unknown), foods=descs, sources=kb.sources, llm_calls=calls,
                    llm_result=match_res or None, allergy_alerts=alerts, needs_condition=not conditions and not unknown)
