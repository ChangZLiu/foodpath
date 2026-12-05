"""Read the chat models' logged answers again with the current extractor, without asking the models again.

    PYTHONPATH=backend python -m evaluation.reextract --run v2-llm-pilot-one-kb      # writes runs/v2-llm-pilot-one-kb-rx

For every chat-model record of the run, the answers in its turns go through extract.places as in a run, and the
record's places, excluded places, answer kind and final kind are replaced. FoodPath records (read from its plan, not
extracted) are copied as they are. The new run keeps the original call log and adds the extractor's new calls
(purpose "extractor_rx"); its manifest names the source run and the extractor used. The source run is not changed."""
from __future__ import annotations

import argparse
import asyncio
import json
import shutil

from evaluation import extract
from evaluation.common import DEFAULTS, ROOT, CallLog, Chat, read_jsonl, with_fixed, write_jsonl


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--into", default="")
    ap.add_argument("--extractor-model", default=DEFAULTS["extractor_model"])
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    src, dst = ROOT / "runs" / a.run, ROOT / "runs" / (a.into or a.run + "-rx")
    if dst.exists():
        raise SystemExit(f"{dst} exists")
    dst.mkdir(parents=True)
    shutil.copy(src / "llm_calls.jsonl", dst / "llm_calls.jsonl")
    m = json.loads((src / "manifest.json").read_text())
    m["run_id"] = dst.name
    m["reextracted"] = {"from_run": a.run, "extractor_model": a.extractor_model, "backend": "openrouter",
                        "why": "answer kinds: an answer that says no place fits counts as such even with a closest option"}
    m["settings"] = {**m["settings"], "extractor_model": a.extractor_model}
    (dst / "manifest.json").write_text(json.dumps(m, indent=1) + "\n")
    persons = {p["persona_id"]: with_fixed(p) for p in read_jsonl(ROOT / m["personas"]["path"])}
    log = CallLog(dst / "llm_calls.jsonl")
    chat = Chat(log=log)
    sem = asyncio.Semaphore(a.workers)
    recs = read_jsonl(src / "records.jsonl")

    async def redo(r: dict) -> dict:
        answers = [t["system"]["text"] for t in r.get("turns") or [] if t["system"].get("type") == "text"]
        if r["system"] == "foodpath" or not answers:
            return r
        async with sem:
            log.ctx = {"persona_id": r["persona_id"], "system": r["system"]}
            places, excluded, answer, _ = await extract.places(chat, a.extractor_model, answers, persons[r["persona_id"]])
        kind = "no_match" if answer == "none_fits" else "plan" if places else "deferred"
        return {**r, "run_id": dst.name, "places": places, "excluded": excluded,
                "final": {**r["final"], "kind": kind, "answer": answer}, "reextracted": True}

    try:
        out = await asyncio.gather(*(redo(r) for r in recs))
    finally:
        await chat.aclose()
    write_jsonl(dst / "records.jsonl", out)
    print(f"{dst.name}: {sum(1 for r in out if r.get('reextracted'))} records re-read")


if __name__ == "__main__":
    asyncio.run(main())
