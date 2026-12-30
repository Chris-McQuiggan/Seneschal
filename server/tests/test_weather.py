"""`core.skill.weather`: what it answers from each kind of forecast that weather services give
(docs/modules/skill-weather.md). How people may ask is in `test_weather_sentences.py`, and how the
weather is said in `test_weather_words.py`."""

from __future__ import annotations

import pytest
from whenever import Date, ZonedDateTime

from seneschal.api import (
    Health,
    HomeAssistantError,
    HomeAssistantUnavailable,
    InstantFact,
    ListFact,
    TextFact,
    WorldState,
)
from tests.fakes.assist import answered
from tests.fakes.house import HALL, at
from tests.fakes.weather import HOME, NOW, Asking, Hours, Row, WeatherHa, days, halves
from tests.test_several import Home, home, house

__all__ = ["home", "house"]

TODAY = Date(2027, 1, 6)

#: What people ask about each thing, for tomorrow: a Thursday.
ASKED = {
    "rain": "will it rain tomorrow",
    "umbrella": "do I need an umbrella tomorrow",
    "dry": "will it stay dry tomorrow",
    "snow": "will it snow tomorrow",
    "storm": "will it thunder tomorrow",
    "fog": "will it be foggy tomorrow",
    "wind": "will it be windy tomorrow",
    "frost": "will it freeze tomorrow",
    "sun": "will it be sunny tomorrow",
    "clear": "will the sky be clear tomorrow",
    "hail": "will it hail tomorrow",
    "coat": "do I need a coat tomorrow",
    "suncream": "do I need sun cream tomorrow",
}


async def answers(kind: str, rows: list[Row], *things: str) -> set[str]:
    """What the answer is about each of some things, from one kind of forecast."""
    ha = WeatherHa()
    ha.weather(forecasts={kind: rows})
    return {await Asking(ha).key(ASKED[thing]) for thing in things}


# Yes, perhaps or no.

#: Of an hour: what there is in it, and whether it rains.
WET_HOURS: list[tuple[Row, str]] = [
    ({}, "no"),
    ({"precipitation": 0.2}, "yes"),
    ({"precipitation": 0.1}, "perhaps"),
    ({"precipitation": 0.04}, "no"),
    ({"precipitation_probability": 50}, "yes"),
    ({"precipitation_probability": 49}, "perhaps"),
    ({"precipitation_probability": 30}, "perhaps"),
    ({"precipitation_probability": 29}, "no"),
    # An amount that is likely enough, and one that hardly is.
    ({"precipitation": 0.1, "precipitation_probability": 60}, "yes"),
    ({"precipitation": 0.0, "precipitation_probability": 40}, "perhaps"),
    ({"condition": "rainy"}, "yes"),
    ({"condition": "pouring"}, "yes"),
    ({"condition": "lightning-rainy"}, "yes"),
    ({"condition": "snowy-rainy"}, "yes"),
    ({"condition": "hail"}, "yes"),
    # A name counts for no more than the chance that is given with it, but some say none at all.
    ({"condition": "rainy", "precipitation_probability": 24}, "perhaps"),
    ({"condition": "rainy", "precipitation_probability": 50}, "yes"),
    ({"condition": "rainy", "precipitation_probability": 0}, "yes"),
    # What a name says instead does not hide the rain.
    ({"condition": "fog", "precipitation": 0.5}, "yes"),
    ({"condition": "lightning", "precipitation": 0.5}, "yes"),
    ({"condition": "fog"}, "no"),
    ({"condition": "lightning"}, "no"),
    # -99 is not known.
    ({"precipitation_probability": -99}, "no"),
]


@pytest.mark.parametrize(("hour", "rain"), WET_HOURS)
async def test_one_wet_hour_is_enough(hour: Row, rain: str) -> None:
    rows = Hours(TODAY).over(7, 14, 15, **hour).rows()
    assert await answers("hourly", rows, "rain", "umbrella") == {rain}
    dry = {"yes": "no", "no": "yes"}.get(rain, rain)
    assert await answers("hourly", rows, "dry") == {dry}


#: The same of a day, or half of one, in which a few drops are no wet day.
WET_DAYS: list[tuple[Row, str]] = [
    ({}, "no"),
    ({"precipitation": 1.0}, "yes"),
    ({"precipitation": 0.9}, "perhaps"),
    ({"precipitation": 0.2}, "perhaps"),
    ({"precipitation": 0.1}, "no"),
    ({"precipitation_probability": 50}, "yes"),
    ({"precipitation_probability": 30}, "perhaps"),
    ({"precipitation_probability": 29}, "no"),
    ({"condition": "rainy"}, "yes"),
    ({"condition": "rainy", "precipitation_probability": 24}, "perhaps"),
    ({"condition": "rainy", "precipitation_probability": 0}, "yes"),
    ({"condition": "fog", "precipitation": 3}, "yes"),
]


@pytest.mark.parametrize(("day", "rain"), WET_DAYS)
async def test_a_wet_day_and_a_wet_half(day: Row, rain: str) -> None:
    rows = days(TODAY, {}, day, {})
    assert await answers("daily", rows, "rain", "umbrella") == {rain}
    # By day, and by night.
    for n in (2, 3):
        parts = [day if n == part else {} for part in range(6)]
        assert await answers("twice_daily", halves(TODAY, *parts), "rain", "umbrella") == {rain}


