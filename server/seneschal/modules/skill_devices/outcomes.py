"""What `core.skill.devices` declares: its tools and what comes of them."""

from __future__ import annotations

from typing import Final

from seneschal.api import (
    MODULE_API_VERSION,
    CountFact,
    FactSpec,
    HaAccess,
    ListFact,
    Manifest,
    NumberFact,
    OutcomeSpec,
    RoomFact,
    TextFact,
    ToolSpec,
)

ID: Final = "core.skill.devices"
ADJUST: Final = "core.devices.adjust"
IT: Final = "core.devices.it"
ALL_OFF: Final = "core.devices.all_off"
UNDO: Final = "core.devices.undo"

#: What there is none of in a room is said as Home Assistant's own answer to that is.
NONE_THERE: Final = "core.ha.error.no_valid_targets"
SEVERAL: Final = "core.ha.error.several"

_WHERE: Final = {"room": "string?", "floor": "string?"}
_FAILED: Final = ("core.devices.cannot", "core.ha.denied", "core.ha.unavailable")

_WHAT = FactSpec(
    type="text",
    description="What was changed: a name, or lights, heating or fan",
    example=TextFact(value="lights"),
)
_ROOM = FactSpec(
    type="room",
    optional=True,
    description="The room, when one was named",
    example=RoomFact(area_id="study", name="Study"),
)
_FLOOR = FactSpec(
    type="text",
    optional=True,
    description="The floor, when one was named",
    example=TextFact(value="Upstairs"),
)
_PERCENT = FactSpec(
    type="count",
    optional=True,
    description="How bright or fast it is now, in percent, when that is the same for all of them",
    example=CountFact(value=40),
)
_DEGREES = FactSpec(
    type="number",
    optional=True,
    description="What the heating is set to now, when that is the same for all of it",
    example=NumberFact(value="21"),
)
_COLOUR = FactSpec(
    type="text",
    optional=True,
    description="The colour it was given",
    example=TextFact(value="red"),
)
_THINGS = FactSpec(
    type="list",
    description="How many lights and fans, and whether something plays",
    example=ListFact(items=("3 lights", "one fan")),
)
_KIND = FactSpec(
    type="text",
    description="Whether that is a light, climate, which is heating, or a fan",
    example=TextFact(value="light"),
)
_PLACE = {"room": _ROOM, "floor": _FLOOR}


def _changed(key: str, description: str, **more: FactSpec) -> OutcomeSpec:
    facts = {"what": _WHAT, **_PLACE, **more}
    return OutcomeSpec(key=f"core.devices.{key}", description=description, facts=facts)


MANIFEST: Final = Manifest(
    id=ID,
    version="0.1.0",
    api=MODULE_API_VERSION,
    kinds=("skill",),
    tools=(
        ToolSpec(
            id=ADJUST,
            arguments={
                # Which way: `brighter`, `dimmer`, `warmer`, `cooler`, `faster` or `slower`; or
                # `up` or `down`, which depends on what it is.
                "way": "string?",
                # `bit`, `lot`, or `most` for as far as it goes.
                "amount": "string?",
                # `light`, `climate` or `fan`; else a name, else `it`, or `more` of the last change.
                "kind": "string?",
                "name": "string?",
                "it": "string?",
                "more": "string?",
                # Somebody says how it is, not what to do: "it's too dark in here".
                "complaint": "string?",
                **_WHERE,
            },
            outcomes=(
                *(
                    f"core.devices.{way}"
                    for way in ("brighter", "dimmer", "warmer", "cooler", "faster", "slower")
                ),
                "core.devices.limit",
                "core.devices.on",
                "core.devices.nothing_on",
                *_FAILED,
                "core.devices.cannot.off",
                "core.devices.cannot.range",
                "core.ask.room",
                NONE_THERE,
                SEVERAL,
            ),
            description="Make lights brighter, dimmer, warmer or cooler, heating warmer or cooler, "
            "and fans faster or slower than they are",
            shared=True,
            delegates=True,
        ),
        ToolSpec(
            id=IT,
            arguments={
                # `on` or `off`, or one of the others.
                "power": "string?",
                "percent": "integer?",
                "degrees": "integer?",
                "colour": "string?",
            },
            outcomes=(
                "core.devices.set",
                "core.devices.off",
                "core.devices.on",
                *_FAILED,
                "core.devices.cannot.off",
                "core.devices.cannot.range",
            ),
            description="Turn what was just spoken of off or on, or give it a value or a colour",
            shared=True,
            delegates=True,
        ),
        ToolSpec(
            id=ALL_OFF,
            arguments={**_WHERE, "home": "string?", "sure": "string?"},
            outcomes=(
                "core.devices.all_off",
                "core.devices.which_all",
                "core.devices.nothing_on",
                *_FAILED,
                "core.ask.room",
            ),
            description="Turn off the lights and fans of a room, a floor or the home, and pause "
            "what plays there",
            shared=True,
            delegates=True,
        ),
        ToolSpec(
            id=UNDO,
            outcomes=("core.devices.undone", *_FAILED),
            description="Put lights, heating and fans back as they were before the last change",
            shared=True,
            delegates=True,
        ),
    ),
    outcomes=(
        _changed("brighter", "Lights were made brighter", percent=_PERCENT),
        _changed("dimmer", "Lights were made dimmer", percent=_PERCENT),
        _changed(
            "warmer",
            "Heating was set higher, or lights were given a warmer white",
            kind=_KIND,
            degrees=_DEGREES,
        ),
        _changed(
            "cooler",
            "Heating was set lower, or lights were given a cooler white",
            kind=_KIND,
            degrees=_DEGREES,
        ),
        _changed("faster", "A fan was made faster", percent=_PERCENT),
        _changed("slower", "A fan was made slower", percent=_PERCENT),
        _changed(
            "limit",
            "It is at its most or its least already",
            percent=_PERCENT,
            degrees=_DEGREES,
        ),
        _changed(
            "set",
            "What was just spoken of was given a value or a colour",
            percent=_PERCENT,
            degrees=_DEGREES,
            colour=_COLOUR,
        ),
        _changed("off", "What was just spoken of was turned off"),
        _changed("on", "It was turned on"),
        OutcomeSpec(
            key="core.devices.nothing_on",
            facts={"what": _WHAT.model_copy(update={"optional": True}), **_PLACE},
            description="There is nothing on to change, or to turn off. Without `what`, when "
            "everything was to be turned off",
        ),
        OutcomeSpec(
            key="core.devices.all_off",
            facts={"things": _THINGS, **_PLACE},
            description="Everything in a room, on a floor or at home was turned off",
        ),
        OutcomeSpec(
            key="core.devices.which_all",
            facts={"things": _THINGS},
            description="Asks before everything at home is turned off",
        ),
        _changed("undone", "The last change was taken back"),
        _changed("cannot", "It cannot be changed so, such as a light without brightness"),
        _changed("cannot.off", "The heating is off, so it has no temperature to change"),
        _changed("cannot.range", "The heating follows a range of temperatures, not one"),
    ),
    ha=HaAccess(
        domains=("light", "climate", "fan", "media_player"),
        actions=(
            "light.turn_on",
            "light.turn_off",
            "climate.set_temperature",
            "fan.set_percentage",
            "fan.turn_on",
            "fan.turn_off",
            "media_player.media_pause",
            "media_player.turn_off",
        ),
        commands=("call_service", "get_states", "config/entity_registry/get_entries"),
    ),
)
