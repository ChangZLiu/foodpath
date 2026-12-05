"""The daily spend counter shared by everything that pays a model: chat turns (limits.record_spend) and photo reads
(adapters/vision_openrouter). Photos stop once the day's pause limit is reached, as turns do."""
from __future__ import annotations

from foodpath.core.models import Window

MICRO = 1_000_000
KEY = "spend_micro_usd"


class SpendMeter:
    def __init__(self, quota, pause_usd_day: float, metrics=None, label: str = "vision"):
        self.quota, self.pause, self.metrics, self.label = quota, pause_usd_day, metrics, label

    async def spent(self) -> float:
        return await self.quota.add(KEY, 0, Window.DAY) / MICRO

    async def allow(self) -> bool:
        return await self.spent() < self.pause

    async def record(self, usd: float) -> None:
        await self.quota.add(KEY, int(round(max(0.0, usd) * MICRO)), Window.DAY)
        if self.metrics is not None:
            self.metrics.count(f"{self.label}_spend_micro_usd", int(round(usd * MICRO)))
