# Runs: which ones the paper uses

Paper numbers come only from the runs marked **used**, through `evaluation/paper_numbers.py` →
`reports/paper-numbers.md`. Everything else is kept for the record and is not reported.

## Used

### Main results: 213 untyped cases (`personas/v2.jsonl`), simulated person Llama 3.3 70B (Bedrock)
| run | what | status |
|---|---|---|
| `full-213c` | merge of the Claude runs below (+ data conditions, which the paper leaves out) | used |
| `v2-llm-full-one` | Claude Opus/Haiku, model only, all facts at once | used (via full-213c) |
| `v2-llm-full-ask` | Claude Opus/Haiku, model only, ask first | used (via full-213c) |
| `v2-llm-pilot-search-one` | Claude Opus/Haiku, web search (Exa), all facts at once; 213 despite the name | used (via full-213c) |
| `v2-llm-pilot-search-ask` | Claude Opus/Haiku, web search, ask first; 213; 1 API error (Opus c0023) | used (via full-213c) |
| `v2-full-fp` | FoodPath, current engine, chat route (no buttons), 213 cases | used |
| `v2-qg-one`, `v2-qg-ask` | GPT-5.5, GPT-5.6 Luna, Qwen3 32B: model only, at once / ask first | used |
| `v2-qg-search-one`, `v2-qg-search-ask` | same, with web search | used |

### Typed cases (`personas/v2-typed.jsonl`, today frozen at 2026-12-06), chat route (no buttons), simulated person DeepSeek V3.2 (Bedrock)
| run | what | status |
|---|---|---|
| `typed-chat-fp5` | FoodPath, Qwen3 32B (Bedrock), 5 readings, 30-case pilot | used |
| `typed-chat-fp1` | same, 1 reading (`ENGINE_S_DRAWS_*=0`) | used |
| `typed-chat-14b-5` | FoodPath, Qwen3 14B (OpenRouter), 5 readings, pilot | superseded by `typed-full-14b-5` |
| `typed-chat-14b-1` | same, 1 reading | not needed (full 14B runs) |
| `typed-pilot-ds-chat` | Opus, Haiku, GPT-5.5, GPT-5.6 Luna, Qwen3 32B as chat models, ask first, pilot | used |
| `checks/typed-pilot-ds-chat.readout.jsonl` | each chat model's facts, read once from its whole conversation | used |
| `typed-full-fp5`, `typed-full-fp1` | FoodPath 32B, 5 / 1 readings, all 426 typed cases | used |
| `typed-full-chat` | 5 chat models, ask first, all 426 typed cases | used (plans); readout + perturn **pending** |
| `typed-full-14b-5`, `typed-full-14b-1` | FoodPath Qwen3 14B, 5 / 1 readings, all 426 typed cases. Error cases deleted and resumed over several sessions; 14b-5: 338 cases via OpenRouter, 88 via DeepInfra directly (patch 20261201-deepinfra), no case mixes the two; 14b-1: all OpenRouter. Left out of 14b-5: c0020-b, c0065-b (a reader call failed silently in the kept attempt; paper_numbers.EXCLUDE). Paired: `python -m evaluation.paired typed-full-14b-5 typed-full-14b-1 --exclude c0020-b,c0065-b` (392 cases) | used |
| `perturn` for chat models | facts question by question for the chat models | **pending** (needs Bedrock) |