#: What there is all day, the thing asked about, and the answer.
OTHERS: list[tuple[Row, str, str]] = [
    ({"condition": "snowy"}, "snow", "yes"),
    ({"condition": "snowy", "precipitation_probability": 24}, "snow", "perhaps"),
    ({"condition": "snowy-rainy"}, "snow", "yes"),
    ({"condition": "snowy"}, "rain", "no"),
    ({"condition": "snowy"}, "umbrella", "yes"),
    ({"condition": "rainy"}, "snow", "no"),
    # What falls without a name is snow when it is cold enough, and may be when it is near that.
    ({"precipitation": 2, "temperature": -2, "templow": -5}, "snow", "yes"),
    ({"precipitation": 2, "temperature": 2, "templow": -5}, "snow", "yes"),
    ({"precipitation": 2, "temperature": 2, "templow": -5}, "rain", "yes"),
    ({"precipitation": 2, "temperature": 3, "templow": 3}, "snow", "no"),
    ({"precipitation": 2, "temperature": -3, "templow": -5}, "rain", "no"),
    ({"condition": "lightning"}, "storm", "yes"),
    ({"condition": "lightning-rainy"}, "storm", "yes"),
    ({"condition": "rainy"}, "storm", "no"),
    ({"condition": "fog"}, "fog", "yes"),
    ({"condition": "cloudy"}, "fog", "no"),
    ({"wind_speed": 38}, "wind", "yes"),
    ({"wind_speed": 29}, "wind", "perhaps"),
    ({"wind_speed": 28}, "wind", "no"),
    # A service that has no wind may still have a word for it.
    ({"wind_speed": None, "condition": "windy"}, "wind", "yes"),
    ({"wind_speed": None}, "wind", "unknown"),
    ({"temperature": 0, "templow": 0}, "frost", "yes"),
    ({"temperature": 3, "templow": 3}, "frost", "perhaps"),
    ({"temperature": 4, "templow": 4}, "frost", "no"),
    ({"condition": "sunny"}, "sun", "yes"),
    ({"condition": "partlycloudy"}, "sun", "yes"),
    ({"condition": "cloudy"}, "sun", "no"),
    ({"condition": None}, "sun", "unknown"),
    ({"condition": "clear-night"}, "clear", "yes"),
    ({"condition": "partlycloudy"}, "clear", "perhaps"),
    ({"condition": "cloudy"}, "clear", "no"),
    ({"condition": None}, "clear", "unknown"),
    ({"condition": "hail"}, "hail", "yes"),
    ({"condition": "rainy"}, "hail", "no"),
    ({"temperature": 9, "templow": 9}, "coat", "yes"),
    ({"temperature": 10, "templow": 10}, "coat", "perhaps"),
    ({"temperature": 14, "templow": 14}, "coat", "perhaps"),
    ({"temperature": 15, "templow": 15}, "coat", "no"),
    ({"temperature": 20, "templow": 20, "condition": "rainy"}, "coat", "yes"),
    ({"uv_index": 3}, "suncream", "yes"),
    ({"uv_index": 2.9}, "suncream", "no"),
    ({"uv_index": None}, "suncream", "unknown"),
]


@pytest.mark.parametrize(("weather", "thing", "answer"), OTHERS)
async def test_everything_else_that_people_ask_about(weather: Row, thing: str, answer: str) -> None:
    rows = Hours(TODAY, **weather).rows()
    assert await answers("hourly", rows, thing) == {answer}
    assert await answers("daily", days(TODAY, {}, weather, {}), thing) == {answer}
    each = [{}, {}, weather, weather, {}, {}]
    assert await answers("twice_daily", halves(TODAY, *each), thing) == {answer}


async def test_what_a_day_has_its_evening_may_have() -> None:
    """A service that only has days does not say when in them it rains."""
    evening = "will it {} tomorrow evening"
    ha = WeatherHa()
    ha.weather(forecasts={"daily": days(TODAY, {}, {"condition": "rainy", "templow": -3}, {})})
    assert await Asking(ha).key(evening.format("rain")) == "perhaps"
    assert await Asking(ha).key("will it stay dry tomorrow evening") == "perhaps"
    assert await Asking(ha).key(evening.format("freeze")) == "perhaps"
    # But that it is dry or mild all day holds for its evening, and so does that it is so cold.
    assert await Asking(ha).key(evening.format("snow")) == "no"
    cold = {"temperature": -1, "templow": -8}
    ha.weather(forecasts={"daily": days(TODAY, {}, cold, {})})
    assert await Asking(ha).key(evening.format("freeze")) == "yes"
    assert await Asking(ha).key("do I need a coat tomorrow evening") == "yes"


async def test_a_coat_is_for_the_hours_that_people_are_out() -> None:
    ha = WeatherHa()
    ha.weather(forecasts={"hourly": Hours(TODAY).over(7, 0, 8, temperature=2).rows()})
    assert await Asking(ha).key("do I need a coat tomorrow") == "no"
    assert await Asking(ha).key("do I need a coat tomorrow at 7 in the morning") == "yes"
    ha.weather(forecasts={"hourly": Hours(TODAY).over(7, 20, 21, temperature=9).rows()})
    assert await Asking(ha).key("do I need a coat tomorrow") == "yes"


