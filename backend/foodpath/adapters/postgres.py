"""Users, profiles, plans and history on PostgreSQL (design 6.2; Aurora Serverless v2 in the deployed v1), through an
executor from pg_executor (Data API deployed, psycopg locally).

SQL rules that keep both identical: named parameters (:name); timestamps written as ISO strings with CAST(... AS
timestamptz) and read back as epoch microseconds; JSON written as text and CAST to jsonb, read back CAST AS text;
encrypted values stored as base64 text (no bytea). No SQL may contain ':' except before a parameter name."""
from __future__ import annotations

import base64
import json
from datetime import datetime, timezone

from foodpath.core.models import Conflict, HistoryEntry, MealEntry, Profile, SavedPlan, UserSummary
from foodpath.ports import FieldEncryptor

from .crypto import open_json, seal_json
from .pg_executor import _PARAM, DataApiExecutor, PsycopgExecutor, executor_from_env

__all__ = ["PgUsers", "PgPlans", "PgHistory", "DataApiExecutor", "PsycopgExecutor", "executor_from_env", "_PARAM"]


def _iso(us) -> str:
    return datetime.fromtimestamp(int(us) / 1_000_000, timezone.utc).isoformat(timespec="seconds") if us is not None else ""


def _b64(blob: bytes | None) -> str | None:
    return base64.b64encode(blob).decode() if blob is not None else None


def _unb64(text: str | None) -> bytes | None:
    return base64.b64decode(text) if text else None


# ----------------------------------------------------------------------------------------------------------------
# repositories
# ----------------------------------------------------------------------------------------------------------------
ENSURE_USER = "INSERT INTO users (user_id) VALUES (:u) ON CONFLICT (user_id) DO NOTHING"
EPOCH_US = "CAST(extract(epoch FROM {col}) * 1000000 AS bigint)"


class PgUsers:
    def __init__(self, db, crypto: FieldEncryptor):
        self.db, self.crypto = db, crypto

    async def get_profile(self, user_id: str) -> Profile | None:
        rows = await self.db.query(
            "SELECT p.language, CAST(p.consents AS text) AS consents, CAST(p.prefs AS text) AS prefs, p.health_enc, p.location_enc, "
            f"p.version, {EPOCH_US.format(col='u.created_at')} AS created_us "
            "FROM profiles p JOIN users u ON u.user_id = p.user_id WHERE p.user_id = :u", {"u": user_id})
        if not rows:
            return None
        r = rows[0]
        return Profile(user_id=user_id, language=r["language"], consents=json.loads(r["consents"]), prefs=json.loads(r["prefs"]),
                       health=open_json(self.crypto, _unb64(r["health_enc"]), user_id, "profile.health"),
                       location=open_json(self.crypto, _unb64(r["location_enc"]), user_id, "profile.location"),
                       version=int(r["version"]), created_at=_iso(r["created_us"]))

    async def put_profile(self, profile: Profile, expected_version: int | None) -> None:
        p = {"u": profile.user_id, "lang": profile.language, "consents": json.dumps(profile.consents), "prefs": json.dumps(profile.prefs),
             "health": _b64(seal_json(self.crypto, profile.health, profile.user_id, "profile.health")),
             "loc": _b64(seal_json(self.crypto, profile.location, profile.user_id, "profile.location"))}
        async with self.db.transaction() as tx:
            if expected_version is None:
                await tx.query(ENSURE_USER, {"u": profile.user_id})
                rows = await tx.query(
                    "INSERT INTO profiles (user_id, language, consents, prefs, health_enc, location_enc, version) "
                    "VALUES (:u, :lang, CAST(:consents AS jsonb), CAST(:prefs AS jsonb), :health, :loc, 1) "
                    "ON CONFLICT (user_id) DO NOTHING RETURNING version", p)
            else:
                rows = await tx.query(
                    "UPDATE profiles SET language = :lang, consents = CAST(:consents AS jsonb), prefs = CAST(:prefs AS jsonb), "
                    "health_enc = :health, location_enc = :loc, version = version + 1 "
                    "WHERE user_id = :u AND version = :v RETURNING version", {**p, "v": expected_version})
            if not rows:
                raise Conflict(profile.user_id)
            created = await tx.query(f"SELECT {EPOCH_US.format(col='created_at')} AS us FROM users WHERE user_id = :u", {"u": profile.user_id})
        profile.version, profile.created_at = int(rows[0]["version"]), _iso(created[0]["us"])

    async def delete_user_data(self, user_id: str) -> None:
        await self.db.query("DELETE FROM users WHERE user_id = :u", {"u": user_id})      # profiles, plans, history cascade

    async def list_users(self, limit: int = 50, cursor: str | None = None) -> tuple[list[UserSummary], str | None]:
        sql = (f"SELECT u.user_id, {EPOCH_US.format(col='u.created_at')} AS created_us, COALESCE(p.language, 'en') AS language "
               "FROM users u LEFT JOIN profiles p ON p.user_id = u.user_id ")
        params = {"n": limit + 1}
        if cursor:
            us, _, uid = cursor.partition("|")
            sql += f"WHERE ({EPOCH_US.format(col='u.created_at')}, u.user_id) < (:cus, :cuid) "
            params.update(cus=int(us), cuid=uid)
        rows = await self.db.query(sql + "ORDER BY u.created_at DESC, u.user_id DESC LIMIT :n", params)
        page = rows[:limit]
        nxt = f"{page[-1]['created_us']}|{page[-1]['user_id']}" if len(rows) > limit else None
        return [UserSummary(r["user_id"], _iso(r["created_us"]), r["language"]) for r in page], nxt


