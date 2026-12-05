"""Grounding rules and the controller's value of information (pure functions, no model)."""
import dataclasses

from foodpath.core.engine import controller as C
from foodpath.core.engine import grounding as G
from foodpath.core.engine import intake as I
from foodpath.core.engine.packets import Candidate, Packet
from foodpath.core.engine.vocab import FIELDS, NONE, UNKNOWN
from foodpath.core.models import SessionState, Vocabulary

VOCAB = Vocabulary(categories=("Food Assistance",), counties=frozenset({"MAPLE", "RIVER"}), cities=frozenset({"BROOKFIELD", "RIVERTON"}))

SB_VOCAB = dataclasses.replace(VOCAB, cities=VOCAB.cities | {"SOUTH BEND"})


def need(**kw):
    n = {"need_id": "need-1", "service_categories": ["Food Assistance"], **{f: UNKNOWN for f in FIELDS}}
    n.update(kw)
    return n


def packet_of(*needs_and_weights, greedy=0):
    cands = []
    for i, (n, w) in enumerate(needs_and_weights):
        key, art = I.canon_intake({"needs": [n]})
        cands.append(Candidate(key=key, artifact=art, text=I.render_intake(art), count=1, weight=w, greedy=(i == greedy)))
    return Packet("intake#1", 1, "intake", cands, 0.0, 0, 0, 4)


def state_with(*person, asked=()):
    st = SessionState.new("s")
    for i, p in enumerate(person):
        if i:
            st.messages.append({"role": "agent", "content": "question"})
        st.messages.append({"role": "person", "content": p})
    for nid, f in asked:
        st.mark_asked(nid, f)
    return st


def test_invented_eligibility_is_dropped():
    """Design section 12 issue 1: a value the person never said (low_income) must not survive grounding."""
    st = state_with("I need food for my kids", "I live in Maple County")
    pk = packet_of((need(eligibility=["low_income"], location={"counties": ["MAPLE"]}), 1.0))
    G.check_intake_packet(st, pk, VOCAB)
    assert pk.greedy.artifact["needs"][0]["eligibility"] == UNKNOWN


def test_eligibility_from_a_reply_is_kept():
    st = state_with("I need food", "I'm a veteran", asked=[("need-1", "eligibility")])
    pk = packet_of((need(eligibility=["veteran"]), 1.0))
    G.check_intake_packet(st, pk, VOCAB)
    assert pk.greedy.artifact["needs"][0]["eligibility"] == ["veteran"]


def test_none_for_unasked_field_becomes_unknown_and_twice_asked_becomes_none():
    st = state_with("I need food")
    pk = packet_of((need(schedule=NONE), 1.0))
    G.check_intake_packet(st, pk, VOCAB)
    assert pk.greedy.artifact["needs"][0]["schedule"] == UNKNOWN
    st.mark_asked("need-1", "schedule")
    st.mark_asked("need-1", "schedule")
    pk = packet_of((need(), 1.0))
    G.check_intake_packet(st, pk, VOCAB)
    assert pk.greedy.artifact["needs"][0]["schedule"] == NONE


def test_a_plain_no_answers_the_question_just_asked():
    """'No, nothing special' to the eligibility question is 'none', not 'unknown' (the question used to come back).
    Values the model did read, and fields the question did not ask about, are left alone."""
    st = state_with("I need food in Riverton", "No, nothing special", asked=[("need-1", "eligibility")])
    pk = packet_of((need(eligibility=UNKNOWN, intake_methods=UNKNOWN, location={"cities": ["RIVERTON"]}), 0.75),
                   (need(eligibility=NONE, intake_methods=UNKNOWN, location={"cities": ["RIVERTON"]}), 0.25))
    G.check_intake_packet(st, pk, VOCAB, answered=["eligibility"])
    assert len(pk.candidates) == 1                                         # both readings now agree and coalesce
    n = pk.greedy.artifact["needs"][0]
    assert n["eligibility"] == NONE and n["intake_methods"] == UNKNOWN


