"""What `core.skill.timers` takes and can come to, with the facts each line may use."""

from __future__ import annotations

from seneschal.api import (
    CountFact,
    DurationFact,
    FactSpec,
    ListFact,
    OutcomeSpec,
    TextFact,
    TimerItem,
    TimersFact,
    ToolSpec,
)

#: The arguments that say how long.
_LENGTH = dict.fromkeys(("hours", "minutes", "seconds"), "integer?")
#: Where a timer rings beside its own satellite.
_WHERE = dict.fromkeys(("ring", "also", "floor", "storey", "nowhere"), "string?")
#: Which timer: by its name, how long it was started for, its room, or as the newest; `it`, for the
#: one spoken of last, `nth`, of several, and `other`, for the one beside those; `any`, for one that
#: is left open; `every`, for `all` of them or those nearest; `maybe`, when what is named may be no
#: timer; and `timer`, the IDs of those chosen when it was asked which.
_WHICH: dict[str, object] = {
    **dict.fromkeys(("of_hours", "of_minutes", "of_seconds", "nth"), "integer?"),
    **dict.fromkeys(
        ("name", "room", "newest", "it", "other", "any", "every", "maybe", "timer"), "string?"
    ),
}
_NOT_DONE = (
    "core.timer.not_found",
    "core.timer.over",
    "core.timer.which",
    "core.timer.which_alike",
    "core.timer.alike",
)

TOOLS = (
    ToolSpec(
        id="core.timers.start",
        arguments={
            **_LENGTH,
            # The answer to how long, as it was said; and `the`, for "start the timer", which may
            # be one that is paused.
            **dict.fromkeys(("length", "name", "room", "the"), "string?"),
            **_WHERE,
        },
        outcomes=(
            "core.ha.done.timer_started",
            "core.ha.done.timer_resumed",
            "core.timer.started",
            "core.timer.started_ringing",
            "core.timer.how_long",
            "core.timer.no_timer_list",
            "core.timer.failed",
            "core.ask.room",
            "core.room.unknown",
        ),
        description="Start a timer, in another room too, and ring it in others",
        delegates=True,
    ),
    ToolSpec(
        id="core.timers.cancel",
        arguments=_WHICH,
        outcomes=(
            "core.ha.done.timer_cancelled",
            "core.timer.cancel_alike",
            "core.timer.silenced",
            *_NOT_DONE,
        ),
        description="Cancel a timer or all of them, or take back what was just done to one",
        shared=True,
        delegates=True,
    ),
    ToolSpec(
        id="core.timers.pause",
        arguments=_WHICH,
        outcomes=("core.ha.done.timer_paused", *_NOT_DONE),
        description="Pause a timer or all of them",
        shared=True,
        delegates=True,
    ),
    ToolSpec(
        id="core.timers.resume",
        arguments=_WHICH,
        outcomes=("core.ha.done.timer_resumed", *_NOT_DONE),
        description="Let a paused timer go on",
        shared=True,
        delegates=True,
    ),
    ToolSpec(
        id="core.timers.change",
        arguments={
            "way": "string",
            **_LENGTH,
            **_WHICH,
            "number": "integer?",
            **dict.fromkeys(("length", "bare"), "string?"),
        },
        outcomes=(
            "core.ha.done.timer_changed",
            "core.ha.done.timer_started",
            "core.ha.done.timer_resumed",
            "core.timer.started",
            "core.timer.started_ringing",
            "core.timer.snoozed",
            "core.timer.how_much",
            "core.timer.too_much",
            "core.timer.failed",
            *_NOT_DONE,
        ),
        description="Give a timer more time or less, start it anew, for another length too, or "
        "have one that rang ring again later",
        shared=True,
        delegates=True,
    ),
    ToolSpec(
        id="core.timers.left",
        arguments={**_WHICH, "bare": "string?"},
        outcomes=(
            "core.ha.query_answer.timer",
            "core.timer.left",
            "core.timer.not_found",
            "core.timer.over",
        ),
        description="Say which timers are running, and how long is left",
        shared=True,
        delegates=True,
    ),
    ToolSpec(
        id="core.timers.ring",
        arguments={**dict.fromkeys(("name", "it", "change", "timer"), "string?"), **_WHERE},
        outcomes=(
            "core.timer.ringing_changed",
            "core.timer.rings_here",
            "core.room.unknown",
            *_NOT_DONE,
        ),
        description="Ring a running timer in other rooms too, or no longer",
    ),
    ToolSpec(
        id="core.timers.silence",
        arguments={"name": "string?"},
        outcomes=("core.timer.silenced",),
        description="Stop a timer that rings in several rooms",
        silences=True,
    ),
)


def _duration(ms: int, description: str, *, optional: bool = False) -> FactSpec:
    return FactSpec(
        type="duration", example=DurationFact(ms=ms), description=description, optional=optional
    )


