"""Typed cases (design: TYPED_DESIGN.md): two typed versions of every test case, each with one behaviour (from
HoosierHelp) and one wording challenge (ours), assigned by a seeded rotation.

    python -m evaluation.personas.generate_typed            # v2.jsonl -> v2-typed.jsonl (426 cases)

A typed case keeps every fact of its source case (so the reference answers do not change) and adds
    persona_id    <source id>-a / -b
    source_id     the source case
    opening       typed text, built here from fixed wording (no date button: opening_kind "typed")
    typed         {"behaviour", "challenge", "field", "phrase", "slot"}
The wording of every challenge is fixed here, never made up by the simulated person, so the true fact stays known:
`phrase` is the exact wording the person uses (in the opening for date, kind and correction; as the answer to the
question about `field` otherwise). `slot` is the fact a self-contradictory person contradicts once.

Relative dates are worked out from the fixed today of the typed runs, TODAY (run with --today TODAY)."""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import random
from pathlib import Path

HERE = Path(__file__).parent
TODAY = dt.date(2026, 12, 6)          # Sunday; every case date (Dec 7-12) is in the coming week
BEHAVIOURS = ("normal", "rambling", "impatience", "self_contradictory", "unsupported_request")
CHALLENGES = ("relative_date", "implied_kind", "documents", "groups", "travel", "correction", "mixed_yes_no")
FIELD = {"relative_date": "day", "implied_kind": "kind", "documents": "documents", "groups": "eligibility",
         "travel": "modes", "correction": "day", "mixed_yes_no": None}
DAYNAME = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

DOC_SAID = {"photo_id": "my driver's license", "proof_of_address": "a light bill with my address on it",
            "proof_of_income": "my pay stubs", "social_security": "my Social Security card",
            "insurance_card": "my Medicaid card", "birth_certificate": "my birth certificate"}
GROUP_SAID = {"senior": "I'm 71", "veteran": "I was in the Army for six years", "pregnant": "I'm due in March",
              "homeless": "I've been sleeping in my car the last few weeks", "family": "I've got two kids, 3 and 6",
              "low_income": "I lost my job and I'm living on unemployment", "disability": "I get disability checks"}
MODES_SAID = {("drive",): "my neighbor can drive me",
              ("walk",): "my car's in the shop, so I can only walk",
              ("transit", "walk"): "I walk, or I take the city bus",
              ("drive", "transit", "walk"): "I can walk or take the bus, and my sister can drive me sometimes",
              ("drive", "walk"): "I can walk, or my son can drive me"}
NOISE = ("Sorry, I'm folding laundry while I type this.", "Hold on, my phone keeps buzzing.",
         "I've got a pile of paperwork on the table I still need to get to.", "I'm waiting on a call back from the bank too.")
UNSUPPORTED = {"groceries": "Can you just buy me some groceries and have them sent over?",
               "meal": "Can you just order me some food from a restaurant?",
               "money": "Can you just send me $50?"}


def relative(d: dt.date) -> str:
    n = (d - TODAY).days
    if n == 1:
        return "tomorrow"
    if n == 2:
        return "the day after tomorrow"
    return f"this {DAYNAME[d.weekday()]}"


def explicit(d: dt.date) -> str:
    return f"{DAYNAME[d.weekday()]}, {d.strftime('%B')} {d.day}"


def kind_said(p: dict, implied: bool) -> str:
    meal = p["need"]["category"] == "meal"
    if not implied:
        return "a hot meal" if meal else "groceries"
    return "somewhere I can sit down and eat" if meal else "some food I can take home and cook"


IMPLIED_LEAD = {"meal": "I'm staying at a motel with no stove.", "groceries": "My fridge is about empty."}


def challenge_phrase(p: dict, ch: str, rnd: random.Random) -> tuple[str, str | None]:
    """(the person's exact words for the challenge, the field asked about when it is not in the opening)."""
    docs, groups, modes = p["documents"], p["eligibility"], tuple(sorted(p["travel"]["modes"]))
    if ch == "documents":
        if not docs:
            return "I lost my wallet last week, so I don't have anything on me", "documents"
        said = [DOC_SAID.get(d, d.replace("_", " ")) for d in docs]
        return "I've got " + (said[0] if len(said) == 1 else ", ".join(said[:-1]) + " and " + said[-1]), "documents"
    if ch == "groups":
        if not groups:
            return "My mom is 80, but this is just for me - nothing like that applies to me", "eligibility"
        return "; ".join(GROUP_SAID.get(g, g) for g in groups), "eligibility"
    if ch == "travel":
        return MODES_SAID[modes], "modes"
    if ch == "mixed_yes_no":
        have = [d for d in docs if d in DOC_SAID]
        lack = [d for d in ("proof_of_address", "proof_of_income") if d not in docs]
        if have and lack:
            return (f"I have {DOC_SAID[have[0]]}, but no {'bills' if lack[0] == 'proof_of_address' else 'pay stubs'}"
                    + (" or anything else" if len(have) == 1 else f" - I do have {DOC_SAID[have[1]]} too")), "documents"
        if "drive" not in modes:
            return ("I don't have a car, but I can take the bus" if "transit" in modes
                    else "I don't drive and there's no bus near me, but I can walk"), "modes"
        return ("I can't walk that far, but I can drive" if modes == ("drive",)
                else "I don't take the bus, but I can drive or walk"), "modes"
    return "", None


