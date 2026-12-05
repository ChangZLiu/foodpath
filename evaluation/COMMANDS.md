# Run commands (newest last; also to be pasted into the team's Google Doc)

Every command: `--workers 6 --bedrock-region us-east-1`, `LLM_MAX_INFLIGHT=128`, key in `AWS_BEARER_TOKEN_BEDROCK`.
A run that stops: the same command with `--resume` added.

---------------------------------------------------------------------------------------------------------------------
## 2026-12-01 23:54 PST: re-run FoodPath with the service-category fix (patch foodpath-eval-patch-20261202-category.zip)

Apply the patch, then check it:

```bash
cd <repo> && unzip -o foodpath-eval-patch-20261202-category.zip && cp -R foodpath-eval/* . && rm -rf foodpath-eval
shasum -a 256 backend/foodpath/core/engine/grounding.py      # starts with 565cf8765162
PYTHONPATH=backend python -m pytest -q backend/tests/core/test_category_from_request.py   # 6 passed
export AWS_BEARER_TOKEN_BEDROCK=<key>
```

The v2 cases must finish before 2026-12-07 (their visit dates are December 7-12).

### 1. Main table: FoodPath, facts on request, 213 cases (Llama 3.3 70B simulated user, as before)
```bash
PYTHONPATH=backend ENGINE_CHIPS=0 LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2.jsonl --systems foodpath \
  --backend bedrock --bedrock-region us-east-1 --workers 6 \
  --run-id v2-full-fp-fix
```

### 2. FoodPath, all facts at once, 213 cases (matched to the chat models' "at once")
```bash
PYTHONPATH=backend ENGINE_CHIPS=0 LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2.jsonl --systems foodpath \
  --backend bedrock --bedrock-region us-east-1 --workers 6 \
  --disclosure full --run-id v2-full-fp-once-fix
```

### 3. FoodPath vs Claude Opus 5.5 + our data, on request, 213 cases, DeepSeek V3.2 simulated user (about $40)
```bash
PYTHONPATH=backend ENGINE_CHIPS=0 LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2.jsonl \
  --systems foodpath --bedrock-models us.anthropic.claude-opus-5-5 \
  --backend bedrock --bedrock-region us-east-1 --workers 6 \
  --simulator-model deepseek.v3.2 --knowledge --ask-first \
  --run-id v2-ds-data-ask-fix
```

### 4. Typed cases: FoodPath, 5 readings, 426 cases (for the typed table's FoodPath row)
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-typed.jsonl --systems foodpath \
  --backend bedrock --bedrock-region us-east-1 --workers 6 \
  --today 2026-12-06 --run-id typed-full-fp5-fix
```

---------------------------------------------------------------------------------------------------------------------
## 2026-12-02 00:05 PST: typed cases, chat models + our data, facts on request (pairs with typed-full-fp5-fix)

Claude Opus 5.5 (accuracy ceiling) and Claude Haiku 5.5 (about FoodPath's cost with our data), 426 typed cases,
DeepSeek V3.2 simulated user (automatic for typed cases). About $75, mostly Opus. Must finish before 2026-12-07.
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-typed.jsonl \
  --bedrock-models us.anthropic.claude-opus-5-5,us.anthropic.claude-haiku-5-5 \
  --backend bedrock --bedrock-region us-east-1 --workers 6 \
  --knowledge --ask-first --today 2026-12-06 \
  --run-id typed-full-data-ask
```

---------------------------------------------------------------------------------------------------------------------
## 2026-12-02 00:20 PST: no-documents cases through every test (patch foodpath-eval-patch-20261202-docs-cases.zip)

5 cases (personas/v2-docs.jsonl, made by generate_docs.py) and their 10 typed versions (personas/v2-docs-typed.jsonl,
generate_typed.py). Visit dates December 9-10: **everything must finish before 2026-12-09.** Each run mirrors a run
the paper already uses (in brackets). The patch has the category fix only: FoodPath is expected to miss "none" as no
documents in the trap cases (d0001-d0003).

Apply and check:
```bash
cd <repo> && unzip -o foodpath-eval-patch-20261202-docs-cases.zip && cp -R foodpath-eval/* . && rm -rf foodpath-eval
shasum -a 256 backend/foodpath/core/engine/grounding.py evaluation/personas/v2-docs.jsonl evaluation/personas/v2-docs-typed.jsonl
# 565cf8765162..., 202b33ccdc0f..., c4a6b03517b3...
export AWS_BEARER_TOKEN_BEDROCK=<key>          # and the Exa key for the --search runs
```

