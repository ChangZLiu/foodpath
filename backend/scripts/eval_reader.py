"""How well the message reader (core/engine/reader.py) sorts and reads the labelled examples, against a real model.

    PYTHONPATH=. ../.venv312/bin/python scripts/eval_reader.py [env file, default local.selfhosted.env] [--show-all]

Each line of tests/data/message_reader_cases.jsonl: {"m": message, "ctx": the app's previous message (optional),
"route": expected route, "cond": expected rule ids, "other": expected uncovered conditions, "foods": words each
expected food must contain}. Prints route accuracy, condition and food accuracy, latency, and every miss."""
from __future__ import annotations

import asyncio
import json
import os
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

from foodpath.app.container import build
from foodpath.app.local import load_env_file
from foodpath.core.engine import reader as R
from foodpath.core.models import LLMRequest

CASES = Path(__file__).resolve().parent.parent / "tests" / "data" / "message_reader_cases.jsonl"


def score(case: dict, r: R.Reading | None) -> dict:
    route = r.route if r else "none"
    # conditions matter where they change an answer: the nutrition routes
    nutrition = case["route"] in R.NUTRITION_ROUTES
    cond_ok = not nutrition or sorted(r.conditions if r else []) == sorted(case.get("cond", []))
    other_ok = all(any(o in x or x in o for x in (r.other_conditions if r else [])) for o in case.get("other", []))
    foods = r.foods if r else []
    # each expected food: one of its spellings ("yogurt|yoghurt") in a food the reader kept
    food_ok = all(any(any(alt.rstrip("s") in f for alt in w.split("|")) for f in foods) for w in case.get("foods", []))
    # starting a new search or answering the one under way (only where the example says)
    new_ok = "new_search" not in case or (r is not None and r.new_search == case["new_search"])
    return {"route": route == case["route"], "cond": cond_ok and other_ok, "foods": food_ok, "new_search": new_ok}


async def main(env_file: str, show_all: bool) -> int:
    env = dict(os.environ)
    load_env_file(Path(env_file), env)           # the model's settings first: a file never overrides a value already set
    load_env_file(Path("local.env"), env)        # then the base settings
    env.setdefault("NUTRITION_RECS_ENABLED", "1")
    c = build(env)
    kb = c.deps.nutrition_qa
    cases = [json.loads(line) for line in CASES.read_text().splitlines() if line.strip()]
    sem = asyncio.Semaphore(4)

    async def one(case):
        async with sem:
            t0 = time.monotonic()
            ask = lambda msgs: _complete(c.deps.llm, msgs)   # noqa: E731
            r = await R.read(case["m"], case.get("ctx", ""), kb, ask, case.get("ctx_kind", ""))
            return case, r, time.monotonic() - t0
    results = await asyncio.gather(*(one(x) for x in cases))
    totals, misses, confusion = Counter(), [], Counter()
    for case, r, secs in results:
        s = score(case, r)
        totals.update(k for k, ok in s.items() if ok)
        if not all(s.values()) or show_all:
            misses.append((case, r, s))
        if not s["route"]:
            confusion[(case["route"], r.route if r else "none")] += 1
    n, lat = len(cases), [secs for _, _, secs in results]
    print(f"{n} cases, model {env.get('MODEL_ID', '?')}")
    for k in ("route", "cond", "foods", "new_search"):
        print(f"  {k:6} {totals[k]:3}/{n}  {100 * totals[k] / n:.0f}%")
    print(f"  latency median {statistics.median(lat):.2f}s, slowest {max(lat):.2f}s")
    by_route = Counter(x["route"] for x in cases)
    right = Counter(case["route"] for case, r, _ in results if r and r.route == case["route"])
    print("  per route: " + ", ".join(f"{k} {right[k]}/{v}" for k, v in sorted(by_route.items())))
    if confusion:
        print("  wrong routes (expected -> got): " + ", ".join(f"{a}->{b} x{k}" for (a, b), k in confusion.most_common()))
    for case, r, s in misses:
        bad = ",".join(k for k, ok in s.items() if not ok) or "ok"
        got = {"route": r.route, "cond": r.conditions, "other": r.other_conditions, "foods": r.foods, "new_search": r.new_search} if r else None
        print(f"\n  [{bad}] {case['m']!r}" + (f"  (after: {case['ctx'][:50]!r})" if case.get("ctx") else ""))
        print(f"     expected {{'route': {case['route']!r}, 'cond': {case.get('cond', [])}, 'other': {case.get('other', [])}, "
              f"'foods': {case.get('foods', [])}}}\n     got      {got}")
    return 0 if totals["route"] == n else 1


async def _complete(llm, messages):
    r = await llm.complete(LLMRequest(role="reader", messages=messages, max_tokens=220, temperature=0.0, purpose="reader"))
    return r.text


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    sys.exit(asyncio.run(main(args[0] if args else "local.selfhosted.env", "--show-all" in sys.argv)))
