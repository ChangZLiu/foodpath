"""Pantries, staff assignments and dated inventory lists.

DynamoDB layout (one table, INVENTORY_TABLE):

    PK              SK                 record
    PANTRIES        PANTRY#<id>        Pantry (the admin's list of every pantry)
    PANTRY#<id>     STAFF#<user_id>    StaffMember
    PANTRY#<id>     LIST#<YYYY-MM-DD>  InventoryList (one per day; saving the same day again replaces it)
    PANTRY#<id>     INVITE#<invite_id> Invite (the pantry's open invite links)
    USER#<user_id>  PANTRY#<id>        assignment, so a sign-in finds its pantries in one query
    INVITE#<sha256> INVITE             Invite, looked up by the hash of the link's token; deleted when accepted

The memory store has the same behaviour and backs the tests and local runs."""
from __future__ import annotations

import asyncio
import json
from typing import Protocol

from .models import InventoryList, Invite, Pantry, StaffMember


class CmsStore(Protocol):
    async def list_pantries(self) -> list[Pantry]: ...
    async def get_pantry(self, pantry_id: str) -> Pantry | None: ...
    async def put_pantry(self, p: Pantry) -> None: ...
    async def delete_pantry(self, pantry_id: str) -> None: ...
    async def add_staff(self, pantry_id: str, m: StaffMember) -> None: ...
    async def remove_staff(self, pantry_id: str, user_id: str) -> None: ...
    async def list_staff(self, pantry_id: str) -> list[StaffMember]: ...
    async def get_staff(self, pantry_id: str, user_id: str) -> StaffMember | None: ...
    async def put_invite(self, inv: Invite) -> None: ...
    async def find_invite(self, token_hash: str) -> Invite | None: ...
    async def claim_invite(self, token_hash: str) -> Invite | None: ...   # removes it; None if already used or revoked
    async def list_invites(self, pantry_id: str) -> list[Invite]: ...
    async def delete_invite(self, pantry_id: str, invite_id: str) -> None: ...
    async def pantries_of(self, user_id: str) -> list[str]: ...
    async def put_list(self, lst: InventoryList) -> None: ...
    async def get_list(self, pantry_id: str, date: str) -> InventoryList | None: ...
    async def recent_lists(self, pantry_id: str, limit: int = 14) -> list[InventoryList]: ...


class MemoryCmsStore:
    def __init__(self):
        self.pantries: dict[str, Pantry] = {}
        self.staff: dict[str, dict[str, StaffMember]] = {}
        self.lists: dict[tuple[str, str], InventoryList] = {}
        self.invites: dict[str, Invite] = {}          # token hash -> invite

    async def list_pantries(self):
        return sorted(self.pantries.values(), key=lambda p: p.name.lower())

    async def get_pantry(self, pantry_id):
        return self.pantries.get(pantry_id)

    async def put_pantry(self, p):
        self.pantries[p.pantry_id] = p.model_copy(deep=True)

    async def delete_pantry(self, pantry_id):
        self.pantries.pop(pantry_id, None)
        self.staff.pop(pantry_id, None)
        for k in [k for k in self.lists if k[0] == pantry_id]:
            del self.lists[k]
        for h in [h for h, i in self.invites.items() if i.pantry_id == pantry_id]:
            del self.invites[h]

    async def add_staff(self, pantry_id, m):
        self.staff.setdefault(pantry_id, {})[m.user_id] = m

    async def remove_staff(self, pantry_id, user_id):
        self.staff.get(pantry_id, {}).pop(user_id, None)

    async def list_staff(self, pantry_id):
        return sorted(self.staff.get(pantry_id, {}).values(), key=lambda m: m.email)

    async def pantries_of(self, user_id):
        return sorted(pid for pid, members in self.staff.items() if user_id in members)

    async def get_staff(self, pantry_id, user_id):
        return self.staff.get(pantry_id, {}).get(user_id)

    async def put_invite(self, inv):
        self.invites[inv.token_hash] = inv.model_copy()

    async def find_invite(self, token_hash):
        return self.invites.get(token_hash)

    async def claim_invite(self, token_hash):
        return self.invites.pop(token_hash, None)

    async def list_invites(self, pantry_id):
        return sorted((i for i in self.invites.values() if i.pantry_id == pantry_id), key=lambda i: i.created_at)

    async def delete_invite(self, pantry_id, invite_id):
        for h in [h for h, i in self.invites.items() if i.pantry_id == pantry_id and i.invite_id == invite_id]:
            del self.invites[h]

    async def put_list(self, lst):
        self.lists[(lst.pantry_id, lst.date)] = lst.model_copy(deep=True)

    async def get_list(self, pantry_id, date):
        lst = self.lists.get((pantry_id, date))
        return lst.model_copy(deep=True) if lst else None

    async def recent_lists(self, pantry_id, limit=14):
        found = sorted((v for (pid, _), v in self.lists.items() if pid == pantry_id), key=lambda v: v.date, reverse=True)
        return [v.model_copy(deep=True) for v in found[:limit]]


