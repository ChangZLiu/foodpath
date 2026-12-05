"""LLMPort on Amazon Bedrock (Converse API), design D4/D5/D16.

* boto3 is synchronous: calls run on a bounded thread pool; an asyncio semaphore sized to the Bedrock quota bounds
  in-flight calls per process (LLM_MAX_INFLIGHT).
* Throttling and transient errors are retried inside botocore (adaptive mode); what still fails raises to the core,
  which turns it into a "busy" error event.
* Structured tool use from Converse is rendered back to Qwen-style `<tool_call>` text, so the core keeps one parser.
* Converse returns no logprobs: mean_logprob is 0 (it only breaks ties between equal candidates)."""
from __future__ import annotations

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor

from foodpath.core.engine.parsing import tool_call_text
from foodpath.core.models import LLMRequest, LLMResult


def _tool_config(tools: list[dict] | None) -> dict | None:
    if not tools:
        return None
    specs = []
    for t in tools:
        fn = t.get("function", t)
        specs.append({"toolSpec": {"name": fn["name"], "description": fn.get("description", ""),
                                   "inputSchema": {"json": fn.get("parameters", {"type": "object"})}}})
    return {"tools": specs}


def _converse_messages(messages: list[dict]) -> tuple[list[dict], list[dict]]:
    system = [{"text": m["content"]} for m in messages if m["role"] == "system"]
    convo = [{"role": "assistant" if m["role"] == "assistant" else "user", "content": [{"text": m["content"]}]}
             for m in messages if m["role"] != "system"]
    return system, convo


def _result_text(output: dict) -> str:
    parts = []
    for block in output.get("message", {}).get("content", []):
        if "toolUse" in block:
            parts.append(tool_call_text(block["toolUse"]["name"], block["toolUse"].get("input") or {}))
        elif "text" in block:
            parts.append(block["text"])
    return "\n".join(parts)


class BedrockLLM:
    def __init__(self, model_id: str, region: str | None = None, max_inflight: int = 64, client=None):
        if client is None:
            import boto3
            from botocore.config import Config
            client = boto3.client("bedrock-runtime", region_name=region,
                                  config=Config(retries={"mode": "adaptive", "max_attempts": 4}, read_timeout=60,
                                                max_pool_connections=max_inflight))
        self.client, self.model_id = client, model_id
        self._sem = asyncio.Semaphore(max_inflight)
        self._pool = ThreadPoolExecutor(max_workers=max_inflight, thread_name_prefix="bedrock")

    @classmethod
    def from_env(cls, env) -> "BedrockLLM":
        return cls(env["MODEL_ID"], env.get("AWS_REGION"), int(env.get("LLM_MAX_INFLIGHT", "64")))

    def _converse(self, req: LLMRequest, temperature: float, top_p: float) -> LLMResult:
        system, convo = _converse_messages(req.messages)
        kw = {"modelId": self.model_id, "messages": convo,
              "inferenceConfig": {"maxTokens": req.max_tokens, "temperature": temperature, "topP": top_p}}
        if system:
            kw["system"] = system
        tc = _tool_config(req.tools)
        if tc:
            kw["toolConfig"] = tc
        t0 = time.monotonic()
        r = self.client.converse(**kw)
        usage = r.get("usage", {})
        return LLMResult(text=_result_text(r.get("output", {})), finish_reason=r.get("stopReason", ""),
                         tokens_in=int(usage.get("inputTokens", 0)), tokens_out=int(usage.get("outputTokens", 0)),
                         seconds=time.monotonic() - t0)

    async def _one(self, req: LLMRequest, temperature: float, top_p: float) -> LLMResult:
        async with self._sem:
            return await asyncio.get_running_loop().run_in_executor(self._pool, self._converse, req, temperature, top_p)

    async def complete(self, req: LLMRequest) -> LLMResult:
        return await self._one(req, req.temperature, req.top_p)

    async def sample(self, req: LLMRequest, n: int) -> list[LLMResult]:
        """[greedy] + n sampled draws, all in flight together."""
        return list(await asyncio.gather(self._one(req, 0.0, 1.0), *(self._one(req, req.temperature, req.top_p) for _ in range(n))))
