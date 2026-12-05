"""Photo -> suggested inventory items.

ClaudeExtractor calls Claude through Claude in Amazon Bedrock (the bedrock-mantle Messages API endpoint), signed with
the Lambda role's credentials: no API key, and the photos stay inside the AWS account's Bedrock boundary. The answer is
constrained to a JSON schema whose category field is an enum of our category ids, so every suggestion is valid input
for the editor. Suggestions are never published directly: staff review them first.

If the model declines (stop_reason "refusal", e.g. a safety-classifier false positive on a blurry photo), the client-side
refusal-fallback middleware re-runs the same request once on CMS_FALLBACK_MODEL_ID. Server-side `fallbacks` is not
available on Bedrock, so this is the documented client-side pattern."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
from typing import Protocol

from .categories import categories, category_ids

log = logging.getLogger("foodpath.cms.extract")

DEFAULT_MODEL = "anthropic.claude-opus-5-5"
DEFAULT_FALLBACK = "anthropic.claude-opus-4-8"


class ExtractionError(Exception):
    """Shown to staff as-is: say what to do next, never a stack trace."""


class Extractor(Protocol):
    async def extract(self, image: bytes, media_type: str, hint: str = "") -> dict: ...


def schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "items": {"type": "array", "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "category": {"type": "string", "enum": [c["id"] for c in categories()]},
                    "quantity": {"type": "string"},
                    "notes": {"type": "string"},
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                },
                "required": ["name", "category", "quantity", "notes", "confidence"],
                "additionalProperties": False}},
            "photo_note": {"type": "string"},
        },
        "required": ["items", "photo_note"],
        "additionalProperties": False,
    }


def system_prompt() -> str:
    cats = "\n".join(f"- {c['id']}: {c['label']}" for c in categories())
    return f"""You help food pantry staff record what food they have available today. You are given one photo taken by
staff: shelves, boxes, a delivery, a whiteboard, or a handwritten or printed list. List the distinct food items a
visitor could receive.

Categories (use the id):
{cats}

How to fill each item:
- name: what a visitor would call it, specific when the photo shows it ("Black beans, canned", "Brown rice"), with no
  brand names unless the brand is the only identification.
- category: the closest category id. Use "other" for non-food items and anything that fits no category.
- quantity: the amount if it is written or clearly countable ("12 cans", "3 cases"); a rough word ("a few", "plenty")
  when it is visible but not countable; "" when you cannot tell.
- notes: label facts that matter for health, such as "low sodium", "no sugar added", "whole grain", "contains nuts", or
  "" if none are visible.
- confidence: high when the item is clearly legible or recognizable, medium when it is likely, low when you are guessing.

