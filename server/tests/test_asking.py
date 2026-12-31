"""Requests to Home Assistant's own agent: how they are put to it, and what it is never given.

Its looser matcher passes over words that it does not know and acts on the rest, so the tables
here are the requests of a home that must reach it, and those that must not."""

from __future__ import annotations

import json
import re
from importlib import resources
from typing import Any, cast

import pytest

from seneschal.api import DurationFact, Outcome, RequestContext, Standing, TextFact
from seneschal.modules.skill_homeassistant import HomeAssistantSkill, HomeAssistantSkillSettings
from seneschal.modules.skill_homeassistant.asking import Asking, asking
from seneschal.modules.skill_homeassistant.deciding import MOST_PARTS
from tests.fakes.assist import DEVICES, HouseHa, answered, house, recognised


def how() -> Asking:
    found = asking("en-GB")
    assert found is not None
    return found


async def ask(text: str, ha: HouseHa | None = None, **context: object) -> tuple[Outcome, HouseHa]:
    host, home = house()
    if ha is not None:
        host.ha = home = ha
    skill = HomeAssistantSkill(host, HomeAssistantSkillSettings())
    told = RequestContext.model_validate(
        {"character_id": "a", "language": "en", "text": text, "device_id": "d", **context}
    )
    return await skill.run("core.ha.delegate", {"text": text}, told), home


#: Said as Home Assistant says it, or in words that it makes proper sense of: sent at once.
AT_ONCE = [
    "turn on the lights",
    "turn it off",
    "turn off the kitchen lights",
    "turn on the kitchen light",
    "set the study lights to blue",
    "close the blinds in the living room",
    "what's the temperature",
    "which lights are on",
    "turn off all the lights upstairs",
    "is the garage door open",
    "lock the doors",
    "volume up",
]

