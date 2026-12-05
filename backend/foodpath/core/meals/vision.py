"""What foods a meal photo shows, read by a vision model (adapters/vision_openrouter.OpenRouterVision; default
Claude Haiku 5.5 on OpenRouter). Replaces the CLIP list matcher (photo.py), which knew 147 foods, could not read a
label and took seconds on the server's CPU.

The model names each food and drink in plain English and, when it can see it, the amount ("2 slices", "1 bowl"). Those
go through the same food linking as typed meals (parse.item_for), so a photo and "two slices of pizza" give the same
item. The person still confirms every item before anything is saved; the photo itself is never kept."""
from __future__ import annotations

import io

from .parse import MAX_ITEMS, MEALS, Draft, item_for

MAX_BYTES = 1_500_000            # the app sends a ~100 KB JPEG (long side 768 px)
UNITS = ["piece", "slice", "cup", "bowl", "plate", "can", "glass", "bottle", "carton", "tbsp", "handful", "packet", "bar",
         "box", "serving"]

SYSTEM = """You look at one photo a person took of what they ate or are about to eat (a plate, a bowl, packaged food,
a drink, a fridge shelf) and list the foods and drinks in it, so they can keep a simple food diary.

For each distinct food or drink:
- name: its common English name, as a person would say it ("macaroni and cheese", "canned green beans", "orange juice",
  "cheeseburger"). One dish is one item (a sandwich, a burrito, a salad), not its ingredients. Use the package label
  when one is readable ("low sodium chicken noodle soup").
- amount and unit: only when the amount is clearly visible (2 slices of pizza, 1 bowl of cereal, 1 can of soda);
  otherwise amount 0 and unit "none". Never guess weights.
- label_notes: health facts printed on a visible label ("low sodium", "no sugar added", "whole grain"), or "".

List at most 10 items, most prominent first. Leave out plates, cutlery, condiment bottles in the background and anything
that is not food. If the photo shows no food or drink, return no items and say why in "note"; otherwise "note" is ""."""

SCHEMA = {
    "type": "object",
    "properties": {
        "items": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "amount": {"type": "number"},
                "unit": {"type": "string", "enum": [*UNITS, "none"]},
                "label_notes": {"type": "string"},
            },
            "required": ["name", "amount", "unit", "label_notes"],
            "additionalProperties": False}},
        "note": {"type": "string"},
    },
    "required": ["items", "note"],
    "additionalProperties": False,
}


class NotAnImage(ValueError):
    pass


def media_type(data: bytes) -> str:
    """The photo's type, after checking it is a photo at all (a JPEG, PNG, WebP or GIF under MAX_BYTES)."""
    from PIL import Image, UnidentifiedImageError
    if not data or len(data) > MAX_BYTES:
        raise NotAnImage("The photo is empty or too large.")
    try:
        fmt = Image.open(io.BytesIO(data)).format
    except (UnidentifiedImageError, OSError) as e:
        raise NotAnImage("That file isn't a photo we can read.") from e
    types = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp", "GIF": "image/gif"}
    if fmt not in types:
        raise NotAnImage("That file isn't a photo we can read.")
    return types[fmt]


def drafts(answer: dict, meal: str) -> list[Draft]:
    """The model's items as drafts for item_for: a sensible amount with a known unit, else one serving."""
    meal = meal if meal in MEALS else "other"
    out, seen = [], set()
    for it in answer.get("items") or []:
        name = " ".join(str(it.get("name") or "").split())[:80]
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        amount, unit = it.get("amount"), it.get("unit")
        ok = isinstance(amount, (int, float)) and 0 < amount <= 20 and unit in UNITS
        out.append(Draft(meal, name, float(amount) if ok else None, unit if ok else None, None, name))
    return out[:MAX_ITEMS]


async def identify(data: bytes, vision, kb, meal: str = "other") -> tuple[list[dict], str]:
    """(items, note): the photo's foods as meal items, linked like typed ones. Raises NotAnImage, or the vision
    client's VisionError when the photo could not be read."""
    kind = media_type(data)
    answer = await vision.read(data, kind, system=SYSTEM, text="List the foods and drinks in this photo.", schema=SCHEMA,
                               name="meal_photo", max_tokens=2000)
    notes = {" ".join(str(it.get("name") or "").split())[:80].lower(): str(it.get("label_notes") or "")[:120]
             for it in answer.get("items") or []}
    items = []
    for d in drafts(answer, meal):
        item = item_for(d, kb)
        item["photo_label"] = d.food
        if notes.get(d.food.lower()):
            item["label_notes"] = notes[d.food.lower()]
        items.append(item)
    return items, str(answer.get("note") or "")[:300]
