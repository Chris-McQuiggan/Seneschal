"""What `core.skill.calls` can come to, with the facts each line may use."""

from __future__ import annotations

from seneschal.api import FactSpec, ListFact, OutcomeSpec, TextFact


def _text(example: str, description: str, *, optional: bool = False) -> FactSpec:
    return FactSpec(
        type="text", example=TextFact(value=example), description=description, optional=optional
    )


def _room(description: str, *, optional: bool = False) -> FactSpec:
    return FactSpec(type="room", description=description, optional=optional)


def _rooms(description: str, *, optional: bool = False) -> FactSpec:
    example = ListFact(items=("Kitchen", "Study"))
    return FactSpec(type="list", example=example, description=description, optional=optional)


_FROM = {
    "person": _text("Sam", "Who it is from, if that is known", optional=True),
    "room": _room("The room it is from, if that is known", optional=True),
    "to": _text("Alex", "Whom it is for, if somebody was named", optional=True),
}
_THERE = _room("The room or floor; missing when it was for everyone", optional=True)
_HERE = _room("Where help is needed, if that is known", optional=True)

MESSAGES = (
    OutcomeSpec(
        key="core.calls.message",
        description="Said in the room a message is for",
        facts={"message": _text("dinner's ready", "The message"), **_FROM},
    ),
    OutcomeSpec(
        key="core.calls.question",
        description="Asked in the room a question is for, which then listens",
        facts={
            "question": _text("if you want tea", "The question"),
            "about": _text(
                "if you want tea",
                "The question again when it fits after “would like to know”; missing when it was "
                "put as a question",
                optional=True,
            ),
            **_FROM,
        },
    ),
    OutcomeSpec(
        key="core.calls.told",
        description="A message is being said elsewhere",
        facts={
            "room": _THERE,
            "rooms": _rooms("The rooms, when several were named", optional=True),
            "quiet": _rooms("Rooms left out because it is their quiet time", optional=True),
        },
    ),
    OutcomeSpec(
        key="core.calls.missed",
        description="Later: some of several rooms could not be told a message",
        facts={"rooms": _rooms("Those that were not")},
    ),
    OutcomeSpec(
        key="core.calls.what",
        description="Asks what to say there",
        facts={"room": _THERE},
    ),
    OutcomeSpec(
        key="core.calls.what.instead",
        description="Asked to call a room, which cannot be done: asks what to say there instead",
        facts={"room": _THERE},
    ),
    OutcomeSpec(
        key="core.calls.where",
        description="A message is for somebody, and nobody knows in which room they are: asks "
        "whether to say it in every room or in one",
    ),
    OutcomeSpec(
        key="core.calls.which_room",
        description="A question can be put to one room at a time: asks which",
    ),
    OutcomeSpec(
        key="core.calls.asking",
        description="A question is being asked in another room",
        facts={"room": _room("The room asked")},
    ),
    OutcomeSpec(
        key="core.calls.asked",
        description="Later: the answer to a question asked in another room",
        facts={
            "room": _room("The room asked"),
            "answer": _text("yes please", "The answer, as it was heard"),
        },
    ),
    OutcomeSpec(
        key="core.calls.no_answer",
        description="Later: nobody answered a question",
        facts={"room": _room("The room asked")},
    ),
    OutcomeSpec(
        key="core.calls.quiet",
        description="It is the room's quiet time, so nothing was said there",
        facts={
            "room": _THERE,
            "until": FactSpec(
                type="instant", optional=True, description="When the quiet time ends"
            ),
        },
    ),
    OutcomeSpec(
        key="core.calls.error.here",
        description="The room or floor is the one the person is in, with no other satellite",
        facts={"room": _room("The room or floor")},
    ),
    OutcomeSpec(
        key="core.calls.error.busy",
        description="The room's satellite was already saying something else",
        facts={"room": _THERE},
    ),
    OutcomeSpec(
        key="core.calls.error.cannot_ask",
        description="The room's satellite can say a message but not listen for an answer, as those "
        "of Home Assistant's Wyoming integration",
        facts={"room": _room("The room")},
    ),
    OutcomeSpec(
        key="core.calls.error.unavailable",
        description="The room has no satellite that can speak now",
        facts={"room": _THERE},
    ),
    OutcomeSpec(
        key="core.calls.error.no_phone",
        description="Asked to call somebody, which cannot be done",
    ),
)

ALERT = (
    OutcomeSpec(
        key="core.calls.need",
        description="Someone may need help: asks whether to tell the household",
    ),
    OutcomeSpec(
        key="core.calls.alerting",
        description="Help was asked for: the household is told in ten seconds unless it is "
        "cancelled, or at once when it was confirmed. Must say to ring the emergency services from "
        "a phone if anyone is in danger, and that “cancel” stops it",
    ),
    OutcomeSpec(
        key="core.calls.alerting_fire",
        description="A fire was reported: as for help. Must say to get out, to ring the fire "
        "service from outside, and that “cancel” stops it",
    ),
    OutcomeSpec(
        key="core.calls.help",
        description="Said on every other satellite: help is needed",
        facts={
            "room": _HERE,
            "person": _text("Sam", "Who needs it, if that is known", optional=True),
        },
    ),
    OutcomeSpec(
        key="core.calls.fire",
        description="Said on every other satellite: there is a fire. Must say to get out, and to "
        "ring the fire service from outside; never to go and look",
        facts={"room": _room("Where the fire is, if that was said", optional=True)},
    ),
    OutcomeSpec(
        key="core.calls.alerted",
        description="Later, where help was asked for: the household has been told",
        facts={"failed": _rooms("Rooms and devices that could not be told", optional=True)},
    ),
    OutcomeSpec(
        key="core.calls.alert_failed",
        description="Nobody could be told that help is needed. Must say to ring from a phone",
    ),
    OutcomeSpec(
        key="core.calls.alert_cancelled",
        description="The alert was cancelled before anyone was told",
    ),
    OutcomeSpec(
        key="core.calls.stood_down",
        description="Everyone who was told is being told that it was a false alarm",
    ),
    OutcomeSpec(
        key="core.calls.false_alarm",
        description="Said on every satellite after an alert: nobody needs help",
        facts={"room": _HERE},
    ),
    OutcomeSpec(
        key="core.calls.emergency_number",
        description="Someone asked to call the emergency services, which Seneschal never does. "
        "Must say so, and to ring from a phone",
    ),
)