### Untyped cases (5), Llama 3.3 70B simulated user
1. FoodPath, facts on request [v2-full-fp-fix]
```bash
PYTHONPATH=backend ENGINE_CHIPS=0 LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-docs.jsonl --systems foodpath --backend bedrock \
  --bedrock-region us-east-1 --workers 6 --run-id v2-docs-fp
```

2. FoodPath, all facts at once [v2-full-fp-once-fix]
```bash
PYTHONPATH=backend ENGINE_CHIPS=0 LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-docs.jsonl --systems foodpath --backend bedrock --disclosure full \
  --bedrock-region us-east-1 --workers 6 --run-id v2-docs-fp-once
```

3. Five chat models, on request [v2-llm-full-ask, v2-qg-ask]
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-docs.jsonl --bedrock-models us.anthropic.claude-opus-5-5,us.anthropic.claude-haiku-5-5,us.openai.gpt-5.5,us.openai.gpt-5.6-luna,qwen.qwen3-32b-v1:0 --backend bedrock --ask-first \
  --bedrock-region us-east-1 --workers 6 --run-id v2-docs-chat-ask
```

4. Five chat models, at once [v2-llm-full-one, v2-qg-one]
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-docs.jsonl --bedrock-models us.anthropic.claude-opus-5-5,us.anthropic.claude-haiku-5-5,us.openai.gpt-5.5,us.openai.gpt-5.6-luna,qwen.qwen3-32b-v1:0 --backend bedrock --single-turn \
  --bedrock-region us-east-1 --workers 6 --run-id v2-docs-chat-once
```

5. Five chat models + web search, on request [v2-llm-pilot-search-ask, v2-qg-search-ask]
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-docs.jsonl --bedrock-models us.anthropic.claude-opus-5-5,us.anthropic.claude-haiku-5-5,us.openai.gpt-5.5,us.openai.gpt-5.6-luna,qwen.qwen3-32b-v1:0 --backend bedrock --search exa --ask-first \
  --bedrock-region us-east-1 --workers 6 --run-id v2-docs-chat-search-ask
```

6. Five chat models + web search, at once [v2-llm-pilot-search-one, v2-qg-search-one]
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-docs.jsonl --bedrock-models us.anthropic.claude-opus-5-5,us.anthropic.claude-haiku-5-5,us.openai.gpt-5.5,us.openai.gpt-5.6-luna,qwen.qwen3-32b-v1:0 --backend bedrock --search exa --single-turn \
  --bedrock-region us-east-1 --workers 6 --run-id v2-docs-chat-search-once
```

7. Opus and Haiku + our data, on request [full-213 +data+ask]
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-docs.jsonl --bedrock-models us.anthropic.claude-opus-5-5,us.anthropic.claude-haiku-5-5 --backend bedrock --knowledge --ask-first \
  --bedrock-region us-east-1 --workers 6 --run-id v2-docs-data-ask
```

8. Opus and Haiku + our data, at once [full-213 +data@once]
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-docs.jsonl --bedrock-models us.anthropic.claude-opus-5-5,us.anthropic.claude-haiku-5-5 --backend bedrock --knowledge --single-turn \
  --bedrock-region us-east-1 --workers 6 --run-id v2-docs-data-once
```

9. FoodPath and Opus + our data, on request, DeepSeek V3.2 simulated user [v2-ds-data-ask-fix]
```bash
PYTHONPATH=backend ENGINE_CHIPS=0 LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-docs.jsonl --systems foodpath --bedrock-models us.anthropic.claude-opus-5-5 --backend bedrock --simulator-model deepseek.v3.2 --knowledge --ask-first \
  --bedrock-region us-east-1 --workers 6 --run-id v2-docs-ds-data-ask
```

### Typed cases (10), DeepSeek V3.2 simulated user (automatic), today frozen at 2026-12-06
10. FoodPath Qwen3-32B, 5 readings [typed-full-fp5-fix]
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-docs-typed.jsonl --systems foodpath --backend bedrock --today 2026-12-06 \
  --bedrock-region us-east-1 --workers 6 --run-id v2-docs-typed-fp5
