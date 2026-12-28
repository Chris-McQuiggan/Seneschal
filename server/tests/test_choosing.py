"""How people say which of several things they mean: on a display's screen, in its lists, among
its offers, or which display (design 12), driven through the reference client."""

from __future__ import annotations

import json
from importlib import resources
from typing import Any

import pytest
import seneschal_surface as surface

from seneschal.api import CountFact, Fact, ListValue, Outcome, RequestContext
from seneschal.core.characters import shipped_cast
from seneschal.core.conversation import _CHOICE_THING  # pyright: ignore[reportPrivateUsage]
from seneschal.modules.responder_templates import ResponderTemplatesSettings, TemplateResponder
from seneschal.modules.skill_display.choosing import (
    Things,
    aloud,
    choices,
    forms,
    lengths,
    parts,
    plain,
)
from tests.fakes.host import FakeHost
from tests.test_admin_api import Api
from tests.test_display import COMMANDS, Screen, nobody_else_understands, screen
from tests.test_surface import wait_for
from tests.test_timers import house, say

__all__ = ["house"]


FOLDER = resources.files("seneschal.modules.skill_display") / "sentences"
SENTENCES: dict[str, Any] = json.loads((FOLDER / "en.json").read_text("utf-8"))


def shown(*names: str) -> surface.ClientList:
    """What a screen shows, each thing with one name and its place as its value."""
    return surface.ClientList(
        values=tuple(
            surface.ListValue(value=f"v{n}", names=(name,)) for n, name in enumerate(names)
        )
    )


VIDEOS = shown(
    "How to Fix a Puncture in 5 Minutes | Halfords UK",
    "Fix a puncture \u2013 the easy way (2024)",
    "The 39 Steps: full film",
    "Crème brûlée, step by step",
)
PICK = surface.Command(
    id="pick",
    arguments={"item": "string"},
    sentences={"en": ("[open|play|show] {item}",)},
)


# How a name is said.


def test_a_name_counts_however_it_is_written() -> None:
    assert plain("  Crème Brûlée, Mum's!  ") == "creme brulee mums"
    assert plain("Salt & Vinegar") == "salt and vinegar"
    assert {"the 39 steps", "the thirty nine steps"} <= forms("The 39 Steps").keys()
    assert {"twenty one pilots", "21 pilots"} <= forms("Twenty-One Pilots").keys()


def test_a_part_of_a_name_says_something() -> None:
    found = parts("How to Fix a Puncture in 5 Minutes")
    assert {"fix", "puncture", "fix a puncture", "5 minutes", "five minutes"} <= found.keys()
    assert found.keys().isdisjoint({"how", "how to", "a", "a puncture", "fix a", "in 5"})


def test_the_most_exact_way_to_say_something_comes_first() -> None:
    things = Things(
        (
            ListValue(value="soup", names=("Leek  Soup",)),
            ListValue(value="first", names=("The First One", "soup")),
            ListValue(value="beef", names=("Lasagne (beef)",)),
            ListValue(value="veg", names=("Lasagne [vegetarian]",)),
        ),
        shown=True,
    )
    assert things.find("LEEK soup") == (0,)
    # A name before a place, and a whole name before a part of another.
    assert things.find("the first one") == (1,)
    assert things.find("soup") == (1,)
    assert things.find("first") == (0,)
    assert things.find("second") == (1,)
    assert things.find("last") == things.find("number 4") == things.find("fourth") == (3,)
    assert things.find("last song") == (3,)
    assert things.find("fifth") == ()
    assert things.find("lasagne") == (2, 3)
    assert things.find("vegetarian") == (3,)
    assert things.find("fish") is None
    # What is not on the screen has no place there, and a part of a name does not say it.
    listed = Things(things.items)
    assert listed.find("second") is None
    assert listed.find("vegetarian") is None
    assert listed.find("lasagne") == (2, 3)
    assert Things((), shown=True).find("last") == ()
    # "The last song" is then the one before.
    assert Things((), shown=True).find("last song") is None


def test_a_long_name_is_said_by_its_start() -> None:
    things = Things(VIDEOS.values, shown=True)
    names = set(things.names())
    assert {"how to fix a puncture", "39 steps", "thirty nine steps"} <= names
    # Fewer words are only a part of it: "open the garage door" is about something else.
    assert names.isdisjoint({"how to fix", "how to", "puncture", "step by step"})


