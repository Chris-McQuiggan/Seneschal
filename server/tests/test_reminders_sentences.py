"""What people may say for `core.skill.reminders`: what each sentence asks for, and what is for
others."""

from __future__ import annotations

from functools import cache
from importlib import resources

import pytest

from seneschal.api import ArgumentValue, SlotList
from seneschal.modules.intent_templates import IntentTemplatesSettings, TemplateIntents
from seneschal.modules.skill_reminders import RemindersSkill
from tests.fakes.host import FakeHost
from tests.fakes.house import HALL

type Arguments = dict[str, ArgumentValue]

TOMORROW: Arguments = {"day": "tomorrow"}
BINS: Arguments = {"what": "take the bins out"}


@cache
def sentences() -> TemplateIntents:
    text = resources.files("seneschal.modules.skill_reminders") / "sentences/en.json"
    matcher = TemplateIntents(FakeHost(), IntentTemplatesSettings())
    tools = {tool.id: tool for tool in RemindersSkill.manifest().tools}
    assert matcher.load_sentences({"reminders": {"en": text.read_text()}}, tools) == ()
    rooms = (("kitchen", "kitchen"), ("study", "study"))
    matcher.set_slot_lists({"area": SlotList(values=rooms)})
    return matcher


SAID: list[tuple[str, Arguments, tuple[str, ...]]] = [
    (
        "alarms.set",
        {"hour": 7},
        (
            "set an alarm for seven",
            "set an alarm for 7",
            "wake me at seven",
            "wake me up at 7 o'clock",
            "get me up at seven",
            "set my alarm to seven",
            "I need to be up by seven",
            "alarm at seven",
        ),
    ),
    (
        "alarms.set",
        {"hour": 6, "minute": 30, **TOMORROW},
        (
            "wake me at half past six tomorrow",
            "set an alarm for 6:30 tomorrow",
            "set an alarm tomorrow at 6.30",
            "tomorrow at half past six wake me up",
        ),
    ),
    (
        "alarms.set",
        {"hour": 7, "part": "morning", **TOMORROW},
        (
            "wake me at seven tomorrow morning",
            "set an alarm for seven tomorrow morning",
            "wake me tomorrow morning at seven",
        ),
    ),
    (
        "reminders.instead",
        {"hour": 8},
        (
            "change it to eight",
            "set it to eight",
            "move it to eight",
            "make it eight",
            "push it back to eight",
        ),
    ),
    (
        "alarms.cancel",
        {"hour": 6, "minute": 30, "one": "yes"},
        ("cancel the half six one", "turn off the six thirty one", "delete my half past six one"),
    ),
    ("alarms.cancel", {"one": "yes", **TOMORROW}, ("cancel tomorrow's one",)),
    (
        "reminders.cancel",
        TOMORROW,
        ("skip tomorrow's reminder", "no reminder tomorrow", "skip the reminder tomorrow"),
    ),
    ("reminders.cancel", {"next": "yes", "scope": "next"}, ("skip my next reminder",)),
    (
        "alarms.change",
        {"hour": 6, "minute": 30, "to_hour": 7, "one": "yes"},
        ("move the half six one to seven", "change the six thirty one to seven"),
    ),
    (
        "reminders.instead",
        {"hours": 2},
        (
            "actually make that two hours",
            "no, two hours",
            "make it two hours",
            "I meant in 2 hours",
        ),
    ),
    ("alarms.set", {"hour": 6, "minute": 30}, ("set an alarm for half six", "wake me at half six")),
    ("reminders.undo", {"it": "it"}, ("cancel it", "turn it off", "turn off that", "delete that")),
    ("reminders.undo", {"it": "it", "undo": "yes"}, ("undo that", "take that back")),
    ("alarms.list", {}, ("how long until my alarm", "how long is it until my alarm goes off")),
    (
        "alarms.change",
        {"to_hour": 6, "to_part": "morning", "to_day": "tomorrow"},
        ("move my alarm to six tomorrow morning",),
    ),
    (
        "alarms.cancel",
        {"hour": 7, "part": "morning", **TOMORROW},
        ("cancel the alarm at seven tomorrow morning",),
    ),
    (
        "reminders.add",
        {"hour": 10, "part": "night", "day": "friday", **BINS},
        (
            "remind me to take the bins out at ten on Friday night",
            "remind me at ten on Friday night to take the bins out",
        ),
    ),
    (
        "later.add",
        {"request": "turn off the lights", "hour": 9, "part": "evening", **TOMORROW},
        ("turn off the lights at nine tomorrow evening",),
    ),
    ("alarms.set", {"hour": 7, "half": "am"}, ("set a 7 am alarm", "set an alarm for 7am")),
    (
        "alarms.set",
        {"hour": 7, "every": "weekdays"},
        (
            "set an alarm for seven every weekday",
            "set an alarm for seven on weekdays",
            "wake me at seven during the week",
            "set an alarm every weekday at seven",
        ),
    ),
    ("alarms.set", {"hour": 9, "every": "weekends"}, ("set an alarm for nine at weekends",)),
    (
        "alarms.set",
        {"hour": 7, "every": "monday,thursday"},
        (
            "set an alarm for seven every Monday and Thursday",
            "wake me at seven on Mondays and Thursdays",
        ),
    ),
    (
        "alarms.set",
        {"hour": 8, "minute": 15, "name": "school", "room": "kitchen"},
        (
            "set a school alarm in the kitchen for quarter past eight",
            "set a school alarm for quarter past eight in the kitchen",
        ),
    ),
    ("alarms.set", {"minutes": 20}, ("wake me in twenty minutes", "set an alarm for 20 minutes")),
    ("alarms.set", {"hour": 7, "everywhere": "yes"}, ("set an alarm for seven everywhere",)),
    ("alarms.set", {}, ("set an alarm", "wake me up")),
    (
        "alarms.list",
        {},
        (
            "what alarms are there",
            "what alarms do I have",
            "list my alarms",
            "when does my alarm go off",
            "what time is my alarm",
            "do I have any alarms",
            "is my alarm set",
        ),
    ),
    (
        "later.add",
        {"request": "turn off the lights", "hour": 10},
        (
            "turn off the lights at ten",
            "can you turn off the lights at ten please",
            "at ten, turn off the lights",
            "at 10 o'clock turn off the lights",
        ),
    ),
    (
        "later.add",
        {"request": "turn the heating on", "hour": 6, "minute": 30, **TOMORROW},
        (
            "turn the heating on at half past six tomorrow",
            "tomorrow at 6:30 turn the heating on",
        ),
    ),
    (
        "later.add",
        {"request": "play the radio", "hour": 8, "every": "day", "part": "morning"},
        ("play the radio at eight every morning", "every morning at eight play the radio"),
    ),
    (
        "later.add",
        {"request": "what's the weather", "hour": 7, "every": "weekdays"},
        ("what's the weather, every weekday at seven", "at seven on weekdays what's the weather"),
    ),
    ("later.add", {"request": "play the news", "every": "day"}, ("play the news every day",)),
    (
        "later.add",
        {"request": "turn off the lights", "hour": 10, "half": "pm"},
        ("turn off the lights at ten tonight", "at ten pm turn off the lights"),
    ),
    ("later.add", {"request": "lock up", "part": "tonight"}, ("lock up tonight",)),
    (
        "later.add",
        {"request": "lock up", "every": "rare", "hour": 9},
        ("lock up every month at nine",),
    ),
    (
        "later.list",
        {"day": "tonight", "loose": "yes"},
        ("what's planned for tonight", "what do we have planned for tonight"),
    ),
    ("later.list", {"loose": "yes"}, ("what's planned", "is there anything planned")),
    (
        "later.list",
        {},
        ("what are you going to do", "what have I scheduled", "what requests are there"),
    ),
    (
        "later.cancel",
        {"hour": 10},
        ("cancel what's planned for ten", "cancel whatever is planned at ten"),
    ),
    (
        "later.cancel",
        {"what": "turn off the lights", "loose": "yes"},
        (
            "don't turn off the lights after all",
            "don't turn off the lights",
            "you don't need to turn off the lights any more",
        ),
    ),
    (
        "later.cancel",
        {"what": "lights", "hour": 10, "loose": "yes"},
        ("cancel the lights at ten",),
    ),
    ("later.cancel", {"all": "yes"}, ("cancel all requests", "cancel everything planned")),
    ("alarms.list", {"next": "yes"}, ("when's my next alarm",)),
    ("alarms.list", {}, ("what time's my alarm", "when does my alarm go off")),
    (
        "alarms.list",
        TOMORROW,
        ("what time is my alarm tomorrow", "what time am I getting up tomorrow"),
    ),
    ("alarms.list", {"name": "school"}, ("when's the school alarm",)),
    ("reminders.list", {"what": "bin"}, ("when's the bin reminder",)),
    ("reminders.list", {"what": "the dog"}, ("did I set a reminder for the dog",)),
    ("reminders.list", {"what": "the cat"}, ("when are you reminding me about the cat",)),
    ("alarms.list", TOMORROW, ("what alarms are set for tomorrow", "is there an alarm tomorrow")),
    ("alarms.cancel", {}, ("cancel my alarm", "turn off my alarm", "delete the alarm")),
    (
        "alarms.cancel",
        {"hour": 7},
        ("cancel the seven o'clock alarm", "cancel my alarm for seven", "cancel my 7 alarm"),
    ),
    (
        "alarms.cancel",
        TOMORROW,
        (
            "no alarm tomorrow",
            "cancel tomorrow's alarm",
            "turn off the alarm for tomorrow",
            "don't wake me tomorrow",
            "I don't need an alarm tomorrow",
        ),
    ),
    ("alarms.cancel", {"name": "school"}, ("cancel the school alarm",)),
    ("alarms.cancel", {"next": "yes"}, ("cancel my next alarm",)),
    ("alarms.cancel", {"all": "yes"}, ("cancel all my alarms", "delete my alarms")),
    (
        "alarms.change",
        {"to_hour": 7, "to_minute": 30},
        ("move my alarm to half past seven", "change the alarm to 7:30"),
    ),
    ("alarms.change", {"hour": 7, "to_hour": 8}, ("change my seven o'clock alarm to eight",)),
    (
        "reminders.add",
        {**BINS, "hour": 7, "half": "pm", **TOMORROW},
        (
            "remind me to take the bins out tomorrow at seven pm",
            "remind me tomorrow at seven pm to take the bins out",
            "tomorrow at 7 pm remind me to take the bins out",
            "set a reminder to take the bins out tomorrow at 7pm",
            "don't let me forget to take the bins out tomorrow at seven pm",
        ),
    ),
    (
        "reminders.add",
        {"what": "check the oven", "minutes": 20},
        ("remind me in twenty minutes to check the oven", "remind me to check the oven in 20 min"),
    ),
    (
        "reminders.add",
        {"what": "check the oven", "hours": 1, "minutes": 30},
        ("remind me to check the oven in an hour and a half",),
    ),
    ("reminders.add", {"what": "call mum"}, ("remind me to call mum",)),
    (
        "reminders.add",
        {"what": "buy milk and eggs", "hour": 5},
        ("remind me to buy milk and eggs at 5",),
    ),
    (
        "reminders.add",
        {"what": "set the alarm", "hour": 10},
        ("remind me to set the alarm at ten",),
    ),
    ("reminders.add", {"what": "call mum", **TOMORROW}, ("remind me tomorrow to call mum",)),
    (
        "reminders.add",
        {"what": "feed the cat", "who": "sam", "hour": 6},
        ("remind Sam to feed the cat at six", "remind Sam at six to feed the cat"),
    ),
    (
        "reminders.add",
        {"what": "feed the cat", "who": "sam", "hour": 6, "room": "study"},
        ("remind Sam in the study to feed the cat at six",),
    ),
    (
        "reminders.add",
        {"what": "dinner is", "everyone": "yes", "that": "yes", "hour": 7},
        ("remind everyone that dinner is at seven",),
    ),
    (
        "reminders.add",
        {"what": "put the bins out", "every": "monday", "part": "evening"},
        (
            "remind me every Monday evening to put the bins out",
            "remind me to put the bins out every Monday in the evening",
        ),
    ),
    (
        "reminders.add",
        {"what": "renew the passport", "date": 14, "month": 3},
        ("remind me on the 14th of March to renew the passport",),
    ),
    (
        "reminders.add",
        {"what": "feed the cat", "event": "i get home"},
        ("remind me when I get home to feed the cat", "when I get home remind me to feed the cat"),
    ),
    ("reminders.add", {}, ("set a reminder",)),
    (
        "reminders.add",
        {"what": "pay the rent", "every": "rare"},
        ("remind me to pay the rent every month", "remind me every month to pay the rent"),
    ),
    ("alarms.set", {"hour": 7, "every": "rare"}, ("set an alarm for seven every other day",)),
    (
        "reminders.list",
        {},
        ("what are my reminders", "do I have any reminders", "what do I have to remember"),
    ),
    ("reminders.list", TOMORROW, ("what do I have to remember tomorrow",)),
    ("reminders.cancel", {"what": "the bins"}, ("cancel the reminder about the bins",)),
    ("reminders.cancel", {"what": "bins"}, ("cancel the bins reminder",)),
    ("reminders.cancel", {"all": "yes"}, ("cancel all my reminders",)),
    (
        "reminders.change",
        {"what": "the bins", "to_hour": 8},
        ("move the reminder about the bins to eight",),
    ),
    ("reminders.done", {}, ("done", "I've done it", "thank you", "okay", "will do")),
    ("reminders.again", {"again": "yes", "minutes": 10}, ("remind me again in ten minutes",)),
    ("reminders.again", {"again": "yes", **TOMORROW}, ("remind me again tomorrow",)),
    ("reminders.again", {}, ("later", "not now", "snooze")),
    ("reminders.undo", {"it": "it"}, ("cancel that", "no, scrap that")),
    ("reminders.instead", {"minute": 30}, ("no, half past", "half past")),
]


