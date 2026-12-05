"""Candidate-indexed uncertainty packets (port of rclup.packets), plus JSON round-tripping so a packet can live in
SessionState between requests."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Callable, Sequence

ALPHA = 0.1
RESIDUAL_KEY = "__residual__"
UNRESOLVED_KEY = "__unresolved__"


@dataclass
class Candidate:
    key: str
    artifact: Any
    text: str
    count: int = 0
    weight: float = 0.0
    greedy: bool = False
    rep_logprob: float = 0.0
    sources: list[int] = field(default_factory=list)
    is_unresolved: bool = False


@dataclass
class Packet:
    origin: str
    version: int
    sender_role: str
    candidates: list[Candidate]
    residual_weight: float
    residual_count: int
    invalid_count: int
    n_stochastic: int
    extra: dict = field(default_factory=dict)

    @property
    def greedy(self) -> Candidate:
        for c in self.candidates:
            if c.greedy:
                return c
        return self.candidates[0]

    @property
    def resolved(self) -> list[Candidate]:
        return [c for c in self.candidates if not c.is_unresolved]

    def readable(self, max_candidates: int = 4) -> str:
        lines = [f"Handoff from the {self.sender_role} agent (message version {self.version}). "
                 f"Alternative interpretations with empirical support from {self.n_stochastic + 1} draws:"]
        for i, c in enumerate(self.candidates[:max_candidates], 1):
            tag = " [greedy]" if c.greedy else ""
            lines.append(f"Candidate {i}{tag}, support {c.weight:.2f}:\n{c.text}")
        lines.append(f"Unlisted alternatives (residual support {self.residual_weight:.2f}; {self.invalid_count} invalid draws).")
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Packet":
        d = dict(d)
        d["candidates"] = [Candidate(**c) for c in d["candidates"]]
        return cls(**d)


def sort_candidates(cands: list[Candidate]) -> list[Candidate]:
    return sorted(cands, key=lambda c: (c.is_unresolved, not c.greedy, -c.count))


def merge_into(merged: dict[str, Candidate], c: Candidate) -> None:
    """Coalesce a candidate whose canonical key already exists (support and counts summed)."""
    m = merged.get(c.key)
    if m is None:
        merged[c.key] = c
        return
    m.count += c.count
    m.weight += c.weight
    m.greedy = m.greedy or c.greedy
    m.sources = sorted(set(m.sources) | set(c.sources))
    m.rep_logprob = max(m.rep_logprob, c.rep_logprob)
    merge_evidence(m.artifact, c.artifact)


def merge_evidence(into, other) -> None:
    """Intake artifacts carry the person's words for each document / eligibility value ("evidence", outside the
    canonical key): readings grouped into one candidate pool their quotes, the first quote for a value kept."""
    if not (isinstance(into, dict) and isinstance(other, dict) and isinstance(other.get("evidence"), dict)):
        return
    ev = into.setdefault("evidence", {})
    for k, v in other["evidence"].items():
        ev.setdefault(k, v)


def build_packet(origin: str, version: int, sender_role: str, samples: Sequence, parse_fn: Callable, canon_fn: Callable,
                 render_fn: Callable, *, k_max: int, greedy_counts: bool = True, alpha: float = ALPHA) -> Packet:
    """Group 1 greedy + S stochastic draws into <= k_max candidates. `samples[0]` must be the greedy draw; each sample
    has `.text` and `.mean_logprob`. greedy_counts=True is the paper's App. G.2 rule (cluster size / total samples,
    greedy counted as one sample, no pseudocount)."""
    greedy, stochastic = samples[0], samples[1:]
    S = len(stochastic)
    groups: dict[str, dict] = {}
    invalid = 0

    def admit(sample, is_greedy):
        nonlocal invalid
        artifact = parse_fn(sample.text)
        if artifact is None:
            if not is_greedy:
                invalid += 1
            return
        try:
            key, normalized = canon_fn(artifact)
        except ValueError:
            if not is_greedy:
                invalid += 1
            return
        g = groups.get(key)
        if g is None:
            g = groups[key] = {"artifact": normalized, "count": 0, "greedy": False, "lp": None, "sources": set()}
        else:
            merge_evidence(g["artifact"], normalized)
        if is_greedy:
            g["greedy"] = True
        else:
            g["count"] += 1
        if g["lp"] is None or sample.mean_logprob > g["lp"]:
            g["lp"] = sample.mean_logprob
        for s in (normalized.get("sources") or []) if isinstance(normalized, dict) else []:
            g["sources"].add(int(s))

    admit(greedy, True)
    for s in stochastic:
        admit(s, False)
    ordered = sorted(groups.items(), key=lambda kv: (not kv[1]["greedy"], -kv[1]["count"], kv[0]))
    retained, discarded = ordered[:k_max], ordered[k_max:]
    if greedy_counts:
        denom = S + 1
        mass = lambda g: g["count"] + (1 if g["greedy"] else 0)
    else:
        denom = S + alpha * (len(retained) + 1)
        mass = lambda g: g["count"] + alpha
    candidates = [Candidate(key=key, artifact=g["artifact"], text=render_fn(g["artifact"]), count=g["count"],
                            weight=mass(g) / denom, greedy=g["greedy"], rep_logprob=g["lp"] or 0.0, sources=sorted(g["sources"]))
                  for key, g in retained]
    if candidates and not any(c.greedy for c in candidates):
        candidates[0].greedy = True   # the greedy draw was invalid: the most supported sampled reading stands in
    residual_count = sum(g["count"] for _, g in discarded) + invalid
    residual_weight = ((S + 1 - sum(mass(g) for _, g in retained)) / denom if greedy_counts
                       else (S - sum(c.count for c in candidates) + alpha) / denom)
    return Packet(origin=origin, version=version, sender_role=sender_role, candidates=candidates,
                  residual_weight=max(0.0, residual_weight), residual_count=residual_count, invalid_count=invalid, n_stochastic=S)
