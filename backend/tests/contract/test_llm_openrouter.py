"""OpenRouter adapter against a mock HTTP transport (no network, no key)."""
from __future__ import annotations

import json

import httpx
import pytest

from foodpath.adapters.llm_openrouter import OpenRouterError, OpenRouterLLM, load_api_key
from foodpath.core.engine.intake import INTAKE_TOOLS, parse_intake
from foodpath.core.models import LLMRequest

KEY = "sk-or-test-not-a-real-key"
REQ = LLMRequest(role="intake", messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}], tools=INTAKE_TOOLS,
                 max_tokens=512, temperature=0.7, top_p=0.9, seed=7)
TOOL_REPLY = {"choices": [{"finish_reason": "tool_calls", "message": {"content": None, "tool_calls": [{"type": "function", "function": {
    "name": "report_evidence_state", "arguments": json.dumps({"needs": [{"service_categories": ["Food Assistance"]}], "sources": [1]})}}]}}],
    "usage": {"prompt_tokens": 900, "completion_tokens": 80}}


def llm(handler, **kw):
    async def no_sleep(_):
        return None
    return OpenRouterLLM(KEY, transport=httpx.MockTransport(handler), sleep=no_sleep, **kw)


async def test_request_body_and_tool_call_rendering():
    seen = []

    def handler(request):
        seen.append((request, json.loads(request.content)))
        return httpx.Response(200, json=TOOL_REPLY)
    out = await llm(handler).sample(REQ, 4)
    assert len(out) == 5 and len(seen) == 5
    req0, body = seen[0]
    assert str(req0.url) == "https://openrouter.ai/api/v1/chat/completions" and req0.headers["authorization"] == f"Bearer {KEY}"
    assert body["model"] == "qwen/qwen3-32b" and body["reasoning"] == {"effort": "none"}
    assert body["messages"][-1]["content"].endswith("\n/no_think")                       # providers that ignore `reasoning`
    assert REQ.messages[-1]["content"].count("/no_think") == 0                           # the caller's request is untouched
    assert body["provider"] == {"require_parameters": True, "data_collection": "deny"}
    assert body["tools"][0]["function"]["name"] == "report_evidence_state" and "seed" not in body
    assert sorted(b["temperature"] for _, b in seen) == [0.0, 0.7, 0.7, 0.7, 0.7]          # greedy + 4 sampled
    assert parse_intake(out[0].text)["needs"][0]["service_categories"] == ["Food Assistance"]
    assert out[0].tokens_in == 900 and out[0].tokens_out == 80 and out[0].finish_reason == "tool_calls"


async def test_options_seed_zdr_and_reasoning_omit():
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
    await llm(handler, use_seed=True, zdr=True, reasoning="omit").complete(REQ)
    assert bodies[0]["seed"] == 7 and bodies[0]["provider"]["zdr"] is True and "reasoning" not in bodies[0]


async def test_pinned_providers_allow_no_fallback():
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
    await llm(handler, providers=("deepinfra",)).complete(REQ)
    assert bodies[0]["provider"] == {"require_parameters": True, "data_collection": "deny", "only": ["deepinfra"], "allow_fallbacks": False}
    assert OpenRouterLLM.from_env({"OPENROUTER_API_KEY": KEY, "OPENROUTER_PROVIDERS": " deepinfra, "}).provider["only"] == ["deepinfra"]


async def test_transient_errors_are_retried_and_permanent_ones_are_not():
    calls = {"n": 0}

    def flaky(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, json={"error": {"code": 429, "message": "rate limited"}})
        if calls["n"] == 2:
            return httpx.Response(200, json={"error": {"code": 502, "message": "provider error"}})   # errors can come with 200
        return httpx.Response(200, json={"choices": [{"message": {"content": "fine"}}]})
    assert (await llm(flaky).complete(REQ)).text == "fine" and calls["n"] == 3

    def bad_key(request):
        calls["n"] += 1
        return httpx.Response(401, json={"error": {"code": 401, "message": "No auth credentials found"}})
    calls["n"] = 0
    with pytest.raises(OpenRouterError) as e:
        await llm(bad_key).complete(REQ)
    assert calls["n"] == 1 and "401" in str(e.value) and KEY not in str(e.value)


async def test_a_stalled_provider_hits_the_deadline_instead_of_hanging():
    """httpx's timeout is between bytes; a provider kept alive by padding must still be cut off."""
    import asyncio
    import time as _time
    calls = {"n": 0}

    async def stalled(request):
        calls["n"] += 1
        await asyncio.sleep(30)
        return httpx.Response(200, json={"choices": [{"message": {"content": "late"}}]})
    t0 = _time.monotonic()
    with pytest.raises(OpenRouterError):
        await llm(stalled, timeout_s=0.2, deadline_s=0.5).complete(REQ)
    assert _time.monotonic() - t0 < 2 and calls["n"] >= 1


async def test_malformed_tool_arguments_reach_the_lenient_parser():
    reply = {"choices": [{"message": {"tool_calls": [{"function": {"name": "report_evidence_state",
             "arguments": '{"needs": [{"service_categories": ["Food Assistance"]}], "sources": [1'}}]}}]}   # truncated JSON
    out = await llm(lambda r: httpx.Response(200, json=reply)).complete(REQ)
    assert parse_intake(out.text)["needs"][0]["service_categories"] == ["Food Assistance"]


def test_key_sources(tmp_path):
    f = tmp_path / "key"
    f.write_text(KEY + "\n")
    assert load_api_key({"OPENROUTER_API_KEY_FILE": str(f)}) == KEY
    assert load_api_key({"OPENROUTER_API_KEY": " k "}) == "k"
    with pytest.raises(RuntimeError):
        load_api_key({})
