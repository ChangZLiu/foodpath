"""Meal history parsing (core/meals/parse.py) and photo ranking (core/meals/photo.py)."""
import asyncio
import io
import json

import numpy as np
import pytest

from foodpath.adapters.nutrition_files import load_qa
from foodpath.core.meals import parse as P
from foodpath.core.meals import photo as PH
from foodpath.core.models import LLMResult

KB = load_qa()
DAY = "Yesterday I had two scrambled eggs and toast for breakfast, a can of soup for lunch, and rice with chicken and a soda for dinner."


def run(text, llm=None, meal="other"):
    return asyncio.run(P.parse_text(text, KB, llm, meal))


def test_the_scan_reads_foods_meals_and_amounts():
    items, how = run(DAY)
    assert how == "scan"
    got = [(i["meal"], i["food"], i["group"]) for i in items]
    assert got == [("breakfast", "scrambled eggs", "protein"), ("breakfast", "toast", "grains"), ("lunch", "soup", "mixed_dish"),
                   ("dinner", "rice", "grains"), ("dinner", "chicken", "protein"), ("dinner", "soda", "drinks")]
    eggs, toast, soup = items[0], items[1], items[2]
    assert eggs["servings"] == 2 and eggs["grams"] == 100 and not eggs["approx"]      # two eggs, 50 g each
    assert toast["grams"] == 30 and toast["approx"]                                     # one slice: amount not said
    assert soup["unit"] == "can" and soup["grams"] == 350
    assert all(i["code"] and i["category"] and i["nutrients"]["calorie"] > 0 for i in items)


def test_meal_words_carry_across_clauses_and_dishes_stay_whole():
    items, _ = run("For breakfast I had cereal, a banana, and coffee. For lunch a big bowl of mac and cheese.")
    assert [(i["meal"], i["food"]) for i in items] == [("breakfast", "cereal"), ("breakfast", "banana"), ("breakfast", "coffee"),
                                                        ("lunch", "mac and cheese")]
    assert items[0]["matched"] == "Cereal, ready-to-eat, NFS"
    assert items[3]["servings"] == 1.5 and items[3]["unit"] == "bowl"                   # big bowl
    items, _ = run("a slice of pizza and 3 cookies", meal="dinner")
    assert [i["meal"] for i in items] == ["dinner", "dinner"]                           # no meal said: the one picked
    assert items[0]["grams"] == 110 and items[1]["servings"] == 3


class Model:
    def __init__(self, text):
        self.text = text

    async def complete(self, req):
        assert req.role == "meal_parse"
        return LLMResult(text=self.text)


def test_the_model_reads_structure_and_invented_foods_are_dropped():
    reply = {"items": [{"meal": "breakfast", "food": "scrambled eggs", "amount": 2, "unit": None},
                       {"meal": "breakfast", "food": "orange juice", "amount": 1, "unit": "glass"},       # not said: dropped
                       {"meal": "dinner", "food": "soda", "amount": None, "unit": "can", "size": "large"}]}
    items, how = run(DAY, Model("<think>x</think>" + json.dumps(reply)))
    assert how == "model"
    foods = [i["food"] for i in items]
    assert foods[:2] == ["scrambled eggs", "soda"] and "orange juice" not in foods      # the model's, the invented one dropped
    assert set(foods[2:]) == {"toast", "soup", "rice", "chicken"}                      # what it left out, from the scan
    soda = items[1]
    assert soda["unit"] is None and soda["servings"] == 1                              # "a soda": no can, no "large" said
    assert items[0]["servings"] == 2                                                   # "two scrambled eggs"
    items, _ = run("a large coke around noon", Model(json.dumps({"items": [{"meal": "snack", "food": "coke", "size": "large",
                                                                         "english": "cola"}]})))
    assert items[0]["meal"] == "lunch" and items[0]["servings"] == 1.5                  # the words win over the model's meal
    items, how = run(DAY, Model("not json"))                                            # unusable reply: the scan
    assert how == "scan" and len(items) == 6


def test_unknown_foods_are_kept_without_a_guess_and_saved_values_are_recomputed():
    item = P.item_for(P.Draft("lunch", "zzqx stew thing"), KB)
    assert item["code"] is None or item["matched"]
    kept = P.recompute({"meal": "lunch", "food": "Soup", "code": run("soup")[0][0]["code"], "servings": 2, "grams_per_serving": 350,
                        "nutrients": {"calorie": 1}}, KB)
    assert kept["grams"] == 700 and kept["nutrients"]["calorie"] > 100                  # never the app's numbers
    assert P.recompute({"meal": "x", "food": "a", "code": "nope", "servings": 999}, KB)["servings"] == 20


