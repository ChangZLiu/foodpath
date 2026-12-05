"""Apply pg_migrations/*.sql in order, once each, recorded in schema_migrations.

    python -m foodpath.adapters.pg_migrate              # DATABASE_URL, or PG_CLUSTER_ARN + PG_SECRET_ARN (+ PG_DATABASE)
Deployed, CDK runs `handler` after every deploy (a trigger), so the schema is current before the API uses it.
Each file runs in one transaction; statements are separated by ';' at the end of a line."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

from .pg_executor import executor_from_env

MIGRATIONS = Path(__file__).with_name("pg_migrations")


def statements(sql: str) -> list[str]:
    body = "\n".join(line for line in sql.splitlines() if not line.strip().startswith("--"))
    return [s.strip() for s in body.split(";\n") if s.strip().rstrip(";")]


async def migrate(db) -> list[str]:
    await db.query("CREATE TABLE IF NOT EXISTS schema_migrations (version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())")
    done = {r["version"] for r in await db.query("SELECT version FROM schema_migrations")}
    applied = []
    for path in sorted(MIGRATIONS.glob("*.sql")):
        if path.stem in done:
            continue
        async with db.transaction() as tx:
            for stmt in statements(path.read_text()):
                await tx.query(stmt.rstrip(";"))
            await tx.query("INSERT INTO schema_migrations (version) VALUES (:v)", {"v": path.stem})
        applied.append(path.stem)
    return applied


def handler(_event=None, _context=None):
    applied = asyncio.run(migrate(executor_from_env(os.environ)))
    print({"event": "migrations", "applied": applied})
    return {"applied": applied}


if __name__ == "__main__":
    handler()
