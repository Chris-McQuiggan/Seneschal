"""What people may ask `core.skill.weather`: the words that it knows, and the times they mean."""

from __future__ import annotations

import json
from importlib import resources
from typing import Any

import pytest
from whenever import Instant, ZonedDateTime

from seneschal.api.days import WEEKDAYS
from seneschal.modules.skill_weather import WeatherSkill, judging
from seneschal.modules.skill_weather.outcomes import MEASURES
from seneschal.modules.skill_weather.when import Clock, When
from tests.fakes.house import HALL
from tests.fakes.weather import NOW, ZONE, sentences

type Arguments = dict[str, object]

UNDERSTOOD: list[tuple[str, Arguments, tuple[str, ...]]] = [
    # report
    (
        "report",
        {},
        (
            "what's the weather like",
            "how's the weather",
            "how's the weather looking",
            "what's the weather doing",
            "what's the weather going to be like",
            "what's the forecast",
            "what does the forecast say",
            "give me the forecast",
            "tell me the weather",
        ),
    ),
    (
        "report",
        {"day": "tomorrow"},
        (
            "what will the weather be like tomorrow",
            "what's the weather supposed to do tomorrow",
            "what's the forecast for tomorrow",
            "tell me about the weather tomorrow",
            "weather tomorrow",
            "tomorrow's weather",
            "what's tomorrow's weather like",
            "what's it going to be like tomorrow",
            "is the weather going to be nice tomorrow",
        ),
    ),
    (
        "report",
        {"place": "outside"},
        (
            "what is the weather like outside",
            "what's it like outside",
            "what's it like out there",
            "is it nice outside",
            "is it nice out",
            "can i sit outside",
        ),
    ),
    ("report", {"day": "today", "place": "outside"}, ("what is it like out today",)),
    (
        "report",
        {"day": "weekend"},
        (
            "what's the weather forecast for the weekend",
            "what's the weekend's weather like",
            "what will it be like at the weekend",
            "what's the weather gonna be like this weekend",
            "how's the weather looking for the weekend",
            "what's the weekend forecast",
        ),
    ),
    (
        "report",
        {"day": "today"},
        (
            "today's weather",
            "what's today's forecast",
            "what should the kids wear today",
            "what's today like",
        ),
    ),
    (
        "report",
        {"part": "tonight"},
        (
            "what's tonight's weather",
            "what's the weather tonight",
        ),
    ),
    (
        "report",
        {"day": "saturday"},
        (
            "what's saturday's weather",
            "what will saturday be like",
            "will the weather be good on saturday",
            "is saturday good for a barbecue",
        ),
    ),
    (
        "report",
        {"day": "friday"},
        (
            "what's friday going to be like",
            "what's the weather on friday",
            "what's the weather for friday",
            "what's the weather this friday",
        ),
    ),
    ("report", {"part": "this-morning"}, ("what's the weather this morning",)),
    ("report", {"part": "this-afternoon"}, ("what's the weather this afternoon",)),
    (
        "report",
        {"part": "morning"},
        (
            "what's the weather in the morning",
            "what's the weather first thing in the morning",
        ),
    ),
    (
        "report",
        {"day": "tomorrow", "part": "morning"},
        (
            "what's the weather tomorrow morning",
            "what's the weather first thing tomorrow",
            "what's the weather early tomorrow morning",
        ),
    ),
    ("report", {"day": "tomorrow", "part": "night"}, ("what's the weather tomorrow night",)),
    ("report", {"day": "next-friday"}, ("what's the weather next friday",)),
    ("report", {"day": "friday", "part": "evening"}, ("what's the weather on friday evening",)),
    (
        "report",
        {"day": "week"},
        (
            "what's the weather for the week",
            "what's the weather this week",
            "what's the weather for the rest of the week",
            "what's the weather for the week ahead",
            "what's the weather for the next five days",
            "what's the seven day forecast",
            "give me the weekly forecast",
            "what's the 5 day forecast",
            "is there any bad weather coming this week",
        ),
    ),
    ("report", {"day": "next-week"}, ("what's the weather next week",)),
    (
        "report",
        {"day": "days"},
        (
            "what's the weather for the next few days",
            "what's the weather over the next three days",
        ),
    ),
    ("report", {"day": "day-after"}, ("what's the weather the day after tomorrow",)),
    ("report", {"hour": 5}, ("what's the weather at five",)),
    ("report", {"hour": 5, "half": "pm"}, ("what's the weather at 5 pm",)),
    (
        "report",
        {"day": "tomorrow", "hour": 5, "half": "pm"},
        ("what's the weather at 5pm tomorrow",),
    ),
    (
        "report",
        {"day": "tomorrow", "hour": 5, "minute": 30},
        ("what's the weather tomorrow at 5:30",),
    ),
    ("report", {"hour": 5, "minute": 30}, ("what's the weather at half past five",)),
    ("report", {"hour": 12}, ("what's the weather at noon",)),
    (
        "report",
        {"day": "tomorrow", "part": "morning", "hour": 8},
        ("what's the weather at eight tomorrow morning",),
    ),
    ("report", {"hour": 8, "half": "am"}, ("what's the weather at eight in the morning",)),
    ("report", {"ahead": 60}, ("what's the weather in an hour",)),
    ("report", {"ahead": 120}, ("what's the weather in two hours",)),
    ("report", {"ahead": 30}, ("what's the weather in half an hour",)),
    ("report", {"date": 5}, ("what's the weather on the 5th",)),
    (
        "report",
        {"date": 5, "month": 1},
        (
            "what's the weather on the fifth of january",
            "what's the weather on january 5th",
        ),
    ),
    ("report", {"date": 21}, ("what's the weather on the twenty-first",)),
    ("report", {"day": "12-25"}, ("what's the weather on christmas day",)),
    (
        "report",
        {"day": "far"},
        (
            "what's the weather next month",
            "what's the weather in two weeks",
        ),
    ),
    ("report", {"day": "now"}, ("what's the weather at the moment",)),
    (
        "report",
        {"place": "leeds"},
        (
            "what's the weather in leeds",
            "weather in leeds",
            "what's the forecast for leeds",
        ),
    ),
    (
        "report",
        {"day": "tomorrow", "place": "leeds"},
        (
            "what's the weather in leeds tomorrow",
            "what's the weather tomorrow in leeds",
            "weather in leeds tomorrow",
        ),
    ),
    (
        "report",
        {"place": "new york"},
        (
            "what's the weather like in new york",
            "what's the weather like in new york right now",
        ),
    ),
    ("report", {"place": "vancouver"}, ("how's the weather in vancouver",)),
    (
        "report",
        {"day": "tomorrow", "again": "yes"},
        (
            "and tomorrow",
            "what about tomorrow",
            "tomorrow",
        ),
    ),
    (
        "report",
        {"day": "friday", "again": "yes"},
        (
            "and on friday",
            "how about friday",
            "on friday",
        ),
    ),
    (
        "report",
        {"place": "leeds", "again": "yes"},
        (
            "and in leeds",
            "what about leeds",
        ),
    ),
    (
        "report",
        {"day": "weekend", "again": "yes"},
        (
            "and at the weekend",
            "what about the weekend",
        ),
    ),
    (
        "report",
        {"part": "evening", "again": "yes"},
        (
            "what about in the evening",
            "and in the evening",
        ),
    ),
    (
        "report",
        {"day": "following", "again": "yes"},
        (
            "and the day after",
            "what about the day after",
        ),
    ),
    ("report", {"day": "tomorrow", "place": "leeds", "again": "yes"}, ("and in leeds tomorrow",)),
    ("report", {"part": "tonight", "place": "outside"}, ("can we eat outside tonight",)),
    ("report", {"place": "leeds", "known": "yes"}, ("what's it like in leeds",)),
    (
        "report",
        {"day": "tomorrow", "place": "leeds", "known": "yes"},
        ("what's it like in leeds tomorrow",),
    ),
    (
        "report",
        {"place": "home"},
        (
            "what's the weather here",
            "what's the weather like near me",
        ),
    ),
    (
        "report",
        {"part": "evening", "place": "york"},
        ("what's the weather in the evening in york",),
    ),
    # expect
    (
        "expect",
        {"what": "coat"},
        (
            "do i need a coat",
            "should i take a coat",
            "should i wear a jumper",
            "do the kids need their coats",
            "do i need to wrap up warm",
        ),
    ),
    ("expect", {"what": "coat", "day": "today"}, ("do i need a jacket today",)),
    ("expect", {"what": "coat", "part": "tonight"}, ("will i need a coat tonight",)),
    (
        "expect",
        {"what": "umbrella"},
        (
            "do i need an umbrella",
            "should i take an umbrella",
            "should i take an umbrella with me",
            "will i need an umbrella",
            "do i have to take an umbrella",
            "is it worth taking an umbrella",
            "do i need a raincoat",
            "will i get wet",
            "am i going to get wet",
        ),
    ),
    ("expect", {"what": "umbrella", "day": "today"}, ("do i need an umbrella today",)),
    ("expect", {"what": "umbrella", "day": "tomorrow"}, ("should i bring an umbrella tomorrow",)),
    (
        "expect",
        {"what": "umbrella", "part": "this-afternoon"},
        ("do i need my umbrella this afternoon",),
    ),
    (
        "expect",
        {"what": "rain"},
        (
            "will it rain",
            "is it going to rain",
            "is there rain on the way",
            "does it look like rain",
            "does it look like it's going to rain",
            "do you think it will rain",
            "are we expecting rain",
            "won't it rain",
            "can you tell me if it's going to rain",
        ),
    ),
    (
        "expect",
        {"what": "rain", "day": "today"},
        (
            "will it rain today",
            "is it going to rain today",
            "is it going to rain later",
            "is it going to rain soon",
            "is there any rain today",
            "any rain today",
            "is rain expected today",
            "is it supposed to rain today",
            "what time is it going to rain today",
        ),
    ),
    (
        "expect",
        {"what": "rain", "part": "tonight"},
        (
            "is it going to rain tonight",
            "will it rain late tonight",
            "is it going to rain later tonight",
        ),
    ),
    (
        "expect",
        {"what": "rain", "part": "this-afternoon"},
        (
            "is it going to rain this afternoon",
            "will there be showers this afternoon",
        ),
    ),
    ("expect", {"what": "rain", "day": "weekend"}, ("is it going to rain at the weekend",)),
    (
        "expect",
        {"what": "rain", "day": "week"},
        (
            "will it rain this week",
            "are we getting any rain this week",
            "will it rain a lot this week",
        ),
    ),
    (
        "expect",
        {"what": "rain", "day": "tomorrow"},
        (
            "is there going to be any rain tomorrow",
            "is rain forecast for tomorrow",
            "could it rain tomorrow",
            "is it likely to rain tomorrow",
            "what time will it rain tomorrow",
            "is it going to rain heavily tomorrow",
            "do you know if it will rain tomorrow",
            "is it raining tomorrow",
        ),
    ),
    (
        "expect",
        {"what": "rain", "day": "tomorrow", "part": "morning"},
        ("any rain tomorrow morning",),
    ),
    (
        "expect",
        {"what": "rain", "day": "now"},
        (
            "is it raining",
            "is it still raining",
            "is it raining right now",
            "has it started raining",
        ),
    ),
    (
        "expect",
        {"what": "rain", "day": "now", "place": "outside"},
        (
            "is it raining outside",
            "is it wet outside",
        ),
    ),
    ("expect", {"what": "rain", "day": "now", "place": "leeds"}, ("is it raining in leeds",)),
    ("expect", {"what": "dry", "day": "now"}, ("has it stopped raining",)),
    ("expect", {"what": "dry", "day": "now", "place": "outside"}, ("is it dry outside",)),
    (
        "expect",
        {"what": "dry"},
        (
            "will it stay dry",
            "will the rain hold off",
            "can i hang the washing out",
            "can i put the washing out",
            "do i need to water the garden",
        ),
    ),
    (
        "expect",
        {"what": "dry", "day": "today"},
        (
            "will it stay dry today",
            "can i hang the washing out today",
            "do i need to water the lawn today",
        ),
    ),
    (
        "expect",
        {"what": "dry", "day": "tomorrow"},
        (
            "will it be dry tomorrow",
            "will tomorrow be dry",
        ),
    ),
    (
        "expect",
        {"what": "dry", "part": "this-afternoon"},
        ("is it going to stay dry this afternoon",),
    ),
    ("expect", {"what": "rain", "day": "today", "whole": "yes"}, ("will it rain all day",)),
    (
        "expect",
        {"what": "rain", "day": "tomorrow", "whole": "yes"},
        ("is it going to rain all day tomorrow",),
    ),
    ("expect", {"what": "rain", "part": "night", "whole": "yes"}, ("will it rain all night",)),
    (
        "expect",
        {"what": "rain", "day": "weekend", "whole": "yes"},
        ("is it going to rain all weekend",),
    ),
    (
        "expect",
        {"what": "snow"},
        (
            "will it snow",
            "is it going to snow",
            "do you think it's going to snow",
            "what about snow",
        ),
    ),
    ("expect", {"what": "snow", "part": "tonight"}, ("is it going to snow tonight",)),
    ("expect", {"what": "snow", "day": "week"}, ("will it snow this week",)),
    ("expect", {"what": "snow", "day": "now"}, ("is it snowing",)),
    ("expect", {"what": "snow", "day": "weekend"}, ("any snow this weekend",)),
    ("expect", {"what": "snow", "day": "tomorrow"}, ("will there be snow tomorrow",)),
    ("expect", {"what": "wind"}, ("will it be windy",)),
    ("expect", {"what": "wind", "day": "now"}, ("is it windy",)),
    ("expect", {"what": "wind", "day": "now", "place": "outside"}, ("is it windy outside",)),
    (
        "expect",
        {"what": "wind", "day": "tomorrow"},
        (
            "will it be windy tomorrow",
            "and the wind tomorrow",
        ),
    ),
    ("expect", {"what": "wind", "day": "friday"}, ("is it going to be windy on friday",)),
    (
        "expect",
        {"what": "storm"},
        (
            "will there be a storm",
            "is there a storm coming",
            "will there be thunder",
        ),
    ),
    (
        "expect",
        {"what": "storm", "part": "tonight"},
        (
            "is there a storm tonight",
            "is there going to be thunder and lightning tonight",
        ),
    ),
    ("expect", {"what": "storm", "day": "today"}, ("any thunderstorms today",)),
    (
        "expect",
        {"what": "frost"},
        (
            "will it freeze",
            "will it be icy",
        ),
    ),
    (
        "expect",
        {"what": "frost", "part": "tonight"},
        (
            "will it freeze tonight",
            "is it going to freeze tonight",
            "will there be a frost tonight",
            "will it be below freezing tonight",
            "will it drop below zero tonight",
            "do i need to cover the plants tonight",
        ),
    ),
    ("expect", {"what": "frost", "part": "morning"}, ("will there be frost in the morning",)),
    ("expect", {"what": "frost", "day": "tomorrow"}, ("is it going to be icy tomorrow",)),
    ("expect", {"what": "frost", "day": "now", "place": "outside"}, ("is it freezing outside",)),
    (
        "expect",
        {"what": "frost", "day": "tomorrow", "part": "morning"},
        ("do i need to scrape the car tomorrow morning",),
    ),
    (
        "expect",
        {"what": "sun"},
        (
            "will it be sunny",
            "do i need sunglasses",
        ),
    ),
    (
        "expect",
        {"what": "sun", "day": "now"},
        (
            "is it sunny",
            "is the sun shining",
            "is the sun out",
        ),
    ),
    ("expect", {"what": "sun", "day": "now", "place": "outside"}, ("is it sunny outside",)),
    (
        "expect",
        {"what": "sun", "day": "tomorrow"},
        (
            "is it going to be sunny tomorrow",
            "will the sun shine tomorrow",
        ),
    ),
    ("expect", {"what": "sun", "day": "weekend"}, ("will it be sunny at the weekend",)),
    (
        "expect",
        {"what": "sun", "day": "today"},
        (
            "will the sun come out today",
            "will there be any sun today",
        ),
    ),
    (
        "expect",
        {"what": "suncream"},
        (
            "do i need sun cream",
            "should i put sunscreen on",
            "will i get sunburnt",
        ),
    ),
    ("expect", {"what": "suncream", "day": "today"}, ("do i need suncream today",)),
    (
        "expect",
        {"what": "fog", "day": "tomorrow", "part": "morning"},
        ("will it be foggy tomorrow morning",),
    ),
    ("expect", {"what": "fog", "day": "now"}, ("is it foggy",)),
    ("expect", {"what": "fog", "part": "tonight"}, ("will there be fog tonight",)),
    (
        "expect",
        {"what": "clear", "part": "tonight"},
        (
            "will the sky be clear tonight",
            "will it be clear tonight",
        ),
    ),
    ("expect", {"what": "rain", "within": 60}, ("will it rain in the next hour",)),
    ("expect", {"what": "rain", "within": 120}, ("will it rain in the next two hours",)),
    ("expect", {"what": "rain", "within": 180}, ("is it going to rain in the next few hours",)),
    ("expect", {"what": "rain", "ahead": 60}, ("will it rain in an hour",)),
    ("expect", {"what": "rain", "place": "leeds"}, ("will it rain in leeds",)),
    (
        "expect",
        {"what": "rain", "day": "tomorrow", "place": "leeds"},
        ("will it rain in leeds tomorrow",),
    ),
    (
        "expect",
        {"what": "rain", "day": "saturday", "place": "leeds"},
        ("is it going to rain in leeds on saturday",),
    ),
    (
        "expect",
        {"what": "umbrella", "day": "tomorrow", "place": "leeds"},
        ("do i need an umbrella in leeds tomorrow",),
    ),
    ("expect", {"what": "rain", "hour": 5}, ("will it rain at five",)),
    ("expect", {"what": "rain", "day": "tomorrow", "hour": 5}, ("will it rain at 5 tomorrow",)),
    # when
    (
        "when",
        {"what": "rain"},
        (
            "when will it rain",
            "when is it going to rain",
            "when will it start raining",
            "when will it rain next",
            "when's it going to rain",
            "when is the next rain",
            "when does the rain start",
            "what time will it rain",
            "how long until it rains",
        ),
    ),
    (
        "when",
        {"what": "rain", "stops": "yes"},
        (
            "when will it stop raining",
            "when does the rain stop",
            "when will the rain stop",
            "when will the rain clear",
            "when is it going to stop raining",
            "is it going to stop raining",
            "will it stop raining soon",
            "will it stop raining today",
            "how long will it rain",
        ),
    ),
    (
        "when",
        {"what": "snow"},
        (
            "when will it snow",
            "when is it going to snow",
        ),
    ),
    ("when", {"what": "snow", "stops": "yes"}, ("when will it stop snowing",)),
    ("when", {"what": "frost"}, ("when is the next frost",)),
    (
        "when",
        {"what": "sun"},
        (
            "when will the sun come out",
            "when will it be sunny",
            "when will it be sunny again",
            "when will i see the sun again",
        ),
    ),
    ("when", {"what": "wind", "stops": "yes"}, ("when will the wind die down",)),
    ("when", {"what": "fog", "stops": "yes"}, ("when will the fog lift",)),
    (
        "when",
        {"what": "storm"},
        (
            "when will the storm hit",
            "when is the storm coming",
        ),
    ),
    ("when", {"what": "rain", "place": "leeds"}, ("when will it rain in leeds",)),
    # measure
    (
        "measure",
        {"what": "temperature", "day": "now", "place": "outside"},
        (
            "how warm is it outside",
            "how hot is it outside",
            "how cold is it outside",
            "how cold is it out",
            "what's the temperature outside",
            "what's the temperature out there",
            "what temperature is it outside",
            "how many degrees is it outside",
            "is it cold outside",
        ),
    ),
    (
        "measure",
        {"what": "temperature", "day": "today"},
        (
            "how hot is it today",
            "how warm is it today",
            "how cold is it today",
            "what is the temperature today",
            "is it cold today",
            "is it going to be hot today",
            "what's the high and low for today",
        ),
    ),
    (
        "measure",
        {"what": "temperature", "day": "tomorrow"},
        (
            "how warm will it be tomorrow",
            "how hot is it going to be tomorrow",
            "what's the temperature going to be tomorrow",
            "what's the temperature tomorrow",
            "what temperature will it be tomorrow",
            "is it going to be cold tomorrow",
            "will it be hot tomorrow",
            "will it be warmer tomorrow",
        ),
    ),
    (
        "measure",
        {"what": "high", "day": "today"},
        (
            "how hot will it get today",
            "what's the high today",
            "what's today's high",
            "what's the highest temperature today",
        ),
    ),
    ("measure", {"what": "high", "day": "weekend"}, ("how hot is it going to get this weekend",)),
    (
        "measure",
        {"what": "low", "part": "tonight"},
        (
            "how cold will it get tonight",
            "what's the low tonight",
            "what's the low for tonight",
        ),
    ),
    (
        "measure",
        {"what": "temperature", "part": "tonight"},
        (
            "how cold is it going to be tonight",
            "will it be cold tonight",
        ),
    ),
    ("measure", {"what": "low"}, ("how cold is it going to get",)),
    (
        "measure",
        {"what": "temperature", "day": "now"},
        (
            "what's the outside temperature",
            "what's the outdoor temperature",
        ),
    ),
    ("measure", {"what": "temperature", "hour": 5}, ("what will the temperature be at five",)),
    ("measure", {"what": "temperature", "day": "weekend"}, ("will it be warm at the weekend",)),
    (
        "measure",
        {"what": "temperature"},
        (
            "is it going to warm up",
            "will it get warmer",
            "is it going to get colder",
        ),
    ),
    (
        "measure",
        {"what": "temperature", "day": "tomorrow"},
        (
            "is it colder tomorrow",
            "will tomorrow be warmer",
            "is it going to be warmer tomorrow than today",
        ),
    ),
    ("measure", {"what": "high", "day": "tomorrow"}, ("what's the high for tomorrow",)),
    (
        "measure",
        {"what": "wind", "day": "now"},
        (
            "how windy is it",
            "how strong is the wind",
            "what's the wind speed",
            "what's the wind like",
        ),
    ),
    ("measure", {"what": "wind", "day": "now", "place": "outside"}, ("how windy is it outside",)),
    ("measure", {"what": "wind", "day": "tomorrow"}, ("how windy will it be tomorrow",)),
    (
        "measure",
        {"what": "humidity", "day": "now", "place": "outside"},
        (
            "how humid is it outside",
            "is it humid outside",
        ),
    ),
    (
        "measure",
        {"what": "uv"},
        (
            "what's the uv index",
            "how high is the uv index",
        ),
    ),
    ("measure", {"what": "uv", "day": "today"}, ("what's the uv today",)),
    ("measure", {"what": "uv", "day": "tomorrow"}, ("what's the uv index tomorrow",)),
    (
        "measure",
        {"what": "rain"},
        (
            "what's the chance of rain",
            "how likely is it to rain",
            "how much rain are we getting",
            "what are the chances of it raining",
            "how heavily will it rain",
        ),
    ),
    ("measure", {"what": "rain", "day": "today"}, ("what's the chance of rain today",)),
    (
        "measure",
        {"what": "rain", "day": "tomorrow"},
        (
            "what are the chances of rain tomorrow",
            "how likely is it that it will rain tomorrow",
            "how much rain will there be tomorrow",
            "what's the chance it will rain tomorrow",
            "how many millimetres of rain are we getting tomorrow",
        ),
    ),
    (
        "measure",
        {"what": "snow"},
        (
            "what's the chance of snow",
            "how much snow will we get",
        ),
    ),
    (
        "measure",
        {"what": "temperature", "day": "now", "place": "leeds", "known": "yes"},
        (
            "how warm is it in leeds",
            "what's the temperature in leeds",
        ),
    ),
    (
        "measure",
        {"what": "temperature", "day": "now", "place": "new york", "known": "yes"},
        ("how cold is it in new york",),
    ),
    (
        "measure",
        {"what": "temperature", "day": "tomorrow", "place": "leeds"},
        ("what's the temperature in leeds tomorrow",),
    ),
    ("measure", {"what": "snow", "day": "week"}, ("how likely is snow this week",)),
    (
        "measure",
        {"what": "high", "day": "week"},
        (
            "what's the warmest day",
            "what's the warmest day this week",
            "which day will be the hottest",
            "what day is going to be warmest",
            "when's the hottest day of the week",
        ),
    ),
    ("measure", {"what": "low", "day": "weekend"}, ("which day will be coldest at the weekend",)),
    ("measure", {"what": "wind", "day": "next-week"}, ("what's the windiest day next week",)),
    (
        "measure",
        {"what": "rain", "day": "week"},
        (
            "what day will it rain",
            "which days is it going to rain",
            "which days will it rain this week",
            "what days will be wet",
            "on what days will it rain",
        ),
    ),
    ("measure", {"what": "snow", "day": "week"}, ("which days will it snow",)),
    (
        "measure",
        {"what": "temperature", "day": "now", "place": "here", "known": "yes"},
        ("how warm is it in here",),
    ),
    (
        "measure",
        {"what": "temperature", "day": "now", "place": "the living room", "known": "yes"},
        ("how warm is it in the living room",),
    ),
    # sun
    (
        "sun",
        {"what": "sets"},
        (
            "when does the sun set",
            "when does the sun set today",
            "what time does the sun set",
            "what time is sunset",
            "when is sunset",
            "what time is the sunset tonight",
            "when does the sun go down",
            "when will the sun set",
            "how long until sunset",
        ),
    ),
    (
        "sun",
        {"what": "rises"},
        (
            "when does the sun rise",
            "what time does the sun come up",
            "when is sunrise",
            "when is dawn",
        ),
    ),
    (
        "sun",
        {"what": "rises", "day": "tomorrow"},
        (
            "when does the sun rise tomorrow",
            "what time is sunrise tomorrow",
        ),
    ),
    (
        "sun",
        {"what": "sets", "light": "yes"},
        (
            "when does it get dark",
            "what time does it get dark",
            "when will it get dark",
            "when is dusk",
        ),
    ),
    ("sun", {"what": "rises", "light": "yes"}, ("when does it get light",)),
    (
        "sun",
        {"what": "rises", "day": "tomorrow", "light": "yes"},
        ("when does it get light tomorrow",),
    ),
]