```

11. FoodPath Qwen3-32B, 1 reading [typed-full-fp1]
```bash
PYTHONPATH=backend ENGINE_S_DRAWS_INTAKE=0 ENGINE_S_DRAWS_RECEIVERS=0 ENGINE_S_DRAWS_RETRIEVER=0 LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-docs-typed.jsonl --systems foodpath --backend bedrock --today 2026-12-06 \
  --bedrock-region us-east-1 --workers 6 --run-id v2-docs-typed-fp1
```

12. FoodPath Qwen3-14B, 5 readings, DeepInfra [typed-full-14b-5] (key in ~/.config/foodpath/deepinfra.key)
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-docs-typed.jsonl --systems foodpath --engine-backend deepinfra --foodpath-model Qwen/Qwen3-14B --aux-backend bedrock --today 2026-12-06 \
  --bedrock-region us-east-1 --workers 6 --run-id v2-docs-typed-14b-5
```

13. FoodPath Qwen3-14B, 1 reading, DeepInfra [typed-full-14b-1]
```bash
PYTHONPATH=backend ENGINE_S_DRAWS_INTAKE=0 ENGINE_S_DRAWS_RECEIVERS=0 ENGINE_S_DRAWS_RETRIEVER=0 LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-docs-typed.jsonl --systems foodpath --engine-backend deepinfra --foodpath-model Qwen/Qwen3-14B --aux-backend bedrock --today 2026-12-06 \
  --bedrock-region us-east-1 --workers 6 --run-id v2-docs-typed-14b-1
```

14. Five chat models, on request [typed-full-chat]
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-docs-typed.jsonl --bedrock-models us.anthropic.claude-opus-5-5,us.anthropic.claude-haiku-5-5,us.openai.gpt-5.5,us.openai.gpt-5.6-luna,qwen.qwen3-32b-v1:0 --backend bedrock --ask-first --today 2026-12-06 \
  --bedrock-region us-east-1 --workers 6 --run-id v2-docs-typed-chat
```

15. Opus and Haiku + our data, on request [typed-full-data-ask]
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-docs-typed.jsonl --bedrock-models us.anthropic.claude-opus-5-5,us.anthropic.claude-haiku-5-5 --backend bedrock --knowledge --ask-first --today 2026-12-06 \
  --bedrock-region us-east-1 --workers 6 --run-id v2-docs-typed-data-ask
```

---------------------------------------------------------------------------------------------------------------------
## 2026-12-02 00:30 PST: chat models + the WHOLE state directory (no prefilter), patch foodpath-eval-patch-20261202-statedata.zip

`--knowledge-scope state`: every food place in Indiana (1,068) in a fixed order, the same text for every person and
cached on Bedrock (prompt cache point, Claude), plus a travel-time table to every place by id. System names get
"+statedata". Cases: the merged sets (v2-all.jsonl 218, v2-typed-all.jsonl 436). Must finish before 2026-12-07.

Apply and check:
```bash
cd <repo> && unzip -o foodpath-eval-patch-20261202-statedata.zip && cp -R foodpath-eval/* . && rm -rf foodpath-eval
shasum -a 256 evaluation/knowledge.py evaluation/common.py evaluation/personas/v2-all.jsonl evaluation/personas/v2-typed-all.jsonl
# 15bdf188988c..., 44a484a467b4..., adc2dae78f09..., f5e6b477f7e4...
```

0. Smoke test first (1 case): does the directory fit the context window, and is the cache read on the second call?
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-all.jsonl \
  --bedrock-models us.anthropic.claude-opus-5-5,us.anthropic.claude-haiku-5-5 \
  --backend bedrock --bedrock-region us-east-1 --workers 6 \
  --knowledge --knowledge-scope state --ask-first --limit 2 --run-id smoke-statedata
```
1. Untyped, facts on request (218)
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-all.jsonl \
  --bedrock-models us.anthropic.claude-opus-5-5,us.anthropic.claude-haiku-5-5 \
  --backend bedrock --bedrock-region us-east-1 --workers 6 \
  --knowledge --knowledge-scope state --ask-first --run-id all-v2-statedata-ask
```
2. Untyped, all facts at once (218)
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-all.jsonl \
  --bedrock-models us.anthropic.claude-opus-5-5,us.anthropic.claude-haiku-5-5 \
  --backend bedrock --bedrock-region us-east-1 --workers 6 \
  --knowledge --knowledge-scope state --single-turn --run-id all-v2-statedata-once
