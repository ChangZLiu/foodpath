"""Every number for the paper's evaluation section, from the runs it uses (RUNS below), into reports/paper-numbers.md.

    PYTHONPATH=backend python -m evaluation.paper_numbers

Run it again whenever a run is added or finished; the tables mark missing runs as pending. Which runs count, and why
the others do not, is in runs/INDEX.md.

Measures (report.py, facts.py, perturn.py): *correct* = contradicted by nothing in our data; *strict* = every check
confirmed; cases are verified / unverified / none by a scan of every food place. Facts read: facts.py fields against
the case's true facts; cases where the simulated person broke its own facts (report.sim_slips) are left out of the
typed tables. 95% intervals: bootstrap over cases (2000 resamples, seed 1)."""
from __future__ import annotations

import json
import random
from collections import Counter
from pathlib import Path

from evaluation.common import ROOT, read_jsonl, with_fixed
from evaluation.facts import FIELDS, score

# ---- the runs the paper uses -------------------------------------------------------------------------------------
# main table rows: (model, [(condition, run, exact system name in that run)]); a missing run shows as pending
_C = "bedrock:us.anthropic.claude-"
_Q = {"GPT-5.5": "bedrock:us.openai.gpt-5.5", "GPT-5.6 Luna": "bedrock:us.openai.gpt-5.6-luna",
      "Qwen3 32B": "bedrock:qwen.qwen3-32b-v1:0"}
MAIN_ROWS = [(lbl, [("on request", "full-213c", f"{_C}{k}+ask"), ("at once", "full-213c", f"{_C}{k}@once"),
                    ("on request + search", "full-213c", f"{_C}{k}+search+ask"), ("at once + search", "full-213c", f"{_C}{k}+search@once")])
             for lbl, k in (("Claude Opus 5.5", "opus-5-5"), ("Claude Haiku 5.5", "haiku-5-5"))] + \
            [(lbl, [("on request", "v2-qg-ask", f"{sid}+ask"), ("at once", "v2-qg-one", sid),
                    ("on request + search", "v2-qg-search-ask", f"{sid}+search+ask"), ("at once + search", "v2-qg-search-one", f"{sid}+search")])
             for lbl, sid in _Q.items()]
# our data (the places in the person's 30-mile area, nearest first), facts on request: one more condition per model
_DATA = {"Claude Opus 5.5": ("full-213c", f"{_C}opus-5-5+data+ask"), "Claude Haiku 5.5": ("full-213c", f"{_C}haiku-5-5+data+ask"),
         "GPT-5.5": ("all-v2-data-ask-others", "bedrock:us.openai.gpt-5.5+data+ask"),
         "GPT-5.6 Luna": ("all-v2-data-ask-others", "bedrock:us.openai.gpt-5.6-luna+data+ask"),
         "Qwen3 32B": ("all-v2-data-ask-qwen110", "bedrock:qwen.qwen3-32b-v1:0+data+ask")}   # nearest 110 places: 32K context
MAIN_ROWS = [(lbl, conds + [("on request + our data", *_DATA[lbl])]) for lbl, conds in MAIN_ROWS]
# the main test set is 218 untyped cases (v2 + the 5 no-documents cases, personas/v2-all.jsonl) and 436 typed ones;
# a run merged over it is named all-<source run> (merge.py --cases); a row without one still shows 213 / 426 cases
MAIN_FOODPATH_CANDIDATES = ("all-v2-fp", "v2-full-fp-fix", "v2-full-fp")
MAIN_FOODPATH_ONCE_CANDIDATES = ("all-v2-fp-once", "v2-full-fp-once-fix")
TYPED_FP = [("FoodPath, Qwen3 32B, 5 readings (fixed engine)", "typed-full-fp5-fix"),
            ("FoodPath, Qwen3 32B, 1 reading (fixed engine)", "typed-full-fp1-fix"),
            ("FoodPath, Qwen3 32B, 5 readings", "typed-full-fp5"), ("FoodPath, Qwen3 32B, 1 reading", "typed-full-fp1"),
            ("FoodPath, Qwen3 14B, 5 readings", "typed-full-14b-5"), ("FoodPath, Qwen3 14B, 1 reading", "typed-full-14b-1")]
