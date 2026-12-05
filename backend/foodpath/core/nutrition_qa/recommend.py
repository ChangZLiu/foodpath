"""The second kind of nutrition question: "What should I eat?" (no food named). The answer is two lists, recommended
and not recommended, for the person's conditions: the pantry guide's groups (engine/guide.build_guide), so they are
what a food pantry actually has. No model call: the lists and their wording are the rules'.

The first kind ("Can I eat chili?") is service.answer_nutrition_question."""
from __future__ import annotations

import re

from foodpath.core.engine import guide as GD
from foodpath.core.models import Site

from .types import QAKnowledge

MAX_TAKE, MAX_AVOID, MAX_TIPS = 6, 5, 2
MAX_TIPS_LIVING = 4      # without a kitchen or fridge the tips are the "how to eat them" part of the answer
# what each living limit is missing, for the list's first line ("Without a kitchen or a fridge, ...")
LIMIT_WORDS = {"no_kitchen": "a kitchen", "no_refrigeration": "a fridge", "no_can_opener": "a can opener"}
# feelings and symptoms the rules have no foods for: the general list, with a fixed note (never a mood "diet")
MOOD = re.compile(r"\b(?:unhappy|sad|down|depress\w*|low mood|stress\w*|anxious|anxiety|lonely|tired|exhausted|"
                  r"can'?t sleep|insomnia|worried|upset|hopeless|miserable)\b", re.I)
CRISIS = re.compile(r"\b(?:hopeless|suicid\w*|kill myself|hurt(?:ing)? myself|end (?:it all|my life)|self[- ]harm|"
                    r"don'?t want to (?:live|be here|wake up))\b", re.I)
_PANTRY = Site("guide", "Food pantry", ("Food Assistance",), (), "", "")


def guide_conditions(known: list[str], unknown: list[str], kb: QAKnowledge) -> list[str]:
    """The answer rules' condition ids as the words the pantry guide's rules match on, plus the unknown names (the
    guide knows some the answer rules do not, e.g. high cholesterol)."""
    return [", ".join(kb.requirements[c]["aliases"][:3]) for c in known if c in kb.requirements] + list(unknown)


def _examples(entry: dict) -> str:
    """" (black beans, kidney beans)", leaving out what the label already says ("Peanut butter (peanut butter)")."""
    label = entry["label"].lower()
    ex = [x.lower() for x in entry.get("examples") or [] if x.lower() not in label]
    return f" ({', '.join(ex)})" if ex else ""


def _living_notes(tables) -> set[str]:
    return {msg for f in tables.flags.values() for msg in f.get("adjust_attrs", {}).values()}


def build(question: str, known: list[str], unknown: list[str], kb: QAKnowledge, tables,
          living: list[str] | tuple[str, ...] = ()) -> tuple[str, dict | None]:
    """(answer text without the disclaimer, the guide it came from). `living`: the pantry guide's living limits the
    person stated (no_kitchen, no_refrigeration, ...): foods that need them are left out and named, with the tips."""
    tx = kb.texts
    inputs = GD.GuideInputs(conditions=guide_conditions(known, unknown, kb), living=list(living))
    guide = GD.build_guide(_PANTRY, inputs, tables) if tables else None
    lines = []
    if CRISIS.search(question):     # someone in crisis gets support, not a grocery list
        return f"{tx['list_crisis']}\n\n{tx['list_crisis_more']}", None
    if MOOD.search(question):
        lines += [tx["list_mood"], ""]
    if guide is None:
        return "\n".join(lines + [tx["general_advice"]]).strip(), None
    used = guide["basis"]["conditions"]
    lacks = [LIMIT_WORDS[f] for f in living if f in LIMIT_WORDS]
    limits = " or ".join(lacks)
    if limits:
        lines.append(tx["list_intro_for_living"].format(conditions=", ".join(used).lower(), limits=limits) if used
                     else tx["list_intro_living"].format(limits=limits))
    else:
        lines.append(tx["list_intro_for"].format(conditions=", ".join(used).lower()) if used else tx["list_intro"])
    # staples first, whether every version fits or only the right one ("pick versions that are low in salt")
    staple = {c["id"]: c["staple"] for c in tables.categories}
    take = sorted(guide["take"] + guide["pick"], key=lambda e: staple.get(e["category"], 99))
    if take:
        lines += ["", tx["list_take"]]
        for e in take[:MAX_TAKE]:
            lines.append(f"• {e['label']}{_examples(e)}: {e['why']}")
    avoid = guide["go_easy"][:MAX_AVOID]
    if avoid:
        lines += ["", tx["list_avoid"]]
        lines += [f"• {e['label']}: {e['why']}" for e in avoid]
    if living and guide.get("skip"):
        lines += ["", tx["list_skipped"].format(items=", ".join(f"{e['label'].lower()} ({e['why']})" for e in guide["skip"]))]
    # a living limit's advice on the foods listed ("Pick cans with a pull-tab lid ..."), once, before the other tips
    adjust = [n for e in take[:MAX_TAKE] for n in e.get("notes") or [] if living and n in _living_notes(tables)]
    # then the living limits' own tips ("safe to eat cold, straight from the can"): they answer "how do I eat them"
    first = [tables.flags[f]["tip"] for f in living if f in tables.flags and tables.flags[f].get("tip")]
    tips = list(dict.fromkeys(adjust + first + guide.get("tips", [])))[:MAX_TIPS_LIVING if living else MAX_TIPS]
    if tips:
        lines += [""] + tips
    not_used = guide["basis"]["not_used"]
    if not_used:
        lines += ["", tx["unknown_condition"].format(conditions=" or ".join(not_used))]
    if not used and not not_used:
        lines += ["", tx["list_tailor"]]
    if MOOD.search(question):
        lines += ["", tx["list_mood_note"]]
    return "\n".join(lines).strip(), guide