```
3. Typed, facts on request (436)
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-typed-all.jsonl \
  --bedrock-models us.anthropic.claude-opus-5-5,us.anthropic.claude-haiku-5-5 \
  --backend bedrock --bedrock-region us-east-1 --workers 6 \
  --knowledge --knowledge-scope state --ask-first --today 2026-12-06 --run-id all-typed-statedata-ask
```

---------------------------------------------------------------------------------------------------------------------
## 2026-12-02 00:45 PST: Haiku 5.5 + whole state directory, facts on request, 218 cases (first look)

Compared with Haiku + area data on request (full-213, 86% on 213 cases). About $15, roughly 15-30 minutes.
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-all.jsonl \
  --bedrock-models us.anthropic.claude-haiku-5-5 \
  --backend bedrock --bedrock-region us-east-1 --workers 6 \
  --knowledge --knowledge-scope state --ask-first --run-id all-v2-statedata-ask-haiku
```

---------------------------------------------------------------------------------------------------------------------
## 2026-12-02 01:00 PST: whole state directory, facts on request, the other models (pairs with all-v2-statedata-ask-haiku)

Same patch as before (foodpath-eval-patch-20261202-statedata.zip). Qwen3-32B is left out: its Bedrock context is 32K
tokens and the directory is about 214K. Must finish before 2026-12-07.

0. Smoke test GPT-5.5 and GPT-5.6 Luna first (2 cases): does it fit, and is the directory read from the provider's
   cache (the cache point is set for Claude only; OpenAI models may cache a repeated prefix by themselves)?
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-all.jsonl \
  --bedrock-models us.openai.gpt-5.5,us.openai.gpt-5.6-luna \
  --backend bedrock --bedrock-region us-east-1 --workers 6 \
  --knowledge --knowledge-scope state --ask-first --limit 2 --run-id smoke-statedata-gpt
```
1. Claude Opus 5.5 (about $105)
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-all.jsonl \
  --bedrock-models us.anthropic.claude-opus-5-5 \
  --backend bedrock --bedrock-region us-east-1 --workers 6 \
  --knowledge --knowledge-scope state --ask-first --run-id all-v2-statedata-ask-opus
```
2. GPT-5.6 Luna (about $20)
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-all.jsonl \
  --bedrock-models us.openai.gpt-5.6-luna \
  --backend bedrock --bedrock-region us-east-1 --workers 6 \
  --knowledge --knowledge-scope state --ask-first --run-id all-v2-statedata-ask-luna
```
3. GPT-5.5 (about $150 if the directory is cached, about $600 if not: check the smoke test first)
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-all.jsonl \
  --bedrock-models us.openai.gpt-5.5 \
  --backend bedrock --bedrock-region us-east-1 --workers 6 \
  --knowledge --knowledge-scope state --ask-first --run-id all-v2-statedata-ask-gpt55
```

---------------------------------------------------------------------------------------------------------------------
## 2026-12-02 01:10 PST: Qwen3-32B + our data, nearby places only (its 32K context cannot take the whole state), 218

Nearby-place directory: at most about 22K tokens (case c0101, 219 places), so it fits. About $1.
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-all.jsonl \
  --bedrock-models qwen.qwen3-32b-v1:0 \
  --backend bedrock --bedrock-region us-east-1 --workers 6 \
  --knowledge --ask-first --run-id all-v2-data-ask-qwen
```

---------------------------------------------------------------------------------------------------------------------
## 2026-12-02 01:35 PST: our data = nearby places (counties within 30 miles, nearest first), the remaining models, 218

Decision: the reported "our data" condition is the nearby-places one (Opus and Haiku: all-full-213c +data). The whole
state runs (statedata) only back a footnote. GPT-5.5, GPT-5.6 Luna and Qwen3-32B have no nearby-places run yet.
About $35 (mostly GPT-5.5). Must finish before 2026-12-07.
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-all.jsonl \
  --bedrock-models us.openai.gpt-5.5,us.openai.gpt-5.6-luna,qwen.qwen3-32b-v1:0 \
  --backend bedrock --bedrock-region us-east-1 --workers 6 \
  --knowledge --ask-first --run-id all-v2-data-ask-others
