"""LLMPort on a self-hosted OpenAI-compatible server (llama.cpp or vLLM serving Qwen3), e.g. behind Cloudflare Access.

Same request loop as the OpenRouter adapter (retries, hard deadlines, `<tool_call>` rendering); the differences:
* no OpenRouter routing (`provider`) or `reasoning` fields; thinking is turned off with the chat template's
  `chat_template_kwargs: {"enable_thinking": false}` (llama.cpp --jinja, vLLM) and Qwen's `/no_think` soft switch;
* extra request headers (Cloudflare Access service token) next to the bearer token;
* a timeout is not retried: a single server keeps generating an abandoned request (a disconnect does not reliably
  reach it through the tunnel), so retries queued behind them and every call timed out (seen with 4 slots). Keep
  LLM_MAX_INFLIGHT at the server's parallel slots (llama.cpp -np); waiting for a free slot is not counted in the deadline.

Credentials are one JSON document {"api_key": "...", "headers": {"CF-Access-Client-Id": "...", ...}}, from
SELFHOSTED_CREDENTIALS_FILE (local runs) or the Secrets Manager secret SELFHOSTED_CREDENTIALS_SECRET_ARN (deployed).
They are never logged. SELFHOSTED_BASE_URL is the server's /v1 URL; MODEL_ID the name from its /v1/models.
A hosted OpenAI-compatible API (e.g. DeepInfra, https://api.deepinfra.com/v1/openai) works the same way; there
SELFHOSTED_RETRY_TIMEOUTS=1 (a timed-out call is dropped by the provider, so a retry is safe)."""
from __future__ import annotations

import json
from pathlib import Path

from foodpath.core.models import LLMRequest

from .llm_openrouter import OpenRouterLLM


def load_credentials(env) -> dict:
    if env.get("SELFHOSTED_CREDENTIALS_FILE"):
        raw = Path(env["SELFHOSTED_CREDENTIALS_FILE"]).expanduser().read_text()
    elif env.get("SELFHOSTED_CREDENTIALS_SECRET_ARN"):
        import boto3
        raw = boto3.client("secretsmanager").get_secret_value(SecretId=env["SELFHOSTED_CREDENTIALS_SECRET_ARN"])["SecretString"]
    else:
        raise RuntimeError("LLM_BACKEND=selfhosted needs SELFHOSTED_CREDENTIALS_FILE or SELFHOSTED_CREDENTIALS_SECRET_ARN")
    try:
        creds = json.loads(raw)
    except json.JSONDecodeError:
        raise RuntimeError("self-hosted model credentials are not JSON (is the secret still the deploy placeholder?)") from None
    headers = creds.get("headers") or {}
    if not isinstance(headers, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in headers.items()):
        raise RuntimeError('self-hosted model credentials: "headers" must map header names to strings')
    return {"api_key": str(creds.get("api_key") or ""), "headers": headers}


class SelfHostedLLM(OpenRouterLLM):
    def __init__(self, base_url: str, model: str, *, api_key: str = "", headers: dict | None = None,
                 template_kwargs: bool = True, **kw):
        super().__init__(api_key, model, reasoning="none", **kw)
        self.template_kwargs = template_kwargs
        self.api_url = base_url.rstrip("/") + "/chat/completions"
        self._client.headers.pop("X-Title", None)
        if not api_key:
            self._client.headers.pop("Authorization", None)
        self._client.headers.update(headers or {})

    @classmethod
    def from_env(cls, env) -> "SelfHostedLLM":
        if not env.get("SELFHOSTED_BASE_URL") or not env.get("MODEL_ID"):
            raise RuntimeError("LLM_BACKEND=selfhosted needs SELFHOSTED_BASE_URL (the /v1 URL) and MODEL_ID")
        creds = load_credentials(env)
        return cls(env["SELFHOSTED_BASE_URL"], env["MODEL_ID"], api_key=creds["api_key"], headers=creds["headers"],
                   max_inflight=int(env.get("LLM_MAX_INFLIGHT", "4")), use_seed=env.get("SELFHOSTED_SEED", "1") == "1",
                   retry_timeouts=env.get("SELFHOSTED_RETRY_TIMEOUTS", "0") == "1",
                   template_kwargs=env.get("SELFHOSTED_TEMPLATE_KWARGS", "1") == "1",
                   timeout_s=float(env.get("SELFHOSTED_TIMEOUT_S", "40")), deadline_s=float(env.get("SELFHOSTED_DEADLINE_S", "50")))

    def body(self, req: LLMRequest, temperature: float, top_p: float, seed: int | None) -> dict:
        b = super().body(req, temperature, top_p, seed)
        b.pop("provider", None)
        b.pop("reasoning", None)
        if self.template_kwargs:     # a hosted API that rejects the field: SELFHOSTED_TEMPLATE_KWARGS=0 (/no_think stays)
            b["chat_template_kwargs"] = {"enable_thinking": False}
        return b
