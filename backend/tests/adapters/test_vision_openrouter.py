"""Photos read by a vision model on OpenRouter (adapters/vision_openrouter.py): meal photos (core/meals/vision.py) and
pantry shelf photos (cms/extract.OpenRouterExtractor), against canned OpenRouter replies."""
import asyncio
import io
import json

import httpx
import pytest
from PIL import Image

from foodpath.adapters.nutrition_files import load_qa
from foodpath.adapters.vision_openrouter import OpenRouterVision, VisionBudget, VisionError
from foodpath.app.spend import SpendMeter
from foodpath.cms.extract import ExtractionError, OpenRouterExtractor
from foodpath.core.meals import vision as VI
from foodpath.core.models import Window


def jpeg() -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 120, 40)).save(b, "JPEG")
    return b.getvalue()


def reply(content: dict, cost=0.0004, status=200, finish="stop"):
    return httpx.Response(status, json={"choices": [{"message": {"content": json.dumps(content)}, "finish_reason": finish}],
                                        "usage": {"prompt_tokens": 900, "completion_tokens": 200, "cost": cost}})


def vision(handler, meter=None):
    return OpenRouterVision("test-key", meter=meter, transport=httpx.MockTransport(handler), sleep=lambda s: asyncio.sleep(0))


class Quota:
    def __init__(self):
        self.n = {}

    async def add(self, key, amount, window):
        assert window is Window.DAY
        self.n[key] = self.n.get(key, 0) + amount
        return self.n[key]


MEAL = {"items": [{"name": "Pizza", "amount": 2, "unit": "slice", "label_notes": ""},
                  {"name": "low sodium chicken noodle soup", "amount": 0, "unit": "none", "label_notes": "low sodium"},
                  {"name": "pizza", "amount": 1, "unit": "slice", "label_notes": ""}], "note": ""}


async def test_a_meal_photo_becomes_linked_items_and_its_cost_counts_in_the_daily_limit():
    seen, quota = [], Quota()

    def handle(req):
        seen.append(json.loads(req.content))
        assert req.headers["Authorization"] == "Bearer test-key"
        return reply(MEAL)
    v = vision(handle, SpendMeter(quota, pause_usd_day=10.0))
    items, note = await VI.identify(jpeg(), v, load_qa(), "lunch")
    body = seen[0]
    assert body["model"] == "anthropic/claude-haiku-5.5" and body["provider"]["data_collection"] == "deny"
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["messages"][1]["content"][0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert [i["food"] for i in items] == ["Pizza", "low sodium chicken noodle soup"]       # duplicates merged
    pizza, soup = items
    assert pizza["meal"] == "lunch" and pizza["amount"] == 2.0 and pizza["unit"] == "slice" and not pizza["approx"]
    assert soup["amount"] is None and soup["approx"] and soup["label_notes"] == "low sodium" and soup["code"]
    assert quota.n["spend_micro_usd"] == 400 and note == ""


async def test_no_photo_is_read_once_the_days_limit_is_reached():
    quota, calls = Quota(), []
    quota.n["spend_micro_usd"] = 10_000_000
    v = vision(lambda req: calls.append(1) or reply(MEAL), SpendMeter(quota, pause_usd_day=10.0))
    with pytest.raises(VisionBudget):
        await VI.identify(jpeg(), v, load_qa())
    assert calls == []


async def test_a_busy_service_is_retried_once_and_a_bad_key_is_not():
    calls = []

    def busy_then_ok(req):
        calls.append(1)
        return httpx.Response(503, json={"error": {"code": 503, "message": "busy"}}) if len(calls) == 1 else reply(MEAL)
    items, _ = await VI.identify(jpeg(), vision(busy_then_ok), load_qa())
    assert len(calls) == 2 and items
    calls.clear()

    def bad_key(req):
        calls.append(1)
        return httpx.Response(401, json={"error": {"code": 401, "message": "No auth credentials found"}})
    with pytest.raises(VisionError):
        await VI.identify(jpeg(), vision(bad_key), load_qa())
    assert len(calls) == 1


async def test_not_a_photo_is_refused_before_any_call():
    with pytest.raises(VI.NotAnImage):
        await VI.identify(b"%PDF-1.4 not an image", vision(lambda req: pytest.fail("called")), load_qa())


async def test_pantry_photos_use_the_same_reader_and_the_staff_schema():
    seen = []
    shelf = {"items": [{"name": "Black beans, canned", "category": "canned_beans", "quantity": "24 cans", "notes": "low sodium",
                        "confidence": "high"}], "photo_note": "Top shelf is blurry."}

    def handle(req):
        seen.append(json.loads(req.content))
        return reply(shelf)
    out = await OpenRouterExtractor(vision(handle)).extract(jpeg(), "image/jpeg", "back room")
    assert out["items"][0]["name"] == "Black beans, canned" and out["items"][0]["source"] == "photo"
    assert out["model"] == "anthropic/claude-haiku-5.5" and "back room" in seen[0]["messages"][1]["content"][1]["text"]
    with pytest.raises(ExtractionError, match="one shelf at a time"):
        await OpenRouterExtractor(vision(lambda req: reply(shelf, finish="length"))).extract(jpeg(), "image/jpeg")


def test_the_vision_setting_wires_meal_and_pantry_photos(monkeypatch):
    from foodpath.app.container import ConfigError, vision_reader
    from foodpath.app.container import Settings
    from foodpath.cms import services
    s = Settings.from_env({})
    assert vision_reader({}, Quota(), s) is None
    v = vision_reader({"VISION": "openrouter", "OPENROUTER_API_KEY": "k"}, Quota(), s)
    assert isinstance(v, OpenRouterVision) and v.meter.pause == s.spend_pause_usd_day
    assert isinstance(services.from_env({"CMS": "memory"}, vision=v).extractor, OpenRouterExtractor)
    with pytest.raises(ConfigError):
        vision_reader({"VISION": "bedrock"}, Quota(), s)
