"""HTTP contract and the security checks of design section 10 (in process; DevVerifier stands in for Cognito)."""
from __future__ import annotations

import datetime as dt
import json

import httpx
import pytest

from foodpath.adapters.auth_cognito import DevVerifier
from foodpath.adapters.geocode import Geocoder
from foodpath.app.api import create_app, split_health
from foodpath.app.container import AppContainer, Settings
from foodpath.core.config import EngineConfig
from tests.conftest import make_deps


def parse_sse(text: str) -> list[dict]:
    out = []
    for block in text.split("\n\n"):
        lines = [l for l in block.splitlines() if l and not l.startswith(":")]
        data = [l[6:] for l in lines if l.startswith("data: ")]
        if data:
            out.append(json.loads("".join(data)))
    return out


@pytest.fixture
def container(sites):
    deleted = []

    async def delete_identity(uid):
        deleted.append(uid)
    c = AppContainer(deps=make_deps(sites), cfg=EngineConfig(), settings=Settings(daily_cap=50), verifier=DevVerifier(),
                     delete_identity=delete_identity, geocoder=Geocoder(services=()))
    c.deleted = deleted
    return c


@pytest.fixture
async def client(container):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(container)), base_url="http://t") as cl:
        yield cl


async def turn(client, text, sid=None, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    r = await client.post("/api/turn", json={"session_id": sid, "text": text}, headers=headers)
    return r, parse_sse(r.text) if r.status_code == 200 else []


async def test_turn_streams_session_status_and_one_final_event(client):
    r, events = await turn(client, "I need food in Maple County")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream") and r.headers["x-trace-id"]
    assert events[0]["type"] == "session" and len(events[0]["session_id"]) == 32
    assert [e["type"] for e in events[1:-1]] == ["status"]
    assert events[-1]["type"] == "question" and events[-1]["reason"]


async def test_guest_conversation_to_plan(client):
    _, ev = await turn(client, "I need food for my family")
    sid = ev[0]["session_id"]
    for text in ("Maple County", "Wednesday, I can walk in", "no preference"):
        _, ev = await turn(client, text, sid)
    plan = ev[-1]
    assert plan["type"] == "plan" and plan["plan"]["items"][0]["site"]["site_id"] == "demo-001"


async def test_invalid_token_is_401_and_user_endpoints_need_sign_in(client):
    r = await client.post("/api/turn", json={"text": "hi"}, headers={"Authorization": "Basic abc"})
    assert r.status_code == 401
    for method, path in (("GET", "/api/me"), ("GET", "/api/plans"), ("DELETE", "/api/account"), ("POST", "/api/plans")):
        r = await client.request(method, path, json={"session_id": "0" * 32} if method == "POST" else None)
        assert r.status_code == 401, path


async def test_a_signed_in_conversation_is_private(client):
    _, ev = await turn(client, "I need food", token="alice")
    sid = ev[0]["session_id"]
    r, _ = await turn(client, "Maple County", sid, token="bob")
    assert r.status_code == 403
    r, _ = await turn(client, "Maple County", sid)                      # guest
    assert r.status_code == 403
    r = await client.post("/api/plans", json={"session_id": sid}, headers={"Authorization": "Bearer bob"})
    assert r.status_code in (403, 404)


async def test_user_a_cannot_read_b_plans_and_health_is_split(client):
    _, ev = await turn(client, "I need food for my family", token="alice")
    sid = ev[0]["session_id"]
    for text in ("Maple County", "Wednesday, I can walk in", "no preference"):
        _, ev = await turn(client, text, sid, token="alice")
    h = {"Authorization": "Bearer alice"}
    r = await client.post("/api/plans", json={"session_id": sid, "title": "Wed pantry"}, headers=h)
    assert r.status_code == 403                                   # saving is off until the account allows it
    await client.put("/api/me", headers=h, json={"consents": {"storage": True}})
    r = await client.post("/api/plans", json={"session_id": sid, "title": "Wed pantry"}, headers=h)
    assert r.status_code == 201
    again = await client.post("/api/plans", json={"session_id": sid, "title": "Wed pantry"}, headers=h)
    assert again.json() == {"plan_id": r.json()["plan_id"], "already": True}           # the same plan: no second copy
    mine = (await client.get("/api/plans", headers={"Authorization": "Bearer alice"})).json()["plans"]
    assert [p["title"] for p in mine] == ["Wed pantry"] and "health" not in mine[0]
    assert (await client.get("/api/plans", headers={"Authorization": "Bearer bob"})).json()["plans"] == []


def test_split_health_moves_a_health_shaped_guide_out_of_the_plan():
    guide = {"kind": "pantry", "title": "Groceries for low-salt meals", "basis": {"conditions": ["High blood pressure"]}}
    plan = {"items": [{"need_id": "need-1", "program": {"eligibility": []}, "guide": guide}]}
    public, health = split_health(plan)
    assert public["items"][0]["guide"] == {"kind": "pantry", "private": True} and health["guides"]["need-1"] == guide


def test_split_health_removes_health_eligibility():
    plan = {"items": [{"need_id": "need-1", "program": {"eligibility": ["senior", "pregnant"]}}]}
    public, health = split_health(plan)
    assert public["items"][0]["program"]["eligibility"] == ["senior"] and health == {"need-1": ["pregnant"]}
    assert plan["items"][0]["program"]["eligibility"] == ["senior", "pregnant"]       # input untouched


async def test_delete_account_removes_everything(client, container):
    h = {"Authorization": "Bearer carol"}
    assert (await client.put("/api/me", json={"language": "es", "health": {"x": 1}}, headers=h)).status_code == 200
    assert (await client.get("/api/me", headers=h)).json()["language"] == "es"
    assert (await client.put("/api/me", json={"language": "en"}, headers=h)).status_code == 409    # stale create
    assert (await client.delete("/api/account", headers=h)).json() == {"deleted": True, "user_id": "carol"}
    assert (await client.get("/api/me", headers=h)).json()["version"] == 0
    assert container.deleted == ["carol"]


async def test_daily_cap_and_session_rate(client, container):
    container.settings.daily_cap = 2
    assert (await turn(client, "I need food"))[0].status_code == 200
    assert (await turn(client, "I need food"))[0].status_code == 200
    r, _ = await turn(client, "I need food")
    assert r.status_code == 429 and "capacity" in r.json()["detail"]
    container.settings.daily_cap = 100
    container.settings.session_per_minute = 1
    _, ev = await turn(client, "I need food")
    assert (await turn(client, "Maple County", ev[0]["session_id"]))[0].status_code == 429


async def test_spend_breaker_switches_to_economy_then_pauses(client, container):
    s = container.settings
    s.spend_economy_usd_day, s.spend_pause_usd_day = 0.0, 1e-6
    container.deps.llm.calls.clear()
    await turn(client, "I need food")
    assert len([r for r, _ in container.deps.llm.calls if r == "intake"]) == 3        # economy: 1 greedy + 2 samples
    r, _ = await turn(client, "I need food")                                           # the first turn spent more than the pause threshold
    assert r.status_code == 503


async def test_message_too_long_and_bad_session_id(client):
    assert (await client.post("/api/turn", json={"text": "x" * 5000})).status_code == 413
    assert (await client.post("/api/turn", json={"text": "hi", "session_id": "../../etc"})).status_code == 422


async def test_sites_search_and_health(client):
    r = await client.get("/api/sites", params={"category": "Food Assistance", "county": "maple", "day": "tue", "time": "12:00"})
    assert [s["site_id"] for s in r.json()["sites"]] == ["demo-002"]
    assert (await client.get("/api/sites/demo-002")).json()["site"]["name"] == "Brookfield Senior Meals"
    assert (await client.get("/api/sites/nope")).status_code == 404
    assert (await client.get("/api/health")).json() == {"ok": True, "site_data_version": "demo-1"}


async def test_origin_lock_refuses_requests_without_the_cloudfront_header(container):
    container.settings.origin_verify_secret = "s3cret"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(container)), base_url="http://t") as cl:
        assert (await cl.get("/api/health")).status_code == 403
        assert (await cl.get("/api/health", headers={"x-origin-verify": "wrong"})).status_code == 403
        assert (await cl.get("/api/health", headers={"x-origin-verify": "s3cret"})).status_code == 200


