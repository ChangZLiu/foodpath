"""Facts read by a chat model: after a run, each conversation is given back to a model, which writes down, once and
greedy (temperature 0 where the model allows it), what the person said about themselves, in the six fields of the
facts-read score (facts.py: day, kind, documents, eligibility, modes, cooking). Scored by code against the case's
true facts, the same way as FoodPath's own facts (record["engine_facts"]: the facts its five readings, grounding and
receivers settled on). No new conversation is held; the logged transcripts are read.

    PYTHONPATH=backend python -m evaluation.readout --run typed-pilot-ds-chat                 # each chat model reads its own
    PYTHONPATH=backend python -m evaluation.readout --run typed-pilot-ds-fp \
        --reader qwen.qwen3-32b-v1:0,us.anthropic.claude-opus-5-5,us.openai.gpt-5.5   # each reads FoodPath's
                                                       # conversations once: reading alone, on the very same words

Who reads: for a chat model's record, the same model (what it understood); for a FoodPath record, `--reader` (by
default FoodPath's own model: one read instead of five, on the same words). Writes checks/<run>.readout.jsonl and
reports/<run>.readout.md. Uses Bedrock (--region) or OpenRouter (--backend openrouter).

Conventions, the same as engine_facts so the two are scored alike: a group list that is unknown or "none" is [];
documents "none" sets no_documents, "unknown" is [] without it; modes or cooking unknown is None (wrong)."""
from __future__ import annotations

import argparse
import asyncio
import json
from collections import defaultdict

from evaluation.common import ROOT, CallLog, parse_json, read_jsonl, with_fixed, write_jsonl
from evaluation.facts import FIELDS, score

DOCS = ("photo_id", "proof_of_address", "proof_of_income", "birth_certificate", "social_security", "insurance_card")
GROUPS = ("senior", "family", "pregnant", "low_income", "homeless", "veteran", "disability")
MODES = ("walk", "transit", "bike", "drive")

READOUT = """You read a conversation between a person in Indiana looking for free food and an assistant. Today is {today}.
Write down what the person said about themselves, as one JSON object and nothing else:
{{"day": the weekday they need food ("mon".."sun"), or "unknown",
 "kind": "pantry" (groceries to take home) or "meal" (a hot meal to eat there), or "unknown",
 "documents": the documents they have, from {docs}; "none" if they said they have none; "unknown" if not said,
 "groups": the groups they belong to, from {groups}; "none" if none apply; "unknown" if not said,
 "modes": how they can get there, from {modes}; "unknown" if not said,
 "cooking": "cook" (can cook), "heat" (can only heat food), "none" (cannot cook or heat), or "unknown"}}
Use only what the person said; where they said something and then took it back, use what they meant in the end."""


def transcript(rec: dict) -> str:
    lines = []
    for t in rec.get("turns") or []:
        lines.append(f"PERSON: {t['person']}")
        s = t.get("system") or {}
        text = s.get("text") or ""
        if s.get("options"):
            text += "  [buttons: " + ", ".join(s["options"]) + "]"
        if text:
            lines.append(f"ASSISTANT: {text}")
    return "\n".join(lines)


def to_facts(j: dict) -> dict:
    """The model's readout in engine_facts' shape."""
    def lst(v, allowed):
        if isinstance(v, str):
            v = [v]
        return sorted({str(x).strip().lower() for x in (v or []) if str(x).strip().lower() in allowed})
    docs, groups, modes = j.get("documents"), j.get("groups"), j.get("modes")
    day = str(j.get("day") or "").strip().lower()[:3]
    kind = str(j.get("kind") or "").strip().lower()
    cook = str(j.get("cooking") or "").strip().lower()
    m = lst(modes, MODES)
    return {"day": day if day in ("mon", "tue", "wed", "thu", "fri", "sat", "sun") else None,
            "kind": kind if kind in ("pantry", "meal") else None,
            "documents": lst(docs, DOCS), "no_documents": str(docs).strip().lower() == "none",
            "eligibility": lst(groups, GROUPS), "modes": m or None,
            "cooking": cook if cook in ("cook", "heat", "none") else None}


