"""What `core.skill.reminders` declares: its tools and what comes of them."""

from __future__ import annotations

from typing import Final

from seneschal.api import (
    MODULE_API_VERSION,
    AgendaFact,
    AgendaItem,
    CountFact,
    FactSpec,
    HaAccess,
    InstantFact,
    ListFact,
    Manifest,
    OutcomeSpec,
    TextFact,
    ToolSpec,
)

#: When it is for: in some time, or at a time on a day or on several.
WHEN: Final[dict[str, object]] = {
    "hours": "integer?",
    "minutes": "integer?",
    "seconds": "integer?",
    "hour": "integer?",
    "minute": "integer?",
    "half": "string?",
    "part": "string?",
    "day": "string?",
    "date": "integer?",
    "month": "integer?",
    "every": "string?",
}
_SOON: Final = ("hours", "minutes", "seconds")
#: Which one is meant: by its time as it stands, and by the answers to what was asked.
_WHICH: Final[dict[str, object]] = {
    "hour": "integer?",
    "minute": "integer?",
    "half": "string?",
    "part": "string?",
    "day": "string?",
    "date": "integer?",
    "month": "integer?",
    "which": "string?",
    "scope": "string?",
}
#: The time that it is moved to.
_TO: Final[dict[str, object]] = {
    f"to_{name}": type_ for name, type_ in WHEN.items() if name != "every"
}


def _text(description: str, example: str, *, optional: bool = False) -> FactSpec:
    fact = TextFact(value=example)
    return FactSpec(type="text", description=description, example=fact, optional=optional)


_WHAT = _text("What is to be remembered, as its hearer is told", "take the bins out")
_PERSON = _text("Whom it is for, when somebody was named", "Sam", optional=True)
_LATER = _text("What was asked for, as it was said", "turn off the lights")
_AT = _text("When it was for", "7 pm")
_WHEN = FactSpec(
    type="instant",
    description="When it is, the next time",
    example=InstantFact(epoch_ms=1799391600000),
)
_COUNT = FactSpec(type="count", description="How many there are", example=CountFact(value=2))


def _things(description: str, *names: str) -> FactSpec:
    items = tuple(
        AgendaItem(iso="2027-01-08", name=name, at_ms=1799391600000 + n * 3600000)
        for n, name in enumerate(names)
    )
    return FactSpec(type="agenda", description=description, example=AgendaFact(items=items))


_ROOMS = FactSpec(
    type="list",
    description="The rooms that it is for, when that is not the one it was asked for in",
    example=ListFact(items=("Kitchen",)),
    optional=True,
)
_EVERY = _text("The days that it repeats on", "every weekday", optional=True)


def _of(kind: str, one: str, many: str, *names: str) -> tuple[OutcomeSpec, ...]:
    """What comes of asking for alarms, or for reminders."""
    key = f"core.{kind}"
    whats = {"alarms": "What it is called", "reminders": "What it is of"}
    each = {
        "what": _text(whats.get(kind, "What was asked for, as it was said"), names[0]),
        "when": _WHEN,
    }
    several = _things("Those, the soonest first", *names)
    person = {"person": _PERSON} if kind == "reminders" else {}
    return (
        OutcomeSpec(
            key=f"{key}.set",
            description=f"There is a new {one}",
            facts={**each, "every": _EVERY, "rooms": _ROOMS, **person},
        ),
        OutcomeSpec(
            key=f"{key}.changed",
            description=f"The {one} is at another time now",
            facts={**each, "every": _EVERY},
        ),
        OutcomeSpec(key=f"{key}.what_time", description=f"Asks at what time the {one} is to be"),
        OutcomeSpec(
            key=f"{key}.which_half",
            description=f"The {one} is on another day, at a time that is there twice: asks whether "
            "in the morning or in the evening",
        ),
        OutcomeSpec(key=f"{key}.past", description=f"The time that was said for the {one} is over"),
        OutcomeSpec(
            key=f"{key}.list",
            description=f"Which {many} there are",
            facts={"things": several, "count": _COUNT},
        ),
        OutcomeSpec(key=f"{key}.none", description=f"There are no {many}"),
        OutcomeSpec(key=f"{key}.not_found", description=f"No {one} fits what was said"),
        OutcomeSpec(
            key=f"{key}.which",
            description=f"Several {many} fit: asks which",
            facts={"things": several},
        ),
        OutcomeSpec(
            key=f"{key}.which_days",
            description=f"The {one} repeats: asks whether only the next one is meant, or all",
            facts={**each, "every": _EVERY.model_copy(update={"optional": False})},
        ),
        OutcomeSpec(
            key=f"{key}.which_all",
            description=f"Every one of several {many} is to go: asks whether that is meant",
            facts={"things": several, "count": _COUNT},
        ),
        OutcomeSpec(
            key=f"{key}.cancelled",
            description=f"The {one} is gone; of one that repeats only that one",
            facts=each,
        ),
        OutcomeSpec(
            key=f"{key}.cancelled.every",
            description=f"The {one} is gone, on every day",
            facts={**each, "every": _EVERY.model_copy(update={"optional": False})},
        ),
        OutcomeSpec(
            key=f"{key}.cancelled.all",
            description=f"Several {many} are gone",
            facts={"count": _COUNT},
        ),
    )


