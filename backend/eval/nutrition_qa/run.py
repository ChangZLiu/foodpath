"""Nutrition Q&A offline evals that run without NGQA files or a model (spec Evaluation plan):

  eval 5  real-phrasing robustness: routing, question-type and food-linking accuracy on hand-written colloquial questions
          (colloquial.jsonl; "ask" = the food must be asked about, never guessed)
  eval 2  pruning: node reduction per question (no NGQA gold here, so no tag recall)

Evals 1, 3, 4 and 6 need the NGQA test split and the local Qwen3-8B endpoint (see README in this folder).
Deterministic (no sampling, no model call: the fake model echoes the template). Writes eval/results/nutrition_qa_offline.json.

    python -m eval.nutrition_qa.run
"""
from __future__ import annotations

import asyncio
import json
import statistics
from pathlib import Path

from foodpath.adapters.llm_fake import FakeLLM
from foodpath.adapters.nutrition_files import load_qa
from foodpath.core.nutrition_qa import text as X
from foodpath.core.nutrition_qa.link import link_food
from foodpath.core.nutrition_qa.service import answer_nutrition_question

HERE = Path(__file__).resolve().parent
OUT = HERE.parents[0] / "results" / "nutrition_qa_offline.json"


def food_ok(expected, links, kb) -> bool:
    if expected is None:
        return True
    expected = expected if isinstance(expected, list) else [expected]
    if len(expected) != len(links):
        return False
    for e, link in zip(expected, links):
        if e == "ask":
            if link.resolved is not None or not link.candidates:
                return False
        elif link.resolved is None or not kb.foods[link.resolved].desc.lower().startswith(e.lower()):
            return False
    return True


async def main() -> dict:
    kb = load_qa()
    rows = [json.loads(line) for line in (HERE / "colloquial.jsonl").read_text().splitlines() if line.strip()]
    results, reductions = [], []
    for row in rows:
        q = row["q"]
        known, unknown = X.stated_conditions([q], kb)
        r = await answer_nutrition_question(q, kb, known, unknown, "en", FakeLLM())
        kind = X.question_kind(q)
        links = [link_food(m, kb) for m in X.mentions(q, kb, compare=kind == "compare")] if r.question_type not in ("out_of_scope",) else []
        routed = X.is_nutrition_question(q, kb)
        typed = r.question_type == row["type"]
        linked = food_ok(row["food"], links, kb) if row["type"] not in ("out_of_scope", "general_advice") else True
        if r.nodes_before:
            reductions.append(1 - r.nodes_after / r.nodes_before)
        results.append({"q": q, "routed": routed, "type": r.question_type, "type_ok": typed, "food_ok": linked,
                        "linked": [kb.foods[l.resolved].desc if l.resolved else ("ask" if l.candidates else None) for l in links],
                        "verdict": r.verdict, "used_template": r.used_template})
    n = len(results)
    food_rows = [x for x, row in zip(results, rows) if row["type"] not in ("out_of_scope", "general_advice")]
    summary = {
        "eval5": {"n": n, "routing_accuracy": sum(x["routed"] for x in results) / n,
                  "question_type_accuracy": sum(x["type_ok"] for x in results) / n,
                  "food_linking_accuracy": sum(x["food_ok"] for x in food_rows) / len(food_rows),
                  "failures": [x for x in results if not (x["routed"] and x["type_ok"] and x["food_ok"])]},
        "eval2": {"questions_with_graph": len(reductions),
                  "node_reduction_mean": round(statistics.mean(reductions), 3) if reductions else None,
                  "reference": "NG-Router retrieval cut nodes by 70% / 65% / 56% (sparse / standard / complex NGQA profiles)",
                  "note": "our per-question graphs are much smaller than NGQA's (no habit or ingredient nodes), so this is not comparable"},
        "kb_version": kb.version, "rows": results}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(summary, indent=2) + "\n")
    return summary


if __name__ == "__main__":
    s = asyncio.run(main())
    print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "failures"} if isinstance(v, dict) else v
                      for k, v in s.items() if k != "rows"}, indent=2))
    for f in s["eval5"]["failures"]:
        print("FAIL", f["q"], "| routed", f["routed"], "| type", f["type"], "| linked", f["linked"])
