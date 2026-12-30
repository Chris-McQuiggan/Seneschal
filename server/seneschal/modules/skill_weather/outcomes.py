"""What `core.skill.weather` declares: its tools and what comes of them."""

from __future__ import annotations

from typing import Final

from seneschal.api import (
    MODULE_API_VERSION,
    DateFact,
    FactSpec,
    HaAccess,
    ListFact,
    Manifest,
    OutcomeSpec,
    TextFact,
    ToolSpec,
    WeatherFact,
    WeatherItem,
    WeatherSpell,
)

#: What people ask to be told: a number, or how much rain there will be.
MEASURES: Final = ("temperature", "low", "high", "wind", "humidity", "rain", "snow", "uv")
#: How warm it is, by the most that each word stands for in °C.
FEELS: Final = ((0.0, "freezing"), (8.0, "cold"), (14.0, "cool"), (20.0, "mild"), (27.0, "warm"))
HOT: Final = "hot"

_RAIN = WeatherSpell(what="rain", amount="light")
_DAY = WeatherItem(iso="2027-01-07", sky="cloudy", low=4, high=11, spells=(_RAIN,))
_WHEN: Final = {
    "day": "string?",
    "part": "string?",
    "hour": "integer?",
    "minute": "integer?",
    "half": "string?",
    "ahead": "integer?",
    "within": "integer?",
    "date": "integer?",
    "month": "integer?",
}


def _weather(description: str, *items: WeatherItem, optional: bool = False) -> FactSpec:
    example = WeatherFact(items=items or (_DAY,))
    return FactSpec(type="weather", description=description, example=example, optional=optional)


def _what(values: str, example: str) -> FactSpec:
    return FactSpec(type="text", description=values, example=TextFact(value=example))


_FEELS = FactSpec(
    type="text",
    optional=True,
    example=TextFact(value="cool"),
    description="How warm it is: freezing, cold, cool, mild, warm or hot",
)
_ASKED = _what(
    "What was asked about: rain, umbrella, dry, snow, hail, storm, wind, frost, sun, clear, fog, "
    "coat or suncream",
    "rain",
)
_COMES = _what("What was asked about: rain, snow, hail, storm, wind, frost, sun or fog", "rain")
_NOW = WeatherItem(sky="cloudy", degrees=8)
_SUN = FactSpec(type="instant", description="When")
_PLACE = FactSpec(
    type="text",
    optional=True,
    example=TextFact(value="Leeds"),
    description="The place, unless it is home",
)
_UNTIL = FactSpec(
    type="date", example=DateFact(iso="2027-01-12"), description="The last day of the forecast"
)
_ANSWERS = (
    "core.weather.yes",
    "core.weather.yes.now",
    "core.weather.perhaps",
    "core.weather.no",
    "core.weather.no.now",
)
_NOT_KNOWN = (
    "core.weather.too_far",
    "core.weather.unknown_place",
    "core.weather.unknown",
    "core.weather.unavailable",
)


def _answer(key: str, description: str, **more: FactSpec) -> OutcomeSpec:
    now = key.endswith(".now")
    rain = _NOW if now else _DAY.model_copy(update={"sky": None, "low": None, "high": None})
    return OutcomeSpec(
        key=key,
        description=description,
        facts={
            "what": _ASKED,
            "reason": _weather("What it goes by", rain),
            "weather": _weather("All that is known of that time", _NOW if now else _DAY),
            "feels": _FEELS,
            **more,
        },
    )