def _rooms(description: str) -> FactSpec:
    return FactSpec(
        type="list",
        optional=True,
        example=ListFact(items=("Study", "Hall")),
        description=description,
    )


def _timers(description: str, *, optional: bool = False) -> FactSpec:
    example = TimersFact(
        items=(
            TimerItem(name="pasta", length_ms=600_000, left_ms=240_000),
            TimerItem(length_ms=900_000, left_ms=480_000, room="Kitchen"),
        )
    )
    return FactSpec(type="timers", example=example, description=description, optional=optional)


_ROOM = FactSpec(type="room", description="The room the timer is in")
_NAME = FactSpec(
    type="text",
    optional=True,
    example=TextFact(value="pasta"),
    description="Its name, when it was given one",
)
_LONG = _duration(600_000, "How long it runs")
_RINGS = {
    "rings": _rooms("The other rooms it rings in; missing when there are none"),
    "everywhere": FactSpec(
        type="count",
        optional=True,
        description="There when it rings in every other room that can; how many",
    ),
    "silent": _rooms(
        "Rooms it was to ring in, and will not: nothing there can now, or it is their quiet time"
    ),
}

OUTCOMES = (
    OutcomeSpec(
        key="core.timer.started",
        description="A timer was started in a room the request named",
        facts={"duration": _LONG, "name": _NAME, "room": _ROOM},
    ),
    OutcomeSpec(
        key="core.timer.started_ringing",
        description="A timer was started that rings in other rooms too",
        facts={"duration": _LONG, "name": _NAME, "room": _ROOM, **_RINGS},
    ),
    OutcomeSpec(
        key="core.timer.snoozed",
        description="What rang, a timer or an alarm, will ring again",
        facts={"duration": _LONG, "name": _NAME},
    ),
    OutcomeSpec(
        key="core.timer.how_long",
        description="Asks how long a new timer is to run",
        facts={"name": _NAME},
    ),
    OutcomeSpec(
        key="core.timer.how_much",
        description="Asks how much time to give a timer, or to take off it",
        facts={
            "less": FactSpec(type="count", optional=True, description="There when it is to be less")
        },
    ),
    OutcomeSpec(
        key="core.timer.too_much",
        description="More was to be taken off a timer than it has left",
        facts={"left": _duration(240_000, "What it has left"), "name": _NAME},
    ),
    OutcomeSpec(
        key="core.timer.left",
        description="What is left of several timers, or which ones are running",
        facts={
            "timers": _timers("The timers, the nearest first"),
            "count": FactSpec(
                type="count", example=CountFact(value=2), description="How many they are"
            ),
        },
    ),
    OutcomeSpec(
        key="core.timer.which",
        description="Several timers fit: asks which",
        facts={"timers": _timers("Those that fit")},
    ),
    OutcomeSpec(
        key="core.timer.alike",
        description="Nothing tells a timer from others, and its list cannot be asked for one of "
        "them: it is left alone",
        facts={"timers": _timers("Those that fit")},
    ),
    OutcomeSpec(
        key="core.timer.which_alike",
        description="Several timers fit, and nothing tells them apart: asks whether all of them "
        "are meant, or only the first",
        facts={"timers": _timers("Those that fit")},
    ),
    OutcomeSpec(
        key="core.timer.cancel_alike",
        description="A timer is to be cancelled that nothing tells from others: asks whether to "
        "cancel all of them, or only the first",
        facts={"timers": _timers("Those that fit")},
    ),
    OutcomeSpec(
        key="core.timer.not_found",
        description="No such timer is running",
        facts={
            "name": _NAME.model_copy(update={"description": "The name that was said, if any"}),
            "duration": _duration(600_000, "The length that was said, if any", optional=True),
            "timers": _timers("Those that are running; missing when none is", optional=True),
        },
    ),
    OutcomeSpec(
        key="core.timer.over",
        description="The timer that is asked about has rung already",
        facts={"ago": _duration(120_000, "How long ago"), "name": _NAME},
    ),
    OutcomeSpec(
        key="core.timer.ringing_changed",
        description="Where a running timer rings was changed; without `rings` it rings only where "
        "it is",
        facts={"name": _NAME, **_RINGS},
    ),
    OutcomeSpec(
        key="core.timer.rings_here",
        description="A running timer was to ring where it was asked for, and does",
        facts={"name": _NAME},
    ),
    OutcomeSpec(
        key="core.timer.finished",
        description="Said in each other room a timer rings in",
        facts={
            "duration": _LONG,
            "name": _NAME,
            "room": FactSpec(type="room", optional=True, description="The room the timer is in"),
        },
    ),
    OutcomeSpec(key="core.timer.silenced", description="A timer that rang was stopped"),
    OutcomeSpec(
        key="core.timer.no_timer_list",
        description="The room named has no satellite that can hold timers",
        facts={"room": _ROOM},
    ),
    OutcomeSpec(
        key="core.timer.failed",
        description="Home Assistant could not start the timer",
        facts={"room": _ROOM},
    ),
)