@pytest.mark.parametrize(("tool", "arguments", "asked"), UNDERSTOOD)
def test_what_a_question_is_about(tool: str, arguments: Arguments, asked: tuple[str, ...]) -> None:
    for text in asked:
        found = sentences().recognize(text, HALL) or sentences().recognize_last(text, HALL)
        assert [(m.tool_id, m.arguments) for m in found[:1]] == [
            (f"core.weather.{tool}", arguments)
        ], text


def test_what_is_not_about_the_weather() -> None:
    for text in (
        "what time is it",
        "how warm is the oven",
        "turn on the rain shower",
        "set the temperature to 20 degrees",
        "is it dinner time",
        "is it Friday today",
        "when does the bus leave",
        "play it's raining men",
        # A time that is not known is no place, and no more is another request.
        "what's the weather in the summer holidays when we are away",
        "what's the weather in Paris and turn on the lights if it gets dark",
        "will it rain in Paris and fly to the moon",
        "what's the weather at teatime",
    ):
        found = (*sentences().recognize(text, HALL), *sentences().recognize_last(text, HALL))
        assert not found, text


def test_a_place_is_all_of_its_words() -> None:
    for text, place in {
        "what's the weather in London tomorrow": "London",
        "what's the weather tomorrow in New York City": "New York City",
        "will it rain in Stratford upon Avon at the weekend": "Stratford upon Avon",
        "what's the weather like in The Hague right now": "The Hague",
        "is it raining at my mother's house": "my mother's house",
    }.items():
        found = sentences().recognize(text, HALL)
        assert found, text
        assert found[0].arguments["place"] == place


