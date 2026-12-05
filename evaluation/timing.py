"""How long each system itself took per case, without the simulated person, for the paper's cost section.

*System time* of a case = the sum of its turns' `latency.per_turn_s`: each turn is timed from the person's message to
the system's reply (systems.py), so the simulated person's replies and the place extractor (run after the conversation)
are outside it. A chat model's web searches are inside it (a real user waits for them).

*Waiting for a slot*: the eval's Bedrock client (common.BedrockChat) starts its timer before a call gets one of its
16 slots, shared in a run by every chat model, the simulated person and the extractor, so a call that queued there
carries the queueing in its time. Estimate per call: calls that started while fewer than 16 were in flight did not
queue; for each model, fit time = a + b * output tokens on those; a call that started with the pool full queued for
(its time - the fit), if positive. Call start = logged end ('at', whole seconds; +0.5) - logged seconds. FoodPath's
engine has its own pool (64 on Bedrock) and the main run never filled it, so nothing is removed from FoodPath.

    PYTHONPATH=backend python -m evaluation.timing v2-full-fp v2-qg-search-one ...
"""
from __future__ import annotations

import bisect
import datetime as dt
import json
import statistics as st
import sys
from collections import defaultdict

from evaluation.common import ROOT, read_jsonl

POOL = 16          # common.BedrockChat max_inflight


def _fit(xs, ys):
    mx, my = st.mean(xs), st.mean(ys)
    var = sum((x - mx) ** 2 for x in xs)
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / var if var else 0.0
    return my - b * mx, b


def slot_waits(run: str) -> dict:
    """{(persona_id, system): estimated seconds the system's own calls queued for a Bedrock slot}."""
    path = ROOT / "runs" / run / "llm_calls.jsonl"
    if not path.exists():
        return {}
    calls = []
    for x in read_jsonl(path):
        u = x.get("usage") or {}
        if ("seconds" not in u or x.get("backend") != "bedrock" or x["purpose"] == "preflight"
                or x["purpose"].startswith("foodpath")):
            continue
        end = dt.datetime.fromisoformat(x["at"]).timestamp() + 0.5
        calls.append({"s": end - u["seconds"], "e": end, "sec": u["seconds"], "out": u.get("tokens_out", 0),
                      "m": x["model"], "k": (x.get("persona_id"), x.get("system")),
                      "own": x["purpose"].startswith("baseline")})
    if not calls:
        return {}
    starts, ends = sorted(c["s"] for c in calls), sorted(c["e"] for c in calls)
    for c in calls:
        c["full"] = bisect.bisect_left(starts, c["s"]) - bisect.bisect_right(ends, c["s"]) >= POOL
    fits = {}
    for m in {c["m"] for c in calls}:
        free = [c for c in calls if c["m"] == m and not c["full"]]
        if len(free) > 20:
            fits[m] = _fit([c["out"] for c in free], [c["sec"] for c in free])
    waits: dict = defaultdict(float)
    for c in calls:
        if c["own"] and c["full"] and c["m"] in fits:
            a, b = fits[c["m"]]
            waits[c["k"]] += max(0.0, c["sec"] - (a + b * c["out"]))
    return waits


def system_times(run: str, system: str | None = None) -> dict:
    """{system: [(system seconds, slot-waiting removed, turns)]} over a run's finished cases."""
    waits = slot_waits(run)
    out: dict = defaultdict(list)
    for r in read_jsonl(ROOT / "runs" / run / "records.jsonl"):
        lat = r.get("latency") or {}
        if r["final"]["kind"] == "error" or not lat.get("per_turn_s") or (system and r["system"] != system):
            continue
        t = sum(lat["per_turn_s"])
        out[r["system"]].append((t, t - waits.get((r["persona_id"], r["system"]), 0.0), len(lat["per_turn_s"])))
    return out


def summary(v: list) -> dict:
    t, adj, n = zip(*v)
    return {"cases": len(v), "median_s": st.median(t), "median_adj_s": st.median(adj),
            "p90_adj_s": sorted(adj)[int(.9 * len(adj))], "per_reply_s": st.median(a / k for a, k in zip(adj, n))}


if __name__ == "__main__":
    for run in sys.argv[1:]:
        for s, v in sorted(system_times(run).items()):
            m = summary(v)
            print(f"{run:24s} {s[:46]:46s} n={m['cases']:3d} system {m['median_s']:5.1f}s  slot waiting removed "
                  f"{m['median_adj_s']:5.1f}s  p90 {m['p90_adj_s']:5.1f}s  per reply {m['per_reply_s']:4.1f}s")
