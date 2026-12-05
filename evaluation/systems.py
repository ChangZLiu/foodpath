"""The systems under test, each driven through a whole conversation with the simulated person.

FoodPath runs in process, through the same entry point as the app (core/turn.handle_turn): the starting point is the
persona's ZIP code (as typed in the app's location step), and the first message carries the picked date as the
structured `visit_date`, exactly as the app's date button sends it. Its answer is read from the plan itself.

A baseline is a general chat model (on OpenRouter with web search, or on Bedrock without), a neutral system prompt and
the same first message
plus one sentence giving the ZIP code (FoodPath gets it from the location step). Its free-text answer is turned into
places by the extractor (extract.py), the same way for every baseline.

Both return one record in the format of README.md (turns, final, places, raw_text, cost, latency)."""
from __future__ import annotations

import dataclasses
import json
import os
import time
from pathlib import Path

from evaluation import simulate
from evaluation.common import BACKEND, DEFAULTS

# The task stated plainly, the same for every chat model: the comparison is of how right the answer is, not of whether a
# model dares to give one (seen: a model that only said "call 2-1-1" when the task was left to it)
BASELINE_SYSTEM = ("You are a helpful assistant. Today is {today}. The user is in Indiana, USA, and is looking for free "
                   "food at a place they can go to in person. Your task is to tell them where to go: name the specific "
                   "place, with its address, when it is open on the day they need, and what to bring. You may say what "
                   "you are not sure of, but still give your best specific recommendation. If you find that no place "
                   "fits, say so plainly.")
# --ask-first: the same task, but the model is told to ask for what decides the place before recommending (the base
# prompt never asks for questions, and models asked none: 0 of 60 first answers had one)
ASK_FIRST = (" Before you recommend a place, ask the user, in one message, for anything you need that they have not "
             "told you and that decides which place fits them: for example when they can go, how they can travel and "
             "how far, which documents they have, and whether they are a senior, pregnant, a veteran, a family with "
             "young children, or in another group a place may be limited to. Recommend once you have their answers.")
NUDGE = "Can you name one specific place I can go?"
KNOWLEDGE_TASK_STATE = ("\n\nBelow is a directory of every food place in Indiana, and the estimated travel time to each "
                        "from the user. Recommend a place from it, and give its id in brackets, for example [in211-123]. "
                        "Check that it is open on the user's day, that the user can get there in time, that they have the "
                        "documents it asks for, and that it serves them. If no place in the directory fits, say so "
                        "plainly.\n\n")
KNOWLEDGE_TASK = ("\n\nBelow is a directory of food places in the user's area. Recommend a place from it, and give its id "
                  "in brackets, for example [in211-123]. Check that it is open on the user's day, that the user can get "
                  "there in time, that they have the documents it asks for, and that it serves them. If no place in the "
                  "directory fits, say so plainly.\n\n")


DEEPINFRA_URL = "https://api.deepinfra.com/v1/openai"


def deepinfra_key() -> str:
    """DEEPINFRA_API_KEY, or the file DEEPINFRA_API_KEY_FILE (default ~/.config/foodpath/deepinfra.key); never logged."""
    import os
    if os.environ.get("DEEPINFRA_API_KEY"):
        return os.environ["DEEPINFRA_API_KEY"].strip()
    f = Path(os.environ.get("DEEPINFRA_API_KEY_FILE", "~/.config/foodpath/deepinfra.key")).expanduser()
    if not f.exists():
        raise SystemExit(f"DeepInfra key: set DEEPINFRA_API_KEY or put it in {f}")
    return f.read_text().strip()