async def chat_to_plan(client, token=None):
    _, ev = await turn(client, "I need food for my family", token=token)
    sid = ev[0]["session_id"]
    for text in ("Maple County", "Wednesday, I can walk in", "no preference"):
        _, ev = await turn(client, text, sid, token=token)
    assert ev[-1]["type"] == "plan"
    return sid


async def test_health_and_location_need_consent(client):
    h = {"Authorization": "Bearer dana"}
    body = {"health": {"pregnant": True, "conditions": ["diabetes"]}, "location": {"county": "MAPLE", "zipcode": "99001"}}
    r = await client.put("/api/me", headers=h, json={**body, "consents": {"storage": True, "location": True}})
    assert r.status_code == 200 and r.json()["consents"]["location"] and r.json()["consents"]["health"] is None
    me = (await client.get("/api/me", headers=h)).json()
    assert me["health"] == {} and me["location"] == {"county": "MAPLE", "zipcode": "99001"}
    granted_at = me["consents"]["location"]
    r = await client.put("/api/me", headers=h, json={**body, "consents": {"storage": True, "location": True, "health": True}, "version": me["version"]})
    me = (await client.get("/api/me", headers=h)).json()
    assert me["health"] == {"conditions": ["diabetes"], "pregnant": True} and me["consents"]["location"] == granted_at
    # withdrawing consent deletes the data, even when the client resends it
    await client.put("/api/me", headers=h, json={**body, "consents": {}, "version": me["version"]})
    me = (await client.get("/api/me", headers=h)).json()
    assert me["health"] == {} and me["location"] == {}
    bad = await client.put("/api/me", headers=h, json={"location": {"zipcode": "abc"}, "version": me["version"]})
    assert bad.status_code == 422


async def test_history_only_with_consent_and_withdrawal_deletes_it(client):
    h = {"Authorization": "Bearer erin"}
    await chat_to_plan(client, "erin")
    assert (await client.get("/api/history", headers=h)).json()["entries"] == []          # no profile, no consent
    await client.put("/api/me", headers=h, json={"consents": {"storage": True, "history": True}})
    await chat_to_plan(client, "erin")
    await chat_to_plan(client, "erin")
    page = (await client.get("/api/history", headers=h, params={"limit": 1})).json()
    assert len(page["entries"]) == 1 and page["next_cursor"]
    e = page["entries"][0]
    assert e["outcome"] == "plan" and e["needs"] == ["Food Assistance"] and "health" not in e
    assert "messages" not in json.dumps(e) and "family" not in json.dumps(e).lower()       # no conversation text
    more = (await client.get("/api/history", headers=h, params={"cursor": page["next_cursor"]})).json()
    assert len(more["entries"]) == 1 and more["next_cursor"] is None
    v = (await client.get("/api/me", headers=h)).json()["version"]
    r = await client.put("/api/me", headers=h, json={"consents": {"storage": True, "history": False}, "version": v})
    assert r.json()["history_entries_deleted"] == 2
    assert (await client.get("/api/history", headers=h)).json()["entries"] == []


