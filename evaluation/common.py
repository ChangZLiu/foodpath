"""Shared pieces of the end-to-end evaluation: paths, JSONL I/O, the frozen run settings, and a small OpenRouter client
for the baselines, the simulated person and the extractor (the FoodPath runner uses the backend's own adapter)."""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent            # evaluation/
REPO = ROOT.parent
BACKEND = REPO / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# ----- frozen settings (written to every manifest; change them on the command line, never silently) -----
DEFAULTS = {
    "visit_date": "2026-12-08",        # a plain Tuesday: no holiday, not the first or last week of the month
    "sites": "data/in211-in-20261127-geo.json.gz",   # relative to backend/
    "travel": "estimate",              # estimate | google (needs the Routes key); the checker always uses the estimate
    "foodpath_model": "qwen/qwen3-32b",
    # the simulated person and the extractor: Llama 3.3 70B Instruct (open weights, outside every family under test), the
    # same model on both backends; on OpenRouter pinned to its Amazon Bedrock endpoint (OPENROUTER_PINNED), so a run
    # here and a run on Bedrock directly talk to the same served model
    "simulator_model": "meta-llama/llama-3.3-70b-instruct",
    "extractor_model": "meta-llama/llama-3.3-70b-instruct",
    "max_turns": 8,
    "web_results": 5,
    # --backend bedrock: FoodPath's model, the simulated person and the extractor on Amazon Bedrock instead of OpenRouter
    "backend": "openrouter",
    "live_url": "https://d3h00dzj1rxf60.cloudfront.net",    # foodpath_live: the deployed app
    "bedrock_region": "us-west-2",
    "bedrock_foodpath_model": "qwen.qwen3-32b-v1:0",
    # the simulated person and the extractor on Bedrock: an open-weight model outside every family under test, so it
    # neither favours one system's answers nor grades its own; the cross-region profile id (on-demand needs it)
    "bedrock_aux_model": "us.meta.llama3-3-70b-instruct-v1:0",
    # typed cases: the simulated person plays behaviours and fixed wording, which Llama 3.3 did poorly (unquoted JSON,
    # loops to the output cap, contradictions not said); open weights, from none of the families under test
    "bedrock_typed_simulator_model": "deepseek.v3.2",
}
def _first_level_minutes() -> int:
    from foodpath.core.travel import LEVEL_MIN
    return LEVEL_MIN[1]


# Fixed for every persona and every system, the same as FoodPath's defaults (not persona variables): any time on the
# visit date, and at most FoodPath's first travel level (40 minutes by the fastest way the person can use) each way.
FIXED = {"time_window": None, "max_minutes": _first_level_minutes()}


def with_fixed(p: dict) -> dict:
    """A persona with the fixed conditions filled in, where the simulator, the openings and the checks read them."""
    return {**p, "when": {**p["when"], "start": None, "end": None},
            "travel": {**p["travel"], "max_minutes": FIXED["max_minutes"]}}


OPENROUTER_PINNED = {                  # model -> OpenRouter provider routing (no fallback to another provider)
    "meta-llama/llama-3.3-70b-instruct": {"only": ["amazon-bedrock"], "allow_fallbacks": False},
}

BASELINES = {                          # name -> (model, web search on, backend)
    "gpt55_web": ("openai/gpt-5.5", True, "openrouter"),
    "qwen3_web": ("qwen/qwen3-32b", True, "openrouter"),
    # Bedrock has no web search: these are the model alone, from what it learned in training
    "qwen3_bedrock": ("qwen.qwen3-32b-v1:0", False, "bedrock"),
    "gptoss_bedrock": ("openai.gpt-oss-120b-1:0", False, "bedrock"),
}
API_URL = "https://openrouter.ai/api/v1/chat/completions"


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in Path(path).read_text().splitlines() if x.strip()]


