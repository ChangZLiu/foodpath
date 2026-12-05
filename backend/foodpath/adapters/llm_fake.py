"""Deterministic stand-in for the model, for local development (LLM_BACKEND=fake) and the engine tests.

It answers each role with a well-formed tool call derived from simple keyword rules, so the whole engine (grounding,
receivers, joint planner, controller, search, repair, retriever) runs end to end without network access. It is not a
model of quality: accuracy is measured by tests/eval against the real model. `perturb` makes sampled draws differ
from the greedy one, to exercise disagreement handling."""
from __future__ import annotations

import json
import re
from typing import Callable

from foodpath.core.engine.grounding import CATEGORY_KEYWORDS
from foodpath.core.engine.parsing import tool_call_text
from foodpath.core.engine.vocab import FIELD_VALUE_LEXICON
from foodpath.core.models import LLMRequest, LLMResult

_DAYS = {"monday": "mon", "tuesday": "tue", "wednesday": "wed", "thursday": "thu", "friday": "fri", "saturday": "sat", "sunday": "sun"}
_METHODS = {"call": ("call", "phone"), "walk_in": ("walk in", "walk-in", "in person", "in-person"), "online": ("online", "website"),
            "appointment": ("appointment",), "text": ("text me", "texting"), "email": ("email", "e-mail")}
_NO_PREF = re.compile(r"\b(no preference|any(thing| time| day| way| method)?( works| is fine)?|anytime|whenever|flexible|doesn.t matter|don.t mind|no requirements?|none|nope|no)\b", re.I)
_CITY = re.compile(r"\b(?:in|near|around|at) ([A-Z][a-z]+(?: [A-Z][a-z]+)?)")
_ASKED = {"location": ("where", "location", "city", "county", "zip"), "schedule": ("day", "time", "when", "schedule"),
          "intake_methods": ("contact", "apply", "intake"), "available_documents": ("document",), "eligibility": ("situation", "eligib", "qualif")}


def _turns(text: str) -> list[tuple[str, str]]:
    out = []
    for line in text.splitlines():
        m = re.match(r"\[(person \d+|agent|system)\] (.*)", line)
        if m:
            out.append(("person" if m.group(1).startswith("person") else m.group(1), m.group(2)))
    return out


def _time(h: str, mm: str | None, ap: str) -> str:
    hour = int(h) % 12 + (12 if ap.lower().startswith("p") else 0)
    return f"{hour:02d}:{mm or '00'}"


def read_fields(person: str, asked: set[str]) -> dict:
    """Field values stated in one person message; 'no preference' applies to the fields the agent just asked."""
    low = person.lower()
    out: dict = {}
    loc = {}
    counties = [m.group(1).upper() for m in re.finditer(r"([a-z]+) county", low)]
    if counties:
        loc["counties"] = counties
    zips = re.findall(r"\b\d{5}\b", low)
    if zips:
        loc["zipcodes"] = zips
    if not counties:
        # "in Riverton", or a bare short reply ("Riverton") to the location question
        named = [m.group(1) for m in _CITY.finditer(person) if m.group(1).lower() not in _DAYS]
        bare = person.strip(" .!?")
        if not named and "location" in asked and re.fullmatch(r"[A-Za-z][A-Za-z .'-]{1,40}", bare) and not _NO_PREF.search(bare):
            named = [bare.title()]
        if named:
            loc["cities"] = named
    if loc:
        out["location"] = loc
    days = [d for w, d in _DAYS.items() if w in low]
    if days:
        sch = {"day": days[0]}
        m = re.search(r"between (\d{1,2})(?::(\d{2}))?\s*(am|pm)? and (\d{1,2})(?::(\d{2}))?\s*(am|pm)", low)
        t = re.search(r"\bat (\d{1,2})(?::(\d{2}))?\s*(am|pm)", low)
        if m:
            sch["start_time"], sch["end_time"] = _time(m.group(1), m.group(2), m.group(3) or m.group(6)), _time(m.group(4), m.group(5), m.group(6))
        elif t:
            sch["time"] = _time(t.group(1), t.group(2), t.group(3))
        out["schedule"] = sch
    methods = [k for k, words in _METHODS.items() if any(w in low for w in words)]
    if methods:
        out["intake_methods"] = methods
    docs = [k for k in ("photo_id", "birth_certificate", "insurance_card", "lease", "proof_of_address", "proof_of_income",
                        "social_security", "utility_bill") if any(w in low for w in FIELD_VALUE_LEXICON[k])]
    if docs and "available_documents" in asked:
        out["available_documents"] = docs
    elig = [k for k in ("senior", "veteran", "homeless", "pregnant", "disability", "family", "youth", "medicaid", "uninsured")
            if any(w in low for w in FIELD_VALUE_LEXICON[k])]
    if elig and "eligibility" in asked:
        out["eligibility"] = elig
    if _NO_PREF.search(low):
        for f in asked:
            out.setdefault(f, "none")
    return out


