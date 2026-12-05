"""Meal history API (core/meals), for signed-in people. Reading what someone ate (text or a photo) saves nothing:
the app shows the foods to confirm, and only POST /api/meals keeps them, with the meals consent.
    POST   /api/meals/parse   {text, meal?}            -> {items, how: "model" | "scan"}
    POST   /api/meals/photo   {image (base64), meal?}  -> {items, how: "photo"}   the photo is read in memory, never kept
    POST   /api/meals         {date, items, source}    -> {entry}                 needs the meals consent
    GET    /api/meals?days=                            -> {entries} newest day first
    DELETE /api/meals/{entry_id}"""
from __future__ import annotations

import asyncio
import base64
import binascii
import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from foodpath.core import travel as T
from foodpath.core.meals import parse as P
from foodpath.core.meals import photo as PH
from foodpath.core.meals import vision as VI
from foodpath.core.models import MealEntry, Window, new_ulid, utc_now_iso

PER_MINUTE, PER_DAY = 6, 60          # reads per person (each text read is at most one model call)
MAX_DAYS_BACK = 60


class ParseBody(BaseModel):
    text: str = Field(min_length=1, max_length=P.MAX_TEXT)
    meal: str = "other"


class PhotoBody(BaseModel):
    image: str = Field(min_length=10, max_length=2_100_000)        # base64 JPEG/PNG (a data: URL is fine); the app sends ~100 KB
    meal: str = "other"


class SaveBody(BaseModel):
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    items: list[dict] = Field(min_length=1, max_length=30)
    source: str = Field(default="text", pattern="^(text|photo)$")


def entry_json(e: MealEntry) -> dict:
    return {"entry_id": e.entry_id, "date": e.date, "created_at": e.created_at, "source": e.source, "items": e.items}


def make_router(deps, required_user, knowledge) -> APIRouter:
    """`knowledge()`: the FNDDS knowledge (nutrition_files.load_qa), loaded on first use."""
    r = APIRouter()

    async def admit(user_id: str) -> None:
        if not await deps.quota.try_consume(f"meals:min:{user_id}", PER_MINUTE, Window.MINUTE):
            raise HTTPException(429, "Please wait a moment before trying again.")
        if not await deps.quota.try_consume(f"meals:day:{user_id}", PER_DAY, Window.DAY):
            raise HTTPException(429, "That's enough meals read for today. Please try again tomorrow.")

    async def consented(user_id: str) -> bool:
        p = await deps.users.get_profile(user_id)
        return p is not None and p.consented("meals")

    @r.post("/api/meals/parse")
    async def parse(body: ParseBody, user=Depends(required_user)):
        await admit(user.user_id)
        items, how = await P.parse_text(body.text, knowledge(), deps.llm, body.meal if body.meal in P.MEALS else "other")
        deps.metrics.count("meal_parse", how=how)
        return {"items": items, "how": how}

    @r.post("/api/meals/photo")
    async def photo(body: PhotoBody, user=Depends(required_user)):
        await admit(user.user_id)
        raw = body.image.split(",", 1)[1] if body.image.startswith("data:") else body.image
        try:
            data = base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(400, "That photo couldn't be read.") from None
        if deps.vision is not None:                       # a vision model (VISION=openrouter): any food, amounts, labels
            from foodpath.adapters.vision_openrouter import VisionBudget, VisionError
            try:
                items, note = await VI.identify(data, deps.vision, knowledge(), body.meal)
            except VI.NotAnImage as e:
                raise HTTPException(400, str(e)) from None
            except VisionBudget:
                raise HTTPException(503, "Reading photos is paused for today. Please type what you ate.") from None
            except VisionError:
                raise HTTPException(503, "Reading photos isn't available right now. Please type what you ate.") from None
            deps.metrics.count("meal_photo", found=str(len(items)), how="vision")
            return {"items": items, "how": "photo", "note": note}
        try:
            found = await asyncio.to_thread(PH.identify, data)
        except PH.NotAnImage as e:
            raise HTTPException(400, str(e)) from None
        except PH.PhotoUnavailable:
            raise HTTPException(503, "Reading photos isn't available right now. Please type what you ate.") from None
        deps.metrics.count("meal_photo", found=str(len(found)))
        return {"items": P.from_photo(found, knowledge(), body.meal), "how": "photo"}

    @r.post("/api/meals", status_code=201)
    async def save(body: SaveBody, user=Depends(required_user)):
        if not await consented(user.user_id):
            raise HTTPException(403, "Turn on meal history to keep your meals.")
        today = dt.datetime.now(T.TZ).date()
        day = dt.date.fromisoformat(body.date)
        if day > today or (today - day).days > MAX_DAYS_BACK:
            raise HTTPException(422, f"Pick a day in the last {MAX_DAYS_BACK} days.")
        kb = knowledge()
        e = MealEntry(entry_id=new_ulid(), date=body.date, created_at=utc_now_iso(), source=body.source,
                      items=[P.recompute(i, kb) for i in body.items])
        await deps.meals.add(user.user_id, e)
        return {"entry": entry_json(e)}

    @r.get("/api/meals")
    async def list_meals(user=Depends(required_user), days: int = Query(default=30, ge=1, le=MAX_DAYS_BACK + 1)):
        since = (dt.datetime.now(T.TZ).date() - dt.timedelta(days=days - 1)).isoformat()
        return {"entries": [entry_json(e) for e in await deps.meals.list(user.user_id, since=since)]}

    @r.delete("/api/meals/{entry_id}")
    async def delete(entry_id: str, user=Depends(required_user)):
        await deps.meals.delete(user.user_id, entry_id)
        return {"deleted": True, "entry_id": entry_id}

    return r
