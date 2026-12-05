"""Domain objects shared by the core, the ports and the adapters. Plain dataclasses: no cloud SDK, no SQL, no HTTP."""
from __future__ import annotations

import enum
import secrets
import time
from datetime import datetime, timezone
from dataclasses import dataclass, field, asdict
from typing import Any


class Conflict(Exception):
    """Optimistic-concurrency failure: the stored version is not the expected one."""


class Window(enum.Enum):
    MINUTE = 60
    DAY = 86400


# ----- model calls -----
@dataclass(frozen=True)
class LLMRequest:
    role: str                       # intake | access | schedule | logistics | retriever | wording | repair
    messages: list[dict]
    tools: list[dict] | None = None
    max_tokens: int = 512
    temperature: float = 0.0
    top_p: float = 1.0
    seed: int | None = None
    purpose: str = ""


@dataclass
class LLMResult:
    text: str
    mean_logprob: float = 0.0
    finish_reason: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    seconds: float = 0.0


# ----- sites -----
@dataclass(frozen=True)
class Site:
    site_id: str
    name: str
    categories: tuple[str, ...]
    counties: tuple[str, ...] = ()
    city: str = ""
    zipcode: str = ""
    windows: tuple[tuple[str, int, int], ...] = ()      # (day, start_minute, end_minute); end 1440 = midnight
    intake_methods: tuple[str, ...] = ()
    document_requirements: tuple[str, ...] = ()
    eligibility: tuple[str, ...] = ()
    address: str = ""
    phone: str = ""
    lat: float | None = None
    lon: float | None = None
    # how good lat/lon is: site (the 211 record's own point) and address (its street geocoded) can be navigated to;
    # zip / town / county are area centres, good for distance only; "" = not stated (treated as exact when lat/lon set)
    geo_precision: str = ""
    source: str = ""
    updated_at: str = ""
    # ----- researched detail (ingestion/research.py); empty for plain 211 rows -----
    provider: str = ""                                   # organization, e.g. "Catholic Charities"
    program: str = ""                                    # its service, e.g. "Food Pantry"
    # open only some weeks of the month: (day, start, end, weeks, months); weeks 1-5 or -1 = last; months () = all
    monthly: tuple[tuple[str, int, int, tuple[int, ...], tuple[int, ...]], ...] = ()
    dates: tuple[tuple[str, int, int], ...] = ()         # one-off events: (YYYY-MM-DD, start, end)
    hours_text: str = ""                                 # hours as the provider words them
    hours_note: str = ""                                 # holidays, seasonal changes, closed weeks
    foods: tuple[str, ...] = ()                          # what is handed out, as published
    foods_source: str = ""                               # "" / distributed: handed out; donations: what it asks donors for
    food_format: str = ""                                # client choice | pre-packed box | hot meal served | ...
    visit_limit: str = ""                                # "once every 30 days"
    zip_limits: tuple[str, ...] = ()                     # serves only people living in these ZIP codes
    rules: tuple[str, ...] = ()                          # who can come and what to bring, in plain words
    website: str = ""
    status: str = ""                                     # "" (211) | active | unclear (not confirmed recently)
    confidence: str = ""                                 # high | medium | low
    sources: tuple[str, ...] = ()                        # URLs the record was checked against
    checked_at: str = ""                                 # YYYY-MM-DD of that check
    state: str = ""                                      # two-letter state code ("" = Indiana, the first state loaded)

    _TUPLES = ("categories", "counties", "intake_methods", "document_requirements", "eligibility", "foods", "zip_limits",
               "rules", "sources")

    def to_dict(self) -> dict:
        d = asdict(self)
        d["windows"] = [list(w) for w in self.windows]
        d["monthly"] = [[w[0], w[1], w[2], list(w[3]), list(w[4])] for w in self.monthly]
        d["dates"] = [list(w) for w in self.dates]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Site":
        d = dict(d)
        for k in cls._TUPLES:
            d[k] = tuple(d.get(k) or ())
        d["windows"] = tuple(tuple(w) for w in d.get("windows") or ())
        d["monthly"] = tuple((w[0], w[1], w[2], tuple(w[3]), tuple(w[4])) for w in d.get("monthly") or ())
        d["dates"] = tuple(tuple(w) for w in d.get("dates") or ())
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass(frozen=True)
class SearchProgram:
    """Canonical search_resources arguments for one need. Hard AND filters across fields, OR within a field."""
    service_categories: tuple[str, ...]
    schedule: dict = field(default_factory=dict)
    counties: tuple[str, ...] = ()
    cities: tuple[str, ...] = ()
    zipcodes: tuple[str, ...] = ()
    intake_methods: tuple[str, ...] = ()
    available_documents: tuple[str, ...] = ()
    eligibility: tuple[str, ...] = ()
    # the person said they have no documents (or tapped "No documents"): only places that ask for none. An empty
    # available_documents alone means no document filter (nothing said, or not asked)
    no_documents: bool = False

    @classmethod
    def from_args(cls, args: dict) -> "SearchProgram":
        return cls(service_categories=tuple(args.get("service_categories") or ()), schedule=dict(args.get("schedule") or {}),
                   counties=tuple(args.get("counties") or ()), cities=tuple(args.get("cities") or ()),
                   zipcodes=tuple(args.get("zipcodes") or ()), intake_methods=tuple(args.get("intake_methods") or ()),
                   available_documents=tuple(args.get("available_documents") or ()), eligibility=tuple(args.get("eligibility") or ()),
                   no_documents=bool(args.get("no_documents")))

    def to_args(self) -> dict:
        return {"service_categories": list(self.service_categories), "schedule": dict(self.schedule),
                "counties": list(self.counties), "cities": list(self.cities), "zipcodes": list(self.zipcodes),
                "intake_methods": list(self.intake_methods), "available_documents": list(self.available_documents),
                "eligibility": list(self.eligibility), **({"no_documents": True} if self.no_documents else {})}


