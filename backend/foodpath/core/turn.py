"""handle_turn: the core's single entry point (design section 5.2).

The research loop *pulled* replies (`env.ask_user` blocked until the simulated person answered). A web API gets one
person message per request, so the loop is inverted: each call appends the new message, runs engine cycles until the
controller asks a question or the plan is committed, and returns the new SessionState plus exactly one final event.
Everything the research loop kept in memory between agent turns lives in SessionState (design decision D2).

One cycle: intake (1 greedy + S sampled) -> grounding -> receivers (cached by projected input) -> joint -> controller
-> ask | commit (search -> repair question | retriever -> plan)."""
from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import json
import re
import time
from typing import AsyncIterator

from foodpath.core.config import EngineConfig
from foodpath.core import allergy as AL
from foodpath.core import cooking as CK
from foodpath.core import general as GN
from foodpath.core import travel as T
from foodpath.core import visit as VD
from foodpath.core import food_kind as FK
from foodpath.core.geo import Gazetteer, miles
from foodpath.core.models import (AnswerEvent, ErrorEvent, LLMRequest, Plan, PlanEvent, PlanItem, QuestionEvent, SearchProgram,
                                  SessionState, Site, StateEvent, StatusEvent)
from foodpath.ports import TurnDeps

from .engine import controller as C
from .engine import grounding as G
from .engine import guide as GD
from .engine.vocab import FIELD_LABEL
from .engine import intake as I
from .engine import planner as P
from .engine import receivers as RC
from .engine import repair as RP
from .engine import retriever as RT
from .engine import wording as W
from .engine.joint import joint_packet
from .engine.packets import Packet, build_packet
from .engine.parsing import canonical
from .engine.vocab import category_help
from .nutrition_qa import service as NQ
from .nutrition_qa.link import pick_candidate
from .engine import reader as RD
from .nutrition_qa import conditions as NC
from .nutrition_qa import picks as PK
from .nutrition_qa import recommend as NR
from .nutrition_qa.text import is_nutrition_question, stated_conditions, stated_living


class EngineError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class Run:
    """Per-request engine context: state, ports, config and call accounting."""

    def __init__(self, state: SessionState, deps: TurnDeps, cfg: EngineConfig, guide_inputs=None):
        self.state, self.deps, self.cfg = state, deps, cfg
        self.guide_inputs = guide_inputs     # engine.guide.GuideInputs from the consented profile; None = guest / no consent
        self.eaten: tuple = ()               # meals/recent.Eaten: the last two days' meal history (meals consent only)
        self.allergies = AL.Allergies()      # core/allergy: the person's allergies (health consent only)
        self.lang = "en"                     # the person's language, for phrasing calls
        self.vocab = deps.sites.vocabulary()
        self.calls_step = 0
        self.read_conditions = None      # nutrition: this message's conditions when already read to route it
        self.visit_pick = False          # this message came with a day picked in the calendar (core/visit.py)
        self.condition_words: list[str] = []
        self.food_names: list[str] = []      # the model's spelling of the foods asked about, when the words failed
        self.reading = None                  # engine/reader.Reading of this message, when the model read it
        self.answered: list[str] | None = None   # the fields of the search question this message replies to
        self.mode: str | None = None         # its nutrition question kind: "check" | "list" | "intro"
        self.offer: str | None = None        # nutrition Q&A could not place it: "unclear" | "search" (nutrition_offer)
        self.search_now = False              # nutrition Q&A: the person chose the food search (its button, or yes)
        self.usage = {"calls": 0, "tokens_in": 0, "tokens_out": 0}

    @property
    def turns_left(self) -> int:
        return self.cfg.max_agent_turns - self.state.agent_turns

    def next_version(self, role: str) -> int:
        self.state.versions[role] = self.state.versions.get(role, 0) + 1
        return self.state.versions[role]

    def _account(self, role: str, results) -> None:
        for r in results:
            self.usage["calls"] += 1
            self.usage["tokens_in"] += r.tokens_in
            self.usage["tokens_out"] += r.tokens_out
            self.deps.metrics.model_call(role, r.seconds, r.tokens_in, r.tokens_out, True)
        self.calls_step += len(results)
        self.state.calls_episode += len(results)

    async def _call(self, req: LLMRequest, n: int):
        try:
            if n:
                return await self.deps.llm.sample(req, n)       # [greedy at 0.0] + n draws at cfg.temperature / top_p
            # no sampled draws (economy mode, call budget, ENGINE_S_DRAWS_*=0): the one draft is still the greedy one, as in
            # the research's propose(s=0); `req` carries the sampling temperature, which made it a random draw at 0.7
            return [await self.deps.llm.complete(LLMRequest(**{**req.__dict__, "temperature": 0.0, "top_p": 1.0}))]
        except Exception as e:   # throttled / unavailable after the adapter's own retries
            self.deps.metrics.model_call(req.role, 0.0, 0, 0, False)
            raise EngineError("model_unavailable", "The assistant is busy right now. Please try again in a moment.") from e

    async def invoke(self, role: str, messages: list[dict], tools, s_draws: int, parse, canon, render, max_tokens: int) -> Packet:
        """1 greedy + s_draws sampled proposals grouped into a candidate packet; degrades to greedy-only when the step or
        conversation call budget would be exceeded (G.7); one retry when every draw is invalid."""
        version = self.next_version(role)
        if s_draws and (self.state.calls_episode + s_draws + 1 > self.cfg.max_calls_episode
                        or self.calls_step + s_draws + 1 > self.cfg.max_calls_step):
            s_draws = 0
        seed = self.cfg.seed * 1000 + version
        req = LLMRequest(role=role, messages=messages, tools=tools, max_tokens=max_tokens, temperature=self.cfg.temperature,
                         top_p=self.cfg.top_p, seed=seed, purpose=role)
        samples = await self._call(req, s_draws)
        self._account(role, samples)
        packet = build_packet(f"{role}#{version}", version, role, samples, parse, canon, render, k_max=self.cfg.k_max)
        if not packet.resolved:
            retry = LLMRequest(**{**req.__dict__, "seed": seed + 500, "purpose": role + ":retry"})
            samples = await self._call(retry, max(s_draws, 1))
            self._account(role, samples)
            packet = build_packet(f"{role}#{version}", version, role, samples, parse, canon, render, k_max=self.cfg.k_max)
            packet.extra["retried"] = True
            if not packet.resolved:
                raise EngineError("invalid_model_output", "Sorry, I had trouble understanding that. Could you say it another way?")
        self.deps.metrics.count("invalid_draws", packet.invalid_count, role=role)
        return packet

    async def greedy_text(self, messages: list[dict], role: str, max_tokens: int = 256) -> str:
        res = await self._call(LLMRequest(role=role, messages=messages, max_tokens=max_tokens, purpose=role), 0)
        self._account(role, res)
        return res[0].text.strip()


# ----------------------------------------------------------------------------------------------------------------
# sender: intake -> receivers -> joint
# ----------------------------------------------------------------------------------------------------------------
def date_note(now: dt.datetime | None = None) -> str:
    """The model cannot know the date: without it, "I need food tomorrow" was read as a guessed weekday (Friday or
    Wednesday, on a Tuesday), the drafts disagreed and "When can you go?" was asked. Indiana time, as the searches use."""
    now = (now or dt.datetime.now(T.TZ)).astimezone(T.TZ)
    return (f"Current date and time: {now.strftime('%A, %B %-d, %Y, %-I:%M %p')} (Indiana time). Read \"today\", "
            "\"tomorrow\" and dates against it; schedule.day is the weekday of the day the person means.")


def intake_messages(run: Run) -> list[dict]:
    system = I.INTAKE_TASK + "\n\nAllowed service_categories values (choose the closest):\n" + category_help(run.vocab.categories)
    user = date_note() + "\n\nConversation so far:\n" + G.conversation_text(run.state)
    note = run.state.last_fallback_request
    if note:
        user += (f"\n\nNote: the last search returned no resources and the person was asked whether their {note} could change. "
                 "Apply their latest answer to the affected need(s): a new value replaces the old one; 'I can change it', 'if needed', "
                 "'flexible' or 'no longer needed' means set that field to \"none\"; 'cannot change' keeps the old value.")
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def origin_location(st) -> dict | str | None:
    """With a starting point set, every need searches its area (or all of Indiana once the person said they can go
    farther), whatever the conversation says about places: the model never decides where."""
    if not st.origin:
        return None
    return I.NONE if st.origin_wide else {"counties": list(st.origin["counties"])}


