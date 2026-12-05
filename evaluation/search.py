"""Web search for chat models on Bedrock (`--search exa`): Claude's own web search is not offered on Amazon Bedrock, so
the model gets a `web_search` tool through Bedrock tool use, and this module runs the searches on the Exa API, the
engine OpenRouter's web plugin used underneath.

The model decides when to search and what to search for; each search returns RESULTS results with at most CHARS
characters of page text each; at most MAX_SEARCHES searches per answer. Results are cached by query in the run folder
(search_cache.json), so every model sees the same results for the same query and a run can be repeated; every search
is logged with its query and results (purpose "tool:web_search").

The key comes from EXA_API_KEY, or a file named by EXA_API_KEY_FILE (default ~/.config/foodpath/exa.key)."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import httpx

RESULTS, CHARS, MAX_SEARCHES = 5, 3000, 6
MAX_AGE_HOURS = 24      # page text cached by Exa longer ago than this is fetched again (Exa: maxAgeHours)
TOOL = {"name": "web_search",
        "description": "Search the web. Returns the top results, each with its title, URL and page text.",
        "input_schema": {"type": "object", "properties": {"query": {"type": "string", "description": "the search query"}},
                         "required": ["query"]}}
SEARCH_NOTE = (" You can search the web with the web_search tool to find current, specific places and their hours; use "
               "it before you answer.")


def exa_key() -> str:
    if os.environ.get("EXA_API_KEY"):
        return os.environ["EXA_API_KEY"].strip()
    return Path(os.environ.get("EXA_API_KEY_FILE", "~/.config/foodpath/exa.key")).expanduser().read_text().strip()


class WebSearch:
    def __init__(self, cache_path: Path | None, log=None, key: str | None = None, max_age_hours: int = MAX_AGE_HOURS):
        self.cache_path, self.log, self.max_age_hours = cache_path, log, max_age_hours
        self.cache: dict = json.loads(cache_path.read_text()) if cache_path and cache_path.exists() else {}
        self._lock = asyncio.Lock()
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=15.0),
                                         headers={"x-api-key": key or exa_key(), "Content-Type": "application/json"})

    async def __call__(self, query: str) -> list[dict]:
        q = " ".join(str(query or "").split())[:300]
        if not q:
            return []
        if q in self.cache:
            out = self.cache[q]
        else:
            body = {"query": q, "numResults": RESULTS, "type": "auto",
                    "contents": {"text": {"maxCharacters": CHARS}, "maxAgeHours": self.max_age_hours}}
            last = None
            for attempt in range(4):
                try:
                    r = await self._client.post("https://api.exa.ai/search", json=body)
                    if r.status_code == 200:
                        out = [{"title": x.get("title") or "", "url": x.get("url") or "",
                                "published": x.get("publishedDate"), "text": (x.get("text") or "")[:CHARS]}
                               for x in (r.json().get("results") or [])[:RESULTS]]
                        break
                    last = f"HTTP {r.status_code}: {r.text[:200]}"
                    if r.status_code in (400, 401, 402, 403):
                        break
                except httpx.HTTPError as e:
                    last = type(e).__name__
                await asyncio.sleep(2 * (attempt + 1))
            else:
                out = None
            if out is None:
                if self.log:
                    self.log("tool:web_search", "exa", [{"role": "user", "content": q}], None, error=last)
                raise RuntimeError(f"web search failed: {last}")
            async with self._lock:
                self.cache[q] = out
                if self.cache_path:
                    self.cache_path.write_text(json.dumps(self.cache, ensure_ascii=False))
        if self.log:
            self.log("tool:web_search", "exa", [{"role": "user", "content": q}], out)
        return out

    async def aclose(self):
        await self._client.aclose()
