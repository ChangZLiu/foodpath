"""Sensitivity of plan correctness to the travel-time limit (main table, 213 untyped cases).

The checks judge "reachable" with the straight-line estimate (core/travel.estimate) and a 40-minute limit, which a
chat model without our data cannot know. Here the recommended place is given slack for estimation error: it counts as
reachable if its estimated time is within 60 or 90 minutes. Each case's reference answer (verified / unverified /
none) stays as it is, because the person still said 40 minutes. (Raising the person's own limit instead turns cases
with no fitting place into cases with one, and penalises a system for keeping to the 40 minutes the person stated.)

    PYTHONPATH=backend python -m evaluation.sensitivity
"""
from __future__ import annotations

from evaluation import check as C
from evaluation.common import DEFAULTS, ROOT, read_jsonl, with_fixed
from evaluation.paper_numbers import MAIN_FOODPATH, MAIN_ROWS, Scorer, exists


def kinds(limit: int) -> dict[str, str]:
    from foodpath.core.geo import Gazetteer
    sites, _ = C.load_sites(DEFAULTS["sites"])
    out = {}
    for p in read_jsonl(ROOT / "personas" / "v2.jsonl"):
        p = with_fixed(p)
        p = {**p, "travel": {**p["travel"], "max_minutes": limit}}
        o = Gazetteer.default().zip_origin(p["origin"]["zip"])
        f = C.feasible(p, sites, (o.lat, o.lon))
        out[p["persona_id"]] = "verified" if f["usable_sites"] else "unverified" if f["unknown_sites"] else "none"
    return out


def correct(s: Scorer, r: dict, kind: dict, limit: int) -> bool:
    c = s.top.get((r["system"], r["persona_id"]))
    clean = False
    if c and c["checks"]["exists"]:
        checks = dict(c["checks"])
        if c.get("est_minutes") is not None:
            checks["reachable"] = c["est_minutes"] <= limit
        clean = not any(v is False for v in checks.values())
    k, none = kind[r["persona_id"]], s.said_none(r, c)
    return (clean and not none) if k == "verified" else (none or clean) if k == "unverified" else none


def main():
    limits = (40, 60, 90)
    K40 = kinds(40)
    K = {t: K40 for t in limits}      # the person's limit stays 40 minutes (they said so); only the pick gets slack
    from collections import Counter
    print("cases by reference answer (40 minutes):", dict(Counter(K40.values())))
    rows = [("FoodPath (fixed engine)", "", "v2-full-fp-fix", "foodpath")] + \
        [(lbl if i == 0 else "", c, run, sysn) for lbl, conds in MAIN_ROWS for i, (c, run, sysn) in enumerate(conds)]
    print("| system | condition | " + " | ".join(f"{t} min" for t in limits) + " |")
    cache = {}
    for lbl, cond, run, sysn in rows:
        if not exists(run):
            continue
        s = cache.setdefault(run, Scorer(run))
        rs = [r for r in s.recs if r["system"] == sysn]
        vals = [100 * sum(correct(s, r, K[t], t) for r in rs) / len(rs) for t in limits]
        print(f"| {lbl} | {cond} | " + " | ".join(f"{v:.0f}%" for v in vals) + " |")


if __name__ == "__main__":
    main()
