"""Step 2a of the statewide enrichment (ingestion/statewide.py): find and save each pantry's web pages, for reading.

For every pantry in the given batches: a few web searches through OpenRouter's web search (the model only returns the
URLs it found), plus the website on file; each page is downloaded and its text saved under
pages/<site_id>/NN.txt (first line: the URL), with pages/<site_id>/index.json listing what was found. The pages are
then read from disk (READ_BRIEF.md) into results/<batch>.json, so reading needs no web access at all.

Read-only: plain GETs, at most MAX_PAGES pages kept per pantry, each page given PAGE_TIMEOUT_S and MAX_BYTES. PDFs are read as text (pypdf);
pages that need signing in (Facebook, Instagram) are listed but not read. A pantry that already has an index is skipped, so
a stopped run picks up where it left off.

    python -m foodpath.ingestion.pantry_pages data/research/indiana b012-dekalb b013-delaware [--all-todo]

The OpenRouter key is read from the file named by OPENROUTER_API_KEY_FILE (default ~/.config/foodpath/openrouter.key);
it is never printed. Each run prints and appends its cost (OpenRouter's own usage figures) to pages/costs.jsonl.
"""
from __future__ import annotations

import argparse
import asyncio
import html
import json
import os
import re
import sys
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

import httpx

API = "https://openrouter.ai/api/v1/chat/completions"
MODEL = "anthropic/claude-haiku-5.5"
MAX_PAGES = 6
MAX_CHARS = 30_000
PARALLEL = 8
SKIP_HOSTS = re.compile(r"(^|\.)(facebook|instagram|x|twitter|tiktok|youtube|linkedin)\.com$", re.I)
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"
SEARCH_PROMPT = """Search the web for this food pantry in {state_name} and list the pages most likely to state {what}.
Prefer the pantry's own website or page, then its church or organization, the regional food bank's pantry page, the
city or county resource guide, and local news. Skip pages about a different pantry with a similar name.

Pantry: {name}
Address: {address}, {city}, {state} {zip} ({county} County)
Phone: {phone}

Reply with JSON only: {{"urls": ["https://...", ...]}} (at most 5)."""
QUERIES = (
    ("hours", "when it hands out food (days and times) and what documents or ID people must bring"),
    ("foods", "what food it hands out, or failing that, what food it asks donors for (a donation wishlist)"),
)


class _Text(HTMLParser):
    """Visible text of a page: no scripts, styles or navigation chrome; block tags become line breaks."""
    SKIP = {"script", "style", "noscript", "svg", "head", "template"}
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "td", "th", "table", "ul", "ol"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self._skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.out.append(data)


def page_text(raw: str) -> str:
    p = _Text()
    try:
        p.feed(raw)
    except Exception:                                   # noqa: BLE001 - broken markup: keep what was read
        pass
    lines = [" ".join(html.unescape(l).split()) for l in "".join(p.out).splitlines()]
    return "\n".join(l for l in lines if l)[:MAX_CHARS]


def pdf_text(data: bytes) -> str:
    """A PDF's text (resource guides, food bank pantry lists); "" when it has none (a scan) or can't be read."""
    try:
        import io

        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        text = "\n".join((pg.extract_text() or "") for pg in reader.pages[:40])
    except Exception:                                   # noqa: BLE001
        return ""
    lines = [" ".join(l.split()) for l in text.splitlines()]
    return "\n".join(l for l in lines if l)[:MAX_CHARS * 4]     # guides are long: keep more


def _state_name(code: str) -> str:
    from foodpath.ingestion.states.config import STATES
    return STATES[code].name if code in STATES else code


def _key() -> str:
    path = Path(os.path.expanduser(os.environ.get("OPENROUTER_API_KEY_FILE") or "~/.config/foodpath/openrouter.key"))
    return path.read_text().strip()


async def search(client: httpx.AsyncClient, pantry: dict, what: str) -> tuple[list[str], float]:
    """(URLs the search found, cost in USD)."""
    body = {"model": MODEL, "max_tokens": 1500, "temperature": 0, "plugins": [{"id": "web", "max_results": 5}],
            "reasoning": {"enabled": False},
            "messages": [{"role": "user", "content": SEARCH_PROMPT.format(
                what=what, state=pantry.get("state") or "IN", state_name=_state_name(pantry.get("state") or "IN"),
                **{k: pantry.get(k) or "" for k in ("name", "address", "city", "zip", "county", "phone")})}]}
    r = await client.post(API, json=body, timeout=90)
    r.raise_for_status()
    d = r.json()
    msg = (d.get("choices") or [{}])[0].get("message") or {}
    urls = [a["url_citation"]["url"] for a in msg.get("annotations") or [] if a.get("type") == "url_citation"]
    m = re.search(r"\{.*\}", msg.get("content") or "", re.S)
    try:
        urls = [u for u in json.loads(m.group(0)).get("urls") or [] if isinstance(u, str)] + urls if m else urls
    except ValueError:
        pass
    urls += re.findall(r"https?://[^\s\"'<>)\]]+", msg.get("content") or "")
    return list(dict.fromkeys(u.rstrip(".,") for u in urls if u.startswith("http"))), float((d.get("usage") or {}).get("cost") or 0)