async def test_guests_have_no_history_and_admin_user_list_is_admin_only(client, container):
    await chat_to_plan(client)                                                             # guest: nothing stored
    assert (await client.get("/api/history")).status_code == 401
    assert (await client.get("/api/admin/users", headers={"Authorization": "Bearer erin"})).status_code == 403
    container.verifier.admins = frozenset({"root"})
    await client.put("/api/me", headers={"Authorization": "Bearer frank"}, json={"location": {"county": "MAPLE"}, "consents": {"storage": True, "location": True}})
    users = (await client.get("/api/admin/users", headers={"Authorization": "Bearer root"})).json()["users"]
    assert [u["user_id"] for u in users] == ["frank"] and set(users[0]) == {"user_id", "created_at", "language"}


async def test_require_sign_in_closes_every_guest_endpoint(client, container):
    container.settings.require_sign_in = True
    assert (await client.post("/api/turn", json={"text": "I need food"})).status_code == 401
    for path in ("/api/sites", "/api/sites/demo-001", "/api/vocabulary", "/"):
        assert (await client.get(path)).status_code == 401, path
    assert (await client.get("/api/health")).status_code == 200
    r, ev = await turn(client, "I need food in Maple County", token="gina")                # a signed-in user still chats
    assert r.status_code == 200 and ev[-1]["type"] == "question"
    assert (await client.get("/api/sites", headers={"Authorization": "Bearer gina"})).status_code == 200


async def _plan_for(client, who: str, messages: list[str]):
    h = {"Authorization": f"Bearer {who}"}
    sid, asked = None, []
    for text in messages:
        r = await client.post("/api/turn", headers=h, json={"text": text, **({"session_id": sid} if sid else {})})
        ev = parse_sse(r.text)
        sid = ev[0]["session_id"]
        final = ev[-1]
        if final["type"] == "plan":
            return final["plan"], asked
        asked += final.get("fields", [])
    raise AssertionError(f"no plan; asked {asked}")


async def test_saved_tags_filter_the_search_and_skip_the_eligibility_question(client):
    """Account-page tags: a senior gets the seniors' meal program, a veteran (no veterans' site in Maple County) the
    general pantry and never the seniors-only one; nobody is asked the eligibility question."""
    answers = ["I need food in Maple County", "any day, any way works", "no preference", "no preference"]
    for who, tags, expected in (("sid-senior", ["senior"], "demo-002"), ("sid-vet", ["veteran"], "demo-001")):
        h = {"Authorization": f"Bearer {who}"}
        r = await client.put("/api/me", headers=h, json={"consents": {"storage": True, "health": True}, "health": {"eligibility": [*tags, "astronaut"]}})
        assert r.status_code == 200
        assert (await client.get("/api/me", headers=h)).json()["health"]["eligibility"] == tags     # unknown tag dropped
        plan, asked = await _plan_for(client, who, answers)
        assert plan["items"][0]["site"]["site_id"] == expected, (who, plan["items"][0])
        assert "eligibility" not in asked


async def test_saved_tags_are_ignored_without_the_health_consent(client):
    h = {"Authorization": "Bearer sid-noconsent"}
    await client.put("/api/me", headers=h, json={"consents": {"storage": True, "health": False}, "health": {"eligibility": ["senior"]}})
    plan, _ = await _plan_for(client, "sid-noconsent", ["I need food in Maple County", "any day, any way works", "no preference", "no preference"])
    item = plan["items"][0]
    assert item["site"]["site_id"] == "demo-001" and "senior" not in (item["program"].get("eligibility") or [])


async def test_editing_an_earlier_message_rewinds_the_conversation(client):
    h = {"Authorization": "Bearer eddie"}
    sid = None
    for text in ("I need food for my family", "Maple County", "Wednesday, I can walk in"):
        ev = parse_sse((await client.post("/api/turn", headers=h, json={"text": text, **({"session_id": sid} if sid else {})})).text)
        sid = ev[0]["session_id"]
    r = await client.post("/api/turn", headers=h, json={"session_id": sid, "text": "Cedar County", "rewind_to": 1})
    assert r.status_code == 200 and parse_sse(r.text)[-1]["type"] == "question"
    too_far = await client.post("/api/turn", headers=h, json={"session_id": sid, "text": "x", "rewind_to": 7})
    assert too_far.status_code == 409
    other = await client.post("/api/turn", headers={"Authorization": "Bearer mallory"}, json={"session_id": sid, "text": "x", "rewind_to": 0})
    assert other.status_code == 403                                 # someone else's conversation, as before


async def test_editing_a_message_in_place_keeps_the_rest(client):
    h = {"Authorization": "Bearer edna"}
    sid = None
    for text in ("I need food for my family", "Maple County", "Wednesday, I can walk in"):
        ev = parse_sse((await client.post("/api/turn", headers=h, json={"text": text, **({"session_id": sid} if sid else {})})).text)
        sid = ev[0]["session_id"]
    r = await client.post("/api/turn", headers=h, json={"session_id": sid, "text": "Cedar County", "edit_index": 2})
    assert r.status_code == 200 and parse_sse(r.text)[-1]["type"] in ("question", "plan")
    assert (await client.post("/api/turn", headers=h, json={"session_id": sid, "text": "x", "edit_index": 9})).status_code == 409