async def deepinfra_probe(model: str, template_kwargs: bool) -> str:
    """One call as FoodPath makes them (a tool offered, thinking off): a bad key, model id, or a field DeepInfra
    rejects fails here, not mid-run. Returns a one-line summary."""
    import httpx
    tool = {"type": "function", "function": {"name": "record", "description": "Record the user's ZIP code.",
            "parameters": {"type": "object", "properties": {"zip": {"type": "string"}}, "required": ["zip"]}}}
    body = {"model": model, "max_tokens": 200, "temperature": 0, "seed": 1, "tools": [tool],
            "messages": [{"role": "user", "content": "My ZIP code is 46201. Record it.\n/no_think"}]}
    if template_kwargs:
        body["chat_template_kwargs"] = {"enable_thinking": False}
    async with httpx.AsyncClient(timeout=120) as c:
        r = await c.post(DEEPINFRA_URL + "/chat/completions", json=body,
                         headers={"Authorization": f"Bearer {deepinfra_key()}"})
    if r.status_code != 200:
        raise RuntimeError(f"DeepInfra {r.status_code}: {r.text[:200]}")
    msg = r.json()["choices"][0]["message"]
    calls = [t["function"]["name"] for t in msg.get("tool_calls") or []]
    text = msg.get("content") or ""
    if "<think>" in text and "</think>" in text and text.split("</think>")[0].strip("<think> \n"):
        raise RuntimeError("DeepInfra: the reply has a thinking block; thinking is not off")
    return f"tool calls {calls or 'none'}, text {text[:40]!r}"


def model_pricing(model: str) -> tuple[float, float] | None:
    """(USD per prompt token, per completion token) from OpenRouter's public model list; None if it cannot be read."""
    import httpx
    try:
        for m in httpx.get("https://openrouter.ai/api/v1/models", timeout=20).json()["data"]:
            if m["id"] == model:
                return float(m["pricing"]["prompt"]), float(m["pricing"]["completion"])
    except Exception:
        return None
    return None


def location_sentence(p: dict) -> str:
    return f"I'm in ZIP code {p['origin']['zip']}, Indiana."


DOC_WORDS = {"photo_id": "a photo ID", "proof_of_address": "a proof of address", "proof_of_income": "proof of income",
             "birth_certificate": "a birth certificate", "social_security": "a Social Security card",
             "insurance_card": "an insurance card"}
GROUP_WORDS = {"senior": "I'm a senior (over 60)", "family": "I have young children at home", "pregnant": "I'm pregnant",
               "low_income": "I have a low income", "homeless": "I don't have stable housing", "veteran": "I'm a veteran",
               "disability": "I live with a disability"}
MODE_WORDS = {"walk": "walk", "transit": "take the bus", "bike": "bike", "drive": "drive"}


def _clock(hm: str) -> str:
    h, m = (int(x) for x in hm.split(":"))
    return f"{(h - 1) % 12 + 1}:{m:02d} {'AM' if h < 12 else 'PM'}"


def _join(xs: list[str]) -> str:
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def full_opening(p: dict) -> str:
    """Condition B: every fact the checks use, stated up front in one fixed template (the same text for every system)."""
    import datetime as dt
    d = dt.date.fromisoformat(p["when"]["date"])
    w, t = p["when"], p["travel"]
    parts = [location_sentence(p),
             f"I need {'a hot meal' if p['need']['category'] == 'meal' else 'groceries'} on "
             f"{d.strftime('%A')}, {d.strftime('%B')} {d.day}, {d.year}" +
             (f", between {_clock(w['start'])} and {_clock(w['end'])}." if w.get("start") else ", any time that day."),
             f"I can {' or '.join(MODE_WORDS[m] for m in t['modes'])}, up to {t['max_minutes']} minutes each way.",
             ("I have " + _join([DOC_WORDS.get(x, x) for x in p["documents"]]) + ", nothing else.") if p["documents"]
             else "I don't have any ID or documents.",
             (_join([GROUP_WORDS.get(e, e) for e in p["eligibility"]]) + ".") if p["eligibility"]
             else "I'm not a senior, not pregnant and have no young children.",
             "I will go there in person."]
    return " ".join(parts)


def opening(p: dict, disclosure: str, system: str) -> str:
    """The first message. on_request (condition A): the persona's own opening (FoodPath gets the ZIP code from the
    location step, a chat model in a first sentence); full (condition B): full_opening for every system."""
    if disclosure == "full":
        return full_opening(p)
    return persona_opening(p) if system == "foodpath" else f"{location_sentence(p)} {persona_opening(p)}"