def write_jsonl(path: Path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def append_jsonl(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def git_rev() -> str:
    try:
        return subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                              timeout=5).stdout.strip() or "none"
    except Exception:
        return "none"


def bundle() -> dict:
    """The packaged copy this run came from (BUNDLE.json, written when the zip was made), if any."""
    p = REPO / "BUNDLE.json"
    return json.loads(p.read_text()) if p.exists() else {}


def environment() -> dict:
    return {"bundle": bundle(), "python": platform.python_version(), "platform": platform.platform(), "host_hash":
            hashlib.sha256(platform.node().encode()).hexdigest()[:8], "git": git_rev(),
            "started_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}


def api_key() -> str:
    if os.environ.get("OPENROUTER_API_KEY"):
        return os.environ["OPENROUTER_API_KEY"].strip()
    p = Path(os.environ.get("OPENROUTER_API_KEY_FILE", "~/.config/foodpath/openrouter.key")).expanduser()
    return p.read_text().strip()


class CallLog:
    """Every model call of a run, in full (request messages and the raw response), one line each in
    runs/<id>/llm_calls.jsonl, tagged with the persona and system being run and what the call was for."""

    def __init__(self, path: Path | None = None):
        import contextvars
        self.path = path
        # the case being run, per asyncio task: systems run side by side, each call is tagged with its own case
        self._ctx = contextvars.ContextVar(f"calllog-{id(self)}", default={})
        self.n = sum(1 for _ in open(path)) if path is not None and path.exists() else 0     # a resumed run continues

    @property
    def ctx(self) -> dict:
        return self._ctx.get()

    @ctx.setter
    def ctx(self, value: dict) -> None:
        self._ctx.set(value)

    def __call__(self, purpose: str, model: str, messages, response, **extra) -> None:
        self.n += 1
        if self.path is not None:
            append_jsonl(self.path, {**self.ctx, "n": self.n, "purpose": purpose, "model": model, "messages": messages,
                                     "response": response, **extra,
                                     "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")})


class Chat:
    """OpenRouter chat completions with retries; returns text, citations, tokens and cost (usage accounting on)."""

    def __init__(self, key: str | None = None, timeout_s: float = 120.0, log: CallLog | None = None):
        self.log = log or CallLog()
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(timeout_s, connect=15.0), headers={
            "Authorization": f"Bearer {key or api_key()}", "Content-Type": "application/json", "X-Title": "FoodPath eval"})

    async def __call__(self, model: str, messages: list[dict], *, web: int = 0, json_mode: bool = False,
                       temperature: float = 0.0, max_tokens: int = 2000, purpose: str = "") -> dict:
        body = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens,
                "usage": {"include": True}}
        if web:
            body["plugins"] = [{"id": "web", "max_results": web}]
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        if model in OPENROUTER_PINNED:
            body["provider"] = OPENROUTER_PINNED[model]
        last, delay = None, 2.0
        for _ in range(5):
            t0 = time.monotonic()
            try:
                r = await self._client.post(API_URL, json=body)
                data = r.json()
            except (httpx.HTTPError, ValueError) as e:
                last = f"{type(e).__name__}"
            else:
                if r.status_code == 200 and data.get("choices"):
                    msg = data["choices"][0].get("message") or {}
                    u = data.get("usage") or {}
                    cites = [{"url": a["url_citation"].get("url", ""), "title": a["url_citation"].get("title", "")}
                             for a in msg.get("annotations") or [] if a.get("type") == "url_citation"]
                    out = {"text": msg.get("content") or "", "sources": cites, "tokens_in": u.get("prompt_tokens", 0),
                           "tokens_out": u.get("completion_tokens", 0), "cost_usd": u.get("cost", 0.0),
                           "seconds": round(time.monotonic() - t0, 2), "model": data.get("model", model)}
                    self.log(purpose, out["model"], messages, out["text"], sources=cites, web=web, provider=data.get("provider"),
                             usage={k: out[k] for k in ("tokens_in", "tokens_out", "cost_usd", "seconds")})
                    return out
                last = f"HTTP {r.status_code}: {str(data.get('error', data))[:200]}"
                self.log(purpose, model, messages, None, error=last, web=web)
                if r.status_code in (400, 401, 402, 403, 404):
                    break
            await asyncio.sleep(delay)
            delay *= 2
        raise RuntimeError(f"OpenRouter call failed ({model}): {last}")

    async def aclose(self):
        await self._client.aclose()


def key_remaining(key: str | None = None) -> float | None:
    """USD left under the OpenRouter key's limit (None: no limit set, or it cannot be read)."""
    try:
        d = httpx.get("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {key or api_key()}"},
                      timeout=20).json().get("data") or {}
        return None if d.get("limit_remaining") is None else float(d["limit_remaining"])
    except Exception:
        return None