def test_a_reply_with_content_is_not_a_plain_no():
    st = state_with("I need food", "No, I need it on Saturday", asked=[("need-1", "eligibility")])
    pk = packet_of((need(eligibility=UNKNOWN), 1.0))
    G.check_intake_packet(st, pk, VOCAB, answered=["eligibility"])
    assert pk.greedy.artifact["needs"][0]["eligibility"] == UNKNOWN


def test_a_no_preference_phrase_inside_a_longer_reply_answers_the_question():
    """Seen live: 'no preferred location. I have a bycicle.' left location unknown and the location question came back."""
    st = state_with("I need food", "no preferred location. I have a bycicle.", asked=[("need-1", "location")])
    pk = packet_of((need(), 1.0))
    G.check_intake_packet(st, pk, VOCAB, answered=["location"])
    assert pk.greedy.artifact["needs"][0]["location"] == NONE
    for s in ("no preferred location. I have a bycicle.", "Anywhere is fine", "I don't have a preference", "doesn't matter to me",
              "any day works, I can walk in"):
        assert G.states_no_preference(s), s
    for s in ("I prefer Riverton", "I need it on Saturday", "I can walk in"):
        assert not G.states_no_preference(s), s


def test_a_value_is_kept_next_to_no_preference_for_another_field():
    st = state_with("I need food", "no preference on the day, but I need to walk in",
                    asked=[("need-1", "schedule"), ("need-1", "intake_methods")])
    pk = packet_of((need(intake_methods=["walk_in"]), 1.0))
    G.check_intake_packet(st, pk, VOCAB, answered=["schedule", "intake_methods"])
    n = pk.greedy.artifact["needs"][0]
    assert n["schedule"] == NONE and n["intake_methods"] == ["walk_in"]


def test_an_empty_second_need_is_dropped():
    """Seen live: a street address made the model add an empty need-2, and the location question was asked again."""
    st = state_with("I need food today", "Holy Cross Dr, Notre Dame, IN 46556", asked=[("need-1", "location")])
    key, art = I.canon_intake({"needs": [need(location={"zipcodes": ["46556"]}), {"service_categories": []}]})
    pk = Packet("intake#1", 1, "intake", [Candidate(key=key, artifact=art, text=I.render_intake(art), count=1, weight=1.0, greedy=True)], 0.0, 0, 0, 4)
    assert len(pk.greedy.artifact["needs"]) == 2 and pk.greedy.artifact["needs"][1]["service_categories"] == UNKNOWN
    G.check_intake_packet(st, pk, VOCAB, answered=["location"])
    needs = pk.greedy.artifact["needs"]
    assert len(needs) == 1 and needs[0]["location"] == {"zipcodes": ["46556"]}


def test_a_lone_need_without_a_category_is_kept_for_the_category_question():
    st = state_with("I need help")
    pk = packet_of(({"need_id": "need-1", "service_categories": UNKNOWN, **{f: UNKNOWN for f in FIELDS}}, 1.0))
    G.check_intake_packet(st, pk, VOCAB)
    assert len(pk.greedy.artifact["needs"]) == 1


def test_saved_tags_join_every_reading():
    pk = packet_of((need(), 0.6), (need(eligibility=["veteran"]), 0.4))
    G.apply_profile_eligibility(pk, ("senior",))
    assert sorted(c.artifact["needs"][0]["eligibility"] for c in pk.candidates) == [["senior"], ["senior", "veteran"]]
    G.apply_profile_eligibility(pk, ())                                  # no tags: unchanged
    assert len(pk.candidates) == 2


def test_negative_reply_detection():
    for s in ("No, nothing special", "no", "Nope.", "No preference", "None of those apply", "not really", "Anything works",
              "doesn't matter", "I don't have any", "anytime is fine"):
        assert G.is_negative_reply(s), s
    for s in ("No, I need it on Saturday", "I can walk in", "no car, I take the bus", "No ID but I have a lease", "Riverton",
              "not on weekends", "I have nothing but a photo id", "I do not have a car"):
        assert not G.is_negative_reply(s), s