async def test_it_is_sunny_for_half_of_the_daylight() -> None:
    """The sun is up from eight until four."""
    for hours, answer in ((4, "yes"), (3, "perhaps"), (0, "no")):
        rows = Hours(TODAY).over(7, 9, 9 + hours, condition="sunny").rows()
        # Clear skies at night are no sunshine.
        rows = [
            {**r, "condition": "clear-night"} if r["datetime"][11:13] < "06" else r for r in rows
        ]
        assert await answers("hourly", rows, "sun") == {answer}


# Whole answers.


@pytest.fixture
def ha() -> WeatherHa:
    """A home with rain this afternoon, a sunny day after a frosty night, wind on Friday, a wet
    Saturday, and snow on Tuesday."""
    hours = Hours(TODAY, temperature=6)
    hours.over(6, 13, 24, temperature=4).over(6, 15, 18, condition="rainy", precipitation=0.6)
    hours.over(7, 0, 8, condition="clear-night", temperature=-1)
    hours.over(7, 8, 16, condition="sunny", temperature=5)
    hours.over(7, 16, 24, condition="clear-night", temperature=1)
    hours.over(8, 0, 24, wind_speed=45, temperature=9)
    each = [
        {"condition": "rainy", "temperature": 6, "templow": 4, "precipitation": 1.8},
        {"condition": "sunny", "temperature": 5, "templow": -1},
        {"condition": "windy", "temperature": 9, "templow": 7, "wind_speed": 45},
        {"condition": "pouring", "temperature": 8, "templow": 5, "precipitation": 22},
        {"condition": "partlycloudy", "temperature": 7, "templow": 2},
        {"condition": "cloudy", "temperature": 6, "templow": 1},
        {"condition": "snowy", "temperature": 1, "templow": -4, "precipitation": 6},
        {"condition": "cloudy", "temperature": 3, "templow": -3},
    ]
    found = WeatherHa()
    forecasts = {"hourly": hours.rows(), "daily": days(TODAY, *each)}
    found.weather(forecasts=forecasts, temperature=6, humidity=81)
    return found


@pytest.mark.parametrize(
    ("asked", "answer"),
    [
        # What it is like.
        (
            "what's the weather",
            "It's cloudy and 6 degrees. Expect light rain from 3 pm until 6 pm.",
        ),
        (
            "what's the weather this afternoon",
            "This afternoon it will be cloudy, around 5 degrees, with light rain from 3 pm.",
        ),
        ("what's the weather at 4", "At 4 pm it will be raining and 4 degrees."),
        ("what's the weather in two hours", "At 12:20 pm it will be cloudy and 6 degrees."),
        (
            "what's the weather tonight",
            "Tonight it will be mostly cloudy, between minus 1 and 4 degrees.",
        ),
        (
            "what's the weather tomorrow",
            "Tomorrow it will be sunny, between minus 1 and 5 degrees.",
        ),
        ("what's the weather tomorrow at 9", "Tomorrow at 9 am it will be sunny and 5 degrees."),
        (
            "what's the weather tomorrow evening",
            "Tomorrow evening it will be clear, around 1 degree.",
        ),
        (
            "what's the weather on friday",
            "On Friday it will be windy, around 8 degrees, with wind up to 45 kilometres an hour.",
        ),
        (
            "what's the weather at the weekend",
            "This weekend it will be between 5 and 8 degrees on Saturday, with heavy rain; and"
            " partly cloudy on Sunday, between 2 and 7 degrees.",
        ),
        (
            "what's the weather this week",
            "This week it will be partly cloudy, between minus 4 and 9 degrees, with rain today and"
            " on Saturday and snow on Tuesday.",
        ),
        (
            "what's the weather next week",
            "From Monday until Wednesday the 13th of January it will be mostly cloudy, between"
            " minus 4 and 6 degrees, with snow on Tuesday.",
        ),
        # Yes or no, and why.
        ("will it rain", "Yes, light rain from 3 pm until 6 pm."),
        ("will it rain tonight", "No, no rain tonight."),
        ("will it rain in the next hour", "No, no rain until 11:20 am."),
        ("will it rain on saturday", "Yes, heavy rain on Saturday."),
        ("will it rain all day", "No, light rain from 3 pm until 6 pm."),
        (
            "will it rain this week",
            "Yes, light rain from 3 pm until 6 pm; and heavy rain on Saturday.",
        ),
        ("will it rain next week", "No, no rain from Monday until Wednesday the 13th of January."),
        ("will it stay dry this week", "No, rain today and on Saturday and snow on Tuesday."),
        ("will it be sunny today", "No, clouds, with light rain from 3 pm until 6 pm."),
        ("will it be sunny tomorrow", "Yes, sunshine tomorrow."),
        ("will it be windy on friday", "Yes, wind up to 45 kilometres an hour on Friday."),
        ("will it freeze tonight", "Yes, a low of minus 1 degree tonight."),
        ("do I need an umbrella", "Yes, light rain from 3 pm until 6 pm."),
        ("do I need a coat tomorrow", "Yes, temperatures between 1 and 5 degrees tomorrow."),
        ("do I need sun cream", "The weather service doesn't say."),
        # Now.
        ("is it raining", "No, it's cloudy and 6 degrees."),
        (
            "is it windy",
            "No, it's cloudy and 6 degrees, with wind of 10 kilometres an hour.",
        ),
        ("is it dry outside", "Yes, no rain at the moment."),
        # When.
        ("when will it rain", "Light rain from 3 pm until 6 pm."),
        ("when will it freeze", "Frost from midnight until 8 am tomorrow."),
        ("when will it be sunny", "Sunshine from 8 am until 4 pm tomorrow."),
        ("when will it be windy", "Strong wind on Friday."),
        ("when will it snow", "Snow on Tuesday."),
        (
            "when will it thunder",
            "The forecast has no thunderstorms until Wednesday the 13th of January.",
        ),
        ("when will it stop raining", "There is none now. It's cloudy and 6 degrees."),
        # How much.
        ("how warm is it outside", "6 degrees."),
        ("how warm will it be tomorrow", "Temperatures between minus 1 and 5 degrees tomorrow."),
        ("how cold will it get tonight", "A low of minus 1 degree tonight."),
        ("how windy will it be on friday", "Wind up to 45 kilometres an hour on Friday."),
        ("what's the humidity outside", "81 percent humidity."),
        ("what's the chance of rain tomorrow", "No rain tomorrow."),
        # On which of several days.
        ("how warm will it get this week", "A high of 9 degrees on Friday."),
        ("how cold will it get at the weekend", "A low of 2 degrees on Sunday."),
        ("what's the coldest day", "A low of minus 4 degrees on Tuesday."),
        ("which day will be the windiest", "Wind up to 45 kilometres an hour on Friday."),
        ("how warm will it be this week", "Temperatures between minus 4 and 9 degrees this week."),
        ("which days will it rain", "Rain today and on Saturday and snow on Tuesday."),
        ("which days will it snow next week", "Snow on Tuesday."),
        ("what's the chance of rain at the weekend", "Heavy rain on Saturday."),
        # Too far.
        (
            "what's the weather next month",
            "I only have the forecast until Wednesday the 13th of January.",
        ),
    ],
)
async def test_what_is_answered(ha: WeatherHa, asked: str, answer: str) -> None:
    assert await Asking(ha).say(asked) == answer


