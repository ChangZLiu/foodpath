"""CMS HTTP contract: its own accounts (separate from FoodPath's), invite-only registration, access control between
pantries, list publishing, export, photo extraction (fake model)."""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import httpx
import pytest

from foodpath.adapters.auth_cognito import DevVerifier, InvalidToken, User
from foodpath.adapters.geocode import Geocoder
from foodpath.app.api import create_app
from foodpath.app.container import AppContainer, Settings
from foodpath.cms import services
from foodpath.cms.directory import MemoryDirectory
from foodpath.cms.extract import ExtractionError, FakeExtractor
from foodpath.core.config import EngineConfig
from tests.conftest import make_deps

def as_(uid):
    return {"Authorization": f"Bearer cms:{uid}"}


ADMIN, ALICE, BOB, CAROL = as_("boss"), as_("alice"), as_("bob"), as_("carol")
PW = "Pantry-pass1"
TODAY = dt.datetime.now(ZoneInfo("America/Indiana/Indianapolis")).date()
BEANS = {"name": "Black beans", "category": "canned_beans", "quantity": "24 cans", "notes": "low sodium"}


class CmsDev:
    """Stands in for the CMS user pool: only "cms:<user id>" tokens; a FoodPath token (DevVerifier: the bare id) fails."""

    def verify(self, token):
        if not token.startswith("cms:"):
            raise InvalidToken("not a CMS token")
        return User(user_id=token[4:], role="admin" if token == "cms:boss" else "user")


class FoodPathDev(DevVerifier):
    """FoodPath's own sign-in in these tests: refuses CMS tokens, as the real pools refuse each other's."""

    def verify(self, token):
        if token.startswith("cms:"):
            raise InvalidToken("a CMS token")
        return super().verify(token)


@pytest.fixture
def cms():
    return services.memory(auth=CmsDev(), directory=MemoryDirectory())


@pytest.fixture
async def client(sites, cms):
    c = AppContainer(deps=make_deps(sites), cfg=EngineConfig(), settings=Settings(), verifier=FoodPathDev(frozenset({"boss"})),
                     delete_identity=None, geocoder=Geocoder(services=()), cms=cms)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(c)), base_url="http://t") as cl:
        yield cl


