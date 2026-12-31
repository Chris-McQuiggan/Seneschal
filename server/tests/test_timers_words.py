"""`core.skill.timers`: what people may say to it."""

from __future__ import annotations

import json
from dataclasses import replace
from importlib import resources

import pytest

from seneschal.api import AreaRef, SatellitePlace
from seneschal.modules.intent_templates import IntentTemplatesSettings, TemplateIntents
from seneschal.modules.skill_timers import TimersSkill, seconds
from seneschal.modules.skill_timers.lists import Here, Timer
from seneschal.modules.skill_timers.words import Way, Words, words_for
from tests.fakes.assist import recognised
from tests.fakes.host import FakeHost
from tests.fakes.house import HALL

type Arguments = dict[str, object]

AREAS = ("kitchen", "study", "living room", "sam's bedroom")


@pytest.fixture(scope="module")
def recognizer() -> TemplateIntents:
    file = resources.files("seneschal.modules.skill_timers") / "sentences" / "en.json"
    r = TemplateIntents(FakeHost(), IntentTemplatesSettings())
    lists = {
        "area": {"values": [{"in": n, "out": n} for n in AREAS]},
        "floor": {"values": [{"in": n, "out": n} for n in ("upstairs", "first floor")]},
    }
    sources = {
        "timers": {"en": file.read_text(encoding="utf-8")},
        "core": {"en": json.dumps({"lists": lists})},
    }
    assert r.load_sentences(sources, {t.id: t for t in TimersSkill.manifest().tools}) == ()
    return r


def understood(recognizer: TemplateIntents, said: str) -> list[tuple[str, Arguments]]:
    return [
        (m.tool_id.removeprefix("core.timers."), dict(m.arguments))
        for m in recognizer.recognize(said, HALL.model_copy(update={"text": said}))
    ]


@pytest.mark.parametrize(
    ("said", "where"),
    [
        ("set a ten minute timer", {}),
        ("Set a timer for ten minutes in the kitchen.", {"room": "kitchen"}),
        ("set a timer in the kitchen for ten minutes", {"room": "kitchen"}),
        ("could you set a ten minute timer for the kitchen please", {"room": "kitchen"}),
        ("set a ten minute timer for the pasta", {"name": "pasta"}),
        ("set a ten minute timer called pasta", {"name": "pasta"}),
        (
            "set a ten minute timer in the kitchen for the pasta",
            {"room": "kitchen", "name": "pasta"},
        ),
        # Where else it rings.
        ("set a ten minute timer and ring it in the study too", {"ring": "study"}),
        ("set a ten minute timer and make it go off in the study", {"ring": "study"}),
        ("set a ten minute timer that rings in the study", {"ring": "study"}),
        ("set a ten minute timer and ring everywhere", {"ring": "*"}),
        ("set a ten minute timer and let everyone know when it's done", {"ring": "*"}),
        ("set a ten minute timer and tell me when it's done", {"ring": "here"}),
        ("set a ten minute timer and tell me in the study when it's done", {"ring": "study"}),
        ("set a ten minute timer and tell the study when it's ready", {"ring": "study"}),
        ("set a ten minute timer and ring it upstairs too", {"floor": "upstairs"}),
        ("set a ten minute timer and ring it on the first floor", {"floor": "first floor"}),
        ("set a ten minute timer and ring it downstairs", {"storey": "downstairs"}),
        (
            "set a ten minute timer in the kitchen and let me know here when it is ready",
            {"room": "kitchen", "ring": "here"},
        ),
        (
            "set a ten minute timer and ring it in the kitchen and sam's bedroom",
            {"ring": "kitchen", "also": "sam's bedroom"},
        ),
        (
            "set a ten minute timer for the pasta in the kitchen and ring it in the study as well",
            {"name": "pasta", "room": "kitchen", "ring": "study"},
        ),
        # Instead of one room.
        (
            "set a ten minute timer in the kitchen and the study",
            {"room": "kitchen", "ring": "study"},
        ),
        ("set a ten minute timer here and in the study", {"ring": "study"}),
        ("set a ten minute timer everywhere", {"ring": "*"}),
        ("set a timer in every room for ten minutes", {"ring": "*"}),
        ("set a ten minute timer upstairs", {"floor": "upstairs"}),
        # A room nobody has.
        ("set a ten minute timer in the garden", {"nowhere": "garden"}),
        (
            "set a timer for ten minutes in the kitchen and ring it in the garden",
            {"room": "kitchen", "nowhere": "garden"},
        ),
    ],
)
def test_a_timer_and_where_it_rings(
    recognizer: TemplateIntents, said: str, where: Arguments
) -> None:
    assert understood(recognizer, said) == [("start", {"minutes": 10, **where})]


