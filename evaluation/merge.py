"""Put systems from several runs into one run, then check and report it (no model calls).

    PYTHONPATH=backend python -m evaluation.merge --into A-all --from v1-A:foodpath --from br-A

`--from <run>[:system,system]` takes those systems (all, without a list) from evaluation/runs/<run>; the first source
wins when two give the same system and persona. The runs must be of the same persona file, condition (disclosure),
visit date, fixed conditions and site data, or the merge stops. A different simulated person or extractor between
sources is allowed but printed and recorded per system in the manifest (`aux_by_system`): the systems were then not
talked to by the same simulated person, which a report must say.

Each record keeps its model calls: they are copied into the merged llm_calls.jsonl and renumbered, with `copied_from`
naming the source run and call number.

`--cases <persona file>` joins runs of different persona files that are parts of one test set (e.g. v2.jsonl and
v2-docs.jsonl into v2-all.jsonl): every case of every source must be in that file with the same content, and the
merged run records that file as its personas.

    PYTHONPATH=backend python -m evaluation.merge --into all-v2-fp --cases personas/v2-all.jsonl \
        --from v2-full-fp-fix --from v2-docs-fp"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from evaluation import check, report
from evaluation.common import ROOT, append_jsonl, read_jsonl

SAME = ("disclosure", "visit_date", "fixed", "sites")      # settings that must agree between merged runs


def _manifest(run_id: str) -> dict:
    p = ROOT / "runs" / run_id / "manifest.json"
    if not p.exists():
        raise SystemExit(f"no run {run_id} (looked for {p})")
    return json.loads(p.read_text())


def copy_records(src_id: str, rd: Path, systems: set | None, ids: set | None, skip: set, suffix: str = "") -> dict:
    """Records of `systems` (all when None) for persona `ids` (all when None) from run `src_id` into run dir `rd`, with
    their model calls; records whose (system, persona) is in `skip` are left out. Returns {system: count}."""
    src = ROOT / "runs" / src_id
    log_path = rd / "llm_calls.jsonl"
    calls = read_jsonl(src / "llm_calls.jsonl") if (src / "llm_calls.jsonl").exists() else []
    n = sum(1 for _ in open(log_path)) if log_path.exists() else 0
    copied: dict = {}
    for r in read_jsonl(src / "records.jsonl"):
        name = r["system"] + suffix
        key = (name, r["persona_id"])
        if (systems is not None and r["system"] not in systems) or (ids is not None and r["persona_id"] not in ids) or key in skip:
            continue
        rng = r.get("llm_calls") or {}
        first = n + 1
        mine = (lambda c: rng["from"] <= c["n"] <= rng["to"]) if rng.get("from") else \
            (lambda c: c.get("persona_id") == r["persona_id"] and c.get("system") == r["system"])
        for c in calls:
            if mine(c):
                n += 1
                append_jsonl(log_path, {**c, "n": n, "copied_from": {"run_id": src_id, "n": c["n"]},
                                        **({"system": c.get("system", "") + suffix} if suffix and c.get("system") else {})})
        append_jsonl(rd / "records.jsonl", {**r, "system": name, "run_id": rd.name,
                                            "copied_from": r.get("copied_from") or src_id,
                                            "llm_calls": {"file": "llm_calls.jsonl", "persona_id": r["persona_id"],
                                                          "system": name, "count": n - first + 1}})
        skip.add(key)
        copied[name] = copied.get(name, 0) + 1
    return copied


def aux_of(m: dict) -> dict:
    s = m["settings"]
    return {"simulator_model": s.get("simulator_model"), "extractor_model": s.get("extractor_model"),
            "aux_backend": s.get("aux_backend", s.get("backend", "openrouter"))}


def check_cases(m: dict, name: str, cases: dict) -> None:
    """Every case of run `name` is in the joined case file, unchanged."""
    src = ROOT / m["personas"]["path"]
    own = {p["persona_id"]: p for p in read_jsonl(src)}
    for pid in m["personas"]["ids"]:
        if pid not in cases:
            raise SystemExit(f"{name}: case {pid} is not in the joined case file")
        if own.get(pid) != cases[pid]:
            raise SystemExit(f"{name}: case {pid} differs from the joined case file")


def check_same(first: dict, other: dict, name: str, skip: tuple = ()) -> None:
    if "personas" not in skip and first["personas"]["sha256"] != other["personas"]["sha256"]:
        raise SystemExit(f"{name}: a different persona file (sha {other['personas']['sha256']} vs {first['personas']['sha256']})")
    for k in SAME:
        if k in skip:
            continue
        a, b = first["settings"].get(k), other["settings"].get(k)
        if a != b:
            raise SystemExit(f"{name}: setting {k} differs ({b!r} vs {a!r})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--into", required=True, help="the new run id")
    ap.add_argument("--from", dest="sources", action="append", required=True, help="<run>[:system,system]")
    ap.add_argument("--allow-different-condition", action="store_true",
                    help="combine runs of different conditions (e.g. FoodPath's tapped answers with chat models given "
                         "every fact at once); each system's condition is recorded")
    ap.add_argument("--cases", default="", help="the joined persona file, when the sources are of different ones")
    a = ap.parse_args()
    rd = ROOT / "runs" / a.into
    if rd.exists():
        raise SystemExit(f"{rd} exists: pick another --into")
    srcs = []
    for spec in a.sources:
        run_id, _, systems = spec.partition(":")
        srcs.append((run_id, set(systems.split(",")) if systems else None, _manifest(run_id)))
    base = srcs[0][2]
    cases = None
    if a.cases:
        from evaluation.common import sha256
        cpath = (ROOT / a.cases).resolve()
        cases = {p["persona_id"]: p for p in read_jsonl(cpath)}
        for run_id, _, m in srcs:
            check_cases(m, run_id, cases)
        base = {**base, "personas": {"path": str(cpath.relative_to(ROOT)), "sha256": sha256(cpath), "ids": []}}
    for run_id, _, m in srcs[1:]:
        check_same(base, m, run_id, skip=(("disclosure",) if a.allow_different_condition else ()) + (("personas",) if cases else ()))
    rd.mkdir(parents=True)
    skip: set = set()
    merged = {"run_id": a.into, "merged_from": [], "systems": {}, "aux_by_system": {},
              "personas": base["personas"], "settings": base["settings"], "sites_version": base.get("sites_version"),
              "environment": base.get("environment")}
    (rd / "manifest.json").write_text(json.dumps(merged, indent=1) + "\n")    # check.py reads the persona path from it
    ids = set(base["personas"]["ids"])
    for run_id, systems, m in srcs:
        # runs of different conditions can hold systems of the same name: "every fact at once" ones get "@once"
        suffix = "@once" if a.allow_different_condition and m["settings"].get("single_turn") else ""
        copied = copy_records(run_id, rd, systems, None, skip, suffix)
        merged["merged_from"].append({"run_id": run_id, "records": copied, **aux_of(m),
                                      "environment": m.get("environment")})
        for name in copied:
            merged["systems"][name] = (m.get("systems") or {}).get(name[:-len(suffix)] if suffix else name, {})
            merged["aux_by_system"][name] = aux_of(m)
            merged.setdefault("condition_by_system", {})[name] = {k: m["settings"].get(k) for k in
                                                                 ("disclosure", "single_turn", "knowledge")}
        ids |= set(m["personas"]["ids"])
        print(f"{run_id}: {copied}")
    merged["personas"] = {**base["personas"], "ids": sorted(ids), "n_run": len(ids)}
    (rd / "manifest.json").write_text(json.dumps(merged, indent=1) + "\n")
    sims = {json.dumps(v, sort_keys=True) for v in merged["aux_by_system"].values()}
    if len(sims) > 1:
        print("WARNING: the systems did not have the same simulated person / extractor:")
        for name, v in merged["aux_by_system"].items():
            print(f"  {name}: {v}")
    check.run_checks(a.into)
    (ROOT / "reports" / f"{a.into}.md").write_text(report.build(a.into))
    print(f"report: evaluation/reports/{a.into}.md")


if __name__ == "__main__":
    main()
