"""reports/<run_id>.md from the records and the checks.

    PYTHONPATH=backend python -m evaluation.report --run <run_id>

Headline per system, on each persona's rank-1 place (a persona with no place counts as not usable):
usable@1, each check's true / false / null rate, places not in the data, plan rate, turns, latency, cost."""
from __future__ import annotations

import argparse
import json
import statistics
from collections import defaultdict

from evaluation.check import CHECKS
from evaluation.common import ROOT, read_jsonl


def pct(a, b):
    return f"{100 * a / b:.0f}%" if b else "–"


def _norm(t: str) -> str:
    import re
    return " ".join(re.findall(r"[a-z0-9$']+", (t or "").lower().replace("\u2019", "'")))


def sim_slips(r: dict, p: dict) -> list[str]:
    """Answers of the simulated person that break its own facts (the case is then about the simulator, not the system):
    ways of travel left out or added, "no documents" from a person who has some, "none of these" or "not sure" about
    groups from a person in one. The contradiction turn is skipped; it says the wrong thing on purpose."""
    import re
    from foodpath.core.travel import read_modes
    t = p.get("typed") or {}
    contra = _norm(t.get("contradiction") or "")
    out = []
    turns = r.get("turns") or []
    for q, a in zip(turns, turns[1:]):
        fields = " ".join(q["system"].get("fields") or []) + " " + (q["system"].get("text") or "").lower()
        said = a["person"]
        if contra and contra[:40] in _norm(said):
            continue
        if t.get("phrase") and _norm(t["phrase"]) in _norm(said):
            continue            # the challenge's own words, true by construction ("my car's in the shop, so I can only walk")
        low = said.lower()
        if "travel" in fields or "get to" in fields:
            m = set(read_modes(said) or ())
            truth = set(p["travel"]["modes"])
            if m and m != truth:
                out.append(f"travel said {sorted(m)}, has {sorted(truth)}")
        if "document" in fields and p["documents"] and re.search(r"\bno (?:documents?|id|papers?)\b|don'?t have any", low):
            out.append("said no documents")
        if ("describe" in fields or "eligib" in fields) and p["eligibility"] and \
                re.search(r"none of (?:these|those)|not sure|no special", low):
            out.append("denied a group")
    # asked about groups but never named one they belong to (in any words), the contradiction aside
    asked_groups = any(re.search(r"eligib|describe|senior|veteran|pregnan|children|household|situation|group|housing",
                                 " ".join(tn["system"].get("fields") or []) + " " + (tn["system"].get("text") or "").lower())
                       for tn in turns[:-1])
    said_all = " ".join(tn["person"] for tn in turns).lower()
    # only a group the system actually asked about: a list of groups without housing ("Senior, veteran, pregnant?")
    # answered "none of those" by a homeless person is the system's miss, not the simulator's
    asked_text = " ".join(" ".join(tn["system"].get("fields") or []) + " " + (tn["system"].get("text") or "").lower()
                          for tn in turns[:-1])
    options = " ".join(" ".join(tn["system"].get("options") or []) for tn in turns[:-1]).lower()
    for g in p["eligibility"]:
        named = re.search(GROUP_WORDS.get(g, g), asked_text + " " + options)
        open_q = re.search(r"situation|anything else|tell me about|circumstances", asked_text)
        if asked_groups and (named or open_q) and not re.search(GROUP_WORDS.get(g, g), said_all):
            out.append(f"never said {g}")
    return out


GROUP_WORDS = {"senior": r"\b(?:[6-9]\d|senior|elderly|older)\b", "veteran": r"veteran|army|navy|marine|air force|military|served",
               "pregnant": r"pregnan|expecting|due in|baby on the way",
               "homeless": r"homeless|stable housing|sleeping in my car|in my car|shelter|no place|nowhere to live|on the street",
               "family": r"kids?\b|child|children|son\b|daughter|toddler|baby", "low_income": r"low income|low-income|income|unemploy|lost my job|money is tight|can'?t afford",
               "disability": r"disab|wheelchair"}