async def test_location_resolves_typed_places_and_phone_coordinates(client):
    r = await client.post("/api/location", json={"text": "South Bend, IN"})
    assert r.status_code == 200 and r.json()["precision"] == "town" and "ST. JOSEPH" in r.json()["counties"]
    r = await client.post("/api/location", json={"lat": 41.6984, "lon": -86.2339})
    assert r.json()["precision"] == "gps" and r.json()["map_query"] == "41.698400,-86.233900"
    r = await client.post("/api/location", json={"text": "over by the big oak tree"})
    assert r.status_code == 422 and "Indiana" in r.json()["detail"]
    r = await client.post("/api/location", json={"lat": 41.88, "lon": -87.63})        # Chicago
    assert r.status_code == 422 and "outside Indiana" in r.json()["detail"]
    r = await client.post("/api/location", json={"text": "46656"})                  # no such ZIP code
    assert r.status_code == 422 and r.json()["detail"].startswith("46656 isn't an Indiana ZIP code")
    r = await client.post("/api/location", json={"text": "60601"})                  # Chicago's
    assert r.status_code == 422 and r.json()["detail"].startswith("60601 is not an Indiana ZIP code")
    r = await client.post("/api/location", json={"text": "46660"})                  # post office boxes
    assert r.status_code == 200 and r.json()["zipcode"] == "46660"


async def test_a_turn_rejects_a_starting_point_outside_indiana(client):
    r = await client.post("/api/turn", json={"text": "I need food", "origin": {"lat": 41.88, "lon": -87.63}})
    assert r.status_code == 422


async def test_sites_near_a_point_come_nearest_first_with_their_distance(container):
    from foodpath.adapters.sites_memory import MemorySites
    from foodpath.core.models import Site
    container.deps.sites = MemorySites([
        Site("far", "Elkhart Pantry", ("Food Assistance",), ("ELKHART",), "Elkhart", "46516", lat=41.68, lon=-85.97, geo_precision="site"),
        Site("near", "Downtown Pantry", ("Food Assistance",), ("ST. JOSEPH",), "South Bend", "46601", lat=41.676, lon=-86.252,
             geo_precision="site")], "t")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(container)), base_url="http://t") as cl:
        r = await cl.get("/api/sites", params={"category": "Food Assistance", "lat": 41.6762, "lon": -86.2520})
    sites = r.json()["sites"]
    assert [s["site_id"] for s in sites] == ["near", "far"] and sites[0]["distance_miles"] < 0.1 < sites[1]["distance_miles"]


async def test_the_map_search_range_keeps_places_within_the_minutes_by_the_chosen_modes(container):
    """Elkhart is ~15 miles from downtown South Bend: out of a 40-minute walk or bus ride, in an hour by car."""
    from foodpath.adapters.sites_memory import MemorySites
    from foodpath.core.models import Site
    container.deps.sites = MemorySites([
        Site("far", "Elkhart Pantry", ("Food Assistance",), ("ELKHART",), "Elkhart", "46516", lat=41.68, lon=-85.97, geo_precision="site"),
        Site("near", "Downtown Pantry", ("Food Assistance",), ("ST. JOSEPH",), "South Bend", "46601", lat=41.676, lon=-86.252,
             geo_precision="site")], "t")
    container.deps.travel = None          # distance estimates, no routing service
    base = {"category": "Food Assistance", "lat": 41.6762, "lon": -86.2520, "within": 40}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(container)), base_url="http://t") as cl:
        walk = (await cl.get("/api/sites", params={**base, "mode": ["walk", "transit"]})).json()["sites"]
        drive = (await cl.get("/api/sites", params={**base, "mode": ["drive"], "within": 60})).json()["sites"]
    assert [s["site_id"] for s in walk] == ["near"] and walk[0]["minutes"] <= 40 and walk[0]["travel"]["modes"] == ["walk", "transit"]
    assert [s["site_id"] for s in drive] == ["near", "far"] and 40 < drive[1]["minutes"] <= 60


async def test_the_plan_guide_uses_health_and_living_only_with_consent(client):
    h = {"Authorization": "Bearer hana"}
    health = {"conditions": ["type 2 diabetes"], "living": ["no_refrigeration", "not_a_flag"]}
    await client.put("/api/me", headers=h, json={"health": health, "consents": {"storage": True, "health": True}})
    me = (await client.get("/api/me", headers=h)).json()
    assert me["health"]["living"] == ["no_refrigeration"]                             # unknown flags are dropped
    sid = await chat_to_plan(client, "hana")
    r = await client.post("/api/plans", headers=h, json={"session_id": sid, "title": "t"})
    assert r.status_code == 201
    saved = (await client.get("/api/plans", headers=h)).json()["plans"][0]
    assert saved["plan"]["items"][0]["guide"] == {"kind": "pantry", "private": True}   # nothing health-revealing in the clear
    assert "diabet" not in json.dumps(saved).lower() and "sugar" not in json.dumps(saved).lower()
    full = (await client.get("/api/plans", headers=h, params={"include_health": "true"})).json()["plans"][0]
    g = full["health"]["guides"]["need-1"]
    assert g["title"] == "Groceries for low-sugar meals" and g["basis"]["conditions"] == ["Diabetes"]
    assert "milk" in {e["category"] for e in g["skip"]}
    # withdrawing the health consent removes health and living limits: the next plan's guide is generic
    me = (await client.get("/api/me", headers=h)).json()          # the chat's answers were saved: a newer version
    await client.put("/api/me", headers=h, json={"consents": {"storage": True, "health": False}, "version": me["version"]})
    sid = await chat_to_plan(client, "hana")
    await client.post("/api/plans", headers=h, json={"session_id": sid, "title": "t2"})
    g2 = (await client.get("/api/plans", headers=h)).json()["plans"][0]["plan"]["items"][0]["guide"]
    assert g2["title"] == "Groceries for several days" and g2["basis"]["conditions"] == [] and not g2["skip"]   # generic: kept in clear