async def test_late_in_the_evening_it_is_about_the_night_and_tomorrow(ha: WeatherHa) -> None:
    late = NOW.add(hours=11)
    assert await Asking(ha, late).say("will it rain") == "No, no rain tonight or tomorrow."
    assert await Asking(ha, late).say("what's the weather") == (
        "It's cloudy and 6 degrees. Expect clear skies tonight, with temperatures between minus 1"
        " and 4 degrees; and sunshine tomorrow, with temperatures between minus 1 and 5 degrees."
    )
    assert await Asking(ha, late).say("how cold will it get") == "A low of minus 1 degree tonight."


async def test_rain_that_somebody_sees(ha: WeatherHa) -> None:
    """What it is like now is known better at the window than from the forecast."""
    ha.states[HOME]["state"] = "rainy"
    during = NOW.add(hours=5)
    for asked, answer in {
        "is it raining": "Yes, light rain until 6 pm.",
        "will it rain": "Yes, light rain until 6 pm.",
        "what's the weather": "It's raining and 6 degrees. Expect light rain until 6 pm, then"
        " clouds.",
        "when will it stop raining": "It stops at 6 pm.",
        "is it dry outside": "No, it's raining and 6 degrees.",
        "is it snowing": "No, it's raining and 6 degrees.",
    }.items():
        assert await Asking(ha, during).say(asked) == answer
    # Of rain that the forecast knows nothing of, it is not known how long it lasts.
    assert await Asking(ha).say("is it raining") == "Yes, rain."
    assert await Asking(ha).say("when will it stop raining") == "It stops at 11 am."
    # Nor is rain that has not come yet said to be there: it comes within the hour.
    ha.states[HOME]["state"] = "cloudy"
    assert await Asking(ha, during).say("will it rain") == "Yes, light rain from 4 pm until 6 pm."
    assert await Asking(ha, during).say("is it raining") == "No, it's cloudy and 6 degrees."


async def test_rain_without_an_end(ha: WeatherHa) -> None:
    ha.weather(state="rainy", forecasts={"hourly": Hours(TODAY, condition="rainy").rows()})
    ask = Asking(ha)
    assert await ask.say("will it rain") == "Yes, rain for the rest of the day."
    assert await ask.say("will it rain all day") == "Yes, rain for the rest of the day."
    assert await ask.say("will it rain all day tomorrow") == "Yes, rain all day tomorrow."
    # The last hour ends at midnight on Friday.
    said = "The forecast has no end to it until Saturday."
    assert await ask.say("when will it stop raining") == said


async def test_rain_on_and_off() -> None:
    hours = Hours(TODAY)
    for start in (12, 15, 18):
        hours.over(6, start, start + 1, condition="rainy")
    ha = WeatherHa()
    ha.weather(forecasts={"hourly": hours.rows()})
    assert await Asking(ha).say("will it rain") == "Yes, rain on and off from noon until 7 pm."


