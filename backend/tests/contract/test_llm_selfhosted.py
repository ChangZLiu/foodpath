"""Self-hosted (vLLM behind Cloudflare Access) adapter against a mock HTTP transport (no network, no credentials)."""
from __future__ import annotations

import json

import httpx
import pytest

from foodpath.adapters.llm_selfhosted import SelfHostedLLM, load_credentials
from foodpath.core.models import LLMRequest

REQ = LLMRequest(role="intake", messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}], max_tokens=64,
                 temperature=0.7, top_p=0.9, seed=7)
HEADERS = {"CF-Access-Client-Id": "id.access", "CF-Access-Client-Secret": "not-a-real-secret"}


def llm(handler, **kw):
    async def no_sleep(_):
        return None
    return SelfHostedLLM("https://llm.example.org/v1/", "Qwen/Qwen3-8B", transport=httpx.MockTransport(handler), sleep=no_sleep, **kw)


async def test_request_goes_to_the_server_with_access_headers_and_thinking_off():
    seen = []

    def handler(request):
        seen.append((request, json.loads(request.content)))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 3, "completion_tokens": 1}})
    out = await llm(handler, api_key="tok", headers=HEADERS).sample(REQ, 2)
    assert [o.text for o in out] == ["ok", "ok", "ok"]
    req, body = seen[0]
    assert str(req.url) == "https://llm.example.org/v1/chat/completions"
    assert req.headers["authorization"] == "Bearer tok" and req.headers["cf-access-client-id"] == "id.access"
    assert req.headers["cf-access-client-secret"] == "not-a-real-secret" and "x-title" not in req.headers
    assert body["model"] == "Qwen/Qwen3-8B" and body["chat_template_kwargs"] == {"enable_thinking": False}
    assert "provider" not in body and "reasoning" not in body
    assert body["messages"][-1]["content"].endswith("/no_think")


async def test_no_bearer_header_without_an_api_key():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
    await llm(handler, headers=HEADERS).complete(REQ)
    assert "authorization" not in seen[0].headers


async def test_a_timeout_is_not_retried_but_a_server_error_is():
    import asyncio
    from foodpath.adapters.llm_openrouter import OpenRouterError
    calls = {"slow": 0, "flaky": 0}

    async def slow(request):
        calls["slow"] += 1
        await asyncio.sleep(5)
        return httpx.Response(200, json={"choices": [{"message": {"content": "late"}}]})

    def flaky(request):
        calls["flaky"] += 1
        return httpx.Response(502) if calls["flaky"] == 1 else httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
    with pytest.raises(OpenRouterError):
        await llm(slow, timeout_s=0.2, deadline_s=2.0, retry_timeouts=False).complete(REQ)
    assert calls["slow"] == 1
    assert (await llm(flaky, retry_timeouts=False).complete(REQ)).text == "ok" and calls["flaky"] == 2


def test_credentials_file_and_placeholder(tmp_path):
    f = tmp_path / "creds.json"
    f.write_text(json.dumps({"api_key": "tok", "headers": HEADERS}))
    assert load_credentials({"SELFHOSTED_CREDENTIALS_FILE": str(f)}) == {"api_key": "tok", "headers": HEADERS}
    f.write_text("RandomPlaceholderFromTheDeploy")
    with pytest.raises(RuntimeError, match="placeholder"):
        load_credentials({"SELFHOSTED_CREDENTIALS_FILE": str(f)})
    with pytest.raises(RuntimeError):
        SelfHostedLLM.from_env({"SELFHOSTED_CREDENTIALS_FILE": str(f)})     # no base URL / model