async def test_a_nutrition_question_streams_an_answer(container, client):
    from foodpath.adapters.nutrition_files import load_qa
    container.deps.nutrition_qa = load_qa()
    r, events = await turn(client, "Can I eat bruschetta with high blood pressure?")
    final = events[-1]
    assert final["type"] == "answer" and final["verdict"] == "not_recommended" and final["question_type"] == "suitability"
    # the "not medical advice" line comes beside the answer (shown on request), not at the end of its text
    assert "mg of sodium" in final["text"] and "medical advice" not in final["text"] and final["note"].endswith("not medical advice.")


SOUTH_BEND = {"lat": 41.6762, "lon": -86.2520, "label": "ZIP 46601, Indiana", "precision": "zip"}


async def test_the_travel_answer_is_remembered_and_saved_choices_are_used(client, container):
    h = {"Authorization": "Bearer hana"}
    await client.put("/api/me", headers=h, json={"consents": {"storage": True}})     # agreed to the consent form
    sid = None
    for text in ("I need food", "any day", "no preference", "no preference", "no preference"):
        r = await client.post("/api/turn", headers=h, json={"session_id": sid, "text": text, "origin": SOUTH_BEND})
        ev = parse_sse(r.text)
        sid = ev[0]["session_id"]
        if ev[-1].get("qid") == "travel_mode":
            break
    assert ev[-1]["qid"] == "travel_mode" and [o["id"] for o in ev[-1]["options"]][:4] == ["walk", "bike", "transit", "drive"]
    await client.post("/api/turn", headers=h, json={"session_id": sid, "text": "the bus or walking", "origin": SOUTH_BEND})
    me = (await client.get("/api/me", headers=h)).json()
    assert me["prefs"]["travel_modes"] == ["walk", "transit"]          # kept for the next search
    # the account page's choices: documents and conditions with the health consent, travel modes as a preference
    r = await client.put("/api/me", headers=h, json={"prefs": {"travel_modes": ["drive"]}, "consents": {"storage": True, "health": True},
                                                     "health": {"documents": ["photo_id", "passport?"], "conditions": ["diabetes"]},
                                                     "version": me["version"]})
    me = (await client.get("/api/me", headers=h)).json()
    assert me["health"]["documents"] == ["photo_id"] and me["prefs"]["travel_modes"] == ["drive"]
    sid, asked = None, []
    for text in ("I need food", "any day", "no preference", "no preference"):
        r = await client.post("/api/turn", headers=h, json={"session_id": sid, "text": text, "origin": SOUTH_BEND})
        ev = parse_sse(r.text)
        sid = ev[0]["session_id"]
        asked += [f for e in ev if e["type"] == "question" for f in e["fields"]] + [e.get("qid") for e in ev if e["type"] == "question"]
        if ev[-1]["type"] != "question":
            break
    assert "travel_mode" not in asked and "available_documents" not in asked and "intake_methods" not in asked
    state = await container.deps.sessions.load(sid)
    assert state.travel_modes == ["drive"]
    # the saved conditions are what nutrition answers check against (shown with each answer, to confirm or change)
    from foodpath.app.container import nutrition_qa
    container.deps.nutrition_qa = nutrition_qa({"NUTRITION_RECS_ENABLED": "1"})
    await client.post("/api/turn", headers=h, json={"session_id": sid, "text": "I need food today"})
    state = await container.deps.sessions.load(sid)
    assert state.nq_conditions["known"] == ["diabetes"]


async def test_documents_said_in_a_chat_are_saved_with_the_health_consent(client):
    h = {"Authorization": "Bearer ivan"}
    await client.put("/api/me", headers=h, json={"consents": {"storage": True, "health": True}, "health": {"conditions": ["diabetes"]}})
    sid, asked = None, []
    for text in ("I need food in Maple County", "Wednesday, I can walk in", "I have a photo ID and a lease"):
        r = await client.post("/api/turn", headers=h, json={"session_id": sid, "text": text})
        ev = parse_sse(r.text)
        sid = ev[0]["session_id"]
        asked += [f for e in ev if e["type"] == "question" for f in e["fields"]]
    assert "available_documents" in asked
    me = (await client.get("/api/me", headers=h)).json()
    assert me["health"]["documents"] == ["photo_id", "proof_of_address"] and me["health"]["conditions"] == ["diabetes"]
    # the next search does not ask again
    sid, asked = None, []
    for text in ("I need food in Maple County", "Wednesday, I can walk in", "no preference"):
        r = await client.post("/api/turn", headers=h, json={"session_id": sid, "text": text})
        ev = parse_sse(r.text)
        sid = ev[0]["session_id"]
        asked += [f for e in ev if e["type"] == "question" for f in e["fields"]]
    assert "available_documents" not in asked
    # without the health consent nothing is stored
    await client.put("/api/me", headers={"Authorization": "Bearer jo"}, json={"consents": {"storage": True, "health": False}})
    sid = None
    for text in ("I need food in Maple County", "Wednesday, I can walk in", "I have a photo ID"):
        r = await client.post("/api/turn", headers={"Authorization": "Bearer jo"}, json={"session_id": sid, "text": text})
        sid = parse_sse(r.text)[0]["session_id"]
    assert (await client.get("/api/me", headers={"Authorization": "Bearer jo"})).json()["health"] == {}