def centre_programs(st, progs: list[dict]) -> list[dict]:
    """The search area of every program is the starting point's (set here, after the receivers: a model reading the
    location may narrow or drop counties)."""
    if st.origin:
        counties = [] if st.origin_wide else list(st.origin["counties"])
        for p in progs:
            p["arguments"].update(counties=counties, cities=[], zipcodes=[])
    return progs


def mark_no_documents(st, progs: list[dict]) -> list[dict]:
    """The person has no documents at all, said in their words ("I don't have any ID or documents") or by the
    "No documents" chip: each need is searched for places that ask for none. A "none" read from "no preference" or an
    unanswered question is no document filter, as before."""
    tapped = G.chip_picks(st).get("available_documents") == "none"
    if tapped or G.said_none("available_documents", G.person_text(st)):
        for p in progs:
            if not p["arguments"].get("available_documents"):
                p["arguments"]["no_documents"] = True
    return progs


def _near(st) -> tuple[float, float] | None:
    return (st.origin["lat"], st.origin["lon"]) if st.origin else None


async def sender(run: Run, answered: list[str] | None = None, profile_eligibility: tuple[str, ...] = (),
                 profile_documents: tuple[str, ...] = ()) -> Packet:
    """`answered`: the fields the agent's last question asked about, which the new message replies to;
    `profile_eligibility`, `profile_documents`: the signed-in person's saved eligibility tags and documents."""
    cfg, st = run.cfg, run.state
    t0 = time.monotonic()
    intake = await run.invoke("intake", intake_messages(run), I.INTAKE_TOOLS, cfg.s_draws_intake, I.parse_intake, I.canon_intake,
                              I.render_intake, cfg.proposal_max_tokens)
    loc = origin_location(st)
    G.check_intake_packet(st, intake, run.vocab, overrides={("*", "location"): loc} if loc is not None else None, answered=answered)
    G.keep_earlier_values(intake, st.joint, answered, (G.person_messages(st) or [""])[-1])
    G.apply_any_day(intake, G.person_text(st))
    G.apply_profile_eligibility(intake, profile_eligibility)
    G.apply_profile_documents(intake, profile_documents)
    G.apply_picks(intake, G.chip_picks(st))         # tapped chips: exact, after everything read from the words
    if st.visit_date:                               # the day picked in the calendar: exact too
        G.apply_visit_date(intake, VD.weekday(st.visit_date), run.visit_pick)
    run.deps.metrics.stage("intake", time.monotonic() - t0)
    t0 = time.monotonic()
    parts, todo = {}, []
    for role in RC.RECEIVERS:
        key = RC.projection_key(intake, RC.RECEIVER_SCOPE[role])
        cached = st.receiver_cache.get(role)
        if cached is not None and cached["key"] == key:
            parts[role] = Packet.from_dict(cached["packet"])
            run.deps.metrics.count("receiver_cache_hit", role=role)
        else:
            todo.append((role, key))
    spec = RC.RECEIVER_ROLE_SPECS
    packets = await asyncio.gather(*(run.invoke(role, RC.receiver_messages(role, intake, run.vocab), RC.RECEIVER_TOOLS, cfg.s_draws_receivers,
                                                spec[role]["parse"], spec[role]["canon"], spec[role]["render"], cfg.receiver_max_tokens)
                                     for role, _ in todo))
    for (role, key), pkt in zip(todo, packets):
        RC.validate_receiver_packet(role, pkt, intake, run.vocab)
        st.receiver_cache[role] = {"key": key, "packet": pkt.to_dict()}
        parts[role] = pkt
    run.deps.metrics.stage("receivers", time.monotonic() - t0)
    return joint_packet(intake, parts, run.next_version("joint"), cfg.omega_max)


# ----------------------------------------------------------------------------------------------------------------
# person-facing questions
# ----------------------------------------------------------------------------------------------------------------
def _ask(run: Run, packet: Packet, text: str, reason: str, fields: list[str], qid: str, pending: dict,
         unread: list[str] = (), options: list[dict] = (), multi: bool = False) -> list:
    st = run.state
    st.agent_turns += 1
    # the fields it asks about are kept with the question: a "no preference" reply to it stays an answer on every later
    # reading of the conversation, including after an earlier message is edited
    st.messages.append({"role": "agent", "content": text, "fields": list(fields)})
    st.pending = pending
    st.joint = packet.to_dict()
    return [StateEvent(st), QuestionEvent(text=text, reason=reason, fields=fields, qid=qid, unread=list(unread), options=list(options),
                                          multi=multi)]


async def ask_clarification(run: Run, packet: Packet, q: C.Question) -> list:
    st = run.state
    names = I.need_names(packet.greedy.artifact["needs"])
    labels, needs = W.question_targets(q, names)
    pairs = q.scope["pairs"] if q.is_group else [[q.scope.get("need_id", "*"), q.scope.get("field", "")]]
    # asked before and the person answered, yet still not known: their answer could not be read, so say so and ask
    # differently instead of repeating the same question
    # only the fields of the question the message answered: a field asked earlier and still open is asked again plainly
    # ("1. id, 2 i am overweight" answered documents and situation; schedule had been asked before, seen live)
    answered = set(run.answered or ())
    unread = sorted({f for nid, f in pairs if f in answered and st.times_asked(nid, f) > 0}) \
        if st.messages and st.messages[-1]["role"] == "person" else []
    retry = sorted({FIELD_LABEL.get(f, f) for f in unread})
    if q.qid.endswith(":contradiction"):
        text = W.contradiction_text(q, names)
        unread, retry = [], []
    elif q.is_group or retry:   # the standard intake questions: fixed wording with examples, the same every time (and no model call)
        text = W.template_question(labels, needs, retry, st.messages[-1]["content"] if retry else "")
    else:
        draft = await run.greedy_text(W.wording_prompt(G.conversation_text(st), W.instruction_for(q, labels, needs)), "wording")
        text = draft if W.valid_question(draft, labels) else W.template_question(labels, needs)
        if text is not draft:
            run.deps.metrics.count("wording_fallback")
    st.items_used += q.items
    st.asked_qids.append(q.qid)
    if q.qid.endswith(":contradiction"):
        st.asked_qids.append(q.qid.rsplit(":", 1)[0])
    for nid, f in pairs:
        st.mark_asked(nid, f)
    # documents and situation: chips to tap (read exactly, see W.read_picks), several at once, under a short question
    chips = W.chip_options(q.fields, W.situation_extra(getattr(run.deps.sites, "sites", ()))) if run.cfg.chips else []
    if chips and not q.qid.endswith(":contradiction"):
        text = (W.retry_intro(retry, st.messages[-1]["content"]) + "\n" if retry else "") + W.chip_question(q.fields, needs)
    return _ask(run, packet, text, W.reason_for(q, labels, retry), q.fields, q.qid,
                {"kind": "clarify", "qid": q.qid, "fields": q.fields, **({"options": chips} if chips else {})},
                unread=unread, options=chips, multi=bool(chips))


def ask_category(run: Run, packet: Packet) -> list:
    for n in packet.greedy.artifact["needs"]:
        run.state.mark_asked(n["need_id"], "service_categories")
    text = "What kind of help are you looking for today, for example food, a place to stay, or help with a bill?"
    return _ask(run, packet, text, "So I search the right kind of service.", ["service_categories"], "category", {"kind": "category"})


# ----------------------------------------------------------------------------------------------------------------
# repair answers
# ----------------------------------------------------------------------------------------------------------------
async def resolve_repair_reply(run: Run, packet: Packet, message: str) -> tuple[dict, list | None]:
    """Interpret the reply to a fallback (or follow-up) question. Returns (overrides, follow-up events or None)."""
    st, pend = run.state, run.state.pending
    needs = [n for n in packet.greedy.artifact["needs"] if n["need_id"] in pend["asked_ids"]] or packet.greedy.artifact["needs"]
    allowed = {tuple(x) for x in pend["allowed"]}
    raw = await run.greedy_text(RP.resolve_prompt(needs, pend["question"], message), "repair", max_tokens=320)
    overrides, adjustable = RP.interpret_reply(raw, needs, pend["question"], message, allowed, run.vocab)
    if pend["kind"] == "fallback":
        if adjustable and run.turns_left > 2:
            text = RP.followup_question(adjustable, len(packet.greedy.artifact["needs"]))
            events = _ask(run, packet, text, "You said you can change this; I need the new value to search again.",
                          sorted({f for _, f in adjustable}), "fallback_followup",
                          {**pend, "kind": "fallback_followup", "question": text, "allowed": [list(a) for a in adjustable],
                           "overrides": RP.encode_overrides(overrides)})
            return overrides, events
    else:   # follow-up: still vague after a direct question -> no constraint
        overrides = {k: v for k, v in overrides.items() if k in allowed}
        for key in allowed:
            overrides.setdefault(key, I.NONE)
        overrides = {**RP.decode_overrides(pend.get("overrides", [])), **overrides}
    for f in pend["fields"]:
        st.mark_asked("*", RP.FIELD_KEY.get(f, f), count=False)
    return overrides, None


