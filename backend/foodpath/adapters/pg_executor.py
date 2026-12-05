"""SQL executors for the Postgres adapters (no dependency beyond boto3, so the migration Lambda can run from a plain
zip). Both take the same SQL: named parameters (:name), no other ':' in statements.

* DataApiExecutor — the RDS Data API over HTTPS (deployed): no VPC for the Lambda, no connection pool. A cluster
  that scaled to zero answers DatabaseResumingException while it wakes (~15 s); calls retry for PG_RESUME_WAIT_S (45).
* PsycopgExecutor — a direct connection (DATABASE_URL), for a local or Docker Postgres. psycopg is imported only here."""
from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time

_PARAM = re.compile(r"(?<![:\w]):([A-Za-z_]\w*)")


# ----------------------------------------------------------------------------------------------------------------
class DataApiExecutor:
    def __init__(self, cluster_arn: str, secret_arn: str, database: str, client=None, sleep=asyncio.sleep, resume_wait_s: float = 45):
        if client is None:
            import boto3
            client = boto3.client("rds-data")
        self.client, self.sleep, self.resume_wait_s = client, sleep, resume_wait_s
        self.base = {"resourceArn": cluster_arn, "secretArn": secret_arn, "database": database}

    @classmethod
    def from_env(cls, env) -> "DataApiExecutor":
        return cls(env["PG_CLUSTER_ARN"], env["PG_SECRET_ARN"], env.get("PG_DATABASE", "foodpath"),
                   resume_wait_s=float(env.get("PG_RESUME_WAIT_S", 45)))

    @staticmethod
    def _param(name: str, v) -> dict:
        if v is None:
            value = {"isNull": True}
        elif isinstance(v, bool):
            value = {"booleanValue": v}
        elif isinstance(v, int):
            value = {"longValue": v}
        elif isinstance(v, float):
            value = {"doubleValue": v}
        else:
            value = {"stringValue": str(v)}
        return {"name": name, "value": value}

    async def _call(self, method: str, **kw):
        from botocore.exceptions import ClientError
        deadline = time.monotonic() + self.resume_wait_s
        delay = 1.0
        while True:
            try:
                return await asyncio.to_thread(getattr(self.client, method), **kw)
            except ClientError as e:
                if e.response.get("Error", {}).get("Code") != "DatabaseResumingException" or time.monotonic() > deadline:
                    raise
                await self.sleep(delay)
                delay = min(delay * 2, 8.0)

    async def query(self, sql: str, params: dict | None = None, tx: str | None = None) -> list[dict]:
        kw = {**self.base, "sql": sql, "parameters": [self._param(k, v) for k, v in (params or {}).items()], "formatRecordsAs": "JSON"}
        if tx:
            kw["transactionId"] = tx
        r = await self._call("execute_statement", **kw)
        return json.loads(r["formattedRecords"]) if r.get("formattedRecords") else []

    @contextlib.asynccontextmanager
    async def transaction(self):
        tx = (await self._call("begin_transaction", **self.base))["transactionId"]
        try:
            yield _Bound(self, tx)
        except BaseException:
            await self._call("rollback_transaction", resourceArn=self.base["resourceArn"], secretArn=self.base["secretArn"], transactionId=tx)
            raise
        await self._call("commit_transaction", resourceArn=self.base["resourceArn"], secretArn=self.base["secretArn"], transactionId=tx)


class _Bound:
    def __init__(self, ex, tx):
        self.ex, self.tx = ex, tx

    async def query(self, sql: str, params: dict | None = None) -> list[dict]:
        return await self.ex.query(sql, params, self.tx)


class PsycopgExecutor:
    def __init__(self, dsn: str):
        self.dsn = dsn

    @classmethod
    def from_env(cls, env) -> "PsycopgExecutor":
        return cls(env["DATABASE_URL"])

    @staticmethod
    def convert(sql: str) -> str:
        return _PARAM.sub(r"%(\1)s", sql.replace("%", "%%"))

    async def _connect(self):
        import psycopg
        from psycopg.rows import dict_row
        return await psycopg.AsyncConnection.connect(self.dsn, row_factory=dict_row)

    async def query(self, sql: str, params: dict | None = None, conn=None) -> list[dict]:
        if conn is None:
            async with await self._connect() as c:
                return await self.query(sql, params, c)
        cur = await conn.execute(self.convert(sql), params or {})
        return list(await cur.fetchall()) if cur.description else []

    @contextlib.asynccontextmanager
    async def transaction(self):
        async with await self._connect() as c:
            async with c.transaction():
                yield _BoundConn(self, c)


class _BoundConn:
    def __init__(self, ex, conn):
        self.ex, self.conn = ex, conn

    async def query(self, sql: str, params: dict | None = None) -> list[dict]:
        return await self.ex.query(sql, params, self.conn)


def executor_from_env(env):
    return PsycopgExecutor.from_env(env) if env.get("DATABASE_URL") else DataApiExecutor.from_env(env)