@pytest.mark.parametrize(
    ("said", "asked"),
    [
        ("ring it in the study too", {"ring": "study"}),
        ("also ring my timer here", {"ring": "here"}),
        ("ring it here and in the study", {"ring": "here", "also": "study"}),
        ("ring the timer upstairs", {"floor": "upstairs"}),
        ("ring the pasta timer everywhere", {"name": "pasta", "ring": "*"}),
        ("ring the ten minute timer in the study", {"name": "ten minute", "ring": "study"}),
        ("make the kitchen timer go off in the study", {"name": "kitchen", "ring": "study"}),
        ("let it ring in the kitchen as well", {"ring": "kitchen"}),
        ("ring it in the garden", {"nowhere": "garden"}),
        # Who is told.
        ("tell me when the timer is done", {"ring": "here"}),
        ("tell me when the pasta timer's done", {"name": "pasta", "ring": "here"}),
        ("let me know in the study when the timer goes off", {"ring": "study"}),
        (
            "let the kitchen and the study know when the timer's up",
            {"ring": "kitchen", "also": "study"},
        ),
        ("tell upstairs when the timer finishes", {"floor": "upstairs"}),
        ("when the timer is done tell everyone", {"ring": "*"}),
        ("when the pasta timer ends let me know here", {"name": "pasta", "ring": "here"}),
        # Which may be about something else.
        ("tell me when it's done", {"ring": "here", "it": "yes"}),
        ("tell everyone when it is ready", {"ring": "*", "it": "yes"}),
        (
            "tell the kitchen when the pasta's ready",
            {"name": "pasta", "ring": "kitchen", "it": "yes"},
        ),
        ("let me know when the washing is done", {"name": "washing", "ring": "here", "it": "yes"}),
        # No longer.
        ("don't ring it in the study anymore", {"change": "remove", "ring": "study"}),
        (
            "don't ring the pasta timer upstairs",
            {"change": "remove", "name": "pasta", "floor": "upstairs"},
        ),
        ("do not ring it anywhere else", {"change": "remove"}),
        ("only ring it here", {"change": "only", "ring": "here"}),
        ("ring the timer only here", {"change": "only", "ring": "here"}),
    ],
)
def test_where_a_running_timer_rings(
    recognizer: TemplateIntents, said: str, asked: Arguments
) -> None:
    assert understood(recognizer, said) == [("ring", asked)]


@pytest.mark.parametrize(
    ("said", "name"),
    [
        ("stop", None),
        ("Stop!", None),
        ("stop it", None),
        ("be quiet", None),
        ("that's enough", None),
        ("stop ringing", None),
        ("turn that off", None),
        ("stop the timer", None),
        ("turn the timers off", None),
        ("stop the alarm", None),
        ("stop the pasta timer", "pasta"),
        ("turn off the pasta timer", "pasta"),
    ],
)
def test_ending_it(recognizer: TemplateIntents, said: str, name: str | None) -> None:
    named = {} if name is None else {"name": name}
    assert ("silence", named) in understood(recognizer, said)


