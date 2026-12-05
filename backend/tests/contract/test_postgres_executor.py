"""The Data API executor against a stub rds-data client (no AWS), plus the SQL rules both executors rely on."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

from foodpath.adapters import postgres as pg
from foodpath.adapters.pg_migrate import MIGRATIONS, statements


class StubRdsData:
    def __init__(self, resuming: int = 0):
        self.calls, self.resuming = [], resuming

    def _resume_check(self, op):
        if self.resuming:
            self.resuming -= 1
            raise ClientError({"Error": {"Code": "DatabaseResumingException", "Message": "waking"}}, op)

    def execute_statement(self, **kw):
        self._resume_check("ExecuteStatement")
        self.calls.append(("execute", kw))
        return {"formattedRecords": json.dumps([{"version": 1}])} if "RETURNING" in kw["sql"] or "SELECT" in kw["sql"] else {}

    def begin_transaction(self, **kw):
        self.calls.append(("begin", kw))
        return {"transactionId": "tx-1"}

    def commit_transaction(self, **kw):
        self.calls.append(("commit", kw))

    def rollback_transaction(self, **kw):
        self.calls.append(("rollback", kw))


async def no_sleep(_s):
    return None


def ex(client):
    return pg.DataApiExecutor("arn:cluster", "arn:secret", "foodpath", client=client, sleep=no_sleep)


async def test_parameters_are_typed_and_records_parsed():
    c = StubRdsData()
    rows = await ex(c).query("SELECT :a, :b, :c, :d, :e", {"a": "x", "b": 3, "c": True, "d": None, "e": 1.5})
    assert rows == [{"version": 1}]
    kw = c.calls[0][1]
    assert kw["formatRecordsAs"] == "JSON" and kw["resourceArn"] == "arn:cluster" and kw["database"] == "foodpath"
    assert [p["value"] for p in kw["parameters"]] == [{"stringValue": "x"}, {"longValue": 3}, {"booleanValue": True},
                                                       {"isNull": True}, {"doubleValue": 1.5}]


async def test_transactions_commit_and_roll_back():
    c = StubRdsData()
    async with ex(c).transaction() as tx:
        await tx.query("UPDATE x SET y = 1 RETURNING version")
    assert [k for k, _ in c.calls] == ["begin", "execute", "commit"] and c.calls[1][1]["transactionId"] == "tx-1"
    c2 = StubRdsData()
    with pytest.raises(RuntimeError):
        async with ex(c2).transaction() as tx:
            await tx.query("UPDATE x SET y = 1")
            raise RuntimeError("boom")
    assert [k for k, _ in c2.calls] == ["begin", "execute", "rollback"]


async def test_a_paused_cluster_is_retried_until_it_resumes():
    c = StubRdsData(resuming=3)
    assert await ex(c).query("SELECT 1") == [{"version": 1}]


def test_psycopg_parameter_conversion():
    assert pg.PsycopgExecutor.convert("SELECT * FROM t WHERE a = :a AND b::text = :b_2") == \
        "SELECT * FROM t WHERE a = %(a)s AND b::text = %(b_2)s"


def test_no_sql_uses_a_colon_that_is_not_a_parameter():
    """Both the Data API and the psycopg conversion read ':word' as a parameter: ':' must not appear otherwise."""
    sql = Path(pg.__file__).read_text() + "".join(p.read_text() for p in MIGRATIONS.glob("*.sql"))
    for stmt in statements("".join(p.read_text() for p in MIGRATIONS.glob("*.sql"))):
        assert not pg._PARAM.search(stmt), stmt[:60]
    assert "::" not in sql.split('"""', 2)[2].replace("b::text", "")    # no Postgres casts outside docs/tests
