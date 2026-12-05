"""The message reader: one model call that sorts each person message and reads what is in it, in place of word lists
that can never cover every way of saying something. The model only reads; code checks every value it returns against
closed sets (the routes, the nutrition rules' condition ids, the USDA food data) and drops what does not fit, so a wrong
reading can send a message to the wrong place but can never put a made-up food or condition into an answer.

    route       food_search      finding a place or help (food, meals, bills, rides) or answering the search's questions
                food_check       whether one food (or which of two) suits the person      -> nutrition answer, type 1
                food_list        what to eat or avoid, no food named                      -> nutrition answer, type 2
                condition_only   only states a health condition or diet                   -> the last food again, or a list
                nutrition_intro  wants to ask about nutrition, no question yet
                medical          medicines, doses, symptoms, diagnoses, allergies          -> ask a doctor
                crisis           thoughts of self-harm or suicide                          -> 988
                other            anything else
    conditions  rule ids; other_conditions: plain names of the ones the rules do not cover
    foods       the foods asked about, spelled right ("peanutes" -> "peanuts"); said: the condition words, to take out

Kept in code: crisis words as a backstop (CRISIS), exact replies to the app's own buttons and questions (turn.py), and
the word-list reading when the model cannot be reached (turn.nutrition_route)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from foodpath.core.engine.parsing import parse_json_object

ROUTES = ("food_search", "food_check", "food_list", "condition_only", "nutrition_intro", "medical", "crisis", "other")
NUTRITION_ROUTES = ("food_check", "food_list", "condition_only", "nutrition_intro")
# never left to the model alone: these words get the crisis reply whatever it says
CRISIS = re.compile(r"\b(?:suicid\w*|kill myself|hurt(?:ing)? myself|end (?:it all|my life)|ending it all|self[- ]harm|"
                    r"don'?t want to (?:live|be here|wake up)|no quiero vivir|quitarme la vida|hacerme daño)\b", re.I)
# medicines, doses, allergies: the referral, never a food verdict, whatever the model says (nutrition routes only)
MEDICAL = re.compile(r"\b(?:insulin|metformin|medicines?|medications?|meds|pills?|doses?|dosage|prescri\w*|allerg\w*|"
                     r"supplements?|vitamins?|side effects?)\b", re.I)
SEARCH_WORDS = re.compile(r"\b(?:need|find|where|near|nearby|pantr\w*|food banks?|soup kitchens?|meals?|groceries|deliver\w*|"
                          r"rides?|open|hours|wic|snap|ebt|help|get|necesito|dónde|donde)\b", re.I)
# starting over throws the search under way away: while it waits for an answer, the model's "new search" needs the
# message to ask for something ("walk in", "tuesday", "I'm a senior" are answers, which the model sometimes marks new)
ASKS_ANEW = re.compile(r"\b(?:start over|new search|instead|actually|another|different|i need|we need|need help|find|"
                       r"looking for|where|necesito|busco)\b", re.I)
LIST_WORDS = re.compile(r"\b(?:what (?:should|can|do|to)|eat|buy|avoid|recommend\w*|ideas?|good for|healthy|list|foods)\b", re.I)
# what the app's previous message was, so a short reply is read against it
CONTEXT_KINDS = {"search_question": "one of its search questions", "nutrition_answer": "a nutrition answer",
                 "food_choice": "a question asking which of these foods they mean",
                 "condition_question": "a question asking which health condition to check"}
MAX_FOODS, MAX_OTHER = 12, 3        # foods: "can I eat A, B, C and D?" (nutrition_qa answers each)


@dataclass
class Reading:
    route: str
    conditions: list[str] = field(default_factory=list)
    other_conditions: list[str] = field(default_factory=list)
    foods: list[str] = field(default_factory=list)
    said: list[str] = field(default_factory=list)
    new_search: bool = False     # food_search: starts finding help now, rather than answering the search's question
    raw: str = ""


def prompt(message: str, context: str, kb, context_kind: str = "") -> list[dict]:
    rows = "\n".join(f"- {rid}: {r['label']} (also: {', '.join(r['aliases'][:4])})" for rid, r in kb.requirements.items())
    others = ", ".join(sorted(set(kb.unknown_terms.values())))
    system = (
        "You sort one message sent to a food-help app and read what is in it. The app finds food pantries, meals and other "
        "help, and answers nutrition questions about foods for a person's health conditions. Answer with one JSON object only:\n"
        '{"route": "...", "conditions": [], "other_conditions": [], "foods": [], "said": [], "new_search": false}\n\n'
        "route, exactly one of:\n"
        "- food_search: finding a place, food, meals or other help (bills, rides, WIC, SNAP), or answering the app's search "
        "questions (how to apply, when, documents, their situation, where, yes/no to looking farther). When the app's previous "
        "message is one of its search questions, a reply to it is food_search even if it names a condition.\n"
        "- food_check: a SPECIFIC named food: does it suit them, which of two is better, what in it matters; also picking one "
        "of the foods the app just offered, or \"is it bad for me?\" about a food just discussed. No food named and nothing "
        "offered: never food_check.\n"
        "- food_list: what to eat, buy or avoid in general (\"what should I eat with diabetes\", \"what's good for my heart\", "
        "\"healthy snack ideas\", \"I feel down, what should I eat\").\n"
        "- condition_only: only tells a health condition or diet, or asks to check against another one (\"check it for X\"), "
        "with no new food and no question about what to eat.\n"
        "- nutrition_intro: says they want to ask about food or nutrition but has not asked anything yet (a greeting alone "
        "is other).\n"
        "- medical: medicines or pills (insulin, metformin), doses, symptoms (dizzy, pain, thirsty, sick), whether they have "
        "a disease, allergies, supplements or vitamins. This wins over food_check and food_list.\n"
        "- crisis: any sign of suicide, self-harm or not wanting to live. This wins over everything. Feeling sad, stressed or "
        "tired alone is not crisis.\n"
        "- other: greetings, thanks, anything else.\n\n"
        "Examples:\n"
        '"is oatmeal ok for my blood sugar" -> {"route": "food_check", "conditions": ["diabetes"], "foods": ["oatmeal"], "said": ["my blood sugar"]}\n'
        '"what should someone with kidney disease avoid" -> {"route": "food_list", "conditions": ["renal_diet"], "foods": []}\n'
        '"my legs swell after salty food" -> {"route": "medical", "conditions": [], "foods": []}\n'
        '"I have asthma" -> {"route": "condition_only", "conditions": [], "other_conditions": ["asthma"]}\n'
        '"hi there" -> {"route": "other"}\n'
        '"what\'s the capital of France?" -> {"route": "other"}\n'
        '(after the app asked "Does any of this describe your situation?") "I\'m pregnant" -> {"route": "food_search"}\n'
        '(after a nutrition answer about rice) "I\'m diabetic too" -> {"route": "condition_only", "conditions": ["diabetes"]}\n\n'
        "conditions: ids from this list that the person says THEY have (map everyday words and misspellings: \"my sugar is "
        "high\" -> diabetes, \"overweighted\" or \"I'm big\" -> obesity, \"bloodpressure\" -> hypertension, \"cut the salt\" -> "
        "low_salt_diet). Only what this message says, not the app's message; not from age, a food, a medicine, or someone "
        "else's condition.\n" + rows + "\n"
        "other_conditions: short names of health conditions or diets they have that are not in that list. These are never "
        "ids, always other_conditions: " + others + ".\n"
        "foods: each food they ask about, spelled correctly in English as a dictionary would (\"peanutes\" -> \"peanuts\", "
        "\"frijoles\" -> \"beans\"); empty when none is named.\n"
        "said: only the few words of the message that name each condition (\"my sugar runs high\"), never the whole "
        "message; if no words name a condition, the condition is not stated.\n"
        "new_search (food_search only): true when the person starts asking for food or help now (\"I need food today\", "
        "\"actually I need help with rent\", \"find me a pantry\"), false when they answer the app's search question "
        "(\"walk in\", \"monday\", \"I'm a senior\") or change one detail of the search under way (\"what about Tuesday "
        "instead\").\n"
        "The app's previous message is given for context: a short reply usually answers it.")
    what = f" ({CONTEXT_KINDS[context_kind]})" if context_kind in CONTEXT_KINDS else ""
    user = (f"App's previous message{what}: {context.strip()[:400]}\n" if context else "") + f"Message: {message.strip()[:600]}"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def parse(raw: str, message: str, kb, context: str = "") -> Reading | None:
    """Only values that fit: a known route, rule ids, foods the USDA data has, words that are in the message."""
    obj = parse_json_object(raw)
    if not obj or obj.get("route") not in ROUTES:
        return None
    from foodpath.core.nutrition_qa.link import _spell, apply_aliases, link_food, unknown_words
    known = [c for c in _strs(obj.get("conditions")) if c in kb.requirements]
    other = [n for n in (re.sub(r"[^a-z' -]", "", o.lower()).strip() for o in _strs(obj.get("other_conditions")))
             if n and len(n) <= 40 and n not in kb.requirements]
    foods = []
    for f in _strs(obj.get("foods")):
        f = f.strip().lower()
        if unknown_words(f, kb):      # the model's spelling the food data does not have ("chilli"): its typo fix
            f = " ".join(_spell(apply_aliases(f, kb), kb.index))
        if f and len(f) <= 60 and not unknown_words(f, kb) and ((ln := link_food(f, kb)).resolved or ln.candidates) \
                and (_in(f, message) or not _in(f, context)):   # not copied from the app's message
            foods.append(f)
    low = message.lower()
    said = [w for w in _strs(obj.get("said")) if w.strip() and w.strip().lower() in low]
    # a condition must come from a few words of this message that name it, not the app's message, the whole question or
    # a guess ("what is a good recipe for rice and beans" -> diabetes, said: the whole message)
    words = len(re.findall(r"\w+", message))
    if not said or (words > 4 and all(len(re.findall(r"\w+", w)) >= 0.8 * words for w in said)):
        known, other = [], []
    if not (known or other):
        said = []                     # nothing to take out of the question ("I feel down lately" stays in it)
    return Reading(obj["route"], list(dict.fromkeys(known)), list(dict.fromkeys(other))[:MAX_OTHER],
                   list(dict.fromkeys(foods))[:MAX_FOODS], said, obj.get("new_search") is True and obj["route"] == "food_search", raw)


def _in(food: str, text: str) -> bool:
    """A food is named in a text: one of its words, or a word a typo or two away ("peanutes" ~ "peanuts")."""
    from foodpath.core.nutrition_qa.text import _close, stem
    have = {stem(w) for w in re.findall(r"[a-z]+", text.lower())}
    return any(stem(w) in have or any(_close(stem(w), h, 2) for h in have if len(h) >= 4)
               for w in re.findall(r"[a-z]+", food) if len(w) >= 3)


def _strs(v) -> list[str]:
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []


async def read(message: str, context: str, kb, ask_model, context_kind: str = "") -> Reading | None:
    """One model call (`ask_model(messages) -> text`); None when the model cannot be reached or its answer is unusable
    (the caller falls back to the word lists). Crisis words always win."""
    try:
        r = parse(await ask_model(prompt(message, context, kb, context_kind)), message, kb, context)
    except Exception:   # noqa: BLE001 - the word lists take over
        r = None
    if r is not None:
        from foodpath.core.nutrition_qa.text import stated_conditions
        words_known, words_other = stated_conditions([message], kb)
        r.conditions = list(dict.fromkeys(r.conditions + words_known))
        r.other_conditions = list(dict.fromkeys(r.other_conditions + words_other))[:MAX_OTHER]
        if r.route in NUTRITION_ROUTES and MEDICAL.search(message):
            r.route = "medical"
        if r.new_search and context_kind == "search_question" and not ASKS_ANEW.search(message):
            r.new_search = False
        # a food named and no word of finding help: a question about the food ("can i have chilli")
        if r.route == "food_search" and r.foods and not SEARCH_WORDS.search(message):
            r.route = "food_check"
        # after a nutrition answer, only a condition and no new food: check the same food against it
        # (also "what about high blood pressure" read as a list: it does not ask what to eat)
        # never a search that asks for help: "I need food today" (the list's own button) looped back to the list
        if context_kind == "nutrition_answer" and not r.foods and (r.conditions or r.other_conditions) and \
                not (r.route == "food_search" and SEARCH_WORDS.search(message)) and \
                (r.route in ("food_search", "food_check") or (r.route == "food_list" and not LIST_WORDS.search(message))):
            r.route = "condition_only"
    if CRISIS.search(message):
        return Reading("crisis", *(([r.conditions, r.other_conditions, r.foods, r.said, False, r.raw]) if r else []))
    return r