async def invite(client, pid, headers=ADMIN, **body):
    r = await client.post(f"/api/cms/pantries/{pid}/invites", json={"email": "x@example.org", **body}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


async def enroll(client, pid, uid, role="staff", by=ADMIN):
    """The invite-link way in: register a new account, or (already has one) sign in and accept."""
    t = (await invite(client, pid, by, role=role, email=f"{uid}@example.org"))["token"]
    if (await client.get(f"/api/cms/invites/{t}")).json()["has_account"]:
        r = await client.post(f"/api/cms/invites/{t}/accept", headers=as_(uid))
    else:
        r = await client.post(f"/api/cms/invites/{t}/register", json={"password": PW})
    assert r.status_code == 200, r.text
    return r.json()


async def new_pantry(client, name="Maple Pantry", site_id=""):
    r = await client.post("/api/cms/pantries", json={"name": name, "site_id": site_id}, headers=ADMIN)
    assert r.status_code == 201, r.text
    return r.json()["pantry_id"]


async def pantry(client, name="Maple Pantry", staff="alice", site_id=""):
    pid = await new_pantry(client, name, site_id)
    await enroll(client, pid, staff)
    return pid


async def test_sign_in_required_and_admin_routes_closed_to_staff(client):
    assert (await client.get("/api/cms/me")).status_code == 401
    assert (await client.post("/api/cms/pantries", json={"name": "X"}, headers=ALICE)).status_code == 403
    assert (await client.get("/api/cms/overview", headers=ALICE)).status_code == 403


async def test_foodpath_accounts_do_not_work_in_the_cms_and_back(client):
    pid = await pantry(client, "A", "alice")
    assert (await client.get("/api/cms/me", headers=ALICE)).status_code == 200
    # the same person's FoodPath token (FoodPath's own verifier accepts it) is not a CMS token, even for an admin
    for token in ("alice", "boss"):
        assert (await client.get("/api/cms/me", headers={"Authorization": f"Bearer {token}"})).status_code == 401
        assert (await client.get("/api/me", headers={"Authorization": f"Bearer {token}"})).status_code == 200
    # and a CMS token is not a FoodPath token
    assert (await client.get("/api/me", headers=ALICE)).status_code == 401
    # there is no way to make an account without an invite, and no add-by-email
    assert (await client.post(f"/api/cms/pantries/{pid}/staff", json={"email": "z@example.org"}, headers=ADMIN)).status_code == 405
    # removed from the last pantry: refused
    await client.delete(f"/api/cms/pantries/{pid}/staff/alice", headers=ADMIN)
    assert (await client.get("/api/cms/me", headers=ALICE)).status_code == 403


async def test_staff_see_only_their_pantry(client):
    a = await pantry(client, "A", "alice")
    b = await pantry(client, "B", "bob")
    me = (await client.get("/api/cms/me", headers=ALICE)).json()
    assert [p["pantry_id"] for p in me["pantries"]] == [a] and me["today"] == TODAY.isoformat() and not me["is_admin"]
    # someone else's pantry looks exactly like a missing one
    for path in (f"/api/cms/pantries/{b}/lists", "/api/cms/pantries/p_0000000000000000/lists"):
        r = await client.get(path, headers=ALICE)
        assert r.status_code == 404 and r.json()["detail"] == "No such pantry."
    r = await client.put(f"/api/cms/pantries/{b}/lists/{TODAY}", json={"items": [BEANS]}, headers=ALICE)
    assert r.status_code == 404
    assert len((await client.get("/api/cms/me", headers=ADMIN)).json()["pantries"]) == 2


async def test_publish_list_updates_pantry_and_export(client, cms, sites):
    site = next(s for s in sites.sites if "Food Assistance" in s.categories and s.windows)
    pid = await pantry(client, site_id=site.site_id)
    day = (await client.get(f"/api/cms/pantries/{pid}/lists", headers=ALICE)).json()["open_dates"][-1]   # a day it is open
    items = [BEANS, {"name": "Apples", "category": "fresh_fruit"}, {"name": "black beans", "category": "canned_beans"},
             {"name": "Diapers", "category": "other"}]
    r = await client.put(f"/api/cms/pantries/{pid}/lists/{day}", json={"items": items, "note": "Open late Friday"}, headers=ALICE)
    assert r.status_code == 200, r.text
    lst = r.json()["list"]
    # each FoodPath food once, under its own name, with what staff said about it in notes; free text only under "other"
    assert [(i["name"], i["category"], i["notes"]) for i in lst["items"]] == [
        ("Canned beans", "canned_beans", "Black beans, low sodium"), ("Fresh fruit (apples, bananas, oranges)", "fresh_fruit", "Apples"),
        ("Diapers", "other", "")]
    assert lst["items"][0]["quantity"] == "24 cans"
    assert lst["updated_by"] == "alice" and r.json()["pantry"]["last_list_date"] == day
    snap = cms.export.latest
    entry = snap["pantries"][0]
    assert entry["site_id"] == site.site_id and entry["date"] == day
    assert entry["categories"] == ["canned_beans", "fresh_fruit"]            # "other" is not a food category
    assert "updated_by" not in entry
    got = (await client.get(f"/api/cms/pantries/{pid}/lists/{day}", headers=ALICE)).json()
    assert got["exact"] and len(got["list"]["items"]) == 3
    # two photos found the same food: one entry, details combined
    two = [{"name": "Black beans", "category": "canned_beans"}, {"name": "Pinto beans", "category": "canned_beans", "quantity": "1 case"},
           {"name": "Canned beans", "category": "canned_beans"}]
    r = await client.put(f"/api/cms/pantries/{pid}/lists/{day}", json={"items": two}, headers=ALICE)
    assert [(i["name"], i["notes"], i["quantity"]) for i in r.json()["list"]["items"]] == [("Canned beans", "Black beans, Pinto beans", "1 case")]


async def test_yesterdays_list_is_the_starting_point_today(client):
    pid = await pantry(client)
    yesterday = (TODAY - dt.timedelta(days=1)).isoformat()
    await client.put(f"/api/cms/pantries/{pid}/lists/{yesterday}", json={"items": [BEANS]}, headers=ALICE)
    assert (await client.get(f"/api/cms/pantries/{pid}/lists/{TODAY}", headers=ALICE)).status_code == 404
    r = await client.get(f"/api/cms/pantries/{pid}/lists/{TODAY}?fallback=latest", headers=ALICE)
    assert r.status_code == 200 and not r.json()["exact"] and r.json()["list"]["date"] == yesterday
    summaries = (await client.get(f"/api/cms/pantries/{pid}/lists", headers=ALICE)).json()["lists"]
    assert [s["date"] for s in summaries] == [yesterday]


async def test_validation(client):
    pid = await pantry(client)
    bad = [({"items": [{"name": "X", "category": "caviar"}]}, TODAY.isoformat()),
           ({"items": [{"name": "", "category": "pasta"}]}, TODAY.isoformat()),
           ({"items": [BEANS]}, (TODAY - dt.timedelta(days=30)).isoformat()),
           ({"items": [BEANS]}, "2026-02-30"),
           ({"items": [BEANS], "photo_ids": ["../../etc/passwd"]}, TODAY.isoformat())]
    for body, date in bad:
        assert (await client.put(f"/api/cms/pantries/{pid}/lists/{date}", json=body, headers=ALICE)).status_code == 422, (body, date)
    assert (await client.post("/api/cms/pantries", json={"name": "X", "site_id": "nope"}, headers=ADMIN)).status_code == 422
    for body in ({"email": "not-an-email"}, {"role": "owner"}):
        assert (await client.post(f"/api/cms/pantries/{pid}/invites", json=body, headers=ADMIN)).status_code == 422


async def test_photo_upload_and_extract(client, cms):
    pid = await pantry(client)
    assert (await client.post(f"/api/cms/pantries/{pid}/photos", json={"content_type": "image/gif"}, headers=ALICE)).status_code == 415
    r = await client.post(f"/api/cms/pantries/{pid}/photos", json={"content_type": "image/jpeg"}, headers=ALICE)
    photo_id, up = r.json()["photo_id"], r.json()["upload"]
    assert photo_id.startswith("ph_") and up["fields"]["key"] == f"photos/{pid}/{photo_id}"
    r = await client.post(up["url"], data=up["fields"], files={"file": ("a.jpg", b"\xff\xd8fake", "image/jpeg")}, headers=ALICE)
    assert r.status_code == 204
    r = await client.post(f"/api/cms/pantries/{pid}/photos/{photo_id}/extract", json={}, headers=ALICE)
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert {i["category"] for i in items} == {"canned_beans", "rice_grains", "fresh_fruit"} and all(i["source"] == "photo" for i in items)
    # suggestions are not saved
    assert (await client.get(f"/api/cms/pantries/{pid}/lists", headers=ALICE)).json()["lists"] == []
    # another pantry's staff cannot run extraction on this pantry's photo
    await pantry(client, "B", "bob")
    assert (await client.post(f"/api/cms/pantries/{pid}/photos/{photo_id}/extract", json={}, headers=BOB)).status_code == 404
    missing = "ph_" + "0" * 16 + ".jpg"
    assert (await client.post(f"/api/cms/pantries/{pid}/photos/{missing}/extract", json={}, headers=ALICE)).status_code == 404


async def test_extract_daily_cap_and_errors(client, cms):
    cms.extract_per_day = 1
    pid = await pantry(client)
    photo_id = (await client.post(f"/api/cms/pantries/{pid}/photos", json={"content_type": "image/png"}, headers=ALICE)).json()["photo_id"]
    cms.photos.put(f"photos/{pid}/{photo_id}", b"png", "image/png")

    class Broken(FakeExtractor):
        async def extract(self, *a, **k):
            raise ExtractionError("The photo reader is not available right now.")
    cms.extractor = Broken()
    r = await client.post(f"/api/cms/pantries/{pid}/photos/{photo_id}/extract", json={}, headers=ALICE)
    assert r.status_code == 502 and "not available" in r.json()["detail"]
    r = await client.post(f"/api/cms/pantries/{pid}/photos/{photo_id}/extract", json={}, headers=ALICE)
    assert r.status_code == 429


async def test_remove_staff_and_delete_pantry(client, cms):
    pid = await pantry(client)
    await client.put(f"/api/cms/pantries/{pid}/lists/{TODAY}", json={"items": [BEANS]}, headers=ALICE)
    staff = (await client.get(f"/api/cms/pantries/{pid}/staff", headers=ADMIN)).json()["staff"]
    assert [m["email"] for m in staff] == ["alice@example.org"]
    await client.delete(f"/api/cms/pantries/{pid}/staff/alice", headers=ADMIN)
    assert (await client.get(f"/api/cms/me", headers=ALICE)).status_code == 403
    assert (await client.delete(f"/api/cms/pantries/{pid}", headers=ADMIN)).status_code == 200
    assert cms.export.latest["pantries"] == []


async def test_site_search_for_linking(client, sites):
    site = next(s for s in sites.sites if "Food Assistance" in s.categories)
    r = await client.get("/api/cms/sites", params={"q": site.name.split()[0]}, headers=ADMIN)
    assert site.site_id in [s["site_id"] for s in r.json()["sites"]]


# ----- pantry owners and invite links -----
async def test_invited_owner_registers_with_the_named_email(client, cms, sites):
    site = next(s for s in sites.sites if "Food Assistance" in s.categories)
    pid = await new_pantry(client, "Maple Pantry", site.site_id)
    inv = await invite(client, pid, role="owner", email="Carol@Example.org")
    assert "token_hash" not in inv and len(inv["token"]) == 32 and inv["email"] == "carol@example.org"
    # the link works signed out and says exactly what it is for
    r = (await client.get(f"/api/cms/invites/{inv['token']}")).json()
    assert r["pantry_name"] == "Maple Pantry" and r["role"] == "owner" and r["email"] == "carol@example.org" and not r["has_account"]
    assert site.city in r["pantry_place"]
    assert (await client.post(f"/api/cms/invites/{inv['token']}/register", json={"password": "short"})).status_code == 422
    r = await client.post(f"/api/cms/invites/{inv['token']}/register", json={"password": PW})
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "owner" and r.json()["account_created"] and cms.directory.created == ["carol@example.org"]
    # the account signs in with the password they chose (local stand-in for Cognito)
    tok = cms.directory.login("carol@example.org", PW)
    me = (await client.get("/api/cms/me", headers={"Authorization": f"Bearer {tok}"}))
    assert me.status_code == 401        # the test app verifies with CmsDev, not the directory's tokens: proves no cross-use
    me = (await client.get("/api/cms/me", headers=CAROL)).json()
    assert [(p["pantry_id"], p["role"]) for p in me["pantries"]] == [(pid, "owner")] and not me["is_admin"]
    # single use
    for call in (client.get(f"/api/cms/invites/{inv['token']}"),
                 client.post(f"/api/cms/invites/{inv['token']}/register", json={"password": PW})):
        assert (await call).status_code == 404
    assert (await client.get(f"/api/cms/pantries/{pid}/invites", headers=ADMIN)).json()["invites"] == []


async def test_existing_account_must_sign_in_as_the_invited_email(client, cms):
    a = await pantry(client, "A", "bob")
    b = await new_pantry(client, "B")
    inv = await invite(client, b, role="owner", email="bob@example.org")
    assert (await client.get(f"/api/cms/invites/{inv['token']}")).json()["has_account"]
    # registering again for an email that has an account fails, and does not use up the link
    assert (await client.post(f"/api/cms/invites/{inv['token']}/register", json={"password": PW})).status_code == 409
    assert (await client.post(f"/api/cms/invites/{inv['token']}/accept")).status_code == 401
    await pantry(client, "C", "alice")
    r = await client.post(f"/api/cms/invites/{inv['token']}/accept", headers=ALICE)
    assert r.status_code == 403 and "bob@example.org" in r.json()["detail"]
    r = await client.post(f"/api/cms/invites/{inv['token']}/accept", headers=BOB)
    assert r.status_code == 200 and not r.json()["account_created"]
    assert [p["pantry_id"] for p in (await client.get("/api/cms/me", headers=BOB)).json()["pantries"]] == [a, b]      # by name: A, B
    # a staff invite never demotes an owner
    await enroll(client, b, "bob", "staff")
    assert (await cms.store.get_staff(b, "bob")).role == "owner"


async def test_owner_manages_their_own_pantry_only(client, cms, sites):
    pid = await new_pantry(client, "Maple")
    await enroll(client, pid, "carol", "owner")
    other = await pantry(client, "Other", "bob")
    # rename, but not re-link to a FoodPath site
    site = next(s for s in sites.sites if "Food Assistance" in s.categories)
    r = await client.put(f"/api/cms/pantries/{pid}", json={"name": "Maple Street Pantry", "site_id": site.site_id}, headers=CAROL)
    assert r.status_code == 200 and r.json()["name"] == "Maple Street Pantry" and r.json()["site_id"] == ""
    # invite staff and co-owners
    joined = await enroll(client, pid, "alice", "staff", by=CAROL)
    assert joined["role"] == "staff"
    inv = await invite(client, pid, CAROL, role="staff", email="erin@example.org")
    assert inv["created_by"] == "carol"
    assert (await client.put(f"/api/cms/pantries/{pid}/lists/{TODAY}", json={"items": [BEANS]}, headers=CAROL)).status_code == 200
    # staff cannot manage people; nobody but an admin can create, delete or see every pantry
    assert (await client.get(f"/api/cms/pantries/{pid}/staff", headers=ALICE)).status_code == 404
    assert (await client.post(f"/api/cms/pantries/{pid}/invites", json={"email": "z@example.org"}, headers=ALICE)).status_code == 404
    assert (await client.put(f"/api/cms/pantries/{pid}", json={"name": "Mine"}, headers=ALICE)).status_code == 404
    assert (await client.delete(f"/api/cms/pantries/{pid}", headers=CAROL)).status_code == 403
    assert (await client.get("/api/cms/overview", headers=CAROL)).status_code == 403
    # another pantry is invisible to this owner
    for call in (client.get(f"/api/cms/pantries/{other}/staff", headers=CAROL),
                 client.post(f"/api/cms/pantries/{other}/invites", json={"email": "z@example.org"}, headers=CAROL),
                 client.delete(f"/api/cms/pantries/{other}/staff/bob", headers=CAROL)):
        assert (await call).status_code == 404
    assert await cms.store.get_staff(other, "bob") is not None
    # owners remove staff, but only an admin removes an owner
    await enroll(client, pid, "dan", "owner", by=CAROL)
    assert (await client.delete(f"/api/cms/pantries/{pid}/staff/dan", headers=CAROL)).status_code == 403
    assert (await client.delete(f"/api/cms/pantries/{pid}/staff/alice", headers=CAROL)).status_code == 200
    assert (await client.delete(f"/api/cms/pantries/{pid}/staff/dan", headers=ADMIN)).status_code == 200
    # cancelling a link kills it
    await client.delete(f"/api/cms/pantries/{pid}/invites/{inv['invite_id']}", headers=CAROL)
    assert (await client.get(f"/api/cms/invites/{inv['token']}")).status_code == 404


async def test_links_never_expire_but_bad_old_and_deleted_ones_fail(client, cms):
    pid = await new_pantry(client, "Maple")
    fresh = await invite(client, pid, email="ann@example.org")
    assert fresh["expires_at"] == ""
    stored = next(i for i in cms.store.invites.values() if i.invite_id == fresh["invite_id"])
    stored.created_at = "2020-01-01T00:00:00Z"                  # years old and never used: still works
    assert (await client.get(f"/api/cms/invites/{fresh['token']}")).status_code == 200
    old = await invite(client, pid)                             # a link made back when links had an expiry
    next(i for i in cms.store.invites.values() if i.invite_id == old["invite_id"]).expires_at = "2000-01-01T00:00:00Z"
    for t in (old["token"], "x" * 32, "../../etc"):
        assert (await client.get(f"/api/cms/invites/{t}")).status_code == 404
    inv = await invite(client, pid)
    await client.delete(f"/api/cms/pantries/{pid}", headers=ADMIN)
    assert (await client.post(f"/api/cms/invites/{inv['token']}/register", json={"password": PW})).status_code == 404
    assert cms.directory.created == []


async def test_local_sign_in(sites):
    d = MemoryDirectory.from_env({"CMS_ADMIN_EMAIL": "Admin@Example.org", "CMS_ADMIN_PASSWORD": "secret-pass"})
    c = AppContainer(deps=make_deps(sites), cfg=EngineConfig(), settings=Settings(), verifier=DevVerifier(frozenset()),
                     delete_identity=None, geocoder=Geocoder(services=()), cms=services.memory(directory=d))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(c)), base_url="http://t") as cl:
        assert (await cl.post("/api/cms/auth/login", json={"email": "admin@example.org", "password": "nope"})).status_code == 401
        tok = (await cl.post("/api/cms/auth/login", json={"email": "admin@example.org", "password": "secret-pass"})).json()["access_token"]
        me = (await cl.get("/api/cms/me", headers={"Authorization": f"Bearer {tok}"})).json()
        assert me["is_admin"] and me["user_id"] == "admin"
        assert (await cl.get("/api/me", headers={"Authorization": f"Bearer {tok}"})).status_code == 401   # not a FoodPath token


