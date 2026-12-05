"""Groceries or a meal: which kind of food place the person wants, read by code from their own words.

The search treats every food place alike (service category "Food Assistance"), so a senior asking for groceries was
given the nearest community meal (seen in the end-to-end evaluation, 2026-11-29: five meal sites, no pantry). What
they asked for decides the order: places of that kind first, the other kind kept as options. When they said neither
("I need food"), their answer to the cooking question decides: no way to cook or heat -> meals first, otherwise
pantries first. Nothing is filtered out, so a meal is still offered when no pantry is in reach.

A place's kind needs evidence (kind_of): a meal site by its name or "hot meal served"; a pantry by its name or
program ("Food Pantry", "Food Distribution"), a pantry format, or a published list of foods handed out. A place with
none of these ("Good News Ministries - Youth Center", no details) is unknown and ranks between the two kinds."""
from __future__ import annotations

import re

MEAL = re.compile(r"\b(hot meals?|a meal|meals?|soup kitchens?|lunch\w*|dinner|breakfast|supper|something to eat|"
                  r"eat (?:today|tonight|now)|comida caliente|almuerzo|cena|desayuno|comedor)\b", re.I)
GROCERIES = re.compile(r"\b(grocer\w*|pantr\w*|food banks?|food box(?:es)?|take home|to cook|despensa|mandado|"
                       r"v[ií]veres|abarrotes)\b", re.I)


PANTRY_FORMATS = ("client choice", "pre-packed box", "drive-thru boxes", "groceries delivered", "carryout bag")


def kind_of(site) -> str | None:
    """"meal" | "pantry" | None (not known) for a food place."""
    from foodpath.core.engine.guide import MEAL_SITE, PANTRY_SITE
    text = f"{site.name} {site.program}"
    if site.food_format == "hot meal served" or (MEAL_SITE.search(text) and not PANTRY_SITE.search(text)):
        return "meal"
    if site.food_format in PANTRY_FORMATS or PANTRY_SITE.search(text) or (site.foods and site.foods_source != "donations"):
        return "pantry"
    return None


def order(site, kind: str | None) -> int:
    """0 the kind wanted (or nothing wanted), 1 not known, 2 the other kind."""
    if not kind:
        return 0
    k = kind_of(site)
    return 0 if k == kind else 1 if k is None else 2


SUBSTITUTE_NOTE = {
    "meal": "No food pantry fits what you told me, so this is a place that serves a hot meal instead.",
    "pantry": "No place serving a hot meal fits what you told me, so this is a food pantry instead.",
}


def substitute(site, kind: str | None) -> str:
    """The kind this place is when it is the other kind than the one wanted (ranking puts it last, so it is chosen only
    when nothing of the wanted kind, or of unknown kind, fits); "" otherwise."""
    if not kind or site is None:
        return ""
    k = kind_of(site)
    return k if k and k != kind else ""


def asked(texts) -> str | None:
    """"meal" | "pantry" from the latest person message that names one kind only; None when none does."""
    for t in reversed([x for x in texts if x]):
        meal, pantry = bool(MEAL.search(t)), bool(GROCERIES.search(t))
        if meal != pantry:
            return "meal" if meal else "pantry"
    return None


def wanted(texts, cooking: str | None) -> str | None:
    """The kind to put first: what they asked for, else from whether they can cook or heat food."""
    kind = asked(texts)
    if kind:
        return kind
    if cooking == "none":
        return "meal"
    if cooking in ("cook", "heat"):
        return "pantry"
    return None
