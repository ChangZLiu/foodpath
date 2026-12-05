"""Run the whole backend locally in one process:  python -m foodpath.app.local [--port 8080]

Loads backend/local.env (variables already set in the shell win), seeds the admin's profile and one saved plan so
every endpoint has something to return, and prints how to sign in. Local only: refuses to start with AUTH other
than "local"."""
from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]


def load_env_file(path: Path, env=os.environ) -> None:
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        env.setdefault(k.strip(), v.strip())


async def seed(container, admin: str) -> None:
    from foodpath.core.models import Plan, PlanItem, Profile, SavedPlan, SearchProgram, new_ulid, utc_now_iso
    deps = container.deps
    if await deps.users.get_profile(admin) is None:
        now = utc_now_iso()
        await deps.users.put_profile(Profile(user_id=admin, language="en", consents={"history": now, "health": None, "location": now},
                                             prefs={"intake_methods": ["walk_in"]}, location={"county": "MAPLE"}), None)
    if not await deps.plans.list(admin):
        program = SearchProgram(("Food Assistance",), schedule={"day": "wed"}, counties=("MAPLE",), intake_methods=("walk_in",))
        site = (deps.sites.search(program) or [None])[0]
        plan = Plan([PlanItem("need-1", "Food Assistance", site, program.to_args())], "Here is what I found for you.",
                    deps.sites.version(), complete=site is not None)
        await deps.plans.put(admin, SavedPlan(plan_id=new_ulid(), created_at=utc_now_iso(),
                                              plan=plan.to_dict(), site_data_version=deps.sites.version(), title="Demo: Wednesday pantry"))


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="Run FoodPath locally")
    p.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8080)))
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--env-file", action="append", default=[],
                   help="extra settings loaded before local.env, so they win (e.g. local.selfhosted.env); repeatable")
    a = p.parse_args(argv)
    for f in [*a.env_file, str(BACKEND / "local.env")]:     # first value set wins: shell, then extra files, then local.env
        load_env_file(Path(f) if Path(f).is_absolute() else Path.cwd() / f)
    if os.environ.get("AUTH") != "local":
        raise SystemExit("foodpath.app.local is for local runs only (AUTH=local)")
    uri = os.environ.get("SITES_URI", "")
    if uri and not uri.startswith("s3://") and not Path(uri).is_absolute():
        os.environ["SITES_URI"] = str(BACKEND / uri)

    import uvicorn
    from foodpath.app.api import create_app
    from foodpath.app.container import build
    container = build(os.environ)
    admin = os.environ.get("ADMIN_USERNAME", "admin")
    if os.environ.get("SEED_DEMO", "1") == "1":
        asyncio.run(seed(container, admin))
    base = f"http://{a.host}:{a.port}"
    print(f"""
FoodPath (local) on {base}   docs: {base}/docs
  admin login:  curl -s -X POST {base}/api/auth/login -H 'content-type: application/json' \\
                  -d '{{"username": "{admin}", "password": "<ADMIN_PASSWORD from local.env>"}}'
  then:         curl -s {base}/api/admin/overview -H "Authorization: Bearer <access_token>"
  chat:         curl -N -X POST {base}/api/turn -H 'content-type: application/json' -d '{{"text": "I need food in Maple County"}}'
""", flush=True)
    uvicorn.run(create_app(container), host=a.host, port=a.port, log_level="info")


if __name__ == "__main__":
    main()