```
(This replaces the earlier all-v2-data-ask-qwen and all-v2-data-ask-gpt commands; skip GPT-5.5 whole-state.)

---------------------------------------------------------------------------------------------------------------------
## 2026-12-02 01:50 PST: everything still to run (patch foodpath-eval-patch-20261202-qwencap.zip). Before 2026-12-07.

Apply and check:
```bash
cd <repo> && unzip -o foodpath-eval-patch-20261202-qwencap.zip && cp -R foodpath-eval/* . && rm -rf foodpath-eval
shasum -a 256 evaluation/knowledge.py evaluation/systems.py evaluation/run.py
```

1. Qwen3-32B + our data, nearest 110 places only (its 32K context failed on areas over ~130 places), 218 cases (< $1)
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-all.jsonl \
  --bedrock-models qwen.qwen3-32b-v1:0 \
  --backend bedrock --bedrock-region us-east-1 --workers 6 \
  --knowledge --knowledge-max-places 110 --ask-first --run-id all-v2-data-ask-qwen110
```

2. GPT-5.6 Luna, case c0054 again (the simulated user's model timed out): drop that one record, then resume
```bash
python -c "
import json; p='evaluation/runs/all-v2-data-ask-others/records.jsonl'
rs=[l for l in open(p) if not (json.loads(l)['persona_id']=='c0054' and 'luna' in json.loads(l)['system'])]
open(p,'w').writelines(rs)"
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-all.jsonl \
  --bedrock-models us.openai.gpt-5.5,us.openai.gpt-5.6-luna,qwen.qwen3-32b-v1:0 \
  --backend bedrock --bedrock-region us-east-1 --workers 6 \
  --knowledge --ask-first --run-id all-v2-data-ask-others --resume
```

3. FoodPath, typed cases, 5 readings, fixed engine (skip if already running from the 23:54 batch), the 426 original
   typed cases (the 10 new ones already ran on the fixed engine: v2-docs-typed-fp5; merge_all joins them)
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-typed.jsonl --systems foodpath \
  --backend bedrock --bedrock-region us-east-1 --workers 6 \
  --today 2026-12-06 --run-id typed-full-fp5-fix
```
Not needed any more: v2-ds-data-ask-fix (DeepSeek check), typed-full-data-ask, all-typed-statedata-ask, GPT-5.5 whole state.

---------------------------------------------------------------------------------------------------------------------
## 2026-12-02 02:10 PST: chat models' facts on the 10 new typed cases (readout + per question), < $1

```bash
PYTHONPATH=backend python -m evaluation.readout --run v2-docs-typed-chat --region us-east-1 --workers 6
PYTHONPATH=backend python -m evaluation.perturn --chat v2-docs-typed-chat \
  --foodpath v2-docs-typed-fp5,v2-docs-typed-fp1 --region us-east-1 --workers 6
```
Then send evaluation/checks/: typed-full-chat.readout.jsonl, typed-full-chat.perturn.jsonl,
v2-docs-typed-chat.readout.jsonl, v2-docs-typed-chat.perturn.jsonl

---------------------------------------------------------------------------------------------------------------------
## 2026-12-02 02:40 PST: FoodPath typed, 1 reading, fixed engine (pairs with typed-full-fp5-fix), 426 cases

The 5-vs-1 table's Qwen3-32B pair moves to the fixed engine; the 10 added cases already ran (v2-docs-typed-fp1).
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 \
ENGINE_S_DRAWS_INTAKE=0 ENGINE_S_DRAWS_RECEIVERS=0 ENGINE_S_DRAWS_RETRIEVER=0 \
python -m evaluation.run \
  --personas evaluation/personas/v2-typed.jsonl --systems foodpath \
  --backend bedrock --bedrock-region us-east-1 --workers 6 \
  --today 2026-12-06 --run-id typed-full-fp1-fix
```

## 2026-12-03 — engine attribution: Qwen3-32B + our data, all facts at once (not run yet)
Separates choosing from reading: with every fact in the first message, Qwen3-32B only has to pick a place from the same
110 nearby records FoodPath uses. Compare with Qwen + data on request (40%) and FoodPath at once (99%).
```bash
PYTHONPATH=backend LLM_MAX_INFLIGHT=128 python -m evaluation.run \
  --personas evaluation/personas/v2-all.jsonl \
  --bedrock-models qwen.qwen3-32b-v1:0 \
  --backend bedrock --bedrock-region us-east-1 --workers 6 \
  --knowledge --knowledge-max-places 110 --single-turn --run-id all-v2-data-once-qwen110
```