@dataclass(frozen=True)
class Vocabulary:
    categories: tuple[str, ...]
    counties: frozenset[str]
    cities: frozenset[str]


# ----- plans -----
@dataclass
class PlanItem:
    need_id: str
    category: str
    site: Site | None
    program: dict
    note: str = ""
    distance_miles: float | None = None     # straight line from the starting point to the site
    travel: dict | None = None              # core/travel.Trip as a dict, plus "level" (1 walk .. 4 county)
    # other places that fit the same need, best first, for the person to pick from by what they ask for (documents,
    # who they serve) and how far they are: [{"site": Site dict, "travel": ..., "distance_miles": ...}]
    options: list[dict] = field(default_factory=list)
    # no place: why, filter by filter, and what one change would find (engine/repair.explain)
    trace: dict | None = None
    # what to take from the place, for this person (engine/guide.build_guide); None for non-food places
    guide: dict | None = None
    # the place is the other kind of food place than the one asked for, because none of that kind fits ("meal" when
    # groceries were asked and no pantry fits; "pantry" the other way round); its `note` says so to the person
    substitute: str = ""

    def to_dict(self) -> dict:
        return {"need_id": self.need_id, "category": self.category, "site": self.site.to_dict() if self.site else None,
                "program": self.program, "note": self.note, "distance_miles": self.distance_miles, "travel": self.travel,
                "options": self.options, "trace": self.trace, "guide": self.guide, "substitute": self.substitute}

    @classmethod
    def from_dict(cls, d: dict) -> "PlanItem":
        return cls(d["need_id"], d["category"], Site.from_dict(d["site"]) if d.get("site") else None, d.get("program") or {},
                   d.get("note", ""), d.get("distance_miles"), d.get("travel"), list(d.get("options") or []),
                   d.get("trace"), d.get("guide"), d.get("substitute", ""))