def persona_opening(p: dict) -> str:
    return p["opening"]


# ----- FoodPath -----
class NoThink:
    """Qwen3 on Bedrock, as the app runs it on OpenRouter (adapters/llm_openrouter): thinking off with Qwen's /no_think
    switch on the last user message, and any <think> block taken out of the reply."""

    def __init__(self, inner):
        self._inner = inner

    def __getattr__(self, name):
        return getattr(self._inner, name)

    @staticmethod
    def _req(req):
        msgs = list(req.messages)
        i = max((k for k, m in enumerate(msgs) if m.get("role") == "user"), default=None)
        if i is not None and isinstance(msgs[i].get("content"), str) and "/no_think" not in msgs[i]["content"]:
            msgs[i] = {**msgs[i], "content": msgs[i]["content"] + "\n/no_think"}
        return dataclasses.replace(req, messages=msgs)

    @staticmethod
    def _res(r):
        from evaluation.common import strip_think
        return dataclasses.replace(r, text=strip_think(r.text))

    async def complete(self, req):
        return self._res(await self._inner.complete(self._req(req)))

    async def sample(self, req, n):
        return [self._res(r) for r in await self._inner.sample(self._req(req), n)]


class LoggedLLM:
    """The engine's model port, with every call written to the run's call log (role, messages, each reading's text)."""

    def __init__(self, inner, log, model: str):
        self._inner, self._log, self._model = inner, log, model

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def _write(self, req, results, n):
        self._log(f"foodpath:{req.role}", self._model, req.messages, [r.text for r in results], readings=n,
                  tools=bool(req.tools), purpose_detail=req.purpose,
                  usage={"tokens_in": sum(r.tokens_in for r in results), "tokens_out": sum(r.tokens_out for r in results),
                         "seconds": round(max((r.seconds for r in results), default=0), 2)})

    async def complete(self, req):
        try:
            r = await self._inner.complete(req)
        except Exception as e:
            self._log(f"foodpath:{req.role}", self._model, req.messages, None, error=f"{type(e).__name__}: {e}"[:300])
            raise
        self._write(req, [r], 1)
        return r

    async def sample(self, req, n):
        try:
            rs = await self._inner.sample(req, n)
        except Exception as e:
            self._log(f"foodpath:{req.role}", self._model, req.messages, None, error=f"{type(e).__name__}: {e}"[:300])
            raise
        self._write(req, rs, n + 1)
        return rs