# cases left out of one run's typed tables: their kept attempt had a model call fail silently (the reader fell back to
# its word lists, no error on the case); found in the call log, see runs/INDEX.md
EXCLUDE = {"typed-full-14b-5": {"c0020-b", "c0065-b"}, "all-typed-full-14b-5": {"c0020-b", "c0065-b"}}
TYPED_CHAT = next((r for r in ("all-typed-full-chat", "typed-full-chat")
                   if (ROOT / "checks" / f"{r}.readout.jsonl").exists()), "typed-pilot-ds-chat")
TYPED_CHAT_READOUT = ROOT / "checks" / f"{TYPED_CHAT}.readout.jsonl"
# timing comes from the run a merged run was built from: rebuilding which calls were in flight together (timing.py)
# needs one run's own call log; full-213c's log joins runs made at different times
_SRC = {"+ask": ("v2-llm-full-ask", "+ask"), "@once": ("v2-llm-full-one", ""),
        "+search+ask": ("v2-llm-pilot-search-ask", "+search+ask"), "+search@once": ("v2-llm-pilot-search-one", "+search")}


def timing_source(run: str, system: str) -> tuple[str, str]:
    if run == "full-213c" and "+data" in system:       # the Claude + our data runs, joined in full-213
        return "full-213", system
    if run == "full-213c":
        for suffix in sorted(_SRC, key=len, reverse=True):          # "+search+ask" before "+ask"
            if system.endswith(suffix):
                src, new = _SRC[suffix]
                return src, system[: -len(suffix)] + new
    return run, system


CHAT_NAMES = {"us.anthropic.claude-opus-5-5": "Claude Opus 5.5", "us.anthropic.claude-haiku-5-5": "Claude Haiku 5.5",
              "us.openai.gpt-5.5": "GPT-5.5", "us.openai.gpt-5.6-luna": "GPT-5.6 Luna", "qwen.qwen3-32b-v1:0": "Qwen3 32B (chat)"}


def exists(run: str) -> bool:
    return (ROOT / "runs" / run / "records.jsonl").exists() and (ROOT / "checks" / f"{run}.jsonl").exists()


def first_run(cands) -> str:
    return next((r for r in cands if exists(r)), cands[-1])


def main_run(run: str) -> str:
    """The run merged over the whole test set, when there is one."""
    return f"all-{run}" if exists(f"all-{run}") else run


MAIN_FOODPATH = first_run(MAIN_FOODPATH_CANDIDATES)
MAIN_FOODPATH_ONCE = first_run(MAIN_FOODPATH_ONCE_CANDIDATES)


def pct(a, b) -> str:
    return f"{100 * a / b:.0f}%" if b else "–"


def ci(xs: list[int], n: int = 2000) -> str:
    if not xs:
        return ""
    rnd = random.Random(1)
    m = len(xs)
    b = sorted(sum(xs[rnd.randrange(m)] for _ in range(m)) / m for _ in range(n))
    return f"[{100 * b[int(.025 * n)]:.0f}–{100 * b[int(.975 * n)]:.0f}]"


# Manual verification (reports/unmatched-check-sample.csv, checked by phone and web on 2026-12-03): places the
# web-search baselines named that our directory lacks, found to be real and to fit the person. In these cases our
# directory said nothing fits; they are scored as verified, and only a recommendation of that place is correct.
HUMAN_FITS = {"c0094": ("burnam",), "c0095": ("burnam",), "c0143": ("food for the soul",)}
NOT_IN_DIR = ("none", "address_other_name", "address_no_food_record")


def base_id(pid: str) -> str:
    return pid.split("-")[0]


