"""What Home Assistant understood of a request, so that a character words the reply (ADR-026).

`conversation/process` answers with Home Assistant's sentence and what changed, but not which
action it took. `conversation/agent/homeassistant/debug` recognises the same text and runs nothing:
it names the intent, with its slots and targets. The two together give an outcome per action,
such as `core.ha.done.turned_on`, with facts a response pack can use. A question's answer is only in
Home Assistant's sentence, so its outcome (`core.ha.query_answer.temperature`) carries that and what
was asked.

Only what Home Assistant's built-in sentences matched is used. An administrator's own sentences
and sentence triggers keep the reply written for them.

`result`, here, is what Home Assistant says of one sentence.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import cast

from seneschal.api import (
    CountFact,
    DurationFact,
    Fact,
    FactSpec,
    NumberFact,
    OutcomeSpec,
    TextFact,
)

#: Home Assistant's intents by the action they come to, where every use is the same action.
_ACTIONS = {
    "HassClimateSetTemperature": "temperature_set",
    "HassClimateSetFanMode": "fan_set",
    "HassFanSetSpeed": "fan_set",
    "HassLightSet": "light_set",
    "HassSetPosition": "position_set",
    "HassListAddItem": "list_added",
    "HassShoppingListAddItem": "list_added",
    "HassListCompleteItem": "list_completed",
    "HassShoppingListCompleteItem": "list_completed",
    "HassListRemoveItem": "list_removed",
    "HassMediaSearchAndPlay": "playing",
    "HassMediaPause": "paused",
    "HassMediaUnpause": "resumed",
    "HassMediaNext": "next",
    "HassMediaPrevious": "previous",
    "HassSetVolume": "volume_set",
    "HassMediaPlayerMute": "muted",
    "HassMediaPlayerUnmute": "unmuted",
    "HassVacuumStart": "cleaning",
    "HassVacuumCleanArea": "cleaning",
    "HassVacuumReturnToBase": "docked",
    "HassLawnMowerStartMowing": "mowing",
    "HassLawnMowerDock": "docked",
    "HassCancelTimer": "timer_cancelled",
    "HassCancelAllTimers": "timer_cancelled",
    "HassStartTimer": "timer_started",
    "HassPauseTimer": "timer_paused",
    "HassUnpauseTimer": "timer_resumed",
    "HassIncreaseTimer": "timer_changed",
    "HassDecreaseTimer": "timer_changed",
    "HassBroadcast": "announced",
    "HassNevermind": "never_mind",
}

#: The actions after which nothing is likely to follow, or what plays would be heard instead.
LAST = frozenset(
    {
        "playing",
        "paused",
        "resumed",
        "next",
        "previous",
        "volume_set",
        "volume_up",
        "volume_down",
        "muted",
        "unmuted",
        "never_mind",
    }
)

#: What turning on and off means for the domains where it is not on and off.
_ON_OFF = {
    "cover": ("opened", "closed"),
    "valve": ("opened", "closed"),
    "lock": ("locked", "unlocked"),
    "scene": ("activated", "turned_off"),
    "script": ("activated", "turned_off"),
    "button": ("pressed", "turned_off"),
    "input_button": ("pressed", "turned_off"),
}

#: Slots given to packs as text, by the fact's name.
_TEXTS = {
    "name": "name",
    "area": "room",
    "floor": "floor",
    "device_class": "device_class",
    "color": "color",
    "item": "item",
    "fan_mode": "fan_mode",
    "search_query": "search",
    "media_class": "media_class",
}
#: Slots given as numbers, by the fact's name.
_NUMBERS = {
    "brightness": "brightness",
    "temperature": "temperature",
    "position": "position",
    "volume_level": "volume",
    "percentage": "speed",
}


#: The slots of a length of time, in milliseconds.
_LENGTHS = {"hours": 3_600_000, "minutes": 60_000, "seconds": 1000}

_NUMBER = re.compile(r"-?\d+(?:[.,]\d+)?")


@dataclass(frozen=True)
class Understood:
    """What Home Assistant matched with sentences of its own."""

    #: Empty when it matched loosely, by a second matcher it does not report on.
    intent: str = ""
    #: The part of the sentence that names nothing Home Assistant knows; the rest matched.
    unknown: str = ""
    #: The entities it would act on.
    targets: frozenset[str] = frozenset()
    #: Those of them in the state asked about, for a question.
    matched: frozenset[str] = frozenset()
    facts: dict[str, Fact] = field(default_factory=dict[str, Fact])
    volume_step: str = ""
    #: What it would do after a while: "in ten minutes, turn off the lights".
    command: str = ""


def _mapping(value: object) -> Mapping[str, object]:
    return cast(Mapping[str, object], value) if isinstance(value, dict) else {}


def _text(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _number(value: object) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        return None
    return format(number.normalize(), "f") if number.is_finite() else None


def is_administrators(result: object) -> bool:
    """Whether an administrator wrote the sentence, for Home Assistant or as an automation's
    trigger."""
    source = _mapping(result).get("source")
    return source == "trigger" or (source == "custom" and _mapping(result).get("match") is True)


def covers(result: object, stand_ins: Collection[str] = ()) -> bool:
    """Whether one of Home Assistant's sentences accounts for every word, so that nothing is left
    for its looser matcher to pass over. It may still lack a room that nobody named, and know none
    of the `stand_ins`, which stand for a name that it does."""
    first = _mapping(result)
    if not first.get("intent"):
        return False
    unknown = _mapping(first.get("unmatched_slots")).values()
    return first.get("match") is True or all(_text(u).casefold() in stand_ins for u in unknown)


def understood(result: object) -> Understood | None:
    """What was matched; None when it was an administrator's own sentence or a trigger, whose
    reply was written for it. When only part of it matched, `unknown` is the device, room or floor
    Home Assistant does not know.

    Where none of its sentences match as a whole, Home Assistant tries a looser matcher that this
    does not cover, though never in place of an administrator's sentence. What that did is known
    only from its reply."""
    if result is None:
        return Understood()
    first = _mapping(result)
    if first.get("source") != "builtin":
        return None
    intent = _text(_mapping(first.get("intent")).get("name"))
    if not intent or first.get("match") is not True:
        unmatched = _mapping(first.get("unmatched_slots"))
        texts = (_text(unmatched.get(slot)) for slot in ("area", "floor", "name"))
        return Understood(unknown=next((t for t in texts if t), ""))
    slots, details = _mapping(first.get("slots")), _mapping(first.get("details"))
    facts: dict[str, Fact] = {}
    for slot, name in _TEXTS.items():
        if text := _text(slots.get(slot)):
            facts[name] = TextFact(value=text)
    for slot, name in _NUMBERS.items():
        # The value is a number where what was said is not ("full brightness").
        number = _number(_mapping(details.get(slot)).get("value"))
        number = _number(slots.get(slot)) if number is None else number
        if number is not None:
            facts[name] = NumberFact(value=number)
    if intent == "HassLightSet":
        # A light's temperature is how warm its white is, not degrees.
        facts.pop("temperature", None)
    if state := _text(slots.get("state")):
        facts["state"] = TextFact(value=state)
    lengths = [
        float(number) * ms
        for slot, ms in _LENGTHS.items()
        if (number := _number(_mapping(details.get(slot)).get("value"))) is not None
    ]
    if lengths:
        facts["duration"] = DurationFact(ms=round(sum(lengths)))
    command = _text(slots.get("conversation_command"))
    if command:
        facts["command"] = TextFact(value=command)
    found = _mapping(first.get("targets"))
    targets = frozenset(found)
    domains = {t.split(".", 1)[0] for t in targets}
    domain = _text(slots.get("domain")) or (domains.pop() if len(domains) == 1 else "")
    if domain:
        facts["domain"] = TextFact(value=domain)
    # Said without the minus: "down by 20" is a step of -20.
    step = _mapping(details.get("volume_step")).get("value", slots.get("volume_step"))
    return Understood(
        intent=intent,
        targets=targets,
        matched=frozenset(t for t in targets if _mapping(found[t]).get("matched") is True),
        facts=facts,
        volume_step=str(step).strip() if isinstance(step, (str, int, float)) else "",
        command=command,
    )


def action(found: Understood, changed: frozenset[str]) -> str | None:
    """The action's name in outcome keys, or None for an intent with no words of its own.
    `changed` is what Home Assistant says it changed: when that is something else entirely, it
    did not do what was recognised."""
    if changed and found.targets and not changed & found.targets:
        return None
    if found.intent in {"HassTurnOn", "HassTurnOff"}:
        domain = found.facts.get("domain")
        on, off = _ON_OFF.get(
            domain.value if isinstance(domain, TextFact) else "", ("turned_on", "turned_off")
        )
        return on if found.intent == "HassTurnOn" else off
    if found.command:
        return "later"
    if found.intent == "HassSetVolumeRelative":
        return "volume_down" if found.volume_step.startswith(("down", "-")) else "volume_up"
    return _ACTIONS.get(found.intent)


def answer(found: Understood, speech: str) -> tuple[str, dict[str, Fact]] | None:
    """The question's name in outcome keys and the facts of its answer, from Home Assistant's
    sentence, `other` when what was asked is not known; None when it gave no answer."""
    said = speech.strip().rstrip(".!")
    if not said:
        return None
    facts: dict[str, Fact] = {**found.facts, "answer": TextFact(value=said)}
    number = _NUMBER.search(said)
    match found.intent:
        case "HassClimateGetTemperature" if number is not None:
            value = _number(number.group().replace(",", "."))
            facts["temperature"] = NumberFact(value=value or number.group())
            return "temperature", facts
        case "HassGetWeather":
            return "weather", facts
        case "HassTimerStatus":
            return "timer", facts
        case "HassGetState" if "state" not in facts:
            person = all(t.startswith("person.") for t in found.targets) and found.targets
            return ("whereabouts" if person else "state"), facts
        case "HassGetState" if "name" in facts and found.targets:
            return ("yes" if found.matched else "no"), facts
        case "HassGetState" if said.isdecimal():
            facts["count"] = CountFact(value=int(said))
            return "count", facts
        case "HassGetState":
            return "check", facts
        case _:
            return "other", facts


def media_facts(response: Mapping[str, object]) -> dict[str, Fact]:
    """The title Home Assistant found and plays, whichever integration found it (Music Assistant,
    for example); what was asked for may be worded differently."""
    title = _text(_mapping(_mapping(response.get("speech_slots")).get("media")).get("title"))
    return {"media": TextFact(value=title)} if title else {}


def optional(example: Fact, description: str) -> FactSpec:
    return FactSpec(type=example.type, optional=True, example=example, description=description)


_NAME = optional(TextFact(value="reading lamp"), "The device's name, when it was named")
_ROOM = optional(TextFact(value="kitchen"), "The room, when it was named or is the speaker's")
_FLOOR = optional(TextFact(value="upstairs"), "The floor, when it was named")
_DOMAIN = optional(TextFact(value="light"), "Home Assistant's kind of device, such as `light`")
_CLASS = optional(TextFact(value="blinds"), "What was opened or closed, as it was said")
_WHERE = {"name": _NAME, "room": _ROOM, "floor": _FLOOR, "domain": _DOMAIN}
_ITEM = {
    "item": optional(TextFact(value="milk"), "The item"),
    "name": optional(TextFact(value="shopping list"), "The list, when it was named"),
}
_PLAYER = {
    "name": _NAME.model_copy(update={"example": TextFact(value="kitchen speaker")}),
    "room": _ROOM,
}
_TIMER = {
    "name": optional(TextFact(value="pizza"), "The timer's name, if any"),
    "room": optional(TextFact(value="kitchen"), "The room, when it is in another or was named"),
}
#: Of a timer that something was done to, where Seneschal knew which one it was.
_THAT_TIMER = {
    **_TIMER,
    "duration": optional(
        DurationFact(ms=600_000), "How long it was started for, when only that tells it from others"
    ),
    "count": optional(CountFact(value=3), "How many timers, when it was more than one"),
}
_LEFT = {**_THAT_TIMER, "left": optional(DurationFact(ms=240_000), "What it has left")}


def _percent(what: str) -> FactSpec:
    return optional(NumberFact(value="50"), f"{what}, in percent")


#: Each action's facts and what it is, for the Responses page.
_SPECS: dict[str, tuple[str, dict[str, FactSpec]]] = {
    "turned_on": ("Turned on lights or another device", _WHERE),
    "turned_off": ("Turned off lights or another device", _WHERE),
    "opened": ("Opening a cover or valve", {**_WHERE, "device_class": _CLASS}),
    "closed": ("Closing a cover or valve", {**_WHERE, "device_class": _CLASS}),
    "locked": ("Locking a lock", _WHERE),
    "unlocked": ("Unlocking a lock", _WHERE),
    "activated": ("Ran a scene or a script", {"name": _NAME, "domain": _DOMAIN}),
    "pressed": ("Pressed a button", {"name": _NAME}),
    "light_set": (
        "Changed a light's brightness or colour",
        {
            **_WHERE,
            "brightness": _percent("The brightness"),
            "color": optional(TextFact(value="red"), "The colour, as it was said"),
        },
    ),
    "position_set": (
        "Moved a cover to a position",
        {**_WHERE, "device_class": _CLASS, "position": _percent("The position")},
    ),
    "temperature_set": (
        "Set a thermostat",
        {
            **_WHERE,
            "temperature": optional(NumberFact(value="20"), "The temperature, in degrees"),
        },
    ),
    "fan_set": (
        "Set a fan's speed or a thermostat's fan mode",
        {
            **_WHERE,
            "speed": _percent("The speed"),
            "fan_mode": optional(TextFact(value="low"), "The fan mode"),
        },
    ),
    "list_added": ("Added to a list", _ITEM),
    "list_completed": ("Ticked off a list", _ITEM),
    "list_removed": ("Removed from a list", _ITEM),
    "playing": (
        "Started music or other media",
        {
            **_PLAYER,
            "media": optional(TextFact(value="Clair de Lune"), "The title that was found"),
            "search": optional(TextFact(value="clair de lune"), "What was asked for"),
            "media_class": optional(TextFact(value="track"), "The kind asked for, if any"),
        },
    ),
    "paused": ("Paused media", _PLAYER),
    "resumed": ("Resumed media", _PLAYER),
    "next": ("Skipped to the next track", _PLAYER),
    "previous": ("Went back a track", _PLAYER),
    "volume_set": ("Set the volume", {**_PLAYER, "volume": _percent("The volume")}),
    "volume_up": ("Turned the volume up", _PLAYER),
    "volume_down": ("Turned the volume down", _PLAYER),
    "muted": ("Muted a player", _PLAYER),
    "unmuted": ("Unmuted a player", _PLAYER),
    "cleaning": ("Started a vacuum cleaner", {"name": _NAME, "room": _ROOM}),
    "docked": ("Sent a vacuum cleaner or mower back to its dock", {"name": _NAME}),
    "mowing": ("Started a lawn mower", {"name": _NAME}),
    "later": (
        "Will do something after a while",
        {
            "duration": optional(DurationFact(ms=600_000), "How long it waits first"),
            "command": optional(
                TextFact(value="turn off the hall light"), "What it will do, as it was said"
            ),
        },
    ),
    "timer_started": (
        "Started a timer on the satellite that was asked",
        {**_TIMER, "duration": optional(DurationFact(ms=600_000), "How long it is for")},
    ),
    "timer_cancelled": ("Cancelled one timer or all of them", _THAT_TIMER),
    "timer_paused": ("Paused a timer", _LEFT),
    "timer_resumed": ("Resumed a timer", _LEFT),
    "timer_changed": (
        "Added time to a timer, or took some off",
        {
            **_LEFT,
            "added": optional(DurationFact(ms=300_000), "What was added"),
            "taken": optional(DurationFact(ms=120_000), "What was taken off"),
        },
    ),
    "announced": ("Passed on a message to the other satellites", {}),
    "never_mind": ("The speaker changed their mind", {}),
    "other": (
        "Did something it does not name, only says",
        {
            "result": FactSpec(
                type="text",
                example=TextFact(value="Brightness set"),
                description="Home Assistant's sentence, without its full stop",
            )
        },
    ),
}

ACTIONS = tuple(_SPECS)


_ANSWER = FactSpec(
    type="text",
    example=TextFact(value="The back door is open"),
    description="Home Assistant's answer, without its full stop",
)
_STATE = optional(TextFact(value="open"), "The state asked about, as it was said")


def _answer(example: str) -> FactSpec:
    return _ANSWER.model_copy(update={"example": TextFact(value=example)})


#: Each question's facts and what it is, for the Responses page.
_QUESTIONS: dict[str, tuple[str, dict[str, FactSpec]]] = {
    "temperature": (
        "How warm it is in a room, or by a thermostat",
        {
            **_WHERE,
            "answer": _answer("21 degrees"),
            "temperature": FactSpec(
                type="number", example=NumberFact(value="21"), description="In degrees"
            ),
        },
    ),
    "weather": ("What the weather is", {"answer": _answer("12 °C and raining"), "name": _NAME}),
    "timer": ("How long is left on a timer", {**_TIMER, "answer": _answer("5 minutes left")}),
    "state": ("What state one device is in", {**_WHERE, "answer": _ANSWER}),
    "whereabouts": ("Where a person is", {"answer": _answer("Alex is away"), "name": _NAME}),
    "yes": (
        "Whether one device is in a state, when it is",
        {**_WHERE, "answer": _answer("Yes"), "state": _STATE},
    ),
    "no": (
        "Whether one device is in a state, when it is not",
        {**_WHERE, "answer": _answer("No, closed"), "state": _STATE},
    ),
    "count": (
        "How many devices are in a state",
        {
            **_WHERE,
            "answer": _answer("3"),
            "count": FactSpec(type="count", example=CountFact(value=3), description="How many"),
            "state": _STATE,
        },
    ),
    "check": (
        "Whether any or all of several devices are in a state, or which are",
        {**_WHERE, "answer": _answer("Yes, the hall light"), "state": _STATE},
    ),
    "other": (
        "Another question, or one it does not name",
        {"answer": _answer("Yes, the kitchen lights")},
    ),
}

QUESTIONS = tuple(_QUESTIONS)
#: Questions Home Assistant answers as if it had done something.
ANSWERED_AS_DONE = frozenset({"HassTimerStatus"})


def answer_outcomes(shared: Mapping[str, FactSpec]) -> tuple[OutcomeSpec, ...]:
    """The outcome of each kind of question, with the facts every `core.ha.query_answer` has."""
    return tuple(
        OutcomeSpec(
            key=f"core.ha.query_answer.{name}", description=description, facts={**facts, **shared}
        )
        for name, (description, facts) in _QUESTIONS.items()
    )


def done_outcomes(shared: Mapping[str, FactSpec]) -> tuple[OutcomeSpec, ...]:
    """The outcome of each action, with the facts every `core.ha.done` has."""
    return tuple(
        OutcomeSpec(key=f"core.ha.done.{name}", description=description, facts={**facts, **shared})
        for name, (description, facts) in _SPECS.items()
    )
