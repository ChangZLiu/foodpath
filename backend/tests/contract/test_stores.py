"""One contract per port, run against every adapter (design section 10): optimistic-concurrency conflicts, the turn
lock, quota atomicity under concurrency, health/location encrypted at rest, history paging and expiry, the admin user
list, cascade delete.

Adapters: memory, DynamoDB (moto) and, when FOODPATH_TEST_PG_DSN names a THROWAWAY Postgres database (its tables are
dropped), the Postgres repositories through PsycopgExecutor, e.g.
    docker run -d -p 5433:5432 -e POSTGRES_PASSWORD=pw postgres:16
    FOODPATH_TEST_PG_DSN=postgresql://postgres:pw@localhost:5433/postgres pytest tests/contract"""
from __future__ import annotations

import asyncio
import os
import time

import boto3
import pytest
from moto import mock_aws

from foodpath.adapters import dynamodb as D
from foodpath.adapters.crypto import KmsEncryptor, LocalEncryptor
from foodpath.adapters.memory_stores import MemoryHistory, MemoryPlans, MemoryQuota, MemorySessions, MemoryUsers
from foodpath.core.models import Conflict, HistoryEntry, Profile, SavedPlan, SessionState, Window, new_ulid

PG_DSN = os.environ.get("FOODPATH_TEST_PG_DSN")


def entry(eid: str, expires_in: int = 3600, health=None) -> HistoryEntry:
    return HistoryEntry(entry_id=eid, created_at="2026-11-01T10:00:00+00:00", expires_at=int(time.time()) + expires_in,
                        needs=["Food Assistance"], site_ids=["demo-001"], outcome="plan", filters={"need-1": {"counties": ["MAPLE"]}},
                        health=health or {}, site_data_version="v1")


@pytest.fixture(params=["memory", "dynamodb"])
def stores(request, monkeypatch):
    if request.param == "memory":
        plans, history = MemoryPlans(), MemoryHistory()
        yield {"sessions": MemorySessions(), "users": MemoryUsers(plans, history), "plans": plans, "history": history,
               "quota": MemoryQuota(), "raw": None}
        return
    for k, v in {"AWS_ACCESS_KEY_ID": "test", "AWS_SECRET_ACCESS_KEY": "test", "AWS_DEFAULT_REGION": "us-west-2"}.items():
        monkeypatch.setenv(k, v)
    with mock_aws():
        table = D.create_table(boto3.resource("dynamodb", region_name="us-west-2"), "foodpath-test")
        kms = boto3.client("kms", region_name="us-west-2")
        crypto = KmsEncryptor(kms.create_key()["KeyMetadata"]["KeyId"], client=kms)
        yield {"sessions": D.DynamoSessions(table), "users": D.DynamoUsers(table, crypto), "plans": D.DynamoPlans(table, crypto),
               "history": D.DynamoHistory(table, crypto), "quota": D.DynamoQuota(table), "raw": table}


@pytest.fixture(params=["memory", "dynamodb", "postgres"])
async def accounts(request, monkeypatch):
    """Profile / plans / history repositories (the USER_STORE choices)."""
    if request.param == "postgres":
        if not PG_DSN:
            pytest.skip("FOODPATH_TEST_PG_DSN not set")
        from foodpath.adapters import postgres as pg
        from foodpath.adapters.pg_migrate import migrate
        db = pg.PsycopgExecutor(PG_DSN)
        await db.query("DROP TABLE IF EXISTS history, plans, profiles, users, schema_migrations CASCADE")
        assert await migrate(db) == ["0001_init"] and await migrate(db) == []          # idempotent
        crypto = LocalEncryptor()
        yield {"users": pg.PgUsers(db, crypto), "plans": pg.PgPlans(db, crypto), "history": pg.PgHistory(db, crypto), "raw": None}
        return
    if request.param == "memory":
        plans, history = MemoryPlans(), MemoryHistory()
        yield {"users": MemoryUsers(plans, history), "plans": plans, "history": history, "raw": None}
        return
    for k, v in {"AWS_ACCESS_KEY_ID": "test", "AWS_SECRET_ACCESS_KEY": "test", "AWS_DEFAULT_REGION": "us-west-2"}.items():
        monkeypatch.setenv(k, v)
    with mock_aws():
        table = D.create_table(boto3.resource("dynamodb", region_name="us-west-2"), "foodpath-test2")
        kms = boto3.client("kms", region_name="us-west-2")
        crypto = KmsEncryptor(kms.create_key()["KeyMetadata"]["KeyId"], client=kms)
        yield {"users": D.DynamoUsers(table, crypto), "plans": D.DynamoPlans(table, crypto), "history": D.DynamoHistory(table, crypto),
               "raw": table}


