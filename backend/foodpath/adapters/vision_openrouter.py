"""Reading photos with a vision model on OpenRouter (default anthropic/claude-haiku-5.5): meal photos
(core/meals/vision.py) and pantry shelf photos (cms/extract.OpenRouterExtractor) both come through here.

* One request per photo: the image as a data URL, a system prompt, and a JSON schema the answer must follow
  (`response_format: json_schema`, strict). Reasoning effort low: reading a photo is perception, and people wait on it.
* Privacy: `data_collection: "deny"` (only providers that neither store nor train on prompts), `require_parameters`
  (only providers that honour the JSON schema). The photo is sent and forgotten here; nothing is kept.
* Spend: every call's cost (OpenRouter's own `usage.cost`, else tokens x VISION_PRICE_IN/OUT) goes into the same daily
  counter as the chat model, and no photo is read once the day's pause limit is reached (`meter`).
* Deadlines: one attempt within VISION_TIMEOUT_S (30 s), one retry on 429 / 5xx / timeouts, all within 45 s: the
  request comes through CloudFront, whose origin read timeout is 60 s.

The API key is the chat model's: OPENROUTER_API_KEY / _FILE / _SECRET_ARN (adapters/llm_openrouter.load_api_key)."""
from __future__ import annotations

import asyncio
import base64
import json
import time

import httpx

from .llm_openrouter import API_URL, RETRY_STATUS, load_api_key

DEFAULT_MODEL = "anthropic/claude-haiku-5.5"
PRICE_IN, PRICE_OUT = 0.10, 0.50          # $ per million tokens for the default model, when OpenRouter reports no cost


class VisionError(RuntimeError):
    """The photo could not be read (service down, out of budget, unreadable answer): the caller says "type it in"."""


class VisionBudget(VisionError):
    """Today's spending limit is reached."""


class OpenRouterVision:
    def __init__(self, api_key: str, model: str = DEFAULT_MODEL, *, effort: str = "low", data_collection: str = "deny",
                 price_in: float = PRICE_IN, price_out: float = PRICE_OUT, timeout_s: float = 30.0, deadline_s: float = 45.0,
                 meter=None, transport: httpx.AsyncBaseTransport | None = None, sleep=asyncio.sleep):
        self.model, self.effort, self.meter, self.sleep = model, effort, meter, sleep
        self.price_in, self.price_out, self.timeout_s, self.deadline_s = price_in, price_out, timeout_s, deadline_s
        self.provider = {"require_parameters": True, "data_collection": data_collection}
        self._client = httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(timeout_s, connect=10.0),
                                         headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json",
                                                  "X-Title": "FoodPath"})

    @classmethod
    def from_env(cls, env, meter=None) -> "OpenRouterVision":
        return cls(load_api_key(env), env.get("VISION_MODEL_ID", DEFAULT_MODEL), effort=env.get("VISION_EFFORT", "low"),
                   data_collection=env.get("OPENROUTER_DATA_COLLECTION", "deny"),
                   price_in=float(env.get("VISION_PRICE_IN_PER_M", PRICE_IN)), price_out=float(env.get("VISION_PRICE_OUT_PER_M", PRICE_OUT)),
                   timeout_s=float(env.get("VISION_TIMEOUT_S", "30")), meter=meter)

    def body(self, image: bytes, media_type: str, system: str, text: str, schema: dict, name: str, max_tokens: int) -> dict:
        url = f"data:{media_type};base64,{base64.standard_b64encode(image).decode()}"
        return {"model": self.model, "max_tokens": max_tokens, "provider": self.provider, "usage": {"include": True},
                "reasoning": {"effort": self.effort},
                "response_format": {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}},
                "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": [{"type": "image_url", "image_url": {"url": url}},
                                                          {"type": "text", "text": text}]}]}

    def cost(self, usage: dict) -> float:
        if isinstance(usage.get("cost"), (int, float)):
            return float(usage["cost"])
        return (int(usage.get("prompt_tokens", 0)) * self.price_in + int(usage.get("completion_tokens", 0)) * self.price_out) / 1e6

    async def read(self, image: bytes, media_type: str, *, system: str, text: str, schema: dict, name: str = "answer",
                   max_tokens: int = 4000) -> dict:
        """The model's JSON answer (a dict following `schema`); VisionError when there is none."""
        if self.meter is not None and not await self.meter.allow():
            raise VisionBudget("today's spending limit is reached")
        body, start, last = self.body(image, media_type, system, text, schema, name, max_tokens), time.monotonic(), None
        for attempt in range(2):
            left = self.deadline_s - (time.monotonic() - start)
            if left < 3:
                break
            try:
                r = await asyncio.wait_for(self._client.post(API_URL, json=body), min(self.timeout_s, left))
            except (asyncio.TimeoutError, httpx.TimeoutException, httpx.TransportError) as e:
                last = VisionError(f"no reply: {type(e).__name__}")
            else:
                data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
                err = data.get("error") if isinstance(data, dict) else None
                if r.status_code == 200 and not err and data.get("choices"):
                    if self.meter is not None:
                        await self.meter.record(self.cost(data.get("usage") or {}))
                    choice = data["choices"][0]
                    if choice.get("finish_reason") == "length":
                        raise VisionError("the answer was cut off")
                    try:
                        out = json.loads((choice.get("message") or {}).get("content") or "")
                    except json.JSONDecodeError:
                        raise VisionError("the answer was not JSON") from None
                    if not isinstance(out, dict):
                        raise VisionError("the answer was not a JSON object")
                    return out
                code = (err or {}).get("code", r.status_code) if isinstance(err, dict) else r.status_code
                last = VisionError(f"OpenRouter {code}: {str((err or {}).get('message', '') if isinstance(err, dict) else '')[:160]}")
                if r.status_code not in RETRY_STATUS:
                    raise last
            if attempt == 0:
                await self.sleep(1.0)
        raise last or VisionError("deadline exceeded")

    async def aclose(self) -> None:
        await self._client.aclose()