def test_the_length_of_what_is_on_offer() -> None:
    assert {"twelve minutes", "twelve minute"} <= set(lengths(720))
    assert {"half an hour", "half hour", "thirty minute"} <= set(lengths(1800))
    assert {"one hour", "hour", "sixty minute"} <= set(lengths(3600))
    assert {"one and a half hour", "hour and a half", "ninety minute"} <= set(lengths(5400))
    assert {"ninety second", "minute and a half"} <= set(lengths(90))
    assert "one minute and five second" in lengths(65)


def test_names_are_read_out_when_they_tell_things_apart() -> None:
    puncture, easy = VIDEOS.values[0].names[0], VIDEOS.values[1].names[0]
    assert aloud([puncture, easy]) == ("How to Fix a Puncture in 5 Minutes", "Fix a puncture")
    assert aloud(["Lasagne (beef)", "Lasagne (fish)"]) == ("Lasagne (beef)", "Lasagne (fish)")
    assert aloud(["Lasagne", "lasagne"]) is None
    long = " ".join(["very"] * 12)
    assert aloud(["Soup", long]) is None
    assert aloud(["Soup", long], most_words=100) == ("Soup", long)


def test_the_answers_to_a_question_are_names_then_places() -> None:
    answers = choices([(("Beef", "second"), "b"), (("Veg",), "v")], (0, 1))
    assert (answers["beef"], answers["second"], answers["veg"]) == ("b", "b", "v")
    assert (answers["number two"], answers["last"], answers["top"]) == ("v", "v", "b")
    # By their places on the screen, when it shows more than fit.
    answers = choices([(("Beef",), "b"), (("Veg",), "v")], (1, 4))
    assert (answers["second"], answers["fifth"], answers["last"]) == ("b", "v", "v")
    assert "first" not in answers


# On a screen.


@pytest.fixture
async def kitchen(house: Api) -> Screen:
    found = await screen(house, "Family hub", "kitchen", device="dev-ka")
    await found.display.declare((*COMMANDS, PICK), replace=True)
    await found.display.set_lists({"item": VIDEOS})
    await wait_for(lambda: "core.display.kitchen.pick" in house.core.modules.tools())
    return found


@pytest.mark.parametrize(
    ("words", "value"),
    [
        ("open how to fix a puncture in five minutes halfords uk", "v0"),
        ("play how to fix a puncture", "v0"),
        ("play the thirty nine steps", "v2"),
        ("play the 39 steps", "v2"),
        ("open creme brulee step by step", "v3"),
        ("open the second one", "v1"),
        ("the second one", "v1"),
        ("play the 2nd video", "v1"),
        ("play number three", "v2"),
        ("play the last one", "v3"),
        ("the bottom one", "v3"),
        ("play the Halfords one", "v0"),
        ("play the easy way video", "v1"),
        ("play the one from Halfords", "v0"),
        ("could you play the video with the creme brulee, please", "v3"),
        ("on this screen, play the first video", "v0"),
        ("play the first video on the screen", "v0"),
        ("show the last one here", "v3"),
    ],
)
async def test_what_is_on_the_screen_is_said_by_name_place_or_part(
    house: Api, kitchen: Screen, words: str, value: str
) -> None:
    reply = await say(house, words, "dev-ka")
    assert reply.outcome_key == "core.display.done", words
    assert [i.arguments for i in kitchen.invoked] == [{"item": value}]


@pytest.mark.parametrize("words", ["open the garage door", "open puncture", "show the steps"])
async def test_a_few_words_of_a_name_are_not_the_screens(
    house: Api, kitchen: Screen, words: str
) -> None:
    await kitchen.display.set_lists({"item": shown("Paint the garage door in a day", "Steps")})
    await say(house, words, "dev-ka")
    assert [i.arguments for i in kitchen.invoked] == ([{"item": "v1"}] if "steps" in words else [])