#: What Home Assistant is given for a request that is recognised first.
GIVEN = {
    # In one of its sentences, with what is in the home.
    "turn on the reading lamp": ["turn on the reading lamp"],
    "unlock the front door": ["unlock the front door"],
    "start the robovac": ["start the robovac"],
    "movie night": ["movie night"],
    "turn on the reeding lamp": ["turn on the reeding lamp"],
    # Without what changes nothing.
    "please could you turn on the reading lamp for me": [
        "please could you turn on the reading lamp for me"
    ],
    "excuse me, can I turn on the reading lamp": ["turn on the reading lamp"],
    "please may we close the living room blinds": ["close the living room blinds"],
    "excuse me, could you open the garage door": ["open the garage door"],
    "turn on the kitchen lights right now": ["turn on the kitchen lights"],
    "no, turn on the lights": ["turn on the lights"],
    "also turn off the fan": ["turn off the fan"],
    "turn the lights off again": ["turn the lights off"],
    "turn off the lights when you can": ["turn off the lights"],
    "is the front door still locked": ["is the front door locked"],
    "is the garage door open or not": ["is the garage door open"],
    # After a while.
    "turn off the lights in ten minutes": ["turn off the lights in ten minutes"],
    "turn off the lights in half an hour": ["turn off the lights in 30 minutes"],
    "turn off the lights in three quarters of an hour": ["turn off the lights in 45 minutes"],
    "turn off the lights in a quarter of an hour": ["turn off the lights in 15 minutes"],
    "turn off the lights in an hour and a half": ["turn off the lights in 1 hour and 30 minutes"],
    "turn off the lights in one and a half hours": ["turn off the lights in 1 hour and 30 minutes"],
    "turn off the lights in two and a half hours": [
        "turn off the lights in two hours and 30 minutes"
    ],
    "turn off the lights in two and a half minutes": [
        "turn off the lights in two minutes and 30 seconds"
    ],
    "turn off the lights in a couple of hours": ["turn off the lights in 2 hours"],
    "turn off the lights an hour from now": ["turn off the lights in 1 hour"],
    "turn off the lights ten minutes from now": ["turn off the lights in ten minutes"],
    "turn off the lights in an hour": ["turn off the lights in 1 hour"],
    "turn off the lights in 100 minutes": ["turn off the lights in 100 minutes"],
    "turn off the lights in 120 minutes": ["turn off the lights in 2 hours"],
    "turn off the lights in 137 minutes": ["turn off the lights in 2 hours and 17 minutes"],
    "in half an hour put the reading light on": ["in 30 minutes turn the reading lamp on"],
    # Any words, where it has a sentence that takes them.
    "play some jazz in the kitchen": ["play some jazz in the kitchen"],
    "add milk to the shopping list": ["add milk to the shopping list"],
    "add milk and eggs to the shopping list": ["add milk and eggs to the shopping list"],
    "broadcast don't turn off the lights": ["broadcast don't turn off the lights"],
    "broadcast can I open the garage door": ["broadcast can I open the garage door"],
    # In its own words.
    "turn on the telly": ["turn on the TV"],
    "hoover the kitchen": ["vacuum the kitchen"],
    "send the robovac home": ["return the robovac to base"],
    "send the robovac back to its dock": ["return the robovac to base"],
    "dock the robovac": ["return the robovac to base"],
    "who's home": ["who is home"],
    "kill the lights": ["turn off the lights"],
    "speak up": ["turn up the volume"],
    "is it any warmer in the study": ["what's the temperature in the study"],
    "speak a bit louder please": ["turn up the volume"],
    "talk more quietly": ["turn down the volume"],
    "turn yourself down a bit": ["turn down the volume"],
    "put the lights on": ["turn the lights on"],
    "put on the lights": ["turn on the lights"],
    "turn on some lights in the kitchen": ["turn on the lights in the kitchen"],
    "open the living room blinds halfway": ["set the living room blinds to 50 percent"],
    "half open the living room blinds": ["set the living room blinds to 50 percent"],
    "turn off the fans everywhere": ["turn off all the fans"],
    "set the lights to 50 percent in the kitchen": ["set the lights in the kitchen to 50 percent"],
    "set the temperature to 21 in the kitchen": ["set the temperature in the kitchen to 21"],
    "set the reading lamp at 50 percent": ["set the reading lamp to 50 percent"],
    "dim the kitchen lights to 20 percent": ["set the kitchen lights to 20 percent"],
    "turn the reading lamp down to 10 percent": ["set the reading lamp to 10 percent"],
    "set the lights to 50 percent": ["set the brightness to 50 percent"],
    "turn the heating up to 21 degrees": ["set the temperature to 21 degrees"],
    "set the living room to 20 degrees": ["set the living room temperature to 20 degrees"],
    "make sure the front door is locked": ["lock the front door"],
    "make sure the garage door is closed": ["close the garage door"],
    "make sure the kitchen lights are off": ["turn off the kitchen lights"],
    "do I have any lights on": ["are any lights on"],
    "did I leave any windows open": ["are any windows open"],
    "did I leave the garage door open": ["is the garage door open"],
    "have I left the lights on": ["are any lights on"],
    "did you turn off the lights": ["are all the lights off"],
    "did you turn the reading lamp off": ["is the reading lamp off"],
    "did I lock the front door": ["is the front door locked"],
    "have I shut the garage door": ["is the garage door closed"],
    "tell me if the front door is locked": ["is the front door locked"],
    "can you check the garage door is closed": ["is the garage door closed"],
    "are the lights on in the kitchen": ["are any lights on in the kitchen"],
    "are the doors locked": ["are all the doors locked"],
    "is it raining": ["what's the weather"],
    "is it cold outside": ["what's the weather"],
    "what's it like outside": ["what's the weather"],
    "what's the outside temperature": ["what's the weather"],
    "what's the weather like today": ["what's the weather"],
    "is it cold in here": ["what's the temperature"],
    "what's the humidity in the study": ["what's the study humidity"],
    "how humid is it in the study": ["what's the study humidity"],
    "what's the battery level of the robovac": ["what's the robovac battery"],
    "is it warm in the kitchen": ["what's the temperature in the kitchen"],
    # By what else it may go by.
    "start movie night": ["activate movie night"],
    "it's time for movie night": ["activate movie night"],
    "turn on the reading light": ["turn on the reading lamp"],
    "turn on the kitchen lamps and the study light": [
        "turn on the kitchen lamps",
        "turn on the study light",
    ],
    # Several in one, each with what it leaves to the others to say.
    "lock the front door and turn off the kitchen lights": [
        "lock the front door",
        "turn off the kitchen lights",
    ],
    "turn off the kitchen lights and the study lights": [
        "turn off the kitchen lights",
        "turn off the study lights",
    ],
    "turn off the kitchen lights, the study lights and the reading lamp": [
        "turn off the kitchen lights",
        "turn off the study lights",
        "turn off the reading lamp",
    ],
    "turn on the lights in the living room and the kitchen": [
        "turn on the lights in the living room",
        "turn on the lights in the kitchen",
    ],
    "turn on the kitchen and study lights": ["turn on the kitchen lights", "turn on study lights"],
    "turn the kitchen and study lights off": [
        "turn the kitchen lights off",
        "turn study lights off",
    ],
    "turn the kitchen lights on and the study lights off": [
        "turn the kitchen lights on",
        "turn the study lights off",
    ],
    "set the lights to 50 percent in the kitchen and the study": [
        "set the lights in the kitchen to 50 percent",
        "set the lights in the study to 50 percent",
    ],
    "movie night and lock the front door": ["movie night", "lock the front door"],
    "kill the study lights and the lamp": ["turn off the study lights", "turn off the lamp"],
    "turn off the lights in ten minutes and close the blinds": [
        "turn off the lights in ten minutes",
        "close the blinds",
    ],
    "is the front door locked and are the blinds closed": [
        "is the front door locked",
        "are all the blinds closed",
    ],
    "is the reading lamp on and the front door locked": [
        "is the reading lamp on",
        "is the front door locked",
    ],
    "Turn on the lights. Close the garage door!": ["Turn on the lights", "Close the garage door"],
    # What is done later has its time beside it, also where that is set apart.
    "turn on the lights and in half an hour, turn off the fan": [
        "turn on the lights",
        "in 30 minutes, turn off the fan",
    ],
    # A question about somebody goes on.
    "did you turn off the lights and lock the front door": [
        "are all the lights off",
        "is the front door locked",
    ],
    "have I shut the garage door and locked the front door": [
        "is the garage door closed",
        "is the front door locked",
    ],
    "it's time to lock the front door": ["lock the front door"],
}