@dataclass
class Plan:
    items: list[PlanItem]
    message: str
    site_data_version: str
    complete: bool = True
    # a need has no place but one is farther than the person agreed to go: what replying "yes" would search
    farther: str = ""
    # the day picked in the calendar (YYYY-MM-DD) when the plan's search is for its weekday; "" = the next such weekday
    visit_date: str = ""

    def to_dict(self) -> dict:
        return {"items": [i.to_dict() for i in self.items], "message": self.message,
                "site_data_version": self.site_data_version, "complete": self.complete, "farther": self.farther,
                "visit_date": self.visit_date}

    @classmethod
    def from_dict(cls, d: dict) -> "Plan":
        return cls([PlanItem.from_dict(i) for i in d["items"]], d.get("message", ""), d.get("site_data_version", ""), d.get("complete", True),
                   d.get("farther", ""), d.get("visit_date", ""))


# ----- accounts -----
@dataclass
class Profile:
    user_id: str
    language: str = "en"
    consents: dict = field(default_factory=dict)    # {"storage"|"history"|"health"|"location": ISO time granted, or None}
    prefs: dict = field(default_factory=dict)       # non-sensitive preferences
    health: dict = field(default_factory=dict)      # plaintext in memory only; adapters store it encrypted
    location: dict = field(default_factory=dict)    # home county/city/ZIP; encrypted at rest like health
    version: int = 0
    created_at: str = ""                            # set by the store on first write

    def consented(self, what: str) -> bool:
        """"storage" is the account's consent form (FoodPath keeps this person's details for their own use only, never
        to train models or for anything else): without it nothing else is saved or used, whatever else was ticked."""
        return bool(self.consents.get("storage")) and bool(self.consents.get(what))


@dataclass
class UserSummary:
    """What the admin user list shows: never health, location or contact details."""
    user_id: str
    created_at: str
    language: str = "en"


@dataclass
class HistoryEntry:
    """One finished search, kept only with the person's consent. No conversation text, by design."""
    entry_id: str                                    # ULID: sorts by creation time
    created_at: str
    expires_at: int                                  # epoch seconds
    needs: list[str]                                 # service categories
    site_ids: list[str]
    outcome: str                                     # "plan" | "partial" | "none"
    filters: dict                                    # need_id -> search program, health values removed
    health: dict = field(default_factory=dict)       # need_id -> health eligibility values; encrypted at rest
    site_data_version: str = ""


@dataclass
class SavedPlan:
    plan_id: str
    created_at: str
    plan: dict                                       # Plan.to_dict() with health values removed
    health: dict = field(default_factory=dict)       # health values split out; encrypted at rest
    site_data_version: str = ""
    title: str = ""
    target_date: str = ""                            # YYYY-MM-DD, the day the plan is for (Indiana time)
    made_local: str = ""                             # when it was made, Indiana local time (the app reads hours against it)
    source: str = "saved"                            # "saved": the person saved it; "auto": kept as plan history
    session_id: str = ""


@dataclass
class MealEntry:
    """One meal-history log: what the person said they ate on a day (core/meals), kept only with the meals consent."""
    entry_id: str                                    # ULID
    date: str                                        # YYYY-MM-DD, the day eaten
    created_at: str
    items: list[dict] = field(default_factory=list)  # confirmed foods (core/meals/parse.recompute); encrypted at rest
    source: str = "text"                             # "text" | "photo" (the photo itself is never kept)


_ULID_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_ulid(now: float | None = None) -> str:
    n = (int((time.time() if now is None else now) * 1000) << 80) | secrets.randbits(80)
    return "".join(_ULID_ALPHABET[(n >> (5 * i)) & 31] for i in reversed(range(26)))


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ----- session -----
def new_session_id() -> str:
    return secrets.token_hex(16)   # 128-bit


# identity and storage bookkeeping: never restored from a snapshot (version stays the stored one, for the conflict check)
_NOT_REWOUND = {"session_id", "user_id", "version", "created_at", "snapshots", "travel_cache"}


