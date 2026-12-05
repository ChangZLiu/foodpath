"""Ask-or-commit controller: deterministic decision-relevant value of information with H-step lookahead
(port of rclup.workflow.voi_lookahead / VOIController, paper App. G.5/G.6). Pure functions; no model calls."""
from __future__ import annotations

from dataclasses import dataclass, field

from .packets import Packet


@dataclass
class Question:
    qid: str
    scope: dict            # {"need_id", "field"} | group: {"need_id": "*", "field": "group<i>", "group", "pairs"}
    a: str                 # candidate key
    b: str                 # candidate key or "__residual__"
    text: str              # internal description of what to settle (not shown to the person)
    items: int = 1         # budget items it costs (group questions cost a turn, not an item)
    tier: int = 0          # 0 disagreement, 1 unknown
    footprint: tuple = ()

    @property
    def is_group(self) -> bool:
        return self.scope.get("pairs") is not None

    @property
    def fields(self) -> list[str]:
        if self.is_group:
            return sorted({f for _, f in self.scope["pairs"]})
        return [self.scope.get("field", "")]


@dataclass
class Decision:
    kind: str                       # "commit" | "ask"
    question: Question | None = None
    scores: dict = field(default_factory=dict)


@dataclass
class DecisionContext:
    packet: Packet
    menu: list[Question]
    items_left: int
    turns_left: int
    signature: dict                 # candidate key -> downstream outcome signature
    field_value: dict               # (candidate key, qid) -> value string | "unknown"
    prior: dict                     # group qid -> P(some asked field is a real constraint)
    p_fallback: float


def voi_lookahead(ctx: DecisionContext, depth: int, c_item: float, c_fallback: float | None, t_fb: int) -> list[float]:
    """Value of each menu question. One-step term: support mass of alternatives that differ on the asked field AND
    change the outcome signature (plus residual mass when the greedy value is unknown). Deeper steps add the best
    follow-up in the branch where the answer agrees with the greedy reading. Group questions do not split the
    candidate set; their value is the prior minus a budget cost when few turns remain."""
    sig, fv, prior, pf = ctx.signature, ctx.field_value, ctx.prior, ctx.p_fallback
    greedy = ctx.packet.greedy
    g_sig = sig.get(greedy.key)
    cands = [c for c in ctx.packet.resolved if c.key != greedy.key]

    def one_step(q, cset, residual, ext_left):
        if q.is_group:
            cost = pf if (ext_left - 1) < t_fb else 0.0
            return prior.get(q.qid, 0.0) - cost - (c_item if c_fallback is None else c_fallback), cset, residual
        g_val = fv.get((greedy.key, q.qid))
        value = sum(c.weight for c in cset if fv.get((c.key, q.qid)) != g_val and sig.get(c.key) != g_sig)
        used_residual = g_val == "unknown"
        if used_residual:
            value += residual
        agree = [c for c in cset if fv.get((c.key, q.qid)) == g_val]
        return value - c_item, agree, (0.0 if used_residual else residual)

    def best(menu, cset, residual, ext_left, items_left, h):
        if h <= 0 or not menu or ext_left <= 2:
            return 0.0
        top = 0.0
        for q in menu:
            if q.items > items_left:
                continue
            g, nxt, res = one_step(q, cset, residual, ext_left)
            if h > 1:
                g += max(0.0, best([r for r in menu if r.qid != q.qid], nxt, res, ext_left - 1, items_left - q.items, h - 1))
            top = max(top, g)
        return top

    gains = []
    for q in ctx.menu:
        g, nxt, res = one_step(q, cands, ctx.packet.residual_weight, ctx.turns_left)
        if depth > 1:
            g += max(0.0, best([r for r in ctx.menu if r.qid != q.qid], nxt, res, ctx.turns_left - 1, ctx.items_left - q.items, depth - 1))
        gains.append(g)
    return gains


def decide(ctx: DecisionContext, *, depth: int, c_item: float, c_fallback: float | None, t_fb: int) -> Decision:
    gains = voi_lookahead(ctx, depth, c_item, c_fallback, t_fb)
    scores = {"voi": [round(g, 4) for g in gains], "menu": [q.qid for q in ctx.menu]}
    if ctx.menu and ctx.items_left > 0 and gains and max(gains) > 0:
        i = max(range(len(gains)), key=lambda k: gains[k])
        return Decision("ask", question=ctx.menu[i], scores=scores)
    return Decision("commit", scores=scores)
