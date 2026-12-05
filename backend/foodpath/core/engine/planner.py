"""Deterministic planner: joint interpretation -> search programs, the clarification menu and the controller's side
information (port of HoosierWorkflow.planner_packet_from_intake / planner_menu / group_questions /
contradiction_questions / planner_aux, atomic variant under the fan-out topology)."""
from __future__ import annotations

import json
import re

from foodpath.core.config import EngineConfig
from foodpath.core.models import SearchProgram, SessionState
from foodpath.ports import SiteRepository

from .controller import DecisionContext, Question
from .grounding import person_messages
from .intake import assume_none, need_names, need_to_program_args
from .packets import Packet
from .receivers import question_footprint
from .vocab import EMPTY, FIELD_LABEL, FIELDS, INTAKE_GROUPS, UNKNOWN, normalize_program_args


def programs_for(candidate_artifact: dict) -> list[dict]:
    """Search programs of one interpretation; unknown fields are treated as no constraint (atomic variant)."""
    out = []
    for n in candidate_artifact["needs"]:
        args = need_to_program_args(assume_none(n))
        if args is None:      # unknown service category
            return []
        out.append({"need_id": n["need_id"], "arguments": normalize_program_args(args)})
    return out


def _search_ids(sites: SiteRepository, args: dict, limit: int) -> tuple:
    return tuple(sorted(s.site_id for s in sites.search(SearchProgram.from_args(args), limit=limit)))


def group_questions(packet: Packet, asked_qids: list[str]) -> list[Question]:
    """One question per ordinary-intake group still unknown in the greedy interpretation; each group at most twice.
    Costs a turn, not a budget item."""
    g = packet.greedy.artifact
    names = need_names(g["needs"])
    out = []
    for gi, group in enumerate(INTAKE_GROUPS):
        pairs = [[n["need_id"], f] for n in g["needs"] for f in group if n[f] in (UNKNOWN, EMPTY)]
        if not pairs:
            continue
        k = sum(1 for q in asked_qids if q.startswith(f"*:group{gi}:"))
        if k >= 2:
            continue
        labels = ", ".join(sorted({FIELD_LABEL.get(f, f) for _, f in pairs}))
        needs = " and ".join(sorted({names[nid] for nid, _ in pairs}))
        text = f"Ask the person about their {labels} for {needs} (currently unknown; committing assumes no constraint)."
        out.append(Question(f"*:group{gi}:{k}", {"need_id": "*", "field": f"group{gi}", "group": gi, "pairs": pairs},
                            packet.greedy.key, "__residual__", text, items=0, tier=1))
    return out


CONTRA_RE = re.compile(r"\b(but|however|although|though)\b[^.?!]{0,80}\b(can't|cannot|can not|not able|won't|don't|do not|isn't|is not|doesn't|does not|unavailable)\b", re.I)
FIELD_WORDS = {"location": ("county", "city", "zip", "area", "town", "located", "location", "go to", "travel", "live"),
               "schedule": ("day", "time", "morning", "afternoon", "evening", "monday", "tuesday", "wednesday", "thursday", "friday",
                            "saturday", "sunday", "24 hours", "weekday", "weekend", "schedule", "am", "pm", "o'clock"),
               "intake_methods": ("intake", "phone", "call", "email", "mail", "online", "walk", "in person", "in-person", "text", "appointment", "apply")}


def contradiction_questions(state: SessionState, packet: Packet, asked_qids: list[str]) -> list[Question]:
    """A person's turn that states a value and negates it in the same breath is an ambiguity samples do not expose."""
    cands = packet.resolved
    out = []
    need_ids = sorted({n["need_id"] for c in cands for n in c.artifact["needs"]})
    names = {nid: name for c in cands for nid, name in need_names(c.artifact["needs"]).items()}
    for content in person_messages(state):
        for sent in re.split(r"(?<=[.!?])\s+", content):
            if not CONTRA_RE.search(sent):
                continue
            low = sent.lower()
            fields = [f for f, words in FIELD_WORDS.items() if any(w in low for w in words)]
            if not fields:
                continue
            f = fields[0]
            targets = [nid for nid in need_ids if names[nid].lower().split()[0] in low] or need_ids[:1]
            for nid in targets:
                qid = f"{nid}:{f}:contradiction"
                if qid in asked_qids or f"{nid}:{f}" in asked_qids or any(q.qid == qid for q in out):
                    continue
                label = FIELD_LABEL.get(f, f)
                text = (f"For the {names[nid]} need, the person said something conflicting about their {label} (\"{sent.strip()[:160]}\"). "
                        f"Which {label} actually applies, or do they have no requirement?")
                out.append(Question(qid, {"need_id": nid, "field": f}, packet.greedy.key, "__residual__", text, tier=0))
    return out