# ----------------------------------------------------------------------------------------------------------------
# commit: search -> repair | retriever -> plan
# ----------------------------------------------------------------------------------------------------------------
MAX_OPTIONS = 4             # other places offered next to the chosen one, per need
TRAVEL_CANDIDATES = 12      # the nearest matches (straight line) whose walking and transit times are looked up
TRAVEL_CACHE_MAX = 300


async def route(run: Run, prog: dict, sites: list[Site]) -> dict:
    """Travel time and level of each site from the starting point: {"trips": {id: Trip dict}, "levels": {id: level}}."""
    st, gaz = run.state, Gazetteer.default()
    origin = (st.origin["lat"], st.origin["lon"])
    depart = T.departure(prog["arguments"].get("schedule"))
    points = {s.site_id: gaz.site_point(s) for s in sites}
    modes = _modes(st)
    own = "+".join(m for m in ("bike", "drive") if m in modes)     # the routes looked up besides walking and transit
    key = lambda p: f"{origin[0]:.5f},{origin[1]:.5f}|{p[0]:.5f},{p[1]:.5f}|{depart:%Y-%m-%dT%H}" + (f"|{own}" if own else "")   # noqa: E731
    todo = [(sid, p) for sid, p in points.items() if p and key(p) not in st.travel_cache]
    if todo:
        t0 = time.monotonic()
        port = run.deps.travel
        trips = await port.trips(origin, [p for _, p in todo], depart, modes) if port else [T.estimate(origin, p, modes) for _, p in todo]
        run.deps.metrics.stage("travel", time.monotonic() - t0)
        for (sid, p), trip in zip(todo, trips):
            st.travel_cache[key(p)] = trip.to_dict()
        st.travel_cache = dict(list(st.travel_cache.items())[-TRAVEL_CACHE_MAX:])
    trips = {sid: st.travel_cache[key(p)] for sid, p in points.items() if p}
    county, area = st.origin.get("county", ""), set(st.origin.get("counties") or ())
    levels = {s.site_id: T.level_of(T.Trip.from_dict(trips[s.site_id]) if s.site_id in trips else None, county in s.counties,
                                    bool(area & set(s.counties)), modes)
              for s in sites}
    return {"trips": trips, "levels": levels}


def _by_time(hit: dict) -> list[str]:
    """Site ids the person agreed to travel to, quickest first."""
    allowed = [sid for sid in hit["site_ids"] if (hit.get("levels") or {}).get(sid) is not None
               and hit["levels"][sid] <= hit.get("_level", 1)]
    minutes = lambda sid: (hit["trips"].get(sid) or {}).get("walk_min") or 1e9   # noqa: E731
    best = lambda sid: T.Trip.from_dict(hit["trips"][sid]).minutes if sid in hit["trips"] else None   # noqa: E731
    return sorted(allowed, key=lambda sid: (best(sid) if best(sid) is not None else minutes(sid), sid))


def next_level(run: Run, progs: list[dict]) -> tuple[int, Site | None, dict | None] | None:
    """The nearest level beyond the agreed one where a need without a place in reach has a match, with that match and
    its trip; all of Indiana for a need with no match in the area searched. None when there is nowhere farther."""
    st = run.state
    nxt, best = None, (None, None)
    for p in progs:
        hit = st.found.get(p["need_id"])
        if not hit:
            if not st.origin_wide and (nxt is None or T.STATE_LEVEL < nxt):
                nxt, best = T.STATE_LEVEL, (None, None)
            continue
        if "levels" not in hit:
            continue
        lv = {sid: l for sid, l in hit["levels"].items() if l is not None}
        if not lv or min(lv.values()) <= st.travel_level:
            continue
        level = min(lv.values())
        if nxt is None or level < nxt:
            sid = min((s for s in lv if lv[s] == level), key=lambda s: T.Trip.from_dict(hit["trips"][s]).minutes or 1e9
                      if s in hit["trips"] else 1e9)
            nxt, best = level, (run.deps.sites.get(sid), hit["trips"].get(sid))
    return (nxt, *best) if nxt is not None else None


def _modes(st) -> tuple[str, ...]:
    return tuple(st.travel_modes or ())


def ask_mode(run: Run, packet: Packet) -> list:
    """How the person gets there, asked once before the first search (no model call; a saved profile answers it): it
    decides which travel time counts and so how far the search reaches."""
    st = run.state
    st.agent_turns += 1
    st.messages.append({"role": "agent", "content": T.MODE_QUESTION, "kind": "mode"})
    st.pending, st.joint = {"kind": "mode"}, packet.to_dict()
    return [StateEvent(st), QuestionEvent(text=T.MODE_QUESTION, reason=T.MODE_REASON, fields=["travel_mode"], qid="travel_mode",
                                          options=list(T.MODE_OPTIONS) if run.cfg.chips else [], multi=bool(run.cfg.chips))]


def ask_cook(run: Run, packet: Packet) -> list:
    """Whether they can cook or heat food today, asked once before the first food search (no model call)."""
    st = run.state
    st.agent_turns += 1
    st.messages.append({"role": "agent", "content": CK.QUESTION, "kind": "cook"})
    st.pending, st.joint = {"kind": "cook"}, packet.to_dict()
    return [StateEvent(st), QuestionEvent(text=CK.QUESTION, reason=CK.REASON, fields=["cooking"], qid="cooking",
                                          options=list(CK.OPTIONS) if run.cfg.chips else [])]


def _food_need(packet: Packet) -> bool:
    return any("Food Assistance" in (n.get("service_categories") or []) for n in packet.greedy.artifact.get("needs", []))


async def before_search(run: Run, packet: Packet) -> list:
    """The questions a food search needs that no model reads (how they get there, whether they can cook), then the search."""
    st = run.state
    if st.origin and st.travel_modes is None:
        said = T.said_modes([m["content"] for m in st.messages if m.get("role") == "person"])
        if said is None:
            return ask_mode(run, packet)
        st.travel_modes = list(said)        # already said in their words: the answer, as if tapped
    if st.origin and st.cooking is None and _food_need(packet):
        return ask_cook(run, packet)
    return [StatusEvent("search", "Checking places and hours…")] + await commit(run, packet)


def travel_question(run: Run, packet: Packet, progs: list[dict]) -> list | None:
    """A need with no place within the level agreed so far: ask before going one level farther (to the nearest level
    that has a match). None when every need has a place in reach, or the person said no, or there is nowhere farther."""
    st = run.state
    found = None if st.travel_declined else next_level(run, progs)
    if found is None:
        return None
    nxt, site, trip = found
    text = T.relax_question(st.travel_level, nxt, site.name if site else "", site.city if site else "",
                            T.Trip.from_dict(trip) if trip else None, st.origin.get("county", ""), _modes(st))
    return _ask(run, packet, text, "Each time I look farther away, I check with you first.", ["travel"], f"travel:{nxt}",
                {"kind": "travel", "level": nxt}, options=[{"id": "yes", "label": "Yes"}, {"id": "no", "label": "No"}])


def _visit_date(st, items) -> str:
    """The picked day, when the plan's place was searched for its weekday (see core/visit.DatedSites)."""
    if not st.visit_date:
        return ""
    day = VD.weekday(st.visit_date)
    item = next((i for i in items if i.site), None)
    sch = (item.program.get("schedule") if item else None) or {}
    return st.visit_date if isinstance(sch, dict) and str(sch.get("day", ""))[:3] == day else ""


def _search(run: Run, programs: list[dict]) -> list[list[Site]]:
    t0 = time.monotonic()
    near = _near(run.state)
    limit = TRAVEL_CANDIDATES if near else run.cfg.result_limit
    out = [run.deps.sites.search(SearchProgram.from_args(p["arguments"]), limit=limit, near=near) for p in programs]
    run.deps.metrics.stage("search", time.monotonic() - t0)
    return out