@dataclass
class SessionState:
    """Everything the research loop kept in memory between agent turns, persisted between requests."""
    session_id: str
    user_id: str | None = None
    version: int = 0
    created_at: float = field(default_factory=time.time)
    messages: list[dict] = field(default_factory=list)      # {"role": "person"|"agent"|"system", "content": str}
    agent_turns: int = 0
    items_used: int = 0
    calls_episode: int = 0
    asked: list[list[str]] = field(default_factory=list)     # [need_id | "*", field] pairs asked to the person
    asked_count: dict[str, int] = field(default_factory=dict)   # "need_id|field" -> times asked
    asked_qids: list[str] = field(default_factory=list)      # controller menu question ids already asked
    executed_programs: list[str] = field(default_factory=list)
    found: dict[str, dict] = field(default_factory=dict)     # need_id -> {"arguments", "site_ids"}
    fb_asked: dict[str, list[str]] = field(default_factory=dict)
    repair_rounds: int = 0
    last_fallback_request: str | None = None
    receiver_cache: dict[str, dict] = field(default_factory=dict)   # role -> {"key", "packet", "version"}
    joint: dict | None = None                                # last joint packet (reused after a repair answer)
    pending: dict | None = None                              # what the last agent question was waiting for
    versions: dict[str, int] = field(default_factory=dict)
    latest_plan: dict | None = None
    done: bool = False
    # the starting point the person set (core/geo.Origin as a dict): the search is centred on it and never asks where;
    # origin_wide: they said in a repair answer that they can go farther, so all of Indiana, nearest first
    origin: dict | None = None
    origin_wide: bool = False
    # the day picked in the app's calendar (YYYY-MM-DD, core/visit.py): searches for its weekday are placed on that date
    visit_date: str | None = None
    # travel levels (core/travel.py): how far the person agreed to go (1 walk .. 4 county), whether they said no to
    # going farther, and travel times already looked up ("origin|place|hour" -> Trip dict)
    travel_level: int = 1
    travel_declined: bool = False
    travel_cache: dict = field(default_factory=dict)
    # how the person can get there (core/travel.MODES), from their answer to the travel question or their profile:
    # None not asked yet, [] not sure (walking and transit)
    travel_modes: list | None = None
    # whether they can cook or heat food today (core/cooking: cook | heat | none; "" not sure; None not asked yet)
    cooking: str | None = None
    # the saved profile answers (documents, situation, travel, cooking): None not confirmed yet in this conversation,
    # True "still right" (used without asking), False "change" (asked again, and the new answers replace them)
    saved_ok: bool | None = None
    # nutrition answers: the conditions they check against ({"known": rule ids, "unknown": names}, read from the
    # person's own messages, by words or by the model, or set with "Check it for … instead") and the last question
    # answered ({"question", "chosen"}), which a change of conditions answers again
    nq_conditions: dict = field(default_factory=lambda: {"known": [], "unknown": []})
    nq_last: dict | None = None
    # the message the current food search starts at: an earlier search is not read again once the person starts a new
    # one (engine/reader's new_search); the conditions confirmed for nutrition answers carry over to the new one
    search_since: int = 0
    # the state just before each person message (newest last, at most MAX_SNAPSHOTS), so an earlier answer can be
    # changed: the conversation goes back to before that message and continues from the new text
    snapshots: list[dict] = field(default_factory=list)

    @classmethod
    def new(cls, session_id: str, user_id: str | None = None) -> "SessionState":
        return cls(session_id=session_id, user_id=user_id)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "SessionState":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})

    # helpers the engine uses
    def was_asked(self, need_id: str, f: str) -> bool:
        return [need_id, f] in self.asked or ["*", f] in self.asked

    def mark_asked(self, need_id: str, f: str, count: bool = True) -> None:
        if [need_id, f] not in self.asked:
            self.asked.append([need_id, f])
        if count:
            k = f"{need_id}|{f}"
            self.asked_count[k] = self.asked_count.get(k, 0) + 1

    MAX_SNAPSHOTS = 10
    MAX_SNAPSHOT_BYTES = 300_000      # the whole item must stay well under DynamoDB's 400 KB

    def person_count(self) -> int:
        return sum(m["role"] == "person" for m in self.messages)

    def take_snapshot(self) -> None:
        """Remember the state before the next person message. The receiver cache is left out (it is rebuilt)."""
        import json
        snap = {k: v for k, v in asdict(self).items() if k not in _NOT_REWOUND}
        snap["receiver_cache"] = {}
        self.snapshots = [s for s in self.snapshots if s["persons"] < self.person_count()]
        self.snapshots.append({"persons": self.person_count(), "state": snap})
        self.snapshots = self.snapshots[-self.MAX_SNAPSHOTS:]
        while len(self.snapshots) > 1 and len(json.dumps(self.snapshots)) > self.MAX_SNAPSHOT_BYTES:
            self.snapshots.pop(0)

    def edit_person_message(self, number: int, text: str) -> bool:
        """Correct person message `number` (1-based) where it is, keeping every later message. What was concluded from
        the old text (searches, repair state, the plan, the pending question) is cleared, so the next pass re-reads the
        whole corrected conversation; questions already asked stay asked. False when there is no such message."""
        idx = [i for i, m in enumerate(self.messages) if m["role"] == "person"]
        if not 1 <= number <= len(idx):
            return False
        self.messages[idx[number - 1]] = {**self.messages[idx[number - 1]], "content": text}
        self.messages = [m for m in self.messages if m["role"] != "system"]     # search notes about the old reading
        self.found, self.executed_programs, self.fb_asked, self.repair_rounds = {}, [], {}, 0
        self.last_fallback_request, self.joint, self.pending, self.latest_plan, self.done = None, None, None, None, False
        return True

    def start_new_search(self) -> None:
        """A brand new food search from the next message: what earlier searches worked out is dropped and they are not
        read again. Kept: the starting point, how they travel, travel times, the nutrition conditions and the messages."""
        self.search_since = len(self.messages)
        self.found, self.executed_programs, self.fb_asked, self.repair_rounds = {}, [], {}, 0
        self.last_fallback_request, self.joint, self.pending, self.latest_plan, self.done = None, None, None, None, False
        self.receiver_cache, self.asked, self.asked_count, self.asked_qids = {}, [], {}, []
        self.agent_turns, self.items_used = 0, 0
        self.travel_level, self.travel_declined, self.origin_wide = 1, False, False

    def rewind(self, keep_persons: int) -> bool:
        """Go back to just before person message number keep_persons + 1. False when that point is no longer kept."""
        snap = next((s for s in self.snapshots if s["persons"] == keep_persons), None)
        if snap is None:
            return False
        for k, v in snap["state"].items():
            setattr(self, k, v)
        self.snapshots = [s for s in self.snapshots if s["persons"] < keep_persons]
        return True

    def times_asked(self, need_id: str, f: str) -> int:
        return self.asked_count.get(f"{need_id}|{f}", 0) + self.asked_count.get(f"*|{f}", 0)


