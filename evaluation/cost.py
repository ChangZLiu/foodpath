"""Inference cost per case (213 untyped cases), at list prices.

Tokens: from each run's model-call log (usage). Exception: GPT-5.5 and GPT-5.6 Luna with web search report only a few
hundred input tokens per case through Bedrock (the search results they read are not counted in `inputTokens`), so
their input is rebuilt from the log: every tool round re-sends the prompt, the answers so far and every search result
returned before it, at 4 characters a token. The same rebuild gives Qwen3-32B's reported count to within 1% (3,755 vs
3,784 tokens a case); for Claude it is lower than the reported count (its tokenizer and tool framing take more
tokens), so Claude keeps its reported tokens.

Prices (USD per million input / output tokens; checked 2026-12-02; Bedrock where the run used it):
  Claude Opus 5.5 4 / 20, Claude Haiku 5.5 0.10 / 0.50 (Bedrock = Anthropic list price),
  GPT-5.5 5.50 / 33 (AWS Bedrock model card, in-region standard tier),
  GPT-5.6 Luna 0.20 / 1.20 (OpenAI list price; no Bedrock price published),
  Qwen3-32B on Bedrock 0.15 / 0.60 (third-party listing; AWS page shows no row),
  FoodPath's Qwen3-32B at OpenRouter's list price 0.08 / 0.28 (what the deployed app pays).
  Exa search: $7 per 1,000 searches (text of up to 10 results included).
"""
from __future__ import annotations

import json
from collections import defaultdict

from evaluation.common import ROOT, read_jsonl

PRICE = {"claude-opus-5-5": (4.0, 20.0), "claude-haiku-5-5": (0.10, 0.50), "gpt-5.5": (5.50, 33.0),
         "gpt-5.6-luna": (0.20, 1.20), "qwen.qwen3-32b": (0.15, 0.60)}
FOODPATH_PRICE = (0.08, 0.28)
SEARCH_USD = 0.007
CACHE_WRITE_X = 1.25
REBUILD = ("gpt-5.5", "gpt-5.6-luna")          # input tokens not reported with search: rebuilt


def price_of(system: str) -> tuple[float, float] | None:
    return next((v for k, v in PRICE.items() if k in system), None)


def per_case(run: str, system: str) -> dict | None:
    """Mean per case: input / output tokens, searches, USD; `rebuilt` when the input was rebuilt."""
    path = ROOT / "runs" / run / "llm_calls.jsonl"
    if not path.exists():
        return None
    res, calls = defaultdict(list), []
    for x in read_jsonl(path):
        if x.get("system") != system:
            continue
        if x["purpose"] == "tool:web_search":
            res[x["persona_id"]].append(len(json.dumps({"results": x["response"]})))
        elif x["purpose"].startswith("baseline"):
            calls.append(x)
    if not calls:
        return None
    cases = {x["persona_id"] for x in calls}
    rebuild = any(k in system for k in REBUILD) and any(res.values())
    tin = tout = 0.0
    used: dict = defaultdict(int)
    cread = cwrite = 0.0
    for x in calls:
        u = x.get("usage") or {}
        tout += u.get("tokens_out", 0)
        cread += u.get("tokens_cache_read", 0)        # recorded since 2026-12-02: Bedrock counts cached input apart
        cwrite += u.get("tokens_cache_write", 0)
        if not rebuild:
            tin += u.get("tokens_in", 0)
            continue
        rounds, ns = x.get("rounds") or 1, len(x.get("searches") or [])
        base = sum(len(m.get("content") or "") for m in x["messages"]) + 1500      # + tool spec and framing
        rs = res[x["persona_id"]][used[x["persona_id"]]:used[x["persona_id"]] + ns]
        used[x["persona_id"]] += ns
        per, acc = ns / max(1, rounds - 1), 0
        for r in range(rounds):
            tin += (base + acc) / 4
            take = rs[int(round(r * per)):int(round((r + 1) * per))]
            acc += sum(take) + 200 * len(take)
    n = len(cases)
    searches = sum(len(v) for v in res.values()) / n
    p = price_of(system)
    # cached input: a read at a tenth of the input price, a write at the input price (Claude charges 1.25x for writes:
    # CACHE_WRITE_X), as the providers list them
    wx = CACHE_WRITE_X if "anthropic" in system else 1.0
    usd = ((tin * p[0] + cread * p[0] * 0.1 + cwrite * p[0] * wx + tout * p[1]) / n / 1e6 + searches * SEARCH_USD) if p else None
    return {"cases": n, "tokens_in": (tin + cread + cwrite) / n, "tokens_out": tout / n, "searches": searches, "usd": usd,
            "rebuilt": rebuild, "cached_share": (cread + cwrite) / max(1.0, tin + cread + cwrite)}


def foodpath(run: str) -> dict:
    recs = [r for r in read_jsonl(ROOT / "runs" / run / "records.jsonl") if r["final"]["kind"] != "error"]
    n = len(recs)
    tin = sum(r["cost"]["system_tokens_in"] for r in recs) / n
    tout = sum(r["cost"]["system_tokens_out"] for r in recs) / n
    return {"cases": n, "tokens_in": tin, "tokens_out": tout, "searches": 0.0,
            "usd": (tin * FOODPATH_PRICE[0] + tout * FOODPATH_PRICE[1]) / 1e6, "rebuilt": False}