async def finish(run: Run, packet: Packet, progs: list[dict]) -> list:
    st, sites = run.state, run.deps.sites
    results, kinds = [], []
    # groceries or a meal (core/food_kind): what they asked for, else whether they can cook; the other kind stays as options
    kind = FK.wanted([m["content"] for m in st.messages if m.get("role") == "person"], st.cooking)
    for p in progs:
        hit = st.found.get(p["need_id"])
        ids = (_by_time({**hit, "_level": st.travel_level}) if "levels" in hit else hit["site_ids"]) if hit else []
        found = [s for s in (sites.get(i) for i in ids) if s is not None]
        food = "Food Assistance" in (p["arguments"].get("service_categories") or [])
        ranked = RT.rank_by_kind(RT.rank_by_fit(found, p["arguments"]), p["arguments"], kind if food else None)
        results.append(ranked)
        kinds.append(kind if food else None)
    picked: list[str] = []
    near = _near(st)
    if any(results) and near is None:   # with a starting point the nearest place the person fits is taken, no model call
        handoff = "\n".join(f"{p['need_id']}: search_resources({json.dumps(p['arguments'], ensure_ascii=False)})" for p in progs)
        t0 = time.monotonic()
        rpk = await run.invoke("retriever", RT.retriever_messages(handoff, handoff, results), RT.RETRIEVER_TOOLS, run.cfg.s_draws_retriever,
                               RT.parse_retriever, RT.canon_retriever, RT.render_retriever, run.cfg.proposal_max_tokens)
        run.deps.metrics.stage("retriever", time.monotonic() - t0)
        choice = rpk.greedy.artifact
        if not choice.get("empty"):
            picked = choice["resource_ids"]     # free-text model message is not shown: it is not validated
    chosen = RT.choose_sites(picked, results, [p["arguments"] for p in progs], kinds)
    names = I.need_names(packet.greedy.artifact["needs"])
    gaz = Gazetteer.default()

    def distance(site):
        point = gaz.site_point(site) if site and near else None
        return round(miles(near, point), 1) if point else None
    def travel(p, site):
        hit = st.found.get(p["need_id"]) or {}
        trip = (hit.get("trips") or {}).get(site.site_id) if site else None
        return {**trip, "level": hit["levels"].get(site.site_id), "modes": list(_modes(st))} if trip else None

    def note(p, site):
        if site:
            return ""
        hit = st.found.get(p["need_id"]) or {}
        if hit.get("levels"):
            return f"Nothing that matches is within {T.level_text(st.travel_level, _modes(st))}."
        return "No place matched these requirements."
    farther = next_level(run, progs) if near and not all(chosen) else None

    def trace(p, site):
        if site:
            return None
        hit = st.found.get(p["need_id"]) or {}
        area = "Indiana" if st.origin_wide else "your area (counties within 30 miles)" if near else "the place you named"
        reach = None
        if near:
            far = ""
            if farther and farther[1]:
                trip = T.trip_text(T.Trip.from_dict(farther[2]), _modes(st)) if farther[2] else ""
                far = f"{farther[1].name} in {farther[1].city}" + (f", {trip}" if trip else "")
            reach = {"label": T.level_text(st.travel_level, _modes(st)), "count": len(_by_time({**hit, "_level": st.travel_level})) if hit else 0,
                     "farther": far or (T.level_text(farther[0], _modes(st)) if farther else "")}
        return RP.explain(sites, p["arguments"], area, reach)
    def options(p, site, ranked):
        return [{"site": s.to_dict(), "travel": travel(p, s), "distance_miles": distance(s)}
                for s in ranked if site and s.site_id != site.site_id][:MAX_OPTIONS]
    def guide(p, site):
        """What to take from the place: the profile's health and living limits plus what this conversation established
        (an eligibility like "homeless" in the search program lets the guide assume no kitchen or fridge)."""
        if run.deps.nutrition is None or site is None:
            return None
        base = run.guide_inputs or GD.GuideInputs()
        confirmed = NR.guide_conditions(st.nq_conditions.get("known", []), st.nq_conditions.get("unknown", []),
                                        run.deps.nutrition_qa) if run.deps.nutrition_qa else []
        inputs = GD.GuideInputs(conditions=list(dict.fromkeys(list(base.conditions) + confirmed)), dietary=list(base.dietary),
                                living=list(dict.fromkeys(list(base.living) + CK.living_flags(st.cooking))),
                                eligibility=sorted(set(base.eligibility) | set(p["arguments"].get("eligibility") or [])))
        return GD.build_guide(site, inputs, run.deps.nutrition)

    items = [PlanItem(p["need_id"], names.get(p["need_id"], p["need_id"]), site, p["arguments"], note(p, site), distance(site),
                      travel(p, site), options(p, site, ranked), trace(p, site), guide(p, site))
             for p, site, ranked in zip(progs, chosen, results)]
    for item, wanted in zip(items, kinds):          # the other kind of food place, because none of the wanted kind fits
        item.substitute = FK.substitute(item.site, wanted)
        if item.substitute:
            item.note = FK.SUBSTITUTE_NOTE[item.substitute]
    await add_pick_lists(run, items)
    complete = all(i.site for i in items)
    swapped = next((i.substitute for i in items if i.substitute), "")
    message = (("I found no food pantry that fits, so here is a place that serves hot meals." if swapped == "meal" else
                "I found no place serving hot meals that fits, so here is a food pantry." if swapped else
                "Here is what I found for you.") if complete else
               "I found places for some of your needs; for the others nothing matched your requirements." if any(chosen) else
               "I could not find a place that matches all of your requirements.")
    plan = Plan(items=items, message=message, site_data_version=sites.version(), complete=complete,
                farther=T.level_text(farther[0], _modes(st)) if farther else "", visit_date=_visit_date(st, items))
    st.agent_turns += 1
    st.messages.append({"role": "agent", "content": "Recommended: " + ", ".join(i.site.name for i in items if i.site) if any(chosen) else message})
    # a "yes" to the plan's offer to look farther is read like a reply to the travel question
    st.latest_plan, st.done, st.pending = plan.to_dict(), True, {"kind": "travel", "level": farther[0]} if farther else None
    st.joint = packet.to_dict()
    return [StateEvent(st), PlanEvent(plan)]


async def add_pick_lists(run: Run, items: list) -> None:
    """A pantry that lists its foods gets a pick list in its guide: each food checked against the person's conditions
    with the NGQA rules (nutrition_qa/picks), one phrasing call per food at most. A failure only leaves it out."""
    kb, st = run.deps.nutrition_qa, run.state
    if kb is None:
        return
    base = run.guide_inputs or GD.GuideInputs()
    conditions = PK.condition_ids(list(base.conditions) + list(base.dietary), st.nq_conditions.get("known", []), kb)
    no_kitchen = "no_kitchen" in base.living or "no_kitchen" in CK.living_flags(st.cooking)
    for item in items:
        if not (item.guide and item.guide.get("kind") == "pantry" and item.site and item.site.foods):
            continue
        try:
            picks = await PK.pick_list(list(item.site.foods), conditions, kb, run.deps.nutrition, no_kitchen, run.lang, run.deps.llm,
                                       run.eaten, run.allergies)
        except Exception:
            run.deps.metrics.count("pick_list_failed")
            continue
        if picks:
            item.guide = {**item.guide, "picks": picks}


async def commit(run: Run, packet: Packet) -> list:
    """Search the greedy interpretation's programs; ask a repair question for unmatched needs, else finish."""
    st, cfg = run.state, run.cfg
    progs = mark_no_documents(st, centre_programs(st, P.programs_for(packet.greedy.artifact)))
    if not progs:
        if run.turns_left > 2:
            return ask_category(run, packet)
        raise EngineError("unresolved", "Sorry, I could not work out what kind of help you need. Could you describe it in a few words?")
    todo = [p for p in progs if p["need_id"] not in st.found]
    if todo:
        key = canonical([p["arguments"] for p in todo])
        if key in st.executed_programs:      # same search again would return the same nothing
            return await finish(run, packet, progs)
        st.executed_programs.append(key)
        st.agent_turns += 1
        results = _search(run, todo)
        for p, r in zip(todo, results):
            if r:
                st.found[p["need_id"]] = {"arguments": p["arguments"], "site_ids": [s.site_id for s in r]}
                if st.origin:
                    st.found[p["need_id"]].update(await route(run, p, r))
        st.messages.append({"role": "system", "content": "; ".join(
            f"search for {p['arguments']['service_categories'][0]}: " + (f"{len(r)} places matched" if r else "no resources matched")
            for p, r in zip(todo, results))})
        empty = [p for p, r in zip(todo, results) if not r]
        if empty:
            diagnosis = RP.diagnose_relaxation(run.deps.sites, [p["arguments"] for p in empty], cfg,
                                               exclude=("location",) if st.origin else ())   # distance: the travel levels
            if run.turns_left > 2 and st.repair_rounds < cfg.max_repair_rounds:
                names = I.need_names(packet.greedy.artifact["needs"])
                fq = RP.fallback_question([p["need_id"] for p in empty], names, diagnosis, st.fb_asked)
                if fq:
                    text, asked_ids, fields = fq
                    st.repair_rounds += 1
                    st.last_fallback_request = ", ".join(sorted({RP.FIELD_WORD[f] for f in fields}))
                    allowed = [[nid, RP.FIELD_KEY.get(f, f)] for nid in asked_ids for f in st.fb_asked.get(nid, [])]
                    return _ask(run, packet, text, "No places matched all of your requirements.",
                                sorted({RP.FIELD_KEY.get(f, f) for f in fields}), "fallback",
                                {"kind": "fallback", "question": text, "asked_ids": asked_ids, "fields": fields, "allowed": allowed})
    if st.origin:
        ask = travel_question(run, packet, progs)
        if ask:
            return ask
    return await finish(run, packet, progs)


