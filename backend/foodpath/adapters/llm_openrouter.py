"""LLMPort on OpenRouter (OpenAI-compatible chat completions), default model qwen/qwen3-32b.

* Thinking off: `reasoning: {"effort": "none"}` (the research ran Qwen3 with thinking disabled; `exclude` would only
  hide reasoning tokens that are still billed). OPENROUTER_REASONING=omit leaves the parameter out. Measured
  2026-11-05: DeepInfra still reasons with effort=none or enabled=false (~110 billed reasoning tokens for a one-word
  reply), so Qwen's own `/no_think` soft switch is also appended to the last user message (5 tokens, no reasoning).
* Routing: `require_parameters` (only providers that honour tools / reasoning), `data_collection: "deny"`
  (no providers that store or train on prompts), optional `zdr` (zero data retention endpoints only), optional pinning
  with OPENROUTER_PROVIDERS="deepinfra,..." (`only` those providers, no fallback to others: one serving stack, known
  prices, known data location; an outage there is a "busy" error instead of a silent switch).
* Sampling: `n` is not documented by OpenRouter, so 1 greedy + n sampled draws are n + 1 parallel requests. `seed` is
  sent only with OPENROUTER_SEED=1: with require_parameters it would exclude every provider that ignores seeds.
* Structured `tool_calls` are rendered back to Qwen-style `<tool_call>` text: the core keeps one parser.
* 429 / 5xx / timeouts are retried with backoff; a semaphore bounds in-flight calls per process.
* Deadlines: httpx's timeout is between bytes, and OpenRouter pads queued requests with whitespace, so a stalled
  provider could hold a call for many minutes (measured: up to 47). Each attempt has a hard limit
  (OPENROUTER_TIMEOUT_S, 40 s) and the call as a whole, retries included, another (OPENROUTER_DEADLINE_S, 50 s).

The API key comes from OPENROUTER_API_KEY, a file named by OPENROUTER_API_KEY_FILE (local runs), or a Secrets Manager
secret named by OPENROUTER_API_KEY_SECRET_ARN (deployed). It is never logged."""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import httpx

from foodpath.core.models import LLMRequest, LLMResult

API_URL = "https://openrouter.ai/api/v1/chat/completions"
RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


class OpenRouterError(RuntimeError):
    pass


def load_api_key(env) -> str:
    if env.get("OPENROUTER_API_KEY"):
        return env["OPENROUTER_API_KEY"].strip()
    if env.get("OPENROUTER_API_KEY_FILE"):
        return Path(env["OPENROUTER_API_KEY_FILE"]).expanduser().read_text().strip()
    if env.get("OPENROUTER_API_KEY_SECRET_ARN"):
        import boto3
        return boto3.client("secretsmanager").get_secret_value(SecretId=env["OPENROUTER_API_KEY_SECRET_ARN"])["SecretString"].strip()
    raise RuntimeError("LLM_BACKEND=openrouter needs OPENROUTER_API_KEY, OPENROUTER_API_KEY_FILE or OPENROUTER_API_KEY_SECRET_ARN")


def _tool_call_block(name: str, arguments) -> str:
    """Render one structured tool call as Qwen text; malformed argument JSON is kept raw for the lenient parser."""
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            return '<tool_call>\n{"name": ' + json.dumps(name) + ', "arguments": ' + arguments + "}\n</tool_call>"
    return "<tool_call>\n" + json.dumps({"name": name, "arguments": arguments or {}}, ensure_ascii=False) + "\n</tool_call>"


def result_text(message: dict) -> str:
    parts = [message.get("content") or ""]
    for call in message.get("tool_calls") or []:
        fn = call.get("function") or {}
        parts.append(_tool_call_block(fn.get("name", ""), fn.get("arguments") or {}))
    return "\n".join(p for p in parts if p)


