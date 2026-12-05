"""The turn handler end to end with the deterministic fake model and the demo sites."""
import dataclasses

from foodpath.adapters.llm_fake import FakeLLM
from foodpath.core.config import EngineConfig
from foodpath.core.engine import wording as W
from foodpath.core.models import ErrorEvent, PlanEvent, QuestionEvent, SessionState, StateEvent, StatusEvent
from foodpath.core.turn import handle_turn
from tests.conftest import make_deps

CFG = EngineConfig()


async def run(state, text, deps, cfg=CFG):
    events = [ev async for ev in handle_turn(state, text, deps, cfg)]
    final = [e for e in events if not isinstance(e, (StatusEvent, StateEvent))]
    assert len(final) == 1, events
    return events, final[0]


async def converse(deps, *messages, cfg=CFG):
    st = SessionState.new("s1")
    outs = []
    for m in messages:
        _, final = await run(st, m, deps, cfg)
        outs.append(final)
    return st, outs


async def test_full_conversation_reaches_a_plan(deps):
    st, outs = await converse(deps, "I need food for my family", "Maple County", "Wednesday, I can walk in", "no preference")
    assert [type(o) for o in outs] == [QuestionEvent] * 3 + [PlanEvent]
    plan = outs[-1].plan
    assert plan.complete and plan.items[0].site.site_id == "demo-001"
    assert plan.items[0].program["schedule"] == {"day": "wed"} and not plan.items[0].program["intake_methods"]   # never a filter
    assert plan.site_data_version == "demo-1"
    assert st.done and st.agent_turns <= CFG.max_agent_turns


async def test_every_question_has_a_reason_and_names_its_fields(deps):
    _, outs = await converse(deps, "I need food")
    q = outs[0]
    assert q.reason and q.fields and "?" in q.text


async def test_state_event_precedes_the_final_event(deps):
    events, _ = await run(SessionState.new("s"), "I need food", deps)
    kinds = [e.type for e in events]
    assert kinds.index("state") == len(kinds) - 2


async def test_empty_search_asks_a_repair_question_then_relaxes(deps):
    st, outs = await converse(deps, "I need groceries in River County", "Sunday, walk in", "none",
                              "I'm flexible on the schedule, any day works")
    repair = outs[2]
    assert isinstance(repair, QuestionEvent) and "could not find" in repair.text.lower() and "schedule" in repair.text
    plan = outs[3].plan
    assert plan.complete and plan.items[0].program["schedule"] == {} and plan.items[0].program["counties"] == ["RIVER"]


async def test_two_needs_get_one_site_each(deps):
    _, outs = await converse(deps, "I need food and a place to stay in Cedar County", "any day, I can call", "no")
    plan = outs[-1].plan
    assert [i.category for i in plan.items] == ["Food Assistance", "Housing and Shelter"]
    assert all(i.site for i in plan.items)


async def test_unchanged_receivers_are_reused(sites):
    llm = FakeLLM()
    deps = make_deps(sites, llm)
    st = SessionState.new("s")
    await run(st, "I need food in Maple County", deps)
    llm.calls.clear()
    await run(st, "Wednesday, walk in", deps)                     # only schedule/access inputs change
    roles = {r for r, _ in llm.calls}
    assert "logistics" not in roles and {"access", "schedule"} <= roles


async def test_call_budget_degrades_to_greedy_only(sites):
    llm = FakeLLM()
    deps = make_deps(sites, llm)
    cfg = dataclasses.replace(CFG, max_calls_step=6)
    await run(SessionState.new("s"), "I need food", deps, cfg)
    # intake (5 draws) fits; every receiver beyond the step budget runs greedy only
    assert len([r for r, _ in llm.calls if r == "intake"]) == 5
    assert len([r for r, _ in llm.calls if r in ("access", "schedule", "logistics")]) == 3


async def test_invalid_model_output_retries_once_then_errors(sites):
    class Garbled(FakeLLM):
        def _text(self, req, draw):
            self.calls.append((req.role, req.purpose))
            return "not a tool call"
    llm = Garbled()
    _, final = await run(SessionState.new("s"), "I need food", make_deps(sites, llm))
    assert isinstance(final, ErrorEvent) and final.code == "invalid_model_output"
    assert [p for r, p in llm.calls if r == "intake"] == ["intake"] * 5 + ["intake:retry"] * 5   # one retry, then give up


async def test_model_outage_is_an_error_event_and_the_caller_does_not_save(sites):
    class Down(FakeLLM):
        async def sample(self, req, n):
            raise TimeoutError("throttled")
    deps = make_deps(sites, Down())
    events, final = await run(SessionState.new("s"), "I need food", deps)
    assert isinstance(final, ErrorEvent) and final.code == "model_unavailable"
    assert not any(isinstance(e, StateEvent) for e in events)