async def test_overview_lists_every_foodpath_food_site(client, sites):
    food = [s for s in sites.sites if "Food Assistance" in s.categories]
    assert len(food) >= 2
    ov = (await client.get("/api/cms/overview", headers=ADMIN)).json()
    assert ov["pantries"] == [] and {s["site_id"] for s in ov["sites"]} == {s.site_id for s in food}
    # setting one up moves it from "sites" to "pantries"; a site can stand for only one pantry
    r = await client.post("/api/cms/pantries", json={"name": food[0].name, "site_id": food[0].site_id}, headers=ADMIN)
    assert r.status_code == 201
    ov = (await client.get("/api/cms/overview", headers=ADMIN)).json()
    assert [p["site_id"] for p in ov["pantries"]] == [food[0].site_id] and food[0].site_id not in {s["site_id"] for s in ov["sites"]}
    r = await client.post("/api/cms/pantries", json={"name": "Dup", "site_id": food[0].site_id}, headers=ADMIN)
    assert r.status_code == 409
    pid = ov["pantries"][0]["pantry_id"]
    assert (await client.put(f"/api/cms/pantries/{pid}", json={"name": "Renamed", "site_id": food[0].site_id}, headers=ADMIN)).status_code == 200


async def test_site_search_filters_by_city_zip_and_state(client, sites):
    from foodpath.cms.zipstate import state_of
    assert (state_of("46617"), state_of("10001"), state_of("02139"), state_of("73301"), state_of("abc")) == ("IN", "NY", "MA", "TX", "")
    site = next(s for s in sites.sites if "Food Assistance" in s.categories and s.zipcode and s.city)
    got = lambda **p: client.get("/api/cms/sites", params=p, headers=ADMIN)
    r = (await got(city=site.city.upper(), zipcode=site.zipcode[:3], state=state_of(site.zipcode).lower())).json()["sites"]
    assert site.site_id in [s["site_id"] for s in r] and all(s["city"].lower() == site.city.lower() for s in r)
    assert r[0]["state"] == state_of(site.zipcode) and r[0]["zipcode"]
    assert (await got(zipcode="00000")).json()["sites"] == [] and (await got(state="AK")).json()["sites"] == []
    ov = (await client.get("/api/cms/overview", headers=ADMIN)).json()
    assert all("zipcode" in s and "state" in s for s in ov["sites"])