class Scorer:
    """report.py's two measures, for one run."""

    def __init__(self, run: str):
        self.recs = read_jsonl(ROOT / "runs" / run / "records.jsonl")
        self.oracle = json.loads((ROOT / "checks" / f"{run}.feasible.json").read_text())
        self.top = {(c["system"], c["persona_id"]): c for c in read_jsonl(ROOT / "checks" / f"{run}.jsonl") if c["rank"] == 1}

    def kind(self, pid):
        if base_id(pid) in HUMAN_FITS:
            return "verified"
        o = self.oracle.get(pid) or {}
        return "verified" if o.get("usable_sites", 1) > 0 else "unverified" if o.get("unknown_sites", 0) > 0 else "none"

    def said_none(self, r, c):
        return r["final"]["kind"] == "no_match" or bool(c and c.get("labeled_substitute") and r["system"] == "foodpath")

    def human_hit(self, r, c) -> bool:
        keys = HUMAN_FITS.get(base_id(r["persona_id"]))
        return bool(keys and c and r["final"]["kind"] == "plan" and c["match"]["method"] in NOT_IN_DIR
                    and any(k in (c.get("name") or "").lower() for k in keys))

    def correct(self, r) -> bool:
        c = self.top.get((r["system"], r["persona_id"]))
        if base_id(r["persona_id"]) in HUMAN_FITS:
            return self.human_hit(r, c)
        clean = bool(c and c["checks"]["exists"] and not c["any_false"])
        k, none = self.kind(r["persona_id"]), self.said_none(r, c)
        return (clean and not none) if k == "verified" else (none or clean) if k == "unverified" else none

    def strict(self, r) -> bool:
        c = self.top.get((r["system"], r["persona_id"]))
        if base_id(r["persona_id"]) in HUMAN_FITS:
            return self.human_hit(r, c)
        if self.kind(r["persona_id"]) == "verified":
            return bool(c and c["usable"]) and not self.said_none(r, c)
        return self.said_none(r, c)

    def row(self, rs: list[dict]) -> list[str]:
        n = len(rs)
        ok = [int(self.correct(r)) for r in rs]
        by = lambda k: [r for r in rs if self.kind(r["persona_id"]) == k]  # noqa: E731
        added = [r for r in rs if (self.oracle.get(r["persona_id"]) or {}).get("only_added")]
        # a place recommended (final kind "plan") that our directory cannot match; an answer that says nothing fits
        # and only mentions a place (an alternative it rules out) is not counted
        notin = sum(1 for r in rs if r["final"]["kind"] == "plan" and (c := self.top.get((r["system"], r["persona_id"])))
                    and c["match"]["method"] in ("none", "address_other_name", "address_no_food_record"))
        return [f"{pct(sum(ok), n)} {ci(ok)}", pct(sum(map(self.strict, rs)), n),
                pct(sum(map(self.correct, by("verified"))), len(by("verified"))),
                pct(sum(map(self.correct, added)), len(added)),
                pct(sum(map(self.correct, by("unverified"))), len(by("unverified"))),
                pct(sum(map(self.correct, by("none"))), len(by("none"))),
                str(sum(r["final"]["kind"] == "deferred" for r in rs)), str(notin)]


