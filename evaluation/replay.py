"""Five readings vs one, on the same message: replay a 5-reading FoodPath run offline from its logged model answers.

For every turn that answers a question about documents or groups (eligibility), the engine is replayed with exactly
the history of the real run (all five readings up to that turn), then that one message is read twice from the same
logged answers: once with all five readings, once with only the greedy one (as ENGINE_S_DRAWS_*=0 would; the greedy
reading is samples[0], made at temperature 0, the same request the 1-reading engine sends). The facts compared are
the ones the engine holds right after reading the message (the turn's first intake packet, before anything else in
the turn), scored against the case's true facts (facts.py). No model is called.

Check of faithfulness: with all five readings the replay must give the facts the real run recorded after that turn
(turn["facts"]); the share that matches is printed, and only matching turns are compared.

    PYTHONPATH=backend python -m evaluation.replay typed-full-fp5 [--exclude c0020-b,...]
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import dataclasses
import json
from collections import Counter, defaultdict
from math import comb

from evaluation.common import ROOT, read_jsonl, with_fixed
from evaluation.facts import score
from evaluation.perturn import FP_KEYS
from evaluation.report import sim_slips

FIELDS2 = ("documents", "eligibility")


class Diverged(Exception):
    """the replayed engine asked for a model call the real run did not make (its path left the logged one)."""


class Stop(Exception):
    """the turn's first reading is taken: the rest of the turn is not needed."""


class Replay:
    """LLMPort answering from the run's logged calls, per role in the order they were made."""

    def __init__(self, queues: dict[str, list[list[str]]]):
        self.q = {k: list(v) for k, v in queues.items()}

    def fork(self) -> "Replay":
        return Replay(self.q)

    def _next(self, role: str) -> list[str]:
        if not self.q.get(role):
            raise Diverged(role)
        return self.q[role].pop(0)

    async def complete(self, req):
        from foodpath.core.models import LLMResult
        texts = self._next(req.role)
        return LLMResult(text=texts[0])          # greedy: the first of a logged group of readings

    async def sample(self, req, n):
        from foodpath.core.models import LLMResult
        texts = self._next(req.role)
        if len(texts) != n + 1:
            raise Diverged(f"{req.role}: {len(texts)} logged readings, {n + 1} asked")
        return [LLMResult(text=t) for t in texts]


def kept_calls(run: str) -> dict[str, dict[str, list[list[str]]]]:
    """{persona: {role: [logged readings, in order]}} from each case's kept attempt (the last session it ran in;
    sessions are separated by the preflight calls of each launch)."""
    sess, last, rows = 0, {}, []
    for x in read_jsonl(ROOT / "runs" / run / "llm_calls.jsonl"):
        if x["purpose"] == "preflight":
            sess += 1
            continue
        p = x.get("persona_id")
        if p:
            last[p] = sess
        if p and x["purpose"].startswith("foodpath:") and isinstance(x.get("response"), list) and not x.get("error"):
            rows.append((sess, p, x["purpose"].split(":", 1)[1], x["response"]))
    out: dict = defaultdict(lambda: defaultdict(list))
    for s, p, role, resp in rows:
        if last[p] == s:
            out[p][role].append(resp)
    return out


def facts_of(state, packet) -> dict:
    """The facts a reading gives (as systems.engine_facts does from state.joint), from a packet."""
    from foodpath.core import turn as TR
    from foodpath.core.engine import intake as I
    needs = packet.greedy.artifact.get("needs") or []
    args = I.need_to_program_args(I.assume_none(needs[0])) if needs else None
    prog = dict(args or {})
    TR.mark_no_documents(state, [{"arguments": prog}])
    return {"documents": sorted(prog.get("available_documents") or []), "no_documents": bool(prog.get("no_documents")),
            "eligibility": sorted(prog.get("eligibility") or [])}


async def read_once(fp, state, message, llm, cfg, kw) -> tuple[dict | None, str]:
    """Run one turn on a copy of `state` until its first reading; the facts it gives, or None and why not."""
    from foodpath.core import turn as TR
    st = copy.deepcopy(state)
    deps = dataclasses.replace(fp.c.deps, llm=llm)
    got = {}
    real = TR.sender

    async def spy(run, *a, **k):
        pkt = await real(run, *a, **k)
        got["facts"] = facts_of(run.state, pkt)
        raise Stop

    TR.sender = spy
    try:
        async for _ in TR.handle_turn(st, message, deps, cfg, {}, **kw):
            pass
    except Stop:
        pass
    except Diverged as e:
        return None, f"diverged ({e})"
    finally:
        TR.sender = real
    return (got.get("facts"), "ok") if got else (None, "no reading this turn")


