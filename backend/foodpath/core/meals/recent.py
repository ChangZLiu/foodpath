"""What the person already ate, from their meal history (kept only with the meals consent), for the food advice.

The last two days (yesterday and today, Indiana time) go to the model that words the nutrition answers and the plan's
pick list (nutrition_qa/phrase), as "Consider that the person already ate the following items:" and one line per
food with its time. The advice itself (each food's verdict) is still decided by the rules; the history only lets the
wording take what they ate into account, and the post-check lets those foods be named.

Each food keeps the nutrient amounts worked out when it was logged (meals/parse: the matched USDA food per 100 g times the
estimated grams), so the rules can add up, say, the sodium eaten since yesterday (nutrition_qa/phrase.history_notes)."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from foodpath.core import travel as T

DAYS = 2                 # today and yesterday
MAX_FOODS = 20           # newest first


@dataclass(frozen=True)
class Eaten:
    food: str            # in the person's words ("Pizza")
    when: str            # "Wed, Nov 18, lunch, logged 12:40 PM"
    nutrients: dict = field(default_factory=dict, compare=False)     # {"sodium": 1280.0, ...} for what was eaten
    grams: float = 0.0

    def line(self) -> str:
        return f"- {self.food} ({self.when})"


def since(now: dt.datetime | None = None) -> str:
    """The first day (YYYY-MM-DD) the history is read from."""
    today = (now or dt.datetime.now(T.TZ)).astimezone(T.TZ).date()
    return (today - dt.timedelta(days=DAYS - 1)).isoformat()


def _day(date: str) -> str:
    d = dt.date.fromisoformat(date)
    return f"{d:%a}, {d:%b} {d.day}"


def _logged(created_at: str) -> str:
    try:
        t = dt.datetime.fromisoformat(created_at.replace("Z", "+00:00")).astimezone(T.TZ)
    except ValueError:
        return ""
    return f"logged {t:%b} {t.day} {t.hour % 12 or 12}:{t:%M} {'AM' if t.hour < 12 else 'PM'}"


def _amount(item: dict) -> str:
    s = item.get("servings")
    if item.get("approx") or not isinstance(s, (int, float)) or s <= 0:
        return ""
    return f"{s:g} serving" + ("" if s == 1 else "s")


def eaten(entries, now: dt.datetime | None = None) -> list[Eaten]:
    """The foods in `entries` (MealEntry, any order) eaten since `since(now)`, newest first."""
    first = since(now)
    out = []
    for e in sorted(entries, key=lambda e: (e.date, e.created_at), reverse=True):
        if e.date < first:
            continue
        for it in e.items:
            food = " ".join(str(it.get("food") or "").split())[:80]
            if not food:
                continue
            parts = [_day(e.date), str(it.get("meal") or "other"), _amount(it), _logged(e.created_at)]
            n = it.get("nutrients") if isinstance(it.get("nutrients"), dict) else {}
            n = {k: float(v) for k, v in n.items() if isinstance(v, (int, float)) and v >= 0}
            grams = it.get("grams") if isinstance(it.get("grams"), (int, float)) else 0.0
            out.append(Eaten(food, ", ".join(p for p in parts if p), n, float(grams)))
    return out[:MAX_FOODS]


def prompt_block(items: list[Eaten], now: dt.datetime | None = None) -> str:
    """The part of the phrasing prompt that lists them, after the current time so "yesterday" can be read ("" when
    there is nothing)."""
    if not items:
        return ""
    t = (now or dt.datetime.now(T.TZ)).astimezone(T.TZ)
    clock = f"{t:%a}, {t:%b} {t.day}, {t.hour % 12 or 12}:{t:%M} {'AM' if t.hour < 12 else 'PM'}"
    return (f"Now: {clock} (Indiana time).\nConsider that the person already ate the following items:\n"
            + "\n".join(i.line() for i in items))