PAGE_TIMEOUT_S = 20
MAX_BYTES = 15_000_000


async def _get(client: httpx.AsyncClient, url: str) -> tuple[int, str, bytes]:
    """(status, content type, body), stopping at MAX_BYTES."""
    async with client.stream("GET", url, timeout=20, follow_redirects=True, headers={"User-Agent": UA}) as r:
        chunks, size = [], 0
        async for chunk in r.aiter_bytes():
            chunks.append(chunk)
            size += len(chunk)
            if size > MAX_BYTES:
                break
        return r.status_code, r.headers.get("content-type", ""), b"".join(chunks)


async def fetch(client: httpx.AsyncClient, url: str) -> tuple[str, str]:
    """(status, text): status is ok | pdf | skipped (sign-in sites) | error <reason>."""
    host = urlparse(url).hostname or ""
    if SKIP_HOSTS.search(host):
        return "skipped", ""
    try:
        status, ctype, body = await asyncio.wait_for(_get(client, url), PAGE_TIMEOUT_S)
    except Exception as e:                               # noqa: BLE001 - slow, huge or broken: skip the page
        return f"error {type(e).__name__}", ""
    if status >= 400:
        return f"error HTTP {status}", ""
    if "pdf" in ctype or body[:5] == b"%PDF-":
        text = await asyncio.to_thread(pdf_text, body)
        return ("ok", text) if len(text) > 80 else ("pdf (no text)", "")
    text = page_text(body.decode("utf-8", "replace"))

    return ("ok", text) if len(text) > 80 else ("error empty page", "")


async def one(client: httpx.AsyncClient, router: httpx.AsyncClient, pantry: dict, out: Path) -> float:
    folder = out / pantry["site_id"]
    if (folder / "index.json").exists():
        return 0.0
    folder.mkdir(parents=True, exist_ok=True)
    wanted = {"hours": "hours" in pantry["needs"] or "documents" in pantry["needs"], "foods": "foods" in pantry["needs"]}
    urls, cost = ([pantry["website"]] if pantry.get("website") else []), 0.0
    for key, what in QUERIES:
        if not wanted[key]:
            continue
        try:
            found, c = await search(router, pantry, what)
        except Exception as e:                           # noqa: BLE001 - a failed search: the pages found so far still count
            print(f"search failed for {pantry['site_id']}: {type(e).__name__}", file=sys.stderr)
            continue
        urls += found
        cost += c
    urls = list(dict.fromkeys(urls))
    got = await asyncio.gather(*(fetch(client, u) for u in urls[:MAX_PAGES + 3]))   # a few spares for failed pages
    pages, n = [], 0
    for url, (status, text) in zip(urls, got):
        entry = {"url": url, "status": status}
        if status == "ok" and n < MAX_PAGES:
            n += 1
            entry["file"] = f"{n:02d}.txt"
            (folder / entry["file"]).write_text(f"{url}\n\n{text}")
        elif status == "ok":
            entry["status"] = "not kept (limit)"
        pages.append(entry)
    pages += [{"url": u, "status": "not fetched (limit)"} for u in urls[MAX_PAGES + 3:]]
    (folder / "index.json").write_text(json.dumps({"site_id": pantry["site_id"], "name": pantry["name"],
                                                   "fetched_at": time.strftime("%Y-%m-%d"), "search_cost_usd": round(cost, 4),
                                                   "pages": pages}, indent=1))
    return cost


async def run(research: Path, batches: list[str]) -> float:
    out = research / "pages"
    out.mkdir(exist_ok=True)
    pantries = [p for b in batches for p in json.loads((research / "batches" / f"{b}.json").read_text())]
    sem = asyncio.Semaphore(PARALLEL)
    async with httpx.AsyncClient() as client, httpx.AsyncClient(headers={"Authorization": f"Bearer {_key()}",
                                                                          "X-Title": "FoodPath pantry research"}) as router:
        async def guarded(p):
            async with sem:
                return await one(client, router, p, out)
        costs = await asyncio.gather(*(guarded(p) for p in pantries))
    total = sum(costs)
    with (out / "costs.jsonl").open("a") as f:
        f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "batches": batches, "pantries": len(pantries),
                            "cost_usd": round(total, 4)}) + "\n")
    return total


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("research_dir")
    p.add_argument("batches", nargs="*")
    p.add_argument("--all-todo", action="store_true", help="every batch without results yet")
    a = p.parse_args(argv)
    research = Path(a.research_dir)
    batches = list(a.batches)
    if a.all_todo:
        from foodpath.ingestion.statewide import status
        batches += status(research)["todo"]
    if not batches:
        p.error("name batches or pass --all-todo")
    total = asyncio.run(run(research, list(dict.fromkeys(batches))))
    print(f"{len(batches)} batches: search cost ${total:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
