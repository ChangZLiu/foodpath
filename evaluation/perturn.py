"""Facts read question by question: right after the person answers a question about a fact, does the system hold it
right? The same count for FoodPath and for chat models: measured in the dialogue, per question, not by
re-reading a finished conversation.

    PYTHONPATH=backend python -m evaluation.perturn --chat typed-pilot-ds-chat --foodpath typed-chat-fp5,typed-chat-fp1

FoodPath: the facts its engine held after each message (turn["facts"], no model call). Chat models: they keep no
facts we can see, so after each answer the conversation is cut there and the same model, greedy, writes down what it
has understood so far (readout.READOUT): one call per answered question, on the words it had at that moment.

Per fact (documents, groups, travel, cooking) and system: asked (the system asked about it), right after the first
answer, wrong then fixed later (asked again, right at the end), wrong and used (still wrong at the end: the plan is
made with it), right at the end. Cases where the simulated person broke its own facts (report.sim_slips) are left
out. Writes checks/<chat run>.perturn.jsonl and reports/perturn-<chat run>.md."""
from __future__ import annotations

import argparse
import asyncio
import json
import re
from collections import Counter, defaultdict

from evaluation.common import ROOT, CallLog, parse_json, read_jsonl, with_fixed, write_jsonl
from evaluation.facts import score
from evaluation.readout import DOCS, GROUPS, MODES, READOUT, to_facts
from evaluation.report import sim_slips

FIELDS4 = ("documents", "eligibility", "modes", "cooking")
# FoodPath's question fields; a chat model's question is read from its words
FP_KEYS = {"documents": ("available_documents",), "eligibility": ("eligibility",), "modes": ("travel",), "cooking": ("cooking",)}
CHAT_ASKS = {"documents": r"\b(id|ids|identification|documents?|paperwork|papers|proof of|driver'?s licen)",
             "eligibility": r"\b(senior|veteran|pregnan|children|kids|household|disabilit|income|housing|homeless|"
                            r"any of these groups|qualif|eligib|situation)",
             "modes": r"\b(get there|getting there|get to|travel|transportation|bus|car\b|drive|walk|ride)",
             "cooking": r"\b(cook|kitchen|stove|microwave|heat (?:up )?food|reheat)"}


def questions(text: str) -> str:
    """The sentences of a reply that ask something (end in "?"), lower-cased: a recommendation that says "bring your ID"
    or "take the bus" does not ask about documents or travel."""
    parts = re.split(r"(?<=[.?!])\s+|\n+", text or "")
    return " ".join(x for x in parts if x.strip().endswith("?")).lower()


def prefix_text(turns: list[dict], k: int) -> str:
    """The conversation up to and including the person's message in turn k (the system's reply to it left out)."""
    lines = []
    for i, t in enumerate(turns[:k + 1]):
        lines.append(f"PERSON: {t['person']}")
        if i < k and (t.get("system") or {}).get("text"):
            lines.append(f"ASSISTANT: {t['system']['text']}")
    return "\n".join(lines)


def tally(cases: list[tuple[dict, list[tuple[str, int, dict | None]], dict | None]]) -> dict:
    """cases: (person, [(field, answer turn, facts after it)], final facts) -> counts per field."""
    st = defaultdict(Counter)
    for p, answers, final in cases:
        by = defaultdict(list)
        for f, k, facts in answers:
            by[f].append((k, facts))
        fin = score(p, final)
        for f in FIELDS4:
            c = st[f]
            c["cases"] += 1
            c["right at the end"] += fin[f]
            if not by[f]:
                continue
            c["asked"] += 1
            first = sorted(by[f], key=lambda x: x[0])[0][1]
            ok = bool(first) and score(p, first)[f]
            c["right after first answer"] += ok
            c["asked again"] += len(by[f]) > 1
            c["wrong, fixed later"] += (not ok) and fin[f]
            c["wrong and used"] += (not ok) and not fin[f]
    return st


def foodpath_cases(run: str, persons: dict) -> list:
    out = []
    for r in read_jsonl(ROOT / "runs" / run / "records.jsonl"):
        p = persons[r["persona_id"]]
        if r["final"]["kind"] == "error" or sim_slips(r, p):
            continue
        T = r["turns"]
        answers = [(f, i + 1, T[i + 1].get("facts")) for i, t in enumerate(T[:-1])
                   for f, keys in FP_KEYS.items() if any(k in " ".join(t["system"].get("fields") or []) for k in keys)]
        out.append((p, answers, r.get("engine_facts")))
    return out