async def test_sampled_disagreement_on_a_decisive_field_is_asked(sites):
    """Greedy reads Wednesday, 2 of 4 samples read Saturday: different days return different sites, so once the
    budgeted intake questions are done the controller asks about the day."""
    def perturb(req, draw, text):
        return text.replace('"day": "wed"', '"day": "sat"') if req.role == "intake" and draw % 2 else text
    deps = make_deps(sites, FakeLLM(perturb=perturb))
    st, outs = await converse(deps, "I need food in Maple County", "Wednesday, walk in", "none")
    assert isinstance(outs[-1], QuestionEvent)
    assert st.asked_qids[-1] == "need-1:schedule" and st.items_used == 1


async def test_a_new_message_after_a_plan_starts_a_new_search(deps):
    st, _ = await converse(deps, "I need food for my family", "Maple County", "Wednesday, I can walk in", "no preference")
    _, final = await run(st, "Now I also need clothes", deps)
    assert isinstance(final, (QuestionEvent, PlanEvent))
    assert st.agent_turns == 1 and not st.done and st.found == {}


def test_wording_validation():
    assert W.valid_question("Where would you like to go?", ["location"])
    assert not W.valid_question("Which works: walk-in, online, or by phone?", ["intake method"])       # lists options
    assert not W.valid_question("Could you share more?", ["schedule"])                                 # misses the field
    assert not W.valid_question("Such as Monday? Or Tuesday? Or?", ["schedule"])
    # seen live: options after "like", and the internal instruction echoed with raw values
    assert not W.valid_question("Do you have a preferred way to apply, like calling, going in person, or applying online?", ["intake method"])
    assert not W.valid_question('For the Food Assistance need, which available documents applies: "photo_id" or "unknown"?', ["available documents"])
    assert W.valid_question("Is there a day or time that works best for you?", ["schedule"])
    assert "no preference" in W.template_question(["schedule"], ["Food Assistance"])
    q = W.template_question(["schedule", "intake method"], ["Food Assistance"])
    assert q.index("How do you want to get help?") < q.index("When can you go?") and "walk in" in q and "Saturday morning" in q
    assert "1. " in q and "2. " in q and "Please answer for each" not in q
    assert 'just say "none"' in W.template_question(["eligibility", "available documents"], ["Food Assistance"])
    assert "Please answer for each: Food Assistance and Housing" in W.template_question(["location"], ["Food Assistance", "Housing"])


async def test_a_city_or_anytime_answer_is_not_asked_again(deps):
    """A bare city name and 'anytime' are answers, not unreadable replies (the same question used to come back)."""
    _, outs = await converse(deps, "I need food", "Riverton", "anytime", "no preference")
    asked = [o.qid for o in outs if isinstance(o, QuestionEvent)]
    assert len(asked) == len(set(q.rsplit(":", 1)[0] for q in asked)), asked
    assert isinstance(outs[-1], PlanEvent) and outs[-1].plan.items[0].site is not None


async def test_with_no_sampled_draws_the_single_draft_is_greedy(sites):
    """As in the research's propose(s=0): economy mode or ENGINE_S_DRAWS_*=0 must not turn the one draft into a 0.7 sample."""
    class Recording(FakeLLM):
        def __init__(self):
            super().__init__()
            self.single, self.sampled = [], []

        async def complete(self, req):
            self.single.append((req.role, req.temperature, req.top_p))
            return await super().complete(req)

        async def sample(self, req, n):
            self.sampled.append((req.role, n))
            return await super().sample(req, n)
    for cfg in (dataclasses.replace(CFG, s_draws_intake=0, s_draws_receivers=0, s_draws_retriever=0), CFG.economy()):
        llm = Recording()
        await converse(make_deps(sites, llm), "I need food in Maple County", "Wednesday, I can walk in", "no preference", cfg=cfg)
        assert llm.single and all(t == 0.0 and p == 1.0 for _, t, p in llm.single), llm.single
        assert all(n > 0 for _, n in llm.sampled)          # sample() only with draws; it adds the greedy one itself


async def test_an_earlier_answer_can_be_changed(deps):
    """Rewind to before message 2 ('Maple County'), send 'Cedar County': the later messages are gone and the search
    uses the new answer."""
    st, outs = await converse(deps, "I need food for my family", "Maple County", "Wednesday, I can walk in")
    assert st.person_count() == 3 and [s["persons"] for s in st.snapshots] == [0, 1, 2]
    version = st.version
    assert st.rewind(1)
    assert st.person_count() == 1 and st.version == version and [s["persons"] for s in st.snapshots] == [0]
    _, final = await run(st, "Cedar County", deps)
    assert [m["content"] for m in st.messages if m["role"] == "person"] == ["I need food for my family", "Cedar County"]
    assert isinstance(final, QuestionEvent)
    assert st.joint["candidates"][0]["artifact"]["needs"][0]["location"] == {"counties": ["CEDAR"]}
    assert not st.rewind(5)                                        # a point that was never kept