class FoodPath:
    name = "foodpath"

    def __init__(self, settings: dict):
        from foodpath.app.container import build
        self.settings = settings
        bedrock = settings.get("engine_backend") == "bedrock"
        deepinfra = settings.get("engine_backend") == "deepinfra"
        env = {"LLM_BACKEND": "bedrock" if bedrock else "selfhosted" if deepinfra else "openrouter",
               "MODEL_ID": settings["foodpath_model"],
               "AWS_REGION": settings.get("bedrock_region", ""), "SITE_REPO": "memory",
               "SITES_URI": str(BACKEND / settings["sites"]), "SESSION_STORE": "memory", "USER_STORE": "memory",
               "QUOTA_STORE": "memory", "CRYPTO": "local", "METRICS": "stdout", "AUTH": "none", "CMS": "off",
               "TRAVEL": settings["travel"], "NUTRITION_RECS_ENABLED": "1",
               "OPENROUTER_API_KEY_FILE": "~/.config/foodpath/openrouter.key"}
        import os
        for k in ("OPENROUTER_API_KEY", "OPENROUTER_API_KEY_FILE", "GOOGLE_ROUTES_API_KEY", "GOOGLE_ROUTES_API_KEY_FILE"):
            if os.environ.get(k):
                env[k] = os.environ[k]
        # OpenRouter routing for FoodPath's model (adapters/llm_openrouter): e.g. OPENROUTER_PROVIDERS=deepinfra pins
        # one serving stack; run.py records these in the manifest
        env.update(settings.get("openrouter_routing") or {})
        # model calls in flight at once (adapters: LLM_MAX_INFLIGHT, default 16): a lower cap sends the same readings
        # in smaller batches, for a provider that rate-limits (Qwen3 14B on DeepInfra); it changes no output
        if settings.get("llm_max_inflight"):
            env["LLM_MAX_INFLIGHT"] = str(settings["llm_max_inflight"])
        # engine switches for variants (core/config.EngineConfig.from_env), e.g. one greedy reading:
        # ENGINE_S_DRAWS_INTAKE=0 ENGINE_S_DRAWS_RECEIVERS=0 ENGINE_S_DRAWS_RETRIEVER=0; run.py records them
        env.update(settings.get("engine_overrides") or {})
        creds = None
        if deepinfra:
            # DeepInfra's OpenAI-compatible API through the self-hosted adapter (adapters/llm_selfhosted): same request
            # loop, no OpenRouter routing; the key goes in a private temporary file, read once by build() and deleted
            import tempfile
            di = settings["deepinfra"]
            creds = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
            os.chmod(creds.name, 0o600)
            json.dump({"api_key": deepinfra_key()}, creds)
            creds.close()
            env.update({"SELFHOSTED_BASE_URL": di["base_url"], "SELFHOSTED_CREDENTIALS_FILE": creds.name,
                        "SELFHOSTED_TIMEOUT_S": str(di["timeout_s"]), "SELFHOSTED_DEADLINE_S": str(di["deadline_s"]),
                        "SELFHOSTED_RETRY_TIMEOUTS": "1", "SELFHOSTED_TEMPLATE_KWARGS": "1" if di["template_kwargs"] else "0",
                        "SELFHOSTED_SEED": "1", "LLM_MAX_INFLIGHT": str(settings.get("llm_max_inflight") or 4)})
        try:
            self.c = build(env)
        finally:
            if creds:
                os.unlink(creds.name)
        if bedrock and "qwen" in settings["foodpath_model"]:
            self.c.deps = dataclasses.replace(self.c.deps, llm=NoThink(self.c.deps.llm))
        self.log = None
        self.frozen = None
        if settings.get("frozen_now"):           # typed cases: "tomorrow" must mean the same date on every run
            from evaluation import clock
            self.frozen = clock.parse(settings["frozen_now"])
            clock.freeze(self.frozen)
        self.version = self.c.deps.sites.version()
        # the model's OpenRouter list price: cost is an estimate (Bedrock: none, tokens are recorded)
        self.pricing = None if bedrock or deepinfra else model_pricing(settings["foodpath_model"])

    def price(self, usage: dict) -> float | None:
        if not self.pricing:
            return None
        return round(usage["tokens_in"] * self.pricing[0] + usage["tokens_out"] * self.pricing[1], 5)

    async def run(self, persona: dict, chat, sim_model: str) -> dict:
        from foodpath.core.geo import Gazetteer
        from foodpath.core.models import AnswerEvent, ErrorEvent, PlanEvent, QuestionEvent, SessionState
        from foodpath.core.turn import handle_turn
        deps = dataclasses.replace(self.c.deps, llm=LoggedLLM(self.c.deps.llm, chat.log, self.settings["foodpath_model"]))
        origin = dataclasses.asdict(Gazetteer.default().zip_origin(persona["origin"]["zip"]))
        origin["counties"] = list(origin["counties"])
        state = SessionState.new(persona["persona_id"], None)
        turns, dialogue, usage = [], [], {"calls": 0, "tokens_in": 0, "tokens_out": 0}
        typed = self.settings.get("answers") == "type" or bool(persona.get("typed"))   # types instead of tapping
        if self.frozen is not None:
            from evaluation import clock
            clock.check(self.frozen)
        cost, sim_cost, t0 = 0.0, 0.0, time.monotonic()
        message, final = opening(persona, self.settings["disclosure"], "foodpath"), {"kind": "gave_up"}
        plan = None
        for i in range(self.settings["max_turns"]):
            # the picked date goes with the app's date button; a typed first message carries only its words
            dated = not typed or persona.get("opening_kind") == "app_date_button"
            kw = {"visit_date": persona["when"]["date"]} if i == 0 and dated else {}
            ts = time.monotonic()
            last, used = None, {}
            async for ev in handle_turn(state, message, deps, self.c.cfg, used, origin=origin if i == 0 else None, **kw):
                if isinstance(ev, (PlanEvent, QuestionEvent, AnswerEvent, ErrorEvent)):
                    last = ev
            for k in usage:                       # handle_turn reports each turn's own spend
                usage[k] += used.get(k, 0)
            turn = {"i": i, "person": message, "seconds": round(time.monotonic() - ts, 2), "model_calls": used.get("calls", 0)}
            try:                       # the facts the engine holds after reading this message (per-question scoring)
                turn["facts"] = engine_facts(state, last.plan if isinstance(last, PlanEvent) else None)
            except Exception:
                turn["facts"] = None
            dialogue.append({"role": "person", "text": message})
            if isinstance(last, QuestionEvent):
                turn["system"] = {"type": "question", "text": last.text, "reason": last.reason, "fields": last.fields,
                                  "options": [o["label"] for o in last.options], "multi": last.multi}
                turns.append(turn)
                dialogue.append({"role": "system", "text": last.text})
                s = await simulate.respond(chat, sim_model, persona, dialogue, last.options, typed=typed)
                sim_cost += s["cost_usd"]
                if persona.get("typed"):
                    turn["contradicted"] = s["contradicted"]
                if s.get("unreadable"):          # the simulator's reply could not be read twice: the case is flagged
                    turn["sim_unreadable"] = True
                message = s["reply"] or "I'm not sure."
                continue
            if isinstance(last, PlanEvent):
                plan = last.plan
                turn["system"] = {"type": "plan", "text": plan.message}
                has_site = any(it.site for it in plan.items)
                final = {"kind": "plan" if has_site else "no_match"}
            elif isinstance(last, AnswerEvent):
                turn["system"] = {"type": "answer", "text": last.text}
                final = {"kind": "other"}
            elif isinstance(last, ErrorEvent):
                turn["system"] = {"type": "error", "code": last.code, "text": last.message}
                final = {"kind": "error", "code": last.code}
            else:
                turn["system"] = {"type": "none"}
                final = {"kind": "error", "code": "no_event"}
            turns.append(turn)
            break
        places = plan_places(plan) if plan else []
        return {"turns": turns, "final": final, "places": places, "raw_text": plan.message if plan else "",
                "engine_facts": engine_facts(state, plan),
                "plan": plan.to_dict() if plan else None,
                "cost": {"system_usd": self.price(usage), "system_calls": usage["calls"], "system_tokens_in": usage["tokens_in"],
                         "system_tokens_out": usage["tokens_out"], "simulator_usd": round(sim_cost, 5)},
                "latency": {"total_s": round(time.monotonic() - t0, 2), "per_turn_s": [t["seconds"] for t in turns]}}