@pytest.mark.parametrize(
    "said",
    [
        "tell the kitchen the timer is done",
        "tell everyone dinner is ready",
        "tell me a joke",
        "tell me when it rains",
        "ring the kitchen",
        "ring mum",
        "ring the doorbell",
        "stop the music",
        "stop the kitchen lights",
        "set the pasta timer to ring louder",
        # A set time, or something to do then.
        "set a timer until half past ten",
        "set an alarm for seven",
        "remind me in ten minutes to take the bread out",
        "give me ten minutes",
        "give me a minute",
        # Nobody asks for one.
        "do not set a timer for ten minutes",
        "it's too bright, timer for ten minutes",
        "do you think I should set a timer for ten minutes",
        "have I set a timer for ten minutes",
        "do not start a pasta timer for ten minutes",
        # Several at once.
        "set a timer for five and ten minutes",
        "set two timers for five minutes",
        # What is added to is no timer.
        "add milk to the shopping list",
        "add five apples to the shopping list",
        "play the second one",
        "open the second one",
        "is the door open",
        "how long until sunset",
        "when is dinner",
    ],
)
def test_what_is_for_something_else(recognizer: TemplateIntents, said: str) -> None:
    assert understood(recognizer, said) == []


HALF_PAST: Arguments = {"hours": 1, "minutes": 30}

STARTED: dict[str, Arguments] = {
    "set a timer for ten minutes": {"minutes": 10},
    "set the timer to 10 minutes": {"minutes": 10},
    "set a 10-minute timer": {"minutes": 10},
    "set timer 10 minutes": {"minutes": 10},
    "timer ten minutes": {"minutes": 10},
    "ten minute timer": {"minutes": 10},
    "I need a timer for ten minutes": {"minutes": 10},
    "can you set a timer for ten": {"minutes": 10},
    "set another timer for five minutes": {"minutes": 5},
    "set another for ten minutes": {"minutes": 10},
    "add another one for two hours": {"hours": 2},
    "set one more for ten minutes": {"minutes": 10},
    # How long.
    "start a timer for an hour and a half": HALF_PAST,
    "set a timer for one hour thirty minutes": HALF_PAST,
    "set a timer for one and a half hours": HALF_PAST,
    "set a timer for 1.5 hours": {"minutes": 90},
    "set a timer for an hour twenty": {"hours": 1, "minutes": 20},
    "set a timer for 5 minutes and 30 seconds": {"minutes": 5, "seconds": 30},
    "set a timer for five minutes and thirty": {"minutes": 5, "seconds": 30},
    "set a timer for five minutes and one second": {"minutes": 5, "seconds": 1},
    "set a timer for an hour and ten": {"hours": 1, "minutes": 10},
    "set a timer for an hour and one minute": {"hours": 1, "minutes": 1},
    "set a timer for two hours and 90 minutes": {"hours": 2, "minutes": 90},
    "set a timer for two and a half minutes": {"minutes": 2, "seconds": 30},
    "set a timer for a couple of minutes": {"minutes": 2},
    "set a timer for three quarters of an hour": {"minutes": 45},
    "set a 90 second timer": {"seconds": 90},
    # What for.
    "set a pasta timer for five minutes": {"minutes": 5, "name": "pasta"},
    "set a five minute pasta timer": {"minutes": 5, "name": "pasta"},
    "set a timer for five minutes for the pasta": {"minutes": 5, "name": "pasta"},
    "set a timer for the pasta for five minutes": {"minutes": 5, "name": "pasta"},
    "set a timer called green tea for five minutes": {"minutes": 5, "name": "green tea"},
    "set a timer for the eggs for ten": {"minutes": 10, "name": "eggs"},
    "I need a timer for the eggs six minutes": {"minutes": 6, "name": "eggs"},
    "set a timer for pasta twenty five minutes": {"minutes": 25, "name": "pasta"},
    "set a timer for twenty five minutes": {"minutes": 25},
    "time the eggs for ten minutes": {"minutes": 10, "name": "eggs"},
    "set a 7-up timer for ten minutes": {"minutes": 10, "name": "7-up"},
    # Without the word.
    "start a countdown from ten minutes": {"minutes": 10},
    "count down from ten minutes": {"minutes": 10},
    "time ten minutes": {"minutes": 10},
    "let me know in ten minutes": {"minutes": 10},
    "tell me when ten minutes are up": {"minutes": 10},
    "remind me in ten minutes": {"minutes": 10},
    "wake me up in twenty minutes": {"minutes": 20},
    "set an alarm for ten minutes": {"minutes": 10},
    # Without how long.
    "set a timer": {},
    "timer": {},
    "start the timer": {"the": "yes"},
    "set a pasta timer": {"name": "pasta"},
    "start the pasta timer": {"name": "pasta", "the": "yes"},
    "set a timer for the pasta": {"name": "pasta"},
    "set a timer in the kitchen": {"room": "kitchen"},
}