class OpenRouterLLM:
    def __init__(self, api_key: str, model: str = "qwen/qwen3-32b", *, max_inflight: int = 16, reasoning: str = "none",
                 data_collection: str = "deny", zdr: bool = False, providers: tuple[str, ...] = (), use_seed: bool = False, timeout_s: float = 40.0,
                 deadline_s: float = 50.0, attempts: int = 4, retry_timeouts: bool = True,
                 transport: httpx.AsyncBaseTransport | None = None, sleep=asyncio.sleep, app_name: str = "FoodPath"):
        self.model, self.reasoning, self.attempts, self.sleep, self.use_seed = model, reasoning, attempts, sleep, use_seed
        self.timeout_s, self.deadline_s, self.retry_timeouts = timeout_s, deadline_s, retry_timeouts
        self.api_url = API_URL
        self.provider = {"require_parameters": True, "data_collection": data_collection, **({"zdr": True} if zdr else {}),
                         **({"only": list(providers), "allow_fallbacks": False} if providers else {})}
        self._sem = asyncio.Semaphore(max_inflight)
        self._client = httpx.AsyncClient(
            transport=transport, timeout=httpx.Timeout(timeout_s, connect=10.0),
            limits=httpx.Limits(max_connections=max_inflight, max_keepalive_connections=max_inflight),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json", "X-Title": app_name})

    @classmethod
    def from_env(cls, env) -> "OpenRouterLLM":
        return cls(load_api_key(env), env.get("MODEL_ID", "qwen/qwen3-32b"), max_inflight=int(env.get("LLM_MAX_INFLIGHT", "16")),
                   reasoning=env.get("OPENROUTER_REASONING", "none"), data_collection=env.get("OPENROUTER_DATA_COLLECTION", "deny"),
                   zdr=env.get("OPENROUTER_ZDR", "0") == "1", use_seed=env.get("OPENROUTER_SEED", "0") == "1",
                   providers=tuple(p.strip() for p in env.get("OPENROUTER_PROVIDERS", "").split(",") if p.strip()),
                   timeout_s=float(env.get("OPENROUTER_TIMEOUT_S", "40")), deadline_s=float(env.get("OPENROUTER_DEADLINE_S", "50")))

    def messages(self, msgs: list[dict]) -> list[dict]:
        if self.reasoning != "none" or not msgs:
            return msgs
        i = max((k for k, m in enumerate(msgs) if m.get("role") == "user"), default=None)
        if i is None or not isinstance(msgs[i].get("content"), str) or "/no_think" in msgs[i]["content"]:
            return msgs
        return [*msgs[:i], {**msgs[i], "content": msgs[i]["content"] + "\n/no_think"}, *msgs[i + 1:]]

    def body(self, req: LLMRequest, temperature: float, top_p: float, seed: int | None) -> dict:
        b = {"model": self.model, "messages": self.messages(req.messages), "max_tokens": req.max_tokens, "temperature": temperature,
             "top_p": top_p, "provider": self.provider}
        if self.use_seed and seed is not None:
            b["seed"] = seed
        if req.tools:
            b["tools"] = req.tools
        if self.reasoning != "omit":
            b["reasoning"] = {"effort": self.reasoning}
        return b

    async def _one(self, req: LLMRequest, temperature: float, top_p: float, seed: int | None) -> LLMResult:
        body, delay, last = self.body(req, temperature, top_p, seed), 1.0, None
        async with self._sem:
            start = time.monotonic()
            for _ in range(self.attempts):
                t0 = time.monotonic()
                left = self.deadline_s - (t0 - start)
                if left < min(1.0, self.deadline_s / 10):    # too little time left for a useful attempt
                    break
                try:
                    r = await asyncio.wait_for(self._client.post(self.api_url, json=body), min(self.timeout_s, left))
                except asyncio.TimeoutError:
                    last = OpenRouterError(f"no reply within {min(self.timeout_s, left):.0f} s")
                    if not self.retry_timeouts:
                        raise last from None    # the server is busy; a retry would queue behind the abandoned request
                except (httpx.TimeoutException, httpx.TransportError) as e:
                    last = OpenRouterError(f"transport error: {type(e).__name__}")
                else:
                    data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
                    err = data.get("error") if isinstance(data, dict) else None
                    if r.status_code == 200 and not err and data.get("choices"):
                        choice, usage = data["choices"][0], data.get("usage") or {}
                        return LLMResult(text=result_text(choice.get("message") or {}), finish_reason=choice.get("finish_reason") or "",
                                         tokens_in=int(usage.get("prompt_tokens", 0)), tokens_out=int(usage.get("completion_tokens", 0)),
                                         seconds=time.monotonic() - t0)
                    code = (err or {}).get("code", r.status_code) if isinstance(err, dict) else r.status_code
                    msg = (err or {}).get("message", "") if isinstance(err, dict) else ""
                    last = OpenRouterError(f"OpenRouter {code}: {str(msg)[:200]}")
                    if r.status_code not in RETRY_STATUS and not (r.status_code == 200 and err):
                        raise last              # 400 bad request, 401 key, 402 credits, 403 moderation: retrying won't help
                await self.sleep(min(delay, max(0.0, self.deadline_s - (time.monotonic() - start)) / 2))
                delay = min(delay * 2, 8.0)
        raise last or OpenRouterError("deadline exceeded")

    async def complete(self, req: LLMRequest) -> LLMResult:
        return await self._one(req, req.temperature, req.top_p, req.seed)

    async def sample(self, req: LLMRequest, n: int) -> list[LLMResult]:
        """[greedy] + n sampled draws, all in flight together (distinct seeds, where the provider honours them)."""
        base = req.seed or 0
        return list(await asyncio.gather(self._one(req, 0.0, 1.0, base),
                                         *(self._one(req, req.temperature, req.top_p, base + 1 + i) for i in range(n))))

    async def aclose(self) -> None:
        await self._client.aclose()