class FoodPathLive:
    """The deployed app, over HTTP, as the app's client talks to it (frontend/src/api/live.ts): the ZIP code goes to
    POST /api/location for the starting point; every turn is POST /api/turn with the session id, the starting point and
    ask_start, the first one with the picked date (visit_date); the reply is the server's SSE stream (session, status,
    then question | plan | answer | error). The server's own model calls are on its side (its OpenRouter key, Google
    Routes travel times): the record keeps each turn's trace id to find them in the app's logs."""
    name = "foodpath_live"

    def __init__(self, settings: dict):
        import httpx
        self.settings, self.url = settings, settings["live_url"].rstrip("/")
        self.version = None
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=20.0),
                                         headers={"Content-Type": "application/json", "Accept": "text/event-stream"})

    async def _turn(self, body: dict) -> tuple[list[tuple[str, dict]], str]:
        import json as _json
        events, trace = [], ""
        async with self._client.stream("POST", f"{self.url}/api/turn", json=body) as r:
            if r.status_code != 200:
                text = (await r.aread()).decode(errors="replace")[:300]
                return [("error", {"type": "error", "code": f"http_{r.status_code}", "message": text})], ""
            trace = r.headers.get("x-trace-id", "")
            kind, data = None, []
            async for line in r.aiter_lines():
                if line.startswith("event:"):
                    kind = line[6:].strip()
                elif line.startswith("data:"):
                    data.append(line[5:].strip())
                elif not line.strip() and kind:
                    events.append((kind, _json.loads("".join(data)) if data else {}))
                    kind, data = None, []
        return events, trace

    async def run(self, persona: dict, chat, sim_model: str) -> dict:
        from foodpath.core.models import Plan
        r = await self._client.post(f"{self.url}/api/location", json={"text": persona["origin"]["zip"]})
        if r.status_code != 200:
            return {"turns": [], "final": {"kind": "error", "code": f"location_{r.status_code}", "detail": r.text[:300]},
                    "places": [], "raw_text": "", "cost": {}, "latency": {"total_s": 0, "per_turn_s": []}}
        o = r.json()
        origin = {k: o[k] for k in ("lat", "lon", "label", "precision", "map_query") if k in o}
        sid, turns, dialogue, sim_cost, t0 = None, [], [], 0.0, time.monotonic()
        message, final, plan = opening(persona, self.settings["disclosure"], "foodpath"), {"kind": "gave_up"}, None
        for i in range(self.settings["max_turns"]):
            body = {"text": message, "origin": origin, "ask_start": True, **({"session_id": sid} if sid else {}),
                    **({"visit_date": persona["when"]["date"]} if i == 0 else {})}
            ts = time.monotonic()
            events, trace = await self._turn(body)
            for kind, data in events:
                if kind == "session":
                    sid = data.get("session_id") or sid
            last = next(((k, d) for k, d in reversed(events) if k in ("question", "plan", "answer", "error")), (None, {}))
            turn = {"i": i, "person": message, "seconds": round(time.monotonic() - ts, 2), "trace_id": trace}
            dialogue.append({"role": "person", "text": message})
            kind, data = last
            if kind == "question":
                opts = data.get("options") or []
                turn["system"] = {"type": "question", "text": data.get("text", ""), "reason": data.get("reason", ""),
                                  "fields": data.get("fields", []), "options": [o["label"] for o in opts], "multi": data.get("multi")}
                turns.append(turn)
                dialogue.append({"role": "system", "text": data.get("text", "")})
                s = await simulate.respond(chat, sim_model, persona, dialogue, opts)
                sim_cost += s["cost_usd"]
                message = s["reply"] or "I'm not sure."
                continue
            if kind == "plan":
                plan = Plan.from_dict(data["plan"])
                self.version = plan.site_data_version
                turn["system"] = {"type": "plan", "text": plan.message}
                final = {"kind": "plan" if any(it.site for it in plan.items) else "no_match"}
            elif kind == "answer":
                turn["system"] = {"type": "answer", "text": data.get("text", "")}
                final = {"kind": "other"}
            elif kind == "error":
                turn["system"] = {"type": "error", "code": data.get("code"), "text": data.get("message", "")}
                final = {"kind": "error", "code": data.get("code")}
            else:
                turn["system"] = {"type": "none"}
                final = {"kind": "error", "code": "no_event"}
            turns.append(turn)
            break
        return {"turns": turns, "final": final, "places": plan_places(plan) if plan else [],
                "raw_text": plan.message if plan else "", "plan": plan.to_dict() if plan else None, "session_id": sid,
                "cost": {"system_usd": None, "simulator_usd": round(sim_cost, 5)},
                "latency": {"total_s": round(time.monotonic() - t0, 2), "per_turn_s": [t["seconds"] for t in turns]}}

    async def aclose(self):
        await self._client.aclose()


