"""FastAPI app, identical on Lambda (Lambda Web Adapter, response streaming) and ECS (design 5.3, 5.5).

    POST   /api/turn            one person message in; SSE stream of status events, then question | plan | answer | error
    GET    /api/sites           search sites by category, location, schedule, intake, documents, eligibility
    GET    /api/sites/{id}
    GET    /api/me   PUT /api/me             (signed in)
    GET    /api/plans  POST /api/plans  DELETE /api/plans/{id}   (signed in)
    DELETE /api/account                      (signed in) removes the identity and every USER# record
    POST   /api/auth/login                   (AUTH=local only) username/password -> bearer token
    GET    /api/history  DELETE /api/history  DELETE /api/history/{id}   (signed in, with the history consent)
    GET    /api/admin/overview               (admin) caps, today's usage, adapters, engine config
    GET    /api/admin/users                  (admin) user ids, sign-up time, language
    GET    /api/admin/sessions/{id}          (admin) session metadata, never conversation text
    GET    /api/health    GET /api/vocabulary    GET /
    /api/cms/*                               pantry inventory CMS (foodpath/cms/routes.py), when CMS is not off

Run: uvicorn --factory foodpath.app.api:create_app"""
from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import hmac
import json
import os
import re
import secrets
import time

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from typing import Annotated

from pydantic import BaseModel, Field, field_validator

from foodpath.core.engine.guide import GuideInputs
from foodpath.core.engine.packets import Packet
from foodpath.core.engine.vocab import DOCUMENTS, ELIGIBILITY, FIELDS, HEALTH_ELIGIBILITY, canon_documents
from foodpath.core import travel as T
from foodpath.core.travel import MODES
from foodpath.core.models import (Conflict, ErrorEvent, HistoryEntry, PlanEvent, Profile, SavedPlan, SearchProgram, SessionState,
                                  StateEvent, Window, event_payload, new_session_id, new_ulid, utc_now_iso)
from foodpath.core.geo import Gazetteer, miles
from foodpath.core import allergy as AL
from foodpath.core.meals import recent as MR
from foodpath.core.turn import handle_turn

from .container import AppContainer, build
from .limits import MICRO, admit_turn, record_spend


# ----- request bodies -----
class OriginIn(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    label: str = Field(default="", max_length=200)
    precision: str = Field(default="address", pattern=r"^(gps|address|zip|town|county)$")
    map_query: str = Field(default="", max_length=200)


class TurnRequest(BaseModel):
    session_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    text: str = Field(min_length=1)
    # editing an earlier message: keep this many person messages, drop the rest of the conversation, then send `text`
    rewind_to: int | None = Field(default=None, ge=0, le=100)
    # correcting an earlier message in place: `text` replaces person message number edit_index (1-based); later ones stay
    edit_index: int | None = Field(default=None, ge=1, le=100)
    # the starting point from POST /api/location; the server re-derives its ZIP code and search area from lat/lon
    origin: OriginIn | None = None
    # the app asks for a starting point itself, and only when a food search needs one: without one, a message that
    # goes to the search gets the "start" question back (no model call); nutrition questions never need it
    ask_start: bool = False
    # the day picked in the app's calendar (YYYY-MM-DD); a past date is refused (core/visit.py)
    visit_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class LocationRequest(BaseModel):
    """Either typed text (an address, a town, a ZIP code or a county) or the phone's coordinates."""
    text: str | None = Field(default=None, min_length=1, max_length=200)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)


class Consents(BaseModel):
    asked: bool = False                 # the one-time setup at first sign-in was answered (kept whatever was chosen)
    storage: bool = False               # the consent form: keep my details on this account, for my own use only
    history: bool = False               # keep a history of finished searches
    health: bool = False                # store health status
    location: bool = False              # store home location
    meals: bool = False                 # keep a meal history (what I ate; core/meals)


class HealthStatus(BaseModel):
    conditions: list[Annotated[str, Field(max_length=64)]] = Field(default_factory=list, max_length=20)
    pregnant: bool | None = None
    disability: bool | None = None
    dietary: list[Annotated[str, Field(max_length=64)]] = Field(default_factory=list, max_length=20)
    eligibility: list[Annotated[str, Field(max_length=32)]] = Field(default_factory=list, max_length=20)   # account-page tags
    # living-situation limits for the pantry guide (no_kitchen, no_refrigeration, no_can_opener, limited_storage,
    # dental_problems): as sensitive as health, so stored the same way, only with the health consent
    living: list[Annotated[str, Field(max_length=32)]] = Field(default_factory=list, max_length=10)
    # the IDs and papers the person can bring (not having one can be sensitive, so it is kept here, encrypted)
    documents: list[Annotated[str, Field(max_length=32)]] = Field(default_factory=list, max_length=10)
    cooking: str | None = Field(default=None, pattern=r"^(cook|heat|none)$")   # can they cook or heat food (core/cooking)
    # answered "No documents" / "None of these" in a chat: kept, so the question isn't asked again (an empty list is
    # "not answered"); cleared once any document or tag is saved
    no_documents: bool | None = None
    no_situation: bool | None = None
    # food allergies (core/allergy.ALLERGENS ids) and the person's own words for others ("strawberries"): food answers
    # and the plan's pick list alert on them
    allergies: list[Annotated[str, Field(max_length=32)]] = Field(default_factory=list, max_length=12)
    allergies_other: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=AL.MAX_OTHER)

    @field_validator("allergies")
    @classmethod
    def _known_allergens(cls, v: list[str]) -> list[str]:
        return [a for a in AL.ALLERGENS if a in set(v)]

    @field_validator("allergies_other")
    @classmethod
    def _clean_other(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(" ".join(o.split()) for o in v if o.strip()))

    @field_validator("documents")
    @classmethod
    def _known_documents(cls, v: list[str]) -> list[str]:
        return sorted({d for d in v if d in DOCUMENTS})

    @field_validator("living")
    @classmethod
    def _known_living(cls, v: list[str]) -> list[str]:
        return sorted({f for f in v if f in LIVING_FLAGS})

    @field_validator("eligibility")
    @classmethod
    def _known_tags(cls, v: list[str]) -> list[str]:
        return sorted({t for t in v if t in ELIGIBILITY})    # only values the site data uses, so every tag can filter