@pytest.mark.parametrize(
    ("tool", "arguments", "text"),
    [(tool, arguments, text) for tool, arguments, texts in SAID for text in texts],
)
def test_what_is_said(tool: str, arguments: Arguments, text: str) -> None:
    found = sentences().recognize(text, HALL.model_copy(update={"text": text}))
    if not tool.startswith("later."):  # which leaves what another tool takes to that
        found = tuple(match for match in found if match.tool_id != "core.later.add")
    assert found, text
    heard = {
        name: value.lower() if isinstance(value, str) else value
        for name, value in found[0].arguments.items()
    }
    assert (found[0].tool_id, heard) == (f"core.{tool}", arguments)


@pytest.mark.parametrize(
    ("text", "tool"),
    [
        ("remind me whenever it suits", "core.reminders.add"),
        ("set a reminder thingy", "core.reminders.add"),
        ("set an alarm for twenty five o'clock", "core.alarms.set"),
        ("wake me with the birds", "core.alarms.set"),
    ],
)
def test_what_nobody_else_understood(text: str, tool: str) -> None:
    context = HALL.model_copy(update={"text": text})
    assert sentences().recognize(text, context) == ()
    assert [m.tool_id for m in sentences().recognize_last(text, context)] == [tool]


@pytest.mark.parametrize(
    ("text", "arguments"),
    [
        ("seven", {"hour": 7}),
        ("no, half past seven", {"hour": 7, "minute": 30}),
        ("tomorrow", TOMORROW),
        ("make it eight in the evening", {"hour": 8, "half": "pm"}),
        ("the 12th of May at nine", {"date": 12, "month": 5, "hour": 9}),
        ("on Friday at nine", {"day": "friday", "hour": 9}),
    ],
)
def test_a_time_alone(text: str, arguments: Arguments) -> None:
    """It may put off what was just said, or say when something is to be; the skill knows."""
    found = sentences().recognize(text, HALL.model_copy(update={"text": text}))
    assert {m.tool_id: dict(m.arguments) for m in found}["core.reminders.instead"] == arguments


@pytest.mark.parametrize(
    "text",
    [
        "set a timer for ten minutes",
        "cancel the timer",
        "turn off the fire alarm",
        "set the burglar alarm",
        "turn off the lights in ten minutes",
        "set the heating to 20",
        "turn off the lights",
        "what's on my list",
        "add milk to the shopping list",
        "play the radio",
        "what's the weather",
        "open the calendar",
        "the second one",
        "good morning",
        "good night",
    ],
)
def test_what_is_for_others(text: str) -> None:
    assert sentences().recognize(text, HALL.model_copy(update={"text": text})) == ()
