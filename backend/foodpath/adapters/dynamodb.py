"""Adapters on one DynamoDB table (design 6.1 plus the profile/history key design): on-demand, PITR on, TTL on
`expires_at`, one GSI for the admin user list.

    PK                          SK               item
    SESSION#<sid>               STATE            state (JSON) or state_z (gzip JSON > 100 KB), version, lock_until, expires_at (+24 h)
    USER#<sub>                  PROFILE          language, consents, prefs, health_enc, location_enc, created_at, version,
                                                 GSI1PK = "USERS", GSI1SK = <created_at>#<sub>
    USER#<sub>                  PLAN#<ulid>      plan (JSON, health values removed), health_enc, title, site_data_version, created_at
    USER#<sub>                  HISTORY#<ulid>   needs, site_ids, outcome, filters, health_enc, site_data_version, created_at, expires_at
    QUOTA#<key>#<window>        COUNT            n, expires_at
    GSI1: GSI1PK / GSI1SK, projecting created_at and language only (never health or location)

boto3 is synchronous; calls run in a thread so the event loop keeps serving other turns. Health and location are
encrypted with the FieldEncryptor (encryption context = user id + field) before they reach the table."""
from __future__ import annotations

import asyncio
import base64
import gzip
import json
import time
from decimal import Decimal

from foodpath.core.models import Conflict, HistoryEntry, MealEntry, Profile, SavedPlan, SessionState, UserSummary, Window, utc_now_iso
from foodpath.ports import FieldEncryptor

from .crypto import open_json, seal_json
from .memory_stores import window_bucket

SESSION_TTL_S = 24 * 3600
COMPRESS_ABOVE = 100_000          # bytes of state JSON; DynamoDB's item limit is 400 KB
USERS_INDEX = "GSI1"


def _table(table_name: str, endpoint_url: str | None = None, region: str | None = None):
    import boto3
    return boto3.resource("dynamodb", endpoint_url=endpoint_url, region_name=region).Table(table_name)


def _cond_failed(e) -> bool:
    return getattr(e, "response", {}).get("Error", {}).get("Code") == "ConditionalCheckFailedException"


async def _run(fn, *a, **kw):
    return await asyncio.to_thread(fn, *a, **kw)


def _encode_cursor(key: dict | None) -> str | None:
    return base64.urlsafe_b64encode(json.dumps(key, default=str).encode()).decode() if key else None


def _decode_cursor(cursor: str | None) -> dict | None:
    return json.loads(base64.urlsafe_b64decode(cursor.encode())) if cursor else None


def _put_blob(item: dict, name: str, blob: bytes | None) -> None:
    if blob is not None:
        item[name] = blob


async def _delete_keys(table, keys: list[dict]) -> None:
    def work():
        with table.batch_writer() as bw:
            for k in keys:
                bw.delete_item(Key=k)
    await _run(work)


async def _query_all_keys(table, **kw) -> list[dict]:
    def work():
        out, kw2 = [], {**kw, "ProjectionExpression": "PK, SK"}
        while True:
            r = table.query(**kw2)
            out += [{"PK": it["PK"], "SK": it["SK"]} for it in r.get("Items", [])]
            if "LastEvaluatedKey" not in r:
                return out
            kw2["ExclusiveStartKey"] = r["LastEvaluatedKey"]
    return await _run(work)