class DynamoCmsStore:
    """boto3 is synchronous: every call runs in a worker thread so the event loop keeps serving other requests."""

    def __init__(self, table_name: str, region: str | None = None, resource=None):
        import boto3
        self.table = (resource or boto3.resource("dynamodb", region_name=region)).Table(table_name)

    @classmethod
    def from_env(cls, env) -> "DynamoCmsStore":
        return cls(env["INVENTORY_TABLE"], env.get("AWS_REGION"))

    # the record body is stored as one JSON string: lists of nested maps would otherwise need Decimal conversion
    @staticmethod
    def _item(pk: str, sk: str, model) -> dict:
        return {"PK": pk, "SK": sk, "body": model.model_dump_json()}

    def _query(self, pk: str, prefix: str, forward: bool = True, limit: int | None = None) -> list[dict]:
        from boto3.dynamodb.conditions import Key
        cond = Key("PK").eq(pk) & Key("SK").begins_with(prefix) if prefix else Key("PK").eq(pk)
        kw = {"KeyConditionExpression": cond, "ScanIndexForward": forward}
        out, start = [], None
        while True:
            if limit:
                kw["Limit"] = limit - len(out)
            if start:
                kw["ExclusiveStartKey"] = start
            r = self.table.query(**kw)
            out += r["Items"]
            start = r.get("LastEvaluatedKey")
            if not start or (limit and len(out) >= limit):
                return out

    def _get(self, pk: str, sk: str) -> dict | None:
        return self.table.get_item(Key={"PK": pk, "SK": sk}).get("Item")

    async def list_pantries(self):
        rows = await asyncio.to_thread(self._query, "PANTRIES", "PANTRY#")
        return sorted((Pantry.model_validate_json(r["body"]) for r in rows), key=lambda p: p.name.lower())

    async def get_pantry(self, pantry_id):
        r = await asyncio.to_thread(self._get, "PANTRIES", f"PANTRY#{pantry_id}")
        return Pantry.model_validate_json(r["body"]) if r else None

    async def put_pantry(self, p):
        await asyncio.to_thread(self.table.put_item, Item=self._item("PANTRIES", f"PANTRY#{p.pantry_id}", p))

    async def delete_pantry(self, pantry_id):
        def run():
            rows = self._query(f"PANTRY#{pantry_id}", "")
            with self.table.batch_writer() as b:
                for r in rows:
                    b.delete_item(Key={"PK": r["PK"], "SK": r["SK"]})
                    if r["SK"].startswith("STAFF#"):
                        b.delete_item(Key={"PK": f"USER#{r['SK'][6:]}", "SK": f"PANTRY#{pantry_id}"})
                    if r["SK"].startswith("INVITE#"):
                        b.delete_item(Key={"PK": f"INVITE#{Invite.model_validate_json(r['body']).token_hash}", "SK": "INVITE"})
                b.delete_item(Key={"PK": "PANTRIES", "SK": f"PANTRY#{pantry_id}"})
        await asyncio.to_thread(run)

    async def add_staff(self, pantry_id, m):
        def run():
            with self.table.batch_writer() as b:
                b.put_item(Item=self._item(f"PANTRY#{pantry_id}", f"STAFF#{m.user_id}", m))
                b.put_item(Item={"PK": f"USER#{m.user_id}", "SK": f"PANTRY#{pantry_id}", "body": json.dumps({"pantry_id": pantry_id})})
        await asyncio.to_thread(run)

    async def remove_staff(self, pantry_id, user_id):
        def run():
            self.table.delete_item(Key={"PK": f"PANTRY#{pantry_id}", "SK": f"STAFF#{user_id}"})
            self.table.delete_item(Key={"PK": f"USER#{user_id}", "SK": f"PANTRY#{pantry_id}"})
        await asyncio.to_thread(run)

    async def list_staff(self, pantry_id):
        rows = await asyncio.to_thread(self._query, f"PANTRY#{pantry_id}", "STAFF#")
        return sorted((StaffMember.model_validate_json(r["body"]) for r in rows), key=lambda m: m.email)

    async def pantries_of(self, user_id):
        rows = await asyncio.to_thread(self._query, f"USER#{user_id}", "PANTRY#")
        return sorted(r["SK"][7:] for r in rows)

    async def get_staff(self, pantry_id, user_id):
        r = await asyncio.to_thread(self._get, f"PANTRY#{pantry_id}", f"STAFF#{user_id}")
        return StaffMember.model_validate_json(r["body"]) if r else None

    async def put_invite(self, inv):
        def run():
            with self.table.batch_writer() as b:
                b.put_item(Item=self._item(f"PANTRY#{inv.pantry_id}", f"INVITE#{inv.invite_id}", inv))
                b.put_item(Item=self._item(f"INVITE#{inv.token_hash}", "INVITE", inv))
        await asyncio.to_thread(run)

    async def find_invite(self, token_hash):
        r = await asyncio.to_thread(self._get, f"INVITE#{token_hash}", "INVITE")
        return Invite.model_validate_json(r["body"]) if r else None

    async def claim_invite(self, token_hash):
        def run():
            try:
                # conditional delete: of two people accepting the same link at once, exactly one gets it
                r = self.table.delete_item(Key={"PK": f"INVITE#{token_hash}", "SK": "INVITE"}, ReturnValues="ALL_OLD",
                                           ConditionExpression="attribute_exists(PK)")
            except self.table.meta.client.exceptions.ConditionalCheckFailedException:
                return None
            inv = Invite.model_validate_json(r["Attributes"]["body"])
            self.table.delete_item(Key={"PK": f"PANTRY#{inv.pantry_id}", "SK": f"INVITE#{inv.invite_id}"})
            return inv
        return await asyncio.to_thread(run)

    async def list_invites(self, pantry_id):
        rows = await asyncio.to_thread(self._query, f"PANTRY#{pantry_id}", "INVITE#")
        return sorted((Invite.model_validate_json(r["body"]) for r in rows), key=lambda i: i.created_at)

    async def delete_invite(self, pantry_id, invite_id):
        def run():
            r = self._get(f"PANTRY#{pantry_id}", f"INVITE#{invite_id}")
            if r:
                self.table.delete_item(Key={"PK": f"INVITE#{Invite.model_validate_json(r['body']).token_hash}", "SK": "INVITE"})
                self.table.delete_item(Key={"PK": f"PANTRY#{pantry_id}", "SK": f"INVITE#{invite_id}"})
        await asyncio.to_thread(run)

    async def put_list(self, lst):
        await asyncio.to_thread(self.table.put_item, Item=self._item(f"PANTRY#{lst.pantry_id}", f"LIST#{lst.date}", lst))

    async def get_list(self, pantry_id, date):
        r = await asyncio.to_thread(self._get, f"PANTRY#{pantry_id}", f"LIST#{date}")
        return InventoryList.model_validate_json(r["body"]) if r else None

    async def recent_lists(self, pantry_id, limit=14):
        rows = await asyncio.to_thread(self._query, f"PANTRY#{pantry_id}", "LIST#", False, limit)
        return [InventoryList.model_validate_json(r["body"]) for r in rows]