async def test_session_roundtrip_and_conflict(stores):
    s = stores["sessions"]
    assert await s.load("a" * 32) is None
    st = SessionState.new("a" * 32)
    st.messages.append({"role": "person", "content": "hi"})
    await s.save(st, expected_version=0)
    assert st.version == 1
    loaded = await s.load("a" * 32)
    assert loaded.messages == st.messages and loaded.version == 1
    with pytest.raises(Conflict):
        await s.save(loaded, expected_version=0)            # a stale writer loses
    await s.save(loaded, expected_version=1)
    assert (await s.load("a" * 32)).version == 2


async def test_one_turn_in_flight(stores):
    s = stores["sessions"]
    assert await s.acquire_turn("b" * 32, 60)
    assert not await s.acquire_turn("b" * 32, 60)
    await s.release_turn("b" * 32)
    assert await s.acquire_turn("b" * 32, 60)
    st = SessionState.new("b" * 32)                          # saving works on a session that only holds a lock
    await s.save(st, expected_version=0)
    assert (await s.load("b" * 32)).version == 1


async def test_quota_is_atomic_under_concurrency(stores):
    q = stores["quota"]
    if stores["raw"] is None:
        got = await asyncio.gather(*(q.try_consume("day", 10, Window.DAY) for _ in range(25)))
    else:
        # moto evaluates conditions without a lock (concurrent threads occasionally let an 11th through); DynamoDB
        # itself applies conditional updates atomically, so against the emulator only the cap logic is checked
        got = [await q.try_consume("day", 10, Window.DAY) for _ in range(25)]
    assert sum(got) == 10
    assert await q.add("spend", 5, Window.DAY) == 5
    assert await q.add("spend", 0, Window.DAY) == 5


async def test_profile_versioning(accounts):
    u = accounts["users"]
    p = Profile(user_id="u1", language="es", health={"conditions": ["pregnant"]})
    await u.put_profile(p, None)
    with pytest.raises(Conflict):
        await u.put_profile(Profile(user_id="u1"), None)     # create twice
    got = await u.get_profile("u1")
    assert got.health == {"conditions": ["pregnant"]} and got.version == 1
    with pytest.raises(Conflict):
        await u.put_profile(got, 0)
    await u.put_profile(got, 1)


async def test_plans_newest_first_health_encrypted_and_cascade_delete(accounts):
    stores = accounts
    u, pl = stores["users"], stores["plans"]
    await u.put_profile(Profile(user_id="u2", health={"x": ["disability"]}), None)
    for pid in ("01A", "01B", "01C"):
        await pl.put("u2", SavedPlan(plan_id=pid, created_at="2026-10-30", plan={"items": []}, health={"need-1": ["pregnant"]}))
    await pl.put("other", SavedPlan(plan_id="01Z", created_at="2026-10-30", plan={"items": []}))
    got = await pl.list("u2")
    assert [p.plan_id for p in got] == ["01C", "01B", "01A"] and got[0].health == {"need-1": ["pregnant"]}
    if stores["raw"] is not None:
        item = stores["raw"].get_item(Key={"PK": "USER#u2", "SK": "PLAN#01A"})["Item"]
        assert b"pregnant" not in bytes(item["health_enc"].value) and "pregnant" not in str(item.get("plan"))
    await pl.delete("u2", "01B")
    assert [p.plan_id for p in await pl.list("u2")] == ["01C", "01A"]
    await u.delete_user_data("u2")
    assert await u.get_profile("u2") is None and await pl.list("u2") == []
    assert [p.plan_id for p in await pl.list("other")] == ["01Z"]


