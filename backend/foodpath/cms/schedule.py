"""Which dates a pantry may publish a list for: the days it is open, from its FoodPath site's hours (the 211 data:
weekly windows, "1st and 3rd Thursday" monthly windows, one-off dates). A list is what the pantry has on a day it
gives out food, so staff pick one of those days.

The window: the past week (corrections) up to two weeks ahead (a pantry open twice a month can prepare its next date).
A pantry with no hours on file (not linked to a site, or the site lists none) may use any day from a week back to two
days ahead, as before; the editor says the hours are unknown."""
from __future__ import annotations

import datetime as dt

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
BACK, AHEAD, AHEAD_UNKNOWN = 7, 14, 2


def _week_of_month(d: dt.date) -> tuple[int, bool]:
    return (d.day - 1) // 7 + 1, (d + dt.timedelta(days=7)).month != d.month


def has_hours(site) -> bool:
    return bool(site and (site.windows or site.monthly or site.dates))


def open_on(site, d: dt.date) -> bool:
    day = DAYS[d.weekday()]
    if any(w[0] == day for w in site.windows):
        return True
    nth, last = _week_of_month(d)
    if any(w[0] == day and (not w[4] or d.month in w[4]) and (nth in w[3] or (last and -1 in w[3])) for w in site.monthly):
        return True
    return any(x[0] == d.isoformat() for x in site.dates)


def allowed_dates(site, today: dt.date) -> tuple[list[str], bool]:
    """(the dates a list may be published for, oldest first; whether they come from the pantry's hours)."""
    if not has_hours(site):
        return [(today + dt.timedelta(days=n)).isoformat() for n in range(-BACK, AHEAD_UNKNOWN + 1)], False
    days = (today + dt.timedelta(days=n) for n in range(-BACK, AHEAD + 1))
    return [d.isoformat() for d in days if open_on(site, d)], True


def hours_text(site) -> list[str]:
    """"Tue 2:00–5:00 pm", "Thu 9:00–11:00 am (1st, 3rd of the month)": what the editor shows next to the dates."""
    def t(m: int) -> str:
        h, mm = divmod(m % 1440, 60)
        return f"{(h % 12) or 12}:{mm:02d} {'am' if h < 12 else 'pm'}"
    if not site:
        return []
    nth = {1: "1st", 2: "2nd", 3: "3rd", 4: "4th", 5: "5th", -1: "last"}
    out = [f"{w[0].title()} {t(w[1])}–{t(w[2])}" for w in sorted(site.windows, key=lambda w: (DAYS.index(w[0]), w[1]))]
    out += [f"{w[0].title()} {t(w[1])}–{t(w[2])} ({', '.join(nth.get(n, str(n)) for n in w[3])} of the month)" for w in site.monthly]
    return out
