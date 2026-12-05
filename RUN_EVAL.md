# FoodPath end-to-end evaluation: quick start

Everything is run from this folder. The details (formats, checks, conditions) are in `evaluation/README.md`.

## 1. Set up (once)

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r evaluation/requirements.txt
```

## 2. Credentials (one of the two)

- **OpenRouter:** put the key in `~/.config/foodpath/openrouter.key`, or `export OPENROUTER_API_KEY=...`.
- **Amazon Bedrock:** `export AWS_BEARER_TOKEN_BEDROCK=...` (a Bedrock API key), or use AWS credentials. Then add
  `--backend bedrock` (and `--bedrock-region <region>` where the models are enabled) to every command below.

## 3. Run

```bash
# try one persona first
PYTHONPATH=backend .venv/bin/python -m evaluation.run --limit 1 --run-id try1                      # OpenRouter
PYTHONPATH=backend .venv/bin/python -m evaluation.run --limit 1 --run-id try1-br --backend bedrock # Bedrock

# which Bedrock models this account can use (one short call each, nothing else)
PYTHONPATH=backend .venv/bin/python -m evaluation.check_models --region us-west-2 \
  --models us.meta.llama3-3-70b-instruct-v1:0,anthropic.claude-opus-5-5,anthropic.claude-haiku-5-5,qwen.qwen3-32b-v1:0

# only chat models on Bedrock (pick any model ids), the simulated person and extractor on Bedrock too
PYTHONPATH=backend .venv/bin/python -m evaluation.run --aux-backend bedrock --bedrock-region us-west-2 \
  --bedrock-models us.anthropic.claude-sonnet-4-5-20250929-v1:0,qwen.qwen3-32b-v1:0 --disclosure on_request --run-id br-A

# condition A (facts only when asked) and condition B (every fact in the first message), all 213 test cases
# (evaluation/personas/v2.jsonl, the default; v1.jsonl is the development set used while fixing the engine)
PYTHONPATH=backend .venv/bin/python -m evaluation.run --disclosure on_request --run-id v1-A
PYTHONPATH=backend .venv/bin/python -m evaluation.run --disclosure full --run-id v1-B
#   on Bedrock: add --backend bedrock --bedrock-region us-west-2

# a run that stopped (network, key budget): continue it
PYTHONPATH=backend .venv/bin/python -m evaluation.run --disclosure on_request --run-id v1-A --resume

# checks and report again, no model calls
PYTHONPATH=backend .venv/bin/python -m evaluation.check --run v1-A
PYTHONPATH=backend .venv/bin/python -m evaluation.report --run v1-A
```

Useful options:

| option | what it does |
|---|---|
| `--limit N` | the first N personas only |
| `--only p0003,p0007` | only these personas |
| `--systems ...` | which systems to run |
| `--reserve-usd 40` | stop when the OpenRouter key has less than this left |
| `--baselines-from <run>` | rerun FoodPath only and copy the chatbots' records from an earlier run |
| `--bedrock-models a,b` | run these Bedrock model ids as baselines (no web search) |
| `--aux-backend bedrock` | the simulated person and the extractor on Bedrock (`--simulator-model`, `--extractor-model`) |
| `--engine-backend bedrock` | FoodPath's own model on Bedrock |
| `--systems foodpath_live` | the deployed app over HTTP |

Every system in one comparison must have the same simulated person (`--simulator-model`) and extractor. Runs from
different machines are combined with `python -m evaluation.merge --into <new> --from <run>[:systems] --from <run>`.

## 4. Results

| path | contents |
|---|---|
| `evaluation/reports/<run>.md` | the summary |
| `evaluation/runs/<run>/records.jsonl` | every conversation |
| `evaluation/runs/<run>/llm_calls.jsonl` | every model call in full |
| `evaluation/checks/<run>.jsonl` | the checks |
| `evaluation/human/<run>.csv` | the places a person must verify |

To send results back, zip `evaluation/runs`, `evaluation/checks`, `evaluation/human` and `evaluation/reports`.

The test cases are dated Monday 2026-12-07 to Saturday 2026-12-12, and a run refuses cases whose date has passed, so
run everything before December 7. To run later, regenerate the personas
with a later date: `PYTHONPATH=backend .venv/bin/python -m evaluation.personas.generate --visit-date YYYY-MM-DD`.