async def test_situation_and_cooking_answers_are_saved_and_checked_next_time(client, container):
    h = {"Authorization": "Bearer kim"}
    await client.put("/api/me", headers=h, json={"consents": {"storage": True, "health": True}, "prefs": {"travel_modes": ["walk"]}})
    me = (await client.get("/api/me", headers=h)).json()
    assert me["prefs"]["travel_modes"] == ["walk"]
    sid = None
    r = await client.post("/api/turn", headers=h, json={"text": "I need food", "origin": SOUTH_BEND})
    ev = parse_sse(r.text)
    sid = ev[0]["session_id"]
    assert ev[-1]["qid"] == "saved" and "Walking" in ev[-1]["text"]            # one check, not the questions
    answer = {"saved": "Change", "travel_mode": "Walking", "cooking": "No, I can't cook or heat"}
    last, asked = ev[-1], []
    for _ in range(8):
        q = last.get("qid", "")
        asked.append(q)
        text = answer.get(q) or ("Photo ID; Senior" if last.get("multi") else "yes" if q.startswith("travel:") else "any day")
        r = await client.post("/api/turn", headers=h, json={"session_id": sid, "text": text, "origin": SOUTH_BEND})
        last = parse_sse(r.text)[-1]
        if last["type"] != "question":
            break
    assert "travel_mode" in asked and "cooking" in asked          # "Change": asked again
    state = await container.deps.sessions.load(sid)
    assert state.cooking == "none" and state.saved_ok is False
    me = (await client.get("/api/me", headers=h)).json()
    assert me["health"]["cooking"] == "none"
    assert me["health"].get("eligibility") in (["senior"], None) and me["health"].get("documents") in (["photo_id"], None)


async def test_without_the_consent_form_nothing_is_kept(client):
    """Until the person agrees to the consent form nothing is saved: not the travel answer from a chat, and not what the
    account page sends; saying no later deletes everything that was saved (only the answer itself is kept)."""
    h = {"Authorization": "Bearer ivy"}
    sid = None
    for text in ("I need food", "any day", "no preference", "no preference", "no preference"):
        r = await client.post("/api/turn", headers=h, json={"session_id": sid, "text": text, "origin": SOUTH_BEND})
        ev = parse_sse(r.text)
        sid = ev[0]["session_id"]
        if ev[-1].get("qid") == "travel_mode":
            break
    await client.post("/api/turn", headers=h, json={"session_id": sid, "text": "walking", "origin": SOUTH_BEND})
    me = (await client.get("/api/me", headers=h)).json()
    assert "travel_modes" not in me["prefs"] and not me["consents"].get("storage")
    r = await client.put("/api/me", headers=h, json={"consents": {"health": True, "history": True}, "prefs": {"travel_modes": ["drive"]},
                                                     "health": {"conditions": ["diabetes"]}, "version": me["version"] or None})
    assert r.status_code == 200 and not any(r.json()["consents"].values())
    me = (await client.get("/api/me", headers=h)).json()
    assert me["prefs"] == {} and me["health"] == {}
    await client.put("/api/me", headers=h, json={"consents": {"storage": True, "health": True}, "prefs": {"travel_modes": ["drive"]},
                                                 "health": {"conditions": ["diabetes"]}, "version": me["version"]})
    me = (await client.get("/api/me", headers=h)).json()
    assert me["consents"]["storage"] and me["prefs"]["travel_modes"] == ["drive"] and me["health"]["conditions"] == ["diabetes"]
    await client.put("/api/me", headers=h, json={"consents": {"health": True}, "health": {"conditions": ["diabetes"]}, "version": me["version"]})
    me = (await client.get("/api/me", headers=h)).json()
    assert me["prefs"] == {} and me["health"] == {} and me["consents"]["health"] is None


async def test_none_answers_are_remembered_and_the_saved_check_only_starts_a_search(client):
    """"No documents" / "None of these" are answers: the next search checks them instead of asking again. And the check
    never appears in the middle of the first search, after the travel answer was saved."""
    h = {"Authorization": "Bearer nora"}
    await client.put("/api/me", headers=h, json={"consents": {"storage": True, "health": True}})

    async def search():
        r = await client.post("/api/turn", headers=h, json={"text": "I need food", "origin": SOUTH_BEND})
        ev = parse_sse(r.text)
        sid, last, asked = ev[0]["session_id"], ev[-1], []
        for _ in range(10):
            if last.get("type") != "question":
                break
            q = last.get("qid", "")
            asked.append(q)
            text = {"saved": "Yes, still right", "travel_mode": "Walking", "cooking": "Yes, I can cook"}.get(q) or (
                "No documents; None of these" if last.get("multi") else "yes" if q.startswith("travel:") else "any day")
            r = await client.post("/api/turn", headers=h, json={"session_id": sid, "text": text, "origin": SOUTH_BEND})
            last = parse_sse(r.text)[-1]
        return asked

    first = await search()
    assert "saved" not in first and first.count("travel_mode") == 1
    me = (await client.get("/api/me", headers=h)).json()
    assert me["health"]["no_documents"] and me["health"]["no_situation"]
    second = await search()
    assert second[0] == "saved" and not any(q.endswith(":0") and "group2" in q for q in second)
    assert "travel_mode" not in second and "cooking" not in second
    # ticking a document on the account page ends the "none" answer for documents
    me = (await client.get("/api/me", headers=h)).json()
    await client.put("/api/me", headers=h, json={"consents": {"storage": True, "health": True},
                                                 "health": {**me["health"], "documents": ["photo_id"]}, "version": me["version"]})
    me = (await client.get("/api/me", headers=h)).json()
    assert "no_documents" not in me["health"] and me["health"]["no_situation"]