### Whole test set: 218 untyped (personas/v2-all.jsonl) and 436 typed (personas/v2-typed-all.jsonl) cases
The 5 no-documents cases (v2-docs.jsonl, d0001-d0005) and their 10 typed versions are part of the test set. Every
condition was run on them (runs `v2-docs-*`, 2026-12-02, category-fixed engine) and joined with its main run by
`evaluation/merge_all.py` into `all-<main run>`, which `paper_numbers.py` reads in place of the main run.
| joined run | from | status |
|---|---|---|
| `all-v2-fp`, `all-v2-fp-once` | `v2-full-fp-fix` / `v2-full-fp-once-fix` + `v2-docs-fp` / `-once` | used (FoodPath, category fix) |
| `all-full-213c` | `full-213c` + `v2-docs-chat-*` (Claude), `v2-docs-data-*` | used |
| `all-v2-qg-ask`, `-one`, `-search-ask`, `-search-one` | `v2-qg-*` + `v2-docs-chat-*` (GPT, Luna, Qwen) | used |
| `all-typed-full-chat` | `typed-full-chat` + `v2-docs-typed-chat` | used (plans) |
| `all-typed-full-fp5`, `-fp1`, `-14b-5`, `-14b-1` | 426-case runs (engine before the category fix) + `v2-docs-typed-*` (after) | used for 5 vs 1 readings (both arms joined alike) |
| `all-typed-full-fp5-fix` | `typed-full-fp5-fix` + `v2-docs-typed-fp5` | used (typed table, FoodPath row, fixed engine) |
| `all-typed-full-fp1-fix` | `typed-full-fp1-fix` + `v2-docs-typed-fp1` | used (readings table, Qwen3-32B 1 read; paired with all-typed-full-fp5-fix on 395 cases) |
| `all-typed-full-data-ask` | `typed-full-data-ask` + `v2-docs-typed-data-ask` | not used: the typed cases are compared without our data |
| `all-v2-ds-data-ask` | `v2-ds-data-ask-fix` + `v2-docs-ds-data-ask` | not run: DeepSeek check dropped |
| `v2-full-fp` | FoodPath before the service-category fix (95% on 213) | superseded by `all-v2-fp`; the paper gives it as the before-fix number |

### Our data (nearby places, 30-mile counties, nearest first), facts on request, 218 cases
| run | models | status |
|---|---|---|
| `all-full-213c` (+data+ask) | Claude Opus 5.5, Haiku 5.5 | used |
| `all-v2-data-ask-others` | GPT-5.5, GPT-5.6 Luna (Qwen's 47 context errors here are not used) | used |
| `all-v2-data-ask-qwen110` | Qwen3-32B, nearest 110 places (32K context); 2 cases still over the limit, counted wrong | used |
| `all-v2-statedata-ask-opus`, `-haiku`, `-luna` | whole state directory | footnote only |

### Runtime (cost section)
System time per case = sum of the system's own turns (`latency.per_turn_s`), simulated person left out; time a chat
model's calls queued for the eval's 16 Bedrock slots is estimated and removed (`evaluation/timing.py`). Claude rows
are timed from the runs `full-213c` was merged from (`v2-llm-full-*`, `v2-llm-pilot-search-*`), because a merged
call log mixes runs made at different times. Concurrency limits were the defaults in every run above (FoodPath engine
64 on Bedrock, eval Bedrock client 16); `LLM_MAX_INFLIGHT` only reaches the engine from the 2026-12-01 patches on.

Cost per case (`evaluation/cost.py`, prices and their sources in its docstring): tokens from the call logs; GPT-5.5 / GPT-5.6 Luna with search report almost no input tokens through Bedrock, so theirs are rebuilt from the logged search results (the rebuild matches Qwen's reported count within 1%).

Same-message test of 5 vs 1 readings: `evaluation/replay.py` -> `checks/<run>.replay.jsonl` (typed-full-fp5, typed-full-14b-5).

## Not used, and why
| run(s) | why |
|---|---|
| `typed-chat-fp5-broken`, `typed-chat-fp1-broken` | crashed: engine files out of step on the other PC |
| `typed-pilot-fp`, `typed-pilot-fp2`, `typed-pilot-fp3`, `typed-try1` | earlier engine (keyword grounding, "driver's license" read as driving), buttons on, Llama simulated person |
| `typed-pilot-ds-fp` | old engine, buttons on (simulated person steered by the "Low income" chip) |
| `typed-pilot-chat` | Llama simulated person (unquoted JSON, homeless not said) |
| `v2-fp-pilot*`, `v2-fp-pilot4-quote`, `v2-pilot-all`, `pilot-all4..7` | FoodPath pilots on untyped cases with earlier engines and buttons; development |
| `v2-llm-pilot*` (30 cases), `*-rx` | Claude pilots and re-extractions, superseded by the 213-case runs |
| `*kb*`, `full-213`, `full-213b`, `v2-llm-one-kb-213*` | "+ our data" condition: dropped from the paper (cost argument; see the cost section) |
| `v2-llm-pilot-search-one-pilot30-backup` | 30-case search pilot, superseded |
| `v1-A`, `bench8*`, `fix4*`, `fixed8-*`, `smoke*`, `live-smoke`, `par-test`, `c0032-after-deploy`, `typed-sample` | development set (v1) and smoke tests |