# ----------------------------------------------------------------------------------------------------------------
# nutrition questions: answered beside the search, which stays where it was
# ----------------------------------------------------------------------------------------------------------------
START_QUESTION = "Where are you starting from?"
START_REASON = "I look for places near where you start, and work out walking and bus times from there."
NUTRITION_OFF = "I can't answer nutrition questions yet. I can help you find food near you: tell me your city or ZIP code."


_FIND_HELP = re.compile(r"\b(find|need|looking for|where|near me|pantry|pantries|food bank|meals?|help (me )?(get|find))\b", re.I)
CONDITION_OPTIONS = ("diabetes", "hypertension", "obesity", "low_salt_diet", "renal_diet")   # offered as buttons


def nutrition_route(state: SessionState, message: str, run_kb=None) -> str | None:
    """'pick' (the reply chooses one of the foods offered), 'condition' (the reply to "which condition should I check?"),
    'question' (a nutrition question) or None (the search)."""
    pend = state.pending or {}
    if pend.get("kind") == "nutrition_food":
        if pick_candidate(message, pend["candidates"]):
            return "pick"
        state.pending = pend.get("resume")       # not a choice: whatever was waiting before is waiting again
    if pend.get("kind") == "nutrition_condition":
        # a condition, "none of these" or "I don't know" all answer it; only a new nutrition question or a request
        # for help moves on ("i don't know, i am overwrighted" went to the food search, seen live)
        named = run_kb is not None and any(stated_conditions([message], run_kb))
        if named or not (is_nutrition_question(message, run_kb) or _FIND_HELP.search(message)):
            return "condition"
        state.pending = pend.get("resume")
    if state.nq_last and run_kb is not None and not _FIND_HELP.search(message) and not is_nutrition_question(message, run_kb):
        # "Check it for diabetes instead", "I also have high blood pressure": the last food again. While the search
        # waits for an answer only the button's wording counts ("I'm diabetic" may answer its situation question).
        if NC.RECHECK.search(message):
            return "recheck"
        if not (state.pending or {}).get("kind") in ("clarify", "fallback", "fallback_followup", "travel", "category"):
            if any(stated_conditions([message], run_kb)):
                return "recheck"
            if NC.might_name_one(message):
                return "recheck?"       # "I also am kinda big": the model decides (handle_turn)
    return "question" if is_nutrition_question(message, run_kb) else None


SEARCH_PENDING = ("clarify", "fallback", "fallback_followup", "travel", "category", "mode", "cook", "saved")


def _context(st: SessionState) -> tuple[str, str]:
    """The app's previous message and what kind it was, for the reader."""
    pend = (st.pending or {}).get("kind")
    last = next((m for m in reversed(st.messages) if m["role"] == "agent"), None)
    if last is None:
        return "", ""
    kind = ("food_choice" if pend == "nutrition_food" else "condition_question" if pend == "nutrition_condition" else
            "nutrition_answer" if last.get("kind") == "nutrition" else "search_question" if pend in SEARCH_PENDING else "")
    return last["content"], kind


# the explicit ways from nutrition Q&A to the food search: the answer's "Find a food pantry near me" button (it sends the
# quick reply "I need food today"), in English and Spanish, and the offer's own button
FIND_FOOD = {"i need food today", "necesito comida hoy", "find a food pantry near me", "buscar una despensa de comida cerca"}
_YES = re.compile(r"^\s*(?:yes|yeah|yep|sure|ok(?:ay)?|please|s[ií])\b", re.I)
_NO = re.compile(r"^\s*(?:no|nope|not now|no thanks|no preference|skip)\b", re.I)


def _norm(text: str) -> str:
    return re.sub(r"[^\w\s]", "", text or "").strip().lower()


def in_nutrition(st: SessionState) -> bool:
    """The conversation is in nutrition Q&A: the app's last message was a nutrition one and no search question waits
    for an answer (a nutrition question asked in the middle of a search leaves that search's question waiting)."""
    last = next((m for m in reversed(st.messages) if m["role"] == "agent"), None)
    return last is not None and last.get("kind") == "nutrition" and (st.pending or {}).get("kind") not in SEARCH_PENDING


def offer_choice(message: str, kb) -> str | None:
    """The reply to "Did you want to find a food pantry instead?": 'search', 'ask' (keep asking about food) or None (a
    new message, read as usual)."""
    m = _norm(message)
    short = len(m.split()) <= 4        # "yes please", "no thanks"; a longer reply is a message of its own
    if m in FIND_FOOD or m == _norm(kb.texts["offer_search_option"]) or (short and _YES.search(message)):
        return "search"
    if m == _norm(kb.texts["offer_ask_option"]) or (short and _NO.search(message)):
        return "ask"
    return None


async def route_message(run: Run, message: str) -> str | None:
    """route_nutrition, with the rule that nutrition Q&A never starts the food search by itself: there a message that
    would have gone to the search is either a nutrition question after all ("how should I eat them without a kitchen",
    read as a search) or gets 'offer': the app says it could not tell, or that it sounds like a search, and asks whether
    to search. Only the person's choice starts the search (run.search_now): the answer's "Find a food pantry near me"
    button, or the offer's."""
    st, kb = run.state, run.deps.nutrition_qa
    pend = (st.pending or {}).get("kind")
    nut = kb is not None and in_nutrition(st)
    if kb is not None and pend == "nutrition_offer":
        choice = offer_choice(message, kb)
        st.pending = st.pending.get("resume")
        if choice == "search":
            run.search_now = True
            return None
        if choice == "ask":
            return "offer_ask"
    elif nut and _norm(message) in FIND_FOOD:
        run.search_now = True
        return None
    route = await route_nutrition(run, message)
    if route is None and run.reading is not None and run.reading.route == "other" \
            and (st.pending or {}).get("kind") not in SEARCH_PENDING:
        return "general"         # neither a search nor a nutrition question: a short general reply, then the two features
    if route == "question" and run.mode in (None, "check") and stated_living([message]) and RD.LIST_WORDS.search(message):
        run.mode = "list"        # "I have beans and rice but no kitchen, how should I eat them": what works without one
    if route is not None or not nut:
        return route
    r = run.reading
    if r is not None and r.route == "food_search" and not RD.SEARCH_WORDS.search(message) and RD.LIST_WORDS.search(message):
        run.mode = "check" if r.foods else "list"      # asks what or how to eat, with no word of finding help
        return "question"
    run.offer = "search" if r is not None and r.route == "food_search" and r.new_search else "unclear"
    return "offer"