class PgPlans:
    def __init__(self, db, crypto: FieldEncryptor):
        self.db, self.crypto = db, crypto

    async def list(self, user_id: str, limit: int = 20) -> list[SavedPlan]:
        rows = await self.db.query(
            f"SELECT plan_id, {EPOCH_US.format(col='created_at')} AS created_us, title, CAST(plan AS text) AS plan, health_enc, "
            "site_data_version FROM plans WHERE user_id = :u ORDER BY plan_id DESC LIMIT :n", {"u": user_id, "n": limit})
        out = []
        for r in rows:
            plan = json.loads(r["plan"])
            meta = plan.pop("_meta", {}) if isinstance(plan, dict) else {}     # target_date, made_local, source, session_id
            out.append(SavedPlan(plan_id=r["plan_id"], created_at=_iso(r["created_us"]), plan=plan,
                                 health=open_json(self.crypto, _unb64(r["health_enc"]), user_id, f"plan.{r['plan_id']}.health"),
                                 site_data_version=r["site_data_version"], title=r["title"],
                                 **{k: v for k, v in meta.items() if k in ("target_date", "made_local", "source", "session_id")}))
        return out

    async def put(self, user_id: str, plan: SavedPlan) -> None:
        async with self.db.transaction() as tx:
            await tx.query(ENSURE_USER, {"u": user_id})
            await tx.query(
                "INSERT INTO plans (plan_id, user_id, created_at, title, plan, health_enc, site_data_version) "
                "VALUES (:id, :u, CAST(:created AS timestamptz), :title, CAST(:plan AS jsonb), :health, :ver) "
                "ON CONFLICT (plan_id) DO UPDATE SET title = EXCLUDED.title, plan = EXCLUDED.plan, health_enc = EXCLUDED.health_enc "
                "WHERE plans.user_id = EXCLUDED.user_id",
                {"id": plan.plan_id, "u": user_id, "created": plan.created_at, "title": plan.title,
                 "plan": json.dumps({**plan.plan, "_meta": {"target_date": plan.target_date, "made_local": plan.made_local,
                                                            "source": plan.source, "session_id": plan.session_id}}),
                 "health": _b64(seal_json(self.crypto, plan.health, user_id, f"plan.{plan.plan_id}.health")), "ver": plan.site_data_version})

    async def delete(self, user_id: str, plan_id: str) -> None:
        await self.db.query("DELETE FROM plans WHERE user_id = :u AND plan_id = :id", {"u": user_id, "id": plan_id})


