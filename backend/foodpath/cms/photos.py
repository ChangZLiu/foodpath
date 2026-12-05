"""Photo uploads. The browser shrinks each photo (long edge 1568 px, JPEG) and posts it straight to S3 with a presigned
POST, so images never pass through the API Lambda. The POST policy pins the key, the content type and a size cap. The
bucket expires photos after PHOTO_RETENTION_DAYS (infra), since they are only needed for review and extraction.

Keys: photos/<pantry_id>/<photo_id>.<ext>. The photo id is random and the pantry id comes from the route, which the API
has already authorised, so one pantry cannot read another pantry's photos through the extract route."""
from __future__ import annotations

import asyncio
import re

MAX_BYTES = 4 * 1024 * 1024          # stays under Claude's 5 MB per-image limit
TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
PHOTO_ID = re.compile(r"^ph_[0-9a-f]{16}\.(jpg|png|webp)$")


def key_for(pantry_id: str, photo_id: str) -> str:
    return f"photos/{pantry_id}/{photo_id}"


class S3Photos:
    def __init__(self, bucket: str, region: str | None = None, client=None):
        import boto3
        self.bucket = bucket
        self.s3 = client or boto3.client("s3", region_name=region)

    @classmethod
    def from_env(cls, env) -> "S3Photos":
        return cls(env["PHOTO_BUCKET"], env.get("AWS_REGION"))

    def upload_form(self, pantry_id: str, photo_id: str, content_type: str) -> dict:
        key = key_for(pantry_id, photo_id)
        post = self.s3.generate_presigned_post(
            self.bucket, key, Fields={"Content-Type": content_type},
            Conditions=[{"Content-Type": content_type}, ["content-length-range", 1, MAX_BYTES]], ExpiresIn=600)
        return {"url": post["url"], "fields": post["fields"]}

    async def read(self, pantry_id: str, photo_id: str) -> tuple[bytes, str] | None:
        def run():
            try:
                o = self.s3.get_object(Bucket=self.bucket, Key=key_for(pantry_id, photo_id))
            except self.s3.exceptions.NoSuchKey:
                return None
            if o["ContentLength"] > MAX_BYTES:
                return None
            return o["Body"].read(), o.get("ContentType", "image/jpeg")
        return await asyncio.to_thread(run)

    def view_url(self, pantry_id: str, photo_id: str) -> str:
        return self.s3.generate_presigned_url("get_object", Params={"Bucket": self.bucket, "Key": key_for(pantry_id, photo_id)},
                                              ExpiresIn=900)


class MemoryPhotos:
    """Tests and local runs: the 'upload form' points back at the API (/api/cms/dev-upload), which stores in memory."""

    def __init__(self):
        self.blobs: dict[str, tuple[bytes, str]] = {}

    def upload_form(self, pantry_id: str, photo_id: str, content_type: str) -> dict:
        return {"url": "/api/cms/dev-upload", "fields": {"key": key_for(pantry_id, photo_id), "Content-Type": content_type}}

    def put(self, key: str, data: bytes, content_type: str) -> None:
        self.blobs[key] = (data, content_type)

    async def read(self, pantry_id: str, photo_id: str):
        return self.blobs.get(key_for(pantry_id, photo_id))

    def view_url(self, pantry_id: str, photo_id: str) -> str:
        return f"/api/cms/dev-photo/{pantry_id}/{photo_id}"