LIVING_FLAGS = ("no_kitchen", "no_refrigeration", "no_can_opener", "limited_storage", "dental_problems")


def guide_inputs(health: dict, tags: tuple[str, ...]) -> GuideInputs:
    """Pantry-guide inputs from the consented health record: conditions, diets and living limits."""
    h = health or {}
    return GuideInputs(conditions=[str(c) for c in h.get("conditions") or []], dietary=[str(d) for d in h.get("dietary") or []],
                       living=[f for f in h.get("living") or [] if f in LIVING_FLAGS], eligibility=list(tags))


# the map's search range: how many nearest places are timed, and the fastest each mode could go (miles a minute, straight
# line) so places that cannot be in reach are not timed at all
RANGE_CANDIDATES = 40
RANGE_MILES_PER_MIN = {"walk": 0.06, "bike": 0.25, "transit": 0.5, "drive": 1.0}

LEGACY_TRANSPORT = {"walk": "walk", "bus": "transit", "car": "drive", "ride": "drive"}   # the account page's old one-choice field


def profile_modes(prefs: dict) -> tuple[str, ...]:
    """How the person can travel, saved on the account page or from their answer in a chat (prefs.travel_modes)."""
    p = prefs or {}
    saved = p.get("travel_modes")
    if not isinstance(saved, list) and p.get("transport") in LEGACY_TRANSPORT:
        saved = [LEGACY_TRANSPORT[p["transport"]]]
    return tuple(m for m in MODES if m in (saved or []))


def chat_values(state: SessionState, field: str, allowed) -> list[str] | None:
    """What the current reading of the conversation says for `field` (documents, eligibility): a list, [] for "none",
    or None when it is not known."""
    try:
        needs = Packet.from_dict(state.joint).greedy.artifact.get("needs", []) if state.joint else []
    except Exception:   # noqa: BLE001 - an unreadable packet just saves nothing
        return None
    vals = [n.get(field) for n in needs]
    if any(isinstance(v, list) for v in vals):
        return sorted({x for v in vals if isinstance(v, list) for x in v if x in allowed})
    return [] if vals and all(v == "none" for v in vals) else None


def chat_documents(state: SessionState) -> list[str]:
    return chat_values(state, "available_documents", DOCUMENTS) or []


def profile_tags(health: dict) -> tuple[str, ...]:
    """Eligibility tags saved on the account page (stored with the health consent, encrypted); the older pregnant /
    disability flags count as tags too."""
    tags = {t for t in (health or {}).get("eligibility") or [] if t in ELIGIBILITY}
    tags |= {f for f in ("pregnant", "disability") if (health or {}).get(f)}
    return tuple(sorted(tags))


class HomeLocation(BaseModel):
    county: str | None = Field(default=None, max_length=64)
    city: str | None = Field(default=None, max_length=64)
    zipcode: str | None = Field(default=None, pattern=r"^\d{5}$")


class ProfileBody(BaseModel):
    language: str = Field(default="en", max_length=16)
    consents: Consents = Field(default_factory=Consents)
    prefs: dict = Field(default_factory=dict)
    health: HealthStatus | None = None       # stored only with consents.health
    location: HomeLocation | None = None     # stored only with consents.location
    version: int | None = None               # None = create; else the version last read


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class SavePlanBody(BaseModel):
    session_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    title: str = Field(default="", max_length=120)


# ----- helpers -----
def split_health(plan: dict) -> tuple[dict, dict]:
    """Move the person's health-revealing parts out of a plan (they are stored encrypted, never shown on shared cards
    by default): eligibility values that reveal health, and a pantry guide shaped by health conditions, living
    limits or food allergies (its title, lists and basis all reveal them). The plan keeps {"kind", "private": true} in the guide's place;
    the owner gets the guide back from health["guides"][need_id]."""
    plan = json.loads(json.dumps(plan))
    health = {}
    for item in plan.get("items", []):
        elig = item.get("program", {}).get("eligibility", [])
        private = [e for e in elig if e in HEALTH_ELIGIBILITY]
        if private:
            health[item["need_id"]] = private
            item["program"]["eligibility"] = [e for e in elig if e not in HEALTH_ELIGIBILITY]
        g = item.get("guide")
        # a pick list checked against the person's allergies reveals them too
        if g and (any(g.get("basis", {}).get(k) for k in ("conditions", "living", "assumed", "not_used"))
                  or (g.get("picks") or {}).get("allergies_checked")):
            health.setdefault("guides", {})[item["need_id"]] = g
            item["guide"] = {"kind": g.get("kind"), "private": True}
    return plan, health