# Which day it is.


@pytest.mark.parametrize(
    ("zone", "today"),
    [
        ("Europe/London", "2027-01-06"),
        ("Europe/London", "2027-01-06T12:00:00+00:00"),
        # A date as midnight in UTC: the evening before in America, and already noon in New Zealand.
        ("America/Los_Angeles", "2027-01-06T00:00:00+00:00"),
        ("Pacific/Auckland", "2027-01-06T00:00:00+00:00"),
        # Noon and midnight at home, written in UTC.
        ("America/Los_Angeles", "2027-01-06T20:00:00+00:00"),
        ("Pacific/Auckland", "2027-01-05T23:00:00+00:00"),
        ("Pacific/Auckland", "2027-01-05T11:00:00+00:00"),
        ("Asia/Kolkata", "2027-01-05T18:30:00Z"),
        # The time where the weather is.
        ("America/New_York", "2027-01-06T06:00:00-05:00"),
        ("America/New_York", "2027-01-06T00:00:00"),
    ],
)
async def test_a_day_is_the_one_that_its_entry_names(zone: str, today: str) -> None:
    first = Date.parse_iso(today[:10])
    each = [
        {"datetime": first.add(days=n).format_iso() + today[10:], "temperature": t, "templow": t}
        for n, t in enumerate((10, 20, 30))
    ]
    ha = WeatherHa()
    ha.weather(forecasts={"daily": each})
    now = ZonedDateTime(2027, 1, 6, 10, 20, tz=zone)
    said = "Temperatures around 20 degrees tomorrow."
    assert await Asking(ha, now).say("how warm will it be tomorrow") == said


@pytest.mark.parametrize("zone", ["Europe/London", "America/Los_Angeles", "Pacific/Auckland"])
async def test_hours_are_those_at_home(zone: str) -> None:
    ha = WeatherHa()
    ha.weather(forecasts={"hourly": Hours(TODAY).over(7, 15, 17, condition="rainy").rows(zone)})
    ask = Asking(ha, ZonedDateTime(2027, 1, 6, 10, 20, tz=zone))
    assert await ask.say("when will it rain") == "Rain from 3 pm until 5 pm tomorrow."


async def test_half_days_are_those_at_home() -> None:
    each = [{"temperature": t, "wind_speed": None} for t in (10, 1, 20, 2, 30, 3)]
    ha = WeatherHa()
    ha.weather(forecasts={"twice_daily": halves(TODAY, *each, offset="-05:00")})
    now = ZonedDateTime(2027, 1, 6, 10, 20, tz="America/New_York")
    for asked, answer in {
        "how warm will it be tomorrow": "Temperatures between 2 and 20 degrees tomorrow.",
        "how warm will it be tomorrow afternoon": "A high of 20 degrees tomorrow.",
        "how cold will it get tonight": "A low of 1 degree tonight.",
    }.items():
        assert await Asking(ha, now).say(asked) == answer


@pytest.mark.parametrize(
    "sunday",
    [
        pytest.param(Date(2027, 3, 28), id="clocks go forward"),
        pytest.param(Date(2027, 10, 31), id="clocks go back"),
    ],
)
async def test_when_the_clocks_change(sunday: Date) -> None:
    hours = Hours(sunday.subtract(days=1), days=2).over(sunday.day, 15, 17, condition="rainy")
    ha = WeatherHa()
    ha.weather(forecasts={"hourly": hours.rows()})
    saturday = sunday.subtract(days=1)
    now = ZonedDateTime(saturday.year, saturday.month, saturday.day, 10, 20, tz="Europe/London")
    assert await Asking(ha, now).say("when will it rain") == "Rain from 3 pm until 5 pm tomorrow."
    at = "what's the weather tomorrow at 4 in the afternoon"
    assert await Asking(ha, now).say(at) == "Tomorrow at 4 pm it will be raining and 16 degrees."
    morning = "will it rain tomorrow morning"
    assert await Asking(ha, now).say(morning) == "No, no rain tomorrow morning."


async def test_steps_of_several_hours_do_not_say_when_in_them_it_rains() -> None:
    """Some services have such steps for days that are far off."""
    ha = WeatherHa()
    six = Hours(TODAY, days=4, step=6).over(7, 12, 18, condition="rainy")
    ha.weather(forecasts={"hourly": six.rows()})
    assert await Asking(ha).say("when will it rain") == "Rain tomorrow."
    assert await Asking(ha).say("will it rain tomorrow") == "Yes, rain tomorrow."
    said = "Tomorrow afternoon it will be rainy, around 16 degrees."
    assert await Asking(ha).say("what's the weather tomorrow afternoon") == said


async def test_a_time_that_the_forecast_says_nothing_of() -> None:
    """Hours that end tomorrow, and days that begin after it."""
    ha = WeatherHa()
    after = days(TODAY.add(days=2), {}, {})
    ha.weather(forecasts={"hourly": Hours(TODAY, days=1).rows(), "daily": after})
    assert await Asking(ha).key("what's the weather tomorrow") == "unknown"
    assert await Asking(ha).key("what's the weather on friday") == "day"
    assert await Asking(ha).key("what's the weather on sunday") == "too_far"


# Units.