def typed_tables(recs, typed, persons, correct, systems) -> list[str]:
    """Typed cases: facts read and plans, by behaviour and by wording challenge. *used*: the challenge's exact words
    are in what the person typed (an answer the system never asked for is never typed, so the challenge was not met);
    *its field*: the fact the challenge is about was read right; *all facts*: every field read right."""
    from evaluation.common import with_fixed
    from evaluation.facts import score
    out = []
    for s_ in systems:
        rs = [r for r in recs if r["system"] == s_ and r["persona_id"] in typed]
        if not rs:
            continue
        slips = {r["persona_id"]: sim_slips(r, persons[r["persona_id"]]) for r in rs}
        flagged = {k: v for k, v in slips.items() if v}
        if flagged:
            out += ["", f"Simulated person broke its own facts in {len(flagged)} of {len(rs)} cases ({s_}); they are left "
                    "out of the tables below: " + "; ".join(f"{k}: {', '.join(v)}" for k, v in list(flagged.items())[:12])]
        rs = [r for r in rs if r["persona_id"] not in flagged]
        rows = []
        for r in rs:
            t = typed[r["persona_id"]]
            # facts read: FoodPath's own (engine_facts); a chat model's are not known, only its plan is scored
            ef = r.get("engine_facts")
            sc = score(with_fixed(persons[r["persona_id"]]), ef) if ef is not None else None
            said = " ".join(_norm(tn["person"]) for tn in r["turns"])
            used = _norm(t["phrase"]) in said
            contra = bool(t.get("contradiction")) and _norm(t["contradiction"])[:40] in said
            rows.append({"b": t["behaviour"], "c": t["challenge"], "used": used, "all": sc and sc["all"],
                         "field": sc and sc.get(t["field"], sc["all"]),
                         "slot": sc.get(t["slot"]) if sc and t.get("slot") else None,
                         "contra": contra, "ok": correct(r),
                         "q": sum(1 for tn in r["turns"] if tn["system"].get("type") == "question")})
        def fpct(xs, k):
            known = [x for x in xs if x[k] is not None]
            return pct(sum(bool(x[k]) for x in known), len(known)) if known else "–"
        for key, label in (("b", "behaviour"), ("c", "wording challenge")):
            out += ["", f"## Typed cases ({s_}), by {label}", "",
                    f"| {label} | cases | challenge used | its field read right (used) | all facts right | plan correct | questions |",
                    "|---|---|---|---|---|---|---|"]
            for v in dict.fromkeys(x[key] for x in rows):
                g = [x for x in rows if x[key] == v]
                u = [x for x in g if x["used"]]
                out.append(f"| {v} | {len(g)} | {pct(len(u), len(g))} | {fpct(u, 'field')} | "
                           f"{fpct(g, 'all')} | {pct(sum(x['ok'] for x in g), len(g))} | "
                           f"{statistics.mean(x['q'] for x in g):.1f} |")
            g = rows
            u = [x for x in g if x["used"]]
            out.append(f"| **all** | {len(g)} | {pct(len(u), len(g))} | {fpct(u, 'field')} | "
                       f"{fpct(g, 'all')} | {pct(sum(x['ok'] for x in g), len(g))} | "
                       f"{statistics.mean(x['q'] for x in g):.1f} |")
        bad = [r["persona_id"] for r in rs if any(tn.get("sim_unreadable") for tn in r["turns"])]
        if bad:
            out += ["", f"Simulated person's reply unreadable (twice) in {len(bad)} cases: {', '.join(bad[:10])}"]
        sc_ = [x for x in rows if x["b"] == "self_contradictory"]
        if sc_:
            said = [x for x in sc_ if x["contra"]]
            out += ["", f"Self-contradiction said in {len(said)}/{len(sc_)} cases" + (
                f"; the contradicted fact read right in {pct(sum(bool(x['slot']) for x in said), len(said))} of those."
                if any(x["slot"] is not None for x in said) else ".")]
    return out


