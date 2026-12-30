"""Words around a request that ask for nothing: "good morning, could you …, please", the
character's name, and the reason for it."""

from __future__ import annotations

from typing import Any

import pytest

from seneschal.api import without_politeness
from seneschal.api.politeness import politeness_before
from seneschal.core.ending import called
from seneschal.core.reasons import explains, is_so, is_unfinished, without_reason
from tests.fakes.assist import answered, recognised
from tests.test_admin_api import Api
from tests.test_intents_and_clock import CTX, recognizer
from tests.test_timers import created, house, say

__all__ = ["house"]


@pytest.mark.parametrize(
    ("said", "rest"),
    [
        ("please open the calendar", "open the calendar"),
        ("Could you open the calendar for me, please?", "open the calendar"),
        ("I'd like you to turn it up", "turn it up"),
        ("I\u2019d like to see the calendar", "see the calendar"),
        ("id like to see the calendar", "see the calendar"),
        ("ok, so can you please stop", "stop"),
        ("may we see the calendar", "see the calendar"),
        ("Go ahead and pause it, if you don't mind.", "pause it"),
        ("Good morning! What time is it?", "What time is it?"),
        ("good evening turn on the lights", "turn on the lights"),
        ("Hi there, can you tell me the time", "tell me the time"),
        ("Excuse me, what time is it", "what time is it"),
        ("thanks, now turn it off", "turn it off"),
        ("Perfect. Now turn on the TV", "turn on the TV"),
        ("no, I said the calendar", "the calendar"),
        ("do me a favour and turn it off", "turn it off"),
        ("I was wondering if you could turn it off", "turn it off"),
        ("I was just wondering, what time is it", "what time is it"),
        ("Don't worry, turn it off", "turn it off"),
        ("never mind the gap", "never mind the gap"),
        ("I wonder if I should lock the door", "I wonder if I should lock the door"),
        ("would you be so kind as to turn it off", "turn it off"),
        ("Would you mind turning it off, please?", "turn it off"),
        ("turn it off when you get a chance", "turn it off"),
        ("open the calendar", "open the calendar"),
        # Only whole words, and only around the request.
        ("android auto", "android auto"),
        ("play please please me", "play please please me"),
        ("nowhere to run", "nowhere to run"),
        # These only where they are set apart, or before other such words.
        ("no more music", "no more music"),
        ("good evening", "good evening"),
        ("evening routine", "evening routine"),
        ("cool the bedroom", "cool the bedroom"),
        ("listen to jazz", "listen to jazz"),
        ("mind the gap", "mind the gap"),
        # Not a word that belongs to the request.
        ("turn it off an hour from now please", "turn it off an hour from now"),
        ("leave it on until then", "leave it on until then"),
        ("turn it off by then, and thank you", "turn it off by then, and"),
        # Never nothing.
        ("please", "please"),
        ("OK, thanks.", "OK, thanks."),
        ("Great, thank you!", "Great, thank you!"),
        ("could you please", "could you please"),
    ],
)
def test_politeness_is_left_out(said: str, rest: str) -> None:
    assert without_politeness(said, "en-GB") == rest


def test_a_language_whose_words_are_not_known_is_left_alone() -> None:
    assert without_politeness("please öffne den Kalender", "de") == "please öffne den Kalender"
    assert politeness_before("please öffne den Kalender", "de") == ""


def test_the_politeness_before_a_request() -> None:
    """Some of it says more than that: "can I" asks leave."""
    before = politeness_before("Excuse me, can I open the garage door, please", "en-GB")
    assert before.split() == ["Excuse", "me,", "can", "I"]
    for said in ("open the garage door please", "android auto", "could you please", ""):
        assert politeness_before(said, "en-GB") == "", said


def test_no_sentence_needs_to_allow_for_it() -> None:
    r, _ = recognizer()
    match, *_ = r.recognize("Could you tell me the time, please?", CTX)
    assert match.tool_id == "core.clock.time"
    # Any words a sentence takes are the request's own.
    match, *_ = r.recognize("can you say the pancake recipe for me please", CTX)
    assert match.arguments == {"words": "the pancake recipe"}
    # A sentence that has such words of its own is still heard.
    match, *_ = r.recognize("say please", CTX)
    assert match.arguments == {"words": "please"}