async def test_the_character_asks_which_of_those_that_fit(house: Api, kitchen: Screen) -> None:
    async def asked(words: str, answer: str) -> Any:
        kitchen.invoked.clear()
        reply = await say(house, words, "dev-ka")
        assert reply.outcome_key == "core.display.which"
        assert reply.continue_conversation
        assert kitchen.invoked == []
        await say(house, answer, "dev-ka")
        return [i.arguments["item"] for i in kitchen.invoked], reply.text

    question = "Which would you like: How to Fix a Puncture in 5 Minutes or Fix a puncture?"
    for answer, value in (
        ("the Halfords one", "v0"),
        ("the easy way", "v1"),
        ("the second one", "v1"),
        ("the second video", "v1"),
        ("the last one please", "v1"),
        ("number one", "v0"),
    ):
        assert await asked("play the puncture video", answer) == ([value], question), answer
    assert await asked("play the puncture video", "never mind") == ([], question)

    # More than a few are on the screen, where each has its place.
    films = ("Jaws", "Big Night", "Big Fish", "The Big Sleep", "The Big Short", "The Big Chill")
    await kitchen.display.set_lists({"item": shown(*films)})
    more = "There are a few of those, on the screen. Which would you like?"
    assert await asked("play the big film", "the third one") == (["v2"], more)
    assert await asked("play the big film", "the last one") == (["v5"], more)
    assert await asked("play the big film", "the big sleep") == (["v3"], more)
    # Not one of those that fit, so a request of its own.
    assert await asked("play the big film", "the first one") == (["v0"], more)

    # Two of the same name are told apart by their place.
    await kitchen.display.set_lists({"item": shown("Pancakes", "Waffles", "pancakes")})
    assert await asked("open pancakes", "the third one") == (["v2"], more)


async def test_a_place_with_nothing_there(house: Api, kitchen: Screen) -> None:
    async def answered(*names: str) -> tuple[str, str]:
        await kitchen.display.set_lists({"item": shown(*names)})
        reply = await say(house, "open the fifth one", "dev-ka")
        return reply.outcome_key, reply.text

    none = "core.display.no_such_item"
    assert await answered("Jaws", "Big", "Heat") == (none, "There are only 3, I'm afraid.")
    assert await answered("Jaws") == (none, "There's only the one, I'm afraid.")
    empty = "There's nothing on the screen to choose from, I'm afraid."
    assert await answered() == (none, empty)
    assert kitchen.invoked == []
    # While the display cannot do it, that is what is said, and nobody is asked which.
    await kitchen.display.set_lists({"item": shown("Big Fish", "The Big Sleep")})
    await kitchen.display.set_availability({"pick": {"en": "The screen is locked."}})
    for words in ("open the fifth one", "open the big one"):
        reply = await say(house, words, "dev-ka")
        assert (reply.outcome_key, reply.continue_conversation) == ("core.display.not_here", False)
        assert "The screen is locked." in reply.text


@pytest.mark.parametrize("character_id", sorted(shipped_cast()))
def test_each_character_says_how_many_there_are(character_id: str) -> None:
    responder = TemplateResponder(FakeHost(), ResponderTemplatesSettings())
    responder.load_packs(character_id, shipped_cast()[character_id].packs)
    context = RequestContext(character_id=character_id, language="en", text="x")
    said: set[str] = set()
    for count in (0, 1, 3):
        facts: dict[str, Fact] = {"count": CountFact(value=count)}
        line = responder.respond(Outcome(key="core.display.no_such_item", facts=facts), context)
        assert line, count
        assert ("3" in line) == (count == 3)
        said.add(line)
    assert len(said) == 3


async def test_the_display_that_shows_as_many_is_meant(house: Api, kitchen: Screen) -> None:
    hall = await screen(house, "Hall display", "hall", area_id="hall")
    await hall.display.declare((*COMMANDS, PICK), replace=True)
    await hall.display.set_lists({"item": shown("Jaws", "Big", "Heat", "Alien", "Speed")})
    await wait_for(lambda: "core.display.hall.pick" in house.core.modules.tools())
    # Typed, with no room known: only the hall's shows a fifth.
    assert (await say(house, "open the fifth one")).outcome_key == "core.display.done"
    assert hall.invoked[-1].arguments == {"item": "v4"}
    # In the kitchen, the kitchen's is meant, which shows four.
    reply = await say(house, "open the fifth one", "dev-ka")
    assert (reply.outcome_key, reply.text) == (
        "core.display.no_such_item",
        "There are only 4, I'm afraid.",
    )
    # What is on the other one is there for whoever names that display.
    await say(house, "open the fifth one on the hall display", "dev-ka")
    await say(house, "in the hall, play Alien", "dev-ka")
    assert [i.arguments["item"] for i in hall.invoked] == ["v4", "v4", "v3"]
    assert kitchen.invoked == []