def test_snapshots_are_bounded():
    st = SessionState.new("s")
    for i in range(SessionState.MAX_SNAPSHOTS + 5):
        st.take_snapshot()
        st.messages.append({"role": "person", "content": f"message {i}"})
    assert len(st.snapshots) == SessionState.MAX_SNAPSHOTS and st.snapshots[-1]["persons"] == SessionState.MAX_SNAPSHOTS + 4


async def test_editing_an_earlier_answer_keeps_the_later_ones(deps):
    st, outs = await converse(deps, "I need food for my family", "Maple County", "Wednesday, I can walk in")
    asked_before = list(st.asked_qids)
    events = [e async for e in handle_turn(st, "Cedar County", deps, CFG, edit_index=2)]
    final = [e for e in events if isinstance(e, (QuestionEvent, PlanEvent))][-1]
    persons = [m["content"] for m in st.messages if m["role"] == "person"]
    assert persons == ["I need food for my family", "Cedar County", "Wednesday, I can walk in"]   # nothing dropped
    need = st.joint["candidates"][0]["artifact"]["needs"][0]
    assert need["location"] == {"counties": ["CEDAR"]} and need["schedule"] == {"day": "wed"} and need["intake_methods"] == "none"
    assert isinstance(final, PlanEvent) or final.qid not in asked_before                       # no question repeated


async def test_a_no_preference_answer_stays_answered_after_an_edit(deps):
    st, outs = await converse(deps, "I need food", "Maple County", "no preference")
    assert outs[1].qid.startswith("*:group1") and outs[2].qid.startswith("*:group2")
    events = [e async for e in handle_turn(st, "Cedar County", deps, CFG, edit_index=2)]
    final = [e for e in events if isinstance(e, (QuestionEvent, PlanEvent))][-1]
    need = st.joint["candidates"][0]["artifact"]["needs"][0]
    assert need["schedule"] == "none" and need["intake_methods"] == "none"
    assert isinstance(final, PlanEvent) or not final.qid.startswith("*:group1")


async def test_an_answer_that_could_not_be_read_gets_a_different_question(deps):
    """Not the same question again: say the answer was not understood, and ask for a ZIP code or county."""
    _, outs = await converse(deps, "I need food", "over by the big oak tree")
    first, again = outs
    assert first.unread == [] and "location" in first.fields
    assert isinstance(again, QuestionEvent) and again.unread == ["location"]
    assert again.text != first.text and "couldn't match" in again.text and "ZIP" in again.text
    assert '"over by the big oak tree"' in again.text and "last answer" in again.reason


async def test_only_the_question_just_answered_can_be_not_understood(deps):
    """Seen live: "1. id, 2 i am overweight" answered documents and situation, yet came back as "Sorry, I couldn't
    tell your schedule": schedule had been asked earlier and was still open. It is asked again, plainly."""
    st, outs = await converse(deps, "I need food", "Maple County", "walk in")
    assert any("schedule" in (o.fields or []) for o in outs if isinstance(o, QuestionEvent))     # asked, left open
    _, q = await run(st, "1. id, 2 i am overweight", deps, CFG)
    assert not isinstance(q, QuestionEvent) or "schedule" not in q.unread


async def test_a_pantry_plan_carries_a_guide_built_from_the_profile(deps):
    from foodpath.core.engine.guide import GuideInputs
    st = SessionState.new("g1")
    outs = []
    for m in ("I need food for my family", "Maple County", "Wednesday, I can walk in", "no preference"):
        events = [ev async for ev in handle_turn(st, m, deps, CFG, guide_inputs=GuideInputs(conditions=["high blood pressure"],
                                                                                              living=["no_kitchen"]))]
        outs.append(events[-1])
    item = outs[-1].plan.items[0]
    assert item.site.site_id == "demo-001" and item.guide["kind"] == "pantry"
    assert item.guide["title"] == "No-cook groceries for low-salt meals"
    assert "rice_grains" in {e["category"] for e in item.guide["skip"]}
    assert outs[-1].plan.to_dict()["items"][0]["guide"]["basis"]["living"] == ["No place to cook"]
    from foodpath.core.models import Plan
    assert Plan.from_dict(outs[-1].plan.to_dict()).items[0].guide == item.guide        # survives the session round trip


async def test_without_reference_data_there_is_no_guide(sites):
    deps = make_deps(sites)
    deps.nutrition = None
    _, outs = await converse(deps, "I need food for my family", "Maple County", "Wednesday, I can walk in", "no preference")
    assert outs[-1].plan.items[0].guide is None
