"""Finding food pantries a directory may lack: one web search per county (OpenRouter's web search), returning the
pantries the search finds, with the pages that list them.

These are candidates only. The join drops the ones that match places already known; the rest are new candidates,
which the enrichment step confirms (or not) from the pantries' own pages before anything is loaded. Results are cached
per county under raw/search/, so reruns cost nothing; `--refresh` searches again."""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from pathlib import Path

from ..records import RawRecord

API = "https://openrouter.ai/api/v1/chat/completions"
MODEL = "anthropic/claude-haiku-5.5"
PARALLEL = 6
PROMPT = """Search the web for every place in {county} County, {state_name} that gives free groceries to people who need
them: food pantries, food banks that serve people directly, mobile pantries, church pantries, township or community food
programs, and school or college pantries open to the public. Leave out soup kitchens and meal-only programs, pet food,
and programs in other counties.
Use only what the pages you find say. Do not guess an address or phone number; leave it empty if no page gives it.
Reply with JSON only: {{"pantries": [{{"name": "...", "address": "street", "city": "...", "zip": "", "phone": "",
"website": "", "source_url": "the page that lists it"}}]}}"""


def _key() -> str:
    path = Path(os.path.expanduser(os.environ.get("OPENROUTER_API_KEY_FILE") or "~/.config/foodpath/openrouter.key"))
    return path.read_text().strip()


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:70]


async def _county(client, county: str, state: str, state_name: str, cache: Path, refresh: bool) -> tuple[list[dict], float]:
    path = cache / f"{_slug(county)}.json"
    if path.exists() and not refresh:
        return json.loads(path.read_text())["pantries"], 0.0
    body = {"model": MODEL, "max_tokens": 8000, "temperature": 0, "reasoning": {"enabled": False},
            "plugins": [{"id": "web", "max_results": 10}],
            "messages": [{"role": "user", "content": PROMPT.format(county=county.title(), state_name=state_name)}]}
    for attempt in range(3):
        try:
            r = await client.post(API, json=body, timeout=120)
            r.raise_for_status()
            d = r.json()
            text = ((d.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            m = re.search(r"\{.*\}", text, re.S)
            pantries = [p for p in (json.loads(m.group(0)).get("pantries") if m else []) if isinstance(p, dict) and p.get("name")]
            cost = float((d.get("usage") or {}).get("cost") or 0)
            path.write_text(json.dumps({"county": county, "searched_at": time.strftime("%Y-%m-%d"), "pantries": pantries}))
            return pantries, cost
        except Exception:                      # noqa: BLE001 - busy or bad reply: try again, then give up on this county
            await asyncio.sleep(3 * (attempt + 1))
    return [], 0.0


async def _run(counties: list[str], state: str, state_name: str, cache: Path, refresh: bool):
    import httpx
    cache.mkdir(parents=True, exist_ok=True)
    sem = asyncio.Semaphore(PARALLEL)
    async with httpx.AsyncClient(headers={"Authorization": f"Bearer {_key()}", "X-Title": "FoodPath pantry discovery"}) as client:
        async def one(c):
            async with sem:
                return c, *(await _county(client, c, state, state_name, cache, refresh))
        return await asyncio.gather(*(one(c) for c in counties))


def read(counties: list[str], state: str, state_name: str, cache: Path, refresh: bool = False) -> tuple[list[RawRecord], dict]:
    results = asyncio.run(_run(sorted(set(counties)), state, state_name, cache, refresh))
    recs, seen, cost, failed = [], set(), 0.0, []
    for county, pantries, c in results:
        cost += c
        if not pantries and not (cache / f"{_slug(county)}.json").exists():
            failed.append(county)
        for p in pantries:
            name = " ".join(str(p.get("name") or "").split())[:120]
            zipcode = re.sub(r"\D", "", str(p.get("zip") or ""))[:5]
            sid = _slug(f"{name}|{zipcode or p.get('city') or county}")
            if not name or sid in seen:
                continue
            seen.add(sid)
            recs.append(RawRecord(source="search", source_id=sid, agency=name, program=name,
                                  address=str(p.get("address") or "").strip(), city=str(p.get("city") or "").strip(),
                                  state=state, zipcode=zipcode, phone=str(p.get("phone") or "").strip(),
                                  website=str(p.get("website") or "").strip(),
                                  extra={"county_searched": county, "found_on": str(p.get("source_url") or "")}))
    return recs, {"counties": len(results), "records": len(recs), "cost_usd": round(cost, 3), "failed_counties": failed}