async def test_the_setup_answer_is_kept_even_when_nothing_may_be_saved(client):
    """The one-time setup at first sign-in is asked once: answering it with nothing ticked keeps only that it was asked."""
    h = {"Authorization": "Bearer olga"}
    r = await client.put("/api/me", headers=h, json={"consents": {"asked": True, "health": True}, "prefs": {"travel_modes": ["walk"]}})
    me = (await client.get("/api/me", headers=h)).json()
    assert me["consents"]["asked"] and not me["consents"]["storage"] and not me["consents"]["health"] and me["prefs"] == {}
    await client.put("/api/me", headers=h, json={"consents": {"asked": True, "storage": True, "health": True}, "version": me["version"]})
    me = (await client.get("/api/me", headers=h)).json()
    assert me["consents"]["asked"] and me["consents"]["storage"] and me["consents"]["health"]


async def test_every_plan_is_kept_with_when_made_and_its_day(client):
    h = {"Authorization": "Bearer ivy"}
    await chat_to_plan(client, "ivy")
    assert (await client.get("/api/plans", headers=h)).json()["plans"] == []                # no history consent: nothing kept
    await client.put("/api/me", headers=h, json={"consents": {"storage": True, "history": True}})
    sid1 = await chat_to_plan(client, "ivy")                                                # "Wednesday, I can walk in"
    sid2 = await chat_to_plan(client, "ivy")
    plans = (await client.get("/api/plans", headers=h)).json()["plans"]
    assert [p["session_id"] for p in plans] == [sid2, sid1]                                  # newest first
    p = plans[0]
    assert p["source"] == "auto" and p["created_at"] and p["made_local"]
    assert dt.date.fromisoformat(p["target_date"]).weekday() == 2                           # the Wednesday asked for
    assert 0 <= (dt.date.fromisoformat(p["target_date"]) - dt.date.fromisoformat(p["made_local"][:10])).days < 7
    assert p["plan"]["items"][0]["site"]
    v = (await client.get("/api/me", headers=h)).json()["version"]
    await client.put("/api/me", headers=h, json={"consents": {"storage": True, "history": False}, "version": v})
    assert (await client.get("/api/plans", headers=h)).json()["plans"] == []                # withdrawn: the history goes


def test_target_date_is_the_day_asked_for_else_the_day_made():
    from foodpath.app.api import target_date
    from foodpath.core.travel import TZ
    wed = dt.datetime(2026, 11, 11, 15, 0, tzinfo=TZ)
    plan = lambda sch: {"items": [{"site": {"site_id": "a"}, "program": {"schedule": sch}}]}   # noqa: E731
    assert target_date(plan({"day": "thu"}), wed) == "2026-11-12"
    assert target_date(plan({"day": "mon"}), wed) == "2026-11-16"
    assert target_date(plan({}), wed) == "2026-11-11"
    assert target_date(plan({"day": "wed"}), wed) == "2026-11-11"                          # today, after 10:00 too
    assert target_date({"items": []}, wed) == "2026-11-11"


async def test_meal_history_reads_saves_only_with_consent_and_withdrawal_deletes(client):
    h = {"Authorization": "Bearer jo"}
    r = await client.post("/api/meals/parse", headers=h, json={"text": "two eggs and toast for breakfast, a soda at lunch"})
    assert r.status_code == 200
    items = r.json()["items"]
    assert [(i["meal"], i["food"]) for i in items] == [("breakfast", "eggs"), ("breakfast", "toast"), ("lunch", "soda")]
    yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
    body = {"date": yesterday, "items": items, "source": "text"}
    assert (await client.post("/api/meals", headers=h, json=body)).status_code == 403          # no meals consent
    await client.put("/api/me", headers=h, json={"consents": {"storage": True, "meals": True}})
    items[0]["servings"] = 3
    r = await client.post("/api/meals", headers=h, json=body)
    assert r.status_code == 201 and r.json()["entry"]["items"][0]["grams"] == 150              # recomputed: 3 eggs
    future = {**body, "date": (dt.date.today() + dt.timedelta(days=3)).isoformat()}
    assert (await client.post("/api/meals", headers=h, json=future)).status_code == 422
    got = (await client.get("/api/meals", headers=h)).json()["entries"]
    assert len(got) == 1 and got[0]["date"] == yesterday and len(got[0]["items"]) == 3
    assert (await client.get("/api/meals", headers={"Authorization": "Bearer kim"})).json()["entries"] == []   # not anyone else's
    assert (await client.get("/api/meals")).status_code == 401
    v = (await client.get("/api/me", headers=h)).json()["version"]
    r = await client.put("/api/me", headers=h, json={"consents": {"storage": True, "meals": False}, "version": v})
    assert r.json()["meal_entries_deleted"] == 1
    assert (await client.get("/api/meals", headers=h)).json()["entries"] == []


async def test_meal_photo_refuses_what_is_not_a_photo(client):
    import base64
    h = {"Authorization": "Bearer lee"}
    r = await client.post("/api/meals/photo", headers=h, json={"image": base64.b64encode(b"hello world, not a jpeg").decode()})
    assert r.status_code in (400, 503)
    assert (await client.post("/api/meals/photo", headers=h, json={"image": "@@@not-base64@@@"})).status_code == 400


