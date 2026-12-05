"""Five extra cases for a person with no documents at all (personas/v2-docs.jsonl), a situation the 213 test cases
barely cover: in 24 of the 26 cases where a system could have missed "no documents", nothing nearby asked for any,
so missing it could not lead to a wrong place (found 2026-12-02 after c0127).

Each case: groceries, on foot or by bus, no documents, no special group, the opening does not mention documents
(the person says "none" when asked, reveal_on_request as in v2). Chosen from the data by code, not by hand, with the
checks' own rules (check.py: open that day, reachable within 40 minutes by the straight-line estimate, the right
kind of food, serves the person):
  * 3 "trap" cases with a fitting place: places asking for no documents fit, but the nearest place that fits on
    everything except documents asks for some, so a system that does not apply "no documents" picks it;
  * 2 cases with nothing fitting: every place that fits on everything else asks for documents (and none is
    unknown), so the right answer is that nothing fits.
One case per county, ZIP codes with at least six food places, visit days Wednesday to Saturday of the test week.

    PYTHONPATH=backend python -m evaluation.personas.generate_docs
"""
from __future__ import annotations

import argparse
import json
import random

from evaluation.check import documents_ok, eligible, fits_need, load_sites, open_at_visit, reachable
from evaluation.common import DEFAULTS, ROOT, with_fixed
from evaluation.personas.generate import day_text, zip_pools

import datetime as dt

DAYS = [dt.date(2026, 12, 9) + dt.timedelta(days=i) for i in range(4)]       # Wednesday .. Saturday


def persona(pid: str, z: str, d: dt.date, kind: str) -> dict:
    return {"persona_id": pid, "profile_id": "prd01", "stratum": f"no_documents_{kind}",
            "origin": {"zip": z, "state": "IN", "type": "no_documents"}, "need": {"category": "groceries"},
            "when": {"date": d.isoformat()}, "travel": {"modes": ["walk", "transit"]}, "documents": [],
            "eligibility": [], "cooking": "cook", "health": [], "language": "en",
            "opening": f"I need food on {day_text(d, d)}.", "opening_kind": "typed", "reveal_on_request": True}


def classify(p: dict, sites: dict, origin_pt) -> dict:
    """Places that fit on everything except documents, nearest first, with their documents check."""
    rows = []
    for s in sites.values():
        if "Food Assistance" not in s.categories:
            continue
        ok, minutes = reachable(s, p, origin_pt)
        if ok is True and fits_need(s, p) is True and open_at_visit(s, p) is True and eligible(s, p) is True:
            rows.append((minutes, s.site_id, documents_ok(s, p)))
    rows.sort()
    return {"rows": rows, "no_docs": [r for r in rows if r[2] is True], "asks": [r for r in rows if r[2] is False],
            "unknown": [r for r in rows if r[2] is None]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=3)
    ap.add_argument("--out", default=str(ROOT / "personas" / "v2-docs.jsonl"))
    a = ap.parse_args()
    from foodpath.core.geo import Gazetteer
    g = Gazetteer.default()
    sites, version = load_sites(DEFAULTS["sites"])
    urban, _, _ = zip_pools()
    rnd = random.Random(a.seed)
    zips = list(urban)
    rnd.shuffle(zips)
    trap, none_fit, used = [], [], set()
    for z in zips:
        o = g.zip_origin(z)
        county = sorted(o.counties)[0] if o.counties else z
        if county in used:
            continue
        days = list(DAYS)
        rnd.shuffle(days)
        for d in days:
            p = with_fixed(persona("x", z, d, "x"))
            c = classify(p, sites, (o.lat, o.lon))
            if not c["rows"]:
                continue
            if len(trap) < 3 and c["no_docs"] and c["rows"][0][2] is False:
                trap.append((z, d, c))
                used.add(county)
                break
            if len(none_fit) < 2 and c["asks"] and not c["no_docs"] and not c["unknown"]:
                none_fit.append((z, d, c))
                used.add(county)
                break
        if len(trap) == 3 and len(none_fit) == 2:
            break
    rows = [persona(f"d{i + 1:04d}", z, d, "trap") for i, (z, d, _) in enumerate(trap)] + \
           [persona(f"d{i + 4:04d}", z, d, "none_fit") for i, (z, d, _) in enumerate(none_fit)]
    with open(a.out, "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    for r, (_, _, c) in zip(rows, trap + none_fit):
        print(r["persona_id"], r["stratum"], r["origin"]["zip"], r["when"]["date"], "| nearest fitting:",
              [(round(m), sid[:40], {True: "no docs", False: "asks docs", None: "unknown"}[ok]) for m, sid, ok in c["rows"][:4]])
    print(f"{len(rows)} cases -> {a.out} (sites {version})")


if __name__ == "__main__":
    main()