class BedrockChat:
    """The same interface as Chat, on Amazon Bedrock's Converse API. Credentials: a Bedrock API key in
    AWS_BEARER_TOKEN_BEDROCK (boto3 >= 1.39), or the usual AWS credentials (profile, SSO, environment). No web search,
    and Bedrock reports no cost: tokens are recorded, cost is 0."""

    def __init__(self, region: str, log: CallLog | None = None, max_inflight: int = 16):
        import boto3
        from botocore.config import Config
        self.log, self.region = log or CallLog(), region
        self.no_temperature: set[str] = set()     # models that reject a temperature setting (default sampling used)
        self._client = boto3.client("bedrock-runtime", region_name=region, config=Config(
            retries={"mode": "adaptive", "max_attempts": 6}, read_timeout=120, max_pool_connections=max_inflight))
        self._sem = asyncio.Semaphore(max_inflight)

    def _converse(self, model, messages, temperature, max_tokens):
        # knowledge.CACHE_MARK in the system prompt: a cache point there for Claude (the statewide directory is the same
        # for every person, so later calls read it from the cache); other models get the text without the mark
        mark = "\n<<cache>>\n"
        system = []
        for m in messages:
            if m["role"] != "system":
                continue
            if mark in m["content"] and "anthropic" in model:
                a, b = m["content"].split(mark, 1)
                system += [{"text": a}, {"cachePoint": {"type": "default"}}, {"text": b}]
            else:
                system.append({"text": m["content"].replace(mark, "\n")})
        # Bedrock refuses an empty text block: an earlier turn that ended with no answer is sent as "(no answer)"
        convo = [{"role": "assistant" if m["role"] == "assistant" else "user",
                  "content": [{"text": m["content"] or "(no answer)"}]} for m in messages if m["role"] != "system"]
        cfg = {"maxTokens": out_cap(model, max_tokens)}
        if model not in self.no_temperature:
            cfg["temperature"] = temperature
        kw = {"modelId": model, "messages": convo, "inferenceConfig": cfg}
        if system:
            kw["system"] = system
        return self._client.converse(**kw)

    async def __call__(self, model: str, messages: list[dict], *, web: int = 0, json_mode: bool = False,
                       temperature: float = 0.0, max_tokens: int = 2000, purpose: str = "") -> dict:
        if web:
            raise RuntimeError("web search is not available on Bedrock: use an OpenRouter baseline for it")
        t0 = time.monotonic()
        try:
            async with self._sem:
                try:
                    try:
                        r = await asyncio.to_thread(self._converse, model, messages, temperature, max_tokens)
                    except Exception as e:
                        if "temperature" not in str(e).lower() or model in self.no_temperature:
                            raise
                        self.no_temperature.add(model)         # e.g. Claude 5.x: only default sampling
                        r = await asyncio.to_thread(self._converse, model, messages, temperature, max_tokens)
                except Exception as e:
                    if "system" not in str(e).lower() or not any(m["role"] == "system" for m in messages):
                        raise
                    # a model that takes no system prompt: the instructions go first in the first user message
                    sys_text = "\n\n".join(m["content"].replace("\n<<cache>>\n", "\n") for m in messages if m["role"] == "system")
                    rest = [m for m in messages if m["role"] != "system"]
                    rest = [{**rest[0], "content": sys_text + "\n\n" + rest[0]["content"]}] + rest[1:] if rest else \
                        [{"role": "user", "content": sys_text}]
                    r = await asyncio.to_thread(self._converse, model, rest, temperature, max_tokens)
        except Exception as e:
            last = f"{type(e).__name__}: {str(e)[:200]}"
            self.log(purpose, model, messages, None, error=last, backend="bedrock")
            raise RuntimeError(f"Bedrock call failed ({model}): {last}") from None
        # text blocks only: gpt-oss also returns its reasoning (reasoningContent), Qwen may wrap it in <think>
        text = "\n".join(b["text"] for b in r.get("output", {}).get("message", {}).get("content", []) if "text" in b)
        text = strip_think(text)
        u = r.get("usage") or {}
        out = {"text": text, "sources": [], "tokens_in": u.get("inputTokens", 0), "tokens_out": u.get("outputTokens", 0),
               "cost_usd": 0.0, "seconds": round(time.monotonic() - t0, 2), "model": model,
               "stop_reason": r.get("stopReason", ""),
               "tokens_cache_read": u.get("cacheReadInputTokens", 0), "tokens_cache_write": u.get("cacheWriteInputTokens", 0)}
        if out["stop_reason"] == "max_tokens":
            print(f"WARNING: {model} stopped at the output cap ({max_tokens} tokens) on a {purpose} call", flush=True)
        self.log(purpose, model, messages, text, backend="bedrock", default_sampling=model in self.no_temperature,
                 stop_reason=out["stop_reason"],
                 usage={k: out[k] for k in ("tokens_in", "tokens_out", "seconds", "tokens_cache_read", "tokens_cache_write")})
        return out

    async def with_tools(self, model: str, messages: list[dict], tool: dict, run_tool, max_uses: int = 6,
                         temperature: float = 0.0, max_tokens: int = 2000, purpose: str = "") -> dict:
        """A Converse exchange in which the model may call `tool` (search.TOOL) up to `max_uses` times; `run_tool(query)`
        returns its results. Past the limit, a call gets an error result telling the model to answer. Returns what
        __call__ returns, plus "searches" (the queries, in order) and "rounds"."""
        system = [{"text": m["content"]} for m in messages if m["role"] == "system"]
        # Bedrock refuses an empty text block: an earlier turn that ended with no answer is sent as "(no answer)"
        convo = [{"role": "assistant" if m["role"] == "assistant" else "user",
                  "content": [{"text": m["content"] or "(no answer)"}]} for m in messages if m["role"] != "system"]
        spec = {"tools": [{"toolSpec": {"name": tool["name"], "description": tool["description"],
                                        "inputSchema": {"json": tool["input_schema"]}}}]}
        searches, tin, tout, rounds, t0 = [], 0, 0, 0, time.monotonic()

        def call():
            cfg = {"maxTokens": out_cap(model, max_tokens)}
            if model not in self.no_temperature:
                cfg["temperature"] = temperature
            kw = {"modelId": model, "messages": convo, "inferenceConfig": cfg, "toolConfig": spec}
            if system:
                kw["system"] = system
            try:
                return self._client.converse(**kw)
            except Exception as e:
                if "temperature" in str(e).lower() and model not in self.no_temperature:
                    self.no_temperature.add(model)
                    return call()
                raise

        try:
            while True:
                rounds += 1
                async with self._sem:
                    r = await asyncio.to_thread(call)
                u = r.get("usage") or {}
                tin, tout = tin + u.get("inputTokens", 0), tout + u.get("outputTokens", 0)
                content = r.get("output", {}).get("message", {}).get("content", [])
                uses = [b["toolUse"] for b in content if "toolUse" in b]
                if r.get("stopReason") != "tool_use" or not uses:
                    break
                if rounds > max_uses + 2:          # still searching past the limit: no answer was given
                    content = [{"text": ""}]
                    break
                convo.append({"role": "assistant", "content": content})
                results = []
                for tu in uses:
                    q = str((tu.get("input") or {}).get("query", ""))
                    if len(searches) >= max_uses:
                        payload = {"error": f"search limit ({max_uses}) reached: answer now with what you have"}
                    else:
                        searches.append(q)
                        try:
                            payload = {"results": await run_tool(q)}
                        except Exception as e:
                            payload = {"error": str(e)[:200]}
                    results.append({"toolResult": {"toolUseId": tu["toolUseId"], "content": [{"json": payload}],
                                                   "status": "error" if "error" in payload else "success"}})
                convo.append({"role": "user", "content": results})
        except Exception as e:
            last = f"{type(e).__name__}: {str(e)[:200]}"
            self.log(purpose, model, messages, None, error=last, backend="bedrock", searches=searches)
            raise RuntimeError(f"Bedrock call failed ({model}): {last}") from None
        text = strip_think("\n".join(b["text"] for b in content if "text" in b))
        out = {"text": text, "sources": [], "tokens_in": tin, "tokens_out": tout, "cost_usd": 0.0,
               "seconds": round(time.monotonic() - t0, 2), "model": model, "stop_reason": r.get("stopReason", ""),
               "searches": searches, "rounds": rounds}
        self.log(purpose, model, messages, text, backend="bedrock", default_sampling=model in self.no_temperature,
                 stop_reason=out["stop_reason"], searches=searches, rounds=rounds,
                 usage={k: out[k] for k in ("tokens_in", "tokens_out", "seconds")})
        return out

    async def aclose(self):
        pass