@pytest.mark.parametrize(
    ("chances", "answer"),
    [
        # Days on which it is to be expected.
        ((10, 35, 60), "A 60 percent chance of rain on Friday."),
        (
            (60, 70, 0),
            "A 60 percent chance of rain today; and a 70 percent chance of rain tomorrow.",
        ),
        ((60, 70, 80, 0), "Rain today, tomorrow and on Friday."),
        # Days on which it may come: when there are many, the one on which it is likeliest.
        (
            (10, 35, 40),
            "A 35 percent chance of rain tomorrow; and a 40 percent chance of rain on Friday.",
        ),
        ((31, 45, 40), "A 45 percent chance of rain tomorrow."),
        # Less likely than that.
        ((0, 22, 0), "A 22 percent chance of rain tomorrow."),
        ((15, 22, 10), "A 22 percent chance of rain tomorrow."),
        ((0, 0, 0), "No rain until Friday."),
    ],
)
async def test_how_likely_rain_is_on_several_days(chances: tuple[int, ...], answer: str) -> None:
    ha = WeatherHa()
    each = [{"precipitation_probability": chance} for chance in chances]
    ha.weather(forecasts={"daily": days(TODAY, *each)})
    assert await Asking(ha).say("what are the chances of rain this week") == answer


async def test_the_day_on_which_it_is_warmest() -> None:
    ha = WeatherHa()
    ha.weather(forecasts={"daily": days(TODAY, {"temperature": 17.4}, {"temperature": 16.6}, {})})
    assert await Asking(ha).say("what's the warmest day") == "A high of 17 degrees today."
    # When none stands out, it is as warm on each of them.
    ha.weather(forecasts={"daily": days(TODAY, *[{"temperature": 17}] * 7)})
    assert await Asking(ha).say("what's the warmest day") == "A high of 17 degrees this week."


async def test_in_the_units_of_the_home() -> None:
    each = {
        "condition": "rainy",
        "temperature": 41,
        "templow": 30.4,
        "wind_speed": 24,
        "precipitation": 0.05,
    }
    ha = WeatherHa()
    ha.weather(
        forecasts={"daily": days(TODAY, {}, each)},
        temperature=50,
        temperature_unit="°F",
        wind_speed_unit="mph",
        precipitation_unit="in",
    )
    for asked, answer in {
        "what's the weather tomorrow": "Tomorrow it will be between 30 and 41 degrees, with light"
        " rain and wind up to 24 miles an hour.",
        # Judged by what they are in others: 24 mph is a strong breeze, and 30 °F is below freezing.
        "will it be windy tomorrow": "Yes, wind up to 24 miles an hour tomorrow.",
        "will it freeze tomorrow": "Yes, a low of 30 degrees tomorrow.",
        "how warm is it outside": "50 degrees.",
    }.items():
        assert await Asking(ha).say(asked) == answer


@pytest.mark.parametrize(
    ("unit", "speed", "answer"),
    [("m/s", 10.6, "yes"), ("kn", 21, "yes"), ("ft/s", 34, "perhaps"), ("Beaufort", 5, "perhaps")],
)
async def test_a_strong_breeze_in_any_unit(unit: str, speed: float, answer: str) -> None:
    ha = WeatherHa()
    ha.weather(forecasts={"daily": days(TODAY, {}, {"wind_speed": speed})}, wind_speed_unit=unit)
    assert await Asking(ha).key("will it be windy tomorrow") == answer


# One question after another.


async def test_a_question_is_about_what_was_asked_before(ha: WeatherHa) -> None:
    ask = Asking(ha)
    for asked, answer in (
        (
            "what's the weather tomorrow",
            "Tomorrow it will be sunny, between minus 1 and 5 degrees.",
        ),
        (
            "and on friday",
            "On Friday it will be windy, around 8 degrees, with wind up to 45 kilometres an hour.",
        ),
        ("and the day after", "On Saturday it will be between 5 and 8 degrees, with heavy rain."),
        ("will it rain", "Yes, heavy rain on Saturday."),
        ("how warm will it be", "Temperatures between 5 and 8 degrees on Saturday."),
        # When something comes is always from now on, and what is, is now.
        ("when will it rain", "Light rain from 3 pm until 6 pm."),
        ("and tomorrow", "No, no rain tomorrow."),
        ("what about this weekend", "Yes, heavy rain on Saturday."),
        ("is it raining", "No, it's cloudy and 6 degrees."),
        ("will it rain", "Yes, light rain from 3 pm until 6 pm."),
    ):
        assert await ask.say(asked) == answer, asked


async def test_a_part_of_the_day_that_was_asked_about(ha: WeatherHa) -> None:
    ask = Asking(ha)
    await ask.say("will it rain tomorrow")
    assert await ask.say("and in the evening") == "No, no rain tomorrow evening."
    # Tonight is tonight, whatever day it was about.
    assert await ask.say("and tonight") == "No, no rain tonight."
    # A part of several days is of none of them.
    await ask.say("what's the weather this week")
    said = "This evening it will be cloudy, around 4 degrees."
    assert await ask.say("and in the evening") == said