class DynamoSessions:
    def __init__(self, table, clock=time.time):
        self.t, self.clock = table, clock

    @classmethod
    def from_env(cls, env):
        return cls(_table(env["TABLE_NAME"], env.get("DYNAMODB_ENDPOINT"), env.get("AWS_REGION")))

    async def load(self, session_id: str) -> SessionState | None:
        r = await _run(self.t.get_item, Key={"PK": f"SESSION#{session_id}", "SK": "STATE"}, ConsistentRead=True)
        item = r.get("Item")
        if not item or int(item.get("expires_at", 0)) < self.clock():
            return None
        if "state_z" in item:
            body = gzip.decompress(bytes(item["state_z"].value if hasattr(item["state_z"], "value") else item["state_z"]))
        elif "state" in item:
            body = item["state"]
        else:
            return None          # only a turn lock so far
        state = SessionState.from_dict(json.loads(body))
        state.version = int(item["version"])
        return state

    async def save(self, state: SessionState, expected_version: int) -> None:
        from botocore.exceptions import ClientError
        new_version = expected_version + 1
        body = json.dumps({**state.to_dict(), "version": new_version}, separators=(",", ":"))
        if len(body) > COMPRESS_ABOVE:
            update, vals = "SET state_z = :s, version = :n, expires_at = :e REMOVE #st", {":s": gzip.compress(body.encode())}
        else:
            update, vals = "SET #st = :s, version = :n, expires_at = :e REMOVE state_z", {":s": body}
        cond = "attribute_not_exists(version)" if expected_version == 0 else "version = :v"
        vals.update({":n": new_version, ":e": int(self.clock()) + SESSION_TTL_S})
        if expected_version:
            vals[":v"] = expected_version
        try:
            await _run(self.t.update_item, Key={"PK": f"SESSION#{state.session_id}", "SK": "STATE"}, UpdateExpression=update,
                       ConditionExpression=cond, ExpressionAttributeNames={"#st": "state"}, ExpressionAttributeValues=vals)
        except ClientError as e:
            if _cond_failed(e):
                raise Conflict(state.session_id) from e
            raise
        state.version = new_version

    async def acquire_turn(self, session_id: str, ttl_s: int) -> bool:
        from botocore.exceptions import ClientError
        now = int(self.clock())
        try:
            await _run(self.t.update_item, Key={"PK": f"SESSION#{session_id}", "SK": "STATE"},
                       UpdateExpression="SET lock_until = :l, expires_at = if_not_exists(expires_at, :e)",
                       ConditionExpression="attribute_not_exists(lock_until) OR lock_until < :now",
                       ExpressionAttributeValues={":l": now + ttl_s, ":now": now, ":e": now + SESSION_TTL_S})
            return True
        except ClientError as e:
            if _cond_failed(e):
                return False
            raise

    async def release_turn(self, session_id: str) -> None:
        await _run(self.t.update_item, Key={"PK": f"SESSION#{session_id}", "SK": "STATE"}, UpdateExpression="REMOVE lock_until")