def test_all_that_can_be_asked_about_is_known() -> None:
    text = resources.files("seneschal.modules.skill_weather") / "sentences/en.json"
    data: dict[str, Any] = json.loads(text.read_text())
    tools = {tool.id: tool for tool in WeatherSkill.manifest().tools}
    things = {
        "core.weather.expect": judging.THINGS,
        "core.weather.when": {*judging.KINDS, "sun", "wind", "frost"},
        "core.weather.measure": set(MEASURES),
        "core.weather.sun": {"rises", "sets"},
    }
    for tool, intent in data["intents"].items():
        for group in intent["data"]:
            slots: Arguments = group.get("slots", {})
            assert set(slots) <= set(tools[tool].arguments)
            if tool in things:
                assert slots["what"] in things[tool]
    clock = Clock(NOW)
    for day in data["lists"]["weather_day"]["values"]:
        when = clock.said({"day": day["out"]})
        assert when is not None
        assert all(period.end > clock.at for period in when.periods), day
        # A name that is not known is today.
        assert day["out"] == "today" or when.periods[0].date > clock.today or len(when.periods) > 1


# Times.


def spans(when: When | None) -> list[str]:
    """From when until when each of some times is, as clocks at home have it."""
    assert when is not None

    def at_home(moment: Instant) -> str:
        at = moment.to_tz(ZONE)  # pyright: ignore[reportUnknownMemberType]
        return f"{at.day}/{at.month} {at.hour:02}:{at.minute:02}"

    return [f"{at_home(period.start)} - {at_home(period.end)}" for period in when.periods]


