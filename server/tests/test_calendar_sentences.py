"""What people may say for `core.skill.calendar`: what each sentence asks for, and what is for
others."""

from __future__ import annotations

import pytest

from seneschal.api import ArgumentValue
from tests.fakes.calendars import sentences
from tests.fakes.house import HALL

type Arguments = dict[str, ArgumentValue]

FRI: Arguments = {"day": "friday"}
MINE: Arguments = {"whose": "mine"}
OURS: Arguments = {"whose": "ours"}
SAM: Arguments = {"who": "sam's"}

SAID: list[tuple[str, Arguments, tuple[str, ...]]] = [
    (
        "agenda",
        {"day": "today"},
        (
            "what's on today",
            "what's happening today",
            "what is going on today",
            "is there anything on today",
            "what's on the calendar today",
            "what's on the calendar for today",
            "what is there today on the calendar",
            "what does the calendar say today",
            "read out the calendar for today",
            "tell me what's on the calendar today",
            "what are the plans for today",
        ),
    ),
    (
        "agenda",
        {"day": "saturday"},
        ("do we have anything on Saturday", "what have we got on Saturday"),
    ),
    ("agenda", {}, ("what's on the calendar", "read me the calendar", "what's in the diary")),
    (
        "agenda",
        FRI,
        (
            "what's on on Friday",
            "what's on Friday",
            "anything on Friday",
            "what's planned for Friday",
        ),
    ),
    (
        "agenda",
        {"day": "weekend"},
        (
            "what's happening at the weekend",
            "what's on this weekend",
            "what's on over the weekend",
            "what's happening on the weekend",
        ),
    ),
    (
        "agenda",
        {"day": "week"},
        ("what's on this week", "what's on the calendar for the week ahead"),
    ),
    ("agenda", {"day": "next-week"}, ("what's happening next week",)),
    (
        "agenda",
        {"date": 14, "month": 3},
        (
            "what's on on the 14th of March",
            "what's on March 14th",
            "what's on on Sunday the 14th of March",
        ),
    ),
    ("agenda", {"month": 3}, ("what's on in March", "what's on the calendar in March")),
    (
        "agenda",
        {**FRI, "part": "evening"},
        ("what's on on Friday evening", "what's on the calendar Friday evening"),
    ),
    ("agenda", {"part": "tonight"}, ("what's on tonight", "what's happening tonight")),
    (
        "agenda",
        {**MINE, "day": "tomorrow"},
        (
            "what am I doing tomorrow",
            "what's on my calendar tomorrow",
            "what do I have on tomorrow",
            "what have I got tomorrow",
            "what does my day look like tomorrow",
            "do I have any appointments tomorrow",
        ),
    ),
    (
        "agenda",
        {**OURS, "day": "tomorrow"},
        (
            "what are we doing tomorrow",
            "what's the family doing tomorrow",
        ),
    ),
    (
        "agenda",
        {"who": "sam", **FRI},
        ("what is sam doing on Friday", "what's sam up to on Friday"),
    ),
    (
        "agenda",
        {**SAM, **FRI},
        ("what's on sam's calendar on Friday", "read sam's calendar for Friday"),
    ),
    ("agenda", {"who": "school", **FRI}, ("what's on the school calendar on Friday",)),
    (
        "next",
        {},
        ("what's next on the calendar", "what's the next appointment", "when is our next event"),
    ),
    (
        "next",
        MINE,
        ("when is my next appointment", "what's my next meeting", "what do I have on next"),
    ),
    (
        "free",
        {"day": "saturday", **OURS},
        ("are we free on Saturday", "are we busy on Saturday"),
    ),
    (
        "free",
        {**FRI, "part": "evening", **MINE},
        ("am I doing anything on Friday evening", "am I free on Friday evening"),
    ),
    ("free", {"who": "sam", "day": "tomorrow"}, ("is sam free tomorrow", "is sam busy tomorrow")),
    (
        "find",
        {"what": "the dentist"},
        ("is the dentist on the calendar", "when is the dentist on the calendar"),
    ),
    (
        "find",
        {"what": "the dentist", "maybe": "yes"},
        (
            "when is the dentist",
            "when's the dentist",
            "what time is the dentist",
            "what day is the dentist",
        ),
    ),
    (
        "find",
        {"what": "the bins", "maybe": "yes"},
        ("when do the bins go out", "when are the bins due"),
    ),
    (
        "find",
        {"what": "the dentist", "where": "yes", "maybe": "yes"},
        ("where is the dentist", "where's the dentist"),
    ),
    (
        "add",
        {"what": "dentist", **FRI, "hour": 3},
        (
            "add dentist to the calendar on Friday at three",
            "add dentist on Friday at three to the calendar",
            "put dentist on the calendar for Friday at 3 o'clock",
            "put dentist in the diary for Friday at 3",
            "stick dentist on the calendar at 3 on Friday",
            "could you add dentist to our calendar for Friday at three please",
            "schedule dentist for Friday at three",
            "add dentist on Friday at three",
            "add a dentist appointment for Friday at three",
        ),
    ),
    ("add", {"what": "meeting", **FRI, "hour": 3}, ("add a meeting on Friday at three",)),
    ("add", {"what": "the school play"}, ("add the school play to the calendar",)),
    (
        "add",
        {"what": "swimming", **MINE, "day": "saturday", "hour": 10, "to_hour": 11},
        (
            "put swimming on my calendar for Saturday from ten to eleven",
            "add swimming to my calendar on Saturday between ten and eleven",
        ),
    ),
    (
        "add",
        {"what": "gym", **SAM, "day": "tomorrow", "hour": 5, "half": "pm", "length": 90},
        ("add gym to sam's calendar tomorrow at 5 pm for an hour and a half",),
    ),
    (
        "add",
        {"what": "bins", "day": "tomorrow", "all_day": "yes"},
        ("add bins to the calendar tomorrow all day",),
    ),
    (
        "undo",
        {},
        ("undo that", "cancel that", "take that off again", "remove it from the calendar"),
    ),
    (
        "other",
        {"again": "yes", "hour": 4},
        (
            "at four",
            "no, at four",
            "make it four o'clock",
            "four o'clock",
            "four",
            "sorry, I meant at four",
        ),
    ),
    (
        "other",
        {"again": "yes", **FRI},
        ("on Friday", "and on Friday", "what about Friday", "no, on Friday"),
    ),
    ("other", {"again": "yes", "all_day": "yes"}, ("all day", "it's all day")),
    ("other", {"again": "yes", **MINE}, ("what about me",)),
]


