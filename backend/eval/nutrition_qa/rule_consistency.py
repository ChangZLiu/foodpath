"""Eval 1, rule consistency: our tags, match/contradict edges and verdicts vs NGQA's gold labels.

Reads the NGQA release CSV (kept outside the repo; research data built on NHANES respondents) and writes
eval/results/nutrition_qa_rule_consistency.json. As the spec says, near-100% agreement only shows the rules were
reproduced; it is a consistency check, not a result.

    python -m eval.nutrition_qa.rule_consistency ~/data/ngqa/NGQA_benchmark.csv
"""
from __future__ import annotations

import ast
import collections
import csv
import json
import sys
from pathlib import Path

from foodpath.adapters.nutrition_files import load_qa
from foodpath.core.nutrition_qa.graph import build_graph, check_suitability, prune

OUT = Path(__file__).resolve().parents[1] / "results" / "nutrition_qa_rule_consistency.json"
STATUS = {"obesity": "obesity", "hypertension": "hypertension", "diabetes": "diabetes",
          "Weight loss/Low calorie diet": "weight_loss_diet", "Low fat/Low cholesterol diet": "low_fat_diet",
          "Low salt/Low sodium diet": "low_salt_diet", "Sugar free/Low sugar diet": "sugar_free_diet",
          "Diabetic diet": "diabetic_diet", "Weight gain/Muscle building diet": "weight_gain_diet",
          "Low carbohydrate diet": "low_carb_diet", "High protein diet": "high_protein_diet", "Renal/Kidney diet": "renal_diet"}
EXCLUDED = {"opioid_misuse"}


def strict_tags(n: dict, thresholds: dict, unusable) -> frozenset:
    """The spec's default boundary (strictly below low / strictly above high), to compare with ours."""
    out = set()
    for k, t in thresholds.items():
        v = n.get(k)
        if v is None:
            continue
        if v < t["low"]:
            out.add(f"low_{k}")
        if v > t["high"]:
            out.add(f"high_{k}")
    return frozenset(out - unusable)


def main(path: str) -> dict:
    csv.field_size_limit(sys.maxsize)
    kb = load_qa()
    rows = list(csv.DictReader(open(path, newline="")))
    c = collections.Counter()
    tag_diff = collections.Counter()
    edge_diff = collections.Counter()
    verdict_table = collections.Counter()
    req_seen: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    examples: list[dict] = []
    for r in rows:
        nodes = dict(ast.literal_eval(r["node_list"]))
        edges = [(nodes[s]["attr"], rel, nodes[t]["attr"]) for s, rel, t in ast.literal_eval(r["edge_list"])]
        food_id = next(k for k, m in nodes.items() if isinstance(m["name"], int) and m["attr"] != "user")
        code = str(nodes[food_id]["name"])
        gold_tags = {m["attr"] for m in nodes.values() if m["name"] == "food_nutrition_tag"}
        statuses = [m["attr"] for m in nodes.values() if m["name"] == "status"]
        for s, rel, t in edges:
            if rel in ("match", "contradict"):
                req_seen[s][t if rel == "match" else f"opposite:{t}"] += 1
        c["rows"] += 1
        if code not in kb.foods:
            c["food_not_in_our_table"] += 1
            continue
        f = kb.foods[code]
        ours, strict = f.tags, strict_tags(f.n, kb.thresholds, kb.unusable)
        gold_cmp = {t for t in gold_tags if t not in kb.unusable}
        c["tags_equal"] += ours == gold_cmp
        c["tags_equal_strict_boundary"] += strict == gold_cmp
        for t in ours ^ gold_cmp:
            tag_diff[("ours_only" if t in ours else "gold_only", t)] += 1
        if any(s in EXCLUDED for s in statuses):
            c["rows_with_excluded_status"] += 1
        known = [STATUS[s] for s in statuses if s in STATUS]
        if len(known) != len([s for s in statuses if s not in EXCLUDED]):
            c["unmapped_status"] += 1
            continue
        # edges: gold match/contradict (statuses we model) vs ours from the spec's pruning
        gold_e = {(STATUS[s], rel, t) for s, rel, t in edges if rel in ("match", "contradict") and s in STATUS}
        p = prune(build_graph(code, known, kb), kb)
        ours_e = {(t.head, t.relation, t.tail) for t in p.triples if t.relation in ("match", "contradict")}
        c["edges_equal"] += gold_e == ours_e
        for e in gold_e ^ ours_e:
            edge_diff[("ours_only" if e in ours_e else "gold_only", e[1], e[0], e[2])] += 1
        # verdict vs the gold yes/no (rows whose evidence comes only from statuses we model)
        if any(s in EXCLUDED for s, rel, _ in edges if rel in ("match", "contradict")):
            continue
        spec_verdict = "good_fit" if ours_e and all(e[1] == "match" for e in ours_e) else (
            "not_recommended" if ours_e and all(e[1] == "contradict" for e in ours_e) else ("mixed" if ours_e else "no_specific_concern"))
        ours_v = check_suitability(p.triples)
        gold = r["answer_easy"].strip()
        verdict_table[(spec_verdict, gold)] += 1
        c["verdict_rows"] += 1
        c["foodpath_rule_changed_verdict"] += ours_v != spec_verdict
        if len(examples) < 5 and gold_e != ours_e:
            examples.append({"food": f.desc, "statuses": known, "gold": sorted(gold_e), "ours": sorted(ours_e)})
    decided = {k: v for k, v in verdict_table.items() if k[0] in ("good_fit", "not_recommended")}
    agree = sum(v for (ours, gold), v in decided.items() if (ours == "good_fit") == (gold == "Yes"))
    summary = {
        "rows": c["rows"],
        "tags": {"rows_compared": c["rows"] - c["food_not_in_our_table"], "food_not_in_our_table": c["food_not_in_our_table"],
                 "equal_with_our_boundary (<= low, > high)": c["tags_equal"],
                 "equal_with_strict_boundary (< low, > high)": c["tags_equal_strict_boundary"],
                 "differences": [{"side": k[0], "tag": k[1], "n": n} for k, n in tag_diff.most_common(20)]},
        "edges": {"rows_compared": c["rows"] - c["food_not_in_our_table"] - c["unmapped_status"], "equal": c["edges_equal"],
                  "rows_with_opioid_misuse (excluded from our rules)": c["rows_with_excluded_status"],
                  "differences": [{"side": k[0], "relation": k[1], "condition": k[2], "tag": k[3], "n": n} for k, n in edge_diff.most_common(25)],
                  "examples": examples},
        "verdict": {"rows": c["verdict_rows"],
                    "spec_rule_vs_gold_yes_no": {f"{k[0]} / {k[1]}": v for k, v in sorted(verdict_table.items())},
                    "agreement_where_spec_rule_decides": round(agree / max(1, sum(decided.values())), 4),
                    "rows_where_foodpath_all_requirements_rule_changes_the_spec_verdict": c["foodpath_rule_changed_verdict"]},
        "requirements_seen_in_gold_edges": {s: dict(v.most_common()) for s, v in sorted(req_seen.items())},
        "kb_version": kb.version}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(summary, indent=2) + "\n")
    return summary


if __name__ == "__main__":
    s = main(sys.argv[1] if len(sys.argv) > 1 else str(Path.home() / "data" / "ngqa" / "NGQA_benchmark.csv"))
    print(json.dumps({k: v for k, v in s.items() if k != "requirements_seen_in_gold_edges"}, indent=1)[:6000])
    print(json.dumps(s["requirements_seen_in_gold_edges"], indent=1))