def test_location_literal_must_be_in_the_persons_words():
    st = state_with("I need food in Riverton", asked=[("need-1", "location")])
    pk = packet_of((need(location={"counties": ["MAPLE"]}), 1.0))     # county inferred by the model
    G.check_intake_packet(st, pk, VOCAB)
    assert pk.greedy.artifact["needs"][0]["location"] in ({"cities": ["RIVERTON"]}, UNKNOWN)


def test_drafts_that_missed_the_latest_answer_are_completed():
    """Live bug: the greedy draft ignored 'I can walk in, and I have a photo ID' and the same question came back."""
    st = state_with("I need food in Riverton", "I can walk in, and I have a photo ID", asked=[("need-1", "intake_methods")])
    loc = {"cities": ["RIVERTON"]}
    pk = packet_of((need(location=loc), 0.6), (need(location=loc, intake_methods=["walk_in"], available_documents=["photo_id"]), 0.4))
    G.check_intake_packet(st, pk, VOCAB)
    assert len(pk.candidates) == 1                                                  # the incomplete reading coalesced
    n = pk.greedy.artifact["needs"][0]
    assert n["intake_methods"] == ["walk_in"] and n["available_documents"] == ["photo_id"]


def test_a_none_misread_from_another_answer_is_completed():
    """Seen live: after 'south bend', one draft read '1 i have id. 2 none' as 'no location limit'."""
    st = state_with("I need food today", "south bend", "walk in, anytime", "1 i have id. 2 none", asked=[("need-1", "location")])
    st.messages[1]["fields"] = ["location"]
    st.messages[3]["fields"] = ["intake_methods", "schedule"]
    st.messages[5]["fields"] = ["available_documents", "eligibility"]
    loc = {"cities": ["SOUTH BEND"]}
    pk = packet_of((need(location=loc, eligibility=NONE), 0.8), (need(location=NONE, eligibility=NONE), 0.2))
    G.check_intake_packet(st, pk, SB_VOCAB)
    assert len(pk.candidates) == 1 and pk.greedy.artifact["needs"][0]["location"] == loc


def test_a_none_the_person_did_say_is_kept():
    st = state_with("I need food", "anywhere is fine", "Riverton after all", asked=[("need-1", "location")])
    st.messages[1]["fields"] = ["location"]
    pk = packet_of((need(location={"cities": ["RIVERTON"]}), 0.6), (need(location=NONE), 0.4))
    G.check_intake_packet(st, pk, VOCAB)
    assert len(pk.candidates) == 2            # a real change of mind: left for the controller to settle


def test_an_unsaid_intake_method_is_not_spread_to_other_drafts():
    st = state_with("I need food in Riverton", "Saturday works", asked=[("need-1", "intake_methods")])
    pk = packet_of((need(), 0.6), (need(intake_methods=["online"]), 0.4))
    G.check_intake_packet(st, pk, VOCAB)
    assert pk.greedy.artifact["needs"][0]["intake_methods"] == UNKNOWN and len(pk.candidates) == 2


def test_a_city_is_not_turned_into_a_county():
    st = state_with("I need food in Riverton")
    pk = packet_of((need(location={"cities": ["RIVERTON"]}), 0.75), (need(location={"counties": ["RIVERTON"]}), 0.25))
    G.check_intake_packet(st, pk, VOCAB)
    assert [c.artifact["needs"][0]["location"] for c in pk.candidates] == [{"cities": ["RIVERTON"]}]   # coalesced into one


def test_a_county_the_person_named_is_kept_even_outside_the_data():
    st = state_with("I need food in Marion County")
    pk = packet_of((need(location={"counties": ["MARION"]}), 1.0))
    G.check_intake_packet(st, pk, VOCAB)
    assert pk.greedy.artifact["needs"][0]["location"] == {"counties": ["MARION"]}     # honest "nothing found" later


def test_unsupported_time_is_dropped():
    st = state_with("I need food on Monday")
    pk = packet_of((need(schedule={"day": "mon", "time": "14:00"}), 1.0))
    G.check_intake_packet(st, pk, VOCAB)
    assert pk.greedy.artifact["needs"][0]["schedule"] == {"day": "mon"}