async def test_only_after_the_weather(ha: WeatherHa, monkeypatch: pytest.MonkeyPatch) -> None:
    ask = Asking(ha)
    assert await ask.outcome("and on friday") is None
    await ask.say("what's the weather tomorrow")
    ask.after = "core.clock.time"  # something else was asked since
    assert await ask.outcome("and on friday") is None
    ask.after = "core.weather.day"
    assert await ask.outcome("and on friday", at("kitchen")) is None  # somebody else, elsewhere
    assert await ask.outcome("and on friday") is not None
    monkeypatch.setattr("time.monotonic", lambda: 1e9)
    assert await ask.outcome("and on friday") is None


# Places.


@pytest.fixture
def places(ha: WeatherHa) -> WeatherHa:
    """That home, with the weather of three other places."""
    for entity, name, degrees in (
        ("weather.north", "Forecast North", 1),
        ("weather.new_york", "New York", 2),
        ("weather.vancouver", "Vancouver Forecast", 3),
    ):
        forecasts = {"daily": days(TODAY, {}, {"condition": "rainy", "temperature": degrees})}
        ha.weather(entity, name, forecasts=forecasts, temperature=degrees)
    ha.aliases["weather.north"] = [None, "Leeds"]
    return ha


async def test_the_weather_in_another_place(places: WeatherHa) -> None:
    for asked, answer in {
        "what's the weather in Leeds": "It's cloudy and 1 degree in Leeds. Expect a high of 16"
        " degrees today.",
        # By the beginning of a name, which is then said as it was asked for.
        "how cold is it in Vancouver": "3 degrees in Vancouver.",
        "will it rain in Vancouver tomorrow": "Yes, rain tomorrow in Vancouver.",
        # By some of its words, and then all of it is said: that is another York.
        "how warm is it in York": "2 degrees in New York.",
        # Home by its own name, and by what people call it.
        "how warm is it at home": "6 degrees.",
        "how warm is it in the garden": "6 degrees.",
    }.items():
        ask = await Asking(places).looked()
        assert await ask.say(asked) == answer


async def test_a_place_without_weather(ha: WeatherHa, places: WeatherHa) -> None:
    outcome = await Asking(places).outcome("what's the weather in Paris")
    assert outcome is not None
    assert outcome.facts == {
        "place": TextFact(value="Paris"),
        "places": ListFact(items=("New York", "Forecast North", "Vancouver Forecast")),
    }
    # Another skill may know what was meant.
    assert outcome.yields
    for entity in ("weather.north", "weather.new_york", "weather.vancouver"):
        ha.states.pop(entity)
    outcome = await Asking(ha).outcome("what's the weather in Paris")
    assert outcome is not None
    assert (outcome.key, set(outcome.facts)) == ("core.weather.unknown_place", {"place"})


async def test_how_warm_it_is_in_a_room_is_not_for_the_weather(places: WeatherHa) -> None:
    ask = await Asking(places).looked()
    for asked in ("how warm is it in the kitchen", "what's the temperature in the bedroom"):
        assert await ask.outcome(asked) is None
    # Nor is anything else about one of the home's, by whatever name.
    for room in ("the kitchen", "kitchen", "the office", "the loft"):
        assert await ask.outcome(f"how warm will it be in {room} tomorrow") is None
        assert await ask.outcome(f"what's the weather in {room}") is None
    # Unless there is a forecast for a place of that name.
    places.aliases["weather.north"] = [None, "Hall"]
    ask = await Asking(places).looked()
    assert await ask.say("will it rain in Hall tomorrow") == "Yes, rain tomorrow in Hall."
    # The next question is not about the last place, unless it says so.
    await ask.say("what's the weather in Vancouver")
    assert await ask.say("will it rain tomorrow") == "Yes, rain tomorrow in Vancouver."
    assert await ask.say("is it warm outside") == "6 degrees."


# Settings and health.


async def test_the_weather_and_the_thermometer_that_are_chosen(places: WeatherHa) -> None:
    ask = Asking(places, weather="weather.vancouver")
    assert await ask.say("how warm is it outside") == "3 degrees."
    # One in the garden, in other degrees than the service's.
    for state, unit, said in (
        ("50", "°F", "10 degrees."),
        ("11.6", "°C", "12 degrees."),
        ("unavailable", "°C", "3 degrees."),
    ):
        attributes = {"unit_of_measurement": unit, "device_class": "temperature"}
        places.states["sensor.garden"] = {
            "entity_id": "sensor.garden",
            "state": state,
            "attributes": {"friendly_name": "Garden", **attributes},
        }
        ask = Asking(places, weather="weather.vancouver", outside="sensor.garden")
        assert await ask.say("how warm is it outside") == said
    # That is of home, and not of other places.
    assert await (await ask.looked()).say("how warm is it in Leeds") == "1 degree in Leeds."
    choices = await ask.skill.setting_choices("weather")
    assert [c.name for c in choices] == [
        "Forecast Home",
        "Forecast North",
        "New York",
        "Vancouver Forecast",
    ]
    choices = await ask.skill.setting_choices("outside")
    assert [(c.value, c.name) for c in choices] == [("sensor.garden", "Garden")]
    assert await ask.skill.setting_choices("other") == []


