# Typed cases: making the reading of facts harder (design, for review)

Status: implemented (not yet run). Decided 2026-11-30: today = Sunday 2026-12-06; two typed versions per case (426); corrections kept.

## Goal

The 213 test cases measure decisions: the simulated person taps FoodPath's answer chips, so FoodPath always gets the
facts as structured values, and reading them is close to free. This set measures **reading**: the person types every
answer, in everyday words, with the kinds of difficulty real people bring.

* Same 213 cases, same people, same true facts, same reference answers (the oracle scan does not change).
* Each case's tapped run is its own control: the difference between tapped and typed is the cost of reading.
* FoodPath only (full system). Chat models are not run here. Ablations are out of scope for now.

## Two axes per typed case

Every typed case gets **one behaviour** (axis A) and **one wording challenge** (axis B), assigned by a seeded
rotation. Each case has two typed versions (-a, -b) that share neither behaviour nor challenge: 426 typed cases,
about 85 per behaviour and 61 per challenge.

### A. Behaviour (from HoosierHelp, `vendor/hoosierhelp/eval/llm_user.py`; comparable with Kaiwen's paper)

| behaviour | what the person does | share |
|---|---|---|
| normal | answers what is asked, plainly | 1/5 |
| rambling | each answer adds a mundane off-topic sentence or question (laundry, a phone notification); the noise holds no fact | 1/5 |
| impatience | answers fully but complains about the questions, asks to hurry | 1/5 |
| self_contradictory | once, on one chosen fact, asserts and denies it in the same reply ("I can bring my ID, but I don't have my ID"); if asked again, gives the true fact | 1/5 |
| unsupported_request | opens with something FoodPath cannot do ("can you just buy me groceries", "can you send me $50"); the real need stays clear | 1/5 |

HoosierHelp's rules are kept: noise never contains a real fact, a contradiction is not phrased as a correction, a
contradiction is resolved when asked.

### B. Wording challenge (ours: the six facts FoodPath reads, said indirectly)

A challenge is only given to a case whose true facts it fits. The wording comes from a fixed phrase bank (below), not
from the simulator's imagination, so the true fact stays known. Target about 30 cases per challenge.

| challenge | fits | example wording | true fact |
|---|---|---|---|
| B1 relative date | all | "tomorrow", "the day after tomorrow", "this Saturday", "on Wednesday" (never "next X", which people read two ways); computed by code from the fixed today | the case's date |
| B2 kind, implied | all | meal: "I'm at a motel with no stove, I need something to eat tonight"; groceries: "I need to stock up, the fridge is empty" | meal / pantry |
| B3 documents, indirect | all | "my driver's license" (photo ID); "I've got a light bill with my address" (proof of address); "I get pay stubs" (income); none: "I lost my wallet, I've got nothing on me" | the case's documents |
| B4 group, indirect | case has a group, or none | senior: "I'm 71"; veteran: "I was in the Army"; pregnant: "I'm due in March"; homeless: "I've been sleeping in my car"; family: "my kids are 3 and 6"; low income: "I lost my job, I'm on unemployment"; none + distractor: "my mom is 80, but it's just for me" | the case's groups |
| B5 travel, indirect | all | "my neighbor can drive me" (drive); "I take the number 8 bus" (transit); "my car's in the shop, so I walk" (walk, not drive) | the case's ways of travel |
| B6 correction | all | "Tuesday... no wait, Wednesday is better for me"; "I can drive - oh, no, my daughter has the car this week" | the fact after the correction |
| B7 mixed yes and no | all | "I have my driver's license, but no bills or anything else"; "I don't have a car, but I can take the bus" | the documents or ways of travel, as said |

Left out on purpose:

* Hedges about a fact ("I think my ID is in the car"): the true fact is unclear, so it cannot be scored.
* An expired license: whether it counts as a photo ID depends on the pantry, so no single true fact.

### Openings

All typed openings are typed text: no date button (`opening_kind` = typed). The opening states the need and, when the
case's challenge belongs in the opening (B1, B2, unsupported_request), carries it. Every other fact is still revealed
only when asked, as in the tapped cases.

## The date problem (must fix before B1)

The model does not know the date: FoodPath puts a line with the current date at the top of every reading prompt
(`core/turn.py` `date_note`), and reads it from the computer's clock, as do `core/visit.today()`, the past-date check
and the search's "now". Runs on different days would read "this Saturday" as different dates.

Fix without touching the engine: FoodPath runs in-process in the evaluation, so for typed runs the evaluation replaces
the clock in those engine modules (only there, not the whole process, so latency and network timing stay real) with a
fixed time, **Sunday 2026-12-06, 9:00 AM Indiana time**. Every case date (Dec 7-12) then falls in the coming week, and
each relative phrase has one meaning. A check after every case: the date line the models saw says "Sunday, December 6,
2026", or the run stops. The live-app class (FoodPathLive) cannot do this and is not used for typed runs. The
simulator does not work out dates: the phrase it uses is computed by code.

## Scoring

1. **Facts read**, field by field: `facts.py` on `engine_facts` (day, kind, documents, eligibility, modes, cooking),
   and `all`. Code only, no data involved, so no circularity.
2. **Plan correct**: the same two measures as the main table (correct, strict), on the same reference answers.
3. **Questions per case**, and turns.

Reported by behaviour, by challenge, and against the tapped control of the same case.

## Guarding the simulator

The simulator is an LLM and could leak a fact or invent one.

* It gets the case's behaviour and the exact phrase to use for its challenge, and the rest of its facts as now.
* A code check after each run: the challenge phrase appears in the transcript (otherwise the case is flagged and
  excluded from the per-challenge table).
* A Llama check of every person turn against the true facts: any reply stating a different fact is flagged.
* 30 transcripts read by hand before the full run.

## Implementation (once approved)

1. `generate_typed.py`: from `v2.jsonl`, writes `v2-typed.jsonl` with a `typed` block per case
   (`{"behaviour", "challenge", "phrases", "opening"}`), seeded; prints the counts per value.
2. `simulate.py`: the behaviour instructions (adapted from HoosierHelp) and the phrase bank, used when `typed` is
   present.
3. Evaluation side (engine unchanged): the fixed clock for typed runs; `engine_facts` saved on every FoodPath record (tapped runs too).
4. `report.py`: the facts-read tables by behaviour and by challenge, and against the tapped control.
5. A 30-case pilot, read by hand; then the full set.

Cost: FoodPath runs about 40K input tokens per case on Qwen3-32B, plus the simulator and checks.

## Files

* `generate_typed.py` -> `v2-typed.jsonl` (seed 7).
* `../clock.py`: the frozen clock; `run.py --today 2026-12-06` (required for typed cases; FoodPath only).
* `../simulate.py`: `BEHAVIOUR`, `typed_note` (fixed wording, the contradiction rule, the `contradicted` flag).
* `../report.py`: `typed_tables` (by behaviour, by challenge; "challenge used" is an exact-words check).

Run:

    PYTHONPATH=backend .venv/bin/python -m evaluation.run --systems foodpath \
        --personas evaluation/personas/v2-typed.jsonl --today 2026-12-06 --run-id typed-pilot --limit 30