def test_equal_candidates_are_coalesced_after_grounding():
    st = state_with("I need food")
    pk = packet_of((need(eligibility=["senior"]), 0.6), (need(eligibility=["low_income"]), 0.4))
    G.check_intake_packet(st, pk, VOCAB)
    assert len(pk.candidates) == 1 and abs(pk.candidates[0].weight - 1.0) < 1e-9


def _ctx(pk, menu, sig, fv, turns_left=8, items_left=2):
    return C.DecisionContext(packet=pk, menu=menu, items_left=items_left, turns_left=turns_left, signature=sig, field_value=fv,
                             prior={}, p_fallback=0.5)


def test_disagreement_that_changes_the_outcome_is_asked():
    pk = packet_of((need(schedule={"day": "mon"}), 0.6), (need(schedule={"day": "sat"}), 0.4))
    a, b = pk.candidates
    q = C.Question("need-1:schedule", {"need_id": "need-1", "field": "schedule"}, a.key, b.key, "which day")
    fv = {(a.key, q.qid): '{"day":"mon"}', (b.key, q.qid): '{"day":"sat"}'}
    d = C.decide(_ctx(pk, [q], {a.key: ("x",), b.key: ("y",)}, fv), depth=2, c_item=0.04, c_fallback=0.06, t_fb=5)
    assert d.kind == "ask" and abs(d.scores["voi"][0] - (0.4 - 0.04)) < 1e-9


def test_disagreement_with_the_same_outcome_is_not_asked():
    pk = packet_of((need(schedule={"day": "mon"}), 0.6), (need(schedule={"day": "sat"}), 0.4))
    a, b = pk.candidates
    q = C.Question("need-1:schedule", {"need_id": "need-1", "field": "schedule"}, a.key, b.key, "which day")
    fv = {(a.key, q.qid): '{"day":"mon"}', (b.key, q.qid): '{"day":"sat"}'}
    d = C.decide(_ctx(pk, [q], {a.key: ("same",), b.key: ("same",)}, fv), depth=2, c_item=0.04, c_fallback=0.06, t_fb=5)
    assert d.kind == "commit"


def test_an_answered_field_is_not_asked_again_because_one_draft_forgot_it():
    """Live bug: 'I can walk in' was answered, one sampled draft read intake as unknown, and the person was asked again.
    A disagreement between two real values on an answered field is still asked."""
    from foodpath.core.config import EngineConfig
    from foodpath.core.engine import planner as P
    st = state_with("I need food in Riverton", "I can walk in", asked=[("need-1", "intake_methods")])
    st.asked_qids.append("*:group1:0")
    loc = {"cities": ["RIVERTON"]}
    forgot = packet_of((need(location=loc, intake_methods=["walk_in"]), 0.75), (need(location=loc), 0.25))
    assert "need-1:intake_methods" not in [q.qid for q in P.menu_for(st, forgot, EngineConfig())]
    volunteered = packet_of((need(location=loc, available_documents=["photo_id"]), 0.75), (need(location=loc), 0.25))
    assert "need-1:available_documents" not in [q.qid for q in P.menu_for(st, volunteered, EngineConfig())]   # never asked
    differs = packet_of((need(location=loc, intake_methods=["walk_in"]), 0.75), (need(location=loc, intake_methods=["call"]), 0.25))
    assert "need-1:intake_methods" in [q.qid for q in P.menu_for(st, differs, EngineConfig())]


def test_group_question_costs_more_when_few_turns_remain():
    pk = packet_of((need(), 1.0))
    q = C.Question("*:group0:0", {"need_id": "*", "field": "group0", "group": 0, "pairs": [["need-1", "location"]]},
                   pk.greedy.key, "__residual__", "where", items=0, tier=1)
    ctx = _ctx(pk, [q], {}, {}, turns_left=8)
    ctx.prior = {q.qid: 0.5}
    assert C.voi_lookahead(ctx, 1, 0.04, 0.06, t_fb=5)[0] == 0.5 - 0.06
    ctx.turns_left = 4
    assert C.voi_lookahead(ctx, 1, 0.04, 0.06, t_fb=5)[0] == 0.5 - 0.5 - 0.06


