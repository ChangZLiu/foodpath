"""Session and global limits plus the spend circuit breaker (design 7, D13/D14).

Order matters: per-session checks run before the global daily cap, so a client hammering one session cannot burn
the day's allowance for everyone."""
from __future__ import annotations

from dataclasses import dataclass

from foodpath.core.config import EngineConfig
from foodpath.core.models import Window
from foodpath.ports import QuotaCounter, SessionStore

from .container import Settings

MICRO = 1_000_000


@dataclass
class Admission:
    ok: bool
    status: int = 200
    message: str = ""
    cfg: EngineConfig | None = None
    economy: bool = False


async def admit_turn(quota: QuotaCounter, sessions: SessionStore, sid: str, settings: Settings, cfg: EngineConfig) -> Admission:
    if not await quota.try_consume(f"sess:{sid}", settings.session_per_minute, Window.MINUTE):
        return Admission(False, 429, "Please wait a moment before sending another message.")
    spent = await quota.add("spend_micro_usd", 0, Window.DAY) / MICRO
    if spent >= settings.spend_pause_usd_day:
        return Admission(False, 503, "FoodPath is paused for today. Please try again tomorrow.")
    if not await quota.try_consume("turns:day", settings.daily_cap, Window.DAY):
        return Admission(False, 429, "FoodPath is at capacity today. Please try again tomorrow.")
    if not await sessions.acquire_turn(sid, settings.turn_lock_s):
        return Admission(False, 429, "Please wait for the current reply.")
    economy = spent >= settings.spend_economy_usd_day
    return Admission(True, cfg=cfg.economy() if economy else cfg, economy=economy)


async def record_spend(quota: QuotaCounter, usage: dict, settings: Settings) -> float:
    usd = (usage.get("tokens_in", 0) * settings.price_in_per_m + usage.get("tokens_out", 0) * settings.price_out_per_m) / MICRO
    await quota.add("spend_micro_usd", int(round(usd * MICRO)), Window.DAY)
    return usd