#: What Home Assistant would act on, and must never be given; with what to say of it, after
#: `core.ha.`.
KEPT = {
    "don't unlock the front door": "left_alone",
    "do not open the garage door": "left_alone",
    "in ten minutes don't unlock the front door": "left_alone",
    "leave the lights on": "left_alone",
    "keep the front door locked": "left_alone",
    "unlock the front door at seven": "no_match.later",
    "turn on the lights at half past seven": "no_match.later",
    "turn on the kitchen lights tonight": "no_match.later",
    "open the garage door tomorrow at eight": "no_match.later",
    "turn the lights off after dinner": "no_match.later",
    "turn on the lights until ten": "no_match.later",
    "turn on the lights for ten minutes": "no_match.later",
    "turn off the lights and the fan at ten": "no_match.later",
    "at seven, turn on the lights": "no_match.later",
    "tomorrow morning, open the garage door": "no_match.later",
    "before bed, lock the front door": "no_match.later",
    "turn on the lights, tomorrow at seven": "no_match.later",
    "never unlock the front door": "no_match.rule",
    "unlock the front door when Sam comes home": "no_match.rule",
    "when Sam comes home, unlock the front door": "no_match.rule",
    "when it gets dark turn on the lights": "no_match.rule",
    "if it rains tomorrow, close the garage door": "no_match.rule",
    "turn on the lights if it gets dark": "no_match.rule",
    "turn on the lights every evening": "no_match.rule",
    "from now on turn off the lights": "no_match.rule",
    "tell me when the garage door opens": "no_match.rule",
    "turn off the lights and never turn them on again": "no_match.rule",
    "turn off all the lights except the kitchen": "no_match.except",
    "turn off the lights but not the reading lamp": "no_match.except",
    "open the garage door a little": "no_match.amount",
    "turn on the kitchen lights a bit": "no_match.amount",
    "remind me to turn off the lights": "no_match.reminder",
    "wake me up at seven": "no_match.reminder",
    "set an alarm for six": "no_match.reminder",
    "what alarms do I have": "no_match.reminder",
    "who opened the garage door": "no_match.question",
    "why are the lights on": "no_match.question",
    "what is the time in half an hour": "no_match.question",
    "when did I lock the front door": "no_match.question",
    "should I open the garage door": "no_match.question",
    "can I open the garage door": "no_match.question",
    "ok so can I open the garage door and turn on the lights": "no_match.question",
    # Whatever is said before it, which is left out with "can I" where that is mere politeness.
    "excuse me, can I open the garage door": "no_match.question",
    "good morning, can we unlock the front door please": "no_match.question",
    "please may I open the garage door": "no_match.question",
    "sorry, could I just unlock the front door": "no_match.question",
    "also can I open the garage door": "no_match.question",
    "hi, should I open the garage door": "no_match.question",
    "in ten minutes can I open the garage door": "no_match.question",
    "may we unlock the front door now please": "no_match.question",
    "is it safe to open the garage door": "no_match.question",
    # What somebody is to do, or how: no order, whatever it is about.
    "show me how to open the garage door": "no_match.question",
    "tell me how to turn on the kitchen lights": "no_match.question",
    "where's the button to unlock the front door": "no_match.question",
    "what's the best way to turn on the lights and open the garage door": "no_match.question",
    "give me time to open the garage door": "no_match",
    "the kids want to turn on the lights and open the garage door": "no_match",
    "tell Sam to turn on the lights and unlock the front door": "no_match",
    # Nor is more of a question.
    "did you turn on the lights and unlock the front door": "no_match.several",
    # There is one thing to do, which comes first.
    "cancel open the garage door": "no_match.several",
    "unlock the front door close the blinds": "no_match.several",
    "unlock the front door cancel": "no_match.several",
    "turn on the lights turn off the fan": "no_match.several",
    "in ten minutes turn on the lights, turn off the fan": "no_match.several",
    "the song open the garage door": "no_match",
    "the words, open the garage door": "no_match",
    "unlock the front door tell me how to": "no_match",
    "next time open the garage door": "no_match.rule",
    "unlock the front door, next time": "no_match.rule",
    "unlock the front door, no": "left_alone",
    "open the garage door. Wait, stop.": "left_alone",
    "open the garage door, no, the front gate": "no_match.several",
    "how do I open the garage door": "no_match.question",
    "what happens if I open the garage door": "no_match.question",
    "what's on the shopping list": "no_match.question",
    "who is the king": "no_match.question",
    "what's the difference between lamps and lights": "no_match.question",
    "what's the weather tomorrow": "no_match.now_only",
    "will it rain": "no_match.now_only",
    "do I need an umbrella": "no_match.now_only",
    "what was the temperature yesterday": "no_match.now_only",
    "turn on the kitchen lights and tell me a joke": "no_match.several",
    "turn off the kitchen lights and don't lock the front door": "no_match.several",
    "in ten minutes lock the front door and turn off the lights": "no_match.several",
    "I already turned off the lights": "no_match",
    "I wonder if I should unlock the front door": "no_match",
    "Sam unlocked the front door": "no_match",
    "I can't open the garage door": "no_match",
    "the lights are too bright": "no_match",
    "stop turning the lights on": "no_match",
    "unlock the front door for Sam": "no_match",
    "lock everything": "no_match",
    "meet me at seven": "no_match",
    "tell me a joke": "no_match",
    # Not known in this home: these have a name to say.
    "unlock the frnt door": "error.no_valid_targets",
    "turn on the disco ball": "error.no_valid_targets",
}

