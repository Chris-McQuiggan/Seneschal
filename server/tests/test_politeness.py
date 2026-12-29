"""Words around a request that ask for nothing: "could you …, please" and the character's name."""

from __future__ import annotations

from typing import Any

import pytest

from seneschal.api import without_politeness
from seneschal.core.ending import called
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
        ("Go ahead and pause it, if you don't mind.", "pause it"),
        ("open the calendar", "open the calendar"),
        # Only whole words, and only around the request.
        ("android auto", "android auto"),
        ("play please please me", "play please please me"),
        ("nowhere to run", "nowhere to run"),
        # Never nothing.
        ("please", "please"),
        ("OK, thanks.", "thanks."),
        ("could you please", "could you please"),
    ],
)
def test_politeness_is_left_out(said: str, rest: str) -> None:
    assert without_politeness(said, "en-GB") == rest


def test_a_language_whose_words_are_not_known_is_left_alone() -> None:
    assert without_politeness("please öffne den Kalender", "de") == "please öffne den Kalender"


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
        ("play Isabeau", "play Isabeau"),
        ("Isabeau's lamp on", "Isabeau's lamp on"),
        ("Isabeau", "Isabeau"),
    ],
)
def test_the_name_before_a_request_is_left_out(said: str, rest: str) -> None:
    assert called(said, "Isabeau") == rest


async def test_a_request_may_name_the_character(house: Api) -> None:
    reply = await say(house, "Isabeau, could you set a timer in the hall for 5 minutes please")
    assert reply.outcome_key == "core.timer.started"
    [timer] = created(house)
    assert timer["service_data"]["duration"] == "00:05:00"

    # Home Assistant hears the request without it: before the request at once, after it only
    # when it was not followed, since "play Isabeau" may be a song.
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
    for said in ("Isabeau, turn on the lamp", "Turn off the lamp, Isabeau", "play Isabeau"):
        assert (await say(house, said)).outcome_key.startswith("core.ha.done"), said
    assert heard == [
        "turn on the lamp",
        "Turn off the lamp, Isabeau",
        "Turn off the lamp",
        "play Isabeau",
    ]


async def test_trying_a_request_leaves_the_same_words_out(house: Api) -> None:
    for said in ("Isabeau, could you tell me the time?", "tell me the time, Isabeau"):
        status, out = await house.call(
            "POST", "/api/admin/sentences/try", {"text": said, "locale": "en"}
        )
        assert status == 200, out
        assert [m["tool"] for m in out["matches"]] == ["core.clock.time"], said
