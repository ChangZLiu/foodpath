"""Documents and groups said in other words ("my state ID", "I was in the Army", "I'm 71") are kept when the reading
quotes the person's words: the word list alone dropped them (found in the evaluation's typed cases, where the five
readings agreed on photo_id and the check removed it). An invented value has no words of the person's to quote."""
from foodpath.core.engine.grounding import said_value
from foodpath.core.engine.intake import canon_intake
from foodpath.core.engine.packets import merge_evidence

TEXT = ("i need groceries on tuesday, december 8. i have my state id, and a light bill with my address on it. "
        "i was in the army for six years. i've been sleeping in my car. i'm 71.")


def test_a_value_said_in_other_words_is_kept_with_its_quote():
    assert said_value("photo_id", TEXT, TEXT, "my state ID")
    assert said_value("proof_of_address", TEXT, TEXT, "a light bill with my address on it")
    assert said_value("veteran", TEXT, TEXT, "I was in the Army")
    assert said_value("homeless", TEXT, TEXT, "sleeping in my car")
    assert said_value("senior", TEXT, TEXT, "I'm 71")
    assert not said_value("photo_id", TEXT, TEXT, None)               # no quote, no listed word: dropped as before


def test_a_quote_must_be_the_persons_words_and_more_than_the_request():
    assert not said_value("senior", TEXT, TEXT, "I'm 72")             # not what they wrote
    assert not said_value("low_income", TEXT, TEXT, "I need groceries")
    assert not said_value("low_income", TEXT, TEXT, "groceries on Tuesday, December 8")
    assert not said_value("family", TEXT, TEXT, "I need groceries")
    assert not said_value("family", "i need food for my family", "", "my family")   # family still needs children


def test_quotes_travel_with_the_reading_outside_its_key():
    need = {"need_id": "need-1", "service_categories": ["Food Assistance"], "location": "unknown", "schedule": "unknown",
            "intake_methods": "unknown", "available_documents": ["photo_id"], "eligibility": ["veteran"]}
    k1, a1 = canon_intake({"needs": [need], "sources": [1], "evidence": {"photo_id": "my state ID", "bogus": "x"}})
    k2, a2 = canon_intake({"needs": [need], "sources": [1], "evidence": {"veteran": ["I was in the Army"]}})
    assert k1 == k2 and a1["evidence"] == {"photo_id": "my state ID"}
    merge_evidence(a1, a2)
    assert a1["evidence"] == {"photo_id": "my state ID", "veteran": "I was in the Army"}