class DynamoUsers:
    def __init__(self, table, crypto: FieldEncryptor):
        self.t, self.crypto = table, crypto

    @classmethod
    def from_env(cls, env, crypto):
        return cls(_table(env["TABLE_NAME"], env.get("DYNAMODB_ENDPOINT"), env.get("AWS_REGION")), crypto)

    async def get_profile(self, user_id: str) -> Profile | None:
        r = await _run(self.t.get_item, Key={"PK": f"USER#{user_id}", "SK": "PROFILE"}, ConsistentRead=True)
        item = r.get("Item")
        if not item:
            return None
        return Profile(user_id=user_id, language=item.get("language", "en"), consents=json.loads(item.get("consents", "{}")),
                       prefs=json.loads(item.get("prefs", "{}")),
                       health=open_json(self.crypto, item.get("health_enc"), user_id, "profile.health"),
                       location=open_json(self.crypto, item.get("location_enc"), user_id, "profile.location"),
                       version=int(item["version"]), created_at=item.get("created_at", ""))

    async def put_profile(self, profile: Profile, expected_version: int | None) -> None:
        from botocore.exceptions import ClientError
        created = profile.created_at or utc_now_iso()
        if expected_version is not None and not profile.created_at:
            cur = await self.get_profile(profile.user_id)
            created = cur.created_at if cur and cur.created_at else created
        item = {"PK": f"USER#{profile.user_id}", "SK": "PROFILE", "language": profile.language,
                "consents": json.dumps(profile.consents), "prefs": json.dumps(profile.prefs), "version": (expected_version or 0) + 1,
                "created_at": created, "GSI1PK": "USERS", "GSI1SK": f"{created}#{profile.user_id}"}
        _put_blob(item, "health_enc", seal_json(self.crypto, profile.health, profile.user_id, "profile.health"))
        _put_blob(item, "location_enc", seal_json(self.crypto, profile.location, profile.user_id, "profile.location"))
        kw = ({"ConditionExpression": "attribute_not_exists(PK)"} if expected_version is None else
              {"ConditionExpression": "version = :v", "ExpressionAttributeValues": {":v": expected_version}})
        try:
            await _run(self.t.put_item, Item=item, **kw)
        except ClientError as e:
            if _cond_failed(e):
                raise Conflict(profile.user_id) from e
            raise
        profile.version, profile.created_at = item["version"], created

    async def delete_user_data(self, user_id: str) -> None:
        keys = await _query_all_keys(self.t, KeyConditionExpression="PK = :pk", ExpressionAttributeValues={":pk": f"USER#{user_id}"})
        await _delete_keys(self.t, keys)

    async def list_users(self, limit: int = 50, cursor: str | None = None) -> tuple[list[UserSummary], str | None]:
        kw = {"IndexName": USERS_INDEX, "KeyConditionExpression": "GSI1PK = :u", "ExpressionAttributeValues": {":u": "USERS"},
              "ScanIndexForward": False, "Limit": limit}
        if cursor:
            kw["ExclusiveStartKey"] = _decode_cursor(cursor)
        r = await _run(self.t.query, **kw)
        users = [UserSummary(it["PK"][len("USER#"):], it.get("created_at", ""), it.get("language", "en")) for it in r.get("Items", [])]
        return users, _encode_cursor(r.get("LastEvaluatedKey"))


class DynamoPlans:
    def __init__(self, table, crypto: FieldEncryptor):
        self.t, self.crypto = table, crypto

    @classmethod
    def from_env(cls, env, crypto):
        return cls(_table(env["TABLE_NAME"], env.get("DYNAMODB_ENDPOINT"), env.get("AWS_REGION")), crypto)

    async def list(self, user_id: str, limit: int = 20) -> list[SavedPlan]:
        r = await _run(self.t.query, KeyConditionExpression="PK = :pk AND begins_with(SK, :p)",
                       ExpressionAttributeValues={":pk": f"USER#{user_id}", ":p": "PLAN#"}, ScanIndexForward=False, Limit=limit)
        out = []
        for it in r.get("Items", []):
            pid = it["SK"][len("PLAN#"):]
            out.append(SavedPlan(plan_id=pid, created_at=it.get("created_at", ""), plan=json.loads(it["plan"]),
                                 health=open_json(self.crypto, it.get("health_enc"), user_id, f"plan.{pid}.health"),
                                 site_data_version=it.get("site_data_version", ""), title=it.get("title", ""),
                                 target_date=it.get("target_date", ""), made_local=it.get("made_local", ""),
                                 source=it.get("source", "saved"), session_id=it.get("session_id", "")))
        return out

    async def put(self, user_id: str, plan: SavedPlan) -> None:
        item = {"PK": f"USER#{user_id}", "SK": f"PLAN#{plan.plan_id}", "plan": json.dumps(plan.plan), "created_at": plan.created_at,
                "site_data_version": plan.site_data_version, "title": plan.title, "target_date": plan.target_date,
                "made_local": plan.made_local, "source": plan.source, "session_id": plan.session_id}
        _put_blob(item, "health_enc", seal_json(self.crypto, plan.health, user_id, f"plan.{plan.plan_id}.health"))
        await _run(self.t.put_item, Item=item)

    async def delete(self, user_id: str, plan_id: str) -> None:
        await _run(self.t.delete_item, Key={"PK": f"USER#{user_id}", "SK": f"PLAN#{plan_id}"})