class PgMeals:
    def __init__(self, db, crypto: FieldEncryptor):
        self.db, self.crypto = db, crypto

    async def add(self, user_id: str, e: MealEntry) -> None:
        async with self.db.transaction() as tx:
            await tx.query(ENSURE_USER, {"u": user_id})
            await tx.query("INSERT INTO meals (entry_id, user_id, eaten_on, created_at, source, items_enc) "
                           "VALUES (:id, :u, :d, CAST(:created AS timestamptz), :src, :items)",
                           {"id": e.entry_id, "u": user_id, "d": e.date, "created": e.created_at, "src": e.source,
                            "items": _b64(seal_json(self.crypto, {"items": e.items}, user_id, f"meal.{e.entry_id}.items"))})

    async def list(self, user_id: str, since: str = "", limit: int = 200) -> list[MealEntry]:
        rows = await self.db.query(
            f"SELECT entry_id, eaten_on, {EPOCH_US.format(col='created_at')} AS created_us, source, items_enc FROM meals "
            "WHERE user_id = :u AND eaten_on >= :since ORDER BY eaten_on DESC, entry_id DESC LIMIT :n", {"u": user_id, "since": since, "n": limit})
        return [MealEntry(entry_id=r["entry_id"], date=r["eaten_on"], created_at=_iso(r["created_us"]), source=r["source"],
                          items=open_json(self.crypto, _unb64(r["items_enc"]), user_id, f"meal.{r['entry_id']}.items").get("items", []))
                for r in rows]

    async def delete(self, user_id: str, entry_id: str) -> None:
        await self.db.query("DELETE FROM meals WHERE user_id = :u AND entry_id = :id", {"u": user_id, "id": entry_id})

    async def clear(self, user_id: str) -> int:
        rows = await self.db.query("WITH d AS (DELETE FROM meals WHERE user_id = :u RETURNING 1) SELECT count(*) AS n FROM d", {"u": user_id})
        return int(rows[0]["n"]) if rows else 0


class PgHistory:
    PURGE_BATCH = 200

    def __init__(self, db, crypto: FieldEncryptor):
        self.db, self.crypto = db, crypto

    async def add(self, user_id: str, e: HistoryEntry) -> None:
        async with self.db.transaction() as tx:
            await tx.query(ENSURE_USER, {"u": user_id})
            await tx.query(
                "INSERT INTO history (entry_id, user_id, created_at, expires_at, needs, site_ids, outcome, filters, health_enc, site_data_version) "
                "VALUES (:id, :u, CAST(:created AS timestamptz), to_timestamp(:exp), CAST(:needs AS jsonb), CAST(:sites AS jsonb), :outcome, "
                "CAST(:filters AS jsonb), :health, :ver)",
                {"id": e.entry_id, "u": user_id, "created": e.created_at, "exp": e.expires_at, "needs": json.dumps(e.needs),
                 "sites": json.dumps(e.site_ids), "outcome": e.outcome, "filters": json.dumps(e.filters),
                 "health": _b64(seal_json(self.crypto, e.health, user_id, f"history.{e.entry_id}.health")), "ver": e.site_data_version})
            # Postgres has no TTL: every write also purges a small batch of expired rows (indexed on expires_at)
            await tx.query("DELETE FROM history WHERE entry_id IN (SELECT entry_id FROM history WHERE expires_at < now() LIMIT :n)",
                           {"n": self.PURGE_BATCH})

    async def list(self, user_id: str, limit: int = 20, cursor: str | None = None) -> tuple[list[HistoryEntry], str | None]:
        sql = (f"SELECT entry_id, {EPOCH_US.format(col='created_at')} AS created_us, CAST(extract(epoch FROM expires_at) AS bigint) AS exp, "
               "CAST(needs AS text) AS needs, CAST(site_ids AS text) AS site_ids, outcome, CAST(filters AS text) AS filters, health_enc, "
               "site_data_version FROM history WHERE user_id = :u AND expires_at > now() ")
        params = {"u": user_id, "n": limit + 1}
        if cursor:
            sql += "AND entry_id < :c "
            params["c"] = cursor
        rows = await self.db.query(sql + "ORDER BY entry_id DESC LIMIT :n", params)
        page = rows[:limit]
        entries = [HistoryEntry(entry_id=r["entry_id"], created_at=_iso(r["created_us"]), expires_at=int(r["exp"]), needs=json.loads(r["needs"]),
                                site_ids=json.loads(r["site_ids"]), outcome=r["outcome"], filters=json.loads(r["filters"]),
                                health=open_json(self.crypto, _unb64(r["health_enc"]), user_id, f"history.{r['entry_id']}.health"),
                                site_data_version=r["site_data_version"]) for r in page]
        return entries, (page[-1]["entry_id"] if len(rows) > limit else None)

    async def delete(self, user_id: str, entry_id: str) -> None:
        await self.db.query("DELETE FROM history WHERE user_id = :u AND entry_id = :id", {"u": user_id, "id": entry_id})

    async def clear(self, user_id: str) -> int:
        rows = await self.db.query("WITH d AS (DELETE FROM history WHERE user_id = :u RETURNING 1) SELECT count(*) AS n FROM d", {"u": user_id})
        return int(rows[0]["n"]) if rows else 0
