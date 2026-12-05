"""The snapshot FoodPath reads. Rewritten after every publish:

    s3://<EXPORT_BUCKET>/inventory/current.json

    {"version": "inv-20261114T153000Z", "generated_at": "...", "categories_version": "pantry-map-2026-11-08",
     "pantries": [{"pantry_id": "...", "site_id": "<FoodPath site id or ''>", "name": "...", "date": "YYYY-MM-DD",
                   "updated_at": "...", "note": "...", "categories": ["canned_beans", ...],
                   "items": [{"name": "...", "category": "...", "quantity": "...", "notes": "..."}]}]}

Each pantry appears with its most recent published list, however old: the reader decides what is too stale to use
(load_current(max_age_days=...)). Staff ids are not exported."""
from __future__ import annotations

import asyncio
import datetime as dt
import json

from . import categories as C
from .store import CmsStore

KEY = "inventory/current.json"


async def snapshot(store: CmsStore, now: dt.datetime | None = None) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc)
    pantries = []
    for p in await store.list_pantries():
        latest = (await store.recent_lists(p.pantry_id, limit=1) or [None])[0]
        if latest is None:
            continue
        pantries.append({"pantry_id": p.pantry_id, "site_id": p.site_id, "name": p.name, "date": latest.date,
                         "updated_at": latest.updated_at, "note": latest.note,
                         "categories": sorted({i.category for i in latest.items if i.category != "other"}),
                         "items": [{"name": i.name, "category": i.category, "quantity": i.quantity, "notes": i.notes}
                                   for i in latest.items]})
    return {"version": "inv-" + now.strftime("%Y%m%dT%H%M%SZ"), "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "categories_version": C.version(), "pantries": pantries}


class S3Export:
    def __init__(self, bucket: str, region: str | None = None, client=None):
        import boto3
        self.bucket = bucket
        self.s3 = client or boto3.client("s3", region_name=region)

    @classmethod
    def from_env(cls, env) -> "S3Export":
        return cls(env["EXPORT_BUCKET"], env.get("AWS_REGION"))

    async def publish(self, store: CmsStore) -> dict:
        doc = await snapshot(store)
        body = json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode()
        await asyncio.to_thread(self.s3.put_object, Bucket=self.bucket, Key=KEY, Body=body,
                                ContentType="application/json", CacheControl="no-cache")
        return doc


class MemoryExport:
    def __init__(self):
        self.latest: dict | None = None

    async def publish(self, store: CmsStore) -> dict:
        self.latest = await snapshot(store)
        return self.latest


def load_current(uri: str, max_age_days: int | None = 2, today: dt.date | None = None) -> dict[str, dict]:
    """For FoodPath: {site_id: pantry entry} from a snapshot at s3://bucket/key or a local path, keeping only pantries
    linked to a site and (when max_age_days is set) published within that many days of `today`."""
    if uri.startswith("s3://"):
        import boto3
        bucket, _, key = uri[5:].partition("/")
        doc = json.loads(boto3.client("s3").get_object(Bucket=bucket, Key=key or KEY)["Body"].read())
    else:
        with open(uri, encoding="utf-8") as f:
            doc = json.load(f)
    today = today or dt.date.today()
    out = {}
    for p in doc.get("pantries", []):
        if not p.get("site_id"):
            continue
        if max_age_days is not None and (today - dt.date.fromisoformat(p["date"])).days > max_age_days:
            continue
        out[p["site_id"]] = p
    return out