def answered_none(health: dict) -> dict:
    """The "none" answers stop counting once the account page saves a document or a situation tag."""
    h = dict(health or {})
    for flag, key in (("no_documents", "documents"), ("no_situation", "eligibility")):
        if h.get(key):
            h.pop(flag, None)
    return h


def merge_consents(old: dict, new: Consents, now: str) -> dict:
    """Granted consents keep the time they were first given; withdrawn ones become None."""
    return {k: (old.get(k) or now) if getattr(new, k) else None for k in Consents.model_fields}


def history_entry(plan: dict, retention_days: int) -> HistoryEntry:
    public, health = split_health(plan)
    items = public.get("items", [])
    site_ids = [i["site"]["site_id"] for i in items if i.get("site")]
    outcome = "plan" if public.get("complete") else ("partial" if site_ids else "none")
    return HistoryEntry(entry_id=new_ulid(), created_at=utc_now_iso(), expires_at=int(time.time()) + retention_days * 86400,
                        needs=[i["category"] for i in items], site_ids=site_ids, outcome=outcome,
                        filters={i["need_id"]: i["program"] for i in items}, health=health,
                        site_data_version=public.get("site_data_version", ""))


NO_DOCS_SENTINEL = "no-documents-only"      # a document no place asks for: requirements must be empty to match


def target_date(plan: dict, now: dt.datetime) -> str:
    """The day a plan is for: the day the search asked for ("tomorrow" became the next weekday), else the day it was
    made (a plan for today's weekday is for today, even after its hours). A day picked in the calendar is that date."""
    if plan.get("visit_date"):
        return plan["visit_date"]
    days = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    item = next((i for i in plan.get("items", []) if i.get("site")), (plan.get("items") or [{}])[0])
    sch = (item.get("program") or {}).get("schedule")
    day = sch.get("day") if isinstance(sch, dict) else None
    local = now.astimezone(T.TZ).date()
    return (local + dt.timedelta(days=(days.index(day) - local.weekday()) % 7 if day in days else 0)).isoformat()


def join_health(plan: dict, health: dict) -> dict:
    """split_health undone, for the owner: the pantry guides (pick lists) and health eligibility values back in place."""
    plan = json.loads(json.dumps(plan))
    for item in plan.get("items", []):
        nid = item.get("need_id")
        if nid in (health.get("guides") or {}):
            item["guide"] = health["guides"][nid]
        if isinstance(health.get(nid), list) and isinstance(item.get("program"), dict):
            item["program"]["eligibility"] = [*item["program"].get("eligibility", []), *health[nid]]
    return plan


def plan_json(p: SavedPlan, include_health: bool) -> dict:
    return {"plan_id": p.plan_id, "created_at": p.created_at, "title": p.title, "target_date": p.target_date,
            "made_local": p.made_local, "source": p.source, "session_id": p.session_id,
            "plan": join_health(p.plan, p.health) if include_health else p.plan,
            "site_data_version": p.site_data_version, **({"health": p.health} if include_health else {})}


def history_json(e: HistoryEntry, include_health: bool) -> dict:
    d = {"entry_id": e.entry_id, "created_at": e.created_at, "needs": e.needs, "site_ids": e.site_ids, "outcome": e.outcome,
         "filters": e.filters, "site_data_version": e.site_data_version}
    return {**d, "health": e.health} if include_health else d


def sse(event: str, data: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}\n\n".encode()


