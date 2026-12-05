"""In-process adapters for local development and tests. Same contract as the DynamoDB/Postgres adapters (the contract
suite runs against both); never used in a deployed environment because state would be lost on scale-in (D2)."""
from __future__ import annotations

import asyncio
import copy
import time

from foodpath.core.models import Conflict, HistoryEntry, MealEntry, Profile, SavedPlan, SessionState, UserSummary, Window, utc_now_iso


class MemorySessions:
    def __init__(self, clock=time.time):
        self.items: dict[str, dict] = {}
        self.locks: dict[str, float] = {}
        self.clock = clock
        self._mu = asyncio.Lock()

    async def load(self, session_id: str) -> SessionState | None:
        d = self.items.get(session_id)
        return SessionState.from_dict(copy.deepcopy(d)) if d else None

    async def save(self, state: SessionState, expected_version: int) -> None:
        async with self._mu:
            cur = self.items.get(state.session_id)
            if (cur["version"] if cur else 0) != expected_version:
                raise Conflict(state.session_id)
            state.version = expected_version + 1
            self.items[state.session_id] = copy.deepcopy(state.to_dict())

    async def acquire_turn(self, session_id: str, ttl_s: int) -> bool:
        async with self._mu:
            now = self.clock()
            if self.locks.get(session_id, 0) > now:
                return False
            self.locks[session_id] = now + ttl_s
            return True

    async def release_turn(self, session_id: str) -> None:
        self.locks.pop(session_id, None)


class MemoryUsers:
    def __init__(self, plans: "MemoryPlans | None" = None, history: "MemoryHistory | None" = None, meals: "MemoryMeals | None" = None):
        self.profiles: dict[str, Profile] = {}
        self.plans, self.history, self.meals = plans, history, meals

    async def get_profile(self, user_id: str) -> Profile | None:
        p = self.profiles.get(user_id)
        return copy.deepcopy(p) if p else None

    async def put_profile(self, profile: Profile, expected_version: int | None) -> None:
        cur = self.profiles.get(profile.user_id)
        if (expected_version is None and cur is not None) or (expected_version is not None and (cur is None or cur.version != expected_version)):
            raise Conflict(profile.user_id)
        profile.version = (expected_version or 0) + 1
        profile.created_at = cur.created_at if cur else utc_now_iso()
        self.profiles[profile.user_id] = copy.deepcopy(profile)

    async def delete_user_data(self, user_id: str) -> None:
        self.profiles.pop(user_id, None)
        if self.plans is not None:
            self.plans.items.pop(user_id, None)
        if self.history is not None:
            self.history.items.pop(user_id, None)
        if self.meals is not None:
            self.meals.items.pop(user_id, None)

    async def list_users(self, limit: int = 50, cursor: str | None = None) -> tuple[list[UserSummary], str | None]:
        rows = sorted(((p.created_at, uid) for uid, p in self.profiles.items()), reverse=True)
        if cursor:
            rows = [r for r in rows if "|".join(r) < cursor]
        page = rows[:limit]
        users = [UserSummary(uid, created, self.profiles[uid].language) for created, uid in page]
        return users, ("|".join(page[-1]) if len(rows) > limit else None)


class MemoryHistory:
    def __init__(self, clock=time.time):
        self.items: dict[str, dict[str, HistoryEntry]] = {}
        self.clock = clock

    async def add(self, user_id: str, entry: HistoryEntry) -> None:
        self.items.setdefault(user_id, {})[entry.entry_id] = copy.deepcopy(entry)

    async def list(self, user_id: str, limit: int = 20, cursor: str | None = None) -> tuple[list[HistoryEntry], str | None]:
        now = self.clock()
        rows = sorted((e for e in self.items.get(user_id, {}).values() if e.expires_at > now), key=lambda e: e.entry_id, reverse=True)
        if cursor:
            rows = [e for e in rows if e.entry_id < cursor]
        page = rows[:limit]
        return copy.deepcopy(page), (page[-1].entry_id if len(rows) > limit else None)

    async def delete(self, user_id: str, entry_id: str) -> None:
        self.items.get(user_id, {}).pop(entry_id, None)

    async def clear(self, user_id: str) -> int:
        return len(self.items.pop(user_id, {}))


class MemoryMeals:
    def __init__(self):
        self.items: dict[str, dict[str, MealEntry]] = {}

    async def add(self, user_id: str, entry: MealEntry) -> None:
        self.items.setdefault(user_id, {})[entry.entry_id] = copy.deepcopy(entry)

    async def list(self, user_id: str, since: str = "", limit: int = 200) -> list[MealEntry]:
        rows = [e for e in self.items.get(user_id, {}).values() if e.date >= since]
        return copy.deepcopy(sorted(rows, key=lambda e: (e.date, e.entry_id), reverse=True)[:limit])

    async def delete(self, user_id: str, entry_id: str) -> None:
        self.items.get(user_id, {}).pop(entry_id, None)

    async def clear(self, user_id: str) -> int:
        return len(self.items.pop(user_id, {}))


class MemoryPlans:
    def __init__(self):
        self.items: dict[str, dict[str, SavedPlan]] = {}

    async def list(self, user_id: str, limit: int = 20) -> list[SavedPlan]:
        plans = sorted(self.items.get(user_id, {}).values(), key=lambda p: p.plan_id, reverse=True)   # ULIDs sort by time
        return copy.deepcopy(plans[:limit])

    async def put(self, user_id: str, plan: SavedPlan) -> None:
        self.items.setdefault(user_id, {})[plan.plan_id] = copy.deepcopy(plan)

    async def delete(self, user_id: str, plan_id: str) -> None:
        self.items.get(user_id, {}).pop(plan_id, None)


def window_bucket(window: Window, now: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(now)) if window is Window.DAY else str(int(now // 60))


class MemoryQuota:
    def __init__(self, clock=time.time):
        self.counts: dict[str, int] = {}
        self.clock = clock
        self._mu = asyncio.Lock()

    async def try_consume(self, key: str, limit: int, window: Window) -> bool:
        async with self._mu:
            k = f"{key}#{window_bucket(window, self.clock())}"
            if self.counts.get(k, 0) >= limit:
                return False
            self.counts[k] = self.counts.get(k, 0) + 1
            return True

    async def add(self, key: str, amount: int, window: Window) -> int:
        async with self._mu:
            k = f"{key}#{window_bucket(window, self.clock())}"
            self.counts[k] = self.counts.get(k, 0) + amount
            return self.counts[k]