@pytest.mark.parametrize(
    ("said", "rest"),
    [
        ("Isabeau, open the blinds", "open the blinds"),
        ("hey isabeau open the blinds", "open the blinds"),
        ("Good morning, Isabeau, open the blinds", "open the blinds"),
        ("thank you Isabeau, now close them", "now close them"),
        ("Good morning, Isabeau", "Good morning"),
        ("play Isabeau", "play Isabeau"),
        ("Isabeau's lamp on", "Isabeau's lamp on"),
        ("Isabeau", "Isabeau"),
        ("Open the blinds, Isabeau.", "Open the blinds"),
        ("Is it raining? Isabeau?", "Is it raining"),
        ("Isabeau, open the blinds, Isabeau!", "open the blinds"),
        ("open the blinds isabeau", "open the blinds isabeau"),
        ("hey, Isabeau", "hey"),
    ],
)
def test_the_name_apart_from_a_request_is_left_out(said: str, rest: str) -> None:
    assert called(said, "Isabeau") == rest


async def test_a_request_may_name_the_character(house: Api) -> None:
    reply = await say(house, "Isabeau, could you set a timer in the hall for 5 minutes please")
    assert reply.outcome_key == "core.timer.started"
    [timer] = created(house)
    assert timer["service_data"]["duration"] == "00:05:00"

    # Home Assistant hears the request without it: where it is set apart at once, else only when
    # the request was not followed, since "play Isabeau" may be a song.
    heard: list[str] = []

    def process(msg: dict[str, Any]) -> dict[str, Any]:
        heard.append(msg["text"])
        if "Isabeau" in msg["text"] and "play" not in msg["text"]:
            return {
                "response": {
                    "speech": {"plain": {"speech": "Sorry, I couldn't understand that"}},
                    "response_type": "error",
                    "data": {"code": "no_intent_match"},
                }
            }
        return {
            "response": {
                "speech": {"plain": {"speech": "Done."}},
                "response_type": "action_done",
                "data": {"targets": [], "success": [], "failed": []},
            }
        }

    house.ha.handlers["conversation/process"] = process
    for said in (
        "Isabeau, turn on the lamp",
        "Turn off the lamp, Isabeau",
        "Turn off the lamp Isabeau",
        "play Isabeau",
    ):
        assert (await say(house, said)).outcome_key.startswith("core.ha.done"), said
    assert heard == [
        "turn on the lamp",
        "Turn off the lamp",
        "Turn off the lamp Isabeau",
        "Turn off the lamp",
        "play Isabeau",
    ]


async def test_a_request_with_the_characters_name_is_carried_out_once(house: Api) -> None:
    """Speech-to-text may set the name apart or not."""
    heard: list[str] = []

    def makes(msg: dict[str, Any]) -> dict[str, Any]:
        return {"results": [recognised(sentence) for sentence in msg["sentences"]]}

    def process(msg: dict[str, Any]) -> dict[str, Any]:
        heard.append(msg["text"])
        return answered()

    house.ha.handlers |= {
        "conversation/agent/homeassistant/debug": makes,
        "conversation/process": process,
        "get_states": lambda _m: [],
    }
    for request, asked in (
        ("start the robovac", ["start the robovac"]),
        (
            "turn on the lights and the ceiling fan",
            ["turn on the lights", "turn on the ceiling fan"],
        ),
        ("turn off the lights and the disco ball", ["turn off the lights"]),
    ):
        for said in (f"{request}, Isabeau", f"{request} Isabeau"):
            heard.clear()
            reply = await say(house, said)
            assert heard == asked, said
            assert ("disco ball" in reply.text) == ("disco ball" in said), reply.text
    # What a tool here takes without the name is not for Home Assistant, which has timers as well.
    heard.clear()
    for said in ("what time is it Isabeau", "set a timer in the hall for five minutes Isabeau"):
        reply = await say(house, said)
        assert reply.outcome_key in {"core.clock.time", "core.timer.started"}, said
    assert heard == []


async def test_trying_a_request_leaves_the_same_words_out(house: Api) -> None:
    for said in (
        "Isabeau, could you tell me the time?",
        "tell me the time, Isabeau",
        "tell me the time Isabeau",
    ):
        status, out = await house.call(
            "POST", "/api/admin/sentences/try", {"text": said, "locale": "en"}
        )
        assert status == 200, out
        assert [m["tool"] for m in out["matches"]] == ["core.clock.time"], said


# The reason for a request.

PLACES = ("Kitchen", "Hall", "Study", "Ground floor")


