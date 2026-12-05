"""Deterministic joint planner input (port of rclup.fanout2.joint_invocation, paper App. G.2).

Omega = intake candidates x receiver candidates, support = product, at most omega_max kept and renormalized. Each
joint interpretation is a complete needs structure whose fields are the receivers' admissible decisions; its
obligations are the union over receivers.

How a place takes people in (intake_methods: walk in, call, appointment, online) is never a search requirement: the
plan shows each place's ways as tags to choose by, so the field is always "none" and never asked about."""
from __future__ import annotations

import copy
import itertools

from .intake import canon_intake, render_intake
from .packets import UNRESOLVED_KEY, Candidate, Packet
from .parsing import canonical
from .receivers import RECEIVER_SCOPE, RECEIVERS
from .vocab import NONE, UNKNOWN

NOT_FILTERED = ("intake_methods",)


def joint_packet(intake: Packet, parts: dict[str, Packet], version: int, omega_max: int) -> Packet:
    icands = intake.resolved
    rc = {r: parts[r].resolved for r in RECEIVERS}
    groups: dict[str, dict] = {}
    for i, ci in enumerate(icands, 1):
        for combo in itertools.product(*(rc[r] for r in RECEIVERS)):
            needs, obl, sigs = [], set(), {}
            for n in ci.artifact["needs"]:
                m = copy.deepcopy(n)
                for r, c in zip(RECEIVERS, combo):
                    d = c.artifact["decisions"].get(str(i), {"needs": {}, "obligations": []})
                    for f in RECEIVER_SCOPE[r]:
                        m[f] = copy.deepcopy(d["needs"].get(n["need_id"], {}).get(f, UNKNOWN))
                    obl |= {(nid, f) for nid, f in d["obligations"] if nid == n["need_id"] and f not in NOT_FILTERED}
                    sigs[r] = [canonical(d["needs"]), [list(x) for x in d["obligations"]]]
                for f in NOT_FILTERED:
                    m[f] = NONE
                needs.append(m)
            key, norm = canon_intake({"needs": needs, "sources": ci.artifact.get("sources", [])})
            w = ci.weight
            for c in combo:
                w *= c.weight
            g = groups.setdefault(key, {"artifact": norm, "weight": 0.0, "count": 0, "greedy": False, "sources": set(),
                                        "lp": ci.rep_logprob, "obligations": set(), "sigs": {}})
            g["weight"] += w
            g["count"] = max(g["count"], min([ci.count] + [c.count for c in combo]))
            g["greedy"] = g["greedy"] or (ci.greedy and all(c.greedy for c in combo))
            g["sources"] |= set(ci.sources)
            g["obligations"] |= obl
            g["sigs"] = sigs
    ordered = sorted(groups.items(), key=lambda kv: (not kv[1]["greedy"], -kv[1]["weight"], kv[0]))
    kept = ordered[:omega_max]
    total = sum(g["weight"] for _, g in kept) or 1.0
    cands = [Candidate(key=k, artifact=g["artifact"], text=render_intake(g["artifact"]), count=g["count"], weight=g["weight"] / total,
                       greedy=g["greedy"], rep_logprob=g["lp"], sources=sorted(g["sources"])) for k, g in kept]
    if cands and not any(c.greedy for c in cands):
        cands[0].greedy = True
    if not cands:
        cands = [Candidate(key=UNRESOLVED_KEY, artifact={"unresolved": True}, text="UNRESOLVED: no complete interpretation.", is_unresolved=True)]
    pkt = Packet(origin=f"joint#{version}", version=version, sender_role="joint", candidates=cands, residual_weight=0.0,
                 residual_count=intake.residual_count + sum(p.residual_count for p in parts.values()),
                 invalid_count=intake.invalid_count + sum(p.invalid_count for p in parts.values()), n_stochastic=intake.n_stochastic)
    pkt.extra["omega_total"] = len(ordered)
    pkt.extra["omega_dropped_mass"] = round(sum(g["weight"] for _, g in ordered[omega_max:]), 4)
    pkt.extra["obligations"] = {k: sorted(f"{nid}:{f}" for nid, f in g["obligations"]) for k, g in kept}
    return pkt