# models whose output limit on Bedrock is below the caps the runs ask for (Qwen3 32B: 8K tokens out)
OUTPUT_LIMIT = {"qwen.qwen3-32b": 8192}


def out_cap(model: str, max_tokens: int) -> int:
    return min([max_tokens] + [n for k, n in OUTPUT_LIMIT.items() if k in model])


def strip_think(text: str) -> str:
    import re
    return re.sub(r"<think>.*?</think>\s*", "", text or "", flags=re.S).strip()


def _closers(s: str) -> str:
    """The brackets still open at the end of `s` (strings skipped), closed in order."""
    stack, in_str, esc = [], False, False
    for ch in s:
        if in_str:
            esc, in_str = (not esc and ch == "\\"), in_str and not (ch == '"' and not esc)
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]" and stack:
            stack.pop()
    return "".join(reversed(stack))


def parse_json(text: str) -> dict:
    """The JSON object in a model's reply. Tolerates code fences, and two slips seen from the extractor (2 of 60
    replies): the outer brace left off, and a stray quote before it. {} when nothing can be read; never raises."""
    import re
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1].rsplit("```", 1)[0] if "\n" in t else t.strip("`")
    i = t.find("{")
    if i < 0:
        return {}
    body = t[i:t.rfind("}") + 1] if t.rfind("}") > i else t[i:]
    tries = [body, re.sub(r'"\s*(\}\s*)$', r"\1", body), t[i:] + _closers(t[i:])]
    tries.append(re.sub(r'"\s*(\}\s*)$', r"\1", tries[-1]))
    for cand in tries:
        try:
            out = json.loads(cand)
            return out if isinstance(out, dict) else {}
        except ValueError:
            continue
    return {}