@pytest.mark.parametrize(
    ("said", "asked"),
    [
        # Before the request or after it, set apart or not.
        ("It's dark in here. Turn on the lights.", "Turn on the lights"),
        ("it\u2019s dark in here turn on the lights", "turn on the lights"),
        ("I'm cold can you turn up the heating", "can you turn up the heating"),
        ("we're going out, turn off the lights and the fan", "turn off the lights and the fan"),
        ("the baby is asleep, turn it down", "turn it down"),
        ("it's late. I'm tired. Turn off the lights.", "Turn off the lights"),
        ("since it's late, turn off the lights", "turn off the lights"),
        ("I think it's too dark in here, turn on the lights", "turn on the lights"),
        ("turn off the lights, it's too bright", "turn off the lights"),
        ("turn on the lights it's getting dark", "turn on the lights"),
        ("close the blinds, the sun's in my eyes", "close the blinds"),
        ("turn on the lights because I can't see", "turn on the lights"),
        ("turn on the lights so that we can see", "turn on the lights"),
        ("close the window because of the rain", "close the window"),
        ("it's 21.5 degrees, turn off the heating", "turn off the heating"),
        # Somebody who is not known here.
        ("it's Robin, open the garage door", "open the garage door"),
        # Where it is so is where it is wanted, unless the request says where.
        ("it's dark in the kitchen, turn on the lights", "turn on the lights in the kitchen"),
        ("it's dark in the kitchen turn on the lights", "turn on the lights in the kitchen"),
        ("the kitchen's too dark, turn on the lights", "turn on the lights in the kitchen"),
        ("the kitchen is dark turn on the lights", "turn on the lights in the kitchen"),
        ("I'm in the study, play some jazz", "play some jazz in the study"),
        ("it's cold upstairs, turn up the heating", "turn up the heating upstairs"),
        (
            "turn on the lights, it's dark on the ground floor",
            "turn on the lights on the ground floor",
        ),
        ("it's dark in the kitchen, turn on the hall lights", "turn on the hall lights"),
        # "It" is what the reason is about, unless that is somebody.
        ("the garage door is open, close it", "close the garage door"),
        ("the fan's too noisy, turn it off", "turn the fan off"),
        ("the kitchen light is still on, turn it off", "turn the kitchen light off"),
        ("we're out of milk, add it to the shopping list", "add milk to the shopping list"),
        ("we've run out of milk, add some to the list", "add milk to the list"),
        ("add some jam to the shopping list, we're out", "add some jam to the shopping list"),
        ("the fridge is empty, add some milk to the list", "add some milk to the list"),
        ("the fridge is empty and we're out of milk, add some to the list", "add milk to the list"),
        ("the hall is bright, close those blinds", "close those blinds in the hall"),
        ("we need eggs and butter, add them to my list", "add eggs and butter to my list"),
        ("my son can't sleep, turn it down", "turn it down"),
    ],
)
def test_the_reason_for_a_request_is_left_out(said: str, asked: str) -> None:
    assert without_reason(said, PLACES) == asked


@pytest.mark.parametrize(
    "said",
    [
        # Nothing is asked for, or nothing explained.
        "it's cold outside",
        "it's cold in the kitchen",
        "the kitchen is cold tonight",
        "I'm going to bed",
        "is it cold outside",
        "turn on the lights and the fan",
        # A condition, which is no reason.
        "turn on the lights when it's dark",
        "if it's cold, turn on the heating",
        "tell me when it's dark",
        "turn on the lights so that they're half as bright",
        # Something else than was said.
        "turn off the light, I mean the lamp",
        "turn off the light, it's the one in the corner",
        "turn off the light, that's wrong",
        "open the garage door, I'm only joking",
        "he said, open the garage door",
        # More of the same, though set apart from it.
        "I can't, open the garage door",
        "the kids want to, open the garage door",
        "you should never, unlock the front door",
        "I think I'll, open the garage door",
        # A room that need not be the one meant.
        "the baby is asleep in the study, turn off the light",
        "I left my keys in the hall, turn on the lights",
        # Nobody could say what "it" is.
        "it's Robin's birthday, add it to the shopping list",
        # A story.
        "I went to the shops this morning and then I came home again and slept, turn it off",
    ],
)
def test_what_changes_a_request_is_no_reason(said: str) -> None:
    assert without_reason(said, PLACES) == said


