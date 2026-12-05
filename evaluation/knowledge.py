"""The knowledge given to a chat model in the "model + our data" condition (`--knowledge`): every food place in the
person's search area, from the same site snapshot the checks use, as raw fields.

The search area is FoodPath's: the counties within 30 miles of the starting point (core/geo.Origin.counties). Nothing
is filtered or decided for the model: places closed that day, too far, for another group or asking for papers the
person lacks are all listed, with their raw schedule (weekly windows, "nth weekday of the month" rules, one-off dates,
the provider's own wording), documents, the groups they are limited to, and how food is given out. Whether a place
is open on the person's day and fits them is left to the model; that is the engine's work being compared.

One number is computed: the travel time from the starting point by the person's ways of travel, with the same
straight-line estimate the checks use (core/travel.estimate). FoodPath has it too, and a model cannot work it out.
Places are listed nearest first, the order FoodPath reads them in. Each line starts with the place's id, which the
model is asked to quote, so its pick is matched to the data exactly.

Statewide (`--knowledge-scope state`, state_block): nothing is chosen for the person. Every food place in Indiana, in
one fixed order (county, town, name), the same text for every person, so a provider can cache it (CACHE_MARK, read
by common.BedrockChat for Claude models); then a table of the estimated travel time to every place from the person's
ZIP code, by id, not sorted by distance. Phone numbers and ways to get help are left out to keep it short."""
from __future__ import annotations

DAY = {"mon": "Mon", "tue": "Tue", "wed": "Wed", "thu": "Thu", "fri": "Fri", "sat": "Sat", "sun": "Sun"}
NTH = {1: "1st", 2: "2nd", 3: "3rd", 4: "4th", 5: "5th", -1: "last"}
MONTH = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MODE = {"walk": "walking", "transit": "bus", "bike": "bike", "drive": "car"}


def _hm(m: int) -> str:
    if m >= 1440:
        return "midnight"
    h, mm = divmod(int(m), 60)
    return f"{(h - 1) % 12 + 1}:{mm:02d} {'AM' if h < 12 else 'PM'}"


def schedule(site) -> str:
    parts = [f"{DAY[d]} {_hm(s)}-{_hm(e)}" for d, s, e in site.windows]
    for d, s, e, weeks, months in site.monthly:
        on = "/".join(NTH.get(w, str(w)) for w in weeks)
        mo = f" in {', '.join(MONTH[m] for m in months)}" if months else ""
        parts.append(f"{on} {DAY[d]} of the month {_hm(s)}-{_hm(e)}{mo}")
    parts += [f"on {d} {_hm(s)}-{_hm(e)}" for d, s, e in site.dates]
    out = "; ".join(parts) if parts else "no hours listed"
    if site.hours_text:
        out += f' (as written: "{site.hours_text[:160]}")'
    if site.hours_note:
        out += f' (note: "{site.hours_note[:120]}")'
    return out


