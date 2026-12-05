"""Pick list: which of the foods a place lists to take, for this person (the plan's "what to take" checklist).

Each listed food goes through the same steps as a "Can I eat this?" answer: linked to FNDDS (link.py; an unclear name
falls back to its pantry category, never a guess), the per-food graph built and pruned to the food -> nutrient tag ->
condition paths, and the NGQA-rule verdict (graph.py). The verdict decides the group:

    allergy   its standard recipe shows one of the person's allergies (core/allergy): listed first, with the reason
    take      a good fit for every condition, or nothing in it bears on them (or no conditions are known)
    pick      only partly a fit, or mixed: look for the version that fits (low sodium, in juice, ...)
    go_easy   works against a condition
    skip      needs cooking and the person can't cook
    unchecked a food that is not in our data: listed, no advice

The sentence shown with each food is the template from the graph facts, re-phrased by one model call per food when the
phrasing passes the nutrition answers' post-check (no new numbers, foods or nutrients; names each condition); any
failure keeps the template. Nothing here is stored outside the plan's encrypted guide."""
from __future__ import annotations

import re
from functools import partial

from foodpath.core import allergy as AL
from foodpath.core.engine import guide as GD

from .graph import build_graph, by_condition, category_node, check_suitability, linearize, prune
from .link import link_food
from . import match as MT
from .phrase import display, food_sentences, history_notes, phrase_many, post_check
from .text import stated_conditions
from .types import QAKnowledge

MAX_FOODS = 40          # foods checked per pantry list (all are checked; reasons are worded in one call)
GROUPS = ("allergy", "take", "pick", "go_easy", "skip", "unchecked")
# what a place lists that is not a food to judge: services, boxes, household goods
NOT_FOOD = re.compile(r"\b(?:meal|meals|box|boxes|baskets?|groceries|grocery|items?|products?|benefits?|ebt|snap|wic|vouchers?|"
                      r"ingredients|commodities|non-?perishables|perishables|produce|"
                      r"card|household|personal|paper|clothing|essentials|medicine|staples|goods|food|foods|selections?|"
                      r"help|costs?|drinks and snacks)\b", re.I)
# pantry wording that FNDDS names differently ("cereal" at a pantry is the boxed kind, not hot cereal)
PANTRY_WORDS = {"cereal": "cereal, ready-to-eat", "powdered milk": "milk, dry", "mac n' cheese": "macaroni or noodles with cheese",
                "mac and cheese": "macaroni or noodles with cheese", "spaghettios": "spaghetti with meat sauce, canned",
                "jello": "gelatin dessert", "jell-o": "gelatin dessert", "donut": "doughnut", "donuts": "doughnut",
                "apple sauce": "applesauce", "mayo": "mayonnaise", "small mayo": "mayonnaise", "lunch meat": "luncheon meat",
                "lunchmeat": "luncheon meat", "deli meat": "luncheon meat", "juice": "fruit juice", "juices": "fruit juice",
                "dry pasta": "pasta", "dry spaghetti": "pasta", "spaghetti": "pasta", "macaroni": "pasta",
                "egg noodles": "noodles", "instant potatoes": "potato"}
VERDICT_GROUP = {"good_fit": "take", "mixed": "pick", "not_recommended": "go_easy"}


def _mention(food: str) -> str:
    """The name to look up: without sizes and notes in brackets, the first of "a / b" or "a or b"."""
    m = re.sub(r"\([^)]*\)", " ", food).strip().lower()
    m = re.split(r"\s*/\s*|\s+or\s+", m)[0].strip(" ,.")
    return PANTRY_WORDS.get(m, m)


def condition_ids(texts: list[str], known: list[str], kb: QAKnowledge) -> list[str]:
    """The rules' condition ids from the profile's words ("high blood pressure") plus those confirmed in the chat."""
    from_profile, _ = stated_conditions([t.replace("_", " ") for t in texts], kb)     # account tags: "high_blood_pressure"
    return [c for c in dict.fromkeys(list(known) + from_profile) if c in kb.requirements]


def _cooks(code: str | None, category: str | None, kb: QAKnowledge, tables) -> bool:
    """The food needs cooking (dry pasta, raw rice): its pantry category says so."""
    cid = category or (kb.foods[code].category if code else None)
    cat = next((c for c in tables.categories if c["id"] == cid), None) if tables and cid else None
    return bool(cat and "needs_cooking" in cat.get("attrs", []))


