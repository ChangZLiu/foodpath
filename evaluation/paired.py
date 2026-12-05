"""5 readings vs 1 reading, paired by case: the same typed cases through two FoodPath runs that differ only in
ENGINE_S_DRAWS_*. A case counts when it finished in both runs and the simulated
person kept its own facts in both (report.sim_slips); --exclude drops more (e.g. a case whose kept attempt had a
model call fail silently into the reader's word lists). Per fact, over cases where both runs asked about it: right
right after the first answer; wrong and used (wrong first, still wrong at the end). Per case: right at the end, all
six facts, plan correct. Exact two-sided McNemar on the discordant pairs.

    PYTHONPATH=backend python -m evaluation.paired typed-full-fp5 typed-full-fp1
    PYTHONPATH=backend python -m evaluation.paired typed-full-14b-5 typed-full-14b-1 --exclude c0020-b,c0065-b
"""
from __future__ import annotations

import argparse
from math import comb

from evaluation.common import ROOT, read_jsonl, with_fixed
from evaluation.facts import score
from evaluation.perturn import FIELDS4, FP_KEYS
from evaluation.report import sim_slips


def mcnemar(b: int, c: int) -> float:
    n = b + c
    if not n:
        return 1.0
    return min(1.0, 2 * sum(comb(n, i) for i in range(min(b, c) + 1)) / 2 ** n)


def per_case(r: dict, p: dict) -> dict:
    T = r["turns"]
    asked = {}
    for i, t in enumerate(T[:-1]):
        fields = " ".join(t["system"].get("fields") or [])
        for f, keys in FP_KEYS.items():
            if f not in asked and any(k in fields for k in keys):
                asked[f] = T[i + 1].get("facts")
    fin = score(p, r.get("engine_facts"))
    out = {"final": fin, "first": {}, "used_wrong": {}}
    for f, facts in asked.items():
        ok = bool(facts) and score(p, facts)[f]
        out["first"][f] = ok
        out["used_wrong"][f] = (not ok) and not fin[f]
    return out


def compare(a: str, b: str, exclude: set[str]) -> list[str]:
    from evaluation.paper_numbers import Scorer
    persons = {p["persona_id"]: with_fixed(p) for p in read_jsonl(ROOT / "personas" / "v2-typed-all.jsonl")}
    sa, sb = Scorer(a), Scorer(b)
    ra = {r["persona_id"]: r for r in sa.recs}
    rb = {r["persona_id"]: r for r in sb.recs}
    ok = lambda r: r["final"]["kind"] != "error" and not sim_slips(r, persons[r["persona_id"]])
    ids = sorted(i for i in ra.keys() & rb.keys() if ok(ra[i]) and ok(rb[i]) and i not in exclude)
    A = {i: per_case(ra[i], persons[i]) for i in ids}
    B = {i: per_case(rb[i], persons[i]) for i in ids}
    out = [f"## {a} vs {b}: {len(ids)} paired cases", "",
           f"| measure | n | {a} | {b} | {a} only | {b} only | McNemar p |", "|---|---|---|---|---|---|---|"]

    def row(name, pairs):
        n = len(pairs)
        x, y = sum(p for p, _ in pairs), sum(q for _, q in pairs)
        b1, c1 = sum(p and not q for p, q in pairs), sum(q and not p for p, q in pairs)
        out.append(f"| {name} | {n} | {x} ({100 * x / n:.1f}%) | {y} ({100 * y / n:.1f}%) | {b1} | {c1} | "
                   f"{mcnemar(b1, c1):.4g} |" if n else f"| {name} | 0 |||||")

    for f in FIELDS4:
        both = [i for i in ids if f in A[i]["first"] and f in B[i]["first"]]
        row(f"{f}: right after first answer", [(A[i]["first"][f], B[i]["first"][f]) for i in both])
        row(f"{f}: wrong and used", [(A[i]["used_wrong"][f], B[i]["used_wrong"][f]) for i in both])
        row(f"{f}: right at the end", [(A[i]["final"][f], B[i]["final"][f]) for i in ids])
    row("all six facts right at the end", [(A[i]["final"]["all"], B[i]["final"]["all"]) for i in ids])
    row("plan correct", [(sa.correct(ra[i]), sb.correct(rb[i])) for i in ids])
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("--exclude", default="")
    x = ap.parse_args()
    print("\n".join(compare(x.a, x.b, {s for s in x.exclude.split(",") if s})))