def test_a_part_that_only_explains() -> None:
    """Beside several requests: "turn on the lights, it's dark in here, and play some jazz"."""
    for said in (
        "it's dark in here",
        "I'm going to bed.",
        "the baby is asleep",
        "it's Robin",
        "the kitchen light is still on",
        "the lights are on",
        "nobody's in",
    ):
        assert explains(said), said
    for said in (
        "turn on the lights",
        "the lights",
        "is it dark",
        "I mean the lamp",
        "I'm only joking",
        # Something that is wanted.
        "I really want some music",
        "I'd like a coffee",
        "you could turn on the lights",
        # More of it follows.
        "the lights in the kitchen are",
        "it's dark in",
        "the cat is asleep on",
        "I'm tired and",
        "",
        # A time, of which "this" is no beginning of a reason.
        "this evening",
        "that weekend",
    ):
        assert not explains(said), said


def test_how_things_are_or_what_somebody_does() -> None:
    """After "he wants to play some jazz and", what comes next may be his to do too."""
    for said in ("the baby is asleep", "it's late", "I'm hungry"):
        assert is_so(said), said
    for said in ("he wants to play some jazz", "we'll be late", "turn on the lights"):
        assert not is_so(said), said


def test_what_is_not_finished() -> None:
    """Though it is set apart from what comes after it: "should I, open the garage door"."""
    for said in (
        "should I",
        "don't",
        "you must not",
        "the kids want to.",
        "I\u2019ll,",
        "Sam and I",
    ):
        assert is_unfinished(said), said
    for said in ("thank you", "it's dark in here", "turn on the lights", "to do", ""):
        assert not is_unfinished(said), said


async def test_a_request_may_come_with_a_reason(house: Api) -> None:
    reply = await say(house, "I'm hungry, Isabeau, set a timer in the hall for 5 minutes please")
    assert reply.outcome_key == "core.timer.started"
    assert created(house)[0]["service_data"]["duration"] == "00:05:00"

    # Home Assistant says first what it makes of the whole: an automation may have such a sentence.
    looked: list[str] = []
    heard: list[str] = []

    def makes(msg: dict[str, Any]) -> dict[str, Any]:
        looked.extend(msg["sentences"])
        return {"results": [recognised(sentence) for sentence in msg["sentences"]]}

    def process(msg: dict[str, Any]) -> dict[str, Any]:
        heard.append(msg["text"])
        done = msg["text"].startswith("turn")
        return {
            "response": {
                "speech": {"plain": {"speech": "Done." if done else "Sorry?"}},
                "response_type": "action_done" if done else "error",
                "data": {"targets": [], "success": [], "failed": []}
                if done
                else {"code": "no_intent_match"},
            }
        }

    house.ha.handlers |= {
        "conversation/agent/homeassistant/debug": makes,
        "conversation/process": process,
    }
    reply = await say(house, "it's dark, turn on the lights")
    assert reply.outcome_key.startswith("core.ha.done")
    assert "it's dark, turn on the lights" in looked
    assert heard == ["turn on the lights"]
    # One that is not followed without it either.
    heard.clear()
    assert (await say(house, "it's dark, paint the fence")).outcome_key == "core.ha.no_match"
    assert heard == []
    assert (await say(house, "it's dark, sing me a song")).outcome_key == "core.chat.song"


@pytest.mark.parametrize(
    ("said", "why"),
    [
        ("can I open the garage door", "question"),
        ("it's Robin, can I open the garage door", "question"),
        ("excuse me, can I open the garage door", "question"),
        ("Isabeau, good morning, may we unlock the front door please", "question"),
        ("could you close the garage door at seven", "later"),
        ("we're going out, open the blinds when it gets light", "rule"),
    ],
)
async def test_what_is_held_back_for_a_reason_is_not_tried_without_the_words_around_it(
    house: Api, said: str, why: str
) -> None:
    def makes(msg: dict[str, Any]) -> dict[str, Any]:
        return {"results": [recognised(sentence) for sentence in msg["sentences"]]}

    house.ha.handlers["conversation/agent/homeassistant/debug"] = makes
    house.ha.handlers["conversation/process"] = lambda msg: pytest.fail(str(msg["text"]))
    assert (await say(house, said)).outcome_key == f"core.ha.no_match.{why}"
    # The panel's try shows the same.
    status, out = await house.call(
        "POST", "/api/admin/sentences/try", {"text": said, "locale": "en"}
    )
    assert status == 200, out
    assert why in str(out["home_assistant"]), out


async def test_trying_a_request_leaves_its_reason_out(house: Api) -> None:
    given = {"text": "it's late, what time is it?", "locale": "en"}
    status, out = await house.call("POST", "/api/admin/sentences/try", given)
    assert status == 200, out
    assert [m["tool"] for m in out["matches"]] == ["core.clock.time"]