@pytest.mark.parametrize(
    ("tool", "arguments", "text"),
    [(tool, arguments, text) for tool, arguments, texts in SAID for text in texts],
)
def test_what_is_said(tool: str, arguments: Arguments, text: str) -> None:
    context = HALL.model_copy(update={"text": text})
    found = [*sentences().recognize(text, context), *sentences().recognize_last(text, context)]
    assert found, text
    heard = {
        name: value.lower() if isinstance(value, str) else value
        for name, value in found[0].arguments.items()
        if name != "it"
    }
    assert (found[0].tool_id, heard) == (f"core.calendar.{tool}", arguments)


@pytest.mark.parametrize(
    "text",
    [
        "what's on",
        "what's next",
        "next",
        "what's on the list",
        "what's on the shopping list today",
        "add milk to the shopping list",
        "put milk on the list for Friday",
        "set a timer for ten minutes",
        "what's the weather on Friday",
        "will it rain on Saturday",
        "what's for dinner tomorrow",
        "show me the calendar",
        "open the calendar",
        "turn on the lights at four",
        "remind me to call the dentist on Friday at three",
        "play something on the kitchen speaker",
        "what time is it",
        "what day is it",
        "when is sunset",
        "when is it going to rain",
        "is it going to snow on Friday",
        "are the lights on",
        "where are you",
    ],
)
def test_what_is_for_others(text: str) -> None:
    context = HALL.model_copy(update={"text": text})
    assert [*sentences().recognize(text, context), *sentences().recognize_last(text, context)] == []
