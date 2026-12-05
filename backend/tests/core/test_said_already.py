"""Facts the person already gave in their own words are not asked again (found in the evaluation, condition B)."""
from foodpath.core import travel as T
from foodpath.core.engine.intake import norm_field


def test_a_value_wrapped_under_its_own_name_is_read():
    assert norm_field("available_documents", {"available_documents": ["photo_id"]}) == ["photo_id"]
    assert norm_field("eligibility", {"eligibility": ["senior"]}) == ["senior"]
    assert norm_field("intake_methods", {"value": ["walk_in"]}) == ["walk_in"]
    assert norm_field("available_documents", {"other": ["photo_id"]}) == "unknown"


def test_travel_said_in_words_answers_the_travel_question():
    full = ("I'm in ZIP code 46201, Indiana. I need groceries on Tuesday, December 8, 2026, between 9:00 AM and 1:00 PM. "
            "I can walk or take the bus, up to 40 minutes each way. I have a photo ID, nothing else.")
    assert set(T.said_modes([full])) == {"walk", "transit"}
    assert T.said_modes(["I need food on Tuesday, December 8"]) is None
    assert T.said_modes(["I'm 72 and I don't drive. I need groceries."]) is None
    assert T.said_modes(["I need a ride to a pantry"]) is None
    assert T.said_modes(["any time that day works"]) is None
    assert T.said_modes(["I can walk in"]) is None
    assert T.said_modes(["I need food", "I'll drive there"]) == ("drive",)


def test_a_list_written_as_flags_is_read():
    assert norm_field("available_documents", {"photo_id": True}) == ["photo_id"]
    assert norm_field("eligibility", {"senior": True, "veteran": False}) == ["senior"]
    assert norm_field("available_documents", {"photo_id": False}) == "unknown"


def test_documents_and_groups_said_in_the_opening_count_but_family_needs_children():
    from foodpath.core.engine.grounding import said_value
    opening = "i need groceries on tuesday. i have a photo id, nothing else. i'm a senior (over 60)."
    assert said_value("photo_id", opening, "") and said_value("senior", opening, "")
    assert not said_value("low_income", opening, "")                   # never invented: not in their words
    assert not said_value("family", "i need food for my family", "")
    assert said_value("family", "i need food for my family, i have two kids", "")
    assert said_value("family", "i need food for my family yes, family with young children", "yes, family with young children")


def test_none_said_in_words_is_kept():
    from foodpath.core.engine.grounding import said_none, said_value
    assert said_none("available_documents", "i don't have any id or documents.")
    assert said_none("available_documents", "i have no id")
    assert not said_none("available_documents", "i have a photo id")
    assert said_none("eligibility", "i'm not a senior, not pregnant and have no young children.")
    assert not said_none("eligibility", "i'm a senior")
    assert said_value("homeless", "i don't have stable housing", "")


def test_no_documents_means_only_places_that_ask_for_none():
    from foodpath.adapters.sites_memory import MemorySites
    from foodpath.core.models import SearchProgram, Site
    food = ("Food Assistance",)
    s = MemorySites([Site("id", "Needs ID", food, document_requirements=("photo_id", "proof_of_income")),
                     Site("free", "Asks nothing", food)], "t")
    ids = lambda p: sorted(x.site_id for x in s.search(p))   # noqa: E731
    assert ids(SearchProgram(food)) == ["free", "id"]                       # nothing said: no document filter
    assert ids(SearchProgram(food, no_documents=True)) == ["free"]
    assert ids(SearchProgram(food, available_documents=("photo_id", "proof_of_income"))) == ["free", "id"]
    assert SearchProgram.from_args(SearchProgram(food, no_documents=True).to_args()).no_documents
    assert "no_documents" not in SearchProgram(food).to_args()
    from foodpath.core.engine import repair as RP
    args = SearchProgram(food, no_documents=True).to_args()
    assert RP._applicable(args, "documents") and "no_documents" not in RP._apply_rung(args, "documents")


def test_no_documents_is_marked_only_when_said_or_tapped():
    from foodpath.core.models import SessionState
    from foodpath.core.turn import mark_no_documents
    def marked(*msgs, picks=None, docs=()):
        st = SessionState.new("s")
        for m in msgs:
            st.messages.append({"role": "person", "content": m, **({"picks": picks} if picks and m == msgs[-1] else {})})
        progs = [{"need_id": "need-1", "arguments": {"available_documents": list(docs)}}]
        return bool(mark_no_documents(st, progs)[0]["arguments"].get("no_documents"))
    assert marked("I need food. I don't have any ID or documents.")
    assert marked("I need food", "No documents", picks={"available_documents": "none"})
    assert not marked("I need food", "no preference")
    assert not marked("I don't have any ID", "actually I found my photo ID", docs=("photo_id",))


def test_a_licence_or_a_car_slept_in_is_not_a_way_to_travel():
    # found in the evaluation's typed cases: "I have my driver's license" skipped the travel question in 14 of 30
    assert T.read_modes("I have my driver's license, but no bills or anything else.") is None
    assert T.read_modes("I've been sleeping in my car the last few weeks.") is None
    assert T.read_modes("my car's in the shop, so I can only walk") == ("walk",)
    assert T.read_modes("my car broke down, my son can give me a ride") == ("drive",)
    assert T.read_modes("I drive, here's my driver's license") == ("drive",)
    assert T.said_modes(["I need groceries on Monday", "I've got my driver's license and I'm a veteran"]) is None