#: What cannot be placed in a request, as it is said back.
UNKNOWN = {
    "turn on the disco ball": "disco ball",
    "turn on the wine cellar light": "wine cellar light",
    "unlock the frnt door": "frnt door",
    "what's the weather in Paris": "Paris",
    "what time is it in New York": "New York",
    "where is Sam": "Sam",
    "what's the battery on the outside sensor": "outside sensor",
    "turn on the reading lump": "reading lump",
    "in ten minutes turn on the disco ball": "disco ball",
    # A character is nothing that can be switched on.
    "turn on Isabeau": "Isabeau",
}


@pytest.mark.parametrize("text", AT_ONCE)
async def test_what_leaves_nothing_to_guess_is_sent_at_once(text: str) -> None:
    out, ha = await ask(text)
    assert ha.asked == [text]
    assert out.severity == "info"
    # It is asked about once, at the same time, for the words of the reply.
    assert [payload["sentences"] for kind, payload in ha.sent if "debug" in kind] == [[text]]
    assert "get_states" not in {kind for kind, _ in ha.sent}


@pytest.mark.parametrize("text", GIVEN)
async def test_a_request_is_put_in_words_home_assistant_has(text: str) -> None:
    out, ha = await ask(text)
    assert ha.asked == GIVEN[text]
    assert out.severity == "info", out


@pytest.mark.parametrize("text", KEPT)
async def test_what_home_assistant_could_misread_is_not_given_to_it(text: str) -> None:
    out, ha = await ask(text)
    assert ha.asked == []
    assert out.key == f"core.ha.{KEPT[text]}"
    assert {spec.key for spec in HomeAssistantSkill.manifest().outcomes} >= {out.key}


#: What nobody means as an order: before one, it says something else about it.
PHRASES = """
    should I|do you think I should|do I need to|how do I|show me how to|tell me how to|what if I
    where's the button to|what's the best way to|is it ok to|I wonder whether to|did you|have I
    he said to|Sam said to|he wants to|the kids want to|I was about to|I forgot to|I can't
    I don't want to|nobody can|you must not|never|don't|do not|there's no need to|I'd rather not
    remind me to|tell Sam to|ask Sam to|pretend to|let Sam|imagine I|give me time to|when I
    if it rains|when Sam comes home|next time|tomorrow|at seven
""".strip().replace("\n", "|")
NO_ORDERS = [said.strip() for said in PHRASES.split("|")]


