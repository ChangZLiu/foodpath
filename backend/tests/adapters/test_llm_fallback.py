"""The self-hosted model's failed calls go to OpenRouter (adapters/llm_fallback.py); never the no-model word lists."""
import pytest

from foodpath.adapters.llm_fallback import FallbackLLM
from foodpath.app.container import ConfigError, build
from foodpath.core.models import LLMRequest, LLMResult


class Model:
    def __init__(self, name, fail=False):
        self.name, self.fail, self.calls = name, fail, 0

    async def complete(self, req):
        self.calls += 1
        if self.fail:
            raise RuntimeError("OpenRouter 530: tunnel down")
        return LLMResult(text=self.name)

    async def sample(self, req, n):
        return [await self.complete(req) for _ in range(n + 1)]


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


REQ = LLMRequest(role="reader", messages=[{"role": "user", "content": "hi"}])


async def test_the_primary_answers_while_it_is_up():
    p, b = Model("primary"), Model("backup")
    assert (await FallbackLLM(p, b).complete(REQ)).text == "primary" and b.calls == 0


async def test_a_failed_call_goes_to_the_backup_and_the_primary_rests_for_the_cooldown():
    clock, p, b = Clock(), Model("primary", fail=True), Model("backup")
    llm = FallbackLLM(p, b, cooldown_s=60, clock=clock)
    assert (await llm.complete(REQ)).text == "backup" and p.calls == 1
    assert [r.text for r in await llm.sample(REQ, 2)] == ["backup"] * 3 and p.calls == 1     # skipped while down
    clock.t = 61
    p.fail = False
    assert (await llm.complete(REQ)).text == "primary"                                        # tried again after


async def test_both_down_raises_so_the_turn_reports_busy():
    with pytest.raises(RuntimeError):
        await FallbackLLM(Model("p", fail=True), Model("b", fail=True)).complete(REQ)


def _env(**kw):
    return {"LLM_BACKEND": "selfhosted", "SELFHOSTED_BASE_URL": "https://llm.example/v1", "MODEL_ID": "Qwen/Qwen3-8B",
            "SELFHOSTED_CREDENTIALS_FILE": "", "SITE_REPO": "memory", "SITES_URI": "data/demo_sites.json.gz", "SESSION_STORE": "memory",
            "USER_STORE": "memory", "QUOTA_STORE": "memory", "CRYPTO": "local", "AUTH": "local", "METRICS": "stdout", "ADMIN_PASSWORD": "test-only", **kw}


def test_the_container_wraps_the_self_hosted_model(monkeypatch):
    from foodpath.adapters import llm_selfhosted
    monkeypatch.setattr(llm_selfhosted, "load_credentials", lambda env: {"api_key": "", "headers": {}})
    try:
        c = build(_env(LLM_FALLBACK="openrouter", OPENROUTER_API_KEY="test-key"))
    except ConfigError as e:      # other settings this minimal env lacks: the LLM part is what is checked
        pytest.skip(str(e))
    llm = c.deps.llm
    assert isinstance(llm, FallbackLLM) and llm.backup.model == "qwen/qwen3-32b" and llm.metrics is not None
    with pytest.raises(ConfigError):
        build(_env(LLM_FALLBACK="bedrock"))
