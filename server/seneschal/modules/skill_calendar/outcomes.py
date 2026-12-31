"""What `core.skill.calendar` declares: its tools and what comes of them."""

from __future__ import annotations

from typing import Final

from seneschal.api import (
    MODULE_API_VERSION,
    AgendaFact,
    AgendaItem,
    CountFact,
    FactSpec,
    HaAccess,
    ListFact,
    Manifest,
    OutcomeSpec,
    TextFact,
    ToolSpec,
)

_WHEN: Final = {"day": "string?", "date": "integer?", "month": "integer?", "part": "string?"}
_WHOSE: Final = {"whose": "string?", "who": "string?"}
#: From when until when something new is.
_TIMES: Final = {
    "hour": "integer?",
    "minute": "integer?",
    "half": "string?",
    "to_hour": "integer?",
    "to_minute": "integer?",
    "to_half": "string?",
    "length": "integer?",
    "all_day": "string?",
}
#: When a question is about; `onwards` is for "after six".
_THEN: Final = {**_WHEN, **_TIMES, "onwards": "string?"}


def _text(description: str, example: str, *, optional: bool = False) -> FactSpec:
    fact = TextFact(value=example)
    return FactSpec(type="text", description=description, example=fact, optional=optional)


_DENTIST = AgendaItem(iso="2027-01-08", name="Dentist", at_ms=1799420400000)
_THINGS = FactSpec(
    type="agenda",
    description="What is on, in order, each with its day and time",
    example=AgendaFact(
        items=(_DENTIST, AgendaItem(iso="2027-01-08", name="Swimming", at_ms=1799431200000))
    ),
)
_ONE = FactSpec(
    type="agenda",
    description="What it is called, with its day and time",
    example=AgendaFact(items=(_DENTIST,)),
)
_WHEN_FACT = _text("When that is, such as tomorrow or on Friday evening", "on Friday")
_WHAT = _text("What was asked for, as it was said", "dentist")
_COUNT = FactSpec(type="count", description="How many things are on", example=CountFact(value=2))
_MORE = FactSpec(
    type="count",
    description="How many more there are than were read out",
    example=CountFact(value=4),
)
_MISSING = FactSpec(
    type="list",
    description="The calendars that did not answer, so that something may be left out",
    example=ListFact(items=("School",)),
)


def _both(key: str, description: str, **facts: FactSpec) -> tuple[OutcomeSpec, OutcomeSpec]:
    """An outcome, and the same for when not every calendar answered."""
    return (
        OutcomeSpec(key=key, description=description, facts=facts),
        OutcomeSpec(
            key=f"{key}.partly",
            description=f"{description}, as far as is known: a calendar did not answer",
            facts={**facts, "missing": _MISSING},
        ),
    )


OUTCOMES: Final = (
    *_both(
        "core.calendar.agenda",
        "What is on in the time asked about",
        things=_THINGS,
        count=_COUNT,
        when=_WHEN_FACT,
    ),
    OutcomeSpec(
        key="core.calendar.agenda.more",
        description="The first things that are on; asks whether to go on",
        facts={"things": _THINGS, "count": _COUNT, "more": _MORE, "when": _WHEN_FACT},
    ),
    OutcomeSpec(
        key="core.calendar.agenda.rest",
        description="What is on after what was read out before",
        facts={"things": _THINGS, "count": _COUNT, "when": _WHEN_FACT},
    ),
    *_both("core.calendar.nothing_on", "Nothing is on in the time asked about", when=_WHEN_FACT),
    OutcomeSpec(
        key="core.calendar.nothing_on.more",
        description="Nothing more is on today; what was on is over",
        facts={"when": _WHEN_FACT},
    ),
    *_both("core.calendar.next", "What is on next", things=_ONE),
    *_both("core.calendar.nothing_ahead", "Nothing is on in the year to come"),
    OutcomeSpec(
        key="core.calendar.found",
        description="When something is",
        facts={"things": _THINGS},
    ),
    OutcomeSpec(
        key="core.calendar.found.place",
        description="Where something is",
        facts={"things": _ONE, "place": _text("Where it is", "12 High Street")},
    ),
    OutcomeSpec(
        key="core.calendar.found.no_place",
        description="When something is, where it was asked where: the calendar does not say",
        facts={"things": _ONE},
    ),
    *_both("core.calendar.not_found", "Nothing of that name is on in the year to come", what=_WHAT),
    *_both("core.calendar.free", "Nothing is on, so that time is free", when=_WHEN_FACT),
    OutcomeSpec(
        key="core.calendar.busy",
        description="That time is not free: something is on",
        facts={"things": _THINGS, "count": _COUNT, "when": _WHEN_FACT},
    ),
    OutcomeSpec(
        key="core.calendar.added",
        description="Something new is on the calendar",
        facts={"things": _ONE},
    ),
    OutcomeSpec(
        key="core.calendar.added.instead",
        description="What was just added has another day or time now",
        facts={"things": _ONE},
    ),
    OutcomeSpec(
        key="core.calendar.which_day",
        description="Asks for which day something is to be added",
        facts={"what": _WHAT},
    ),
    OutcomeSpec(
        key="core.calendar.what_time",
        description="Asks at what time something is; the whole day is an answer too",
        facts={"what": _WHAT, "when": _WHEN_FACT},
    ),
    OutcomeSpec(
        key="core.calendar.removed",
        description="What was just added is off the calendar again",
        facts={"things": _ONE},
    ),
    OutcomeSpec(
        key="core.calendar.stays",
        description="What was just added cannot be taken off from here, only where the calendar is "
        "kept",
        facts={"things": _ONE},
    ),
    OutcomeSpec(
        key="core.calendar.read_only",
        description="Nothing can be added to that calendar",
    ),
    OutcomeSpec(
        key="core.calendar.private",
        description="That calendar is only for the person whose it is",
    ),
    OutcomeSpec(
        key="core.calendar.failed",
        description="The calendars do not answer",
    ),
)
_GONE: Final = ("core.calendar.failed", "core.ha.unavailable")
_ASKS_WHO: Final = ("core.ask.person", "core.calendar.private")
_AGENDA: Final = (
    "core.calendar.agenda",
    "core.calendar.agenda.partly",
    "core.calendar.agenda.more",
    "core.calendar.agenda.rest",
    "core.calendar.nothing_on",
    "core.calendar.nothing_on.partly",
    "core.calendar.nothing_on.more",
)
_FREE: Final = ("core.calendar.free", "core.calendar.free.partly", "core.calendar.busy")
_ADDED: Final = (
    "core.calendar.added",
    "core.calendar.added.instead",
    "core.calendar.which_day",
    "core.calendar.what_time",
    "core.calendar.stays",
    "core.calendar.read_only",
)