@pytest.mark.parametrize("said", STARTED)
def test_starting_one(recognizer: TemplateIntents, said: str) -> None:
    assert understood(recognizer, said) == [("start", STARTED[said])]


#: Which of the timers that run.
WHICH: dict[str, Arguments] = {
    "the timer": {},
    "a timer": {"any": "yes"},
    "one of my timers": {"any": "yes"},
    "the pasta timer": {"name": "pasta"},
    "the timer for the pasta": {"name": "pasta"},
    "the timer called bread and butter": {"name": "bread and butter"},
    "the ten minute timer": {"of_minutes": 10},
    "the 10-minute timer": {"of_minutes": 10},
    "the timer for ten minutes": {"of_minutes": 10},
    "the kitchen timer": {"name": "kitchen"},
    "the timer in the kitchen": {"room": "kitchen"},
    "the last timer": {"newest": "yes"},
    "the other timer": {"other": "yes"},
    # Several.
    "my timers": {"every": "here"},
    "both timers": {"every": "here"},
    "timers": {"every": "here"},
    "all timers": {"every": "all"},
    "all the timers in the kitchen": {"room": "kitchen", "every": "all"},
    "both of my timers": {"every": "here"},
    "the running timers": {"every": "here"},
    "all active timers": {"every": "all"},
    # Several of a name or a length, or of more than one name.
    "the egg timers": {"name": "egg", "every": "here"},
    "both egg timers": {"name": "egg", "every": "here"},
    "both of the egg timers": {"name": "egg", "every": "here"},
    "all the egg timers": {"name": "egg", "every": "all"},
    "the egg timers in the kitchen": {"name": "egg", "room": "kitchen", "every": "here"},
    "the five minute timers": {"of_minutes": 5, "every": "here"},
    "all five minute timers": {"of_minutes": 5, "every": "all"},
    "the pasta and rice timers": {"name": "pasta and rice", "every": "here"},
    # Those spoken of last.
    "it": {"it": "it"},
    "that": {"it": "that"},
    "them": {"it": "them"},
    "them both": {"it": "them"},
    "both of them": {"it": "them"},
    "all of those": {"it": "them"},
    "the pasta one": {"name": "pasta", "it": "it"},
    "the four minute one": {"of_minutes": 4, "it": "it"},
    "the second one": {"nth": 2, "it": "it"},
    "the first": {"nth": 1, "it": "it"},
    "the other one": {"it": "it", "other": "yes"},
    "one of them": {"it": "it", "any": "yes"},
}


@pytest.mark.parametrize("said", WHICH)
def test_which_one(recognizer: TemplateIntents, said: str) -> None:
    which = WHICH[said]
    for ask in ("cancel", "stop"):
        assert ("cancel", which) in understood(recognizer, f"{ask} {said}")
    assert understood(recognizer, f"pause {said}") == [("pause", which)]
    assert understood(recognizer, f"resume {said}") == [("resume", which)]