async def test_a_display_is_called_by_its_name_or_its_room(house: Api, kitchen: Screen) -> None:
    for where in (
        "on the family hub",
        "on the kitchen screen",
        "on the kitchen tablet",
        "in the kitchen",
        "on my kitchen display",
    ):
        await say(house, f"go home {where}", "dev-hall")
        await say(house, f"{where} go home", "dev-hall")
    assert len(kitchen.invoked) == 10
    # With two in the room, the character asks which.
    wall = await screen(house, "Wall panel", "wall", area_id="kitchen")
    reply = await say(house, "go home on the kitchen screen", "dev-hall")
    assert (reply.outcome_key, "Family hub or Wall panel" in reply.text) == (
        "core.display.ambiguous",
        True,
    )
    await say(house, "the wall panel", "dev-hall")
    assert (len(kitchen.invoked), len(wall.invoked)) == (10, 1)


# In a list that is not on the screen.


async def test_apps_of_one_name_are_asked_about(house: Api, kitchen: Screen) -> None:
    app = surface.Command(
        id="app", arguments={"app": "string"}, sentences={"en": ("start {app} app",)}
    )
    await kitchen.display.declare((*COMMANDS, app), replace=True)
    calendars = shown("Calendar (work)", "Calendar (home)", "Films", "films", "Photos & videos")
    await kitchen.display.set_lists({"app": calendars})
    await wait_for(lambda: "core.display.kitchen.app" in house.core.modules.tools())
    reply = await say(house, "start calendar app", "dev-ka")
    assert reply.text == "Which would you like: Calendar (work) or Calendar (home)?"
    await say(house, "the home one", "dev-ka")
    # Two of the same name cannot be told apart by asking: the first.
    await say(house, "start films app", "dev-ka")
    await say(house, "start photos and videos app", "dev-ka")
    assert [i.arguments["app"] for i in kitchen.invoked] == ["v1", "v2", "v4"]
    # They are not on the screen, so every one of them is named, however long its name.
    long = "Notes (the ones that everybody in the house may read and write in)"
    many = shown("Notes (a)", "notes (A)", "Notes (b)", "Notes (c)", long)
    await kitchen.display.set_lists({"app": many})
    reply = await say(house, "start notes app", "dev-ka")
    assert reply.text == f"Which would you like: Notes (a), Notes (b), Notes (c) or {long}?"
    await say(house, "the second one", "dev-ka")
    assert kitchen.invoked[-1].arguments == {"app": "v2"}
    # It is not on the screen, so it has no place there, nor is it said by a part of its name.
    for words in ("start second app", "start photos app"):
        assert (await say(house, words, "dev-ka")).outcome_key == "core.ha.done"


# Among offers.


def timer(id_: str, *names: str, duration: float | None = None) -> surface.Offer:
    return surface.Offer(id=id_, kind="timer", names=names, duration=duration)