def fake_intake(conversation: str) -> dict:
    turns = _turns(conversation)
    person_text = " ".join(t for r, t in turns if r == "person").lower()
    first = {}
    for cat, kws in CATEGORY_KEYWORDS.items():
        pos = [m.start() for k in kws for m in [re.search(k, person_text)] if m]
        if pos:
            first[cat] = min(pos)
    cats = [c for _, c in sorted((p, c) for c, p in first.items())][:2] or [None]
    fields: dict = {}
    asked: set[str] = set()
    for role, text in turns:
        if role == "agent":
            low = text.lower()
            asked = {f for f, words in _ASKED.items() if any(w in low for w in words)}
        elif role == "person":
            fields.update(read_fields(text, asked))
            asked = set()
    needs = []
    for i, cat in enumerate(cats):
        n = {"need_id": f"need-{i + 1}", "service_categories": [cat] if cat else "unknown"}
        for f in ("location", "schedule", "intake_methods", "available_documents", "eligibility"):
            n[f] = fields.get(f, "unknown")
        needs.append(n)
    return {"needs": needs, "sources": list(range(1, sum(1 for r, _ in turns if r == "person") + 1))}


def fake_repair(user: str) -> dict:
    asked = re.search(r"Agent asked: (.*)\nPerson replied: (.*)", user, re.S)
    question, reply = (asked.group(1), asked.group(2)) if asked else ("", user)
    needs = re.findall(r"(need-\d)", user.split("\n")[0]) or ["need-1"]
    fields = read_fields(reply, {f for f, w in {"location": ("location",), "schedule": ("schedule",),
                                                "intake_methods": ("intake",)}.items() if any(x in question.lower() for x in w)})
    entry = {f: fields.get(f, "keep") for f in ("location", "schedule", "intake_methods", "available_documents", "eligibility")}
    if re.search(r"\b(i can change|flexible|i could)\b", reply.lower()):
        for f in ("location", "schedule", "intake_methods"):
            if entry[f] == "keep" and f.split("_")[0] in question.lower():
                entry[f] = "adjustable"
    return {nid: entry for nid in dict.fromkeys(needs)}


def fake_retriever(user: str) -> dict:
    m = re.search(r"Search results \(JSON\):\n(.*)", user, re.S)
    results = json.loads(m.group(1)) if m else []
    ids = [r["resources"][0]["resource_id"] for r in results if r.get("resources")]
    return {"name": "final_recommendation", "arguments": {"resource_ids": ids, "message": ""}} if ids else \
           {"name": "request_fallback", "arguments": {"field": "location"}}


def fake_receiver(user: str) -> dict:
    n = len(re.findall(r"^Candidate \d+", user, re.M)) or 1
    return {"decisions": [{"candidate": i, "needs": [], "obligations": []} for i in range(1, n + 1)]}


GENERAL_REPLY = "Hi! I can help you find food near you, or answer a question about food and what to eat."


class FakeLLM:
    def __init__(self, perturb: Callable[[LLMRequest, int, str], str] | None = None, wording: Callable[[str], str] | None = None):
        self.perturb = perturb
        self.wording = wording
        self.calls: list[tuple[str, str]] = []     # (role, purpose) for assertions

    def _text(self, req: LLMRequest, draw: int) -> str:
        self.calls.append((req.role, req.purpose))
        user = req.messages[-1]["content"]
        if req.role == "intake":
            text = tool_call_text("report_evidence_state", fake_intake(user.split("Conversation so far:\n", 1)[-1]))
        elif req.role in ("access", "schedule", "logistics"):
            text = tool_call_text("report_domain_decision", fake_receiver(user))
        elif req.role == "retriever":
            r = fake_retriever(user)
            text = tool_call_text(r["name"], r["arguments"])
        elif req.role == "repair":
            text = json.dumps(fake_repair(user))
        elif req.role == "nutrition_qa":     # keeps the draft and cites every fact: passes the post-check
            draft = user.split("A correct draft you may keep or simplify:\n", 1)[-1].strip()
            ids = re.findall(r"^(t\d+):", user, re.M)
            text = json.dumps({"answer": draft, "facts_used": ids})
        elif req.role == "general":        # core/general.py: a short reply that points to the two features
            text = GENERAL_REPLY
        elif req.role == "wording":
            text = self.wording(user) if self.wording else "Okay! Could you share a few more details?"
        else:
            text = ""
        if self.perturb and draw > 0:
            text = self.perturb(req, draw, text)
        return text

    async def complete(self, req: LLMRequest) -> LLMResult:
        return LLMResult(text=self._text(req, 0), tokens_in=sum(len(m["content"]) for m in req.messages) // 4, tokens_out=40)

    async def sample(self, req: LLMRequest, n: int) -> list[LLMResult]:
        return [LLMResult(text=self._text(req, i), tokens_in=sum(len(m["content"]) for m in req.messages) // 4, tokens_out=60)
                for i in range(n + 1)]