def test_open_dates_follow_the_pantry_hours():
    from foodpath.cms import schedule as S
    from foodpath.core.models import Site
    wed = dt.date(2026, 11, 18)                                   # a Wednesday
    weekly = Site(site_id="w", name="W", categories=("Food Assistance",), windows=(("tue", 840, 1020), ("sat", 540, 660)))
    dates, known = S.allowed_dates(weekly, wed)
    assert known and all(dt.date.fromisoformat(d).weekday() in (1, 5) for d in dates)
    assert dates[0] == "2026-11-14" and dates[-1] == "2026-12-01"     # a week back, two weeks ahead
    assert S.hours_text(weekly) == ["Tue 2:00 pm–5:00 pm", "Sat 9:00 am–11:00 am"]
    monthly = Site(site_id="m", name="M", categories=("Food Assistance",), monthly=(("thu", 900, 1020, (1, 3), ()),))
    assert S.allowed_dates(monthly, wed)[0] == ["2026-11-19"]      # 3rd Thursday; the 1st of Dec (+15 days) is past the window
    assert S.allowed_dates(monthly, dt.date(2026, 11, 20))[0] == ["2026-11-19", "2026-12-03"]
    event = Site(site_id="e", name="E", categories=("Food Assistance",), dates=(("2026-11-20", 600, 720),))
    assert S.allowed_dates(event, wed)[0] == ["2026-11-20"]
    unknown, known = S.allowed_dates(Site(site_id="u", name="U", categories=()), wed)
    assert not known and unknown[0] == "2026-11-11" and unknown[-1] == "2026-11-20"
    assert S.allowed_dates(None, wed)[1] is False


async def test_publishing_is_refused_on_a_closed_day(client, sites):
    site = next(s for s in sites.sites if "Food Assistance" in s.categories and s.windows and len({w[0] for w in s.windows}) < 7)
    pid = await pantry(client, site_id=site.site_id)
    got = (await client.get(f"/api/cms/pantries/{pid}/lists", headers=ALICE)).json()
    assert got["hours_known"] and got["hours"]
    window = [(TODAY + dt.timedelta(days=n)).isoformat() for n in range(-7, 15)]
    closed = next(d for d in window if d not in got["open_dates"])
    r = await client.put(f"/api/cms/pantries/{pid}/lists/{closed}", json={"items": [BEANS]}, headers=ALICE)
    assert r.status_code == 422 and "open" in r.json()["detail"]
    r = await client.put(f"/api/cms/pantries/{pid}/lists/{got['open_dates'][0]}", json={"items": [BEANS]}, headers=ALICE)
    assert r.status_code == 200