OUTCOMES: Final = (
    OutcomeSpec(
        key="core.weather.now",
        description="What it is like now",
        facts={
            "now": _weather("What it is like now", _NOW),
            "later": _weather(
                "What is different later in the day; late in the evening, the night and tomorrow. "
                "Missing when the service has no forecast",
                WeatherItem(iso="2027-01-06", rest=True, low=4, spells=(_RAIN,)),
                optional=True,
            ),
            "feels": _FEELS,
        },
    ),
    OutcomeSpec(
        key="core.weather.day",
        description="What it will be like on a day, in a part of one or at a time",
        facts={"weather": _weather("What it will be like"), "feels": _FEELS},
    ),
    OutcomeSpec(
        key="core.weather.days",
        description="What several days will be like",
        facts={
            "weather": FactSpec(
                type="weather",
                description="What they will be like",
                example=WeatherFact(
                    span="weekend",
                    items=(
                        _DAY.model_copy(update={"iso": "2027-01-09"}),
                        WeatherItem(iso="2027-01-10", sky="sunny", low=2, high=9),
                    ),
                ),
            ),
            "feels": _FEELS,
        },
    ),
    _answer("core.weather.yes", "There will be what was asked about, or it is needed"),
    _answer(
        "core.weather.yes.now",
        "There is what was asked about, at the moment",
        until=FactSpec(
            type="instant", optional=True, description="When it stops, if that is known"
        ),
    ),
    _answer("core.weather.perhaps", "There may be what was asked about, or it may be needed"),
    _answer("core.weather.no", "There will be none of what was asked about, or no need for it"),
    _answer("core.weather.no.now", "There is none of what was asked about, at the moment"),
    OutcomeSpec(
        key="core.weather.starts",
        description="When there will be rain, sunshine or the like next",
        facts={"what": _COMES, "weather": _weather("What there will be, and when")},
    ),
    OutcomeSpec(
        key="core.weather.stops",
        description="When it stops raining or the like",
        facts={"what": _COMES, "at": _SUN, "place": _PLACE},
    ),
    OutcomeSpec(
        key="core.weather.stops.none",
        description="Asked when it stops, but there is none of it now",
        facts={"what": _COMES, "weather": _weather("What it is like now", _NOW)},
    ),
    OutcomeSpec(
        key="core.weather.not_in_sight",
        description="There is none of it as far as the forecast goes",
        facts={
            "what": _COMES,
            "weather": _weather(
                "That there is none of it, and until when",
                WeatherItem(
                    iso="2027-01-06",
                    last="2027-01-12",
                    spells=(WeatherSpell(what="rain", amount="none"),),
                ),
            ),
            "until": _UNTIL,
        },
    ),
    OutcomeSpec(
        key="core.weather.not_in_sight.end",
        description="It does not stop as far as the forecast goes",
        facts={
            "what": _COMES,
            "until": _UNTIL.model_copy(update={"description": "The day until which it goes on"}),
            "place": _PLACE,
        },
    ),
    OutcomeSpec(
        key="core.weather.measured",
        description="How warm, windy or humid it is, or how much rain there will be",
        facts={
            "what": _what(f"What was asked for: {', '.join(MEASURES)}", "low"),
            "weather": _weather(
                "The number, and when", WeatherItem(iso="2027-01-06", part="night", low=-2)
            ),
            "feels": _FEELS,
        },
    ),
    OutcomeSpec(
        key="core.weather.sunrise",
        description="When the sun rises next",
        facts={
            "at": _SUN,
            "light": FactSpec(
                type="instant",
                optional=True,
                description="When it gets light, if that was asked",
            ),
        },
    ),
    OutcomeSpec(
        key="core.weather.sunset",
        description="When the sun sets next",
        facts={
            "at": _SUN,
            "dark": FactSpec(
                type="instant", optional=True, description="When it is dark, if that was asked"
            ),
        },
    ),
    OutcomeSpec(
        key="core.weather.too_far",
        description="The forecast does not go that far",
        facts={"until": _UNTIL},
    ),
    OutcomeSpec(
        key="core.weather.unknown_place",
        description="There is no weather for that place",
        facts={
            "place": FactSpec(type="text", example=TextFact(value="Leeds")),
            "places": FactSpec(
                type="list",
                optional=True,
                example=ListFact(items=("York", "Hull")),
                description="Those that there is weather for beside home",
            ),
        },
    ),
    OutcomeSpec(
        key="core.weather.unknown", description="The forecast does not have what was asked for"
    ),
    OutcomeSpec(key="core.weather.unavailable", description="The weather service does not answer"),
)

TOOLS: Final = (
    ToolSpec(
        id="core.weather.report",
        #: `again`: it is about what was asked before, at another time or for another place.
        #: `known`: it is for a place that there is a forecast for, and not for a room.
        arguments={**_WHEN, "place": "string?", "again": "string?", "known": "string?"},
        outcomes=(
            "core.weather.now",
            "core.weather.day",
            "core.weather.days",
            *_ANSWERS,
            "core.weather.measured",
            *_NOT_KNOWN,
        ),
        description="Say what the weather is like, or will be",
        read_only=True,
    ),
    ToolSpec(
        id="core.weather.expect",
        #: `whole`: for all of that time.
        arguments={**_WHEN, "what": "string", "whole": "string?", "place": "string?"},
        outcomes=(*_ANSWERS, "core.weather.day", *_NOT_KNOWN),
        description="Say whether it will rain, snow, freeze or be windy, or whether an umbrella, a "
        "coat or sun cream is needed",
        read_only=True,
    ),
    ToolSpec(
        id="core.weather.when",
        arguments={"what": "string", "stops": "string?", "place": "string?"},
        outcomes=(
            "core.weather.starts",
            "core.weather.stops",
            "core.weather.stops.none",
            "core.weather.not_in_sight",
            "core.weather.not_in_sight.end",
            "core.weather.perhaps",
            *_NOT_KNOWN,
        ),
        description="Say when it will rain, or when it stops",
        read_only=True,
    ),
    ToolSpec(
        id="core.weather.measure",
        #: `again`: it is only about the weather after another question about it. `known`: as above.
        arguments={
            **_WHEN,
            "what": "string",
            "place": "string?",
            "again": "string?",
            "known": "string?",
        },
        outcomes=("core.weather.measured", *_NOT_KNOWN),
        description="Say how warm, windy or humid it is outside, or how much rain there will be",
        read_only=True,
    ),
    ToolSpec(
        id="core.weather.sun",
        arguments={"what": "string", "light": "string?", "day": "string?"},
        outcomes=("core.weather.sunrise", "core.weather.sunset", "core.weather.unknown"),
        description="Say when the sun rises or sets",
        read_only=True,
    ),
)

MANIFEST: Final = Manifest(
    id="core.skill.weather",
    version="0.1.0",
    api=MODULE_API_VERSION,
    kinds=("skill",),
    tools=TOOLS,
    outcomes=OUTCOMES,
    ha=HaAccess(
        domains=("weather",),
        actions=("weather.get_forecasts",),
        commands=("get_states", "config/entity_registry/get_entries"),
    ),
)
