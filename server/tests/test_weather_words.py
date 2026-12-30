"""The weather in words (`seneschal.api.weather`)."""

from __future__ import annotations

import pytest
from whenever import ZonedDateTime

from seneschal.api import WeatherFact, WeatherItem, WeatherSpell, formatting

ZONE = "Europe/London"
#: A Wednesday, at 10:20.
NOW = ZonedDateTime(2027, 1, 6, 10, 20, tz=ZONE).to_instant()
TODAY, TOMORROW = "2027-01-06", "2027-01-07"
FRIDAY, SATURDAY, SUNDAY = "2027-01-08", "2027-01-09", "2027-01-10"


def ms(day: int, hour: int) -> int:
    at = ZonedDateTime(2027, 1, day, hour, tz=ZONE).to_instant()
    return at.timestamp(unit="millisecond")


def said(item: WeatherItem | WeatherFact, spec: str | None = None) -> str:
    fact = item if isinstance(item, WeatherFact) else WeatherFact(items=(item,))
    return formatting.fact(fact, ZONE, NOW, spec)


RAIN = WeatherSpell(what="rain", amount="light", from_ms=ms(6, 15), until_ms=ms(6, 19))


@pytest.mark.parametrize(
    ("item", "like", "expect", "when"),
    [
        pytest.param(
            WeatherItem(sky="cloudy", degrees=8),
            "cloudy and 8 degrees",
            "clouds and 8 degrees",
            "at the moment",
            id="now",
        ),
        pytest.param(
            WeatherItem(sky="rainy", degrees=-1),
            "raining and minus 1 degree",
            "rain and minus 1 degree",
            "at the moment",
            id="raining",
        ),
        pytest.param(
            WeatherItem(sky="sunny", dark=True, degrees=-12),
            "clear and minus 12 degrees",
            "clear skies and minus 12 degrees",
            "at the moment",
            id="after dark",
        ),
        pytest.param(
            WeatherItem(iso=TODAY, at_ms=ms(6, 17), sky="rainy", degrees=6),
            "raining and 6 degrees",
            "rain at 5 pm and 6 degrees",
            "at 5 pm",
            id="at five",
        ),
        pytest.param(
            WeatherItem(iso=TOMORROW, sky="cloudy", mostly=True, low=4, high=11, spells=(RAIN,)),
            "mostly cloudy, between 4 and 11 degrees, with light rain from 3 pm until 7 pm",
            "clouds tomorrow, with light rain from 3 pm until 7 pm and temperatures between"
            " 4 and 11 degrees",
            "tomorrow",
            id="a day",
        ),
        pytest.param(
            WeatherItem(iso=FRIDAY, part="evening", sky="sunny", dark=True, low=-3, high=-2),
            "clear, around minus 2 degrees",
            "clear skies on Friday evening, with temperatures around minus 2 degrees",
            "on Friday evening",
            id="an evening",
        ),
        pytest.param(
            WeatherItem(iso=TODAY, part="night", low=-2),
            "down to minus 2 degrees",
            "a low of minus 2 degrees tonight",
            "tonight",
            id="how cold",
        ),
        pytest.param(
            WeatherItem(iso=TODAY, part="afternoon", high=1),
            "up to 1 degree",
            "a high of 1 degree this afternoon",
            "this afternoon",
            id="how warm",
        ),
        pytest.param(
            WeatherItem(iso=TODAY, rest=True, spells=(RAIN,), low=4),
            "down to 4 degrees, with light rain from 3 pm until 7 pm",
            "light rain from 3 pm until 7 pm, with a low of 4 degrees",
            "today",
            id="what changes",
        ),
        pytest.param(
            WeatherItem(iso=TODAY, rest=True),
            "much the same",
            "much the same",
            "today",
            id="nothing changes",
        ),
        pytest.param(
            WeatherItem(iso="2027-01-15", sky="snowy", low=-4, high=0),
            "snowy, between minus 4 and 0 degrees",
            "snow on Friday the 15th of January, with temperatures between minus 4 and 0 degrees",
            "on Friday the 15th of January",
            id="a day far off",
        ),
        pytest.param(
            WeatherItem(iso=TOMORROW, wind=45, wind_unit="mph"),
            "wind up to 45 miles an hour",
            "wind up to 45 miles an hour tomorrow",
            "tomorrow",
            id="wind",
        ),
        pytest.param(
            WeatherItem(iso=TOMORROW, sky="windy", high=9, wind=1, wind_unit="m/s", uv=3),
            "windy, up to 9 degrees, with wind up to 1 metre a second and a UV index of up to 3",
            "wind up to 1 metre a second tomorrow, with a UV index of up to 3 and a high of 9"
            " degrees",
            "tomorrow",
            id="everything",
        ),
        pytest.param(
            WeatherItem(humidity=87),
            "87 percent humidity",
            "87 percent humidity",
            "at the moment",
            id="humidity",
        ),
    ],
)
def test_one_time(item: WeatherItem, like: str, expect: str, when: str) -> None:
    assert said(item) == like
    assert said(item, "expect") == expect
    assert said(item, "when") == when


@pytest.mark.parametrize(
    ("spell", "words"),
    [
        (WeatherSpell(what="rain"), "rain"),
        (WeatherSpell(what="rain", amount="heavy", until_ms=ms(7, 5)), "heavy rain until 5 am"),
        (WeatherSpell(what="snow", from_ms=ms(7, 21)), "snow from 9 pm"),
        (
            WeatherSpell(what="hail", from_ms=ms(7, 12), until_ms=ms(7, 13)),
            "hail around noon",
        ),
        (
            WeatherSpell(what="rain", lasting="on_and_off", from_ms=ms(7, 9), until_ms=ms(7, 22)),
            "rain on and off from 9 am until 10 pm",
        ),
        (WeatherSpell(what="sleet", lasting="throughout"), "sleet all day"),
        (
            WeatherSpell(what="rain", chance=40, from_ms=ms(7, 16), until_ms=ms(7, 17)),
            "a 40 percent chance of rain around 4 pm",
        ),
        (WeatherSpell(what="storm", chance=80), "an 80 percent chance of thunderstorms"),
        (WeatherSpell(what="rain", amount="trace"), "a few drops of rain"),
        (WeatherSpell(what="fog", until_ms=ms(7, 9)), "fog until 9 am"),
        (
            WeatherSpell(what="sun", from_ms=ms(7, 12), until_ms=ms(7, 15)),
            "sunshine from noon until 3 pm",
        ),
    ],
)
def test_what_there_is_and_when(spell: WeatherSpell, words: str) -> None:
    item = WeatherItem(iso=TOMORROW, low=2, high=9, spells=(spell,))
    assert said(item) == f"between 2 and 9 degrees, with {words}"
    assert said(item, "expect") == f"{words} tomorrow, with temperatures between 2 and 9 degrees"