@pytest.mark.parametrize(
    ("said", "times"),
    [
        ({"day": "now"}, ["6/1 10:20 - 6/1 10:20"]),
        ({"day": "today"}, ["6/1 10:20 - 7/1 00:00"]),
        ({"day": "tomorrow"}, ["7/1 00:00 - 8/1 00:00"]),
        ({"day": "day-after"}, ["8/1 00:00 - 9/1 00:00"]),
        # Days of the week are the next of that name, and today's is next week's.
        ({"day": "friday"}, ["8/1 00:00 - 9/1 00:00"]),
        ({"day": "wednesday"}, ["13/1 00:00 - 14/1 00:00"]),
        ({"day": "next-friday"}, ["15/1 00:00 - 16/1 00:00"]),
        ({"day": "next-monday"}, ["11/1 00:00 - 12/1 00:00"]),
        ({"day": "weekend"}, ["9/1 00:00 - 10/1 00:00", "10/1 00:00 - 11/1 00:00"]),
        ({"day": "next-weekend"}, ["16/1 00:00 - 17/1 00:00", "17/1 00:00 - 18/1 00:00"]),
        # Days that are the same every year, and one that no forecast goes to.
        ({"day": "12-25"}, ["25/12 00:00 - 26/12 00:00"]),
        ({"day": "01-01"}, ["1/1 00:00 - 2/1 00:00"]),
        ({"day": "far"}, ["7/3 00:00 - 8/3 00:00"]),
        # Parts of a day.
        ({"part": "this-morning"}, ["6/1 10:20 - 6/1 12:00"]),
        ({"part": "morning"}, ["7/1 06:00 - 7/1 12:00"]),
        ({"part": "afternoon"}, ["6/1 12:00 - 6/1 18:00"]),
        ({"part": "tonight"}, ["6/1 18:00 - 7/1 06:00"]),
        ({"day": "tomorrow", "part": "morning"}, ["7/1 06:00 - 7/1 12:00"]),
        ({"day": "friday", "part": "evening"}, ["8/1 18:00 - 8/1 22:00"]),
        ({"day": "saturday", "part": "night"}, ["9/1 18:00 - 10/1 06:00"]),
        # Clock times are the next, and on another day those that people are up at.
        ({"hour": 5}, ["6/1 17:00 - 6/1 17:00"]),
        ({"hour": 8}, ["6/1 20:00 - 6/1 20:00"]),
        ({"hour": 10, "minute": 30}, ["6/1 10:30 - 6/1 10:30"]),
        ({"hour": 8, "half": "am"}, ["7/1 08:00 - 7/1 08:00"]),
        ({"hour": 17}, ["6/1 17:00 - 6/1 17:00"]),
        ({"hour": 0}, ["7/1 00:00 - 7/1 00:00"]),
        ({"hour": 12, "half": "pm"}, ["6/1 12:00 - 6/1 12:00"]),
        ({"day": "tomorrow", "hour": 5}, ["7/1 17:00 - 7/1 17:00"]),
        ({"day": "tomorrow", "hour": 9}, ["7/1 09:00 - 7/1 09:00"]),
        ({"day": "tomorrow", "part": "evening", "hour": 9}, ["7/1 21:00 - 7/1 21:00"]),
        # Dates are the next of that number, and of that month.
        ({"date": 6}, ["6/1 10:20 - 7/1 00:00"]),
        ({"date": 5}, ["5/2 00:00 - 6/2 00:00"]),
        ({"date": 31}, ["31/1 00:00 - 1/2 00:00"]),
        ({"date": 5, "month": 3}, ["5/3 00:00 - 6/3 00:00"]),
        # In a while, and until then.
        ({"ahead": 90}, ["6/1 11:50 - 6/1 11:50"]),
        ({"within": 120}, ["6/1 10:20 - 6/1 12:20"]),
    ],
)
def test_the_times_that_are_meant(said: Arguments, times: list[str]) -> None:
    assert spans(Clock(NOW).said(said)) == times