OUTCOMES: Final = (
    *_of("alarms", "alarm", "alarms", "alarm", "school alarm"),
    OutcomeSpec(
        key="core.alarms.no_satellite",
        description="An alarm is for a room without a satellite that could ring",
    ),
    *_of("reminders", "reminder", "reminders", "take the bins out", "call your mum"),
    *_of("later", "request for later", "requests for later", "turn off the lights", "play jazz"),
    OutcomeSpec(
        key="core.later.not_understood",
        description="It was for later, and nothing here would understand it then",
    ),
    OutcomeSpec(
        key="core.later.personal",
        description="It was for later, and depends on who asks, whom nobody can tell then",
    ),
    OutcomeSpec(
        key="core.later.not_done",
        description="Said at its time, without anybody asking: a request for later did not work",
        facts={"what": _LATER, "when": _AT},
    ),
    OutcomeSpec(
        key="core.later.not_done.late",
        description="Said later than its time: a request was missed, as something was not running",
        facts={"what": _LATER, "when": _AT},
    ),
    OutcomeSpec(
        key="core.reminders.what", description="Asks what it is that somebody is to be reminded of"
    ),
    OutcomeSpec(
        key="core.reminders.due",
        description="Said at its time, without anybody asking",
        facts={"what": _WHAT, "person": _PERSON},
    ),
    OutcomeSpec(
        key="core.reminders.late",
        description="Said later than it was for, as something was not running then",
        facts={"what": _WHAT, "person": _PERSON, "when": _text("When it was for", "7 pm")},
    ),
    OutcomeSpec(key="core.reminders.done", description="Somebody did what they were reminded of"),
    OutcomeSpec(
        key="core.reminders.again",
        description="What was just said will be said again",
        facts={"what": _WHAT, "when": _WHEN},
    ),
    OutcomeSpec(
        key="core.reminders.only_times",
        description="It was to be when something happens; there are only times",
    ),
    OutcomeSpec(
        key="core.reminders.unknown_person",
        description="Nobody in the household is called what was said",
        facts={"person": _text("The name that was said", "the plumber")},
    ),
    OutcomeSpec(
        key="core.reminders.only_days",
        description="It was to repeat in another way than on days of the week",
    ),
    OutcomeSpec(
        key="core.reminders.unclear",
        description="It was for an alarm or a reminder, but not understood",
    ),
    OutcomeSpec(key="core.reminders.failed", description="The calendar for alarms does not answer"),
)

_GONE: Final = ("core.reminders.failed", "core.ha.unavailable")


def _keys(kind: str, *names: str) -> tuple[str, ...]:
    return tuple(f"core.{kind}.{name}" for name in names)


#: What comes of taking back one that is known.
_TAKEN: Final = ("cancelled", "cancelled.every", "which_days", "not_found", "none")
_ASKS: Final = ("what_time", "which_half", "past")
_FINDS: Final = ("none", "not_found", "which", "which_days")
_CANCELLED: Final = ("cancelled", "cancelled.every", "cancelled.all", "which_all")


def _tools(kind: str, one: str, many: str) -> tuple[ToolSpec, ...]:
    """The tools that alarms and reminders both have."""
    called: dict[str, object] = {"name": "string?"} if kind == "alarms" else {"what": "string?"}
    named = dict(called)
    #: Whether the words may well be for somebody else's tool: "what's planned?", "don't sing".
    loose: dict[str, object] = {"loose": "string?"} if kind == "later" else {}
    if kind == "alarms":  # "the half six one" may be a reminder
        named["one"] = "string?"

    def keys(*names: str) -> tuple[str, ...]:
        both = ("alarms", "reminders") if kind == "alarms" else (kind,)
        return tuple(key for each in both for key in _keys(each, *names))

    return (
        ToolSpec(
            id=f"core.{kind}.list",
            description=f"Say which {many} there are, on a day or at all",
            arguments={
                "day": "string?",
                "date": "integer?",
                "month": "integer?",
                "next": "string?",
                **called,
                **loose,
            },
            outcomes=(*_keys(kind, "list", "none", "not_found"), *_GONE),
            read_only=True,
        ),
        ToolSpec(
            id=f"core.{kind}.cancel",
            description=f"Cancel the {one} that is meant, or all of them",
            arguments={**named, **_WHICH, "next": "string?", "all": "string?", **loose},
            outcomes=(*keys(*_FINDS, *_CANCELLED), *_GONE),
        ),
        ToolSpec(
            id=f"core.{kind}.change",
            description=f"Move the {one} that is meant to another time",
            arguments={**named, **_WHICH, **_TO},
            outcomes=(*keys("changed", *_ASKS, *_FINDS), *_GONE),
        ),
    )