async def chat_cases(run: str, persons: dict, region: str, workers: int) -> dict[str, list]:
    rd = ROOT / "runs" / run
    m = json.loads((rd / "manifest.json").read_text())
    from evaluation import clock
    f = clock.parse((m["settings"].get("frozen_now") or m["settings"]["today"])[:10])
    system = READOUT.format(today=f"{clock.expected_line(f)} ({f.date().isoformat()})", docs=", ".join(DOCS),
                            groups=", ".join(GROUPS), modes=", ".join(MODES))
    from evaluation.common import BedrockChat
    log = CallLog(rd / "llm_calls.jsonl")
    chat = BedrockChat(region, log=log)
    sem = asyncio.Semaphore(workers)
    recs = [r for r in read_jsonl(rd / "records.jsonl")
            if r["system"].startswith("bedrock:") and r.get("turns") and not sim_slips(r, persons[r["persona_id"]])]

    async def read(r, k):
        model = r["system"].split(":", 1)[1].split("+")[0]
        async with sem:
            log.ctx = {"persona_id": r["persona_id"], "system": r["system"], "prefix_turn": k}
            try:
                out = await chat(model, [{"role": "system", "content": system},
                                         {"role": "user", "content": "Conversation:\n" + prefix_text(r["turns"], k) + "\n\nThe JSON:"}],
                                 json_mode=True, temperature=0.0, max_tokens=4000, purpose="readout_turn")
                j = parse_json(out["text"])
            except Exception:
                j = None
        return to_facts(j) if isinstance(j, dict) else None

    async def one(r):
        T = r["turns"]
        asked = [(f, i + 1) for i, t in enumerate(T[:-1]) for f, pat in CHAT_ASKS.items()
                 if re.search(pat, questions((t.get("system") or {}).get("text") or ""))]
        ks = sorted({k for _, k in asked} | {len(T) - 1})
        facts = dict(zip(ks, await asyncio.gather(*(read(r, k) for k in ks))))
        return r["system"], (persons[r["persona_id"]], [(f, k, facts[k]) for f, k in asked], facts[len(T) - 1]), \
            {"system": r["system"], "persona_id": r["persona_id"], "asked": asked, "facts": {str(k): v for k, v in facts.items()}}

    try:
        res = await asyncio.gather(*(one(r) for r in recs))
    finally:
        await chat.aclose()
    write_jsonl(ROOT / "checks" / f"{run}.perturn.jsonl", [x[2] for x in res])
    by = defaultdict(list)
    for s, case, _ in res:
        by[s].append(case)
    return by


def table(rows: dict[str, dict]) -> list[str]:
    out = []
    for f in FIELDS4:
        out += ["", f"### {f}", "", "| system | cases | asked | right after first answer | asked again | wrong, fixed later | "
                "wrong and used | right at the end |", "|---|---|---|---|---|---|---|---|"]
        for s, st in rows.items():
            c = st[f]
            pa = lambda k: f"{c[k]} ({100 * c[k] / c['asked']:.0f}%)" if c["asked"] else "–"  # noqa: E731
            out.append(f"| {s} | {c['cases']} | {c['asked']} | {pa('right after first answer')} | {c['asked again']} | "
                       f"{c['wrong, fixed later']} | {c['wrong and used']} | {100 * c['right at the end'] / c['cases']:.0f}% |")
    return out


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chat", default="", help="a run of chat models on typed cases (Bedrock)")
    ap.add_argument("--foodpath", default="", help="comma-separated FoodPath runs on the same cases (per-turn facts)")
    ap.add_argument("--region", default="us-east-1")
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    # every typed case, the 10 no-documents ones included (personas/v2-typed-all.jsonl holds v2-typed.jsonl too)
    persons = {p["persona_id"]: with_fixed(p) for p in read_jsonl(ROOT / "personas" / "v2-typed-all.jsonl")}
    rows = {}
    for run in [x for x in a.foodpath.split(",") if x]:
        rows[f"foodpath ({run})"] = tally(foodpath_cases(run, persons))
    if a.chat:
        for s, cases in (await chat_cases(a.chat, persons, a.region, a.workers)).items():
            rows[s.split(":", 1)[1]] = tally(cases)
    name = a.chat or "foodpath"
    text = ["# Facts read question by question: " + name, "",
            "Right after the person answers a question about the fact, is it held right? FoodPath: its engine's facts "
            "after that message. Chat models: the same model reads the conversation up to that answer and writes down "
            "what it has understood. Percentages of the cases where the fact was asked."] + table(rows)
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / f"perturn-{name}.md").write_text("\n".join(text) + "\n")
    print("\n".join(text))


if __name__ == "__main__":
    asyncio.run(main())