def test_a_time_that_was_not_said() -> None:
    assert Clock(NOW).said({}) is None
    assert spans(Clock(NOW).unsaid()) == ["6/1 10:20 - 7/1 00:00"]
    # Late in the evening it is the night and tomorrow, and "today" the night.
    late = Clock(NOW.add(hours=12))
    assert spans(late.unsaid()) == ["6/1 22:20 - 7/1 06:00", "7/1 00:00 - 8/1 00:00"]
    assert spans(late.said({"day": "today"})) == ["6/1 22:20 - 7/1 06:00"]
    # In the small hours, tonight is what is left of the night.
    early = Clock(NOW.subtract(hours=8))
    assert spans(early.said({"part": "tonight"})) == ["6/1 02:20 - 6/1 06:00"]
    assert spans(early.said({"part": "morning"})) == ["6/1 06:00 - 6/1 12:00"]


def test_weeks_and_weekends_by_the_day_that_it_is() -> None:
    def named(day: int, name: str, hour: int = 10) -> list[int]:
        clock = Clock(ZonedDateTime(2027, 1, day, hour, tz=ZONE))
        when = clock.said({"day": name})
        assert when is not None
        return [period.date.day for period in when.periods]

    # From a Saturday to a Monday, and late on the Sunday.
    assert named(9, "weekend") == [9, 10]
    assert named(9, "weekend", hour=21) == [10]
    assert named(10, "weekend") == [10]
    assert named(10, "weekend", hour=21) == [16, 17]
    assert named(11, "weekend") == [16, 17]
    assert [named(day, "next-weekend") for day in (8, 9, 10, 11)] == [[16, 17]] * 3 + [[23, 24]]
    # A week is the next seven days, and next week begins on a Monday.
    assert named(6, "week") == [6, 7, 8, 9, 10, 11, 12]
    assert named(6, "week", hour=21) == [7, 8, 9, 10, 11, 12, 13]
    assert named(6, "days") == [7, 8, 9]
    assert [named(day, "next-week")[0] for day in (6, 10, 11)] == [11, 11, 18]
    for n, name in enumerate(WEEKDAYS):
        assert named(3, name) == [4 + n]  # from a Sunday
