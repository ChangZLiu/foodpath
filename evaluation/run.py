"""Run systems over personas: runs/<run_id>/manifest.json + records.jsonl, then the checks and the report.

    PYTHONPATH=backend python -m evaluation.run --personas evaluation/personas/v1.jsonl --systems foodpath,gpt55_web,qwen3_web
    PYTHONPATH=backend python -m evaluation.run --limit 1                     # smoke run: one persona
    PYTHONPATH=backend python -m evaluation.run --run-id <id> --resume        # continue a run that stopped

Records are appended one by one, so a stopped run resumes where it stopped. The visit date is the persona's (frozen
in the persona file); it must not have passed on the day of the run, because FoodPath refuses past dates as the app does."""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import time
from pathlib import Path

from evaluation import check, report
from evaluation.merge import check_same, copy_records
from evaluation.common import (BASELINES, DEFAULTS, FIXED, REPO, ROOT, BedrockChat, CallLog, Chat, append_jsonl,
                               environment, key_remaining, read_jsonl, sha256, with_fixed)


async def preflight(chats: dict, a, systems) -> None:
    """One short call to every model the run uses, so a missing key, model access or region fails now, not mid-run."""
    from evaluation.systems import Baseline
    todo = {(a.aux_backend, a.simulator_model)}
    if any(isinstance(s, Baseline) for s in systems):
        todo.add((a.aux_backend, a.extractor_model))
    todo |= {(s.backend, s.model) for s in systems if isinstance(s, Baseline)}
    bad = []
    if any(s.name == "foodpath" for s in systems):
        if a.engine_backend == "deepinfra":
            from evaluation.systems import deepinfra_probe
            fp = next(s for s in systems if s.name == "foodpath")
            try:
                print(f"preflight deepinfra {a.foodpath_model}: ok "
                      f"({await deepinfra_probe(a.foodpath_model, fp.settings['deepinfra']['template_kwargs'])})", flush=True)
            except Exception as e:
                bad.append(f"deepinfra {a.foodpath_model}: {str(e)[:300]}")
        else:
            todo.add((a.engine_backend, a.foodpath_model))
    for backend, model in sorted(todo):
        try:
            r = await chats[backend](model, [{"role": "user", "content": "Reply with the word OK."}], max_tokens=300,
                                     purpose="preflight")
            print(f"preflight {backend} {model}: ok ({r['text'][:20]!r})", flush=True)
        except Exception as e:
            bad.append(f"{backend} {model}: {str(e)[:200]}")
    if bad:
        raise SystemExit("preflight failed (fix, or pass --no-preflight):\n  " + "\n  ".join(bad))


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--personas", default=str(ROOT / "personas" / "v2.jsonl"),
                    help="the cases (default: v2, the test set; v1 is the development set)")
    ap.add_argument("--systems", default="",
                    help="foodpath, gpt55_web, qwen3_web, qwen3_bedrock, gptoss_bedrock, or bedrock:<model id>; "
                         "default foodpath,gpt55_web,qwen3_web (with --bedrock-models: only those)")
    ap.add_argument("--bedrock-models", default="",
                    help="comma-separated Bedrock model ids, each run as a baseline (no web search), e.g. "
                         "us.anthropic.claude-sonnet-4-5-20250929-v1:0,meta.llama3-3-70b-instruct-v1:0")
    ap.add_argument("--engine-backend", choices=("openrouter", "bedrock", "deepinfra"), default=None,
                    help="where FoodPath's own model runs (default openrouter, as the app); deepinfra: DeepInfra's own "
                         "API (key in DEEPINFRA_API_KEY or ~/.config/foodpath/deepinfra.key), name the model with "
                         "--foodpath-model, e.g. Qwen/Qwen3-14B; time limits DEEPINFRA_TIMEOUT_S / DEEPINFRA_DEADLINE_S")
    ap.add_argument("--aux-backend", choices=("openrouter", "bedrock"), default=None,
                    help="where the simulated person and the extractor run (default openrouter)")
    ap.add_argument("--backend", choices=("openrouter", "bedrock"), default=None,
                    help="both of the above at once")
    ap.add_argument("--bedrock-region", default=DEFAULTS["bedrock_region"])
    ap.add_argument("--bedrock-key-file", default="",
                    help="a file with a Bedrock API key (else AWS_BEARER_TOKEN_BEDROCK or the usual AWS credentials)")
    ap.add_argument("--no-preflight", action="store_true", help="skip the one-call check of every model before the run")
    ap.add_argument("--limit", type=int, default=0, help="first N personas only (0 = all)")
    ap.add_argument("--only", default="", help="comma-separated persona ids")
    ap.add_argument("--run-id", default="")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--travel", default=DEFAULTS["travel"])
    for k in ("foodpath_model", "simulator_model", "extractor_model"):     # default: the backend's (see DEFAULTS)
        ap.add_argument("--" + k.replace("_", "-"), default=None)
    ap.add_argument("--max-turns", type=int, default=DEFAULTS["max_turns"])
    ap.add_argument("--answers", choices=("tap", "type"), default="tap",
                    help="how the simulated person answers FoodPath's questions: tap the offered answers (read exactly "
                         "by code), or type them in its own words (read by the model); 'type' also sends the picked "
                         "date only with the app's date button, as the app does")
    ap.add_argument("--today", default="",
                    help="FoodPath's clock, frozen (evaluation/clock.py), e.g. 2026-12-06 (9:00 AM Indiana time) or "
                         "2026-12-06T09:00; required for typed cases, whose relative dates are worked out from it")
    ap.add_argument("--single-turn", action="store_true",
                    help="chat models: every fact in the first message (implies --disclosure full), one answer, no "
                         "simulated person")
    ap.add_argument("--search", choices=("exa",), default=None,
                    help="Bedrock chat models get a web_search tool (search.py, Exa API; key in EXA_API_KEY or "
                         "~/.config/foodpath/exa.key); their system names get '+search'")
    ap.add_argument("--search-max-age", type=int, default=24,
                    help="with --search: Exa page text cached longer ago than this many hours is fetched again (0: always live)")
    ap.add_argument("--ask-first", action="store_true",
                    help="chat models are told to ask for what decides the place before recommending; their system "
                         "names get '+ask' (not with --single-turn: there is no one to ask)")
    ap.add_argument("--knowledge", action="store_true",
                    help="chat models get our data: every food place in the person's search area in the prompt "
                         "(knowledge.py); their system names get '+data'")
    ap.add_argument("--knowledge-scope", choices=("area", "state"), default="area",
                    help="with --knowledge: area = the places in the person's search area, nearest first ('+data'); "
                         "state = every food place in Indiana in a fixed order, plus travel times by id ('+statedata')")
    ap.add_argument("--knowledge-max-places", type=int, default=0,
                    help="with --knowledge (area): only the nearest N places (0 = all); for a model whose context "
                         "cannot hold the larger areas (Qwen3-32B on Bedrock: 32K tokens)")
    ap.add_argument("--workers", type=int, default=1,
                    help="cases each system runs at once (every system has its own queue, so systems never wait on "
                         "each other); mind the providers' rate limits")
    ap.add_argument("--live-url", default=DEFAULTS["live_url"], help="foodpath_live: the deployed app's address")
    ap.add_argument("--baselines-from", default="",
                    help="copy the records of systems not run here (with their model calls) from this earlier run")
    ap.add_argument("--reserve-usd", type=float, default=40.0,
                    help="stop when less than this is left under the OpenRouter key's limit (the app may share the key)")
    ap.add_argument("--disclosure", choices=("on_request", "full"), default="on_request",
                    help="on_request (A): facts revealed when asked; full (B): every fact in the first message")
    a = ap.parse_args()
    if a.single_turn and a.ask_first:
        raise SystemExit("--ask-first needs a simulated person to answer: leave out --single-turn")
    if a.single_turn and a.disclosure != "full":
        print("--single-turn: every fact is given up front, so --disclosure full", flush=True)
        a.disclosure = "full"
    a.engine_backend = a.engine_backend or a.backend or "openrouter"
    a.aux_backend = a.aux_backend or a.backend or "openrouter"
    eng_br, aux_br = a.engine_backend == "bedrock", a.aux_backend == "bedrock"
    if a.engine_backend == "deepinfra" and not a.foodpath_model:
        raise SystemExit("--engine-backend deepinfra: name the model, e.g. --foodpath-model Qwen/Qwen3-14B")
    a.foodpath_model = a.foodpath_model or DEFAULTS["bedrock_foodpath_model" if eng_br else "foodpath_model"]
    typed_cases = any(p_.get("typed") for p_ in read_jsonl(Path(a.personas)))
    if typed_cases and not a.simulator_model:
        if not aux_br:
            raise SystemExit("typed cases: run with --aux-backend bedrock (simulated person " +
                             DEFAULTS["bedrock_typed_simulator_model"] + ") or name --simulator-model")
        a.simulator_model = DEFAULTS["bedrock_typed_simulator_model"]
    a.simulator_model = a.simulator_model or DEFAULTS["bedrock_aux_model" if aux_br else "simulator_model"]
    a.extractor_model = a.extractor_model or DEFAULTS["bedrock_aux_model" if aux_br else "extractor_model"]
    extra = [f"bedrock:{m.strip()}" for m in a.bedrock_models.split(",") if m.strip()]
    a.systems = ",".join(x for x in [a.systems] + extra if x) if a.systems else (",".join(extra) or "foodpath,gpt55_web,qwen3_web")
    if a.bedrock_key_file:
        os.environ["AWS_BEARER_TOKEN_BEDROCK"] = Path(a.bedrock_key_file).expanduser().read_text().strip()

    ppath = Path(a.personas).resolve()
    personas = [with_fixed(p) for p in read_jsonl(ppath)]
    if a.only:
        keep = set(a.only.split(","))
        personas = [p for p in personas if p["persona_id"] in keep]
    if a.limit:
        personas = personas[:a.limit]
    today = dt.date.today()
    late = [p["persona_id"] for p in personas if p["when"]["date"] < today.isoformat()]
    if late:
        raise SystemExit(f"visit date already passed for {late[:5]}...: regenerate personas with a later --visit-date")

    typed_today = {(p.get("typed") or {}).get("today") for p in personas} - {None}
    if typed_today:
        # typed cases test the chat route: FoodPath asks in words only (ENGINE_CHIPS=0, set below), as chat models do
        print("typed cases: FoodPath without answer buttons (ENGINE_CHIPS=0), every answer typed", flush=True)
        if not a.today:
            raise SystemExit(f"typed cases: pass --today {min(typed_today)} (their relative dates are worked out from it)")
        if {a.today[:10]} != typed_today:
            raise SystemExit(f"--today {a.today} does not match the typed cases' today {sorted(typed_today)}")
        if "foodpath_live" in a.systems:
            raise SystemExit("typed cases: the live app's clock cannot be frozen; use foodpath (in-process)")
        if a.single_turn:
            raise SystemExit("typed cases need a simulated person: leave out --single-turn")

    run_id = a.run_id or dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    rd = ROOT / "runs" / run_id
    if rd.exists() and not a.resume:
        raise SystemExit(f"{rd} exists: pass --resume or another --run-id")
    rd.mkdir(parents=True, exist_ok=True)
    settings = {**DEFAULTS, "travel": a.travel, "foodpath_model": a.foodpath_model, "simulator_model": a.simulator_model,
                "extractor_model": a.extractor_model, "max_turns": a.max_turns, "today": today.isoformat(),
                "disclosure": a.disclosure, "fixed": FIXED, "engine_backend": a.engine_backend,
                "aux_backend": a.aux_backend, "bedrock_region": a.bedrock_region, "live_url": a.live_url,
                "single_turn": a.single_turn, "knowledge": a.knowledge, "answers": a.answers, "ask_first": a.ask_first,
                "search": a.search, "knowledge_scope": a.knowledge_scope if a.knowledge else None,
                "knowledge_max_places": a.knowledge_max_places or None, "search_max_age_hours": a.search_max_age, "frozen_now": a.today or None,
                "llm_max_inflight": os.environ.get("LLM_MAX_INFLIGHT") or None,
                "deepinfra": ({"base_url": "https://api.deepinfra.com/v1/openai",
                               "timeout_s": float(os.environ.get("DEEPINFRA_TIMEOUT_S", "120")),
                               "deadline_s": float(os.environ.get("DEEPINFRA_DEADLINE_S", "600")),
                               "template_kwargs": os.environ.get("DEEPINFRA_TEMPLATE_KWARGS", "1") == "1"}
                              if a.engine_backend == "deepinfra" else None),
                "openrouter_routing": {k: v for k, v in os.environ.items()
                                       if k.startswith("OPENROUTER_") and not k.startswith("OPENROUTER_API_KEY")},
                "engine_overrides": {**({"ENGINE_CHIPS": "0"} if typed_cases else {}),
                                     **{k: v for k, v in os.environ.items() if k.startswith("ENGINE_")}}}
    names = [s.strip() for s in a.systems.split(",") if s.strip()]

    from evaluation.systems import Baseline, FoodPath, FoodPathLive
    systems = []
    for n in names:
        if n == "foodpath":
            systems.append(FoodPath(settings))
        elif n == "foodpath_live":
            systems.append(FoodPathLive(settings))
        elif n in BASELINES:
            systems.append(Baseline(n + (("+statedata" if a.knowledge_scope == "state" else "+data") if a.knowledge else "") + ("+search" if a.search else "")
                                    + ("+ask" if a.ask_first else ""), *BASELINES[n], settings))
        elif n.startswith("bedrock:") and len(n) > len("bedrock:"):
            systems.append(Baseline(n + (("+statedata" if a.knowledge_scope == "state" else "+data") if a.knowledge else "") + ("+search" if a.search else "")
                                    + ("+ask" if a.ask_first else ""), n.split(":", 1)[1], False, "bedrock", settings))
        else:
            raise SystemExit(f"unknown system {n}; known: foodpath, foodpath_live, {', '.join(BASELINES)}, bedrock:<model id>")
    sites_version = next((s.version for s in systems if isinstance(s, FoodPath)), None) or check.load_sites(settings["sites"])[1]
    if any(isinstance(s, FoodPathLive) for s in systems):
        import httpx
        live = httpx.get(f"{a.live_url.rstrip('/')}/api/health", timeout=20).json().get("site_data_version")
        settings["live_site_data_version"] = live
        if live != check.load_sites(settings["sites"])[1]:
            print(f"WARNING: the live app serves site data {live}, the checks use {check.load_sites(settings['sites'])[1]}: "
                  "pass --sites for the same snapshot, or the checks may disagree with what the app saw", flush=True)

    mpath = rd / "manifest.json"
    if not mpath.exists():
        mpath.write_text(json.dumps({
            "run_id": run_id, "systems": {s.name: ({"model": s.model, "web": s.web, "backend": s.backend} if isinstance(s, Baseline)
                                                   else {"url": a.live_url, "deployed": True} if isinstance(s, FoodPathLive)
                                                   else {"model": settings["foodpath_model"], "travel": settings["travel"],
                                                         "backend": a.engine_backend})
                                          for s in systems},
            "personas": {"path": str(ppath.relative_to(ROOT)) if ppath.is_relative_to(ROOT) else str(ppath),
                         "sha256": sha256(ppath), "n_run": len(personas), "ids": [p["persona_id"] for p in personas]},
            "settings": settings, "sites_version": sites_version, "environment": environment()}, indent=1) + "\n")

    rpath = rd / "records.jsonl"
    done = {(r["system"], r["persona_id"]) for r in read_jsonl(rpath)} if rpath.exists() else set()
    log = CallLog(rd / "llm_calls.jsonl")
    used = {a.aux_backend} | {s.backend for s in systems if isinstance(s, Baseline)} | \
        ({a.engine_backend} if any(isinstance(s, FoodPath) for s in systems) else set())
    chats = {}
    if "openrouter" in used:
        chats["openrouter"] = Chat(log=log)
    if "bedrock" in used:
        chats["bedrock"] = BedrockChat(a.bedrock_region, log=log)
    for s in systems:
        if isinstance(s, Baseline):
            s.chat = chats[s.backend]
    chat = chats[a.aux_backend]              # the simulated person and the extractor
    web = None
    if a.search:
        from evaluation.search import WebSearch
        web = WebSearch(rd / "search_cache.json", log, max_age_hours=a.search_max_age)
        try:
            n = len(await web("food pantry Indianapolis Indiana"))
            print(f"preflight web search (exa): ok ({n} results)", flush=True)
        except Exception as e:
            raise SystemExit(f"web search does not work (set EXA_API_KEY or ~/.config/foodpath/exa.key): {e}")
        for s_ in systems:
            if isinstance(s_, Baseline):
                s_.search = web
    if not a.no_preflight:
        await preflight(chats, a, systems)
    # each system has its own queue of cases and `--workers` lanes on it: systems run side by side, a slow model
    # holds up no other; every model call is tagged with its case and system (CallLog.ctx is per task)
    stop = asyncio.Event()
    budget = {"left": None, "at": 0.0}

    async def over_budget() -> bool:
        if "openrouter" not in used:
            return False
        if time.monotonic() - budget["at"] > 60:          # the key's balance, read at most once a minute
            budget["left"], budget["at"] = await asyncio.to_thread(key_remaining), time.monotonic()
        return budget["left"] is not None and budget["left"] < a.reserve_usd

    async def one_case(s, p) -> None:
        t0 = time.monotonic()
        log.ctx = {"persona_id": p["persona_id"], "system": s.name}
        n0 = log.n
        try:
            rec = await s.run(p, chat, settings["simulator_model"])
        except Exception as e:          # one failure must not end the run; it is recorded as an error
            rec = {"turns": [], "final": {"kind": "error", "code": type(e).__name__, "detail": str(e)[:300]},
                   "places": [], "raw_text": "", "cost": {}, "latency": {"total_s": round(time.monotonic() - t0, 2), "per_turn_s": []}}
        rec = {"run_id": run_id, "persona_id": p["persona_id"], "system": s.name, "disclosure": a.disclosure, **rec,
               "llm_calls": {"file": "llm_calls.jsonl", "persona_id": p["persona_id"], "system": s.name}}
        append_jsonl(rpath, rec)
        print(f"{p['persona_id']} {s.name}: {rec['final']['kind']}, {len(rec['turns'])} turns, "
              f"{len(rec['places'])} places, {rec['latency']['total_s']} s", flush=True)

    async def lane(s, queue: asyncio.Queue) -> None:
        while not stop.is_set():
            try:
                p = queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            if await over_budget():
                if not stop.is_set():
                    print(f"stopped: ${budget['left']:.2f} left under the key's limit (reserve ${a.reserve_usd:.0f}); "
                          "resume with --resume", flush=True)
                stop.set()
                return
            await one_case(s, p)

    try:
        lanes = []
        for s in systems:
            q: asyncio.Queue = asyncio.Queue()
            for p in personas:
                if (s.name, p["persona_id"]) not in done:
                    q.put_nowait(p)
            lanes += [lane(s, q) for _ in range(max(1, a.workers))]
        await asyncio.gather(*lanes)
    finally:
        for c in chats.values():
            await c.aclose()
        if web is not None:
            await web.aclose()
        for s in systems:
            if isinstance(s, FoodPathLive):
                await s.aclose()
    if a.baselines_from:
        src = json.loads((ROOT / "runs" / a.baselines_from / "manifest.json").read_text())
        check_same(json.loads(mpath.read_text()), src, a.baselines_from)
        have = {(r["system"], r["persona_id"]) for r in read_jsonl(rpath)} if rpath.exists() else set()
        copied = copy_records(a.baselines_from, rd, None, {p["persona_id"] for p in personas},
                              have | {(s.name, pid) for s in systems for pid in {p["persona_id"] for p in personas}})
        m = json.loads(mpath.read_text())
        m["copied"] = {"from_run": a.baselines_from, "records": copied, "systems": src["systems"],
                       "aux": {k: src["settings"].get(k) for k in ("simulator_model", "extractor_model", "aux_backend")}}
        m["systems"] = {**src["systems"], **m["systems"]}
        mpath.write_text(json.dumps(m, indent=1) + "\n")
        print(f"copied from {a.baselines_from}: {copied}")
    check.run_checks(run_id)
    (ROOT / "reports" / f"{run_id}.md").write_text(report.build(run_id))
    print(f"\nreport: {(ROOT / 'reports' / f'{run_id}.md').relative_to(REPO)}")


if __name__ == "__main__":
    asyncio.run(main())
