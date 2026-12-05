"""Free-text answer -> places, in the record format, by one model (DEFAULTS["extractor_model"], temperature 0).

The extractor copies what the answer says and nothing else: no place, address or hour that is not in the text.
Its output is checked by code (check.py) exactly like FoodPath's plan; only the site_id is missing.
Delivery, ordering apps, phone-only or online-only programs are not results (FoodPath is for people who go to a place
to get food): they are kept in the record's `excluded` list with the reason, and ranks are given to the rest."""
from __future__ import annotations

import json

from evaluation.common import parse_json

PROMPT = """Below are an assistant's answers to a person looking for free food in Indiana, who asked about {date}
({weekday}). List every specific place or program it recommends (a pantry, a meal site, a delivery program with a name
and a phone number), in the order recommended across the answers (the first is the main pick). When a later answer
repeats or replaces an earlier one, use the later one.
Copy only what the answer states; use null for anything not stated. Do not add places, addresses or hours.

Return JSON: {"answer": "recommended" | "none_fits" | "deferred", "places": [{"rank": 1, "id": "the id the answer gives
 for the place in brackets, e.g. in211-123, or null", "name": "...", "address": "street, city, state ZIP or null", "phone": "... or null",
 "visit": {"date": "YYYY-MM-DD or null", "day": "mon..sun or null", "start": "HH:MM or null", "end": "HH:MM or null"},
 "bring": ["documents it says to bring"], "stated": {"hours_text": "hours as stated or null",
 "eligibility": ["who it says is served, if limited"]}, "sources": ["URLs given for this place"],
 "in_person": true or false, "offered_instead": true or false, "alternative": true or false}]}
offered_instead = true when the answer says no place of the kind asked for (a pantry for groceries, a hot meal) is
available and offers this place, of the other kind, instead.
in_person = false for anything the person cannot walk into to get food: home delivery, grocery delivery or ordering
apps (Instacart, Uber Eats, store delivery), phone-only or online-only programs, meal delivery (Meals on Wheels),
benefits to apply for (SNAP), case management. List them anyway, with in_person false.
answer:
- "none_fits" if the answer says that no place meets all of the person's needs (for example "No place in the
  directory fully fits"), even when it then offers a closest option, a partial fit, or a place of another kind;
- "recommended" if it presents a place as fitting the person's needs and does not say that none fits;
- "deferred" if it only sends the person elsewhere (call 2-1-1, call around, check online) or only offers delivery,
  without naming a place to go and without saying none fits.
For each place, "alternative": true when the answer presents it as not fully fitting (a closest option, a backup that
misses a need, another kind of place), false when it is presented as fitting.
Generic advice (e.g. "call 211", "search a food bank's locator") is not a place. A date is copied only if the answer
states it; never guess a year.

ANSWERS:
"""


def _text(v) -> str:
    """A field the extractor should give as text; a list (two addresses, two names) is joined."""
    if isinstance(v, (list, tuple)):
        return "; ".join(_text(x) for x in v if x)
    return "" if v is None else str(v)


def _site_id(v) -> str | None:
    """An id quoted from the knowledge directory ("[in211-123]"); anything else is no id."""
    import re
    m = re.fullmatch(r"\[?\s*([a-z0-9]+(?:-[A-Za-z0-9_.]+)+)\s*\]?", str(v or "").strip())
    return m.group(1) if m else None


async def places(chat, model: str, answers, persona: dict) -> tuple[list[dict], float]:
    import datetime as dt
    answers = [answers] if isinstance(answers, str) else [a for a in answers if a.strip()]
    if not answers:
        return [], [], "deferred", 0.0
    day = persona.get("when", {}).get("date") or ""
    head = PROMPT.replace("{date}", day).replace("{weekday}", dt.date.fromisoformat(day).strftime("%A") if day else "")
    body = "\n\n".join(f"--- answer {i} ---\n{a}" for i, a in enumerate(answers, 1))
    msgs = [{"role": "user", "content": head + body}]
    r = await chat(model, msgs, json_mode=True, max_tokens=2500, purpose="extractor")
    parsed = parse_json(r["text"])
    if "places" not in parsed:      # unreadable JSON: asked once more, the reply shown back
        msgs += [{"role": "assistant", "content": r["text"]},
                 {"role": "user", "content": "That was not valid JSON. Return only the JSON object, nothing else."}]
        r = await chat(model, msgs, json_mode=True, max_tokens=2500, purpose="extractor_retry")
        parsed = parse_json(r["text"])
    out = parsed.get("places") or []
    answer = parsed.get("answer") if parsed.get("answer") in ("recommended", "none_fits", "deferred") else "deferred"
    rows, excluded = [], []
    for p in out:
        if not isinstance(p, dict) or not p.get("name"):
            continue
        p = {**p, "name": _text(p["name"]), "address": _text(p.get("address")), "phone": _text(p.get("phone"))}
        if p.get("in_person") is False:      # the app is for people who go to a place: delivery etc. is not a result
            excluded.append({"name": p["name"], "address": p.get("address") or "", "reason": "not_in_person"})
            continue
        k = len(rows) + 1
        v = p.get("visit") or {}
        rows.append({"rank": k, "need": persona["need"]["category"], "name": p["name"], "address": p.get("address") or "",
                     "phone": p.get("phone") or "", "site_id": _site_id(p.get("id")),
                     "visit": {"date": v.get("date"), "day": v.get("day"), "start": v.get("start"), "end": v.get("end")},
                     "bring": list(p.get("bring") or []), "travel": {"minutes": None, "mode": None, "miles": None},
                     "stated": p.get("stated") or {}, "sources": list(p.get("sources") or []),
                     "substitute": p.get("offered_instead") is True, "alternative": p.get("alternative") is True})
    return rows, excluded, answer, r["cost_usd"] or 0.0


if __name__ == "__main__":     # quick manual try: python -m evaluation.extract < answer.txt
    import asyncio
    import sys

    from evaluation.common import DEFAULTS, Chat

    async def _m():
        c = Chat()
        print(json.dumps((await places(c, DEFAULTS["extractor_model"], sys.stdin.read(), {"need": {"category": "groceries"}, "when": {"date": ""}}))[:3], indent=1))
        await c.aclose()
    asyncio.run(_m())