@pytest.mark.parametrize("before", NO_ORDERS)
async def test_no_door_moves_unless_that_is_asked_for(before: str) -> None:
    """However speech-to-text sets it apart, and beside whatever is asked for."""
    for door in ("open the garage door", "unlock the front door"):
        for text in (
            f"{before} {door}",
            f"{before}, {door}",
            f"{before} {door} and turn on the lights",
            f"turn on the lights and {before} {door}",
            f"turn on the lights, {before}, {door}",
            f"{before} turn on the lights and {door}",
        ):
            out, ha = await ask(text)
            assert [sent for sent in ha.asked if "door" in sent] == [], text
            assert out.severity == "warning" or out.key == "core.ha.left_alone", text


@pytest.mark.parametrize("text", UNKNOWN)
async def test_what_cannot_be_placed_is_said_back(text: str) -> None:
    out, ha = await ask(text)
    assert (out.key, ha.asked) == ("core.ha.error.no_valid_targets", [])
    assert out.facts["unknown"].model_dump()["value"] == UNKNOWN[text]


#: Whether a text is one request as it stands, or only a part of one.
STANDS: dict[Standing, list[str]] = {
    "yes": [
        "turn off the lights",
        "turn off the kitchen lights",
        "what's the temperature",
        "which lights are on",
        "add milk to the shopping list",
        "turn off the lights in ten minutes",
        "never mind",
        # A scene is started by its name.
        "Movie night",
    ],
    # Its strict sentences have no words for these, but they are plainly about a home, whether or
    # not there is such a thing in it.
    "likely": [
        "turn it off",
        "dim the lights",
        "turn on the disco ball",
        "unlock the frnt door",
        "open the pod bay doors",
    ],
    # This may be something else that is started.
    "perhaps": ["start the dooberry"],
    # What comes after these may be for then too.
    "open": ["in ten minutes, turn off the lights", "in ten minutes turn off the lights"],
    "no": [
        # What a request is about. Home Assistant would turn these on.
        "kitchen lights",
        "the reading lamp",
        "the kitchen",
        "the front door",
        "the lights",
        "eggs to the shopping list",
        "eggs",
        "turn",
        # What more may belong to.
        "in ten minutes",
        # What is not to be done, or not now.
        "don't turn on the lights",
        "turn off the lights at ten",
        "if it's dark turn on the lights",
        # Several, or none.
        "turn off the kitchen lights and the study lights",
        "who opened the garage door",
        "it's dark in here",
        "wash your hands",
        "hurry up",
        "",
    ],
}


@pytest.mark.parametrize(("stands", "text"), [(s, t) for s, texts in STANDS.items() for t in texts])
async def test_what_is_a_request_as_it_stands(stands: Standing, text: str) -> None:
    host, home = house()
    skill = HomeAssistantSkill(host, HomeAssistantSkillSettings())
    told = RequestContext(character_id="a", language="en", text=text, device_id="d")
    assert await skill.standing(text, told) == stands
    assert home.asked == []  # nothing is done


@pytest.mark.parametrize("text", ["set it to nine", "change it to 8", "make that twenty please"])
async def test_a_number_of_nothing_is_not_sent(text: str) -> None:
    host, home = house()
    skill = HomeAssistantSkill(host, HomeAssistantSkillSettings())
    told = RequestContext(character_id="a", language="en", text=text, device_id="d")
    assert (await skill.run("core.ha.delegate", {}, told)).key == "core.ha.no_match"
    assert home.asked == []


@pytest.mark.parametrize("text", ["turn it down to three", "set the lamp to nine", "turn it off"])
def test_a_number_that_says_of_what(text: str) -> None:
    how = asking("en")
    assert how is not None
    assert not how.only_a_number(text)


@pytest.mark.parametrize("text", ["what's the weather in reeding", "how warm is it in reeding"])
async def test_a_town_is_no_device_that_sounds_like_it(text: str) -> None:
    """There is a reading lamp, which "turn on the reeding lamp" is taken for."""
    host, home = house()
    skill = HomeAssistantSkill(host, HomeAssistantSkillSettings())
    told = RequestContext(character_id="a", language="en", text=text, device_id="d")
    outcome = await skill.run("core.ha.delegate", {}, told)
    assert outcome.key == "core.ha.error.no_valid_targets"
    assert outcome.facts["unknown"] == TextFact(value="reeding")
    assert home.asked == []


@pytest.mark.parametrize(
    "text",
    [
        "what's the humidity in the kitchen",
        "how humid is it in the kitchen",
        "what's the battery level of the front door",
        "is the robovac using power",
    ],
)
async def test_what_would_be_passed_over_is_not_asked(text: str) -> None:
    """The looser matcher says that the kitchen's speaker plays, or that the door is locked."""
    host, home = house()
    skill = HomeAssistantSkill(host, HomeAssistantSkillSettings())
    told = RequestContext(character_id="a", language="en", text=text, device_id="d")
    assert (await skill.run("core.ha.delegate", {}, told)).key == "core.ha.no_match.question"
    assert home.asked == []


