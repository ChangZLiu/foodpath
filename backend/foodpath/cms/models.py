"""CMS records. Field limits are deliberately tight: these strings end up in a public-facing recommendation."""
from __future__ import annotations

import datetime as dt
import re
import secrets

from pydantic import BaseModel, Field, field_validator

from .categories import category_ids

DATE_RE = r"^\d{4}-\d{2}-\d{2}$"
MAX_ITEMS = 300


def new_id(prefix: str = "") -> str:
    return prefix + secrets.token_hex(8)


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clean(v: str) -> str:
    return re.sub(r"\s+", " ", v or "").strip()


class InventoryItem(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    category: str = Field(max_length=40)
    quantity: str = Field(default="", max_length=40)      # free text as staff say it: "12 cans", "plenty", "2 cases"
    notes: str = Field(default="", max_length=200)        # "low sodium", "expires Friday", "limit 2 per family"
    source: str = Field(default="manual", pattern="^(manual|photo)$")

    @field_validator("name", "quantity", "notes")
    @classmethod
    def _strip(cls, v: str) -> str:
        return _clean(v)

    @field_validator("category")
    @classmethod
    def _known(cls, v: str) -> str:
        if v not in category_ids():
            raise ValueError(f"unknown category {v!r}")
        return v


class InventoryList(BaseModel):
    pantry_id: str
    date: str = Field(pattern=DATE_RE)          # the pantry's local date the list is for
    items: list[InventoryItem] = Field(default_factory=list, max_length=MAX_ITEMS)
    note: str = Field(default="", max_length=500)   # e.g. "Closed Thanksgiving week", shown to staff and exported
    updated_at: str = ""
    updated_by: str = ""                        # user id (Cognito sub), never an email
    photo_ids: list[str] = Field(default_factory=list, max_length=20)

    def summary(self) -> dict:
        return {"date": self.date, "items": len(self.items), "updated_at": self.updated_at,
                "categories": sorted({i.category for i in self.items})}


class Pantry(BaseModel):
    pantry_id: str
    name: str = Field(min_length=1, max_length=120)
    site_id: str = Field(default="", max_length=64)       # the FoodPath site this pantry is (sites file), "" = not linked yet
    address: str = Field(default="", max_length=200)
    created_at: str = ""
    last_list_date: str = ""                              # date of the most recently published list
    last_updated_at: str = ""

    @field_validator("name", "address")
    @classmethod
    def _strip(cls, v: str) -> str:
        return _clean(v)


ROLES = ("owner", "staff")


class StaffMember(BaseModel):
    user_id: str
    email: str = ""
    added_at: str = ""
    # owner: the pantry's own admin (edits the list, renames the pantry, adds and invites people); staff: edits the list
    role: str = Field(default="staff", pattern="^(owner|staff)$")


class Invite(BaseModel):
    """A single-use sign-up link for one pantry. Only the SHA-256 of the link's token is stored, so a leaked table
    does not leak working links; the token itself is shown once, to whoever created the invite."""
    invite_id: str
    token_hash: str
    pantry_id: str
    role: str = Field(pattern="^(owner|staff)$")
    email: str = ""              # "" = whoever opens the link; otherwise only this address can accept it
    created_by: str = ""
    created_at: str = ""
    expires_at: str = ""         # "" = never (invites today: valid until used or cancelled); else UTC, utc_now() format

    def expired(self, now: str) -> bool:
        return bool(self.expires_at) and self.expires_at < now

    def public(self) -> dict:
        return self.model_dump(exclude={"token_hash"})
