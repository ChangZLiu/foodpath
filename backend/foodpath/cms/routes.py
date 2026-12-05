"""/api/cms/* — the pantry inventory CMS.

    Sign-in is the CMS's own (a separate Cognito user pool): FoodPath app tokens are refused here, and CMS tokens are
    refused by the FoodPath API. There is no sign-up: accounts are created only from an invite link that names the email.

    GET    /api/cms/me                                   who am I: admin?, my pantries, today's date for each
                                                         (403 for an account with no pantry left)
    GET    /api/cms/categories
    --- staff (assigned to the pantry) or admin ---
    GET    /api/cms/pantries/{pid}/lists                 recent lists (summaries), newest first
    GET    /api/cms/pantries/{pid}/lists/{date}          one day's list (404 if none; ?fallback=latest returns the newest)
    PUT    /api/cms/pantries/{pid}/lists/{date}          publish the day's list (replaces that day), refreshes the export
    POST   /api/cms/pantries/{pid}/photos                {content_type} -> {photo_id, upload: {url, fields}}
    POST   /api/cms/pantries/{pid}/photos/{photo}/extract  {hint?} -> suggested items (not saved)
    --- the pantry's owner, or admin ---
    PUT    /api/cms/pantries/{pid}                       name and address (only an admin changes the FoodPath site link)
    GET    /api/cms/pantries/{pid}/staff                 DELETE /api/cms/pantries/{pid}/staff/{user_id}
    GET    /api/cms/pantries/{pid}/invites  POST {role, email} -> {token, ...}  DELETE .../invites/{invite_id}
                                                         (a link has no expiry: it works until used or cancelled)
    --- admin ---
    GET    /api/cms/overview                             every CMS pantry with its last update (who is behind), plus
                                                         every FoodPath food site not set up in the CMS yet
    POST   /api/cms/pantries      DELETE /api/cms/pantries/{pid}
    GET    /api/cms/sites?q=&city=&zipcode=&state=       FoodPath food sites to link a pantry to
    --- anyone holding an invite link ---
    GET    /api/cms/invites/{token}                      the pantry, the role, the invited email, has_account
    POST   /api/cms/invites/{token}/register {password}  creates the CMS account for the invited email (no sign-in)
    POST   /api/cms/invites/{token}/accept               signed in as the invited email: adds this pantry to the account
    Either way the link then stops working.
    --- local runs only ---
    POST   /api/cms/auth/login {email, password}         stand-in for Cognito sign-in (CMS=memory)

Roles: an admin (the CMS pool's `admin` group) manages every pantry. A pantry's owner is that pantry's own admin: edits
its list, renames it, and invites staff and co-owners. Staff edit the list. Only an admin removes an owner, links a
pantry to a FoodPath site, or deletes a pantry."""
from __future__ import annotations

import datetime as dt
import hashlib
import re
import secrets
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from foodpath.core.models import Window

from . import categories as C
from .directory import EMAIL, PASSWORD_RULE, AccountExists, DirectoryError, WeakPassword, strong_enough
from .extract import ExtractionError
from .models import DATE_RE, MAX_ITEMS, InventoryItem, InventoryList, Invite, Pantry, StaffMember, new_id, utc_now
from .photos import PHOTO_ID, TYPES
from .services import CmsServices
from .zipstate import state_of
from . import schedule as S

PID = r"^p_[0-9a-f]{16}$"
TOKEN = r"^[A-Za-z0-9_-]{32}$"
NOT_CMS = "This account has no pantry to manage any more. Ask your pantry's owner or FoodPath for a new invite link."
MAX_OPEN_INVITES = 20          # per pantry
ADDS_PER_DAY = 30              # invite links an owner may create per pantry per day


class ListBody(BaseModel):
    items: list[InventoryItem] = Field(max_length=MAX_ITEMS)
    note: str = Field(default="", max_length=500)
    photo_ids: list[str] = Field(default_factory=list, max_length=20)


class PantryBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    site_id: str = Field(default="", max_length=64)
    address: str = Field(default="", max_length=200)