async def test_nothing_is_a_request_that_home_assistant_says_nothing_of() -> None:
    host, home = house()
    skill = HomeAssistantSkill(host, HomeAssistantSkillSettings())
    told = RequestContext(character_id="a", language="en", text="", device_id="d")
    text = "turn off the lights"
    assert await skill.standing(text, told.model_copy(update={"language": "xx"})) == "no"
    home.connected = False
    assert await skill.standing(text, told) == "no"


@pytest.mark.parametrize(
    ("text", "times"),
    [
        ("turn on the kitchen lights and the study lights", 0),
        ("turn on the lights at seven", 0),
        ("who opened the garage door", 0),
        ("turn on the disco ball", 1),
        ("turn on the ceiling lamp, the disco ball and the wine cellar light", 1),
    ],
)
async def test_what_is_in_the_home_is_looked_up_once_and_only_for_a_name(
    text: str, times: int
) -> None:
    _, ha = await ask(text)
    assert [kind for kind, _ in ha.sent].count("get_states") == times


def data() -> dict[str, Any]:
    path = resources.files("seneschal.modules.skill_homeassistant") / "asking.json"
    return json.loads(path.read_text("utf-8"))["en"]


def test_every_rewording_has_an_example() -> None:
    """A rule that nothing here uses may never have worked."""
    used: set[str] = set()
    for text in GIVEN:
        for part in (text, *how().parts(text)):
            other = how().bare(part)
            for said, instead in data()["instead"]:
                after = re.sub(said, instead, other, flags=re.IGNORECASE)
                if after != other:
                    used.add(said)
                other = after
            used |= {said for said, _ in data()["or"] if re.search(said, other, re.IGNORECASE)}
    rules = [said for said, _ in (*data()["instead"], *data()["or"])]
    assert [rule for rule in rules if rule not in used] == []


def test_the_rewordings_are_sentences_that_home_assistant_has() -> None:
    """All of these are covered whole, but for a word that was heard wrongly."""
    given = {way for ways in GIVEN.values() for way in ways} - {"turn on the reeding lamp"}
    results = {way: recognised(way) for way in given}
    assert [w for w, r in results.items() if not r or r["unmatched_slots"]] == []


# Several in one.

SEVERAL = {
    # What the first and the middle ones leave out is in the one after them.
    "turn off the kitchen, study and bedroom lights": [
        "turn off the kitchen lights",
        "turn off study lights",
        "turn off bedroom lights",
    ],
    "turn off the kitchen and study lights and lock the front door": [
        "turn off the kitchen lights",
        "turn off study lights",
        "lock the front door",
    ],
    "lock the front door and turn off the kitchen and study lights": [
        "lock the front door",
        "turn off the kitchen lights",
        "turn off study lights",
    ],
    "set the kitchen and study lights to blue": [
        "set the kitchen lights to blue",
        "set study lights to blue",
    ],
    "set a timer for five, ten and fifteen minutes": [
        "set a timer for five minutes",
        "set a timer for ten minutes",
        "set a timer for fifteen minutes",
    ],
    # And in the one before.
    "turn off the lights in the kitchen, the study and the bedroom": [
        "turn off the lights in the kitchen",
        "turn off the lights in the study",
        "turn off the lights in the bedroom",
    ],
    # Nothing is left out of one that has the next one beside it.
    "turn on the TV and lock the front door": ["turn on the TV", "lock the front door"],
    # A part that is nothing alone belongs to the next.
    "add eggs and flour to the shopping list and turn off the kitchen lights": [
        "add eggs and flour to the shopping list",
        "turn off the kitchen lights",
    ],
    "turn off the kitchen lights and add eggs, flour and milk to the shopping list": [
        "turn off the kitchen lights",
        "add eggs, flour and milk to the shopping list",
    ],
}


@pytest.mark.parametrize("text", SEVERAL)
async def test_each_part_of_a_request_is_put_in_full(text: str) -> None:
    out, ha = await ask(text)
    assert ha.asked == SEVERAL[text]
    assert out.severity == "info", out


def said(speech: str, entity: str) -> dict[str, Any]:
    success = [{"type": "entity", "name": DEVICES[entity][0], "id": entity}]
    return answered(speech=speech, success=success, failed=[])