async def route_nutrition(run: Run, message: str) -> str | None:
    """'pick' | 'condition' | 'recheck' | 'question' | 'crisis' | 'medical', or None for the search. Replies to the app's
    own questions and buttons are read in code; any other message by one model call (engine/reader.py), whose reading
    is kept on the run; the word lists decide when the model cannot be reached."""
    st, kb = run.state, run.deps.nutrition_qa
    pend = (st.pending or {}).get("kind")
    if kb is None:
        return nutrition_route(st, message, kb)
    if pend == "nutrition_food" and pick_candidate(message, st.pending["candidates"]):
        return "pick"
    if pend == "travel" and T.yes_no(message) is not None:
        return None
    if st.nq_last and NC.RECHECK.search(message) and not RD.CRISIS.search(message):
        return "recheck"                     # the Change button's wording
    context, kind = _context(st)
    ask = lambda msgs: run.greedy_text(msgs, "reader", max_tokens=220)   # noqa: E731
    reading = await RD.read(message, context, kb, ask, kind)
    if reading is None:                      # the model is down or unreadable: the word lists
        route = nutrition_route(st, message, kb)
        if route == "recheck?":
            run.read_conditions = await NC.read_conditions(
                message, kb, lambda msgs: run.greedy_text(msgs, "nutrition_conditions", max_tokens=200))
            route = "recheck" if any(run.read_conditions[:2]) else None
        return route
    run.reading = reading
    run.read_conditions = (reading.conditions, reading.other_conditions, reading.said, reading.foods)
    if pend == "nutrition_food":
        st.pending = st.pending.get("resume")     # not a choice of the foods offered: whatever waited before waits again
    if reading.route in ("crisis", "medical"):
        return reading.route
    if pend == "nutrition_condition" and reading.route in ("condition_only", "food_check", "other", "food_search") \
            and not (reading.route == "food_search" and _FIND_HELP.search(message)):
        return "condition"                   # "i don't know, i am overwrighted" answers "which condition?"
    if pend == "nutrition_condition":
        st.pending = st.pending.get("resume")
    if reading.route == "condition_only":
        if st.nq_last:
            return "recheck"
        if pend in SEARCH_PENDING:
            return None                      # "I'm diabetic" answering the search's situation question
        run.mode = "list"                    # "I have diabetes": what to eat with it
        return "question"
    if reading.route in ("food_check", "food_list", "nutrition_intro"):
        run.mode = {"food_check": "check", "food_list": "list", "nutrition_intro": "intro"}[reading.route]
        return "question"
    return None


def _without_note(text: str, kb) -> str:
    """The answer without the fixed "not medical advice" line the nutrition module ends every answer with."""
    return text.strip().removesuffix(kb.texts["disclaimer"]).strip()


def _condition_label(kb, cid: str) -> str:
    return kb.requirements[cid]["label"].capitalize() if cid in kb.requirements else cid.capitalize()


def condition_options(kb) -> list[dict]:
    return [{"id": c, "label": _condition_label(kb, c)} for c in kb.requirements] + [{"id": "none", "label": kb.texts["condition_none"]}]


async def update_conditions(run: Run, message: str, route: str) -> None:
    """Read this message's conditions (words first, the model only when needed) into st.nq_conditions."""
    st, kb = run.state, run.deps.nutrition_qa
    if route == "pick":
        return
    ask = lambda msgs: run.greedy_text(msgs, "nutrition_conditions", max_tokens=200)   # noqa: E731
    weak = route == "question" and NC.weak_foods(message, kb)
    known, unknown, said, foods = run.read_conditions if run.read_conditions is not None else \
        await NC.read_conditions(message, kb, ask, force=route in ("condition", "recheck"), foods=weak)
    run.condition_words, run.food_names = said, foods
    cur = st.nq_conditions or {"known": [], "unknown": []}
    if route == "recheck" and (NC.INSTEAD.search(message) or NC.NONE_WORDS.search(NC.RECHECK.sub(" ", message))):
        cur = {"known": [], "unknown": [], "since": len(st.messages)}     # earlier messages no longer count
    # conditions said anywhere else in the conversation since then ("I'm diabetic, I need food") count too
    said = stated_conditions([m["content"] for m in st.messages[cur.get("since", 0):] if m["role"] == "person"], kb)
    st.nq_conditions = {"known": list(dict.fromkeys(cur["known"] + said[0] + known)),
                        "unknown": list(dict.fromkeys(cur["unknown"] + said[1] + unknown)), "since": cur.get("since", 0)}


def _last_search_question(st: SessionState) -> str | None:
    return next((m["content"] for m in reversed(st.messages) if m["role"] == "agent" and m.get("kind") != "nutrition"), None)


def _offer_choices(kb) -> list[dict]:
    return [{"id": "pantry_search", "label": kb.texts["offer_search_option"]},
            {"id": "nutrition_ask", "label": kb.texts["offer_ask_option"]}]


async def general_answer(run: Run, message: str, lang: str, kind: str) -> list:
    """A message that is neither a food search nor a nutrition question (core/general.py): one plain model call answers
    it in general and points to the two features, shown as the offer's buttons; the search starts only from a button
    (or a yes). The fixed "couldn't tell" text when the model fails. `kind` keeps a nutrition conversation in nutrition
    Q&A; 'general' messages are no search evidence either."""
    st, kb = run.state, run.deps.nutrition_qa
    history = st.messages[:-1] if st.messages and st.messages[-1]["role"] == "person" else st.messages
    try:
        text = GN.clean(await run.greedy_text(GN.prompt(message, history, lang), "general", max_tokens=220))
    except EngineError:
        text = None
    reason = "answered" if text else "fallback"
    text = text or kb.texts["offer_unclear"]
    st.pending = {"kind": "nutrition_offer", "resume": st.pending}
    st.messages.append({"role": "agent", "content": text, "kind": kind})
    run.deps.metrics.count("general_reply", reason=reason)
    return [StateEvent(st), QuestionEvent(text=text, reason="So I only search for a pantry if you want one.", fields=[],
                                          qid="nutrition_offer", options=_offer_choices(kb))]