async def test_the_weather_at_home_when_none_is_chosen(places: WeatherHa) -> None:
    """The one that the world's bridges name, else the first that has hours and days."""
    world = WorldState(date="2027-01-06", weather="weather.new_york")
    named = HALL.model_copy(update={"world": world})
    assert await Asking(places).say("how warm is it outside", named) == "2 degrees."
    assert await Asking(places).say("how warm is it outside") == "6 degrees."
    places.states.pop(HOME)
    assert await Asking(places).say("how warm is it outside") == "2 degrees."
    ask = Asking(places)
    ask.host.denied |= {"weather.new_york", "weather.north"}
    assert await ask.say("how warm is it outside") == "3 degrees."
    assert await ask.key("what's the weather in New York") == "unknown_place"


async def checked(ask: Asking) -> Health:
    """What the Health page says once the weather has been looked at."""
    return (await ask.looked()).skill.health()


async def test_a_home_without_weather_asks_home_assistant_as_before() -> None:
    ha = WeatherHa()
    ask = Asking(ha)
    for asked in ("what's the weather", "will it rain tomorrow", "how warm is it outside"):
        assert await ask.outcome(asked) is None
    assert await checked(ask) == Health.ok()
    assert await ask.outcome("what's the weather") is None
    # But the sun rises there too.
    assert await ask.say("when does the sun rise") == "The sun rises tomorrow at 8:05 am."


async def test_health(ha: WeatherHa) -> None:
    ask = Asking(ha)
    assert await checked(ask) == Health.ok()
    ha.connected = False
    assert ask.skill.health() == Health.down("Home Assistant unreachable")
    ha.connected = True
    gone = Asking(ha, weather="weather.gone")
    assert await checked(gone) == Health.degraded("weather.gone is not there, or is denied")
    assert await gone.key("what's the weather") == "unavailable"
    ha.fail = {kind: HomeAssistantError("failed", "no") for kind in ("hourly", "daily")}
    assert await checked(ask) == Health.degraded("weather.home gives no forecast")
    # Until it has one again.
    ha.fail = {}
    assert await ask.key("what's the weather") == "now"
    assert ask.skill.health() == Health.ok()


async def test_without_a_forecast_what_is_known_is_said(ha: WeatherHa) -> None:
    ha.fail = {kind: HomeAssistantUnavailable("no answer") for kind in ("hourly", "daily")}
    assert await Asking(ha).say("what's the weather") == "It's cloudy and 6 degrees."
    assert await Asking(ha).say("how warm is it outside") == "6 degrees."
    sorry = "Sorry, I can't get the forecast right now."
    for asked in ("what's the weather tomorrow", "will it rain", "when will it rain"):
        assert await Asking(ha).say(asked) == sorry
    # One kind of forecast is enough.
    del ha.fail["daily"]
    assert await Asking(ha).say("will it be sunny tomorrow") == "Yes, sunshine tomorrow."


async def test_home_assistant_does_not_answer(ha: WeatherHa) -> None:
    ha.fail = {"get_states": HomeAssistantError("unknown_error", "no")}
    assert await Asking(ha).key("will it rain") == "unavailable"
    ha.fail = {"get_states": HomeAssistantUnavailable("no answer")}
    assert await Asking(ha).key("will it rain") == "unavailable"
    ha.connected = False
    assert await Asking(ha).key("will it rain") == "core.ha.unavailable"


async def test_a_service_that_says_nothing_now(ha: WeatherHa) -> None:
    ha.states[HOME] |= {"state": "unavailable", "attributes": {"supported_features": 3}}
    assert await Asking(ha).key("is it raining") == "unavailable"
    assert await Asking(ha).key("when will it stop raining") == "unavailable"
    # What is to come is known all the same.
    assert await Asking(ha).key("what's the weather") == "day"
    assert await Asking(ha).key("will it rain") == "yes"


# The sun.


async def test_when_the_sun_rises_and_sets(ha: WeatherHa) -> None:
    for asked, answer in {
        "when does the sun set": "The sun sets at 4:05 pm.",
        "when does the sun set tomorrow": "The sun sets tomorrow at 4:05 pm.",
        "when does the sun rise tomorrow": "The sun rises tomorrow at 8:05 am.",
    }.items():
        assert await Asking(ha).say(asked) == answer
    outcome = await Asking(ha).outcome("when does it get dark")
    assert outcome is not None
    at = ZonedDateTime(2027, 1, 6, 16, 5, tz="Europe/London").to_instant()
    assert outcome.facts == {"at": InstantFact.of(at), "dark": InstantFact.of(at.add(minutes=35))}
    outcome = await Asking(ha).outcome("when does it get light")
    assert outcome is not None
    assert set(outcome.facts) == {"at", "light"}
    del ha.states["sun.sun"]
    ask = Asking(ha)
    del ha.states["sun.sun"]
    assert await ask.key("when does the sun set") == "unknown"


# In a home, beside everything else that people ask for.


async def test_what_no_room_measures_is_about_the_weather(home: Home) -> None:
    """ "What's the humidity?" is about a room when something measures it there. The weather was
    then already asked, for the case that it had just been spoken of."""
    for said in ("what's the humidity", "how warm is it"):
        assert await home.comes(said) == ["ha.done.other"]
        home.fails[said] = answered("error", code="no_valid_targets")
        assert await home.comes(said) == ["weather.unavailable"]
        assert home.given == [said]
