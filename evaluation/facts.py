"""Facts read: the facts FoodPath searched with (record["engine_facts"], systems.engine_facts) against the person's own
facts, field by field, scored by code only (no data involved, so no circularity).

    day          the weekday of the case's date
    kind         groceries (pantry) or a hot meal (meal), as wanted
    documents    the documents the person has (a utility bill or lease counts as proof of address); a person with none
                 must be searched with "no documents"
    eligibility  the groups the person belongs to (none: no group)
    modes        the ways the person can travel
    cooking      can cook / only heat / cannot
A field is right when it equals the person's fact; `all` when every field is right."""
from __future__ import annotations

import datetime as dt

FIELDS = ("day", "kind", "documents", "eligibility", "modes", "cooking")
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
ADDRESS = {"utility_bill": "proof_of_address", "lease": "proof_of_address"}


def truth(p: dict) -> dict:
    return {"day": WEEKDAYS[dt.date.fromisoformat(p["when"]["date"]).weekday()],
            "kind": "meal" if p["need"]["category"] == "meal" else "pantry",
            "documents": sorted({ADDRESS.get(d, d) for d in p["documents"]}),
            "eligibility": sorted(p["eligibility"]),
            "modes": sorted(p["travel"]["modes"]),
            "cooking": p.get("cooking", "cook")}


def score(p: dict, f: dict | None) -> dict:
    if not f:
        return {k: False for k in FIELDS} | {"all": False}
    t = truth(p)
    docs = sorted({ADDRESS.get(d, d) for d in f.get("documents") or []})
    got = {"day": f.get("day"), "kind": f.get("kind"), "eligibility": sorted(f.get("eligibility") or []),
           "modes": sorted(f.get("modes") or []), "cooking": f.get("cooking")}
    out = {k: got[k] == t[k] for k in ("day", "kind", "eligibility", "modes", "cooking")}
    out["documents"] = (f.get("no_documents") is True and not docs) if not t["documents"] else docs == t["documents"]
    out["all"] = all(out[k] for k in FIELDS)
    return out