class DynamoMeals:
    """SK MEAL#<entry_id>; the foods are envelope-encrypted (what someone eats is health information)."""
    def __init__(self, table, crypto: FieldEncryptor):
        self.t, self.crypto = table, crypto

    @classmethod
    def from_env(cls, env, crypto):
        return cls(_table(env["TABLE_NAME"], env.get("DYNAMODB_ENDPOINT"), env.get("AWS_REGION")), crypto)

    async def add(self, user_id: str, e: MealEntry) -> None:
        item = {"PK": f"USER#{user_id}", "SK": f"MEAL#{e.entry_id}", "date": e.date, "created_at": e.created_at, "source": e.source}
        _put_blob(item, "items_enc", seal_json(self.crypto, {"items": e.items}, user_id, f"meal.{e.entry_id}.items"))
        await _run(self.t.put_item, Item=item)

    async def list(self, user_id: str, since: str = "", limit: int = 200) -> list[MealEntry]:
        kw = {"KeyConditionExpression": "PK = :pk AND begins_with(SK, :p)", "FilterExpression": "#d >= :since",
              "ExpressionAttributeNames": {"#d": "date"},
              "ExpressionAttributeValues": {":pk": f"USER#{user_id}", ":p": "MEAL#", ":since": since}}
        out = []
        while True:
            r = await _run(self.t.query, **kw)
            for it in r.get("Items", []):
                eid = it["SK"][len("MEAL#"):]
                out.append(MealEntry(entry_id=eid, date=it.get("date", ""), created_at=it.get("created_at", ""), source=it.get("source", "text"),
                                     items=open_json(self.crypto, it.get("items_enc"), user_id, f"meal.{eid}.items").get("items", [])))
            if "LastEvaluatedKey" not in r or len(out) >= 2000:
                break
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]
        return sorted(out, key=lambda e: (e.date, e.entry_id), reverse=True)[:limit]

    async def delete(self, user_id: str, entry_id: str) -> None:
        await _run(self.t.delete_item, Key={"PK": f"USER#{user_id}", "SK": f"MEAL#{entry_id}"})

    async def clear(self, user_id: str) -> int:
        keys = await _query_all_keys(self.t, KeyConditionExpression="PK = :pk AND begins_with(SK, :p)",
                                     ExpressionAttributeValues={":pk": f"USER#{user_id}", ":p": "MEAL#"})
        await _delete_keys(self.t, keys)
        return len(keys)