def score(foods: list[str], conditions: list[str], kb: QAKnowledge, tables=None, no_kitchen: bool = False,
          eaten=(), linked: dict | None = None) -> list[dict]:
    """One entry per listed food: {"food", "group", "matched", "draft", "facts", "check"} (facts and check for the
    phrasing call; dropped before the plan is sent). `eaten` (meals/recent.Eaten): what they already ate, added up for
    the nutrients that count against a food (phrase.history_notes). `linked` (match.resolve): name -> FNDDS code chosen
    for unsure names (None: no food fits, so not checked); names not in it keep the word rules' match."""
    out = []
    for food in foods[:MAX_FOODS]:
        if NOT_FOOD.search(re.sub(r"\([^)]*\)", " ", food)):
            continue
        link = link_food(_mention(food), kb)
        code = linked.get(_mention(food), link.resolved) if linked is not None else link.resolved
        if link.resolved is None and link.category:          # "canned vegetables": the category's curated foods decide together
            out.append(_category_entry(food, link.category, conditions, kb, tables, no_kitchen))
            continue
        entry = {"food": food, "matched": display(kb.foods[code].desc) if code else None, "group": "unchecked", "draft": "",
                 "facts": [], "check": None, "code": code}
        if no_kitchen and _cooks(code, link.category, kb, tables):
            entry.update(group="skip", draft=f"{_cap(food)} needs cooking, so it's left out for you today.")
            out.append(entry)
            continue
        if code is None:
            out.append(entry)
            continue
        if not conditions:
            entry["group"] = "take"
            out.append(entry)
            continue
        g = build_graph(code, conditions, kb, link.category)
        named = [category_node(kb.categories[link.category]["name"])] if link.category else []
        p = prune(g, kb, named)
        verdict = check_suitability(p.triples)
        kept = by_condition(p)
        group = VERDICT_GROUP.get(verdict) or ("pick" if any(v["need"] for v in kept.values()) else "take")
        facts = linearize(p, kb)
        notes, note_facts, keep = history_notes([p], kb, eaten) if kept else ([], [], [])
        facts += note_facts
        nutrients = {tag.split("_", 1)[1] for tag in p.tag_evidence}
        required = [[kb.requirements[c]["label"].removeprefix("a "), *kb.requirements[c]["aliases"]] for c in kept]
        allowed = {n for t in p.triples for n in (t.head, t.tail)} | {food, _mention(food)}
        check = partial(post_check, facts=facts, fact_ids=[ln.split(":", 1)[0] for ln in facts], allowed_nodes=allowed,
                        nutrients=nutrients, required=required, index=kb.index, food_names=[p.food], keep=keep)
        draft = " ".join([*food_sentences(p, kb, [c for c in conditions if c in kept]), *notes]) if kept else ""
        entry.update(group=group, draft=draft, facts=facts if kept else [], check=check, verdict=verdict)
        out.append(entry)
    return out


def _category_entry(food: str, cid: str, conditions: list[str], kb: QAKnowledge, tables, no_kitchen: bool) -> dict:
    """A category named as a whole: take when all its curated foods fit, pick when only some do (the right version),
    go easy when none does. Template wording only: there is no single food's facts to phrase."""
    entry = {"food": food, "matched": None, "group": "take", "draft": "", "facts": [], "check": None}
    if no_kitchen and _cooks(None, cid, kb, tables):
        return {**entry, "group": "skip", "draft": f"{_cap(food)} needs cooking, so it's left out for you today."}
    codes = [c for c in kb.categories[cid].get("examples") or kb.categories[cid]["codes"][:8] if c in kb.foods]
    if not conditions or not codes:
        return entry if codes else {**entry, "group": "unchecked"}
    verdicts = [check_suitability(prune(build_graph(c, conditions, kb, cid), kb).triples) for c in codes]
    fits = [c for c, v in zip(codes, verdicts) if v in ("good_fit", "no_specific_concern")]
    good = [c for c, v in zip(codes, verdicts) if v == "good_fit"]
    labels = " and ".join(kb.requirements[c]["label"] for c in conditions)
    if len(fits) == len(codes):
        return entry
    if not fits:
        return {**entry, "group": "go_easy", "draft": f"Most {food.lower()} don't fit your {labels} by the checks we use."}
    names = ", ".join(dict.fromkeys(GD._short(kb.foods[c].desc) for c in (good or fits)[:3]))      # "Corn (reduced sodium)"
    return {**entry, "group": "pick", "draft": f"Some {food.lower()} fit your {labels} and some don't. Look for ones like: {names}."}


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


async def pick_list(foods: list[str], conditions: list[str], kb: QAKnowledge, tables=None, no_kitchen: bool = False,
                    lang: str = "en", llm=None, eaten=(), allergies=None) -> dict | None:
    """The plan's pick list for a place's listed foods, or None when it lists none we can judge. `eaten`: what the
    person ate in the last two days (meals/recent.Eaten), for the phrasing calls."""
    names = [_mention(f) for f in foods[:MAX_FOODS] if not NOT_FOOD.search(re.sub(r"\([^)]*\)", " ", f))]
    single = [n for n in names if not (link_food(n, kb).resolved is None and link_food(n, kb).category)]   # categories stay whole
    linked, _ = await MT.resolve(single, kb, llm)          # one call for the names the word rules are unsure of
    entries = score(list(foods), conditions, kb, tables, no_kitchen, eaten, linked)
    if not any(e["group"] != "unchecked" for e in entries):
        return None
    worded = [e for e in entries if e["facts"]]
    texts = await phrase_many([(f"Should I take {e['food']} from the food pantry?", e["verdict"], e["facts"], e["draft"], e["check"])
                               for e in worded], lang, llm, eaten)
    by_id = {id(e): t for e, t in zip(worded, texts)}
    reasons = [by_id.get(id(e), e["draft"]) for e in entries]
    labels = [kb.requirements[c]["label"] for c in conditions]
    items = [{"food": e["food"], "matched": e["matched"], "group": e["group"], "reason": r}
             for e, r in zip(entries, reasons)]
    allergy_checked = bool(allergies)
    if allergies:                       # an allergy outranks every other group; a food with no ingredient list says so
        for item, e in zip(items, entries):
            if not e.get("code"):
                continue
            hit = AL.check(e["code"], allergies)
            if hit:
                item.update(group="allergy", reason=AL.alert(e["food"], hit), allergens=[n for n, _ in hit.found])
            elif not hit.known:
                item["reason"] = " ".join(x for x in (item["reason"], AL.unknown(e["food"])) if x)
    items.sort(key=lambda i: GROUPS.index(i["group"]))
    return {"items": items, "conditions": labels, "rules_version": kb.version,
            **({"allergies_checked": True} if allergy_checked else {})}
