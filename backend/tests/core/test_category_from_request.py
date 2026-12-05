"""The kind of help is read from what the person asked for, not from how they describe their situation or their way of
travel (found in the evaluation: "Where can I get a hot meal?" then "none, without stable housing" sent a hungry person
to transitional housing; "I need food. I take the bus." added a Transportation need)."""
from foodpath.core.engine.grounding import ground_category, request_messages
from foodpath.core.models import SessionState


def state(*turns) -> SessionState:
    """turns: person messages, or (question fields, person message) for a reply to a question."""
    st = SessionState.new("t", None)
    for t in turns:
        if isinstance(t, tuple):
            st.messages.append({"role": "agent", "content": "?", "fields": list(t[0])})
            t = t[1]
        st.messages.append({"role": "person", "content": t})
    return st


def need(cat, nid="need-1"):
    return {"need_id": nid, "service_categories": [cat]}


def test_a_situation_answer_does_not_change_the_kind_of_help():
    st = state("Where can I get a hot meal on Wednesday, December 9? I'm on foot.",
               (["available_documents", "eligibility"], "none, without stable housing"))
    assert request_messages(st) == ["Where can I get a hot meal on Wednesday, December 9? I'm on foot."]
    needs = [need("Housing and Shelter")]
    assert ground_category(st, needs)
    assert needs[0]["service_categories"] == ["Food Assistance"]


def test_an_answer_to_the_help_question_still_counts():
    st = state("I need help", (["service_categories"], "a place to stay tonight"))
    needs = [need("Housing and Shelter")]
    assert not ground_category(st, needs)
    assert needs[0]["service_categories"] == ["Housing and Shelter"]


def test_saying_how_one_travels_is_not_a_transportation_need():
    st = state("I'm a veteran and I need food on Thursday, December 10. I take the bus.")
    needs = [need("Food Assistance"), need("Transportation", "need-2")]
    assert ground_category(st, needs)
    assert [n["service_categories"] for n in needs] == [["Food Assistance"]]


def test_asking_for_a_ride_is_still_a_transportation_need():
    st = state("I need groceries and I need a ride to the pantry.")
    needs = [need("Food Assistance"), need("Transportation", "need-2")]
    assert not ground_category(st, needs)
    assert len(needs) == 2


def test_two_needs_both_asked_for_stay():
    st = state("I need food and a place to stay tonight.")
    needs = [need("Food Assistance"), need("Housing and Shelter", "need-2")]
    assert not ground_category(st, needs)
    assert len(needs) == 2


def test_an_unsupported_extra_category_in_one_need_is_dropped():
    st = state("I'm a veteran and I need food on Thursday, December 10. I take the bus.")
    needs = [{"need_id": "need-1", "service_categories": ["Food Assistance", "Transportation"]}]
    assert ground_category(st, needs)
    assert needs[0]["service_categories"] == ["Food Assistance"]