def main_table() -> list[str]:
    out = ["## Table: main results (untyped cases: 218 = 213 + 5 no-documents; see the cases column)", "",
           "| system | condition | cases | correct [95% CI] | strict | verified | only added | unverified | none: said so | "
           "sent elsewhere | not in data |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    short = []
    for name, run in (("on request", MAIN_FOODPATH), ("all at once", MAIN_FOODPATH_ONCE)):
        if exists(run):
            s = Scorer(run)
            out.append(f"| FoodPath | {name} (chat route) | {len(s.recs)} | " + " | ".join(s.row(s.recs)) + " |")
            if len(s.recs) < 218:
                short.append(f"FoodPath {name} ({run})")
    scorers: dict = {}
    for label, conds in MAIN_ROWS:
        for i, (cname, run0, system) in enumerate(conds):
            run = main_run(run0)
            if run not in scorers:
                scorers[run] = Scorer(run) if exists(run) else None
            sc = scorers[run]
            rs = [r for r in sc.recs if r["system"] == system] if sc else []
            if rs and len(rs) < 218:
                short.append(f"{label or conds[0][0]} {cname} ({run}, {len(rs)})")
            out.append(f"| {label if i == 0 else ''} | {cname} | {len(rs)} | " +
                       (" | ".join(sc.row(rs)) if rs else f"**pending** ({run}) |||||||") + " |")
    if short:
        out += ["", "**Not yet over all 218 cases:** " + "; ".join(short)]
    s0 = scorers.get("full-213c")
    if s0:
        kinds = Counter(s0.kind(pid) for pid in {r["persona_id"] for r in s0.recs})
        out += ["", f"Cases: verified {kinds['verified']}, unverified {kinds['unverified']}, none {kinds['none']}; "
                f"only added = verified cases where every fitting place is an added pantry."]
    return out


def _kept(run: str, persons: dict) -> list[str]:
    """persona ids in the order perturn.foodpath_cases returns its cases (same filter)."""
    from evaluation.report import sim_slips
    return [r["persona_id"] for r in read_jsonl(ROOT / "runs" / run / "records.jsonl")
            if r["final"]["kind"] != "error" and not sim_slips(r, persons[r["persona_id"]])]


def typed_tables(persons: dict) -> list[str]:
    from evaluation.perturn import FIELDS4, foodpath_cases, tally
    from evaluation.report import sim_slips
    out = ["", "## Table: typed cases (436 = 218 cases x 2 typed versions; see the cases column), plans and facts", "",
           "| system | cases | plan correct | " + " | ".join(FIELDS) + " | all 6 | all but cooking |",
           "|---|---|---|" + "---|" * (len(FIELDS) + 2)]

    def frow(name, scs, plan):
        n = len(scs)
        a5 = sum(all(x[k] for k in FIELDS if k != "cooking") for x in scs)
        out.append(f"| {name} | {n} | {plan} | " + " | ".join(pct(sum(x[k] for x in scs), n) for k in FIELDS) +
                   f" | {pct(sum(x['all'] for x in scs), n)} | {pct(a5, n)} |")

    per_q = {}
    for name, run in TYPED_FP:
        run = main_run(run)
        if not exists(run):
            out.append(f"| {name} | – | **pending** ({run}) |" + "|" * (len(FIELDS) + 2))
            continue
        s = Scorer(run)
        skip = EXCLUDE.get(run, set())
        rs = [r for r in s.recs if r["final"]["kind"] != "error" and not sim_slips(r, persons[r["persona_id"]])
              and r["persona_id"] not in skip]
        errs = sum(r["final"]["kind"] == "error" for r in s.recs)
        plan = pct(sum(map(s.correct, rs)), len(rs)) + (f" ({errs} errors left out)" if errs else "") + \
            (f" ({len(skip)} silent model failures left out)" if skip else "")
        frow(name, [score(persons[r["persona_id"]], r["engine_facts"]) for r in rs], plan)
        keep = {r["persona_id"] for r in rs}
        per_q[name] = tally([c for c, r in zip(foodpath_cases(run, persons), _kept(run, persons)) if r in keep])
    if exists("typed-full-chat") and not (ROOT / "checks" / "typed-full-chat.readout.jsonl").exists():
        # full chat runs in, facts not read yet: plans now, facts from the pilot below until the readout arrives
        s = Scorer(main_run("typed-full-chat"))
        by: dict = {}
        for r in s.recs:
            if r["final"]["kind"] != "error" and not sim_slips(r, persons[r["persona_id"]]):
                by.setdefault(r["system"], []).append(int(s.correct(r)))
        out.append("| *chat models: typed-full-chat (plans; facts pending readout)* |||||||||||")
        for sysname, v in by.items():
            model = sysname.split(":", 1)[1].split("+")[0]
            out.append(f"| {CHAT_NAMES.get(model, model)} | {len(v)} | {pct(sum(v), len(v))} {ci(v)} | pending ||||||||")
    if exists(TYPED_CHAT) and TYPED_CHAT_READOUT.exists():
        s = Scorer(TYPED_CHAT)
        recs = {(r["system"], r["persona_id"]): r for r in s.recs}
        by: dict = {}
        for x in read_jsonl(TYPED_CHAT_READOUT):
            r = recs.get((x["system"], x["persona_id"]))
            if r and not sim_slips(r, persons[x["persona_id"]]):
                by.setdefault(x["system"], []).append((r, score(persons[x["persona_id"]], x["facts"])))
        out.append(f"| *chat models: {TYPED_CHAT}* |||||||||||")
        for sysname, items in by.items():
            model = sysname.split(":", 1)[1].split("+")[0]
            frow(CHAT_NAMES.get(model, model) + " (reads its whole conversation at the end)", [sc for _, sc in items],
                 pct(sum(s.correct(r) for r, _ in items), len(items)))
    out += ["", "FoodPath: the facts its engine searched with. Chat models: the same model reads its whole conversation "
            "once at the end (an easier setting: an upper bound). Cooking is mostly not asked by chat models."]
    # chat models, question by question (perturn.py: after each answer the same model reads the conversation so far)
    pt = ROOT / "checks" / f"{TYPED_CHAT}.perturn.jsonl"
    if exists(TYPED_CHAT) and pt.exists():
        recs = {(r["system"], r["persona_id"]): r for r in Scorer(TYPED_CHAT).recs}
        by: dict = {}
        for x in read_jsonl(pt):
            r = recs.get((x["system"], x["persona_id"]))
            if not r or r["final"]["kind"] == "error" or sim_slips(r, persons[x["persona_id"]]):
                continue
            facts = x["facts"]
            last = facts[str(max(int(k) for k in facts))] if facts else None
            by.setdefault(x["system"], []).append(
                (persons[x["persona_id"]], [(f, k, facts.get(str(k))) for f, k in x["asked"]], last))
        for sysname, cases in by.items():
            model = sysname.split(":", 1)[1].split("+")[0]
            per_q[CHAT_NAMES.get(model, model)] = tally(cases)
    out += ["", "## Table: facts read question by question (FoodPath: engine facts; chat models: the model reads its "
            "conversation up to each answer)", ""]
    for f in FIELDS4:
        out += [f"### {f}", "", "| system | asked | right after first answer | wrong, fixed by asking again | "
                "wrong and used | right at the end |", "|---|---|---|---|---|---|"]
        for name, st in per_q.items():
            c = st[f]
            out.append(f"| {name} | {c['asked']}/{c['cases']} | {pct(c['right after first answer'], c['asked'])} | "
                       f"{c['wrong, fixed later']} | {c['wrong and used']} | {pct(c['right at the end'], c['cases'])} |")
        out.append("")
    # behaviour and challenge breakdown for the main FoodPath typed run
    run = main_run(TYPED_FP[0][1])
    if exists(run):
        s = Scorer(run)
        rs = [r for r in s.recs if r["final"]["kind"] != "error" and not sim_slips(r, persons[r["persona_id"]])]
        for key, label in (("behaviour", "behaviour"), ("challenge", "wording challenge")):
            out += [f"### {TYPED_FP[0][0]}, by {label}", "", f"| {label} | cases | plan correct | all facts right |",
                    "|---|---|---|---|"]
            groups: dict = {}
            for r in rs:
                groups.setdefault(persons[r["persona_id"]]["typed"][key], []).append(r)
            for v, g in sorted(groups.items()):
                out.append(f"| {v} | {len(g)} | {pct(sum(map(s.correct, g)), len(g))} | "
                           f"{pct(sum(score(persons[r['persona_id']], r['engine_facts'])['all'] for r in g), len(g))} |")
            out.append("")
    return out


def sources(run: str, system: str) -> list[tuple[str, str]]:
    """The runs that hold one condition's cases, each with the system's name in it: the source run of the 213 cases
    (timing_source: its own call log gives the slot waiting) and the run of the 5 no-documents cases (merge_all.PLAN),
    so time and cost are over all 218 cases without mixing two runs' call logs."""
    from evaluation.merge_all import PLAN
    out = [timing_source(run, system)]
    for r, systems, suffix in PLAN.get(main_run(run), (None, [None]))[1][1:]:
        if suffix and not system.endswith(suffix):
            continue
        name = system[:-len(suffix)] if suffix else system
        if systems is None or name in systems:
            out.append((r, name))
    return [(r, n) for r, n in out if (ROOT / "runs" / r / "records.jsonl").exists()]


def cost_table() -> list[str]:
    """Runtime and cost (213 untyped cases): time is the system's own (timing.py: simulated person left out, Bedrock
    slot waiting removed); FoodPath's steps, requests and tokens from its records and model-call log."""
    from evaluation.timing import summary, system_times
    out = ["", "## Table: runtime per case over all 218 cases, simulated person left out (slot waiting estimated within each source run's own call log)", "",
           "| system | condition | cases | system time (median) | slot waiting removed | p90 | per reply |",
           "|---|---|---|---|---|---|---|"]

    def row(label, cname, v):
        m = summary(v)
        out.append(f"| {label} | {cname} | {m['cases']} | {m['median_s']:.1f} s | {m['median_adj_s']:.1f} s | "
                   f"{m['p90_adj_s']:.1f} s | {m['per_reply_s']:.1f} s |")

    if exists(MAIN_FOODPATH):
        row("FoodPath", "chat route (no buttons)", system_times(MAIN_FOODPATH, "foodpath")["foodpath"])
    for label, conds in MAIN_ROWS:
        for i, (cname, run, system) in enumerate(conds):
            v = [x for r, n in sources(run, system) for x in (system_times(r, n).get(n) or [])]
            if v:
                row(label if i == 0 else "", cname, v)
    if exists(MAIN_FOODPATH):
        recs = [r for r in read_jsonl(ROOT / "runs" / MAIN_FOODPATH / "records.jsonl") if r["final"]["kind"] != "error"]
        steps = sum(1 for x in read_jsonl(ROOT / "runs" / MAIN_FOODPATH / "llm_calls.jsonl")
                    if x["purpose"].startswith("foodpath"))
        n = len(recs)
        mean = lambda k: sum(r["cost"][k] for r in recs) / n
        usd = [r["cost"]["system_usd"] for r in recs if r["cost"].get("system_usd") is not None]
        out += ["", f"FoodPath per case (mean over {n}): {steps / n:.1f} engine steps, {mean('system_calls'):.1f} model "
                f"requests (a step with readings sends 5), {mean('system_tokens_in'):,.0f} input and "
                f"{mean('system_tokens_out'):,.0f} output tokens" +
                (f", ${sum(usd) / len(usd):.4f} at OpenRouter's list price" if usd else
                 " (run on Bedrock: price = tokens x OpenRouter's Qwen3-32B list price, $0.08 / $0.28 per M)") + "."]
    # cost per case at list prices (cost.py) and per correct plan
    from evaluation import cost as CO
    out += ["", "## Table: inference cost per case at list prices over all 218 cases (cost.py)", "",
            "| system | condition | correct | input tokens | output tokens | searches | $ per case | $ per correct plan |",
            "|---|---|---|---|---|---|---|---|"]

    def crow(label, cname, c, acc):
        if not c or c["usd"] is None:
            return
        out.append(f"| {label} | {cname} | {100 * acc:.0f}% | {c['tokens_in']:,.0f}{' (rebuilt)' if c['rebuilt'] else ''} | "
                   f"{c['tokens_out']:,.0f} | {c['searches']:.1f} | {c['usd']:.4f} | "
                   f"{(c['usd'] / acc if acc else float('nan')):.4f} |")

    if exists(MAIN_FOODPATH):
        s0 = Scorer(MAIN_FOODPATH)
        acc = sum(map(s0.correct, s0.recs)) / len(s0.recs)
        crow("FoodPath", "Qwen3-32B, OpenRouter list price", CO.foodpath(MAIN_FOODPATH), acc)
    accs: dict = {}
    for label, conds in MAIN_ROWS:
        for i, (cname, run, system) in enumerate(conds):
            mr = main_run(run)
            if mr not in accs:
                accs[mr] = Scorer(mr) if exists(mr) else None
            sc = accs[mr]
            rs = [r for r in sc.recs if r["system"] == system] if sc else []
            parts = [c for c in (CO.per_case(r, n) for r, n in sources(run, system)) if c]
            if rs and parts and all(c["usd"] is not None for c in parts):
                tot = sum(c["cases"] for c in parts)
                w = lambda k: sum(c[k] * c["cases"] for c in parts) / tot
                c = {"cases": tot, "tokens_in": w("tokens_in"), "tokens_out": w("tokens_out"), "searches": w("searches"),
                     "usd": w("usd"), "rebuilt": any(c["rebuilt"] for c in parts)}
                crow(label if i == 0 else "", cname, c, sum(map(sc.correct, rs)) / len(rs))
    out += ["", "System time = sum of the system's own turns (the simulated person's replies and the place extractor are "
            "outside it; a chat model's web searches are inside). Slot waiting: time a chat model's call queued for one "
            "of the eval's 16 Bedrock slots, estimated in timing.py; FoodPath never queued."]
    return out


def main():
    persons = {p["persona_id"]: with_fixed(p) for p in read_jsonl(ROOT / "personas" / "v2-typed-all.jsonl")}
    text = ["# Paper numbers (generated by evaluation/paper_numbers.py; do not edit by hand)", ""]
    text += main_table()
    text += cost_table()
    text += typed_tables(persons)
    path = ROOT / "reports" / "paper-numbers.md"
    path.write_text("\n".join(text) + "\n")
    print("\n".join(text))


if __name__ == "__main__":
    main()
