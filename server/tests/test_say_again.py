"""Saying the last reply again (design 6.5): "say that again", "what did you say?"."""

from __future__ import annotations

from typing import Any

import pytest
import seneschal_surface as surface

from seneschal.api import Activity
from seneschal.core.characters import Permissions
from seneschal.core.conversation import AGAIN, AGAIN_S, PENDING_S
from seneschal.core.ending import asks_again
from tests.test_admin_api import Api
from tests.test_display_words import asked, offering
from tests.test_feedback import Clock
from tests.test_listening import Talk, set_more, talk
from tests.test_people import World, enrolled, needs, world
from tests.test_timers import created, house, say

__all__ = ["house", "talk", "world"]

NOTHING = "core.ask.nothing_again"


@pytest.fixture
def clock(house: Api, monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(house.core.conversation, "_clock", clock)
    return clock


@pytest.mark.parametrize(
    "said",
    [
        "say that again",
        "Can you say that again, please?",
        "Say it once more.",
        "Isabeau, could you repeat that?",
        "Would you repeat what you just said, Isabeau?",
        "Sorry, what did you say?",
        "I'm sorry, what did you say?",
        "What did you just say, sorry?",
        "What? What did you say?",
        "what'd you say",
        "sorry, can you repeat that",
        "Would you mind repeating that?",
        "Repeat that a bit slower, please.",
        "Say that again, if you don't mind.",
        "Can you repeat the last thing you said?",
        "Repeat the question.",
        "What was the question again?",
        "please repeat",
        "What was that?",
        "What was that you said?",
        "Let me hear that again",
        "Pardon?",
        "I beg your pardon",
        "Come again?",
        "I didn't catch that.",
        "Sorry, I didn't quite catch that.",
        "Didn't catch all of that",
        "sorry I didn\u2019t hear you",
        "I couldn't hear you over the extractor fan",
        "I can't hear you",
        "i didnt hear what you said",
        "I didn't understand that",
        "I missed that",
        "Sorry, I missed the last bit",
        "tell me again",
        "What?",
        "Sorry, what?",
        "what, Isabeau?",
        # As questions only.
        "Sorry?",
        "Oh, I'm sorry?",
        "Excuse me?",
        "Eh?",
    ],
)
def test_asking_to_hear_it_again(said: str) -> None:
    assert asks_again(said, "Isabeau") == "said"


@pytest.mark.parametrize(
    "said",
    [
        "read that again",
        "Isabeau, can you read it out again please?",
        "Read them again.",
        "read me that one more time",
        "read it back to me",
    ],
)
def test_asking_for_what_was_read_out(said: str) -> None:
    assert asks_again(said, "Isabeau") == "read"


@pytest.mark.parametrize(
    "said",
    [
        "again",  # which may be to do it again
        "once more",
        "repeat this song",
        "repeat the last song",
        "repeat after me",
        "play that again",
        "read that step again",
        "read the shopping list again",
        "read that to me",
        "What now?",  # what comes next
        "what then",
        "what was it",
        "what was that song",
        "what did you say your name was",
        "Sorry.",
        "sorry about that",
        "excuse me",
        "pardon me",
        "I didn't hear the doorbell",
        "I can't hear the television",
        "I didn't get the post",
        "I didn't mean that",
        "I missed the bus",
        "I missed you",
        "ask me again later",
        "tell me a joke again",
        "say it in French",
        "say good night",
        "",
    ],
)
def test_asking_for_something_else(said: str) -> None:
    assert asks_again(said, "Isabeau") is None


async def test_the_last_reply_word_for_word(house: Api, clock: Clock) -> None:
    first = await say(house, "turn on the lights", "dev-hall")
    sent = len(house.ha.received)
    for said in ("say that again", "What did you say?", "Isabeau, could you repeat that, please?"):
        reply = await say(house, said, "dev-hall")
        assert (reply.outcome_key, reply.text) == (AGAIN, first.text)
        assert not reply.continue_conversation
    # Home Assistant may have begun another conversation on the same satellite.
    assert (await say(house, "pardon?", "dev-hall", "c9")).text == first.text
    # Anywhere else nothing was said, and Home Assistant is not asked.
    for device, conversation in (("dev-ka", "c1"), (None, "c1")):
        reply = await say(house, "say that again", device, conversation)
        assert reply.outcome_key == NOTHING
        assert reply.text
    assert len(house.ha.received) == sent

    clock.now += AGAIN_S
    assert (await say(house, "say that again", "dev-hall")).outcome_key == NOTHING


async def test_a_repeat_can_be_repeated(house: Api, clock: Clock) -> None:
    first = await say(house, "turn on the lights", "dev-hall")
    for _ in range(3):  # five minutes from when it was last said, not first
        clock.now += AGAIN_S - 1
        assert (await say(house, "Sorry, what?", "dev-hall")).text == first.text
    clock.now += AGAIN_S
    assert (await say(house, "Sorry, what?", "dev-hall")).outcome_key == NOTHING


async def test_a_display_shows_it_again(house: Api) -> None:
    seen: list[Activity] = []
    house.core.activity.follow(seen.append)
    first = await say(house, "turn on the lights", "dev-ka")
    await say(house, "say that again", "dev-ka")
    assert [(a.phase, a.text) for a in seen] == [
        ("thinking", "turn on the lights"),
        ("answered", first.text),
        ("thinking", "say that again"),
        ("answered", first.text),
    ]


async def test_a_question_waits_for_its_answer_again(house: Api, clock: Clock) -> None:
    question = await say(house, "set a timer for 5 minutes", None, "c")
    assert question.outcome_key == "core.ask.room"
    # Long after it stopped waiting, too.
    for later in (1, PENDING_S + 1, PENDING_S - 1):
        clock.now += later
        reply = await say(house, "sorry, what was that?", None, "c")
        assert (reply.outcome_key, reply.text) == (AGAIN, question.text)
        assert reply.continue_conversation
    clock.now += PENDING_S - 1
    started = await say(house, "the kitchen", None, "c")
    assert started.outcome_key == "core.timer.started"
    # The answer is what was said last, and nothing waits any more.
    reply = await say(house, "say that again", None, "c")
    assert (reply.text, reply.continue_conversation) == (started.text, False)
    assert (await say(house, "the hall", None, "c")).outcome_key == "core.ha.done"
    assert len(created(house)) == 1


async def test_what_is_reported_is_the_request(house: Api) -> None:
    await say(house, "turn on the lights", "dev-hall")
    await say(house, "say that again", "dev-hall")
    question = await say(house, "that's not what I meant", "dev-hall")
    assert question.outcome_key == "core.feedback.ask"
    # The question takes any words, but these ask to hear it.
    reply = await say(house, "what did you say?", "dev-hall")
    assert (reply.text, reply.continue_conversation) == (question.text, True)
    assert (await say(house, "the fan", "dev-hall")).outcome_key == "core.feedback.sent"
    (kept,) = await house.core.feedback.all()
    assert (kept.report.heard, kept.report.expected) == ("turn on the lights", "the fan")


async def test_the_open_recipe_once_nothing_was_said(house: Api) -> None:
    kitchen = await offering(house, "kitchen", "core.recipe.read", device="dev-ka")
    facts = {"recipe": "Lasagne", "step": 2, "steps": 8, "text": "Chop 2 onions."}
    kitchen.answer = surface.CommandResult.model_validate(
        {"status": "done", "outcome": "core.recipe.step", "facts": facts}
    )
    step = await say(house, "say that again", "dev-ka")
    assert step.outcome_key == "core.recipe.step"
    assert asked(kitchen) == [("core.recipe.read", {})]
    # From then on it is the last thing said, whatever that was.
    assert (await say(house, "repeat that", "dev-ka")).text == step.text
    time = await say(house, "what time is it", "dev-ka")
    assert (await say(house, "repeat that", "dev-ka")).text == time.text
    assert asked(kitchen) == []
    assert (await say(house, "read that step again", "dev-ka")).outcome_key == "core.recipe.step"


async def test_reading_out_again(house: Api) -> None:
    kitchen = await offering(
        house, "kitchen", "core.recipe.read", "core.recipe.ingredients", device="dev-ka"
    )

    def answers(status: str, outcome: str, **facts: Any) -> None:
        kitchen.answer = surface.CommandResult.model_validate(
            {"status": status, "outcome": outcome, "facts": facts}
        )

    # The step, when something else was said since it was read.
    answers("done", "core.recipe.step", recipe="Lasagne", step=2, steps=8, text="Chop 2 onions.")
    await say(house, "what time is it", "dev-ka")
    assert (await say(house, "read that again", "dev-ka")).outcome_key == "core.recipe.step"
    assert asked(kitchen) == [("core.recipe.read", {})]
    # What was read last of the recipe, be it the step or not.
    answers("done", "core.recipe.ingredients", recipe="Lasagne", ingredients=["2 onions", "leeks"])
    ingredients = await say(house, "read me the ingredients", "dev-ka")
    asked(kitchen)
    for said in ("read that again", "Can you read them out again, please?"):
        reply = await say(house, said, "dev-ka")
        assert (reply.outcome_key, reply.text) == (AGAIN, ingredients.text)
    # A question, rather than the recipe.
    question = await say(house, "that's not what I meant", "dev-ka")
    reply = await say(house, "read that again", "dev-ka")
    assert (reply.text, reply.continue_conversation) == (question.text, True)
    assert asked(kitchen) == []
    # The last reply, with no recipe open and with no display at all.
    answers("passed", "core.recipe.none_open")
    for device in ("dev-ka", "dev-hall"):
        time = await say(house, "what time is it", device)
        assert (await say(house, "read it again", device)).text == time.text
    assert asked(kitchen) == [("core.recipe.read", {})]


async def test_the_panel_says_what_comes_first(house: Api) -> None:
    await offering(house, "kitchen", "core.recipe.read", device="dev-ka")
    for text, again in (("say that again", True), ("read that again", False)):
        given = {"text": text, "locale": "en"}
        status, out = await house.call("POST", "/api/admin/sentences/try", given)
        assert (status, out["again"]) == (200, again)
        assert [m["tool"] for m in out["matches"]] == ["core.recipe.read"]


async def test_nobody_has_anything_to_say_again(house: Api) -> None:
    kitchen = await offering(house, "kitchen", "core.recipe.read", device="dev-ka")
    kitchen.answer = surface.CommandResult(status="passed", outcome="core.recipe.none_open")
    assert (await say(house, "say that again", "dev-ka")).outcome_key == NOTHING
    # Nor when the character may not ask the display.
    isabeau = house.core.known["isabeau"]
    denied = Permissions(denied_tools=("core.recipe.read",))
    house.core.known["isabeau"] = isabeau.model_copy(update={"permissions": denied})
    asked(kitchen)
    assert (await say(house, "say that again", "dev-kb")).outcome_key == NOTHING
    assert asked(kitchen) == []


async def test_it_listens_afterwards_as_it_would_now(talk: Talk) -> None:
    await set_more(talk, "on")
    first = await talk.says("what's two and two")
    for said in ("say that again", "What?"):  # with no wake word, and not taken for overheard
        reply = await talk.says(said, woke=False)
        assert (reply.text, reply.more, reply.continue_conversation) == (first.text, True, True)
    await set_more(talk, "off")
    reply = await talk.says("say that again")
    assert (reply.text, reply.more, reply.continue_conversation) == (first.text, False, False)
    # A question is answered either way.
    await talk.says("that's not what I meant")
    assert (await talk.says("pardon?")).continue_conversation


async def test_another_character_did_not_say_it(talk: Talk) -> None:
    await talk.api.core.add_shipped("peregrine", "test")
    first = await talk.says("what's two and two")
    assert (await talk.says("say that again", character="peregrine")).outcome_key == NOTHING
    assert (await talk.says("what's two and three")).text != first.text


async def test_what_was_for_one_person_is_not_for_another(world: World) -> None:
    await enrolled(world, "Sam", 1)
    await enrolled(world, "Alex", 2)
    nothing = "I haven't said anything lately."
    # Whoever asked, a reply that needed nobody is for everyone in the room.
    said = await world.say(1, "what time is it", "c1", "dev-hall")
    assert await world.say(2, "say that again", "c2", "dev-hall") == said

    assert await needs(world, "core.clock.time", "any") == 204
    for voice, conversation in ((2, "c4"), (5, "c5")):
        said = await world.say(1, "what time is it", "c3", "dev-hall")
        assert await world.say(1, "say that again", "c3", "dev-hall") == said
        assert await world.say(voice, "say that again", conversation, "dev-hall") == nothing
    # The question that asks who it is names nobody yet.
    assert await world.say(5, "what time is it", "c6", "dev-hall") == "Who's asking?"
    assert await world.say(5, "what did you say", "c6", "dev-hall") == "Who's asking?"
    assert (await world.say(5, "it's Sam", "c6", "dev-hall")).startswith("It's")


async def test_a_phrase_can_ask_for_it(house: Api) -> None:
    phrases = {"phrases": [{"says": ["wot"], "means": "say that again"}]}
    status, _ = await house.call("PUT", "/api/admin/phrases", phrases)
    assert status == 200
    first = await say(house, "turn on the lights", "dev-hall")
    assert (await say(house, "Wot?", "dev-hall")).text == first.text


async def test_old_replies_are_dropped_with_nobody_there(house: Api, clock: Clock) -> None:
    conversation = house.core.conversation
    await say(house, "turn on the lights", "dev-hall")
    clock.now += AGAIN_S - 1
    await house.core.housekeep()
    assert list(conversation._said) == ["dev-hall"]  # pyright: ignore[reportPrivateUsage]
    clock.now += 1
    await house.core.housekeep()
    assert not conversation._said  # pyright: ignore[reportPrivateUsage]