LABELS = [("pizza", "pizza"), ("a box of macaroni and cheese", "macaroni and cheese"), ("a can of peas", "canned peas"), ("peas", "peas"),
          ("a can of cream of mushroom soup", "cream of mushroom soup"), ("peanut butter", "peanut butter"),
          ("cheeseburger", "cheeseburger"), ("hamburger", "hamburger")]
NEGATIVES = ["a person", "a printed recipe card"]


@pytest.fixture
def small_labels(monkeypatch):
    """A small label set with independent embeddings, so each rule of photo.suggest can be checked exactly."""
    spec = {"labels": [{"label": a, "mention": b} for a, b in LABELS], "negatives": NEGATIVES}
    monkeypatch.setattr(PH, "_labels", lambda: (spec, np.eye(len(LABELS) + len(NEGATIVES), 512, dtype=np.float32)))
    monkeypatch.setattr(PH, "_families", PH._families.__wrapped__)


def _view(*parts):
    names = [a for a, _ in LABELS] + NEGATIVES
    v = np.zeros(512, np.float32)
    for name, w in (p if isinstance(p, tuple) else (p, 1.0) for p in parts):
        v[names.index(name)] = w
    return v / np.linalg.norm(v)


def test_photo_views_suggest_each_food_once_and_nothing_for_non_food(small_labels):
    pizza = _view("pizza")
    assert [f["mention"] for f in PH.suggest(np.stack([pizza, pizza]), 1)] == ["pizza"]
    assert PH.suggest(np.stack([_view("a person"), _view("a printed recipe card")]), 1) == []
    # a grocery kit: the whole photo shows the box and a little of the cans; tiles show each clearly
    whole = _view(("a box of macaroni and cheese", 1.0), ("a can of peas", 0.995), ("a can of cream of mushroom soup", 0.995))
    tiles = [_view("a box of macaroni and cheese"), _view("a can of peas"), _view("a can of cream of mushroom soup"),
             _view("a printed recipe card")]
    got = PH.suggest(np.stack([whole] + tiles), 1)
    assert {f["mention"] for f in got} == {"macaroni and cheese", "canned peas", "cream of mushroom soup"}
    assert next(f for f in got if f["mention"] == "canned peas")["label"] == "a can of peas"     # the family's clearest label
    # seen in a close-up only, nowhere in a larger view (burger sauce that looks like peanut butter): not suggested
    burger = _view("cheeseburger")
    assert [f["mention"] for f in PH.suggest(np.stack([burger, _view("peanut butter")]), 1)] == ["cheeseburger"]
    # within a view, a food far below its best does not count (the pasta box beside the mac and cheese)
    assert [f["mention"] for f in PH.suggest(np.stack([_view(("pizza", 1.0), ("peanut butter", 0.9))]), 1)] == ["pizza"]
    # lookalikes: only the stronger of cheeseburger / hamburger
    assert [f["mention"] for f in PH.suggest(np.stack([_view(("cheeseburger", 1.0), ("hamburger", 0.995))]), 1)] == ["cheeseburger"]
    with pytest.raises(PH.NotAnImage):
        PH.open_image(b"not an image")


@pytest.mark.skipif(not PH.available(), reason="the meal-photo model (models/clip-image-int8.onnx) is not installed")
def test_photo_model_runs_on_an_image():
    from PIL import Image
    buf = io.BytesIO()
    Image.fromarray((np.random.default_rng(0).random((300, 400, 3)) * 255).astype("uint8")).save(buf, "JPEG")
    assert isinstance(PH.identify(buf.getvalue()), list)
    items = P.from_photo([{"label": "pizza", "mention": "pizza", "score": 0.9}], KB, "dinner")
    assert items[0]["meal"] == "dinner" and items[0]["approx"] and items[0]["photo_label"] == "pizza"


def test_foods_are_shown_spelled_right_and_typos_pass_the_check():
    text = "Fried fries, pork, stir of vegetable and onion soupt"
    reply = {"items": [{"food": "onion soupt", "name": "onion soup"}, {"food": "pork"},
                       {"food": "orange juice", "name": "orange juice"}]}                     # not said: still dropped
    items, how = run(text, Model(json.dumps(reply)))
    assert how == "model"
    assert [i["food"] for i in items][:2] == ["onion soup", "pork"]
    assert "orange juice" not in [i["food"] for i in items]
    assert "soup" in items[0]["matched"].lower()
    assert P.said("onion soup", text) and P.said("onion soupt", text) and not P.said("chicken", text)