def test_encryption_context_binds_user_and_field():
    c = LocalEncryptor()
    blob = c.encrypt(b"pregnant", {"user_id": "u1", "field": "f"})
    assert c.decrypt(blob, {"user_id": "u1", "field": "f"}) == b"pregnant"
    with pytest.raises(Exception):
        c.decrypt(blob, {"user_id": "u2", "field": "f"})


async def test_location_is_encrypted_and_created_at_is_kept(accounts):
    u = accounts["users"]
    p = Profile(user_id="u3", consents={"location": "t"}, location={"county": "MAPLE", "zipcode": "99001"})
    await u.put_profile(p, None)
    first = (await u.get_profile("u3")).created_at
    assert first and p.created_at == first
    got = await u.get_profile("u3")
    assert got.location == {"county": "MAPLE", "zipcode": "99001"}
    got.location = {}
    await u.put_profile(got, got.version)
    again = await u.get_profile("u3")
    assert again.location == {} and again.created_at == first
    if accounts["raw"] is not None:
        item = accounts["raw"].get_item(Key={"PK": "USER#u3", "SK": "PROFILE"})["Item"]
        assert "location_enc" not in item                       # an emptied field is removed, not stored encrypted-empty


async def test_history_pages_newest_first_hides_expired_and_clears(accounts):
    h, u = accounts["history"], accounts["users"]
    ids = [new_ulid(time.time() - 100 + i) for i in range(5)]
    for i, eid in enumerate(ids):
        await h.add("u4", entry(eid, health={"need-1": ["pregnant"]} if i == 0 else None))
    await h.add("u4", entry(new_ulid(time.time() - 200), expires_in=-10))          # already expired
    await h.add("u5", entry(new_ulid()))
    page1, cur = await h.list("u4", limit=3)
    assert [e.entry_id for e in page1] == ids[::-1][:3] and cur
    page2, cur2 = await h.list("u4", limit=3, cursor=cur)
    assert [e.entry_id for e in page2] == ids[::-1][3:] and cur2 is None
    assert page2[-1].health == {"need-1": ["pregnant"]} and page2[-1].filters == {"need-1": {"counties": ["MAPLE"]}}
    if accounts["raw"] is not None:
        item = accounts["raw"].get_item(Key={"PK": "USER#u4", "SK": f"HISTORY#{ids[0]}"})["Item"]
        assert b"pregnant" not in bytes(item["health_enc"].value) and item["expires_at"] > time.time()
    await h.delete("u4", ids[-1])
    assert len((await h.list("u4"))[0]) == 4
    assert await h.clear("u4") >= 4 and (await h.list("u4"))[0] == []
    assert len((await h.list("u5"))[0]) == 1
    await u.put_profile(Profile(user_id="u5"), None)
    await u.delete_user_data("u5")                                                     # account deletion removes history too
    assert (await h.list("u5"))[0] == []


async def test_admin_user_list_is_newest_first_and_pages(accounts):
    u = accounts["users"]
    for i in range(5):
        await u.put_profile(Profile(user_id=f"list-{i}", language="es" if i == 4 else "en", health={"x": 1}), None)
        await asyncio.sleep(1.01 if accounts["raw"] is not None or i == 0 else 0.01)  # distinct created_at (second resolution)
    first, cur = await u.list_users(limit=3)
    rest, cur2 = await u.list_users(limit=3, cursor=cur)
    got = [x.user_id for x in first + rest if x.user_id.startswith("list-")]
    assert got == [f"list-{i}" for i in range(4, -1, -1)] and cur2 is None
    assert first[0].language == "es"


async def test_large_session_state_is_compressed(stores):
    s = stores["sessions"]
    st = SessionState.new("c" * 32)
    st.messages = [{"role": "person", "content": "x" * 1500} for _ in range(120)]     # ~185 KB of JSON
    await s.save(st, expected_version=0)
    assert (await s.load("c" * 32)).messages == st.messages
    if stores["raw"] is not None:
        item = stores["raw"].get_item(Key={"PK": "SESSION#" + "c" * 32, "SK": "STATE"})["Item"]
        assert "state_z" in item and "state" not in item and len(bytes(item["state_z"].value)) < 20_000
    st.messages = st.messages[:1]
    await s.save(st, expected_version=1)                                               # shrinks back to plain JSON
    assert (await s.load("c" * 32)).messages == st.messages
