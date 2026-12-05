# Nutrition Q&A evaluation (spec "Evaluation plan")

`python -m eval.nutrition_qa.run` writes `eval/results/nutrition_qa_offline.json`. It's deterministic: no sampling, and the
fake model echoes the template.

| Eval | Status |
|---|---|
| 1. Rule consistency vs NGQA gold | `python -m eval.nutrition_qa.rule_consistency ~/data/ngqa/NGQA_benchmark.csv` (all 13,802 rows; results below). |
| 2. Pruning quality | node reduction only, over the colloquial set (`run.py`). Tag recall needs NGQA gold answers. Our graphs have no habit or ingredient nodes, so the reduction is not comparable to NG-Router's 70 / 65 / 56%. |
| 3. LLM on pruned vs full graph | **blocked**: NGQA test split + the local Qwen3-8B endpoint |
| 4. Explanation quality (ROUGE-L) | **blocked**: NGQA text-generation references + Qwen3-8B |
| 5. Real-phrasing robustness | `colloquial.jsonl`, 50 hand-written questions (routing, question type, food linking). Routing and linking were fixed against this set, so it is a regression test now; a fair number needs a new held-out set written by someone else. |
| 6. Latency of the phrasing call | **blocked**: Qwen3-8B endpoint |

In `colloquial.jsonl`, `"food": "ask"` means the system must ask which food was meant and never guess. A food name is a
prefix of the expected FNDDS description.

## NG-Router code (github.com/shiiiikw/NGRouter, commit e2e237d, read 2026-11-09)

What it contains, as it bears on this module (the code was read only; none of it was run or copied):
- **Entity scoring at inference** (the spec's open question): `compute_entity_importance` takes the L2 norm of the
  gradient of `s = Σ_a p(a|q)·logit_a` (the router's expected logit) with respect to each entity's embedding, normalized
  to sum 1. No loss and no gold answer are involved. The function is defined but never called (`--save_entity_importance`
  is parsed and passed on, unused), and agents always get the **full** graph text: there is no pruning step in this code.
- **No rule data**: thresholds, condition requirements and boundary handling are in NGQA's data generation, which is
  not here. The NGQA CSV (`node_list`, `edge_list`, question/answer per difficulty) is expected at `data/NGQA_benchmark`
  but not included. No trained router checkpoint either.
- **Agents**: 24 = 4 backbones (Mixtral 8x7B, Llama 3 8B, Qwen2.5 7B, gpt-oss-20b, via Together) × 6 strategies (raw,
  cot, sc, mad, react_reflect, summary). They answer only `{"answer": "Yes" | "No"}` (the explanation output is
  commented out), so the code supports label accuracy but not eval 4's ROUGE-L.
- **Graph text for agents**: `NODES:` list, then `EDGES:` lines `- source | relation | target`. Eval 3 can feed our
  pruned triples to their agent prompt (`build_messages_for_agent`) in this format, against their full graph.
- No license file.

## Eval 1 results (NGQA_benchmark.csv, 13,802 questions, 849 foods; run 2026-11-09)

The CSV comes from the NGQA README's Google Drive link. It's kept at `~/data/ngqa/`, outside the repo and the image: the
questions are built on NHANES respondents.

- **Requirements table**: the spec's rows are exactly the requirements in NGQA's gold match/contradict edges, plus
  `opioid_misuse` (low_sugar, low_sodium, high_protein), which we exclude (1,079 rows).
- **Tags**: NGQA tags only 7 nutrients (calorie, carb, protein, sugar, sodium, saturated fat, cholesterol). On those, ours
  equal NGQA's for 848 of 849 foods with `<= low`, and 847 with strict `< low`. At exact boundary values NGQA is
  inclusive twice (cholesterol 20.0, Pocky's protein 10.0) and not once (Taquito's protein 10.0, most likely float
  precision in their source). The boundary open question is settled: low is inclusive.
- **Edges**: our pruned match/contradict edges equal NGQA's on 13,801 of 13,802 rows (the miss is the Taquito tag).
- **Verdicts**, the spec's rule against the gold yes/no (12,724 rows without opioid evidence): good_fit → Yes 5,971 of
  5,971, not_recommended → No 5,774 of 5,774. Mixed rows are labelled No 673, Yes 306. Across all mixed rows: more
  contradictions → No 587 of 593; more matches → Yes 567 of 656; a tie → No 401 of 442. That's close to a majority
  vote with ties going to No, but not exactly; the "weighted rules" question stays open.
- **FoodPath's "good fit needs every requirement" change** differs from the gold on 1,012 rows: NGQA labels a
  partial match (e.g. low_carb matched, sugar between the marks) as **Yes**. Our verdict there is
  `no_specific_concern` ("only partly a fit"). It's a deliberate safety change, kept by the project owner's decision (2026-11-09) and
  reported separately.