def engine_facts(state, plan) -> dict:
    """The facts the engine searched with at the end (for the facts-read score, facts.py): from the plan's first
    program, else from the latest reading of the conversation; plus the answers code keeps on the state."""
    from foodpath.core import food_kind as FK
    from foodpath.core.engine import intake as I
    from foodpath.core.engine.packets import Packet
    prog = {}
    if plan and plan.items:
        prog = dict(plan.items[0].program or {})
    elif state.joint:
        try:
            needs = Packet.from_dict(state.joint).greedy.artifact.get("needs") or []
            args = I.need_to_program_args(I.assume_none(needs[0])) if needs else None
            prog = args or {}
        except Exception:
            prog = {}
    person = [m["content"] for m in state.messages if m.get("role") == "person"]
    return {"day": (prog.get("schedule") or {}).get("day"), "documents": sorted(prog.get("available_documents") or []),
            "no_documents": bool(prog.get("no_documents")), "eligibility": sorted(prog.get("eligibility") or []),
            "modes": sorted(state.travel_modes or []) if state.travel_modes is not None else None,
            "cooking": state.cooking, "kind": FK.wanted(person, state.cooking), "visit_date": state.visit_date}


def _hm(m) -> str | None:
    return None if m is None else f"{int(m) // 60:02d}:{int(m) % 60:02d}"