def readers(rec: dict, manifest: dict, wanted: list[str]) -> list[tuple[str, bool]]:
    """[(model id, thinking off as FoodPath's engine runs it)]: a chat model reads its own conversation; FoodPath's
    conversations are read by each of `wanted` (default FoodPath's own model)."""
    s = rec["system"]
    if s.startswith("bedrock:"):
        return [(s.split(":", 1)[1].split("+")[0], False)]
    own = manifest["settings"]["foodpath_model"]
    return [(w, w == own) for w in (wanted or [own])]


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--reader", default="", help="comma-separated models that each read FoodPath's conversations once "
                                                 "(default: FoodPath's own model)")
    ap.add_argument("--backend", choices=("bedrock", "openrouter"), default="bedrock")
    ap.add_argument("--region", default="us-east-1")
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    rd = ROOT / "runs" / a.run
    m = json.loads((rd / "manifest.json").read_text())
    persons = {p["persona_id"]: with_fixed(p) for p in read_jsonl(ROOT / m["personas"]["path"])}
    recs = [r for r in read_jsonl(rd / "records.jsonl") if r.get("turns")]
    from evaluation import clock
    today = m["settings"].get("frozen_now") or m["settings"]["today"]
    f = clock.parse(today[:10])
    today_text = f"{clock.expected_line(f)} ({f.date().isoformat()})"
    log = CallLog(rd / "llm_calls.jsonl")
    if a.backend == "bedrock":
        from evaluation.common import BedrockChat
        chat = BedrockChat(a.region, log=log)
    else:
        from evaluation.common import Chat
        chat = Chat(log=log)
    sem = asyncio.Semaphore(a.workers)
    system = READOUT.format(today=today_text, docs=", ".join(DOCS), groups=", ".join(GROUPS), modes=", ".join(MODES))

    async def one(r, model, own):
        user = "Conversation:\n" + transcript(r) + "\n\nThe JSON:" + (" /no_think" if own and "qwen" in model else "")
        async with sem:
            log.ctx = {"persona_id": r["persona_id"], "system": r["system"], "reader": model}
            try:
                out = await chat(model, [{"role": "system", "content": system}, {"role": "user", "content": user}],
                                 json_mode=True, temperature=0.0, max_tokens=4000, purpose="readout")
                j = parse_json(out["text"])
            except Exception as e:      # recorded, scored as nothing read
                out, j = {"text": f"ERROR {e}"}, None
        facts = to_facts(j) if isinstance(j, dict) else None
        return {"system": r["system"], "persona_id": r["persona_id"], "reader": model, "facts": facts,
                "raw": out["text"][:2000], "score": score(persons[r["persona_id"]], facts)}

    try:
        wanted = [x.strip() for x in a.reader.split(",") if x.strip()]
        rows = await asyncio.gather(*(one(r, mdl, own) for r in recs for mdl, own in readers(r, m, wanted)))
    finally:
        await chat.aclose()
    write_jsonl(ROOT / "checks" / f"{a.run}.readout.jsonl", rows)
    # FoodPath's own facts (five readings and the engine) on the same cases, for comparison
    engine = [{"system": "foodpath (engine: 5 readings)", "persona_id": r["persona_id"],
               "score": score(persons[r["persona_id"]], r.get("engine_facts"))}
              for r in recs if r["system"] == "foodpath" and r.get("engine_facts") is not None]
    by = defaultdict(list)
    for x in engine + [{**x, "system": (f"{x['reader']}: one read of FoodPath's conversations" if x["system"] == "foodpath"
                                        else x["system"] + ": one read of its own conversation")} for x in rows]:
        by[x["system"]].append(x["score"])
    head = ["# Facts read: " + a.run, "",
            "Share of cases with each fact right (facts.py), against the case's true facts. Chat models: the model "
            "reads its own conversation once, greedy. FoodPath: its engine's facts (five readings per step, grounding) "
            "and, on the same conversations, one greedy read by its own model.", "",
            "| system | cases | " + " | ".join(FIELDS) + " | all |", "|" + "---|" * (3 + len(FIELDS))]
    for s, sc in by.items():
        head.append(f"| {s} | {len(sc)} | " + " | ".join(f"{100 * sum(x[k] for x in sc) / len(sc):.0f}%"
                                                         for k in (*FIELDS, "all")) + " |")
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / f"{a.run}.readout.md").write_text("\n".join(head) + "\n")
    print("\n".join(head))


if __name__ == "__main__":
    asyncio.run(main())