async def test_a_timer_on_offer_is_said_by_name_or_length(house: Api, kitchen: Screen) -> None:
    async def accepted(*said: str) -> tuple[list[str], str]:
        kitchen.accepted.clear()
        replies = [await say(house, words, "dev-ka") for words in said]
        return list(kitchen.accepted), replies[-1].text

    await kitchen.display.set_offers((timer("t1", "pasta", duration=720), timer("t2", duration=90)))
    for words, offer in (
        ("start the pasta timer", "t1"),
        ("start the twelve minute timer", "t1"),
        ("start the 12 minute timer", "t1"),
        ("start the timer for the pasta", "t1"),
        ("start the ninety second timer", "t2"),
        ("begin the minute and a half timer on the kitchen screen", "t2"),
    ):
        assert (await accepted(words))[0] == [offer], words
    question = "Which would you like: pasta or one and a half minutes?"
    assert await accepted("start the timer") == ([], question)
    assert (await accepted("start the timer", "the pasta one"))[0] == ["t1"]
    assert (await accepted("start the timer", "the ninety second one"))[0] == ["t2"]
    assert (await accepted("start the timer", "the second"))[0] == ["t2"]
    # Two that sound the same: the newest. Two of one name are told apart by their lengths.
    await kitchen.display.set_offers((timer("t1", "rest"), timer("t2", "rest")))
    assert (await accepted("start the timer"))[0] == ["t2"]
    both = (timer("t1", "rest", duration=60), timer("t2", "rest", duration=300))
    await kitchen.display.set_offers(both)
    question = "Which would you like: one minute or five minutes?"
    assert await accepted("start the rest timer") == ([], question)
    # A length nobody offers is a new timer, not one of these.
    assert (await accepted("start a 7 minute timer"))[0] == []


async def test_an_offer_is_gone_by_the_time_of_the_answer(house: Api, kitchen: Screen) -> None:
    await kitchen.display.set_offers((timer("t1", "pasta"), timer("t2", "sauce")))
    assert (await say(house, "start the timer", "dev-ka")).outcome_key == "core.display.which"
    await kitchen.display.set_offers((timer("t2", "sauce"),))
    reply = await say(house, "pasta", "dev-ka")
    assert (reply.outcome_key, kitchen.accepted) == ("core.display.no_offer", [])


# In a region of a language.


async def test_a_regions_requests_have_its_languages_sentences(house: Api, kitchen: Screen) -> None:
    ours = surface.Command(
        id="telly", sentences={"en-GB": ("telly on", "go home, please"), "en": ("tv on",)}
    )
    await kitchen.display.declare((*COMMANDS, PICK, ours), replace=True)
    await wait_for(lambda: "core.display.kitchen.telly" in house.core.modules.tools())
    assert house.core.modules.health()["core.intent.templates"].state == "ok"
    nobody_else_understands(house)

    async def ran(text: str, language: str) -> str | None:
        kitchen.invoked.clear()
        await house.core.conversation.handle(
            house.core.known["isabeau"],
            text,
            language=language,
            conversation_id=f"c-{language}",
            device_id="dev-ka",
            satellite_id=None,
        )
        return kitchen.invoked[-1].command if kitchen.invoked else None

    for language in ("en-GB", "en_GB"):
        assert await ran("telly on in the kitchen", language) == "telly"
        assert await ran("tv on", language) == "telly"
        assert await ran("open the second one", language) == "pick"
        assert await ran("go home", language) == "go_home"
    assert await ran("telly on", "en") is None
    assert await ran("tv on", "en-AU") == "telly"


# The protocol's own rules.


def test_what_is_on_the_screen_is_a_list_of_its_own() -> None:
    fields = {"id": "x", "arguments": {"item": "string", "place": "string"}}
    for sentence in ("open {item}", "open { item : item }", "open {items:place}"):
        surface.Command.model_validate({**fields, "sentences": {"en": (sentence,)}})
    with pytest.raises(ValueError, match="fills the argument 'item'"):
        surface.Command.model_validate({**fields, "sentences": {"en": ("open {item:place}",)}})
    with pytest.raises(ValueError, match="cannot take any words"):
        surface.ListsUpdate.model_validate({"seq": 1, "lists": {"item": {"wildcard": True}}})
    for offer in ({"names": [" "]}, {"names": ["x"] * 9}, {"duration": 0}):
        with pytest.raises(ValueError, match="validation error"):
            surface.Offer.model_validate({"id": "o", "kind": "timer", **offer})


def test_the_words_for_a_thing_are_the_same_in_an_answer() -> None:
    """ "Play the second video" is the display's sentence, "the second video" may be an answer."""
    rules = SENTENCES["expansion_rules"]
    assert rules["display_thing"] == "(<display_shown>|<display_song>)"
    things = [t for r in ("display_shown", "display_song") for t in rules[r].strip("()").split("|")]
    assert len(things) > 20
    for thing in things:
        assert _CHOICE_THING.sub("", f"second {thing}") == "second", thing