CHANGED: dict[str, Arguments] = {
    "add five minutes": {"way": "add", "minutes": 5},
    "add five minutes to the timer": {"way": "add", "minutes": 5},
    "add another five minutes to the pasta timer": {"way": "add", "minutes": 5, "name": "pasta"},
    "add a minute": {"way": "add", "minutes": 1},
    "one more minute": {"way": "add", "minutes": 1, "bare": "yes"},
    "another five minutes": {"way": "add", "minutes": 5, "bare": "yes"},
    "give me five more minutes": {"way": "add", "minutes": 5},
    "snooze": {"way": "snooze"},
    "snooze the alarm": {"way": "snooze"},
    "snooze for ten minutes": {"way": "snooze", "minutes": 10},
    "wake me again in ten minutes": {"way": "snooze", "minutes": 10},
    "give it five more minutes": {"way": "add", "minutes": 5, "it": "it"},
    "add five minutes to them": {"way": "add", "minutes": 5, "it": "them"},
    "extend both of them by five minutes": {"way": "add", "minutes": 5, "it": "them"},
    "take a minute off them both": {"way": "take", "minutes": 1, "it": "them"},
    "make them a minute shorter": {"way": "take", "minutes": 1, "it": "them"},
    "give the first one five more minutes": {"way": "add", "minutes": 5, "nth": 1, "it": "it"},
    "extend the timer by five minutes": {"way": "add", "minutes": 5},
    "make the timer five minutes longer": {"way": "add", "minutes": 5},
    "add five minutes to both timers": {"way": "add", "minutes": 5, "every": "here"},
    "give the egg and rice timers two more minutes": {
        "way": "add",
        "minutes": 2,
        "name": "egg and rice",
        "every": "here",
    },
    "extend the timer": {"way": "add"},
    "give me a bit more time": {"way": "add"},
    # What may be a timer's name, or not.
    "five more minutes for the eggs": {"way": "add", "minutes": 5, "name": "eggs", "maybe": "yes"},
    "add five minutes to the oven": {"way": "add", "minutes": 5, "name": "oven", "maybe": "yes"},
    "take two minutes off": {"way": "take", "minutes": 2},
    "take five minutes off the timer": {"way": "take", "minutes": 5},
    "shorten the timer": {"way": "take"},
    # For another length.
    "make it fifteen minutes": {"way": "to", "minutes": 15, "it": "it"},
    "make it fifteen": {"way": "to", "number": 15, "it": "it"},
    "change the pasta timer to fifteen minutes": {"way": "to", "minutes": 15, "name": "pasta"},
    "no, fifteen minutes": {"way": "to", "minutes": 15, "bare": "yes"},
    "no I said fifteen": {"way": "to", "number": 15, "bare": "yes"},
    "sorry, I meant fifteen": {"way": "to", "number": 15, "bare": "yes"},
    # Anew.
    "restart the timer": {"way": "again"},
    "reset the timer": {"way": "over"},
    "start it over": {"way": "over", "it": "it"},
}


@pytest.mark.parametrize("said", CHANGED)
def test_more_time_or_less(recognizer: TemplateIntents, said: str) -> None:
    assert understood(recognizer, said) == [("change", CHANGED[said])]