async def nutrition_answer(run: Run, message: str, route: str, lang: str) -> list:
    """One nutrition reply (core/nutrition_qa). The search's pending question, if any, stays pending and is offered again
    as a follow-up. Metrics carry the question type, verdict, graph sizes and template use only: never the question,
    the foods or the conditions."""
    st, kb, t0 = run.state, run.deps.nutrition_qa, time.monotonic()
    if route == "offer":        # could not place it: say so, and ask before any search (never started from here)
        text = kb.texts["offer_search" if run.offer == "search" else "offer_unclear"]
        st.pending = {"kind": "nutrition_offer", "resume": st.pending}
        st.messages.append({"role": "agent", "content": text, "kind": "nutrition"})
        run.deps.metrics.count("nutrition_offer", reason=run.offer or "unclear")
        return [StateEvent(st), QuestionEvent(text=text, reason="So I only search for a pantry if you want one.", fields=[],
                                              qid="nutrition_offer", options=_offer_choices(kb))]
    if route == "general":
        return await general_answer(run, message, lang, kind="nutrition" if in_nutrition(st) else "general")
    if route == "offer_ask":
        st.messages.append({"role": "agent", "content": kb.texts["intro"], "kind": "nutrition"})
        return [StateEvent(st), AnswerEvent(text=kb.texts["intro"], question_type="intro", note=kb.texts["disclaimer"])]
    if route in ("crisis", "medical"):      # support or a referral, never advice; whatever the search waits for still waits
        reply = (f"{kb.texts['list_crisis']}\n\n{kb.texts['list_crisis_more']}" if route == "crisis"
                 else kb.texts["referral"])
        st.messages.append({"role": "agent", "content": reply, "kind": "nutrition"})
        q = _last_search_question(st) if st.pending else None
        follow = [{"text": kb.texts["resume"].format(question=q)}] if q else []
        run.deps.metrics.count("nutrition_qa", question_type=route, verdict="none", template="1")
        return [StateEvent(st), AnswerEvent(text=reply, follow_ups=follow, question_type=route,
                                            note="" if route == "crisis" else kb.texts["disclaimer"])]
    pend = st.pending or {}
    resume = pend.get("resume") if route in ("pick", "condition") else st.pending
    question, chosen, foods = message, {}, None
    if route == "pick":
        question, chosen = pend["question"], {**pend["chosen"], str(pend["slot"]): pick_candidate(message, pend["candidates"])}
        foods = pend.get("foods")
    elif route == "condition":
        question, chosen, foods = pend["question"], pend["chosen"], pend.get("foods")
    elif route == "recheck":
        question, chosen, foods = st.nq_last["question"], st.nq_last["chosen"], st.nq_last.get("foods")
    st.pending = resume
    if kb is None:
        reply, r = NUTRITION_OFF, None
    else:
        await update_conditions(run, message, route)
        if route == "question" and run.condition_words:
            question = NC.without(question, run.condition_words)
        if route == "question" and run.food_names:
            foods = run.food_names
        known, unknown = st.nq_conditions["known"], st.nq_conditions["unknown"]
        mode = run.mode if route == "question" else None
        r = await NQ.answer_nutrition_question(question, kb, known, unknown, lang, run.deps.llm, chosen,
                                               None if mode == "list" else foods, mode, run.eaten, run.allergies)
        if (r.foods and not r.needs_clarification) or r.recommend:
            st.nq_last = {"question": question, "chosen": chosen, "foods": foods}
        if r.llm_result:
            run._account("nutrition_qa", [r.llm_result])
        elif r.llm_calls:
            run.deps.metrics.model_call("nutrition_qa", 0.0, 0, 0, False)
        run.deps.metrics.stage("nutrition_qa", time.monotonic() - t0, question_type=r.question_type)
        run.deps.metrics.count("nutrition_qa", question_type=r.question_type, verdict=r.verdict or "none",
                               template="1" if r.used_template else "0")
        run.deps.metrics.count("nutrition_qa_nodes_before", r.nodes_before)
        run.deps.metrics.count("nutrition_qa_nodes_after", r.nodes_after)
        reply = _without_note(r.answer, kb)     # the note goes with the answer, not in its text
        if r.recommend:        # "what should I eat?": recommended / not recommended lists from the pantry guide
            # living limits said since the conditions were last reset ("no kitchen or refrigerator"), or the cooking answer
            since = (st.nq_conditions or {}).get("since", 0)
            living = list(dict.fromkeys(stated_living([m["content"] for m in st.messages[since:] if m["role"] == "person"])
                                        + CK.living_flags(st.cooking)))
            text, _ = NR.build(question, known, unknown, kb, run.deps.nutrition, living)
            reply = text
        if r.needs_condition and route == "condition":   # asked once already and still none: say so, don't ask again
            reply = kb.texts["condition_unknown"].format(food=" and ".join(r.foods) or "this food")
        elif r.needs_condition:
            options = [{"id": c, "label": _condition_label(kb, c)} for c in CONDITION_OPTIONS if c in kb.requirements]
            options.append({"id": "none", "label": kb.texts["condition_none"]})
            st.pending = {"kind": "nutrition_condition", "question": question, "chosen": chosen, "foods": foods, "resume": resume}
            st.messages.append({"role": "agent", "content": reply, "kind": "nutrition"})
            return [StateEvent(st), QuestionEvent(text=reply, reason="So I check the food against what matters for you.", fields=[],
                                                  qid="nutrition_condition", options=options)]
        if r.needs_clarification:
            link = r.needs_clarification[0]
            options = [{"id": code, "label": kb.foods[code].desc} for code, _ in link.candidates]
            text = reply + " " + " ".join(f"{i + 1}. {o['label']}." for i, o in enumerate(options))
            st.pending = {"kind": "nutrition_food", "question": question, "slot": link.slot, "chosen": chosen, "foods": foods,
                          "candidates": options, "resume": resume}
            st.messages.append({"role": "agent", "content": text, "kind": "nutrition"})
            return [StateEvent(st), QuestionEvent(text=text, reason="So I check the right food.", fields=[], qid="nutrition_food",
                                                  options=options)]
    st.messages.append({"role": "agent", "content": reply, "kind": "nutrition"})
    follow = []
    if resume and (q := _last_search_question(st)):
        follow = [{"text": (kb.texts["resume"] if kb else "Back to finding help: {question}").format(question=q)}]
    checked = []
    crisis = bool(r and r.recommend and NR.CRISIS.search(question))     # support only: nothing to tailor
    if r and (r.foods or r.recommend) and not r.needs_condition and not crisis:   # what it checked against, and a way to change it
        checked = [{"id": c, "label": _condition_label(kb, c)} for c in st.nq_conditions["known"]] + \
                  [{"id": f"other:{n}", "label": f"{n.capitalize()} {kb.texts['not_covered']}"} for n in st.nq_conditions["unknown"]]
    return [StateEvent(st), AnswerEvent(text=reply, sources=list(r.sources) if r else [], follow_ups=follow,
                                        note=kb.texts["disclaimer"] if kb else "",
                                        question_type=r.question_type if r else "", verdict=r.verdict if r else None,
                                        conditions=checked,
                                        condition_options=condition_options(kb) if checked or (r and r.recommend and not crisis) else [])]