async def replay_case(fp, r, p, calls) -> list[dict]:
    from foodpath.core.geo import Gazetteer
    from foodpath.core.models import SessionState
    from foodpath.core.turn import handle_turn
    full = Replay(calls)
    one_cfg = dataclasses.replace(fp.c.cfg, s_draws_intake=0, s_draws_receivers=0, s_draws_retriever=0)
    origin = dataclasses.asdict(Gazetteer.default().zip_origin(p["origin"]["zip"]))
    origin["counties"] = list(origin["counties"])
    state = SessionState.new(p["persona_id"], None)
    typed = fp.settings.get("answers") == "type" or bool(p.get("typed"))
    T, out = r["turns"], []
    for i, t in enumerate(T):
        dated = not typed or p.get("opening_kind") == "app_date_button"
        kw = {"visit_date": p["when"]["date"]} if i == 0 and dated else {}
        if i == 0:
            kw["origin"] = origin
        prev = T[i - 1]["system"].get("fields") or [] if i else []
        fields = [f for f in FIELDS2 if any(k in " ".join(prev) for k in FP_KEYS[f])]
        if fields:
            five, why5 = await read_once(fp, state, t["person"], full.fork(), fp.c.cfg, kw)
            one, why1 = await read_once(fp, state, t["person"], full.fork(), one_cfg, kw)   # complete(): the greedy reading
            out.append({"persona_id": p["persona_id"], "turn": i, "fields": fields, "five": five, "one": one,
                        "why": (why5, why1), "recorded": t.get("facts")})
        try:                                    # advance the real history with all five readings
            async for _ in handle_turn(state, t["person"], dataclasses.replace(fp.c.deps, llm=full), fp.c.cfg, {}, **kw):
                pass
        except Diverged:
            break
    return out


def mcnemar(b: int, c: int) -> float:
    n = b + c
    return 1.0 if not n else min(1.0, 2 * sum(comb(n, i) for i in range(min(b, c) + 1)) / 2 ** n)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--exclude", default="")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    from evaluation.systems import FoodPath
    m = json.load(open(ROOT / "runs" / a.run / "manifest.json"))
    settings = {**m["settings"], "engine_backend": "bedrock"}      # a model client is built but never called
    fp = FoodPath(settings)
    persons = {x["persona_id"]: with_fixed(x) for x in read_jsonl(ROOT / "personas" / "v2-typed-all.jsonl")}
    calls = kept_calls(a.run)
    skip = {s for s in a.exclude.split(",") if s}
    recs = [r for r in read_jsonl(ROOT / "runs" / a.run / "records.jsonl")
            if r["final"]["kind"] != "error" and not sim_slips(r, persons[r["persona_id"]]) and r["persona_id"] not in skip]
    if a.limit:
        recs = recs[:a.limit]
    rows = []
    for r in recs:
        rows += await replay_case(fp, r, persons[r["persona_id"]], calls[r["persona_id"]])
    why = Counter(x["why"] for x in rows)
    print(f"{a.run}: {len(recs)} cases, {len(rows)} answer turns about documents / groups; replay status {dict(why)}")
    path = ROOT / "checks" / f"{a.run}.replay.jsonl"
    path.write_text("".join(json.dumps(x) + "\n" for x in rows))
    for f in FIELDS2:
        key = {"documents": ("documents", "no_documents"), "eligibility": ("eligibility",)}[f]
        both = [x for x in rows if f in x["fields"] and x["five"] and x["one"] and x["recorded"]]
        faithful = [x for x in both if all(x["five"][k] == x["recorded"].get(k) for k in key)]
        pairs = []
        for x in faithful:
            p = persons[x["persona_id"]]
            pairs.append((score(p, {**x["recorded"], **x["five"]})[f], score(p, {**x["recorded"], **x["one"]})[f]))
        n = len(pairs)
        five, one = sum(a_ for a_, _ in pairs), sum(b for _, b in pairs)
        b, c = sum(x and not y for x, y in pairs), sum(y and not x for x, y in pairs)
        differ = sum(1 for x in faithful if any(x["five"][k] != x["one"][k] for k in key))
        print(f"  {f:12s} replayed {len(both)}, faithful {len(faithful)} ({100 * len(faithful) / max(1, len(both)):.0f}%); "
              f"right: 5 readings {five}/{n} ({100 * five / max(1, n):.1f}%), greedy only {one}/{n} "
              f"({100 * one / max(1, n):.1f}%); readings changed the value in {differ}; only 5 right {b}, only 1 right {c}, "
              f"McNemar p={mcnemar(b, c):.3g}")


if __name__ == "__main__":
    asyncio.run(main())
