"""Turn latency vs. number of readings per model (1 greedy + S sampled) on the real model.

    ../.venv312/bin/python scripts/bench_draws.py --reps 3 --draws 2,3,4 --out eval/results/bench_draws.json

S=2,3,4 means 3,4,5 readings. Everything else is the production engine; travel uses the distance estimate so the
timing measures the engine and the model, not the Routes API. Configurations are interleaved per message so provider
load drift hits every setting alike."""
from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import os
import statistics
import time

from foodpath.app.container import build
from foodpath.core.models import ErrorEvent, PlanEvent, QuestionEvent, SessionState
from foodpath.core.turn import handle_turn

ORIGIN = {"lat": 41.6764, "lon": -86.2520, "label": "South Bend, IN", "precision": "town", "zipcode": "46601",
          "county": "St. Joseph", "map_query": "South Bend, IN", "counties": ["St. Joseph"]}
MESSAGES = [
    "I need food tomorrow.",
    "I need groceries this Saturday morning, I don't have a car.",
    "Is there a pantry open tonight? I only have my ID.",
    "I'm a senior and need a hot meal today around noon.",
    "We are a family of four and need food for the weekend, we can take the bus.",
]


async def one(deps, cfg, text):
    state = SessionState.new("bench", None)
    usage: dict = {}
    t0 = time.monotonic()
    kind, err = "none", None
    async for ev in handle_turn(state, text, deps, cfg, usage, origin=ORIGIN):
        if isinstance(ev, PlanEvent):
            kind = "plan"
        elif isinstance(ev, QuestionEvent):
            kind = "question"
        elif isinstance(ev, ErrorEvent):
            kind, err = "error", ev.code
        elif type(ev).__name__ == "AnswerEvent":
            kind = "answer"
    return {"seconds": round(time.monotonic() - t0, 2), "result": kind, "error": err, "calls": usage.get("calls", 0),
            "tokens_in": usage.get("tokens_in", 0), "tokens_out": usage.get("tokens_out", 0)}


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--draws", default="2,3,4")
    ap.add_argument("--out", default="eval/results/bench_draws.json")
    a = ap.parse_args()
    env = {**os.environ, "LLM_BACKEND": "openrouter", "MODEL_ID": "qwen/qwen3-32b", "SITE_REPO": "memory",
           "SITES_URI": "data/in211-in-20261127-geo.json.gz", "SESSION_STORE": "memory", "USER_STORE": "memory",
           "QUOTA_STORE": "memory", "CRYPTO": "local", "METRICS": "stdout", "AUTH": "none", "CMS": "off", "TRAVEL": "estimate",
           "OPENROUTER_API_KEY_FILE": "~/.config/foodpath/openrouter.key"}
    c = build(env)
    draws = [int(x) for x in a.draws.split(",")]
    rows = []
    for rep in range(a.reps):
        for i, text in enumerate(MESSAGES):
            for s in draws:
                cfg = dataclasses.replace(c.cfg, s_draws_intake=s, s_draws_receivers=s, s_draws_retriever=s, seed=rep)
                r = await one(c.deps, cfg, text)
                rows.append({"readings": s + 1, "rep": rep, "message": i, **r})
                print(json.dumps(rows[-1]), flush=True)
    summary = {}
    for s in draws:
        rs = [r for r in rows if r["readings"] == s + 1 and r["result"] != "error"]
        secs = sorted(r["seconds"] for r in rs)
        summary[s + 1] = {"turns": len(rs), "errors": sum(1 for r in rows if r["readings"] == s + 1) - len(rs),
                          "median_s": statistics.median(secs) if secs else None,
                          "mean_s": round(statistics.mean(secs), 2) if secs else None,
                          "p90_s": secs[min(len(secs) - 1, int(0.9 * len(secs)))] if secs else None,
                          "mean_calls": round(statistics.mean(r["calls"] for r in rs), 1) if rs else None,
                          "mean_tokens": round(statistics.mean(r["tokens_in"] + r["tokens_out"] for r in rs)) if rs else None,
                          "questions": sum(1 for r in rs if r["result"] == "question"),
                          "plans": sum(1 for r in rs if r["result"] == "plan")}
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    json.dump({"rows": rows, "summary": summary}, open(a.out, "w"), indent=1)
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
