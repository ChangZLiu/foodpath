"""Per-state settings. Any US state works from its two-letter code alone (name and time zone come from the table
below); an entry in EXTRAS only adds what helps the research: the state's regional food banks and guides."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[3]

# code -> (name, main IANA time zone)
US: dict[str, tuple[str, str]] = {
    "AL": ("Alabama", "America/Chicago"), "AK": ("Alaska", "America/Anchorage"), "AZ": ("Arizona", "America/Phoenix"),
    "AR": ("Arkansas", "America/Chicago"), "CA": ("California", "America/Los_Angeles"), "CO": ("Colorado", "America/Denver"),
    "CT": ("Connecticut", "America/New_York"), "DE": ("Delaware", "America/New_York"),
    "DC": ("District of Columbia", "America/New_York"), "FL": ("Florida", "America/New_York"),
    "GA": ("Georgia", "America/New_York"), "HI": ("Hawaii", "Pacific/Honolulu"), "ID": ("Idaho", "America/Boise"),
    "IL": ("Illinois", "America/Chicago"), "IN": ("Indiana", "America/Indiana/Indianapolis"), "IA": ("Iowa", "America/Chicago"),
    "KS": ("Kansas", "America/Chicago"), "KY": ("Kentucky", "America/New_York"), "LA": ("Louisiana", "America/Chicago"),
    "ME": ("Maine", "America/New_York"), "MD": ("Maryland", "America/New_York"), "MA": ("Massachusetts", "America/New_York"),
    "MI": ("Michigan", "America/Detroit"), "MN": ("Minnesota", "America/Chicago"), "MS": ("Mississippi", "America/Chicago"),
    "MO": ("Missouri", "America/Chicago"), "MT": ("Montana", "America/Denver"), "NE": ("Nebraska", "America/Chicago"),
    "NV": ("Nevada", "America/Los_Angeles"), "NH": ("New Hampshire", "America/New_York"), "NJ": ("New Jersey", "America/New_York"),
    "NM": ("New Mexico", "America/Denver"), "NY": ("New York", "America/New_York"), "NC": ("North Carolina", "America/New_York"),
    "ND": ("North Dakota", "America/Chicago"), "OH": ("Ohio", "America/New_York"), "OK": ("Oklahoma", "America/Chicago"),
    "OR": ("Oregon", "America/Los_Angeles"), "PA": ("Pennsylvania", "America/New_York"), "RI": ("Rhode Island", "America/New_York"),
    "SC": ("South Carolina", "America/New_York"), "SD": ("South Dakota", "America/Chicago"), "TN": ("Tennessee", "America/Chicago"),
    "TX": ("Texas", "America/Chicago"), "UT": ("Utah", "America/Denver"), "VT": ("Vermont", "America/New_York"),
    "VA": ("Virginia", "America/New_York"), "WA": ("Washington", "America/Los_Angeles"), "WV": ("West Virginia", "America/New_York"),
    "WI": ("Wisconsin", "America/Chicago"), "WY": ("Wyoming", "America/Denver"), "PR": ("Puerto Rico", "America/Puerto_Rico"),
}
# state FIPS -> code (the Census geocoder names a point's state by FIPS)
FIPS = {"01": "AL", "02": "AK", "04": "AZ", "05": "AR", "06": "CA", "08": "CO", "09": "CT", "10": "DE", "11": "DC", "12": "FL",
        "13": "GA", "15": "HI", "16": "ID", "17": "IL", "18": "IN", "19": "IA", "20": "KS", "21": "KY", "22": "LA", "23": "ME",
        "24": "MD", "25": "MA", "26": "MI", "27": "MN", "28": "MS", "29": "MO", "30": "MT", "31": "NE", "32": "NV", "33": "NH",
        "34": "NJ", "35": "NM", "36": "NY", "37": "NC", "38": "ND", "39": "OH", "40": "OK", "41": "OR", "42": "PA", "44": "RI",
        "45": "SC", "46": "SD", "47": "TN", "48": "TX", "49": "UT", "50": "VT", "51": "VA", "53": "WA", "54": "WV", "55": "WI",
        "56": "WY", "72": "PR"}

# optional: regional food banks and guides the research brief names for the state
EXTRAS: dict[str, tuple[str, ...]] = {
    "WA": ("Northwest Harvest", "Food Lifeline", "Second Harvest Inland Northwest", "Emergency Food Network (Pierce County)",
           "Clark County Food Bank", "Thurston County Food Bank", "Washington Food Coalition"),
    "IN": ("Gleaners", "Midwest Food Bank", "Food Bank of Northern Indiana", "Second Harvest", "Tri-State Food Bank",
           "Hoosier Hills Food Bank", "Food Finders", "Community Harvest"),
}


@dataclass(frozen=True)
class StateConfig:
    code: str                                  # "WA"
    name: str                                  # "Washington"
    tz: str                                    # IANA time zone
    food_banks: tuple[str, ...] = field(default=())
    work: str = ""                             # a separate working folder (e.g. "discovery"), so a run cannot touch another

    @property
    def slug(self) -> str:
        return self.name.lower().replace(" ", "-")

    @property
    def research_dir(self) -> Path:            # data/research/<state>: raw pulls, join report, batches, pages, results
        return BACKEND / "data" / "research" / (f"{self.slug}-{self.work}" if self.work else self.slug)

    @property
    def version_prefix(self) -> str:           # sites file: data/<prefix>-<YYYYMMDD>-geo.json.gz
        return f"{self.code.lower()}211" + (f"-{self.work}" if self.work else "")


def get(code: str, work: str = "") -> StateConfig:
    c = code.upper()
    if c not in US:
        raise SystemExit(f"Unknown state {code!r}: use a two-letter US state code (e.g. WA).")
    name, tz = US[c]
    return StateConfig(c, name, tz, EXTRAS.get(c, ()), work)


STATES = {c: get(c) for c in US}