def block(persona: dict, sites: dict, max_places: int = 0) -> tuple[str, int]:
    """(the text given to the model, number of places). `max_places`: only the nearest ones (Qwen3-32B: its 32K-token
    context on Bedrock cannot hold the larger areas; --knowledge-max-places)."""
    from foodpath.core.geo import Gazetteer
    from foodpath.core.travel import estimate
    g = Gazetteer.default()
    o = g.zip_origin(persona["origin"]["zip"])
    area = set(o.counties)
    modes = tuple(persona["travel"]["modes"])
    rows = []
    for s in sites.values():
        if "Food Assistance" not in s.categories or not (set(s.counties) & area):
            continue
        pt = g.site_point(s)
        mins = estimate((o.lat, o.lon), pt, modes).minutes_for(modes) if pt else None
        rows.append((mins if mins is not None else 10 ** 6, s, mins))
    rows.sort(key=lambda r: (r[0], r[1].site_id))
    total = len(rows)
    if max_places and total > max_places:
        rows = rows[:max_places]
    how = " or ".join(MODE.get(m, m) for m in modes)
    lines = []
    for _, s, mins in rows:
        addr = ", ".join(x for x in (s.address, s.city, s.zipcode) if x)
        bits = [f"[{s.site_id}] {s.name}", addr or "address not listed"]
        if s.phone:
            bits.append(s.phone)
        bits.append(f"~{round(mins)} min by {how}" if mins is not None else "travel time unknown")
        bits.append("hours: " + schedule(s))
        bits.append("documents asked: " + (", ".join(s.document_requirements) if s.document_requirements else "none listed"))
        if s.eligibility:
            bits.append("only for: " + ", ".join(s.eligibility))
        if s.zip_limits:
            bits.append("only for ZIP codes: " + ", ".join(s.zip_limits[:12]))
        if s.food_format:
            bits.append("food given as: " + s.food_format)
        if s.intake_methods:
            bits.append("how to get help: " + ", ".join(s.intake_methods))
        if s.status == "unclear":
            bits.append("not confirmed recently")
        lines.append(" | ".join(bits))
    more = f", the nearest {len(lines)} of {total}" if len(lines) < total else ""
    head = (f"Directory of food places in the user's area ({len(lines)} places{more}, counties within 30 miles of ZIP "
            f"{persona['origin']['zip']}), checked against providers' own pages. Travel times are estimates from the "
            f"user's ZIP code by {how}. Each line starts with the place's id in brackets.")
    return head + "\n" + "\n".join(lines), len(lines)


CACHE_MARK = "\n<<cache>>\n"        # common.BedrockChat: a cache point here (Claude), removed for other models
_STATE: dict = {}


def state_directory(sites: dict) -> tuple[str, int]:
    """Every food place in the state, in a fixed order: the same text for every person."""
    key = id(sites)
    if key not in _STATE:
        food = [s for s in sites.values() if "Food Assistance" in s.categories]
        food.sort(key=lambda s: ((s.counties or ("",))[0], s.city or "", s.name.lower(), s.site_id))
        lines = []
        for s in food:
            addr = ", ".join(x for x in (s.address, s.city, s.zipcode) if x)
            bits = [f"[{s.site_id}] {s.name}", addr or "address not listed",
                    "county: " + ", ".join(s.counties) if s.counties else "county not listed",
                    "hours: " + schedule(s),
                    "documents asked: " + (", ".join(s.document_requirements) if s.document_requirements else "none listed")]
            if s.eligibility:
                bits.append("only for: " + ", ".join(s.eligibility))
            if s.zip_limits:
                bits.append("only for ZIP codes: " + ", ".join(s.zip_limits[:12]))
            if s.food_format:
                bits.append("food given as: " + s.food_format)
            if s.status == "unclear":
                bits.append("not confirmed recently")
            lines.append(" | ".join(bits))
        head = (f"Directory of every food place in Indiana ({len(lines)} places), checked against providers' own pages, "
                "listed by county and town. Each line starts with the place's id in brackets.")
        _STATE[key] = (head + "\n" + "\n".join(lines), len(lines))
    return _STATE[key]


def travel_table(persona: dict, sites: dict) -> str:
    """The estimated travel time from the person's ZIP code to every food place, by id (not sorted by distance)."""
    from foodpath.core.geo import Gazetteer
    from foodpath.core.travel import estimate
    g = Gazetteer.default()
    o = g.zip_origin(persona["origin"]["zip"])
    modes = tuple(persona["travel"]["modes"])
    how = " or ".join(MODE.get(m, m) for m in modes)
    rows = []
    for s in sorted((s for s in sites.values() if "Food Assistance" in s.categories), key=lambda s: s.site_id):
        pt = g.site_point(s)
        m = estimate((o.lat, o.lon), pt, modes).minutes_for(modes) if pt else None
        rows.append(f"[{s.site_id}] {round(m) if m is not None else '?'}")
    return (f"Estimated travel time in minutes from the user's ZIP code {persona['origin']['zip']} by {how}, to every "
            "place above, by id:\n" + "\n".join(rows))


def state_block(persona: dict, sites: dict) -> tuple[str, int]:
    text, n = state_directory(sites)
    return text + CACHE_MARK + travel_table(persona, sites), n