def menu_for(state: SessionState, packet: Packet, cfg: EngineConfig) -> list[Question]:
    """Disagreement questions over (need, field) plus the budgeted intake group questions and contradiction questions,
    filtered by the dependency footprint (G.3 prefilter: a premise no receiver depends on is not asked)."""
    cands = packet.resolved
    if not cands:
        return []
    asked = state.asked_qids
    disagreements = []
    need_ids = sorted({n["need_id"] for c in cands for n in c.artifact["needs"]})
    names = {nid: name for c in cands for nid, name in need_names(c.artifact["needs"]).items()}
    for f in ("service_categories",) + FIELDS:
        for need_id in need_ids:
            qid = f"{need_id}:{f}"
            if qid in asked:
                continue
            values: dict[str, list] = {}
            for c in cands:
                need = next((n for n in c.artifact["needs"] if n["need_id"] == need_id), None)
                v = json.dumps(need[f], sort_keys=True) if need is not None else "missing"
                values.setdefault(v, []).append(c)
            if len(values) < 2:
                continue
            ordered = sorted(values.items(), key=lambda kv: -sum(c.weight for c in kv[1]))
            (a_val, a_c), (b_val, b_c) = ordered[0], ordered[1]
            if f != "service_categories" and json.dumps(UNKNOWN) in (a_val, b_val):
                continue    # a draft that missed what the person said is not a reading to settle; a field that really is
                            # unknown still gets its own (group) question
            label = FIELD_LABEL.get(f, f)
            text = (f"For the {names.get(need_id, need_id)} need, which {label} applies: {a_val} or {b_val}? "
                    "Answer from what the person actually said; if they never said, ask them.")
            disagreements.append(Question(qid, {"need_id": need_id, "field": f}, a_c[0].key, b_c[0].key, text, tier=0))
    menu = contradiction_questions(state, packet, asked) + group_questions(packet, asked) + disagreements
    for q in menu:
        q.footprint = question_footprint(q.scope["pairs"] if q.is_group else q.scope["field"])
    menu = [q for q in menu if len(q.footprint) > 2]
    return menu[:cfg.q_max]


def decision_context(state: SessionState, packet: Packet, menu: list[Question], sites: SiteRepository, cfg: EngineConfig) -> DecisionContext:
    """Per interpretation: the outcome signature (site ids per need + open receiver obligations, G.3) and the value it
    assigns to each menu field."""
    signature, field_value = {}, {}
    obligations = packet.extra.get("obligations", {})
    for c in packet.resolved:
        sig = []
        for n in c.artifact["needs"]:
            args = need_to_program_args(assume_none(n))
            sig.append("unresolved" if args is None else _search_ids(sites, normalize_program_args(args), cfg.result_limit))
        signature[c.key] = (tuple(sig), tuple(obligations.get(c.key, ())))
        for q in menu:
            if q.is_group:
                vals = [n.get(f) for nid, f in q.scope["pairs"] for n in c.artifact["needs"] if n["need_id"] == nid]
                field_value[(c.key, q.qid)] = "unknown" if any(v in (UNKNOWN, EMPTY) for v in vals) else json.dumps(vals, sort_keys=True)
                continue
            need = next((n for n in c.artifact["needs"] if n["need_id"] == q.scope.get("need_id")), None)
            v = need.get(q.scope["field"]) if need is not None else "missing"
            field_value[(c.key, q.qid)] = "unknown" if v in (UNKNOWN, EMPTY) else json.dumps(v, sort_keys=True)
    prior = {q.qid: max(cfg.field_priors.get(f, 0.0) for _, f in q.scope["pairs"]) for q in menu if q.is_group}
    return DecisionContext(packet=packet, menu=menu, items_left=cfg.items_budget - state.items_used,
                           turns_left=cfg.max_agent_turns - state.agent_turns, signature=signature, field_value=field_value,
                           prior=prior, p_fallback=cfg.p_fallback)