ASKED: dict[str, Arguments] = {
    "how long is left on the timer": {},
    "how much time is left on the pasta timer": {"name": "pasta"},
    "how long is left on the ten minute timer": {"of_minutes": 10},
    "how long till the pasta timer goes off": {"name": "pasta"},
    "when does the timer go off": {},
    "is the pasta timer done": {"name": "pasta"},
    "how's the pasta timer doing": {"name": "pasta"},
    "check the timer": {},
    "timer status": {},
    "when will it go off": {"it": "it"},
    "what time will it go off": {"it": "it"},
    "what time does the pasta timer end": {"name": "pasta"},
    "when do they go off": {"it": "them"},
    "how long do they have left": {"it": "them"},
    "are they done": {"it": "them"},
    "how long is left on the other one": {"it": "it", "other": "yes"},
    "what about the pasta one": {"name": "pasta", "it": "it"},
    # Of all of them.
    "how long is left": {"bare": "yes"},
    "how much longer": {"bare": "yes"},
    "how long have I got": {"bare": "yes"},
    "what timers are running": {"every": "all"},
    "how many timers do I have": {"every": "all"},
    "is there a timer running": {"every": "all"},
    "list my timers": {"every": "all"},
    "how long is left on my timers": {"every": "all"},
    "how long until the timers go off": {"every": "all"},
    "are the timers done": {"every": "all"},
    "how long is left on both timers": {"every": "here"},
    "how long is left on the pasta and rice timers": {"name": "pasta and rice", "every": "here"},
    "how long until the pasta and rice timers are done": {
        "name": "pasta and rice",
        "every": "here",
    },
    "when will the five minute timers go off": {"of_minutes": 5, "every": "here"},
    # What may be a timer's name, or not.
    "is the pasta ready": {"name": "pasta", "maybe": "yes"},
    "when are the eggs done": {"name": "eggs", "maybe": "yes"},
    "how long until the eggs are done": {"name": "eggs", "maybe": "yes"},
    "how long left on pasta": {"name": "pasta", "maybe": "yes"},
    "is the washing done yet": {"name": "washing", "maybe": "yes"},
}


@pytest.mark.parametrize("said", ASKED)
def test_how_long_is_left(recognizer: TemplateIntents, said: str) -> None:
    assert understood(recognizer, said) == [("left", ASKED[said])]


def test_a_number_alone_is_not_one_second_or_minute(recognizer: TemplateIntents) -> None:
    """ "Five minutes and one" goes on: "… for the eggs"."""
    for said in ("set a timer for five minutes and one", "set a timer for an hour and one"):
        assert understood(recognizer, said) == []


OTHER: dict[str, tuple[str, Arguments]] = {
    # What was just done.
    "cancel": ("cancel", {"it": "done"}),
    "undo that": ("cancel", {"it": "undo"}),
    "undo": ("cancel", {"it": "undo"}),
    "bring it back": ("cancel", {"it": "undo"}),
    "go on": ("resume", {"it": "paused"}),
    "resume": ("resume", {"it": "paused"}),
    # In other words.
    "I don't need the timer any more": ("cancel", {}),
    "get rid of the timer": ("cancel", {}),
    "stop timing": ("cancel", {}),
    "put the timer on hold": ("pause", {}),
    "start the timer again": ("resume", {}),
    "keep the timer going": ("resume", {}),
}


@pytest.mark.parametrize("said", OTHER)
def test_other_ways(recognizer: TemplateIntents, said: str) -> None:
    assert understood(recognizer, said) == [OTHER[said]]


# What Home Assistant is told instead.


def english() -> Words:
    words = words_for("en-GB")
    assert words is not None
    return words


WORDS = english()


def told(text: str) -> tuple[str, Arguments]:
    """What Home Assistant's own sentences make of what it is told."""
    found = recognised(text)
    assert found is not None, text
    assert found["match"], text
    intent = str(found["intent"]["name"]).removeprefix("Hass").removesuffix("Timer")
    return intent, {name: said["value"] for name, said in found["details"].items()}


@pytest.mark.parametrize("name", [None, "pasta", "chicken in the oven", "mac and cheese", "7-up"])
@pytest.mark.parametrize("length", [1, 45, 60, 90, 600, 605, 3600, 5400, 7384, 100 * 3600])
def test_starting_one_in_its_words(length: int, name: str | None) -> None:
    intent, said = told(WORDS.start(length, name))
    assert (intent, said.pop("name", None)) == ("Start", name)
    assert seconds(said) == length


INTENTS: dict[Way, str] = {
    "cancel": "Cancel",
    "pause": "Pause",
    "resume": "Unpause",
    "add": "Increase",
    "take": "Decrease",
    "left": "Status",
}
KITCHEN = SatellitePlace(device_id="k", entity_id="assist_satellite.k", name="K", area_id="kitchen")
AREAS_THERE = (AreaRef(id="kitchen", name="Kitchen", aliases=("Scullery",)),)


