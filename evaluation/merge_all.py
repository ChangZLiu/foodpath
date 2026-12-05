"""Join every run the paper uses with its no-documents counterpart, over the whole
test set: 218 untyped cases (personas/v2-all.jsonl) and 436 typed ones (personas/v2-typed-all.jsonl). Each joined run
is all-<main run>; paper_numbers.main_run() reads it in place of the main run.

    PYTHONPATH=backend python -m evaluation.merge_all            # builds the joins whose sources are all present

A source is (run, systems or None for all, suffix added to the system names): the no-documents runs name a chat
model's "all at once" condition without a suffix, the merged Claude run full-213c with "@once". Existing joins are
left alone unless --rebuild."""
from __future__ import annotations

import argparse
import json
import shutil

from evaluation import check, report
from evaluation.common import ROOT, read_jsonl, sha256
from evaluation.merge import aux_of, check_cases, copy_records

C5 = ("us.anthropic.claude-opus-5-5", "us.anthropic.claude-haiku-5-5")
QG = ("us.openai.gpt-5.5", "us.openai.gpt-5.6-luna", "qwen.qwen3-32b-v1:0")


def names(models, suffix=""):
    return {f"bedrock:{m}{suffix}" for m in models}


U, T = "personas/v2-all.jsonl", "personas/v2-typed-all.jsonl"
PLAN = {
    # untyped, Llama 3.3 70B simulated person
    "all-full-213c": (U, [("full-213c", None, ""),
                          ("v2-docs-chat-ask", names(C5, "+ask"), ""),
                          ("v2-docs-chat-once", names(C5), "@once"),
                          ("v2-docs-chat-search-ask", names(C5, "+search+ask"), ""),
                          ("v2-docs-chat-search-once", names(C5, "+search"), "@once"),
                          ("v2-docs-data-ask", None, ""),
                          ("v2-docs-data-once", None, "@once")]),
    "all-v2-qg-ask": (U, [("v2-qg-ask", None, ""), ("v2-docs-chat-ask", names(QG, "+ask"), "")]),
    "all-v2-qg-one": (U, [("v2-qg-one", None, ""), ("v2-docs-chat-once", names(QG), "")]),
    "all-v2-qg-search-ask": (U, [("v2-qg-search-ask", None, ""), ("v2-docs-chat-search-ask", names(QG, "+search+ask"), "")]),
    "all-v2-qg-search-one": (U, [("v2-qg-search-one", None, ""), ("v2-docs-chat-search-once", names(QG, "+search"), "")]),
    "all-v2-fp": (U, [("v2-full-fp-fix", None, ""), ("v2-docs-fp", None, "")]),
    "all-v2-fp-once": (U, [("v2-full-fp-once-fix", None, ""), ("v2-docs-fp-once", None, "")]),
    # untyped, DeepSeek V3.2 simulated person: FoodPath and Opus + our data
    "all-v2-ds-data-ask": (U, [("v2-ds-data-ask-fix", None, ""), ("v2-docs-ds-data-ask", None, "")]),
    # typed, DeepSeek V3.2
    "all-typed-full-chat": (T, [("typed-full-chat", None, ""), ("v2-docs-typed-chat", None, "")]),
    "all-typed-full-data-ask": (T, [("typed-full-data-ask", None, ""), ("v2-docs-typed-data-ask", None, "")]),
    "all-typed-full-fp5-fix": (T, [("typed-full-fp5-fix", None, ""), ("v2-docs-typed-fp5", None, "")]),
    # 5 vs 1 readings: the 426 cases ran on the engine before the category fix, the 10 new ones after it; both arms
    # of each pair are joined the same way, so the comparison stays paired case by case
    "all-typed-full-fp1-fix": (T, [("typed-full-fp1-fix", None, ""), ("v2-docs-typed-fp1", None, "")]),
    "all-typed-full-fp5": (T, [("typed-full-fp5", None, ""), ("v2-docs-typed-fp5", None, "")]),
    "all-typed-full-fp1": (T, [("typed-full-fp1", None, ""), ("v2-docs-typed-fp1", None, "")]),
    "all-typed-full-14b-5": (T, [("typed-full-14b-5", None, ""), ("v2-docs-typed-14b-5", None, "")]),
    "all-typed-full-14b-1": (T, [("typed-full-14b-1", None, ""), ("v2-docs-typed-14b-1", None, "")]),
}


def build(into: str, cases_rel: str, sources: list) -> str:
    rd = ROOT / "runs" / into
    cpath = ROOT / cases_rel
    cases = {p["persona_id"]: p for p in read_jsonl(cpath)}
    mans = []
    for run, _, _ in sources:
        m = json.loads((ROOT / "runs" / run / "manifest.json").read_text())
        check_cases(m, run, cases)
        mans.append(m)
    rd.mkdir(parents=True)
    base = mans[0]
    merged = {"run_id": into, "merged_from": [], "systems": {}, "aux_by_system": {}, "condition_by_system": {},
              "personas": {"path": cases_rel, "sha256": sha256(cpath), "ids": [], "n_run": 0},
              "settings": base["settings"], "sites_version": base.get("sites_version"),
              "environment": base.get("environment")}
    (rd / "manifest.json").write_text(json.dumps(merged, indent=1) + "\n")
    ids = set()
    for (run, systems, suffix), m in zip(sources, mans):
        copied = copy_records(run, rd, systems, None, set(), suffix)
        merged["merged_from"].append({"run_id": run, "records": copied, **aux_of(m), "environment": m.get("environment")})
        for name in copied:
            src_name = name[:-len(suffix)] if suffix else name
            merged["systems"][name] = (m.get("systems") or {}).get(src_name, {})
            merged["aux_by_system"].setdefault(name, aux_of(m))
            merged["condition_by_system"].setdefault(name, {k: m["settings"].get(k) for k in
                                                           ("disclosure", "single_turn", "knowledge", "ask_first", "search")})
        ids |= set(m["personas"]["ids"])
    merged["personas"].update(ids=sorted(ids), n_run=len(ids))
    (rd / "manifest.json").write_text(json.dumps(merged, indent=1) + "\n")
    check.run_checks(into)
    (ROOT / "reports" / f"{into}.md").write_text(report.build(into))
    per = {}
    for r in read_jsonl(rd / "records.jsonl"):
        per[r["system"]] = per.get(r["system"], 0) + 1
    return f"{into}: {len(ids)} cases, " + ", ".join(f"{k.replace('bedrock:', '')} {v}" for k, v in sorted(per.items()))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rebuild", action="store_true")
    a = ap.parse_args()
    for into, (cases, sources) in PLAN.items():
        missing = [r for r, _, _ in sources if not (ROOT / "runs" / r / "records.jsonl").exists()]
        if missing:
            print(f"{into}: waiting for {', '.join(missing)}")
            continue
        rd = ROOT / "runs" / into
        if rd.exists():
            if not a.rebuild:
                print(f"{into}: exists")
                continue
            shutil.rmtree(rd)
        print(build(into, cases, sources))


if __name__ == "__main__":
    main()
