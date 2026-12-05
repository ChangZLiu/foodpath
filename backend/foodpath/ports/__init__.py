"""Ports: the only way the core reaches the outside world (design section 5.1). v1 and v2 are two sets of adapters
behind these interfaces."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from foodpath.core.models import (HistoryEntry, LLMRequest, MealEntry, LLMResult, Profile, SavedPlan, SearchProgram, SessionState, Site,
                                  UserSummary, Vocabulary, Window)


class LLMPort(Protocol):
    async def complete(self, req: LLMRequest) -> LLMResult: ...            # one call; retries/backoff inside
    async def sample(self, req: LLMRequest, n: int) -> list[LLMResult]: ...  # [greedy] + n sampled, in parallel


class SiteRepository(Protocol):
    def search(self, program: SearchProgram, limit: int = 10, near: tuple[float, float] | None = None) -> list[Site]: ...  # near: nearest first
    def get(self, site_id: str) -> Site | None: ...
    def vocabulary(self) -> Vocabulary: ...        # categories, counties, cities — used by grounding/receivers
    def version(self) -> str: ...                  # data version, recorded in each plan for provenance


class SessionStore(Protocol):
    async def load(self, session_id: str) -> SessionState | None: ...
    async def save(self, state: SessionState, expected_version: int) -> None: ...   # raises Conflict; bumps state.version
    async def acquire_turn(self, session_id: str, ttl_s: int) -> bool: ...          # one turn in flight
    async def release_turn(self, session_id: str) -> None: ...


class UserRepository(Protocol):
    async def get_profile(self, user_id: str) -> Profile | None: ...
    async def put_profile(self, profile: Profile, expected_version: int | None) -> None: ...   # None = create
    async def delete_user_data(self, user_id: str) -> None: ...     # profile, plans, history: everything keyed by user
    async def list_users(self, limit: int = 50, cursor: str | None = None) -> tuple[list[UserSummary], str | None]: ...  # newest first


class PlanRepository(Protocol):
    async def list(self, user_id: str, limit: int = 20) -> list[SavedPlan]: ...
    async def put(self, user_id: str, plan: SavedPlan) -> None: ...
    async def delete(self, user_id: str, plan_id: str) -> None: ...


class HistoryRepository(Protocol):
    async def add(self, user_id: str, entry: HistoryEntry) -> None: ...
    async def list(self, user_id: str, limit: int = 20, cursor: str | None = None) -> tuple[list[HistoryEntry], str | None]: ...
    async def delete(self, user_id: str, entry_id: str) -> None: ...
    async def clear(self, user_id: str) -> int: ...                  # returns entries removed


class MealRepository(Protocol):
    async def add(self, user_id: str, entry: MealEntry) -> None: ...
    async def list(self, user_id: str, since: str = "", limit: int = 200) -> list[MealEntry]: ...   # newest day first
    async def delete(self, user_id: str, entry_id: str) -> None: ...
    async def clear(self, user_id: str) -> int: ...


class QuotaCounter(Protocol):
    async def try_consume(self, key: str, limit: int, window: Window) -> bool: ...   # atomic: day cap, per session/min
    async def add(self, key: str, amount: int, window: Window) -> int: ...            # running total (spend breaker)


class FieldEncryptor(Protocol):
    def encrypt(self, plaintext: bytes, context: dict[str, str]) -> bytes: ...   # context binds to user_id + field
    def decrypt(self, blob: bytes, context: dict[str, str]) -> bytes: ...


class Metrics(Protocol):
    def stage(self, name: str, seconds: float, **dims) -> None: ...
    def model_call(self, role: str, seconds: float, tokens_in: int, tokens_out: int, ok: bool) -> None: ...
    def count(self, name: str, value: float = 1, **dims) -> None: ...
    def flush(self) -> None: ...


class Clock(Protocol):
    def now(self) -> float: ...


@dataclass
class TurnDeps:
    llm: LLMPort
    sites: SiteRepository
    sessions: SessionStore
    users: UserRepository
    plans: PlanRepository
    quota: QuotaCounter
    crypto: FieldEncryptor
    metrics: Metrics
    history: HistoryRepository
    travel: object = None      # TravelPort: async trips(origin, [points], depart) -> [core.travel.Trip]; None = estimates
    nutrition: object = None   # core.engine.guide.NutritionTables (pantry guide reference data); None = no guide
    nutrition_qa: object = None   # core.nutrition_qa.types.QAKnowledge; None = nutrition answers off (NUTRITION_RECS_ENABLED)
    meals: object = None          # MealRepository; None = meal history off
    vision: object = None         # adapters/vision_openrouter.OpenRouterVision (VISION=openrouter); None = the CLIP reader