class InviteBody(BaseModel):
    role: str = Field(default="owner", pattern="^(owner|staff)$")
    email: str = Field(max_length=254)              # required: the account is created for exactly this address


class RegisterBody(BaseModel):
    password: str = Field(max_length=256)


class LoginBody(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)


class PhotoBody(BaseModel):
    content_type: str = Field(max_length=40)


class ExtractBody(BaseModel):
    hint: str = Field(default="", max_length=300)


def make_router(cms: CmsServices, quota, sites) -> APIRouter:
    r = APIRouter(prefix="/api/cms")
    tz = ZoneInfo(cms.tz)

    # the CMS's own accounts: a FoodPath app token fails verification here (other pool, other client id)
    async def optional_user(request: Request):
        auth = request.headers.get("authorization", "")
        if not auth:
            return None
        if cms.auth is None or not auth.lower().startswith("bearer "):
            raise HTTPException(401, "Invalid token.")
        try:
            return cms.auth.verify(auth[7:].strip())
        except Exception:
            raise HTTPException(401, "Invalid token.") from None

    async def required_user(user=Depends(optional_user)):
        if user is None:
            raise HTTPException(401, "Sign in required.")
        return user

    def today() -> dt.date:
        return dt.datetime.now(tz).date()

    def site_of(p: Pantry):
        return sites.get(p.site_id) if p.site_id else None

    def check_date(p: Pantry, date: str) -> None:
        allowed, known = S.allowed_dates(site_of(p), today())
        if date not in allowed:
            raise HTTPException(422, "Lists can only be published for days the pantry is open, from the past week to two weeks ahead."
                                if known else "Lists can be published for the past week up to two days ahead.")

    async def member(user=Depends(required_user)):
        """An admin, or someone assigned to at least one pantry (an account removed from its last pantry is refused)."""
        if not user.is_admin and not await cms.store.pantries_of(user.user_id):
            raise HTTPException(403, NOT_CMS)
        return user

    async def admin(user=Depends(required_user)):
        if not user.is_admin:
            raise HTTPException(403, "Admin only.")
        return user

    async def pantry_access(pid: str, user=Depends(required_user)) -> Pantry:
        p = await cms.store.get_pantry(pid)
        # the same 404 for "no such pantry" and "not yours", so pantry ids cannot be probed
        if p is None or not (user.is_admin or pid in await cms.store.pantries_of(user.user_id)):
            raise HTTPException(404, "No such pantry.")
        return p

    async def manager(pid: str, user=Depends(required_user)) -> Pantry:
        """The pantry, if the caller is an admin or one of its owners; the same 404 as pantry_access otherwise."""
        p = await cms.store.get_pantry(pid)
        if p is None or not (user.is_admin or await _role(pid, user.user_id) == "owner"):
            raise HTTPException(404, "No such pantry.")
        return p

    async def _role(pid: str, user_id: str) -> str | None:
        m = await cms.store.get_staff(pid, user_id)
        return m.role if m else None

    def clean_email(raw: str) -> str:
        email = raw.strip().lower()
        if not EMAIL.match(email):
            raise HTTPException(422, "Enter a valid email address.")
        return email

    def site_link(site_id: str) -> dict | None:
        s = sites.get(site_id) if site_id else None
        return _site_row(s) if s else None

    def pantry_json(p: Pantry) -> dict:
        site = site_of(p)
        return {**p.model_dump(), "site": site_link(p.site_id), "updated_today": p.last_list_date == today().isoformat(),
                "open_today": S.open_on(site, today()) if S.has_hours(site) else None}      # None: hours unknown

    # ----- everyone signed in -----
    @r.get("/me")
    async def me(user=Depends(member)):
        ids = [p.pantry_id for p in await cms.store.list_pantries()] if user.is_admin else await cms.store.pantries_of(user.user_id)
        pantries = [p for p in [await cms.store.get_pantry(i) for i in ids] if p]
        rows = []
        for p in sorted(pantries, key=lambda p: p.name.lower()):
            role = "admin" if user.is_admin else (await _role(p.pantry_id, user.user_id) or "staff")
            rows.append({**pantry_json(p), "role": role})
        return {"user_id": user.user_id, "is_admin": user.is_admin, "today": today().isoformat(), "pantries": rows}

    @r.get("/categories")
    async def cats(_user=Depends(member)):
        return {"version": C.version(), "categories": list(C.categories())}

    # ----- lists -----
    @r.get("/pantries/{pid}/lists")
    async def lists(p: Pantry = Depends(pantry_access), limit: int = Query(default=14, ge=1, le=60)):
        allowed, known = S.allowed_dates(site_of(p), today())
        return {"pantry": pantry_json(p), "lists": [x.summary() for x in await cms.store.recent_lists(p.pantry_id, limit)],
                "open_dates": allowed, "hours_known": known, "hours": S.hours_text(site_of(p))}

    @r.get("/pantries/{pid}/lists/{date}")
    async def get_list(date: str, p: Pantry = Depends(pantry_access), fallback: str = Query(default="", pattern="^(|latest)$")):
        if not _is_date(date):
            raise HTTPException(422, "Date must be YYYY-MM-DD.")
        lst = await cms.store.get_list(p.pantry_id, date)
        if lst is None and fallback == "latest":
            lst = (await cms.store.recent_lists(p.pantry_id, 1) or [None])[0]
        if lst is None:
            raise HTTPException(404, "No list for that date.")
        return {"list": lst.model_dump(), "exact": lst.date == date,
                "photos": [{"photo_id": ph, "url": cms.photos.view_url(p.pantry_id, ph)} for ph in lst.photo_ids]}

    @r.put("/pantries/{pid}/lists/{date}")
    async def put_list(date: str, body: ListBody, p: Pantry = Depends(pantry_access), user=Depends(required_user)):
        if not _is_date(date):
            raise HTTPException(422, "Date must be YYYY-MM-DD.")
        check_date(p, date)
        if any(not PHOTO_ID.match(ph) for ph in body.photo_ids):
            raise HTTPException(422, "Bad photo id.")
        now = utc_now()
        lst = InventoryList(pantry_id=p.pantry_id, date=date, items=_dedupe(body.items), note=body.note.strip(),
                            updated_at=now, updated_by=user.user_id, photo_ids=body.photo_ids)
        await cms.store.put_list(lst)
        if date >= (p.last_list_date or ""):
            p.last_list_date, p.last_updated_at = date, now
            await cms.store.put_pantry(p)
        await cms.export.publish(cms.store)
        return {"list": lst.model_dump(), "pantry": pantry_json(p)}

    # ----- photos -----
    @r.post("/pantries/{pid}/photos")
    async def new_photo(body: PhotoBody, p: Pantry = Depends(pantry_access)):
        ext = TYPES.get(body.content_type)
        if ext is None:
            raise HTTPException(415, "Photos must be JPEG, PNG or WebP.")
        photo_id = f"{new_id('ph_')}.{ext}"
        return {"photo_id": photo_id, "upload": cms.photos.upload_form(p.pantry_id, photo_id, body.content_type)}

    @r.post("/pantries/{pid}/photos/{photo_id}/extract")
    async def extract(photo_id: str, body: ExtractBody, p: Pantry = Depends(pantry_access)):
        if not PHOTO_ID.match(photo_id):
            raise HTTPException(422, "Bad photo id.")
        if not await quota.try_consume(f"cms_extract:{p.pantry_id}", cms.extract_per_day, Window.DAY):
            raise HTTPException(429, "This pantry has read its photo limit for today. Please type the remaining items in.")
        got = await cms.photos.read(p.pantry_id, photo_id)
        if got is None:
            raise HTTPException(404, "Photo not found. Upload it again.")
        try:
            return await cms.extractor.extract(got[0], got[1], body.hint)
        except ExtractionError as e:
            raise HTTPException(502, str(e)) from None

    # ----- admin -----
    def food_sites() -> list:
        return [s for s in getattr(sites, "sites", []) if "Food Assistance" in s.categories]

    @r.get("/overview")
    async def overview(_a=Depends(admin)):
        rows = []
        pantries = await cms.store.list_pantries()
        for p in pantries:
            rows.append({**pantry_json(p), "staff": len(await cms.store.list_staff(p.pantry_id))})
        linked = {p.site_id for p in pantries if p.site_id}
        # FoodPath's own food sites (211 data) that no CMS pantry stands for yet: the admin sets them up from here
        unset = sorted((s for s in food_sites() if s.site_id not in linked), key=lambda s: (s.city.lower(), s.name.lower()))
        return {"today": today().isoformat(), "pantries": rows,
                "sites": [{**_site_row(s), "phone": s.phone, "provider": getattr(s, "provider", "")} for s in unset]}

    @r.post("/pantries", status_code=201)
    async def create_pantry(body: PantryBody, _a=Depends(admin)):
        p = Pantry(pantry_id=new_id("p_"), name=body.name, site_id=await _checked_site(body.site_id), address=body.address,
                   created_at=utc_now())
        await cms.store.put_pantry(p)
        return pantry_json(p)

    @r.put("/pantries/{pid}")
    async def update_pantry(body: PantryBody, p: Pantry = Depends(manager), user=Depends(required_user)):
        # the site link decides which public FoodPath listing this pantry's food appears under: admins only
        site_id = await _checked_site(body.site_id, p.pantry_id) if user.is_admin else p.site_id
        p = p.model_copy(update={"name": body.name.strip(), "site_id": site_id, "address": body.address.strip()})
        await cms.store.put_pantry(p)
        await cms.export.publish(cms.store)      # the site link is part of the export
        return pantry_json(p)

    @r.delete("/pantries/{pid}")
    async def delete_pantry(pid: str, _a=Depends(admin)):
        await cms.store.delete_pantry(pid)
        await cms.export.publish(cms.store)
        return {"deleted": True}

    @r.get("/pantries/{pid}/staff")
    async def staff(p: Pantry = Depends(manager)):
        return {"staff": [m.model_dump() for m in await cms.store.list_staff(p.pantry_id)]}

    async def count_invite(p: Pantry, user) -> None:
        if not user.is_admin and not await quota.try_consume(f"cms_add:{p.pantry_id}", ADDS_PER_DAY, Window.DAY):
            raise HTTPException(429, "This pantry has invited a lot of people today. Try again tomorrow or ask a FoodPath administrator.")

    async def join(pid: str, user_id: str, email: str, role: str) -> StaffMember:
        current = await cms.store.get_staff(pid, user_id)
        if current and current.role == "owner":
            role = "owner"                          # inviting someone again never demotes them
        m = StaffMember(user_id=user_id, email=email or (current.email if current else ""), added_at=utc_now(), role=role)
        await cms.store.add_staff(pid, m)
        return m

    @r.delete("/pantries/{pid}/staff/{user_id}")
    async def remove_staff(user_id: str, p: Pantry = Depends(manager), user=Depends(required_user)):
        m = await cms.store.get_staff(p.pantry_id, user_id)
        if m and m.role == "owner" and not user.is_admin:
            raise HTTPException(403, "Only a FoodPath administrator can remove a pantry owner.")
        await cms.store.remove_staff(p.pantry_id, user_id)
        return {"removed": True}

    # ----- invite links -----
    def _hash(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    async def live_invite(token: str) -> Invite:
        inv = await cms.store.find_invite(_hash(token)) if re.match(TOKEN, token) else None
        if inv is None or inv.expired(utc_now()) or await cms.store.get_pantry(inv.pantry_id) is None:
            raise HTTPException(404, "This invite link is not valid any more. Ask whoever sent it for a new one.")
        return inv

    @r.get("/pantries/{pid}/invites")
    async def invites(p: Pantry = Depends(manager)):
        now = utc_now()
        return {"invites": [i.public() for i in await cms.store.list_invites(p.pantry_id) if not i.expired(now)]}

    @r.post("/pantries/{pid}/invites", status_code=201)
    async def create_invite(body: InviteBody, p: Pantry = Depends(manager), user=Depends(required_user)):
        email = clean_email(body.email)
        now = utc_now()
        open_ = await cms.store.list_invites(p.pantry_id)
        for old in open_:                        # tidy links that carry an old expiry
            if old.expired(now):
                await cms.store.delete_invite(p.pantry_id, old.invite_id)
        if sum(1 for i in open_ if not i.expired(now)) >= MAX_OPEN_INVITES:
            raise HTTPException(429, "This pantry has too many open invite links. Cancel some first.")
        await count_invite(p, user)
        token = secrets.token_urlsafe(24)
        inv = Invite(invite_id=new_id("inv_"), token_hash=_hash(token), pantry_id=p.pantry_id, role=body.role, email=email,
                     created_by=user.user_id, created_at=now)
        await cms.store.put_invite(inv)
        return {**inv.public(), "token": token}      # the only time the token is ever returned

    @r.delete("/pantries/{pid}/invites/{invite_id}")
    async def cancel_invite(invite_id: str, p: Pantry = Depends(manager)):
        await cms.store.delete_invite(p.pantry_id, invite_id)
        return {"cancelled": True}

    @r.get("/invites/{token}")
    async def preview_invite(token: str):
        inv = await live_invite(token)
        p = await cms.store.get_pantry(inv.pantry_id)
        try:
            has_account = await cms.directory.find(inv.email) is not None if inv.email else False
        except DirectoryError as e:
            raise HTTPException(502, str(e)) from None
        return {"pantry_name": p.name, "pantry_place": _place(p, site_link(p.site_id)), "role": inv.role, "email": inv.email,
                "expires_at": inv.expires_at, "has_account": has_account}

    async def claimed(inv: Invite) -> Invite:
        got = await cms.store.claim_invite(inv.token_hash)
        if got is None:
            raise HTTPException(404, "This invite link is not valid any more. Ask whoever sent it for a new one.")
        return got

    async def joined(inv: Invite, user_id: str) -> dict:
        m = await join(inv.pantry_id, user_id, inv.email, inv.role)
        p = await cms.store.get_pantry(inv.pantry_id)
        return {"pantry_id": inv.pantry_id, "pantry_name": p.name if p else "", "role": m.role, "email": inv.email}

    @r.post("/invites/{token}/register")
    async def register(token: str, body: RegisterBody):
        """Creates the CMS account for the email the invite names. Holding the link is what allows it: links are
        random, single-use, cancellable and sent to that address."""
        inv = await live_invite(token)
        if not inv.email:
            raise HTTPException(410, "This invite link is from before invites named an email. Ask for a new one.")
        if not strong_enough(body.password):
            raise HTTPException(422, PASSWORD_RULE)
        inv = await claimed(inv)
        try:
            user_id = await cms.directory.create(inv.email, body.password)
        except AccountExists:
            await cms.store.put_invite(inv)
            raise HTTPException(409, "This email already has a pantry account. Sign in to add this pantry to it.") from None
        except WeakPassword as e:
            await cms.store.put_invite(inv)
            raise HTTPException(422, str(e)) from None
        except DirectoryError as e:
            await cms.store.put_invite(inv)          # give the link back so they can retry
            raise HTTPException(502, str(e)) from None
        return {**await joined(inv, user_id), "account_created": True}

    @r.post("/invites/{token}/accept")
    async def accept_invite(token: str, user=Depends(required_user)):
        """An existing CMS account (say, the owner of another pantry) adds this pantry. Only the invited email may."""
        inv = await live_invite(token)
        if not inv.email or (await cms.directory.email_of(user.user_id)).lower() != inv.email:
            raise HTTPException(403, f"This invite is for {inv.email or 'someone else'}. Sign in with that email to accept it.")
        inv = await claimed(inv)
        return {**await joined(inv, user.user_id), "account_created": False}

    if hasattr(cms.auth, "login"):
        @r.post("/auth/login")
        async def local_login(body: LoginBody):
            try:
                return {"access_token": cms.auth.login(body.email, body.password)}
            except Exception:
                raise HTTPException(401, "Wrong email or password.") from None

    @r.get("/sites")
    async def find_sites(q: str = Query(default="", max_length=80), city: str = Query(default="", max_length=80),
                         zipcode: str = Query(default="", max_length=10), state: str = Query(default="", max_length=2),
                         _a=Depends(admin)):
        words = q.lower().split()
        rows = [s for s in food_sites() if all(w in f"{s.name} {s.city} {s.address} {s.zipcode}".lower() for w in words)
                and (not city or s.city.lower() == city.strip().lower())
                and (not zipcode or s.zipcode.startswith(zipcode.strip()))          # a prefix: "466" is the South Bend area
                and (not state or state_of(s.zipcode) == state.strip().upper())]
        rows.sort(key=lambda s: s.name.lower())
        return {"sites": [_site_row(s) for s in rows[:25]]}

    async def _checked_site(site_id: str, pantry_id: str = "") -> str:
        site_id = site_id.strip()
        if site_id and sites.get(site_id) is None:
            raise HTTPException(422, "That FoodPath site does not exist.")
        if site_id and any(p.site_id == site_id and p.pantry_id != pantry_id for p in await cms.store.list_pantries()):
            raise HTTPException(409, "Another pantry is already linked to that FoodPath site.")
        return site_id

    # ----- local runs: stand-in for the S3 presigned POST -----
    if hasattr(cms.photos, "put"):
        @r.post("/dev-upload", status_code=204)
        async def dev_upload(request: Request, _user=Depends(member)):
            form = await request.form()
            f = form.get("file")
            data = await f.read() if f is not None else b""
            cms.photos.put(str(form.get("key")), data, str(form.get("Content-Type", "image/jpeg")))

        from fastapi.responses import Response

        @r.get("/dev-photo/{pid}/{photo_id}")
        async def dev_photo(pid: str, photo_id: str):
            got = await cms.photos.read(pid, photo_id)
            if got is None:
                raise HTTPException(404, "Not found.")
            return Response(got[0], media_type=got[1])

    return r


def _place(p: Pantry, site: dict | None) -> str:
    """Where the pantry is, for the invite page: the linked FoodPath site's street and town, else what the admin typed."""
    if site:
        return ", ".join(x for x in (site["address"], site["city"], f"{site['state']} {site['zipcode']}".strip()) if x)
    return p.address


def _site_row(s) -> dict:
    return {"site_id": s.site_id, "name": s.name, "city": s.city, "address": s.address, "zipcode": s.zipcode,
            "state": state_of(s.zipcode)}


def _is_date(s: str) -> bool:
    if not re.match(DATE_RE, s):
        return False
    try:
        dt.date.fromisoformat(s)
        return True
    except ValueError:
        return False


def _dedupe(items: list[InventoryItem]) -> list[InventoryItem]:
    """FoodPath's foods (pantry_map.json) are the items themselves: a list holds each food once, under its own name,
    with what staff said about it (kinds, brands) in notes. Only "other" holds free-text items, once per name."""
    out: list[InventoryItem] = []
    food: dict[str, InventoryItem] = {}
    seen_other: set[str] = set()
    for i in items:
        if i.category == "other":
            if i.name.lower() not in seen_other:
                seen_other.add(i.name.lower())
                out.append(i)
            continue
        named = "" if i.name.lower() == C.label(i.category).lower() else i.name
        detail = ", ".join(x for x in (named, i.notes) if x and (x != named or named.lower() not in i.notes.lower()))
        if i.category in food:                     # the same food twice (two photos): one entry, details combined
            f = food[i.category]
            if detail and detail.lower() not in f.notes.lower():
                f.notes = f"{f.notes}, {detail}"[:200].strip(", ") if f.notes else detail[:200]
            f.quantity = f.quantity or i.quantity
            continue
        f = i.model_copy(update={"name": C.label(i.category), "notes": detail[:200]})
        food[i.category] = f
        out.append(f)
    return out
