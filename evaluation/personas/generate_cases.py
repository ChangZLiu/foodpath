"""Generate the test cases (v2): each case is one person (a profile), one starting point (a ZIP code) and one day.

    PYTHONPATH=backend python -m evaluation.personas.generate_cases --seed 2 --out evaluation/personas/v2.jsonl

Deterministic (no model): the same seed always gives the same cases. v1 (personas/v1.jsonl) was used while the engine
was being fixed and is the development set; v2 comes from a new seed and is the test set.

Profiles: 6 per stratum of personas/generate.STRATA (40), each a small variation (one document more or less, a way of
travel more or less, the app's date button or a typed first message). Each profile gets 2-3 starting points and each
starting point 2-3 days, in one ordinary week (Monday 2026-12-07 to Saturday 2026-12-12; no holidays). The time of day
and the travel time stay fixed for everyone, as FoodPath's defaults (common.FIXED).

Starting points, by type (`origin.type`, reported separately so no type can hide another):
  new_pantry  the ZIP code of a food pantry found outside the 211 directory (sites added by web search and confirmed
              from the pantry's own pages): what 211, and a model that learned from the web, most likely miss. Its
              days are only days that pantry is open (`origin.anchor_site_id`), on purpose: these cases are there
              to show whether a system finds such a pantry. Not given to the hot-meal profiles (the added places
              are all pantries).
  covered     a ZIP code with a 211 food pantry in it and no added pantry within 10 miles: where the directory is
              enough. Its days are days that 211 pantry is open (`origin.anchor_site_id`), as for new_pantry, so the
              two types are built the same way and differ only in whether the pantry is in 211.
  sparse      a ZIP code with no food place within 5 miles: often the right answer is that nothing fits.
Each case also records, from a scan of all the data with the checks (check.feasible, at check time), whether any place
fits and whether one of the added pantries does."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import random
from pathlib import Path

from evaluation.common import BACKEND, DEFAULTS, FIXED, ROOT, write_jsonl
from evaluation.personas.generate import NEED, STRATA, day_text

WEEK = [dt.date(2026, 12, 7) + dt.timedelta(days=i) for i in range(6)]       # Monday .. Saturday
TYPES = (("new_pantry", 0.55), ("covered", 0.30), ("sparse", 0.15))
DOC_POOL = ["photo_id", "proof_of_address", "proof_of_income", "social_security", "insurance_card", "birth_certificate"]
ADDED = "Found by web search"                       # Site.source of the pantries added outside 211


def site_pools():
    from evaluation.check import load_sites, windows_on
    from foodpath.core.geo import Gazetteer, miles
    sites, version = load_sites(DEFAULTS["sites"])
    g = Gazetteer.default()
    food = [s for s in sites.values() if "Food Assistance" in s.categories and g.site_point(s)]
    added = [s for s in food if s.source.startswith(ADDED)]
    anchors = []
    for s in added:
        days = [d for d in WEEK if windows_on(s, d)]
        if days:
            z = s.zipcode if s.zipcode in g.zips else g.nearest_zip(g.site_point(s))[0]
            anchors.append((s.site_id, z, days))
    added_pts = [g.site_point(s) for s in added]
    by_zip: dict[str, int] = {}
    for s in food:
        if not s.source.startswith(ADDED):
            by_zip[s.zipcode] = by_zip.get(s.zipcode, 0) + 1
    covered = []
    for s in food:
        if s.source.startswith(ADDED) or s.zipcode not in g.zips:
            continue
        if any(miles(g.zips[s.zipcode][:2], p) <= 10 for p in added_pts):
            continue
        days = [d for d in WEEK if windows_on(s, d)]
        if days:
            covered.append((s.site_id, s.zipcode, days))
    covered.sort()
    food_pts = [g.site_point(s) for s in food]
    sparse = sorted(z for z, v in g.zips.items() if all(miles(v[:2], p) > 5 for p in food_pts))
    anchors.sort()
    return anchors, covered, sparse, version


def profile(rng: random.Random, i: int) -> dict:
    name, modes, docs, elig, typed = STRATA[i % len(STRATA)]
    variant = i // len(STRATA)          # 0..4 within the stratum
    modes, docs = list(modes), list(docs)
    if variant in (1, 3) and docs:      # one document more (a person rarely has none and then some)
        extra = [d for d in DOC_POOL if d not in docs]
        docs.append(rng.choice(extra))
    if variant == 2 and len(docs) > 1:  # one document less
        docs.remove(rng.choice(docs[1:]))
    if variant == 4 and "drive" not in modes and name != "hot_meal":
        modes.append("drive")           # can get a ride
    return {"profile_id": f"pr{i + 1:03d}", "stratum": name, "modes": modes, "docs": docs, "elig": elig,
            "typed": typed if variant % 2 == 0 else None}       # half type a sentence, half tap the app's date button


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=2)
    ap.add_argument("--profiles", type=int, default=48)
    ap.add_argument("--out", default=str(ROOT / "personas" / "v2.jsonl"))
    a = ap.parse_args()
    rng = random.Random(a.seed)
    anchors, covered, sparse, version = site_pools()
    rng.shuffle(anchors)
    rng.shuffle(covered)
    profiles = [profile(rng, i) for i in range(a.profiles)]
    slots = [(pi, k) for pi, pr in enumerate(profiles) for k in range(rng.choice((2, 3)))]
    # address types by quota, not by chance: hot-meal profiles first take the covered and sparse slots
    want = {t: round(w * len(slots)) for t, w in TYPES}
    want["new_pantry"] = len(slots) - want["covered"] - want["sparse"]
    order = sorted(range(len(slots)), key=lambda n: (profiles[slots[n][0]]["stratum"] != "hot_meal", rng.random()))
    kinds: dict[int, str] = {}
    for n in order:
        hot = profiles[slots[n][0]]["stratum"] == "hot_meal"
        choices = [t for t in ("covered", "sparse") if want[t] > 0] if hot else [t for t, _ in TYPES if want[t] > 0]
        t = max(choices, key=lambda t: want[t]) if choices else "covered"
        kinds[n] = t
        want[t] -= 1
    cases, ni, ci = [], 0, 0
    for n, (pi, _) in enumerate(slots):
        pr, kind, anchor = profiles[pi], kinds[n], None
        k = rng.choice((2, 3))
        if kind in ("new_pantry", "covered"):     # only days the anchor pantry is open (fewer when it opens less)
            pool = anchors if kind == "new_pantry" else covered
            idx = ni if kind == "new_pantry" else ci
            anchor, z, open_days = pool[idx % len(pool)]
            if kind == "new_pantry":
                ni += 1
            else:
                ci += 1
            days = sorted(rng.sample(open_days, min(k, len(open_days))))
        else:
            z, days = rng.choice(sparse), sorted(rng.sample(WEEK, k))
        for d in days:
            text = day_text(d, d)
            cases.append({
                "persona_id": f"c{len(cases) + 1:04d}", "profile_id": pr["profile_id"], "stratum": pr["stratum"],
                "origin": {"zip": z, "state": "IN", "type": kind, **({"anchor_site_id": anchor} if anchor else {})},
                "need": {"category": NEED.get(pr["stratum"], "groceries")},
                "when": {"date": d.isoformat()},
                "travel": {"modes": pr["modes"]},
                "documents": pr["docs"], "eligibility": pr["elig"],
                "cooking": "none" if pr["stratum"] == "hot_meal" else "cook",
                "health": [], "language": "en",
                "opening": pr["typed"].format(day=text) if pr["typed"] else f"I need food on {text}",
                "opening_kind": "typed" if pr["typed"] else "app_date_button",
                "reveal_on_request": True,
            })
    out = Path(a.out)
    write_jsonl(out, cases)
    count = lambda key, val: sum(1 for c in cases if c["origin"]["type"] == val) if key == "type" else 0   # noqa: E731
    meta = {"generator": "evaluation/personas/generate_cases.py", "seed": a.seed, "profiles": a.profiles,
            "cases": len(cases), "by_origin_type": {t: count("type", t) for t, _ in TYPES},
            "week": [WEEK[0].isoformat(), WEEK[-1].isoformat()], "sites_version": version,
            "pools": {"new_pantry_anchors": len(anchors), "covered_anchors": len(covered), "sparse_zips": len(sparse)},
            "fixed": {"time_of_day": "any time on the case's date", "max_minutes": FIXED["max_minutes"]}}
    out.with_suffix(".meta.json").write_text(json.dumps(meta, indent=1) + "\n")
    print(json.dumps(meta, indent=1))


if __name__ == "__main__":
    main()