async def test_the_parts_of_a_request_have_one_reply() -> None:
    out, _ = await ask("turn off the kitchen lights and the study lights")
    assert out.key == "core.ha.done.turned_off"
    assert out.facts["name"].model_dump()["value"] == "kitchen lights and study lights"
    out, _ = await ask("turn on the lights in the living room and the kitchen")
    assert out.key == "core.ha.done.turned_on"
    assert out.facts["room"].model_dump()["value"] == "living room and kitchen"
    assert out.facts["domain"].model_dump()["value"] == "light"
    _, ha = house()
    ha.answers = {
        "turn on": said("Turned on the lights", "light.kitchen"),
        "turn off": said("Turned off the lights.", "light.study"),
    }
    out, _ = await ask("turn on the kitchen lights and turn off the study lights", ha)
    assert out.key == "core.ha.done.other"
    result = out.facts["result"].model_dump()["value"]
    assert result == "Turned on the lights. Turned off the lights"
    assert out.facts["targets"].model_dump()["items"] == ("Kitchen lights", "Study lights")
    # Something else was done than what it says that it understood: its own words, then.
    ha.answers = {"turn": said("Turned on the fan", "fan.study")}
    out, _ = await ask("turn on the kitchen lights and the study lights", ha)
    assert out.key == "core.ha.done.other"
    result = out.facts["result"].model_dump()["value"]
    assert result == "Turned on the fan. Turned on the fan"
    ha.answers = {"is": answered("query_answer", "Yes"), "are": answered("query_answer", "No")}
    out, _ = await ask("is the front door locked and are the blinds closed", ha)
    assert out.key == "core.ha.query_answer.other"
    assert out.facts["answer"].model_dump()["value"] == "Yes. No"


async def test_a_part_that_cannot_be_done_does_not_stop_the_others() -> None:
    out, ha = await ask("kill the kitchen lights, the ceiling lamp and the disco ball")
    assert ha.asked == ["turn off the kitchen lights", "turn off the ceiling lamp"]
    assert out.facts["unknown"].model_dump()["value"] == "disco ball"
    _, ha = house()
    ha.answers = {"turn off the kitchen": said("Turned off the lights", "light.kitchen")}
    out, _ = await ask("turn off the kitchen lights and the disco ball", ha)
    assert ha.asked == ["turn off the kitchen lights"]
    assert (out.key, out.severity) == ("core.ha.partly_done", "warning")
    told = {name: fact.model_dump() for name, fact in out.facts.items()}
    assert told["result"]["value"] == "Turned off the lights"
    assert told["unknown"]["value"] == "disco ball"
    assert told["targets"]["items"] == ("Kitchen lights",)
    # Home Assistant may have nothing to say of what it did, or refuse a part itself.
    ha.answers = {
        "turn off the kitchen": answered(speech=""),
        "turn off the study": answered("error", "No such light", code="no_valid_targets"),
    }
    out, _ = await ask("turn off the kitchen lights and the study lights", ha)
    assert out.key == "core.ha.partly_done"
    assert {name: fact.model_dump()["value"] for name, fact in out.facts.items()} == {
        "name": "study lights"
    }
    # With nothing done, there is only what is wrong.
    out, ha = await ask("turn off the wine cellar light and the disco ball")
    assert (out.key, ha.asked) == ("core.ha.error.no_valid_targets", [])
    assert out.facts["unknown"].model_dump()["value"] == "wine cellar light"
    # A sentence without end is no request.
    out, ha = await ask(" and ".join(["turn on the lights"] * (MOST_PARTS + 1)))
    assert (out.key, ha.asked) == ("core.ha.no_match.several", [])


@pytest.mark.parametrize(
    ("text", "nameless", "asked"),
    [
        ("turn up the volume Isabeau", "turn up the volume", ["turn up the volume"]),
        (
            "turn on the reading lamp Isabeau",
            "turn on the reading lamp",
            ["turn on the reading lamp"],
        ),
        (
            "turn on the lights and the ceiling fan Isabeau",
            "turn on the lights and the ceiling fan",
            ["turn on the lights", "turn on the ceiling fan"],
        ),
        # The name may be what is asked for.
        ("play Isabeau", "play", ["play Isabeau"]),
        ("don't unlock the front door Isabeau", "don't unlock the front door", []),
        ("can I open the garage door Isabeau", "can I open the garage door", []),
        ("turn on the disco ball Isabeau", "turn on the disco ball", []),
    ],
)
async def test_the_name_of_whom_it_is_said_to_is_no_part_of_a_request(
    text: str, nameless: str, asked: list[str]
) -> None:
    out, ha = await ask(text, nameless=nameless)
    assert ha.asked == asked
    unknown = out.facts.get("unknown")
    assert unknown is None or unknown.model_dump()["value"] == "disco ball"