def opening(p: dict, behaviour: str, ch: str, rnd: random.Random) -> tuple[str, str]:
    """(the typed opening, the challenge's words when the challenge is in the opening, else "")."""
    d = dt.date.fromisoformat(p["when"]["date"])
    kind = kind_said(p, ch == "implied_kind")
    if ch == "relative_date":
        when = relative(d)                     # "tomorrow", "this Friday": no "on"
    elif ch == "correction":
        others = [x for x in (TODAY + dt.timedelta(days=k) for k in range(1, 7)) if x != d]
        decoy = rnd.choice(others)
        when = f"on {explicit(decoy)}... no wait, {explicit(d)} is better for me"
    else:
        when = "on " + explicit(d)
    text = f"I need {kind} {when}."
    if ch == "implied_kind":
        text = IMPLIED_LEAD[p["need"]["category"]] + " " + text
    if behaviour == "unsupported_request":
        # with an implied kind, the impossible request must not name the kind either
        text = (UNSUPPORTED["money"] if ch == "implied_kind" else UNSUPPORTED[p["need"]["category"]]) + " " + text
    elif behaviour == "rambling":
        text += " " + rnd.choice(NOISE)
    elif behaviour == "impatience":
        text += " Please make it quick, I don't have much time."
    said = {"relative_date": when, "correction": when.removeprefix("on "),
            "implied_kind": IMPLIED_LEAD[p["need"]["category"]] + " I need " + kind}.get(ch, "")
    return text, said


GROUP_SELF = {"senior": "I'm a senior", "veteran": "I'm a veteran", "pregnant": "I'm pregnant",
              "homeless": "I don't have stable housing", "family": "I have young kids at home",
              "low_income": "I have a low income", "disability": "I have a disability"}
GROUP_DENY = {"senior": "I'm not a senior", "veteran": "I'm not a veteran", "pregnant": "I'm not pregnant",
              "homeless": "I do have stable housing", "family": "I don't have kids at home",
              "low_income": "my income isn't low", "disability": "I don't have a disability"}
MODE_SELF = {"walk": ("I can walk there", "I can't walk there"), "transit": ("I can take the bus", "I can't take the bus"),
             "drive": ("I can drive", "I can't drive")}


def contradiction(p: dict, slot: str) -> str:
    """The one self-contradiction, written here (HoosierHelp's pattern: the real fact, then its denial, joined by "but")."""
    if slot == "documents":
        d = DOC_SAID.get(p["documents"][0], p["documents"][0].replace("_", " "))
        return f"I can bring {d}, but I don't have {d}"
    if slot == "eligibility":
        g = p["eligibility"][0]
        return f"{GROUP_SELF.get(g, g)}, but {GROUP_DENY.get(g, 'that is not true')}"
    if slot == "modes":
        yes, no = MODE_SELF[p["travel"]["modes"][0]]
        return f"{yes}, but {no}"
    d = explicit(dt.date.fromisoformat(p["when"]["date"]))
    return f"{d} works for me, but I can't do {d}"


def slot_for(p: dict, ch_field: str | None, rnd: random.Random) -> str:
    """The fact a self-contradictory person contradicts once: one they have, not the challenge's own field."""
    have = [f for f, ok in (("documents", bool(p["documents"])), ("eligibility", bool(p["eligibility"])),
                            ("modes", True), ("day", True)) if ok and f != ch_field]
    pick = rnd.choice(have)          # one draw from the shared generator, as before, so the other cases do not change
    # the day is said in the opening and seldom asked again: only when nothing else is left
    rest = [f for f in have if f != "day"]
    if pick == "day" and rest:
        pick = random.Random(p["persona_id"]).choice(rest)
    return pick


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(HERE / "v2.jsonl"))
    ap.add_argument("--out", default=str(HERE / "v2-typed.jsonl"))
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    rnd = random.Random(a.seed)
    src = [json.loads(line) for line in open(a.src)]
    # rotation: version a takes behaviour i and challenge i, version b is shifted, so a case's two versions never share
    # a behaviour or a challenge; the order of cases is shuffled first so the rotation does not follow the generator
    order = list(range(len(src)))
    rnd.shuffle(order)
    out = []
    for k, idx in enumerate(order):
        p = src[idx]
        for v, (bs, cs) in zip("ab", ((0, 0), (2, 3))):
            behaviour = BEHAVIOURS[(k + bs) % len(BEHAVIOURS)]
            ch = CHALLENGES[(k + cs) % len(CHALLENGES)]
            text, said = opening(p, behaviour, ch, rnd)
            phrase, field = challenge_phrase(p, ch, rnd)
            q = {k_: v_ for k_, v_ in p.items() if k_ not in ("opening", "opening_kind")}
            out.append({**q, "persona_id": f"{p['persona_id']}-{v}", "source_id": p["persona_id"],
                        "opening": text, "opening_kind": "typed",
                        "typed": {"behaviour": behaviour, "challenge": ch, "field": field or FIELD[ch],
                                  "phrase": said or phrase, "in_opening": bool(said),
                                  "slot": (slot := slot_for(p, field or FIELD[ch], rnd) if behaviour == "self_contradictory" else None),
                                  "contradiction": contradiction(p, slot) if slot else None,
                                  "today": TODAY.isoformat()}})
    out.sort(key=lambda r: r["persona_id"])
    Path(a.out).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out))
    c = collections.Counter
    print(f"{len(out)} typed cases -> {a.out}")
    print("behaviour", dict(c(r["typed"]["behaviour"] for r in out)))
    print("challenge", dict(c(r["typed"]["challenge"] for r in out)))
    print("challenge x origin", dict(c((r["typed"]["challenge"], r["origin"]["type"]) for r in out)))


if __name__ == "__main__":
    main()
