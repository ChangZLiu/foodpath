"""Converter Lambda (design 4.1): an object under raw/ -> sites/v<N>.json.gz + manifest; the sites/current pointer
moves only after validation passes. Environment: SITES_BUCKET, SITES_PREFIX (default "sites")."""
from __future__ import annotations

import json
import os
import time
import urllib.parse

import boto3

from .convert import convert, encode

s3 = boto3.client("s3")


def handler(event, _context):
    out_bucket = os.environ["SITES_BUCKET"]
    prefix = os.environ.get("SITES_PREFIX", "sites").rstrip("/")
    results = []
    for rec in event.get("Records", []):
        bucket = rec["s3"]["bucket"]["name"]
        key = urllib.parse.unquote_plus(rec["s3"]["object"]["key"])
        body = s3.get_object(Bucket=bucket, Key=key)["Body"].read().decode("utf-8")
        version = "v" + time.strftime("%Y%m%d%H%M%S", time.gmtime())
        doc, manifest = convert(body, version, source=os.path.basename(key))
        s3.put_object(Bucket=out_bucket, Key=f"{prefix}/{version}.manifest.json", Body=json.dumps(manifest).encode(),
                      ContentType="application/json")
        if manifest["ok"]:
            s3.put_object(Bucket=out_bucket, Key=f"{prefix}/{version}.json.gz", Body=encode(doc), ContentType="application/json",
                          ContentEncoding="gzip")
            s3.put_object(Bucket=out_bucket, Key=f"{prefix}/current", Body=f"{version}.json.gz".encode())
        # counts only: never log row contents
        print(json.dumps({"event": "ingestion", "source_key": key, "version": version, "accepted": manifest["accepted"],
                          "rejected": manifest["rejected"], "ok": manifest["ok"]}))
        results.append({"version": version, "ok": manifest["ok"]})
    return {"results": results}