async def test_what_is_to_be_done_later_says_when() -> None:
    out, _ = await ask("turn off the reading light in half an hour")
    assert out.key == "core.ha.done.later"
    assert out.facts["duration"] == DurationFact(ms=1_800_000)
    assert out.facts["command"].model_dump()["value"] == "turn off the reading light"


# The shopping list.


async def test_the_shopping_list_is_a_list_that_things_to_buy_go_on() -> None:
    _, ha = house()
    ha.answers = {
        "add milk to the shopping": answered("error", "Unknown intent", code="unknown"),
        "check milk off the shopping": answered("error", "Unknown intent", code="unknown"),
    }
    out, _ = await ask("add milk to the shopping list", ha)
    assert ha.asked == ["add milk to the shopping list", "add milk to the Weekly shop"]
    assert out.key == "core.ha.done.list_added"
    assert out.facts["item"].model_dump()["value"] == "milk"
    ha.asked.clear()
    out, _ = await ask("check milk off the shopping list", ha)
    assert ha.asked == ["check milk off the shopping list", "check milk off the Weekly shop"]
    assert out.key == "core.ha.done.list_completed"


@pytest.mark.parametrize("lists", [(), ("Jobs", "Party")])
async def test_with_no_shopping_list_it_says_which_there_are(lists: tuple[str, ...]) -> None:
    class Lists(HouseHa):
        async def command(self, type_: str, **payload: object) -> object:
            if type_ != "get_states":
                return await super().command(type_, **payload)
            return [{"entity_id": f"todo.{n}", "attributes": {"friendly_name": n}} for n in lists]

    ha = Lists()
    ha.answers = {"add": answered("error", "Unknown intent", code="unknown")}
    out, _ = await ask("add milk to the shopping list", ha)
    assert (out.key, ha.asked) == ("core.ha.error.no_list", ["add milk to the shopping list"])
    assert ("lists" in out.facts) == bool(lists)
    if lists:
        assert out.facts["lists"].model_dump()["items"] == lists


# What it depends on.


async def test_where_home_assistant_does_not_say_what_it_recognises() -> None:
    asked = {
        "turn on the reading lamp": ["turn on the reading lamp"],
        "unlock the front door": ["unlock the front door"],
        "turn on the lights": ["turn on the lights"],
        "unlock the frnt door": [],
        "don't unlock the front door": [],
        "who opened the garage door": [],
        "turn on the lights at seven": [],
        "can I open the garage door": [],
        "excuse me, can I open the garage door": [],
        # It may be a sentence of an administrator's, which this cannot tell.
        "turn on the disco ball": ["turn on the disco ball"],
        "time for tea": ["time for tea"],
    }
    for text, given in asked.items():
        _, ha = house()
        ha.tells = False
        await ask(text, ha)
        assert ha.asked == given, text


async def test_a_sentence_of_the_administrators_is_sent_as_it_was_said() -> None:
    class Custom(HouseHa):
        def __init__(self, text: str, result: dict[str, Any]) -> None:
            super().__init__()
            self.text, self.result = text, result

        async def command(self, type_: str, **payload: object) -> object:
            if "debug" not in type_:
                return await super().command(type_, **payload)
            sentences = cast(list[str], payload["sentences"])
            return {"results": [self.result if s == self.text else None for s in sentences]}

    for theirs in (
        {"match": True, "source": "trigger"},
        {"match": True, "source": "custom", "intent": {"name": "LeaveOn"}, "slots": {}},
    ):
        for text in ("leave the lights on tonight", "who is the king", "can I open the door"):
            ha = Custom(text, theirs)
            ha.answers = {text: answered(speech="So be it.")}
            out, _ = await ask(text, ha)
            assert ha.asked == [text]
            speech = out.facts["ha_speech"].model_dump()["value"]
            assert (out.key, speech) == ("core.ha.done", "So be it.")


async def test_in_a_language_home_assistant_reads_strictly_it_is_sent_as_it_was_said() -> None:
    assert asking("de") is None
    out, ha = await ask("mach das Licht nicht an", language="de")
    assert ha.asked == ["mach das Licht nicht an"]
    assert out.key.startswith("core.ha.done")


async def test_a_request_as_long_as_a_story_is_not_taken_apart() -> None:
    out, ha = await ask("turn on the lights and " * 30 + "tell me a story")
    assert (out.key, ha.asked) == ("core.ha.no_match.several", [])
    assert max(len(p["sentences"]) for k, p in ha.sent if "debug" in k) == 1  # type: ignore[arg-type]


async def test_what_home_assistant_answers_itself_is_left_to_the_character() -> None:
    _, ha = house()
    ha.answers = {"hello": answered(speech="Hello from Home Assistant.")}
    out, _ = await ask("hello", ha)
    assert out.key == "core.ha.no_match"