async def handle_turn(state: SessionState, message: str, deps: TurnDeps, cfg: EngineConfig,
                      usage: dict | None = None, profile_eligibility: tuple[str, ...] = (),
                      edit_index: int | None = None, origin: dict | None = None, guide_inputs=None,
                      lang: str = "en", ask_start: bool = False, travel_modes: tuple[str, ...] | None = None,
                      profile_documents: tuple[str, ...] = (), profile_conditions: tuple[str, ...] = (),
                      cooking: str | None = None, eaten: tuple = (), allergies=None,
                      visit_date: str | None = None) -> AsyncIterator:
    """Yields StatusEvent(...) during work, then StateEvent(new state) and exactly one final event
    (QuestionEvent | PlanEvent), or a single ErrorEvent (the caller must not save the state then).
    `usage`, when given, receives the model calls and tokens spent (for the spend breaker).
    `edit_index`: `message` replaces person message number edit_index (1-based) instead of being added; later messages
    are kept and the whole conversation is read again (the caller has checked that the message exists).
    `origin`: the starting point (core/geo.Origin as a dict); a new one makes earlier searches stale.
    `guide_inputs`: engine.guide.GuideInputs (health conditions, diets, living limits) from the consented profile, for
    the plan's pantry guide; None still gets a guide (from the conversation alone).
    A nutrition question ("Can I eat canned chili with my diabetes?") is answered instead (AnswerEvent, or a
    QuestionEvent asking which food was meant); the search and its pending question are left as they were.
    `lang`: the person's language, for the nutrition answer's phrasing.
    `travel_modes`: how the signed-in person can travel, from their saved profile: the travel question is then not asked.
    `profile_documents`: the IDs and papers saved on the account page (answer the documents question);
    `profile_conditions`: the health conditions saved there, which nutrition answers check against (shown with them,
    to confirm or change) and the plan's guide uses, until the person changes them in the conversation.
    `cooking`: whether they can cook or heat food (core/cooking), saved on the account.
    `eaten`: what they ate in the last two days (meals/recent.Eaten, from the meal history), for the food advice's wording.
    `allergies`: core/allergy.Allergies saved on the account: food answers and the plan's pick list alert on them.
    Saved answers (travel, documents, eligibility tags, cooking) are not used silently: the first search asks once
    "Last time you told me: ... Is this still right?"; "Change" asks the questions again.
    `visit_date`: the day picked in the app's calendar (YYYY-MM-DD, any year): searches for that weekday are placed on
    that date, so a monthly or one-off schedule is checked for the right week; a past date gets an ErrorEvent
    ("past_date"). It is kept for the conversation until another one is picked or the day has passed."""
    t_start = time.monotonic()
    if visit_date is not None:
        day, problem = VD.read(visit_date)
        if problem:
            yield ErrorEvent("past_date" if day is None and problem == VD.PAST_DATE else "bad_date", problem)
            return
        state.visit_date = day.isoformat()
    elif state.visit_date and state.visit_date < VD.today().isoformat():
        state.visit_date = None          # a conversation reopened after the picked day: days are read from the words again
    if state.visit_date:
        deps = dataclasses.replace(deps, sites=VD.DatedSites(deps.sites, dt.date.fromisoformat(state.visit_date)))
    run = Run(state, deps, cfg, guide_inputs)
    run.visit_pick = visit_date is not None
    run.lang = lang
    run.eaten = tuple(eaten)
    run.allergies = allergies or AL.Allergies()
    state.take_snapshot()     # before anything changes: this message can be edited later (SessionState.rewind)
    # an answer code reads (how they travel, whether they can cook, the saved-answers check, tapped chips) is that
    # answer: never sent to the message reader, which once took "No, I can't cook or heat" for a new search
    pend0 = state.pending or {}
    exact = edit_index is None and (
        (pend0.get("kind") == "mode" and T.read_modes(message) is not None)
        or (pend0.get("kind") == "cook" and CK.read_cooking(message) is not None)
        or (pend0.get("kind") == "saved" and W.read_saved(message) is not None)
        or bool(pend0.get("options") and W.read_picks(message, pend0["options"])))
    try:      # decided before the message is kept: a message that is not a nutrition one is the search's
        nq = await route_message(run, message) if edit_index is None and not exact else None
    except EngineError:   # the reader's model is busy: the word lists
        nq = nutrition_route(state, message, deps.nutrition_qa) if edit_index is None else None
        nq = None if nq == "recheck?" else nq
        if nq is None and edit_index is None and deps.nutrition_qa is not None and in_nutrition(state) \
                and _norm(message) not in FIND_FOOD:
            run.offer, nq = "unclear", "offer"       # nutrition Q&A never starts the search by itself
    if nq is None and (run.search_now or (run.reading is not None and run.reading.new_search)) and G.person_messages(state):
        # "I need food today" after a search (or the list's "Find a food pantry" button): a brand new search, which
        # reads only what is said from here; the conditions confirmed for nutrition answers carry over (to the guide)
        state.start_new_search()
        deps.metrics.count("new_search")
    saved = {"documents": [d for d in profile_documents], "eligibility": [e for e in profile_eligibility],
             "modes": [m for m in T.MODES if m in (travel_modes or ())], "cooking": cooking if cooking in CK.COOKING else None}
    has_saved = any(saved.values())
    gate = (state.pending or {}).get("kind") if not nq and edit_index is None else None
    reply = (T.read_modes(message) if gate == "mode" else CK.read_cooking(message) if gate == "cook"
             else W.read_saved(message) if gate == "saved" else None)
    pend_options = (state.pending or {}).get("options") if not nq and edit_index is None else None
    picks = W.read_picks(message, pend_options) if pend_options else {}
    if state.saved_ok is True:          # "still right": the saved answers stand in for the questions
        if saved["modes"] and state.travel_modes is None:
            state.travel_modes = list(saved["modes"])
        if saved["cooking"] and state.cooking is None:
            state.cooking = saved["cooking"]
    use_saved = state.saved_ok is True
    profile_eligibility = tuple(profile_eligibility) if use_saved else ()
    profile_documents = tuple(profile_documents) if use_saved else ()
    nqc = state.nq_conditions or {}
    if profile_conditions and deps.nutrition_qa and not nqc.get("known") and not nqc.get("unknown") and "since" not in nqc:
        known, unknown = stated_conditions(list(profile_conditions), deps.nutrition_qa)
        state.nq_conditions = {"known": known, "unknown": unknown, "since": 0}
    if edit_index is not None:
        state.edit_person_message(edit_index, message)
        edited = [m for m in state.messages if m["role"] == "person"][edit_index - 1]
        if edited.get("kind") == "mode":      # a changed answer to the travel question: times and reach follow it
            state.travel_modes = list(T.read_modes(message) or [])
            state.travel_level, state.travel_declined, state.origin_wide = 1, False, False
        elif edited.get("kind") == "cook":
            state.cooking = CK.read_cooking(message) or ""
        elif edited.get("options"):            # a changed chip answer: read again where it is
            edited["picks"] = W.read_picks(message, edited["options"])
    elif gate in ("mode", "cook", "saved") and reply is not None:   # answers no model reads: not search evidence
        state.messages.append({"role": "person", "content": message, "kind": "confirm" if gate == "saved" else gate})
    elif picks:
        state.messages.append({"role": "person", "content": message, "picks": picks, "options": pend_options})
    elif nq:
        state.messages.append({"role": "person", "content": message, "kind": "nutrition"})
    else:
        farther = state.done and (state.pending or {}).get("kind") == "travel" and T.yes_no(message) is not None
        if state.done and not farther:   # a new request after a plan starts a new search in the same conversation
            state.done, state.found, state.executed_programs, state.fb_asked = False, {}, [], {}
            state.repair_rounds, state.agent_turns, state.items_used, state.asked_qids = 0, 0, 0, []
            state.travel_declined = False
        state.messages.append({"role": "person", "content": message})
    if origin is not None and origin != state.origin:
        state.origin, state.origin_wide = origin, False
        state.travel_level, state.travel_declined = 1, False
        state.found, state.executed_programs, state.fb_asked, state.repair_rounds = {}, [], {}, 0
    try:
        if not nq and ask_start and state.origin is None:
            # the search needs a starting point and the app asks for it: nothing else is read until then (the app sends
            # this message again with the starting point)
            yield StateEvent(state)
            yield QuestionEvent(text=START_QUESTION, reason=START_REASON, fields=["start"], qid="start")
            return
        if nq:
            yield StatusEvent("nutrition", "Thinking…" if nq == "general" else "Checking the food…")
            for ev in await nutrition_answer(run, message, nq, lang):
                yield ev
            return
        # only as a search starts: answers saved during this search (the travel answer, say) don't bring it up midway
        starting = not any(m["role"] == "agent" and m.get("kind") != "general" for m in state.messages[state.search_since:])
        if has_saved and state.saved_ok is None and gate != "saved" and starting:
            # a saved profile: one check instead of asking again (nothing is read until it is answered; the message waits)
            state.agent_turns += 1
            text = W.saved_summary(saved["documents"], saved["eligibility"], saved["modes"], saved["cooking"])
            state.messages.append({"role": "agent", "content": text, "kind": "confirm"})
            state.pending = {"kind": "saved"}
            yield StateEvent(state)
            yield QuestionEvent(text=text, reason="", fields=["saved"], qid="saved", options=list(W.SAVED_OPTIONS))
            return
        pend = state.pending
        packet = None
        if gate == "saved":
            state.pending, pend = None, None
            state.saved_ok = reply if reply is not None else True
            if state.saved_ok:
                state.travel_modes = state.travel_modes if state.travel_modes is not None else (list(saved["modes"]) or None)
                state.cooking = state.cooking if state.cooking is not None else saved["cooking"]
                profile_eligibility, profile_documents = tuple(saved["eligibility"]), tuple(saved["documents"])
        if gate in ("mode", "cook"):
            state.pending = None
            if gate == "mode":
                state.travel_modes = list(reply or [])     # no way named: "not sure", read as a message of its own
            else:
                state.cooking = reply or ""
            if reply is not None and state.joint:
                state.found, state.executed_programs = {}, []
                for ev in await before_search(run, Packet.from_dict(state.joint)):
                    yield ev
                return
            pend = None
        if pend and pend["kind"] == "travel" and state.joint and (yes := T.yes_no(message)) is not None:
            # "Should I look farther?": read here, no model call; a reply that is neither yes nor no is a new message
            state.pending, state.done = None, False
            if yes:
                state.travel_level, state.travel_declined = pend["level"], False
                if pend["level"] >= T.STATE_LEVEL and not state.origin_wide:   # a new search: all of Indiana, nearest first
                    state.origin_wide, state.found, state.executed_programs = True, {}, []
            else:
                state.travel_declined = True
            yield StatusEvent("search", "Checking places farther away…" if yes else "Putting your plan together…")
            for ev in await commit(run, Packet.from_dict(state.joint)):
                yield ev
            return
        if pend and pend["kind"] in ("fallback", "fallback_followup") and state.joint:
            yield StatusEvent("repair", "Checking what you can change…")
            packet = Packet.from_dict(state.joint)
            overrides, events = await resolve_repair_reply(run, packet, message)
            if events:
                for ev in events:
                    yield ev
                return
            if overrides and state.origin and any(f == "location" for _, f in overrides):
                state.origin_wide = True       # "I can go farther": all of Indiana, still nearest first
                overrides = {**overrides, **{k: origin_location(state) for k in overrides if k[1] == "location"}}
            if overrides:
                RP.apply_overrides(packet, overrides)
                state.executed_programs = []
            else:
                packet = None        # nothing usable changed: read the whole conversation again
        answered = pend.get("fields") if pend and pend.get("kind") == "clarify" else None
        run.answered = answered
        state.pending = None
        if packet is None:
            yield StatusEvent("intake", "Updating your answer…" if edit_index is not None else "Reading your message…")
            packet = await sender(run, answered, profile_eligibility, profile_documents)
            state.last_fallback_request = None
        menu = P.menu_for(state, packet, cfg) if run.turns_left > 2 else []
        ctx = P.decision_context(state, packet, menu, deps.sites, cfg)
        d = C.decide(ctx, depth=cfg.voi_depth, c_item=cfg.c_item, c_fallback=cfg.c_fallback, t_fb=cfg.t_fb)
        if d.kind == "ask":
            events = await ask_clarification(run, packet, d.question)
        else:
            events = await before_search(run, packet)
        for ev in events:
            yield ev
    except EngineError as e:
        deps.metrics.count("turn_error", code=e.code)
        yield ErrorEvent(e.code, str(e))
    finally:
        deps.metrics.stage("turn", time.monotonic() - t_start)
        deps.metrics.count("model_calls", run.usage["calls"])
        deps.metrics.count("tokens_in", run.usage["tokens_in"])
        deps.metrics.count("tokens_out", run.usage["tokens_out"])
        if usage is not None:
            usage.update(run.usage)
