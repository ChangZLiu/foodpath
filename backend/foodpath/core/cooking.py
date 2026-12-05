"""Whether the person can cook or heat food today: asked once before the first food search (no model call; a saved
profile answers it after a confirmation). It shapes the plan, never filters places out:

    cook  can cook        the usual plan
    heat  can only heat   the pantry guide leaves out foods that need cooking (a microwave does not cook dry beans or rice)
    none  cannot do either  hot meals come first, and the pantry guide picks only ready-to-eat foods

A pantry is still offered to someone who cannot cook: many hand out cereal, peanut butter or canned soup."""
from __future__ import annotations

import re

COOKING = ("cook", "heat", "none")
QUESTION = "Can you cook or heat food today?"
REASON = "So I can put hot meals first if you can't cook, and pick foods you can eat without a kitchen."
OPTIONS = [{"id": "cook", "label": "Yes, I can cook"}, {"id": "heat", "label": "I can only heat food (microwave)"},
           {"id": "none", "label": "No, I can't cook or heat"}]
SUMMARY = {"cook": "can cook", "heat": "can only heat food", "none": "can't cook or heat food"}

_NONE = re.compile(r"\b(can'?t|cannot|can not|no way to|unable to|don'?t have (a )?(kitchen|stove|microwave))\b"
                   r"|^\s*no\b|\bno (kitchen|stove|microwave)\b|\bno puedo\b|^\s*no,", re.I)
_HEAT = re.compile(r"\b(only|just)\b.*\b(heat|warm|microwave)|\bmicrowave\b|\bsolo (puedo )?calentar\b", re.I)
_COOK = re.compile(r"^\s*(yes|yeah|yep|sure|s[ií])\b|\bi can cook\b|\bcan cook\b|\bkitchen\b|\bstove\b|\bpuedo cocinar\b", re.I)


def read_cooking(text: str) -> str | None:
    """"No, I can't cook or heat" -> none; "only a microwave" -> heat; "yes" -> cook; None when it says none of these."""
    t = text or ""
    if _HEAT.search(t):
        return "heat"
    if _NONE.search(t):
        return "none"
    return "cook" if _COOK.search(t) else None


def living_flags(cooking: str | None) -> list[str]:
    """The pantry guide's living limits for an answer (engine/guide: no_kitchen leaves out foods that need cooking)."""
    return ["no_kitchen"] if cooking in ("heat", "none") else []
