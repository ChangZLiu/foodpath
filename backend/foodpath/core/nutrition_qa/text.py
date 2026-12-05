"""Reading the person's words without a model call: is this a nutrition question, which type, which conditions did they
state, which food(s) does it name. The spec reuses the intake agent's intent; our intake has no nutrition intent, so
this is deterministic code instead (no extra classification call)."""
from __future__ import annotations

import re

from .types import QAKnowledge

# ----- tokens -----
_WORD = re.compile(r"[a-z0-9]+")


def stem(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("ie"):      # "cookie" and "cookies" meet at "cooky"
        return w[:-2] + "y"
    if len(w) > 4 and re.search(r"(o|ch|sh|x|ss)es$", w):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


def tokens(text: str) -> list[str]:
    return [stem(w) for w in _WORD.findall(text.lower().replace("'", ""))]


# ----- routing -----
_ASK = r"\b(?:can|could|may|should|is it ok(?:ay)? (?:for|if))\s+(?:\w+\s+){1,2}(?:eat|drink|try)\b"
# "can I have ...", a medicine with a food: nutrition only when a food is named ("can I have help with rent" is not)
_WEAK = re.compile(r"\b(?:can|could|may|should)\s+(?:\w+\s+){1,2}have\b", re.I)
_JUDGE = r"\b(?:is|are|isn'?t|aren'?t)\b[^?.!]{0,50}\b(?:ok|okay|good|bad|healthy|unhealthy|safe|fine|alright|better|worse)\b"
_STRONG = re.compile("|".join([
    _ASK, _JUDGE,
    r"\b(?:healthy|healthier|unhealthy|nutrition|nutritional|nutrients?|nutritious)\b",
    r"\bwhich (?:one )?is (?:better|healthier|worse)\b", r"\bbetter for me\b", r"\b(?:good|bad) for (?:my|me)\b",
    r"\bhow much (?:sodium|salt|sugar|carbs?|carbohydrates?|calories|protein|fat|fiber|cholesterol)\b",
    r"\bwhat should i (?:eat|drink|avoid)\b", r"\bwhat (?:foods?|to eat)\b",
    r"\bwhat(?:'?s| is) (?:bad|good|wrong|unhealthy)\b"]), re.I)
# finding help is the search flow's job, even when it says "healthy"
_FIND = re.compile(r"\b(?:pantry|pantries|food bank|soup kitchen|shelter|near me|nearby|where|open|hours|address|appointment|"
                   r"zip|deliver\w*|ride|pick ?up|apply|sign up|snap|wic|ebt)\b", re.I)
_MED = re.compile(r"\b(?:medicines?|medications?|meds|pills?|insulin|metformin|doses?|dosage|dosing|prescri\w*|drugs?|"
                  r"symptoms?|pain|dizz\w*|nause\w*|vomit\w*|diagnos\w*|allerg\w*|blood tests?|a1c|lab results?|side effects?|"
                  r"supplements?)\b", re.I)
_FOODISH = re.compile(r"\b(?:eat|eating|drink|drinking|food|foods|diet|meal|snack)\b", re.I)
_SEEKING = re.compile(r"\b(?:need|needs|looking for|get|getting|help|find)\b", re.I)
_INTRO = re.compile(r"\bquestions? about (?:nutrition|food|diet|eating)\b|\bnutrition questions?\b|^\s*nutrition\??\s*$", re.I)
_GENERAL = re.compile(r"\bwhat (?:should|can) (?:i|we) (?:eat|drink)\b|\bwhat (?:foods?|to eat)\b|\brecommend\w*|\bsuggest\w*|"
                      r"\bdiet for\b|\bfoods? (?:for|that|to)\b|\bmeal plan\b", re.I)
_WHICH = re.compile(r"\bwhat(?:'?s| is)? in\b|\bwhich nutrients?\b|\bwhat makes\b|\bwhat part\b|\bhow much\b|"
                    r"\bwhat(?:'?s| is)? (?:bad|good|wrong|unhealthy)\b|\bwhy is\b", re.I)
_RECOMMEND = re.compile(r"\bwhat(?:'?s| is| are)? (?:good|bad|best|healthy|okay|ok|safe) (?:for|to eat|with)\b|"
                        r"\bwhat (?:should|can|do) (?:i|we) (?:avoid|not eat|stay away from|cut)\b|\b(?:foods?|what) to avoid\b|"
                        r"\bwhat (?:should|can) (?:i|we) (?:eat|drink|buy|get|pick)\b", re.I)
_COMPARE = re.compile(r"\b(?:or|vs\.?|versus|compared (?:to|with)|better than|healthier than|worse than|instead of)\b", re.I)


def asks_about_a_food(message: str) -> bool:
    """"Is X ok", "Can I eat X": a question about one food, even when worded like general advice."""
    return bool(re.search(_JUDGE, message, re.I) or re.search(_ASK, message, re.I))


def is_nutrition_question(message: str, kb: QAKnowledge | None = None) -> bool:
    """A question about food and health rather than a request for help. `kb` (when nutrition answers are on) lets the
    weaker cues count when the message names a food."""
    if _INTRO.search(message):
        return True
    if _FIND.search(message):
        return False
    if _STRONG.search(message):
        return True
    med = _MED.search(message) and not _SEEKING.search(message)
    if med and _FOODISH.search(message):
        return True
    if (med or _WEAK.search(message)) and kb is not None:
        from .link import link_food
        return any(link_food(m, kb).resolved or link_food(m, kb).candidates for m in mentions(message, kb, compare=False))
    return False


def question_kind(message: str) -> str:
    """'out_of_scope' | 'intro' | 'general' | 'which' | 'compare' | 'suitability' (food mentions decide the final type)."""
    if _MED.search(message):
        return "out_of_scope"
    if _INTRO.search(message):
        return "intro"
    if _COMPARE.search(message):
        return "compare"
    if _RECOMMEND.search(message):      # "what's good for high blood pressure", "what should I avoid"
        return "general"
    if _WHICH.search(message):
        return "which"
    if _GENERAL.search(message):
        return "general"
    return "suitability"


# ----- conditions the person stated -----
def _phrase_re(phrase: str) -> re.Pattern:
    return re.compile(r"(?<![a-z])(?<![a-z]-)" + re.escape(phrase.lower()).replace(r"\ ", r"[\s-]+").replace(r"\-", r"[\s-]+") + r"s?(?![a-z])")


def condition_spans(text: str, kb: QAKnowledge) -> list[tuple[int, int, str, bool]]:
    """(start, end, id_or_label, known) for every condition phrase, longest phrase first and non-overlapping."""
    phrases = [(a, rid, True) for rid, r in kb.requirements.items() for a in r["aliases"]]
    phrases += [(p, label, False) for p, label in kb.unknown_terms.items()]
    phrases += [("low blood pressure", "low blood pressure", False), ("low blood sugar", "low blood sugar", False)]
    phrases.sort(key=lambda p: -len(p[0]))
    low, taken, out = text.lower(), [], []
    for phrase, key, known in phrases:
        for m in _phrase_re(phrase).finditer(low):
            if any(m.start() < e and s < m.end() for s, e in taken):
                continue
            taken.append((m.start(), m.end()))
            out.append((m.start(), m.end(), key, known))
    # then single words written another way: "overweighted", "overwieght", "diabetis" (one typo; two in long words)
    single = [(a.lower(), rid, True) for rid, r in kb.requirements.items() for a in r["aliases"]]
    single += [(p.lower(), label, False) for p, label in kb.unknown_terms.items()]
    single = [(a, key, ok) for a, key, ok in single if " " not in a and "-" not in a and len(a) >= 6]
    for m in re.finditer(r"[a-z]+", low):
        if any(m.start() < e and s < m.end() for s, e in taken):
            continue
        word = m.group()
        forms = {word} | {word[:-len(x)] for x in ("ed", "d", "s", "ing") if word.endswith(x) and len(word) - len(x) >= 6}
        hit = next(((key, ok) for alias, key, ok in single for f in forms if _close(f, alias, 2 if len(alias) >= 9 else 1)), None)
        if hit:
            taken.append((m.start(), m.end()))
            out.append((m.start(), m.end(), *hit))
    return sorted(out)


def _close(a: str, b: str, most: int) -> bool:
    """Edit distance at most `most` (insert, delete, change, or swap two letters)."""
    if abs(len(a) - len(b)) > most or a[:2] != b[:2]:
        return False
    prev2, prev = None, list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
            if prev2 is not None and i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        prev2, prev = prev, cur
    return prev[-1] <= most


def stated_conditions(person_texts: list[str], kb: QAKnowledge) -> tuple[list[str], list[str]]:
    """Known requirement ids and unknown condition labels the person stated in this session (nothing is inferred)."""
    known: list[str] = []
    unknown: list[str] = []
    for text in person_texts:
        for _, _, key, ok in condition_spans(text, kb):
            bucket = known if ok else unknown
            if key not in bucket:
                bucket.append(key)
    return known, unknown


# ----- food mentions -----
STOP = set("""a an the and or of for with to in on at by from if do does did done is are am be been was were it its this that these those
i im ive me my we our us you your he she they them their his her him can could may might should would will shall
eat eats eating eaten ate have has having had drink drinks drinking drank try trying take still really also too very just like
want wanted ok okay good bad healthy healthier unhealthy safe fine alright better worse best worst which what whats how much many
about any some something anything thing things kind type stuff lot lots little bit day days daily every everyday often sometimes
please thanks thank hi hello yes no not dont cant isnt arent okay alright nutrition nutritional nutrient nutritious diet food foods
meal meals snack snacks portion portions serving servings amount part one ones compared versus vs than instead whether
sodium salt salty sugar sugary carb carbohydrate calorie fat fatty protein fiber cholesterol vitamin iron potassium
when why who where there here so but because given since though while bowl cup plate glass slice piece much more less
person someone people kid kids child children family husband wife son daughter mom dad""".split())
STOP = {stem(w) for w in STOP}


def mention_text(message: str, kb: QAKnowledge) -> str:
    """The message with condition phrases removed, ready to split into food mentions."""
    out, last = [], 0
    for s, e, _, _ in condition_spans(message, kb):
        out.append(message[last:s])
        out.append(" , ")
        last = e
    out.append(message[last:])
    return "".join(out)


def mention_tokens(text: str) -> list[str]:
    return [t for t in tokens(text) if t not in STOP and not t.isdigit()]


MAX_LIST = 12
_AND = re.compile(r"\s+(?:and|&|plus|y)\s+", re.I)


def list_mentions(text: str) -> list[str]:
    """The foods of a list ("peanut butter, bread, cereal and apples"), or [] when the text is not a list. A list needs
    commas between foods, or "and" more than once, so one food named with "and" stays whole ("mac and cheese",
    "peanut butter and jelly")."""
    chunks = [c for c in re.split(r"\s*[,;]\s*", text) if mention_tokens(c)]
    ands = len(_AND.findall(text))
    if len(chunks) < 2 and ands < 2:
        return []
    parts = [p for c in chunks for p in _AND.split(c)]
    found = [" ".join(mention_tokens(p)) for p in parts]
    found = list(dict.fromkeys(f for f in found if f))
    return found[:MAX_LIST] if len(found) >= 3 else []


def mentions(message: str, kb: QAKnowledge, compare: bool) -> list[str]:
    """One food mention, two for a comparison ("rice or bread"), or each food of a list ("can I eat peanut butter,
    bread, cereal and apples?"), as plain text. Empty when no food is named."""
    text = mention_text(message, kb)
    listed = list_mentions(text)
    if listed:
        return listed
    parts = _COMPARE.split(text, maxsplit=1) if compare else [text]
    found = [" ".join(mention_tokens(p)) for p in parts]
    found = [f for f in found if f]
    return found if (not compare or len(found) == 2) else ([" ".join(found)] if found else [])


# ----- living limits: "no kitchen or refrigerator" (the pantry guide's flags, living_constraints.json) -----
# a word that says they lack something, then the things it covers ("no kitchen, fridge or can opener"): a list keeps going
# through "a", "or", "and", commas and the nouns themselves
_LACK = re.compile(r"\b(?:no|without|don'?t have|do not have|dont have|haven'?t got|have no|lack|sin|no tengo)\b"
                   r"((?:\s*(?:,|\ba\b|\ban\b|\bany\b|\bor\b|\band\b|\bnor\b|\bni\b|\by\b|\bo\b|\bun\b|\buna\b|\bel\b|\bla\b|"
                   r"\bplace to\b|\bway to\b|\bkitchen\b|\bstove\b|\boven\b|\bmicrowave\b|\bfridge\b|\brefrigerator\b|"
                   r"\bfreezer\b|\bcooler\b|\bcan[- ]?opener\b|\bcook(?:ing)?\b|\bkeep (?:food )?cold\b|\bcocina\b|"
                   r"\bnevera\b|\brefrigerador\b|\babrelatas\b|\bestufa\b))+)", re.I)
_CANT_COOK = re.compile(r"\b(?:can'?t|cannot|can not|unable to|no way to)\s+(?:cook|heat)|\bno puedo cocinar\b", re.I)
_LIVING_NOUNS = {
    "no_kitchen": re.compile(r"\b(?:kitchen|stove|oven|cook(?:ing)?|cocina|estufa)\b", re.I),
    "no_refrigeration": re.compile(r"\b(?:fridge|refrigerator|freezer|cooler|keep (?:food )?cold|nevera|refrigerador)\b", re.I),
    "no_can_opener": re.compile(r"\b(?:can[- ]?opener|abrelatas)\b", re.I),
}


def stated_living(texts: list[str]) -> list[str]:
    """The living limits the person states ("no kitchen or refrigerator" -> no_kitchen, no_refrigeration), in the pantry
    guide's flag names. Only what is said: nothing is assumed here (the guide assumes from "homeless" itself)."""
    flags = []
    for text in texts:
        covered = " ".join(m.group(1) for m in _LACK.finditer(text))
        if _CANT_COOK.search(text):
            covered += " cook"
        flags += [f for f, rx in _LIVING_NOUNS.items() if rx.search(covered)]
    return list(dict.fromkeys(flags))