def timer(name: str | None = None, length: float = 600, at: SatellitePlace = KITCHEN) -> Timer:
    return Timer(
        timer_id="t",
        list_id="timer_list.k",
        satellite=at,
        name=name,
        length=length,
        left=length,
        status="active",
        area_id=at.area_id,
    )


def called(way: Way, one: Timer) -> list[Arguments]:
    """What Home Assistant hears of the only timer there is, by each way to call it."""
    heard: list[Arguments] = []
    if way == "resume":
        one = replace(one, status="paused")
    for calling in WORDS.calling(way, one, [one], Here(KITCHEN, "kitchen", {}), AREAS_THERE):
        for part in WORDS.amounts(300) if way in {"add", "take"} else [""]:
            intent, said = told(WORDS.about(way, calling, part))
            assert intent.removeprefix("Timer") == INTENTS[way], calling
            assert said.pop("minutes", None) == (5 if part else None)
            heard.append(said)
    return heard


@pytest.mark.parametrize("way", INTENTS)
def test_every_way_to_call_one_is_understood(way: Way) -> None:
    room, by = {"area": "Kitchen"}, "start_minutes"
    assert called(way, timer("Pasta")) == [{"name": "Pasta"}, {}, {by: 10}, room]
    assert called(way, timer(length=5400)) == [{}, {by: 90}, room]
    assert called(way, timer(length=3600)) == [{}, {"start_hours": 1}, room]
    assert called(way, timer(length=605)) == [{}, room]  # it is said in one unit only
    # Asked of a name, it takes one that a room or a length has for that.
    for name in ("kitchen", "Scullery", "ten minute"):
        assert ({"name": name} in called(way, timer(name))) == (way != "left")
    # It does not hear a comma, and so never finds one with it.
    assert {"name": "peas, carrots"} not in called(way, timer("peas, carrots"))
    assert called(way, timer("peas, carrots"))[0] == {}


@pytest.mark.parametrize("amount", [1, 45, 60, 90, 300, 3600, 5400, 6000, 7500, 7384])
def test_an_amount_in_its_words(amount: int) -> None:
    said = [told(WORDS.about("add", "the timer", part)) for part in WORDS.amounts(amount)]
    assert {intent for intent, _ in said} == {"Increase"}
    assert sum(seconds(slots) for _, slots in said) == amount


def test_cancelling_all_of_them_in_its_words() -> None:
    assert told(WORDS.cancel_all()) == ("CancelAllTimers", {})


def test_one_that_is_on_no_list() -> None:
    for name, length, slots in (
        ("pasta", 0, {"name": "pasta"}),
        ("kitchen", 0, {"area": "Kitchen"}),  # as it was said: it may be either
        (None, 600, {"start_minutes": 10}),
        (None, 605, {}),
        (None, 0, {}),
    ):
        assert told(WORDS.about("cancel", WORDS.unlisted(name, length))) == ("Cancel", slots)


@pytest.mark.parametrize(
    ("said", "heard"),
    [
        ("ten minutes", {"minutes": 10}),
        ("Ten.", {"minutes": 10}),
        ("half an hour please", {"minutes": 30}),
        ("make it an hour and a half", HALF_PAST),
        ("for 90 seconds", {"seconds": 90}),
        ("five more minutes", {"minutes": 5}),
        ("another five minutes", {"minutes": 5}),
        ("ten minutes for the eggs", {"minutes": 10, "name": "eggs"}),
        ("set a timer for ten minutes", {"minutes": 10}),
        ("no idea", None),
        ("what time is it", None),
        ("the pasta one", None),
    ],
)
def test_how_long_somebody_answers(said: str, heard: Arguments | None) -> None:
    assert WORDS.heard(said) == heard


def test_a_language_it_has_no_words_in() -> None:
    assert words_for("xx") is None
    assert words_for("en_AU") is not None