# ----- events streamed by /turn -----
@dataclass
class StatusEvent:
    stage: str
    text: str
    type: str = "status"


@dataclass
class QuestionEvent:
    text: str
    reason: str
    fields: list[str]
    qid: str = ""
    unread: list[str] = field(default_factory=list)   # fields asked before whose answer could not be read
    options: list[dict] = field(default_factory=list)  # tap answers, e.g. [{"id": "yes", "label": "Yes"}]
    multi: bool = False                                # several options can be picked together (sent as one message)
    type: str = "question"


@dataclass
class AnswerEvent:
    text: str
    sources: list[dict] = field(default_factory=list)
    follow_ups: list[dict] = field(default_factory=list)   # e.g. the search question still waiting: [{"text": ...}]
    question_type: str = ""                                # nutrition Q&A: suitability | which_nutrients | comparison | ...
    verdict: str | None = None                             # good_fit | not_recommended | mixed | no_specific_concern
    # what the answer checked the food against, shown with a way to change it: [{"id", "label"}] (unknown ones "other:…")
    conditions: list[dict] = field(default_factory=list)
    condition_options: list[dict] = field(default_factory=list)
    # the standing "general information, not medical advice" line: shown on request, not in every answer's text
    note: str = ""
    type: str = "answer"


@dataclass
class PlanEvent:
    plan: Plan
    type: str = "plan"


@dataclass
class ErrorEvent:
    code: str
    message: str
    type: str = "error"


@dataclass
class StateEvent:
    state: SessionState
    type: str = "state"


def event_payload(ev: Any) -> dict:
    if isinstance(ev, PlanEvent):
        return {"type": "plan", "plan": ev.plan.to_dict()}
    return asdict(ev)