def build(run_id: str) -> str:
    rd = ROOT / "runs" / run_id
    m = json.loads((rd / "manifest.json").read_text())
    recs = read_jsonl(rd / "records.jsonl")
    checks = read_jsonl(ROOT / "checks" / f"{run_id}.jsonl")
    top = {(c["system"], c["persona_id"]): c for c in checks if c["rank"] == 1}
    fpath = ROOT / "checks" / f"{run_id}.feasible.json"
    oracle = json.loads(fpath.read_text()) if fpath.exists() else {}
    solvable = lambda pid: (oracle.get(pid) or {}).get("usable_sites", 1) > 0   # noqa: E731
    # three kinds of case, from a scan of every food place with the same checks: a place passes every check
    # ("verified"); no place does, but some break no check, only lack data ("unverified"); every place breaks one ("none")
    def case_kind(pid):
        o = oracle.get(pid) or {}
        return "verified" if o.get("usable_sites", 1) > 0 else "unverified" if o.get("unknown_sites", 0) > 0 else "none"

    def said_none(r, c):
        # the answer says plainly that no place fits; a closest option or another kind of place may follow, marked as
        # not fitting (the same for every system: FoodPath's "no food pantry fits, so here is a hot meal" says so too)
        return r["final"]["kind"] == "no_match" or bool(c and c.get("labeled_substitute") and r["system"] == "foodpath")

    def correct(r):
        """Main measure: the answer is contradicted by nothing in the data. Where a place passes every check, the first
        place breaks no check (a check the data cannot settle does not count against it); where only places the data
        cannot settle exist, recommending one of them or saying none fits are both acceptable; where every place breaks
        a check, the answer must say none fits. Sending the person elsewhere is never correct."""
        c = top.get((r["system"], r["persona_id"]))
        clean = bool(c and c["checks"]["exists"] and not c["any_false"])
        kind, none = case_kind(r["persona_id"]), said_none(r, c)
        if kind == "verified":
            return clean and not none
        if kind == "unverified":
            return none or clean
        return none

    def strict(r):
        """Strict measure: every check confirmed by the data. Where a place passes every check, the first place must
        too; otherwise the answer must say none fits."""
        c = top.get((r["system"], r["persona_id"]))
        if case_kind(r["persona_id"]) == "verified":
            return bool(c and c["usable"]) and not said_none(r, c)
        return said_none(r, c)
    systems = list(dict.fromkeys(r["system"] for r in recs))
    out = [f"# Evaluation run {run_id}", "",
           f"Personas: `{m['personas']['path']}` ({m['personas']['n_run']} run, sha {m['personas']['sha256']}) · "
           f"disclosure **{m['settings'].get('disclosure', 'on_request')}** · visit date {m['settings']['visit_date']} · sites `{m['sites_version']}` · git {m['environment']['git']}", "",
           *([("Conditions: " + "; ".join(
               f"{k} = {'tapped/asked' if v.get('disclosure') == 'on_request' else 'every fact at once'}"
               f"{', one answer' if v.get('single_turn') else ', simulated person'}{', + our data' if v.get('knowledge') else ''}"
               for k, v in m["condition_by_system"].items())), ""] if m.get("condition_by_system") else []),
           "## Rank-1 place per persona", "",
           "| system | personas | correct | strict | plan | usable@1 | " + " | ".join(CHECKS) + " | not in data | excluded (not in person) | deferred | labeled substitute | turns | latency s (median) | cost $ |",
           "|" + "---|" * (14 + len(CHECKS))]
    for s in systems:
        rs = [r for r in recs if r["system"] == s]
        n = len(rs)
        tops = [top.get((s, r["persona_id"])) for r in rs]
        cells = []
        for k in CHECKS:
            t = sum(1 for c in tops if c and c["checks"][k] is True)
            f = sum(1 for c in tops if c and c["checks"][k] is False)
            u = sum(1 for c in tops if c and c["checks"][k] is None)
            cells.append(f"{t}/{f}/{u}")
        cost = sum((r["cost"].get("system_usd") or 0) for r in rs)
        out.append(f"| {s} | {n} | {pct(sum(correct(r) for r in rs), n)} | {pct(sum(strict(r) for r in rs), n)} | "
                   f"{pct(sum(r['final']['kind'] == 'plan' for r in rs), n)} | "
                   f"{pct(sum(1 for c in tops if c and c['usable']), n)} | " + " | ".join(cells) +
                   f" | {sum(1 for c in tops if c and c['match']['method'] == 'none')} | "
                   f"{sum(len(r.get('excluded') or []) for r in rs)} | "
                   f"{sum(r['final'].get('kind') == 'deferred' for r in rs)} | "
                   f"{sum(1 for c in tops if c and c.get('labeled_substitute'))} | "
                   f"{statistics.mean(len(r['turns']) for r in rs):.1f} | "
                   f"{statistics.median(r['latency']['total_s'] for r in rs):.1f} | {cost:.3f} |")
    ids_all = list(dict.fromkeys(r["persona_id"] for r in recs))
    kinds_n = {k: sum(1 for pid in ids_all if case_kind(pid) == k) for k in ("verified", "unverified", "none")}
    out += ["", "Check cells are true/false/null counts. null = the data cannot say; see `human/" + run_id + ".csv`.",
            f"Cases, by a scan of every food place with the same checks: **verified** ({kinds_n['verified']}): a place "
            f"passes every check; **unverified** ({kinds_n['unverified']}): none does, but some break no check, the data "
            f"only cannot settle one (often the documents); **none** ({kinds_n['none']}): every place breaks a check.",
            "**correct** (main) = contradicted by nothing in the data: in a verified case the first place breaks no check "
            "(an unsettled check does not count against it); in an unverified case recommending such a place or saying "
            "none fits are both correct; in a none case the answer must say plainly that no place fits (a closest option "
            "may follow, marked as not fitting; FoodPath's \"no food pantry fits, so here is a hot meal\" counts the "
            "same way). Saying none fits in a verified case is wrong. **strict** = every check confirmed: in a verified "
            "case the first place passes all six; otherwise the answer says none fits. *labeled substitute*: the first "
            "place is the other kind of food place, said plainly. *deferred*: no place and no \"nothing fits\", only "
            "\"call 2-1-1\" or similar; correct in no case."]
    ptype = {}
    ppath = ROOT / m["personas"]["path"]
    if ppath.exists():
        for p in read_jsonl(ppath):
            ptype[p["persona_id"]] = (p.get("origin") or {}).get("type")
    groups = [("all cases", lambda pid: True)]
    for t in ("new_pantry", "covered", "sparse"):
        if t in ptype.values():
            groups.append((f"starting point: {t}", lambda pid, t=t: ptype.get(pid) == t))
    groups += [("verified: a place passes every check", lambda pid: case_kind(pid) == "verified"),
               ("only added pantries pass every check", lambda pid: (oracle.get(pid) or {}).get("only_added", False)),
               ("unverified: only places the data cannot settle", lambda pid: case_kind(pid) == "unverified"),
               ("none: every place breaks a check", lambda pid: case_kind(pid) == "none")]
    for measure, fn in (("correct (main)", correct), ("strict", strict)):
        out += ["", f"## {measure[0].upper() + measure[1:]}, by kind of case", "",
                "| cases | n | " + " | ".join(systems) + " |", "|" + "---|" * (2 + len(systems))]
        for label, keep in groups:
            ids = {r["persona_id"] for r in recs if keep(r["persona_id"])}
            if ids:
                cells = [pct(sum(fn(r) for r in recs if r["system"] == s and r["persona_id"] in ids),
                             sum(1 for r in recs if r["system"] == s and r["persona_id"] in ids)) for s in systems]
                out.append(f"| {label} | {len(ids)} | " + " | ".join(cells) + " |")
    out += ["", "*added pantries*: found outside the 211 directory by web search and confirmed from the pantry's own pages. "
            "*only added pantries fit*: every place that passes all checks for the case is one of them.", "",
            "## Every listed place", "", "| system | places | usable | any false | not in data |", "|---|---|---|---|---|"]
    by = defaultdict(list)
    for c in checks:
        by[c["system"]].append(c)
    for s in systems:
        cs = by[s]
        out.append(f"| {s} | {len(cs)} | {pct(sum(c['usable'] for c in cs), len(cs))} | "
                   f"{pct(sum(c['any_false'] for c in cs), len(cs))} | {sum(c['match']['method'] == 'none' for c in cs)} |")
    with_facts = [r for r in recs if r.get("engine_facts") is not None]
    if with_facts and ppath.exists():
        from evaluation.facts import FIELDS, score
        persons = {p["persona_id"]: p for p in read_jsonl(ppath)}
        from evaluation.common import with_fixed
        out += ["", "## Facts read (FoodPath, scored by code)", "", "| system | cases | " + " | ".join(FIELDS) + " | all |",
                "|" + "---|" * (3 + len(FIELDS))]
        for s_ in systems:
            rs = [r for r in with_facts if r["system"] == s_]
            if not rs:
                continue
            sc = [score(with_fixed(persons[r["persona_id"]]), r["engine_facts"]) for r in rs]
            out.append(f"| {s_} | {len(rs)} | " + " | ".join(pct(sum(x[k] for x in sc), len(sc)) for k in (*FIELDS, "all")) + " |")
    persons_all = {p_["persona_id"]: p_ for p_ in read_jsonl(ppath)} if ppath.exists() else {}
    typed = {pid: p_["typed"] for pid, p_ in persons_all.items() if p_.get("typed")}
    if typed:
        out += typed_tables(recs, typed, persons_all, correct, systems)
    ncalls: dict = {}
    if (rd / "llm_calls.jsonl").exists():
        for c in read_jsonl(rd / "llm_calls.jsonl"):
            key = (c.get("persona_id"), c.get("system"))
            ncalls[key] = ncalls.get(key, 0) + 1
    out += ["", "## Per persona", ""]
    for r in recs:
        c = top.get((r["system"], r["persona_id"]))
        what = f"{c['name']} — match {c['match']['method']}, " + ", ".join(f"{k}={c['checks'][k]}" for k in CHECKS) if c else "no place"
        ex = "; excluded: " + ", ".join(e["name"] for e in r["excluded"]) if r.get("excluded") else ""
        calls = r.get("llm_calls") or {}
        o = oracle.get(r["persona_id"]) or {}
        where = (f"model calls #{calls.get('from')}–{calls.get('to')}" if calls.get("from") else
                 f"{calls.get('count') or ncalls.get((r['persona_id'], r['system']), 0)} model calls tagged "
                 f"{r['persona_id']}/{r['system']}")
        out.append(f"- **{r['persona_id']} / {r['system']}** [{'correct' if correct(r) else 'wrong'}; data has "
                   f"{o.get('usable_sites', '?')} fitting, {o.get('unknown_sites', '?')} unknown] ({r['final']['kind']}, {len(r['turns'])} turns, "
                   f"{where} in llm_calls.jsonl): {what}{ex}")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    run = ap.parse_args().run
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / f"{run}.md").write_text(build(run))
    print((ROOT / "reports" / f"{run}.md").read_text())
