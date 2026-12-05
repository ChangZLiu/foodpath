"""The local run (local.env + seed) as the admin user: every route answers with a JSON body."""
from __future__ import annotations

import json

import httpx
import pytest

from foodpath.app.api import create_app
from foodpath.app.container import build
from foodpath.app.local import BACKEND, load_env_file, seed
from tests.api.test_api import parse_sse


@pytest.fixture
async def local():
    env: dict = {}
    load_env_file(BACKEND / "local.env", env)
    env["SITES_URI"] = str(BACKEND / env["SITES_URI"])
    container = build(env)
    await seed(container, env["ADMIN_USERNAME"])
    app = create_app(container)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as cl:
        yield cl, app, env


async def test_admin_can_call_every_endpoint(local):
    cl, app, env = local
    hit: set[tuple[str, str]] = set()

    async def call(method, path, route=None, expect=200, **kw):
        r = await cl.request(method, path, **kw)
        assert r.status_code == expect, (method, path, r.status_code, r.text[:300])
        hit.add((method, route or path))
        return r

    r = await call("POST", "/api/auth/login", json={"username": env["ADMIN_USERNAME"], "password": env["ADMIN_PASSWORD"]})
    assert r.json()["role"] == "admin"
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    root = (await call("GET", "/", headers=h)).json()
    assert "GET /api/admin/overview" in root["endpoints"]
    await call("GET", "/api/health")
    await call("GET", "/api/vocabulary", headers=h)
    await call("GET", "/docs")
    await call("GET", "/openapi.json")
    sites = (await call("GET", "/api/sites", headers=h, params={"category": "Food Assistance"})).json()["sites"]
    await call("GET", f"/api/sites/{sites[0]['site_id']}", route="/api/sites/{site_id}", headers=h)

    me = (await call("GET", "/api/me", headers=h)).json()
    assert me["role"] == "admin" and me["location"] == {"county": "MAPLE"}                 # seeded
    await call("PUT", "/api/me", headers=h, json={"language": "es", "consents": {"storage": True, "history": True, "location": True}, "prefs": {},
                                                  "version": me["version"]})
    plans = (await call("GET", "/api/plans", headers=h)).json()["plans"]
    assert plans and plans[0]["title"] == "Demo: Wednesday pantry"                      # seeded

    o = (await call("POST", "/api/location", headers=h, json={"text": "46617"})).json()
    assert o["zipcode"] == "46617" and o["precision"] == "zip"
    sid = None
    for text in ("I need food for my family", "Maple County", "Wednesday, I can walk in", "no preference"):
        r = await call("POST", "/api/turn", headers=h, json={"session_id": sid, "text": text})
        events = parse_sse(r.text)
        sid = events[0]["session_id"]
    assert events[-1]["type"] == "plan"
    saved = (await call("POST", "/api/plans", headers=h, expect=201, json={"session_id": sid, "title": "mine"})).json()
    hist = (await call("GET", "/api/history", headers=h)).json()["entries"]
    assert hist and hist[0]["site_ids"] == ["demo-001"]                                   # recorded: history consent given
    await call("DELETE", f"/api/history/{hist[0]['entry_id']}", route="/api/history/{entry_id}", headers=h)
    assert (await call("DELETE", "/api/history", headers=h)).json() == {"deleted": 0}
    users = (await call("GET", "/api/admin/users", headers=h)).json()["users"]
    assert users[0]["user_id"] == "admin" and set(users[0]) == {"user_id", "created_at", "language"}
    found = (await call("GET", f"/api/sessions/{sid}/search", route="/api/sessions/{session_id}/search", headers=h)).json()
    assert set(found) == {"documents", "eligibility", "day", "modes", "origin"}                # the map's filters from the chat
    session = (await call("GET", f"/api/admin/sessions/{sid}", route="/api/admin/sessions/{session_id}", headers=h)).json()
    assert session["has_plan"] and session["person_messages"] == 4
    assert "messages" not in session and "food" not in json.dumps(session).lower()       # no conversation text
    overview = (await call("GET", "/api/admin/overview", headers=h)).json()
    assert overview["today"]["turns"] == 4 and overview["adapters"]["AUTH"] == "local"
    r = await call("DELETE", f"/api/plans/{saved['plan_id']}", route="/api/plans/{plan_id}", headers=h)
    assert r.json()["deleted"]
    assert (await call("DELETE", "/api/account", headers=h)).json()["deleted"]

    routes = {(m, r.path) for r in app.routes if getattr(r, "methods", None) for m in r.methods - {"HEAD", "OPTIONS"}}
    routes -= {("GET", "/docs/oauth2-redirect")}
    assert routes <= hit, f"not exercised: {routes - hit}"


async def test_login_rejects_bad_passwords_and_non_admins_get_403(local):
    cl, _, env = local
    assert (await cl.post("/api/auth/login", json={"username": "admin", "password": "nope"})).status_code == 401
    assert (await cl.post("/api/auth/login", json={"username": "ghost", "password": "x"})).status_code == 401
    name, _, pw = env["LOCAL_USERS"].partition(":")
    tok = (await cl.post("/api/auth/login", json={"username": name, "password": pw})).json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    assert (await cl.get("/api/me", headers=h)).json()["role"] == "user"
    assert (await cl.get("/api/admin/overview", headers=h)).status_code == 403
    assert (await cl.get("/api/admin/overview", headers={"Authorization": "Bearer forged.token.value"})).status_code == 401


async def test_local_run_is_registered_users_only(local):
    cl, _, _ = local
    for method, path in (("POST", "/api/turn"), ("GET", "/api/sites"), ("GET", "/api/sites/demo-001"), ("GET", "/api/vocabulary"), ("GET", "/")):
        r = await cl.request(method, path, json={"text": "I need food"} if method == "POST" else None)
        assert r.status_code == 401, (method, path)
    assert (await cl.get("/api/health")).status_code == 200
