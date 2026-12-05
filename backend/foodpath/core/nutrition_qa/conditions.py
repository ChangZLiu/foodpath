"""Which health conditions or diets the person said they have, read three ways, cheapest first:

1. words and small typos of the rules' aliases (text.condition_spans; no model call);
2. when that finds nothing in a message that talks about the person ("my sugar runs high", "I'm big"), one model call
   that may only answer with the rules' condition ids, "none", or other conditions it names in a few words (those get
   the "ask a doctor" line, never advice);
3. the answer always says what it checked against, and the person can change it ("Check it for diabetes instead").

NGQA and NG-Router take conditions as structured NHANES fields, so neither reads them from free text: this is ours."""
from __future__ import annotations

import re

from foodpath.core.engine.parsing import parse_json_object

from .text import stated_conditions
from .types import QAKnowledge

# a message about the person themselves, where a condition may be said in other words
_ABOUT_ME = re.compile(r"\b(?:i'?m|i am|im|i have|i've|ive|i got|i was|my|me|doctor|doc|dr|nurse|told|diet|condition|"
                       r"disease|weight|heavy|big|sugar|pressure|heart|kidneys?|blood|cholesterol|pregnan\w*|diagnos\w*)\b", re.I)
# "Check it for diabetes instead" (the answer's change button): these conditions replace the earlier ones
# only the button's own wording: "what about soda" may be a new food, which the message reader tells apart
RECHECK = re.compile(r"^\s*(?:check (?:it|this|that)? ?(?:for|against)|revísalo para)\b", re.I)
INSTEAD = re.compile(r"\binstead\b|\ben su lugar\b|^\s*revísalo para\b", re.I)
NONE_WORDS = re.compile(r"^\s*(?:none(?: of (?:these|them|those))?|nothing|no condition\w*|i don'?t know|not sure|idk|ninguno)\b", re.I)
MAX_OTHER = 3


_ASKING = re.compile(r"\b(?:can|could|may|should|do|would) i (?:have|eat|get|drink)\b", re.I)   # "can I have chili?"


def might_name_one(message: str) -> bool:
    return bool(_ABOUT_ME.search(_ASKING.sub(" ", message)))


def reader_prompt(message: str, kb: QAKnowledge) -> list[dict]:
    rows = "\n".join(f"- {rid}: {r['label']} (also: {', '.join(r['aliases'][:4])})" for rid, r in kb.requirements.items())
    others = ", ".join(sorted(set(kb.unknown_terms.values())))
    system = ("You read which health conditions or diets a person says THEY have. Answer with one JSON object only:\n"
              '{"conditions": [ids from the list], "other": [short names of conditions or diets not in the list], '
              '"said": [the exact words of the message that state them], '
              '"foods": [each food the person asks about, spelled correctly as a dictionary would, e.g. "peanutes" -> "peanuts"]}\n'
              "Allowed ids:\n" + rows + "\n"
              "Rules: map everyday words and misspellings to the closest id (\"my sugar is high\" -> diabetes, \"I'm big\" or "
              "\"overwieght\" -> obesity, \"cut my salt\" -> low_salt_diet). Put a condition that is not in the list in "
              "\"other\" (e.g. \"gout\"); these are never one of the ids, always \"other\": " + others + ". Do not infer a condition from age, a food, or a question alone; someone else's "
              "condition does not count. Empty lists when there is none, e.g. {\"conditions\": [], \"other\": [], \"said\": [], \"foods\": []}.")
    return [{"role": "system", "content": system}, {"role": "user", "content": f"Message: {message}"}]


def parse_reader(raw: str, kb: QAKnowledge, message: str = "") -> tuple[list[str], list[str], list[str]]:
    """Only ids the rules know; other names are kept short and plain (they are shown back to the person); `said` only
    as words that really are in the message (they are taken out of it before the foods are read)."""
    obj = parse_json_object(raw) or {}
    said = [w for w in obj.get("said") or [] if isinstance(w, str) and w.strip() and w.strip().lower() in message.lower()]
    known = [c for c in obj.get("conditions") or [] if isinstance(c, str) and c in kb.requirements]
    other = []
    for o in obj.get("other") or []:
        if isinstance(o, str) and (name := re.sub(r"[^a-z' -]", "", o.lower()).strip()) and len(name) <= 40:
            other.append(name)
    return list(dict.fromkeys(known)), list(dict.fromkeys(other))[:MAX_OTHER], said, _foods(obj.get("foods"), kb)


def _foods(raw, kb: QAKnowledge) -> list[str]:
    """Food names the model spelled out, kept only when the food data knows every word of them (at most two)."""
    from .link import link_food, unknown_words
    out = []
    for f in raw or []:
        if isinstance(f, str) and (f := f.strip().lower()) and len(f) <= 60 and not unknown_words(f, kb):
            link = link_food(f, kb)
            if link.resolved or link.candidates:
                out.append(f)
    return list(dict.fromkeys(out))[:2]


def weak_foods(message: str, kb: QAKnowledge) -> bool:
    """A food name in the message has words the food data does not know: a typo ("peanutes"), a condition written
    another way ("bloodpressure"), or no food at all. The model reads the message then."""
    from .link import link_food, unknown_words
    from .text import mentions, question_kind
    kind = question_kind(message)
    if kind in ("intro", "out_of_scope"):
        return False
    found = mentions(message, kb, compare=kind == "compare")
    return any(unknown_words(m, kb) or not (link_food(m, kb).resolved or link_food(m, kb).candidates) for m in found)


async def read_conditions(message: str, kb: QAKnowledge, ask_model, force: bool = False,
                          foods: bool = False) -> tuple[list[str], list[str], list[str], list[str]]:
    """(known ids, other names, the words the model read them from, food names the model spelled out) for one message.
    `ask_model(messages) -> text` is the one model call, made only when the words find nothing and the message talks
    about the person (`force`: it answers "which condition?"), or when a food name has unknown words (`foods`)."""
    known, unknown = stated_conditions([message], kb)
    bare = RECHECK.sub(" ", message)            # "Check it for none of these instead" -> "none of these instead"
    if not foods and (known or unknown or NONE_WORDS.search(bare) or not (force or might_name_one(message))):
        return known, unknown, [], []
    try:
        k, u, said, names = parse_reader(await ask_model(reader_prompt(message, kb)), kb, message)
    except Exception:   # noqa: BLE001 - the words found nothing; the answer asks or says so
        return known, unknown, [], []
    return list(dict.fromkeys(known + k)), list(dict.fromkeys(unknown + u)), said, names


def without(message: str, said: list[str]) -> str:
    """The message with the model-read condition words taken out ("Can I have chili? my sugar runs high" -> chili)."""
    for w in sorted(said, key=len, reverse=True):
        message = re.sub(re.escape(w.strip()), " , ", message, flags=re.I)
    return message