def create_app(container: AppContainer | None = None) -> FastAPI:
    c = container or build(os.environ)
    deps, settings = c.deps, c.settings
    docs = settings.enable_docs
    app = FastAPI(title="FoodPath API", docs_url="/docs" if docs else None, redoc_url=None,
                  openapi_url="/openapi.json" if docs else None)
    if settings.origin_verify_secret:
        # Only CloudFront knows this header value: direct calls to the Lambda function URL are refused (design D12).
        expected = settings.origin_verify_secret.encode()

        @app.middleware("http")
        async def origin_lock(request: Request, call_next):
            if not hmac.compare_digest(request.headers.get("x-origin-verify", "").encode(), expected):
                return JSONResponse({"detail": "Forbidden."}, status_code=403)
            return await call_next(request)

    @app.middleware("http")
    async def no_store(request: Request, call_next):
        response = await call_next(request)   # API responses are per-user and must never be cached by CloudFront
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    if settings.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["GET", "POST", "PUT", "DELETE"],
                           allow_headers=["Authorization", "Content-Type"])

    async def optional_user(request: Request):
        auth = request.headers.get("authorization", "")
        if not auth:
            return None
        if c.verifier is None or not auth.lower().startswith("bearer "):
            raise HTTPException(401, "Invalid token.")
        try:
            return c.verifier.verify(auth[7:].strip())
        except Exception:
            raise HTTPException(401, "Invalid token.") from None

    async def required_user(user=Depends(optional_user)):
        if user is None:
            raise HTTPException(401, "Sign in required.")
        return user

    async def caller(user=Depends(optional_user)):
        """Endpoints usable by guests, unless REQUIRE_SIGN_IN closes them to registered users only."""
        if user is None and settings.require_sign_in:
            raise HTTPException(401, "Sign in required.")
        return user

    async def admin_user(user=Depends(required_user)):
        if not getattr(user, "is_admin", False):
            raise HTTPException(403, "Admin only.")
        return user

    # ----- local sign-in -----
    @app.post("/api/auth/login")
    async def login(body: LoginBody):
        if not hasattr(c.verifier, "login"):
            raise HTTPException(404, "Password sign-in is only available in local runs; use Cognito.")
        try:
            token, user = c.verifier.login(body.username, body.password)
        except Exception:
            raise HTTPException(401, "Wrong username or password.") from None
        return {"access_token": token, "token_type": "bearer", "user_id": user.user_id, "role": user.role}

    async def remember_modes(user_id: str, travel_modes: list[str]) -> None:
        """The answer to "How will you get to the food site?", or a change to it, is kept for the next search (shown on
        the account page, where it can be changed too); a failed write never breaks the turn."""
        try:
            p = await deps.users.get_profile(user_id)
            if p is None or not p.consented("storage"):
                return
            if list(profile_modes(p.prefs)) != list(travel_modes):
                p.prefs = {**{k: v for k, v in p.prefs.items() if k != "transport"}, "travel_modes": list(travel_modes)}
                await deps.users.put_profile(p, p.version if p.created_at else None)
        except Exception:
            deps.metrics.count("profile_write_failed")

    async def remember_situation(user_id: str, state: SessionState) -> None:
        """What the person told this chat about their documents, situation and cooking is kept for the next search,
        which then only checks it ("Last time you told me: ..."); only with the health consent (stored with the health
        details, encrypted). Added to what is saved, never removed ("I don't have it with me today" is not "I don't
        have one"), except after "Change" on that check: then the new answers replace the saved ones."""
        try:
            p = await deps.users.get_profile(user_id)
            if p is None or not p.consented("health"):
                return
            replace = state.saved_ok is False
            h = dict(p.health)
            for key, field, allowed in (("documents", "available_documents", DOCUMENTS), ("eligibility", "eligibility", ELIGIBILITY)):
                said = chat_values(state, field, allowed)
                if said is None:
                    continue
                have = [] if replace else list(h.get(key) or [])
                h[key] = sorted(set(have) | set(said))
                if key == "documents":            # a utility bill or lease is saved as proof of address
                    h[key] = sorted(canon_documents(h[key]))
                flag = "no_documents" if key == "documents" else "no_situation"
                h[flag] = True if not h[key] else None      # "none" is an answer too; it's kept so it isn't asked again
                if key == "eligibility":          # the older flags follow the tags (profile_tags reads both)
                    for f in ("pregnant", "disability"):
                        h[f] = True if f in h[key] else None
            h = {k: v for k, v in h.items() if v is not None}
            asked = any(m.get("kind") == "cook" and m["role"] == "person" for m in state.messages)
            if asked and state.cooking in ("cook", "heat", "none"):
                h["cooking"] = state.cooking
            if h != p.health:
                p.health = h
                await deps.users.put_profile(p, p.version)
        except Exception:
            deps.metrics.count("profile_write_failed")

    async def record_history(user_id: str, plan: dict, session_id: str = "") -> None:
        """Signed-in users who consented get one history entry per finished search, and the plan itself, with when it
        was made and the day it is for (their plan history); failures never break the turn."""
        try:
            profile = await deps.users.get_profile(user_id)
            if profile is None or not profile.consented("history"):
                return
            await deps.history.add(user_id, history_entry(plan, settings.history_days))
            now = dt.datetime.now(T.TZ)
            public, health = split_health(plan)
            await deps.plans.put(user_id, SavedPlan(
                plan_id=new_ulid(), created_at=utc_now_iso(), plan=public, health=health,
                site_data_version=public.get("site_data_version", ""), target_date=target_date(plan, now),
                made_local=now.isoformat(timespec="seconds"), source="auto", session_id=session_id))
        except Exception:
            deps.metrics.count("history_write_failed")

    # ----- starting point (no model call) -----
    gaz = Gazetteer.default()
    INDIANA_ZIP_PREFIXES = tuple(str(n) for n in range(460, 480))

    @app.post("/api/location")
    async def location(req: LocationRequest, user=Depends(caller)):
        if req.lat is not None and req.lon is not None:
            o = c.geocoder.from_phone(req.lat, req.lon)
            if o is None:
                raise HTTPException(422, "Your location seems to be outside Indiana. This app only has places in Indiana: "
                                         "type an Indiana address, town or ZIP code instead.")
        elif req.text:
            o = await c.geocoder.resolve(req.text)
            bad_zip = gaz.unknown_zip(req.text) if o is None else None
            if bad_zip and not bad_zip.startswith(INDIANA_ZIP_PREFIXES):
                raise HTTPException(422, f"{bad_zip} is not an Indiana ZIP code. This app only has places in Indiana: "
                                         "type an Indiana address, town or ZIP code.")
            if bad_zip:
                raise HTTPException(422, f"{bad_zip} isn't an Indiana ZIP code I know. Check the digits, or type your "
                                         "town or street address instead.")
            if o is None:
                raise HTTPException(422, "I couldn't find that place in Indiana. Try a street address with a house number "
                                         "(like \"227 W Jefferson Blvd, South Bend\"), a town, or a 5-digit ZIP code.")
        else:
            raise HTTPException(422, "Send an address or your location.")
        return o.to_dict()

    def checked_origin(o: OriginIn | None) -> dict | None:
        if o is None:
            return None
        if not gaz.in_state((o.lat, o.lon)):
            raise HTTPException(422, "That starting point is outside Indiana.")
        return gaz.origin_at((o.lat, o.lon), o.label, o.precision, o.map_query).to_dict()

    # ----- /turn -----
    @app.post("/api/turn")
    async def turn(req: TurnRequest, user=Depends(caller)):
        if len(req.text) > settings.max_message_chars:
            raise HTTPException(413, "Message is too long.")
        origin = checked_origin(req.origin)
        sid = req.session_id or new_session_id()
        state = await deps.sessions.load(sid)
        owner = state.user_id if state else None
        if owner is not None and (user is None or user.user_id != owner):
            raise HTTPException(403, "This conversation belongs to another account.")
        if req.rewind_to is not None and (state is None or not state.rewind(req.rewind_to)):
            raise HTTPException(409, "That answer can no longer be changed. Please start over.")
        if req.edit_index is not None and (state is None or req.edit_index > state.person_count()):
            raise HTTPException(409, "That answer can no longer be changed. Please start over.")
        tags: tuple[str, ...] = ()
        ginputs, modes, documents, conditions, health_ok, cooking = None, (), (), (), False, None
        situation: tuple[str, ...] = ()
        eaten: tuple = ()           # the last two days' meal history, for the food advice (meals consent only)
        allergies = AL.Allergies()  # saved food allergies (health consent only)
        storage_ok = False
        lang = "en"
        if user is not None:
            try:
                prof = await deps.users.get_profile(user.user_id)
                lang = prof.language if prof is not None else lang
                if prof is not None and prof.consented("storage"):
                    storage_ok = True
                    modes = profile_modes(prof.prefs)
                if prof is not None and prof.consented("health"):
                    health_ok = True
                    tags = profile_tags(prof.health)
                    ginputs = guide_inputs(prof.health, tags)
                    documents = tuple(canon_documents(d for d in prof.health.get("documents") or [] if d in DOCUMENTS))
                    documents = documents or (("none",) if prof.health.get("no_documents") else ())
                    situation = tags or (("none",) if prof.health.get("no_situation") else ())
                    conditions = tuple(str(c) for c in prof.health.get("conditions") or [])
                    cooking = prof.health.get("cooking")
                    allergies = AL.Allergies.from_health(prof.health)
                if prof is not None and prof.consented("meals") and deps.meals is not None:
                    eaten = tuple(MR.eaten(await deps.meals.list(user.user_id, since=MR.since())))
            except Exception:              # a profile read must never block a turn; it just searches without the tags
                deps.metrics.count("profile_read_failed")
        adm = await admit_turn(deps.quota, deps.sessions, sid, settings, c.cfg)
        if not adm.ok:
            raise HTTPException(adm.status, adm.message)
        trace_id = secrets.token_hex(8)
        if state is None:
            state = SessionState.new(sid, user.user_id if user else None)
        elif state.user_id is None and user is not None:
            state.user_id = user.user_id    # a guest who signs in mid-conversation keeps it

        async def produce(queue: asyncio.Queue):
            usage: dict = {}
            expected = state.version
            try:
                async for ev in handle_turn(state, req.text.strip(), deps, adm.cfg, usage, profile_eligibility=situation,
                                            edit_index=req.edit_index, origin=origin, guide_inputs=ginputs, lang=lang,
                                            ask_start=req.ask_start, travel_modes=modes or None, profile_documents=documents,
                                            profile_conditions=conditions, cooking=cooking, eaten=eaten,
                                            allergies=allergies, visit_date=req.visit_date):
                    if isinstance(ev, StateEvent):
                        try:
                            await deps.sessions.save(ev.state, expected_version=expected)
                        except Conflict:
                            await queue.put(sse("error", {"type": "error", "code": "conflict",
                                                          "message": "This conversation changed in another window. Please reload."}))
                            return
                        continue
                    await queue.put(sse(ev.type, event_payload(ev)))
                    if isinstance(ev, PlanEvent) and user is not None:
                        await record_history(user.user_id, ev.plan.to_dict(), sid)
                answered = any(m.get("kind") == "mode" and m["role"] == "person" for m in state.messages)
                if user is not None and answered and state.travel_modes and tuple(state.travel_modes) != modes:
                    await remember_modes(user.user_id, state.travel_modes)     # answered or changed in this chat
                if user is not None and health_ok:
                    await remember_situation(user.user_id, state)
                elif user is not None and any(m.get("picks") for m in state.messages):
                    # documents or situation answered, but the account doesn't keep them: counted (no content) so a
                    # "my answers aren't saved" report can be told apart from a failed write
                    deps.metrics.count("profile_save_skipped", reason="no_storage" if not storage_ok else "no_health")
            except Exception:
                deps.metrics.count("turn_crash")
                await queue.put(sse("error", event_payload(ErrorEvent("internal", "Something went wrong. Please try again."))))
            finally:
                await deps.sessions.release_turn(sid)
                await record_spend(deps.quota, usage, settings)
                deps.metrics.count("turn_economy", 1 if adm.economy else 0)
                deps.metrics.flush()
                await queue.put(None)

        async def stream():
            yield sse("session", {"type": "session", "session_id": sid, "trace_id": trace_id})
            queue: asyncio.Queue = asyncio.Queue()
            task = asyncio.create_task(produce(queue))
            try:
                while True:
                    try:
                        item = await asyncio.wait_for(queue.get(), timeout=settings.heartbeat_s)
                    except asyncio.TimeoutError:
                        yield b": keep-alive\n\n"      # keeps CloudFront/ALB from timing out a silent origin
                        continue
                    if item is None:
                        break
                    yield item
            finally:
                if not task.done():        # client went away: let the turn finish and save; nothing more to send
                    await asyncio.shield(task)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Trace-Id": trace_id, "X-Accel-Buffering": "no"})

    # ----- sites -----
    @app.get("/api/sites")
    async def sites(category: list[str] = Query(default=[]), county: list[str] = Query(default=[]),
                    city: list[str] = Query(default=[]), zipcode: list[str] = Query(default=[]),
                    day: str | None = Query(default=None, pattern="^(mon|tue|wed|thu|fri|sat|sun)$"),
                    time_: str | None = Query(default=None, alias="time", pattern=r"^\d{2}:\d{2}$"),
                    intake: list[str] = Query(default=[]), document: list[str] = Query(default=[]),
                    eligibility: list[str] = Query(default=[]), limit: int = Query(default=10, ge=1, le=20),
                    lat: float | None = Query(default=None, ge=-90, le=90), lon: float | None = Query(default=None, ge=-180, le=180),
                    mode: list[str] = Query(default=[]), within: int | None = Query(default=None, ge=10, le=180),
                    _user=Depends(caller)):
        """With lat/lon (the starting point): nearest first, each with its straight-line distance_miles. With `within`
        minutes too: only the places that close by the fastest of `mode` (walk, bike, transit, drive; default walk and
        transit), quickest first, each with its trip (the map's search range, the same times a plan uses)."""
        schedule = {"day": day, **({"time": time_} if time_ else {})} if day else {}
        # the map's "I have none": only places that ask for no documents (a plain "none" means not asked, so no filter)
        docs = tuple(NO_DOCS_SENTINEL if d == "nothing" else d for d in document)
        program = SearchProgram(service_categories=tuple(category), schedule=schedule, counties=tuple(x.upper() for x in county),
                                cities=tuple(city), zipcodes=tuple(zipcode), intake_methods=tuple(intake),
                                available_documents=docs, eligibility=tuple(eligibility))
        near = (lat, lon) if lat is not None and lon is not None else None
        if near and within:
            return {"site_data_version": deps.sites.version(), "sites": await in_range(program, near, within, mode, schedule, limit)}
        found = deps.sites.search(program, limit=limit, near=near)

        def row(s):
            point = gaz.site_point(s) if near else None
            return {**s.to_dict(), **({"distance_miles": round(miles(near, point), 1)} if point else {})}
        return {"site_data_version": deps.sites.version(), "sites": [row(s) for s in found]}

    async def in_range(program, near, within: int, mode: list[str], schedule: dict, limit: int) -> list[dict]:
        """The nearest places that could be in reach (straight line at the fastest mode's top speed), timed, kept when
        within the minutes."""
        modes = tuple(m for m in MODES if m in mode) or ("walk", "transit")
        reach = within * max(RANGE_MILES_PER_MIN[m] for m in modes)
        rows = []
        for s in deps.sites.search(program, limit=RANGE_CANDIDATES, near=near):
            point = gaz.site_point(s)
            if point and miles(near, point) <= reach:
                rows.append((s, point))
        port = deps.travel
        depart = T.departure(schedule or None)
        points = [p for _, p in rows]
        trips = await port.trips(near, points, depart, modes) if port and points else [T.estimate(near, p, modes) for p in points]
        out = []
        for (s, point), trip in zip(rows, trips):
            took = trip.minutes_for(modes)
            if took is not None and took <= within:
                out.append((took, {**s.to_dict(), "distance_miles": round(miles(near, point), 1),
                                   "travel": {**trip.to_dict(), "modes": list(modes)}, "minutes": round(took)}))
        out.sort(key=lambda x: x[0])
        return [r for _, r in out[:limit]]

    @app.get("/api/sites/{site_id}")
    async def site(site_id: str, _user=Depends(caller)):
        s = deps.sites.get(site_id)
        if s is None:
            raise HTTPException(404, "Not found.")
        return {"site_data_version": deps.sites.version(), "site": s.to_dict()}

    @app.get("/api/vocabulary")
    async def vocabulary(_user=Depends(caller)):
        v = deps.sites.vocabulary()
        return {"categories": list(v.categories), "counties": sorted(v.counties), "fields": list(FIELDS)}

    # ----- account -----
    @app.get("/api/me")
    async def get_me(user=Depends(required_user)):
        p = await deps.users.get_profile(user.user_id) or Profile(user_id=user.user_id)
        return {"user_id": p.user_id, "role": user.role, "language": p.language, "consents": p.consents, "prefs": p.prefs,
                "health": p.health, "location": p.location, "created_at": p.created_at, "version": p.version}

    @app.put("/api/me")
    async def put_me(body: ProfileBody, user=Depends(required_user)):
        """Health and location are stored only with the matching consent; withdrawing a consent deletes that data,
        and withdrawing the history consent deletes the history. Without the storage consent (the consent form) only the
        answer to the form is kept: every other consent counts as withdrawn, so everything else saved is deleted."""
        old = await deps.users.get_profile(user.user_id)
        if not body.consents.storage:
            body = body.model_copy(update={"consents": Consents(asked=body.consents.asked), "prefs": {}, "health": None,
                                           "location": None})
        consents = merge_consents(old.consents if old else {}, body.consents, utc_now_iso())
        dump = lambda m: m.model_dump(exclude_none=True, exclude_defaults=True) if m is not None else None   # noqa: E731
        keep = lambda new, prev, ok: ((dump(new) if new is not None else prev) if ok else {})                # noqa: E731
        p = Profile(user_id=user.user_id, language=body.language, consents=consents, prefs=body.prefs,
                    health=answered_none(keep(body.health, old.health if old else {}, body.consents.health)),
                    location=keep(body.location, old.location if old else {}, body.consents.location))
        try:
            await deps.users.put_profile(p, body.version)
        except Conflict:
            raise HTTPException(409, "Your profile changed elsewhere. Reload and try again.") from None
        cleared = 0
        if not body.consents.history and old is not None and old.consents.get("history"):
            cleared = await deps.history.clear(user.user_id)
            for kept in await deps.plans.list(user.user_id, limit=1000):       # the plan history goes with it
                if kept.source == "auto":
                    await deps.plans.delete(user.user_id, kept.plan_id)
        meals_deleted = 0
        if not body.consents.meals and old is not None and old.consents.get("meals") and deps.meals is not None:
            meals_deleted = await deps.meals.clear(user.user_id)
        return {"version": p.version, "consents": consents, "history_entries_deleted": cleared, "meal_entries_deleted": meals_deleted}

    # ----- history -----
    @app.get("/api/history")
    async def list_history(user=Depends(required_user), limit: int = Query(default=20, ge=1, le=100),
                           cursor: str | None = Query(default=None, max_length=512), include_health: bool = False):
        entries, nxt = await deps.history.list(user.user_id, limit, cursor)
        return {"entries": [history_json(e, include_health) for e in entries], "next_cursor": nxt}

    @app.delete("/api/history/{entry_id}")
    async def delete_history_entry(entry_id: str, user=Depends(required_user)):
        await deps.history.delete(user.user_id, entry_id)
        return {"deleted": True, "entry_id": entry_id}

    @app.delete("/api/history")
    async def clear_history(user=Depends(required_user)):
        return {"deleted": await deps.history.clear(user.user_id)}

    @app.get("/api/plans")
    async def list_plans(user=Depends(required_user), include_health: bool = False, limit: int = Query(default=100, ge=1, le=500)):
        """Newest first: the plans the person saved and, with the history consent, every plan made for them."""
        plans = await deps.plans.list(user.user_id, limit=limit)
        return {"plans": [plan_json(p, include_health) for p in plans]}

    @app.post("/api/plans", status_code=201)
    async def save_plan(body: SavePlanBody, user=Depends(required_user)):
        state = await deps.sessions.load(body.session_id)
        if state is None or not state.latest_plan:
            raise HTTPException(404, "No plan to save in this conversation.")
        if state.user_id not in (None, user.user_id):
            raise HTTPException(403, "This conversation belongs to another account.")
        # the account's choices hold here too: nothing is kept without the storage consent (the app offers to turn it
        # on), and the health parts only with the health consent
        prof = await deps.users.get_profile(user.user_id)
        if prof is None or not prof.consents.get("storage"):
            raise HTTPException(403, "Saving is off for this account. Turn it on in Account, Privacy and saved data.")
        plan, health = split_health(state.latest_plan)
        if not prof.consented("health"):
            health = {}
        for old in await deps.plans.list(user.user_id, limit=50):       # this plan is already kept: no second copy
            if old.session_id == body.session_id and old.plan == plan:
                return {"plan_id": old.plan_id, "already": True}
        now = dt.datetime.now(T.TZ)
        saved = SavedPlan(plan_id=new_ulid(), created_at=utc_now_iso(), plan=plan, health=health,
                          site_data_version=plan.get("site_data_version", ""), title=body.title,
                          target_date=target_date(state.latest_plan, now), made_local=now.isoformat(timespec="seconds"),
                          source="saved", session_id=body.session_id)
        await deps.plans.put(user.user_id, saved)
        return {"plan_id": saved.plan_id}

    @app.delete("/api/plans/{plan_id}")
    async def delete_plan(plan_id: str, user=Depends(required_user)):
        await deps.plans.delete(user.user_id, plan_id)
        return {"deleted": True, "plan_id": plan_id}

    @app.delete("/api/account")
    async def delete_account(user=Depends(required_user)):
        await deps.users.delete_user_data(user.user_id)
        await c.delete_identity(user.user_id)
        return {"deleted": True, "user_id": user.user_id}

    # ----- admin -----
    @app.get("/api/admin/overview")
    async def admin_overview(_admin=Depends(admin_user)):
        turns = await deps.quota.add("turns:day", 0, Window.DAY)
        spent = await deps.quota.add("spend_micro_usd", 0, Window.DAY) / MICRO
        return {"today": {"turns": turns, "daily_cap": settings.daily_cap, "spend_usd": round(spent, 6),
                          "economy_mode": spent >= settings.spend_economy_usd_day, "paused": spent >= settings.spend_pause_usd_day},
                "limits": {"session_per_minute": settings.session_per_minute, "spend_economy_usd_day": settings.spend_economy_usd_day,
                           "spend_pause_usd_day": settings.spend_pause_usd_day, "max_message_chars": settings.max_message_chars},
                "adapters": c.adapters, "engine": dataclasses.asdict(c.cfg),
                "sites": {"version": deps.sites.version(), "categories": len(deps.sites.vocabulary().categories)}}

    @app.get("/api/admin/users")
    async def admin_users(_admin=Depends(admin_user), limit: int = Query(default=50, ge=1, le=200),
                          cursor: str | None = Query(default=None, max_length=1024)):
        users, nxt = await deps.users.list_users(limit, cursor)
        # ids, sign-up time and language only: never health, location or contact details
        return {"users": [{"user_id": u.user_id, "created_at": u.created_at, "language": u.language} for u in users], "next_cursor": nxt}

    @app.get("/api/sessions/{session_id}/search")
    async def session_search(session_id: str, user=Depends(caller)):
        """What this conversation established for the search, so the map can open with the same filters when no plan
        came out (nothing fit, or the service was busy): documents ([] = "none"), who the person is, the day asked
        for, how they travel and where they start. null = not known. Only the conversation's owner may read it."""
        if not re.fullmatch(r"[0-9a-f]{32}", session_id):
            raise HTTPException(404, "No such conversation.")
        st = await deps.sessions.load(session_id)
        if st is None:
            raise HTTPException(404, "No such conversation.")
        if st.user_id is not None and (user is None or user.user_id != st.user_id):
            raise HTTPException(403, "This conversation belongs to another account.")
        day = None
        try:
            needs = Packet.from_dict(st.joint).greedy.artifact.get("needs", []) if st.joint else []
        except Exception:   # noqa: BLE001 - an unreadable packet: the day is just not known
            needs = []
        programs = [f.get("arguments") or {} for f in (st.found or {}).values()]
        for sch in [n.get("schedule") for n in needs] + [p.get("schedule") for p in programs]:
            if isinstance(sch, dict) and sch.get("day") in ("mon", "tue", "wed", "thu", "fri", "sat", "sun"):
                day = sch["day"]
                break
        origin = st.origin or {}
        return {"documents": chat_values(st, "available_documents", DOCUMENTS), "eligibility": chat_values(st, "eligibility", ELIGIBILITY),
                "day": day, "modes": list(st.travel_modes) if st.travel_modes else None,
                "origin": {"lat": origin["lat"], "lon": origin["lon"]} if origin.get("lat") is not None and origin.get("lon") is not None else None}

    @app.get("/api/admin/sessions/{session_id}")
    async def admin_session(session_id: str, _admin=Depends(admin_user)):
        st = await deps.sessions.load(session_id)
        if st is None:
            raise HTTPException(404, "No such session.")
        # metadata only: conversation text and health details are never exposed, not even to admins (D18)
        return {"session_id": st.session_id, "signed_in": st.user_id is not None, "version": st.version,
                "created_at": st.created_at, "person_messages": sum(m["role"] == "person" for m in st.messages),
                "agent_turns": st.agent_turns, "model_calls": st.calls_episode, "asked": st.asked_qids,
                "repair_rounds": st.repair_rounds, "pending": (st.pending or {}).get("kind"), "done": st.done,
                "has_plan": st.latest_plan is not None}

    if c.cms is not None:
        from foodpath.cms.routes import make_router
        app.include_router(make_router(c.cms, deps.quota, deps.sites))      # its own sign-in: CMS accounts only

    if deps.meals is not None:
        from foodpath.adapters.nutrition_files import load_qa
        from .meals import make_router as meal_router
        app.include_router(meal_router(deps, required_user, lambda: deps.nutrition_qa or load_qa()))

    @app.get("/api/health")
    async def health():
        return {"ok": True, "site_data_version": deps.sites.version()}

    @app.get("/")
    async def root(_user=Depends(caller)):
        return {"service": "foodpath", "docs": "/docs" if docs else None,
                "endpoints": sorted({f"{m} {r.path}" for r in app.routes if getattr(r, "methods", None)
                                     for m in r.methods if m not in ("HEAD", "OPTIONS")})}

    return app