async def test_meal_photo_is_read_by_the_vision_model_when_one_is_set(client, container):
    import base64
    import io
    from PIL import Image
    from foodpath.adapters.vision_openrouter import VisionBudget

    class Vision:
        model, fail = "anthropic/claude-haiku-5.5", None

        async def read(self, image, media_type, **kw):
            if self.fail:
                raise self.fail
            assert media_type == "image/jpeg" and kw["name"] == "meal_photo"
            return {"items": [{"name": "banana", "amount": 1, "unit": "piece", "label_notes": ""}], "note": ""}
    container.deps.vision = Vision()
    b = io.BytesIO()
    Image.new("RGB", (32, 32)).save(b, "JPEG")
    body = {"image": "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode(), "meal": "snack"}
    h = {"Authorization": "Bearer lee"}
    r = await client.post("/api/meals/photo", headers=h, json=body)
    assert r.status_code == 200 and r.json()["how"] == "photo"
    (item,) = r.json()["items"]
    assert item["food"] == "banana" and item["meal"] == "snack" and item["code"] and item["photo_label"] == "banana"
    container.deps.vision.fail = VisionBudget("limit")
    r = await client.post("/api/meals/photo", headers=h, json=body)
    assert r.status_code == 503 and "paused for today" in r.json()["detail"]


async def test_map_filters_places_by_the_documents_you_have(client):
    ask = lambda **q: client.get("/api/sites", params={"limit": 20, **q})                 # noqa: E731
    every = (await ask()).json()["sites"]
    needs_docs = [x for x in every if [d for d in x["document_requirements"] if d not in ("none", "unknown")]]
    assert needs_docs                                                                       # the demo data has some
    none_only = (await ask(document="nothing")).json()["sites"]
    assert none_only and all(not [d for d in x["document_requirements"] if d not in ("none", "unknown")] for x in none_only)
    with_id = {x["site_id"] for x in (await ask(document="photo_id")).json()["sites"]}
    assert {x["site_id"] for x in none_only} <= with_id


async def test_a_conversation_tells_the_map_its_search_filters(client):
    sid = await chat_to_plan(client, "max")                       # "Maple County", "Wednesday, I can walk in", "no preference"
    r = await client.get(f"/api/sessions/{sid}/search", headers={"Authorization": "Bearer max"})
    assert r.status_code == 200
    got = r.json()
    assert set(got) == {"documents", "eligibility", "day", "modes", "origin"}
    assert got["day"] == "wed"
    assert (await client.get(f"/api/sessions/{sid}/search", headers={"Authorization": "Bearer someone"})).status_code == 403
    assert (await client.get(f"/api/sessions/{'0' * 32}/search")).status_code == 404
    assert (await client.get("/api/sessions/not-an-id/search")).status_code == 404


async def test_the_last_two_days_of_meals_go_to_the_food_advice_only_with_the_meals_consent(container, client):
    from foodpath.adapters.nutrition_files import load_qa
    container.deps.nutrition_qa = load_qa()
    seen, real = [], container.deps.llm

    class Spy:
        async def complete(self, req):
            seen.append(req)
            return await real.complete(req)

        def __getattr__(self, name):
            return getattr(real, name)
    container.deps.llm = Spy()
    h = {"Authorization": "Bearer mo"}
    await client.put("/api/me", headers=h, json={"consents": {"storage": True, "meals": True}})
    from foodpath.core.travel import TZ
    today = dt.datetime.now(TZ).date().isoformat()
    items = (await client.post("/api/meals/parse", headers=h, json={"text": "two slices of pizza for lunch"})).json()["items"]
    assert (await client.post("/api/meals", headers=h, json={"date": today, "items": items, "source": "text"})).status_code == 201

    def told() -> list[str]:
        return [m["content"] for r in seen if r.purpose == "nutrition_qa" for m in r.messages if m["role"] == "user"]
    await turn(client, "Can I eat bruschetta with high blood pressure?", token="mo")
    assert any("already ate the following items:\n- pizza (" in u.lower() and ", lunch, " in u for u in told())
    seen.clear()
    await turn(client, "Can I eat bruschetta with high blood pressure?")                     # a guest: no history
    assert told() and not any("already ate" in u for u in told())
    seen.clear()
    v = (await client.get("/api/me", headers=h)).json()["version"]
    await client.put("/api/me", headers=h, json={"consents": {"storage": True, "meals": False}, "version": v})
    await turn(client, "Can I eat bruschetta with high blood pressure?", token="mo")           # meal history turned off
    assert told() and not any("already ate" in u for u in told())


async def test_allergies_are_saved_with_the_health_consent_and_unknown_ones_dropped(client):
    h = {"Authorization": "Bearer dana"}
    body = {"consents": {"storage": True, "health": True},
            "health": {"allergies": ["peanuts", "unicorn", "milk"], "allergies_other": ["  strawberries ", "strawberries", ""]}}
    assert (await client.put("/api/me", headers=h, json=body)).status_code == 200
    health = (await client.get("/api/me", headers=h)).json()["health"]
    assert health["allergies"] == ["milk", "peanuts"] and health["allergies_other"] == ["strawberries"]
    # without the health consent nothing health-related is kept
    me = (await client.get("/api/me", headers=h)).json()
    body = {"consents": {"storage": True, "health": False}, "health": {"allergies": ["soy"]}, "version": me["version"]}
    assert (await client.put("/api/me", headers=h, json=body)).status_code == 200
    assert (await client.get("/api/me", headers=h)).json()["health"] == {}