def test_a_town_read_with_the_state_is_the_index_town():
    """Seen live: the model read "south bend indiana" as the town "South Bend, Indiana", which no site has, and the
    location question came back."""
    st = state_with("I need food today", "south bend indiana", asked=[("need-1", "location")])
    for read in ({"cities": ["South Bend, Indiana"]}, {"cities": ["SOUTH BEND IN"]}, NONE, UNKNOWN):
        pk = packet_of((need(location=read), 1.0))
        G.check_intake_packet(st, pk, SB_VOCAB, answered=["location"])
        assert pk.greedy.artifact["needs"][0]["location"] == {"cities": ["SOUTH BEND"]}, read


def test_a_town_the_index_does_not_have_is_not_kept():
    st = state_with("I need food today", "gotham", asked=[("need-1", "location")])
    pk = packet_of((need(location={"cities": ["GOTHAM"]}), 1.0))
    G.check_intake_packet(st, pk, SB_VOCAB, answered=["location"])
    assert pk.greedy.artifact["needs"][0]["location"] == UNKNOWN


def test_a_value_read_earlier_is_not_lost_when_a_later_reading_forgets_it():
    """Seen live: "Saturday" read on turn 1, then every draft said schedule unknown after "no preference" to the
    documents question, and "When can you go?" came back."""
    before = packet_of((need(schedule={"day": "sat"}, intake_methods=["walk_in"]), 1.0))
    pk = packet_of((need(intake_methods=["walk_in"], available_documents=NONE, eligibility=NONE), 1.0))
    G.keep_earlier_values(pk, before.to_dict(), answered=["available_documents", "eligibility"])
    assert pk.greedy.artifact["needs"][0]["schedule"] == {"day": "sat"}
    changed = packet_of((need(schedule=NONE), 1.0))           # "any day works": a real change is kept
    G.keep_earlier_values(changed, before.to_dict(), answered=["schedule"])
    assert changed.greedy.artifact["needs"][0]["schedule"] == NONE
    asked = packet_of((need(), 1.0))                          # the question asked about it: its answer decides
    G.keep_earlier_values(asked, before.to_dict(), answered=["schedule"])
    assert asked.greedy.artifact["needs"][0]["schedule"] == UNKNOWN


def test_the_model_reads_days_against_the_current_date():
    import datetime as dt
    from foodpath.core import travel as T
    from foodpath.core.turn import date_note
    note = date_note(dt.datetime(2026, 11, 18, 6, 53, tzinfo=dt.timezone.utc))     # 1:53 am in South Bend
    assert note.startswith("Current date and time: Wednesday, November 18, 2026, 1:53 AM (Indiana time).")
    assert dt.datetime(2026, 11, 18, 6, 53, tzinfo=dt.timezone.utc).astimezone(T.TZ).hour == 1


def test_any_day_said_unprompted_replaces_an_earlier_day():
    before = packet_of((need(schedule={"day": "sat"}), 1.0))
    pk = packet_of((need(), 1.0))
    G.keep_earlier_values(pk, before.to_dict(), answered=["intake_methods"], latest="walk in, any day works")
    assert pk.greedy.artifact["needs"][0]["schedule"] == UNKNOWN


def test_any_day_said_in_the_search_answers_the_schedule():
    """"I need food today" then "walk in, any day": the schedule is answered (no limit), not asked again later."""
    pk = packet_of((need(), 1.0))
    G.apply_any_day(pk, "i need food today walk in, any day a photo id, none")
    assert pk.greedy.artifact["needs"][0]["schedule"] == NONE
    named = packet_of((need(schedule={"day": "mon"}), 1.0))      # a day the model read stays
    G.apply_any_day(named, "any day works. actually monday")
    assert named.greedy.artifact["needs"][0]["schedule"] == {"day": "mon"}