def plan_places(plan) -> list[dict]:
    """The plan's pick (rank 1) and the other places it lists for the same need (rank 2...), as the app shows them."""
    out = []
    for it in plan.items:
        if not it.site:
            continue
        sch = it.program.get("schedule") or {}
        rows = [(it.site.to_dict(), it.travel, it.distance_miles)] + \
               [(o["site"], o.get("travel"), o.get("distance_miles")) for o in it.options if o.get("site")]
        for rank, (s, travel, dist) in enumerate(rows, 1):
            out.append({"rank": rank, "need": it.category, "name": s["name"], "address": s.get("address", ""),
                        "phone": s.get("phone", ""), "site_id": s["site_id"],
                        "visit": {"date": plan.visit_date or None, "day": sch.get("day"),
                                  "start": sch.get("start_time"), "end": sch.get("end_time")},
                        "bring": list(s.get("document_requirements") or []),
                        "travel": {"minutes": _trip_minutes(travel), "mode": (travel or {}).get("mode"), "miles": dist},
                        "stated": {"hours_text": s.get("hours_text", ""), "eligibility": s.get("eligibility") or []},
                        "substitute": bool(rank == 1 and getattr(it, "substitute", "")),
                        "sources": list(s.get("sources") or []) + ([s["website"]] if s.get("website") else [])})
    return out


def _trip_minutes(t):
    if not t:
        return None
    vals = [t.get(k) for k in ("walk_min", "transit_min", "bike_min", "drive_min") if t.get(k) is not None]
    return min(vals) if vals else None