Merge duplicates into one item. Do not invent items you cannot see. If the photo shows no food or is unreadable, return
no items and say why in photo_note. Otherwise photo_note is one short sentence on anything staff should double-check."""


class ClaudeExtractor:
    def __init__(self, region: str, model: str = DEFAULT_MODEL, fallback_model: str | None = DEFAULT_FALLBACK,
                 effort: str = "low", client=None):
        if client is None:
            from anthropic import AnthropicBedrockMantle, BetaRefusalFallbackMiddleware
            middleware = [BetaRefusalFallbackMiddleware([{"model": fallback_model}])] if fallback_model else None
            # 50 s per attempt: the request goes through CloudFront, whose origin read timeout is 60 s
            client = AnthropicBedrockMantle(aws_region=region, middleware=middleware, timeout=50.0, max_retries=1)
        self.client, self.model, self.effort = client, model, effort

    @classmethod
    def from_env(cls, env) -> "ClaudeExtractor":
        return cls(env.get("AWS_REGION", "us-east-1"), env.get("CMS_MODEL_ID", DEFAULT_MODEL),
                   env.get("CMS_FALLBACK_MODEL_ID", DEFAULT_FALLBACK) or None,
                   # low effort: reading labels is a perception task and staff are waiting on it; raise if quality needs it
                   env.get("CMS_EFFORT", "low"))

    def _call(self, image: bytes, media_type: str, hint: str):
        text = "List the food items in this photo."
        if hint:
            text += f"\nNote from staff: {hint[:300]}"
        return self.client.beta.messages.create(
            model=self.model, max_tokens=16000, system=system_prompt(),
            output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": schema()}},
            messages=[{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": media_type,
                                             "data": base64.standard_b64encode(image).decode()}},
                {"type": "text", "text": text}]}])

    async def extract(self, image: bytes, media_type: str, hint: str = "") -> dict:
        import anthropic
        try:
            msg = await asyncio.to_thread(self._call, image, media_type, hint)
        except anthropic.RateLimitError as e:
            raise ExtractionError("The photo reader is busy right now. Try again in a minute, or type the items in.") from e
        except anthropic.BadRequestError as e:
            log.warning("extract rejected: %s", e)
            raise ExtractionError("This photo could not be read. Try a smaller or clearer photo, or type the items in.") from e
        except (anthropic.APIStatusError, anthropic.APIConnectionError) as e:
            log.error("extract failed: %s", e)
            raise ExtractionError("The photo reader is not available right now. Type the items in, or try again later.") from e
        if msg.stop_reason == "refusal":
            raise ExtractionError("The photo reader could not process this photo. Please type the items in.")
        if msg.stop_reason == "max_tokens":
            raise ExtractionError("This photo has too many items to read at once. Try photographing one shelf at a time.")
        text = next((b.text for b in msg.content if b.type == "text"), "")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise ExtractionError("The photo reader gave an unreadable answer. Please try again.") from e
        return clean(data, getattr(msg, "model", self.model))


def clean(data: dict, model: str) -> dict:
    """Defensive pass over the model output: known categories only, trimmed strings, duplicates merged by name."""
    ok, seen = category_ids(), set()
    items = []
    for it in data.get("items", []):
        name = " ".join(str(it.get("name", "")).split())[:120]
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        items.append({"name": name, "category": it.get("category") if it.get("category") in ok else "other",
                      "quantity": " ".join(str(it.get("quantity", "")).split())[:40],
                      "notes": " ".join(str(it.get("notes", "")).split())[:200],
                      "confidence": it.get("confidence") if it.get("confidence") in ("high", "medium", "low") else "low",
                      "source": "photo"})
    return {"items": items, "photo_note": str(data.get("photo_note", ""))[:300], "model": model}


class OpenRouterExtractor:
    """The same prompt and schema, read by the shared vision model on OpenRouter (adapters/vision_openrouter; default
    Claude Haiku 5.5): for deployments without Amazon Bedrock. Its cost counts in the app's daily spend limit."""

    def __init__(self, vision):
        self.vision = vision

    async def extract(self, image: bytes, media_type: str, hint: str = "") -> dict:
        from foodpath.adapters.vision_openrouter import VisionBudget, VisionError
        text = "List the food items in this photo."
        if hint:
            text += f"\nNote from staff: {hint[:300]}"
        try:
            data = await self.vision.read(image, media_type, system=system_prompt(), text=text, schema=schema(),
                                          name="pantry_items", max_tokens=8000)
        except VisionBudget as e:
            raise ExtractionError("The photo reader is paused for today. Type the items in, or try again tomorrow.") from e
        except VisionError as e:
            log.error("extract failed: %s", e)
            if "cut off" in str(e):
                raise ExtractionError("This photo has too many items to read at once. Try photographing one shelf at a time.") from e
            raise ExtractionError("The photo reader is not available right now. Type the items in, or try again later.") from e
        return clean(data, self.vision.model)


class FakeExtractor:
    """Tests and local runs: deterministic suggestions, no model call."""

    def __init__(self, items: list[dict] | None = None):
        self.items = items if items is not None else [
            {"name": "Black beans, canned", "category": "canned_beans", "quantity": "24 cans", "notes": "low sodium", "confidence": "high"},
            {"name": "Brown rice", "category": "rice_grains", "quantity": "2 cases", "notes": "", "confidence": "medium"},
            {"name": "Apples", "category": "fresh_fruit", "quantity": "plenty", "notes": "", "confidence": "high"}]
        self.calls = 0

    async def extract(self, image: bytes, media_type: str, hint: str = "") -> dict:
        self.calls += 1
        return clean({"items": self.items, "photo_note": "Fake extractor: sample items."}, "fake")