class DynamoHistory:
    def __init__(self, table, crypto: FieldEncryptor, clock=time.time):
        self.t, self.crypto, self.clock = table, crypto, clock

    @classmethod
    def from_env(cls, env, crypto):
        return cls(_table(env["TABLE_NAME"], env.get("DYNAMODB_ENDPOINT"), env.get("AWS_REGION")), crypto)

    async def add(self, user_id: str, e: HistoryEntry) -> None:
        item = {"PK": f"USER#{user_id}", "SK": f"HISTORY#{e.entry_id}", "created_at": e.created_at, "expires_at": e.expires_at,
                "needs": e.needs, "site_ids": e.site_ids, "outcome": e.outcome, "filters": json.dumps(e.filters),
                "site_data_version": e.site_data_version}
        _put_blob(item, "health_enc", seal_json(self.crypto, e.health, user_id, f"history.{e.entry_id}.health"))
        await _run(self.t.put_item, Item=item)

    async def list(self, user_id: str, limit: int = 20, cursor: str | None = None) -> tuple[list[HistoryEntry], str | None]:
        # TTL deletion runs within days, not instantly: expired items are filtered here
        kw = {"KeyConditionExpression": "PK = :pk AND begins_with(SK, :p)", "FilterExpression": "expires_at > :now",
              "ExpressionAttributeValues": {":pk": f"USER#{user_id}", ":p": "HISTORY#", ":now": int(self.clock())},
              "ScanIndexForward": False, "Limit": limit}
        if cursor:
            kw["ExclusiveStartKey"] = {"PK": f"USER#{user_id}", "SK": f"HISTORY#{cursor}"}
        out = []
        while len(out) < limit:
            r = await _run(self.t.query, **kw)
            for it in r.get("Items", []):
                eid = it["SK"][len("HISTORY#"):]
                out.append(HistoryEntry(entry_id=eid, created_at=it.get("created_at", ""), expires_at=int(it["expires_at"]),
                                        needs=list(it.get("needs", [])), site_ids=list(it.get("site_ids", [])), outcome=it.get("outcome", ""),
                                        filters=json.loads(it.get("filters", "{}")),
                                        health=open_json(self.crypto, it.get("health_enc"), user_id, f"history.{eid}.health"),
                                        site_data_version=it.get("site_data_version", "")))
            if "LastEvaluatedKey" not in r:
                return out[:limit], None
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]
        page = out[:limit]
        return page, page[-1].entry_id

    async def delete(self, user_id: str, entry_id: str) -> None:
        await _run(self.t.delete_item, Key={"PK": f"USER#{user_id}", "SK": f"HISTORY#{entry_id}"})

    async def clear(self, user_id: str) -> int:
        keys = await _query_all_keys(self.t, KeyConditionExpression="PK = :pk AND begins_with(SK, :p)",
                                     ExpressionAttributeValues={":pk": f"USER#{user_id}", ":p": "HISTORY#"})
        await _delete_keys(self.t, keys)
        return len(keys)


class DynamoQuota:
    def __init__(self, table, clock=time.time):
        self.t, self.clock = table, clock

    @classmethod
    def from_env(cls, env):
        return cls(_table(env["TABLE_NAME"], env.get("DYNAMODB_ENDPOINT"), env.get("AWS_REGION")))

    def _key(self, key: str, window: Window) -> tuple[dict, int]:
        now = self.clock()
        return {"PK": f"QUOTA#{key}#{window_bucket(window, now)}", "SK": "COUNT"}, int(now) + 2 * window.value

    async def try_consume(self, key: str, limit: int, window: Window) -> bool:
        from botocore.exceptions import ClientError
        k, exp = self._key(key, window)
        try:
            await _run(self.t.update_item, Key=k, UpdateExpression="ADD n :one SET expires_at = :e",
                       ConditionExpression="attribute_not_exists(n) OR n < :cap",
                       ExpressionAttributeValues={":one": 1, ":cap": limit, ":e": exp})
            return True
        except ClientError as e:
            if _cond_failed(e):
                return False
            raise

    async def add(self, key: str, amount: int, window: Window) -> int:
        k, exp = self._key(key, window)
        r = await _run(self.t.update_item, Key=k, UpdateExpression="ADD n :a SET expires_at = :e",
                       ExpressionAttributeValues={":a": Decimal(amount), ":e": exp}, ReturnValues="ALL_NEW")
        return int(r["Attributes"]["n"])


def create_table(dynamodb_resource, name: str):
    """Table definition used by tests and local development (CDK defines the deployed one)."""
    t = dynamodb_resource.create_table(
        TableName=name, BillingMode="PAY_PER_REQUEST",
        KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
        AttributeDefinitions=[{"AttributeName": a, "AttributeType": "S"} for a in ("PK", "SK", "GSI1PK", "GSI1SK")],
        GlobalSecondaryIndexes=[{"IndexName": USERS_INDEX, "KeySchema": [{"AttributeName": "GSI1PK", "KeyType": "HASH"},
                                                                        {"AttributeName": "GSI1SK", "KeyType": "RANGE"}],
                                 "Projection": {"ProjectionType": "INCLUDE", "NonKeyAttributes": ["created_at", "language"]}}])
    t.wait_until_exists()
    return t
