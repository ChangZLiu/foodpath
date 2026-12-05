"""Bedrock adapter request/response mapping (stub client, no network), adapter selection, and the core's import rule."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from foodpath.adapters.llm_bedrock import BedrockLLM
from foodpath.app.container import ConfigError, build
from foodpath.core.engine.intake import INTAKE_TOOLS, parse_intake
from foodpath.core.models import LLMRequest

CORE = Path(__file__).resolve().parents[2] / "foodpath" / "core"


class StubBedrock:
    def __init__(self):
        self.requests = []

    def converse(self, **kw):
        self.requests.append(kw)
        return {"output": {"message": {"content": [{"text": "<think>x</think>"},
                {"toolUse": {"toolUseId": "1", "name": "report_evidence_state",
                             "input": {"needs": [{"service_categories": ["Food Assistance"]}], "sources": [1]}}}]}},
                "stopReason": "tool_use", "usage": {"inputTokens": 900, "outputTokens": 120}}


async def test_bedrock_sample_maps_tools_and_renders_tool_use():
    stub = StubBedrock()
    llm = BedrockLLM("qwen.qwen3-32b-v1:0", client=stub, max_inflight=4)
    req = LLMRequest(role="intake", messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}],
                     tools=INTAKE_TOOLS, max_tokens=512, temperature=0.7, top_p=0.9)
    out = await llm.sample(req, 4)
    assert len(out) == 5 and len(stub.requests) == 5
    assert stub.requests[0]["inferenceConfig"]["temperature"] == 0.0                  # greedy first
    assert {r["inferenceConfig"]["temperature"] for r in stub.requests[1:]} == {0.7}
    assert stub.requests[0]["system"] == [{"text": "sys"}] and stub.requests[0]["messages"][0]["role"] == "user"
    assert stub.requests[0]["toolConfig"]["tools"][0]["toolSpec"]["name"] == "report_evidence_state"
    assert parse_intake(out[0].text)["needs"][0]["service_categories"] == ["Food Assistance"]
    assert out[0].tokens_in == 900 and out[0].tokens_out == 120


LOCAL = {"LLM_BACKEND": "fake", "SITE_REPO": "memory", "SITES_URI": str(Path(__file__).resolve().parents[2] / "data" / "demo_sites.json.gz"),
         "SESSION_STORE": "memory", "USER_STORE": "memory", "QUOTA_STORE": "memory", "CRYPTO": "local", "AUTH": "local", "ADMIN_PASSWORD": "pw", "METRICS": "stdout"}


def test_local_configuration_builds():
    c = build({**LOCAL, "ENGINE_S_DRAWS_RECEIVERS": "0", "DAILY_CAP": "7"})
    assert c.cfg.s_draws_receivers == 0 and c.settings.daily_cap == 7 and c.deps.sites.version() == "demo-1"


@pytest.mark.parametrize("change", [{"LLM_BACKEND": None}, {"SESSION_STORE": "redis"}, {"SITE_REPO": "postgis"}, {"AUTH": "magic"}])
def test_missing_or_unimplemented_configuration_fails_loudly(change):
    env = {**LOCAL, **change}
    env = {k: v for k, v in env.items() if v is not None}
    with pytest.raises(ConfigError):
        build(env)


def test_core_never_imports_adapters_or_cloud_sdks():
    banned = ("foodpath.adapters", "foodpath.app", "boto3", "botocore", "fastapi", "jwt", "httpx")
    for path in CORE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            for n in names:
                assert not n.startswith(banned), f"{path.name} imports {n}"