TOOLS: Final = (
    ToolSpec(
        id="core.calendar.agenda",
        description="Say what is on the calendar on a day, in a part of it, at a time "
        "or on several days",
        arguments={**_THEN, **_WHOSE, "after": "string?"},
        outcomes=(*_AGENDA, *_ASKS_WHO, *_GONE),
        read_only=True,
    ),
    ToolSpec(
        id="core.calendar.next",
        description="Say what is on next",
        arguments={**_WHOSE},
        outcomes=(
            "core.calendar.next",
            "core.calendar.next.partly",
            "core.calendar.nothing_ahead",
            "core.calendar.nothing_ahead.partly",
            *_ASKS_WHO,
            *_GONE,
        ),
        read_only=True,
    ),
    ToolSpec(
        id="core.calendar.find",
        description="Say when something on the calendar is, or where",
        arguments={"what": "string", "where": "string?", "maybe": "string?", **_WHOSE},
        outcomes=(
            "core.calendar.found",
            "core.calendar.found.place",
            "core.calendar.found.no_place",
            "core.calendar.not_found",
            "core.calendar.not_found.partly",
            *_ASKS_WHO,
            *_GONE,
        ),
        read_only=True,
    ),
    ToolSpec(
        id="core.calendar.free",
        description="Say whether a day, a part of it or a time is free",
        arguments={**_THEN, **_WHOSE},
        outcomes=(*_FREE, *_ASKS_WHO, *_GONE),
        read_only=True,
    ),
    ToolSpec(
        id="core.calendar.add",
        description="Put something on the calendar",
        arguments={"what": "string", **_WHEN, **_TIMES, **_WHOSE},
        outcomes=(*_ADDED, "core.ask.person", *_GONE),
    ),
    ToolSpec(
        id="core.calendar.undo",
        description="Take what was just added off the calendar again",
        arguments={"it": "string?"},
        outcomes=("core.calendar.removed", "core.calendar.stays", *_GONE),
    ),
    ToolSpec(
        id="core.calendar.other",
        description="Do what was last asked for with another day, another time or somebody else's "
        "calendar, or with the one that was asked for",
        arguments={**_THEN, **_WHOSE, "again": "string?"},
        outcomes=(*_AGENDA, *_FREE, *_ADDED, *_ASKS_WHO, *_GONE),
    ),
)

MANIFEST: Final = Manifest(
    id="core.skill.calendar",
    version="0.1.0",
    api=MODULE_API_VERSION,
    kinds=("skill",),
    tools=TOOLS,
    outcomes=OUTCOMES,
    ha=HaAccess(
        domains=("calendar",),
        actions=("calendar.get_events",),
        commands=(
            "get_states",
            "calendar/event/create",
            "calendar/event/subscribe",
            "calendar/event/delete",
        ),
    ),
)