def _asked(tool: ToolSpec) -> bool:
    """A request for later is changed only just after it was made: `core.reminders.instead`."""
    return tool.id != "core.later.change"


TOOLS: Final = (
    ToolSpec(
        id="core.alarms.set",
        description="Set an alarm at a time, once or on some days",
        arguments={
            **WHEN,
            "name": "string?",
            "room": "string?",
            "everywhere": "string?",
            "unclear": "string?",
        },
        outcomes=(
            *_keys("alarms", "set", *_ASKS, "no_satellite"),
            *_keys("reminders", "only_days", "unclear"),
            "core.ask.room",
            "core.room.unknown",
            *_GONE,
        ),
    ),
    *_tools("alarms", "alarm", "alarms"),
    ToolSpec(
        id="core.reminders.add",
        description="Remind somebody of something at a time, once or on some days",
        arguments={
            **WHEN,
            "what": "string?",
            "who": "string?",
            "everyone": "string?",
            "room": "string?",
            "event": "string?",
            "that": "string?",
            "unclear": "string?",
        },
        outcomes=(
            *_keys(
                "reminders",
                "set",
                *_ASKS,
                "what",
                "only_times",
                "only_days",
                "unclear",
                "unknown_person",
            ),
            "core.ask.room",
            "core.room.unknown",
            *_GONE,
        ),
    ),
    *_tools("reminders", "reminder", "reminders"),
    ToolSpec(
        id="core.later.add",
        description="Do what is asked for at a time, once or on some days, as if it was said then",
        arguments={
            "request": "string",
            **{name: type_ for name, type_ in WHEN.items() if name not in _SOON},
        },
        outcomes=(
            *_keys("later", "set", *_ASKS, "not_understood", "personal"),
            "core.reminders.only_days",
            "core.ask.room",
            "core.room.unknown",
            *_GONE,
        ),
        delegates=True,  # a sentence of the administrator's with a time in it comes first
        verbatim=("request",),
    ),
    *(tool for tool in _tools("later", "request for later", "requests for later") if _asked(tool)),
    ToolSpec(
        id="core.reminders.instead",
        description="Say when something that was just asked for is to be, or put its time right",
        arguments={**WHEN, "scope": "string?"},
        outcomes=(
            *_keys("alarms", "set", "changed", "which_days", "not_found", "none", *_ASKS),
            *_keys("reminders", "set", "changed", "which_days", "not_found", "none", *_ASKS),
            *_keys("later", "set", "changed", "which_days", "not_found", *_ASKS, "not_understood"),
            "core.ask.room",
            *_GONE,
        ),
    ),
    ToolSpec(
        id="core.reminders.undo",
        description="Take back the alarm, the reminder or the request that was just set, or "
        "cancel the one that was just spoken of",
        arguments={"it": "string?", "undo": "string?", "scope": "string?"},
        outcomes=(
            *_keys("alarms", *_TAKEN),
            *_keys("reminders", *_TAKEN),
            *_keys("later", *_TAKEN),
            *_GONE,
        ),
    ),
    ToolSpec(
        id="core.reminders.done",
        description="What was just reminded of is done",
        arguments={},
        outcomes=("core.reminders.done",),
    ),
    ToolSpec(
        id="core.reminders.again",
        description="Say what was just reminded of once more, later",
        arguments={**WHEN, "again": "string?"},
        outcomes=("core.reminders.again", *_keys("reminders", *_ASKS), *_GONE),
    ),
)

MANIFEST: Final = Manifest(
    id="core.skill.reminders",
    version="0.1.0",
    api=MODULE_API_VERSION,
    kinds=("skill",),
    tools=TOOLS,
    outcomes=OUTCOMES,
    ha=HaAccess(
        domains=("calendar",),
        actions=(
            "timer_list.create_timer",
            "timer_list.cancel_timer",
            "assist_satellite.announce",
        ),
        commands=(
            "get_config",
            "get_states",
            "subscribe_entities",
            "calendar/event/subscribe",
            "calendar/event/create",
            "calendar/event/update",
            "calendar/event/delete",
            "assist_satellite/get_configuration",
            "timer_list/item/list",
        ),
    ),
)
