"""LLMPort that uses a primary model (the self-hosted one) and, when a call to it fails, the backup (OpenRouter).

The self-hosted server sits on one machine behind a Cloudflare tunnel; when that machine or the tunnel is down every call
fails (Cloudflare 530), and the app must not drop to its no-model word lists. A failed call is sent again to the backup
at once, and for COOLDOWN_S after a failure the primary is skipped altogether, so each turn does not first wait out the
dead server. The first call after the cooldown tries the primary again.

LLM_FALLBACK=openrouter (container.py) wraps the LLM_BACKEND adapter in this one; the backup's model is
FALLBACK_MODEL_ID (default qwen/qwen3-32b) with the OpenRouter key from OPENROUTER_API_KEY[_FILE|_SECRET_ARN]."""
from __future__ import annotations

import logging
import time

from foodpath.core.models import LLMRequest, LLMResult

log = logging.getLogger("foodpath.llm")
COOLDOWN_S = 60.0


class FallbackLLM:
    def __init__(self, primary, backup, *, cooldown_s: float = COOLDOWN_S, clock=time.monotonic, metrics=None):
        self.primary, self.backup, self.cooldown_s, self.clock, self.metrics = primary, backup, cooldown_s, clock, metrics
        self._down_until = 0.0

    def _primary_up(self) -> bool:
        return self.clock() >= self._down_until

    def _failed(self, e: Exception) -> None:
        self._down_until = self.clock() + self.cooldown_s
        log.warning("primary model failed (%s: %s); using the fallback for %.0f s", type(e).__name__, str(e)[:160], self.cooldown_s)
        if self.metrics is not None:
            self.metrics.count("llm_fallback", reason=type(e).__name__)

    async def complete(self, req: LLMRequest) -> LLMResult:
        if self._primary_up():
            try:
                return await self.primary.complete(req)
            except Exception as e:   # noqa: BLE001 - any failure of the primary: the backup answers
                self._failed(e)
        return await self.backup.complete(req)

    async def sample(self, req: LLMRequest, n: int) -> list[LLMResult]:
        if self._primary_up():
            try:
                return await self.primary.sample(req, n)
            except Exception as e:   # noqa: BLE001
                self._failed(e)
        return await self.backup.sample(req, n)

    async def aclose(self) -> None:
        for m in (self.primary, self.backup):
            close = getattr(m, "aclose", None)
            if close is not None:
                await close()