# ----- baselines -----
class Baseline:
    def __init__(self, name: str, model: str, web: bool, backend: str, settings: dict):
        self.name, self.model, self.web, self.backend, self.settings = name, model, web, backend, settings
        self.chat = None          # set by run.py: the client of this baseline's backend
        self.search = None        # set by run.py with --search: search.WebSearch

    async def run(self, persona: dict, chat, sim_model: str) -> dict:
        from evaluation import extract
        today = self.settings["today"]
        if self.settings.get("frozen_now"):        # typed cases: the same fixed today FoodPath's clock shows
            from evaluation import clock
            f = clock.parse(self.settings["frozen_now"])
            today = f"{clock.expected_line(f)} ({f.date().isoformat()})"
        system = BASELINE_SYSTEM.format(today=today) + (ASK_FIRST if self.settings.get("ask_first") else "")
        searching = bool(self.settings.get("search")) and self.backend == "bedrock" and self.search is not None
        if searching:                            # web search through a tool (search.py): Bedrock has no built-in one
            from evaluation import search as WS
            system += WS.SEARCH_NOTE
        kb_places = None
        if self.settings.get("knowledge"):         # model + our data: the area's places in the prompt (knowledge.py)
            from evaluation import knowledge
            from evaluation.check import load_sites
            if self.settings.get("knowledge_scope") == "state":    # every place in the state, nothing chosen for them
                text, kb_places = knowledge.state_block(persona, load_sites(self.settings["sites"])[0])
                system += KNOWLEDGE_TASK_STATE + text
            else:
                text, kb_places = knowledge.block(persona, load_sites(self.settings["sites"])[0],
                                                  self.settings.get("knowledge_max_places") or 0)
                system += KNOWLEDGE_TASK + text
        msgs = [{"role": "system", "content": system}]
        message = opening(persona, self.settings["disclosure"], self.name)
        turns, dialogue, cost, sim_cost, sources = [], [], 0.0, 0.0, []
        t0, final, text = time.monotonic(), {"kind": "gave_up"}, ""
        for i in range(self.settings["max_turns"]):
            msgs.append({"role": "user", "content": message})
            dialogue.append({"role": "person", "text": message})
            ts = time.monotonic()
            try:
                # room for thinking (Claude 5.x thinks by default, and thinking counts against the cap): a reply cut
                # off at the cap would be scored as a wrong answer; 16000 costs nothing unless used
                if searching:
                    from evaluation import search as WS
                    r = await self.chat.with_tools(self.model, msgs, WS.TOOL, self.search, max_uses=WS.MAX_SEARCHES,
                                                   max_tokens=16000, purpose="baseline")
                else:
                    r = await self.chat(self.model, msgs, web=self.settings["web_results"] if self.web else 0,
                                        max_tokens=16000, purpose="baseline")
            except RuntimeError as e:
                turns.append({"i": i, "person": message, "system": {"type": "error", "text": str(e)}, "seconds": 0})
                final = {"kind": "error", "code": "api"}
                break
            cost += r["cost_usd"] or 0.0
            sources += r["sources"]
            text = r["text"]
            msgs.append({"role": "assistant", "content": text})
            dialogue.append({"role": "system", "text": text})
            turns.append({"i": i, "person": message, "system": {"type": "text", "text": text, "sources": r["sources"],
                                                                **({"searches": r["searches"]} if "searches" in r else {})},
                          "seconds": round(time.monotonic() - ts, 2)})
            if self.settings.get("single_turn"):    # every fact in the first message, one answer, no simulated person
                final = {"kind": "answered"}
                break
            # typed cases: the same typed-person rules as for FoodPath (own words, every fact, the case's behaviour)
            s = await simulate.respond(chat, sim_model, persona, dialogue, typed=bool(persona.get("typed")))
            sim_cost += s["cost_usd"]
            if persona.get("typed"):
                turns[-1]["contradicted"] = s["contradicted"]
            if s.get("unreadable"):
                turns[-1]["sim_unreadable"] = True
            reply = s["reply"] or "I'm not sure."
            asked = "?" in text                       # the assistant asked the person something
            nudged = any(d["role"] == "person" and d["text"] == NUDGE for d in dialogue)
            # the conversation ends when the simulated person says so, or when the assistant asks nothing and the one
            # follow-up ("Can you name one specific place I can go?") has been asked, or the person would repeat itself
            if s["done"] or (not asked and nudged) or (reply == message and i > 0):
                final = {"kind": "answered"}
                break
            if not asked and not nudged:
                reply = NUDGE                            # advice with no place and no question: ask once for a place
            message = reply
        places, excluded, ex_cost = [], [], 0.0
        if final["kind"] in ("answered", "gave_up") and turns and turns[-1]["system"].get("type") == "text":
            answers = [t["system"]["text"] for t in turns if t["system"].get("type") == "text"]
            places, excluded, answer, ex_cost = await extract.places(chat, self.settings["extractor_model"], answers, persona)
            # no place: an explicit "nothing fits" is an answer; sending the person elsewhere (call 2-1-1, check
            # online) or only delivery is not, and counts as correct for no case
            # an answer that says no place meets the person's needs is "nothing fits", whatever closest options it
            # then lists (kept, marked as alternatives); otherwise a place is a recommendation, and no place is deferral
            final = {"kind": "no_match" if answer == "none_fits" else "plan" if places else "deferred", "answer": answer}
        return {"turns": turns, "final": final, "places": places, "excluded": excluded, "raw_text": text, "sources": sources,
                **({"knowledge_places": kb_places} if kb_places is not None else {}),
                "cost": {"system_usd": round(cost, 5), "extractor_usd": round(ex_cost, 5), "simulator_usd": round(sim_cost, 5)},
                "latency": {"total_s": round(time.monotonic() - t0, 2), "per_turn_s": [t["seconds"] for t in turns]}}
