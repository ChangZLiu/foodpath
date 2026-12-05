# Pantry-guide reference data: sources, permission, changes

| File | What | Source | Status |
|---|---|---|---|
| `foods-glen-45be443.json.gz` | 9,639 foods: USDA FNDDS code and description, WWEIA food category, 16 nutrients per 100 g, price per 100 g | GLEN-Bench `data/final_food_list.csv` at commit `45be443` (2026-02-07), converted by `foodpath/ingestion/food_convert.py`; built on USDA FNDDS/WWEIA and Purchase-to-Plate | as published |
| `health_rules.json` | nutrient thresholds per 100 g; condition and diet → nutrition-tag rules | thresholds: NGQA (ACL 2025) Table 4; condition map: GLEN-Bench `graph/build_graph.py` | **draft**, dietitian review needed |
| `pantry_map.json` | pantry categories → WWEIA categories + FNDDS keywords, attributes, curated example foods | FoodPath | **draft**, check with partner pantries |
| `qa_rules.json` | nutrition Q&A: thresholds and condition / diet requirements, unknown-condition terms, food aliases, fixed reply texts | NG-Router (arXiv 2510.09854) Appendix B Tables 5 and 7, which tabulate NGQA's rules (WHO / UK FSA / EU / Codex), as copied into the Nutrition Q&A Module Spec (2026-11-09); replace with the NGQA release files when obtained | **draft**, clinical sign-off needed |
| `allergens.json.gz` | 9,303 FNDDS foods (8,118 of the app's 9,639): ingredient names and the allergens they show (milk, egg, fish, shellfish, tree nuts, peanuts, wheat, soy, sesame, gluten), with the matching ingredient names as evidence | USDA ARS *FNDDS Ingredients* tables (2017-2018 first, then 2021-2023, 2019-2020, 2015-2016; public domain) and the NGQA benchmark's food → ingredient edges, built by `foodpath/ingestion/allergens.py` (ingredient-name rules there) | **draft**: standard recipes, not product labels; the app always says to check the label and never calls a food without an ingredient list safe |
| `living_constraints.json` | living-situation flags (no kitchen, no fridge, no can opener, little storage, hard to chew) | FoodPath | **draft**, review with shelter / outreach partners |

## Permission

The project obtained the authors' permission to use the GLEN-Bench, NGQA and MOPI-HFRS data in FoodPath (reported
2026-11-08). The GLEN-Bench repository has no license file, so keep the written permission with the project's records,
and note any conditions it sets (attribution wording, non-commercial use, redistribution) here.

Cite when the guide is shown or described:
- J. Huang, Y. Zheng, Z. Zhang, T. Ma, M. Li, Y. Ye, C. Zhang. *GLEN-Bench: A Graph-Language based Benchmark for
  Nutritional Health*, 2026. https://github.com/J-Huang01/GLEN-Benchmark
- Z. Zhang, Y. Li, N. H. L. Le, et al. *NGQA: A Nutritional Graph Question Answering Benchmark for Personalized
  Health-aware Nutritional Reasoning*, ACL 2025. https://arxiv.org/abs/2412.15547
- USDA Agricultural Research Service, Food and Nutrient Database for Dietary Studies (FNDDS).
- *NG-Router: Graph-Supervised Multi-Agent Collaboration for Nutrition Question Answering*, arXiv 2510.09854 (rule
  tables only; no NG-Router code is used: none is public, and FoodPath prunes with a deterministic rule instead).

Not used: GLEN-Bench's NHANES person-level files (`user_tagging_final.csv`, `food_user.csv`, `trimmedHabit.csv`) and
anything from MOPI-HFRS beyond what GLEN-Bench already contains.

## FoodPath changes to the published rules

Recomputing GLEN-Bench's tags from the NGQA thresholds reproduces them exactly (low = value <= low, high = value >
high, per 100 g), so the guide stores the thresholds and recomputes tags. Changes, each with its reason in
`health_rules.json`:

- **Kidney disease**: GLEN maps it to `low_protein`. Not applied: protein needs depend on the stage and are higher on
  dialysis. Only salt is steered, and the guide tells the person to follow their kidney care team.
- **Not shown**: gout (`low_purine`: no purine data), depression (`high_folate_acid`) and sleep disorders
  (`high_vitamin_d`): benchmark rules too weak to present to people as food guidance.
- **Unusable tags**: `low_` for potassium, phosphorus, iron, calcium, folic acid and vitamins C, D, B12 has a threshold
  of 0, so it only means "contains none".
- **Diabetes**: juice and dried fruit are "go easy" by an explicit category rule, because the per-100 g carbohydrate
  cut-off (<= 55 g is "low") lets nearly every drink pass.
- **Foods that need cooking** (rice, pasta, dry beans, oatmeal, eggs, fresh meat): FNDDS values are as eaten, usually
  cooked with salt; the sodium rule is not applied to them and the guide says "cook it without adding salt".
- **Sweets and soda** are always "go easy", whatever else applies.

The thresholds are EU/Codex-style per-100 g cut-offs, not US FDA per-serving label claims ("low sodium" on a US label
means <= 140 mg per serving). The guide never claims a label; it says "low sodium or no salt added" as a choice to
look for.

## Nutrition Q&A changes to the spec's rules (`qa_rules.json`)

- **"Good fit" needs every requirement met.** The spec's verdict is `good_fit` when the kept graph has only `match`
  edges. With diabetes (`low_sugar` + `low_carb`) that called a soft drink a good fit: its 9.4 g sugar per 100 g is
  between the marks (no sugar tag) and its carbohydrates are "low". A condition with a kept edge now also keeps its
  unmet requirements as `(condition, need, tag)`; any unmet one makes the verdict `no_specific_concern`, worded "only
  partly a fit". NGQA's gold labels these **Yes** (1,012 of 13,802 benchmark rows), so this is a deliberate departure
  from the benchmark. Kept by the project owner's decision (2026-11-09); the clinical reviewer can still reverse it.
- **Tag boundaries**: `low = value <= low`, `high = value > high`, not the spec's default strict inequality. This is
  confirmed against the NGQA release (`eval/nutrition_qa/README.md`, eval 1): 848 of 849 foods agree, against 847 with
  strict.
- **Kidney diet**: kept as the spec's `low_protein`, which conflicts with the pantry guide's override (protein needs
  depend on the stage and rise on dialysis). "dialysis" is not an alias, so it is answered as a condition we cannot
  advise on. The reviewer must choose one rule for both features.
- **Conditions in the guide but not in the spec's table** (high cholesterol, anemia, liver disease) are answered as
  unknown conditions.
- **As-eaten values**: FNDDS "Rice, cooked, NFS" is cooked with salt (300 mg sodium per 100 g), so plain rice is "not a
  good fit" for high blood pressure; the pantry guide drops the sodium rule for foods that need cooking, the Q&A does not.
