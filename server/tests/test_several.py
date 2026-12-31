"""Several requests in one sentence: how it is taken apart, and what comes of each (design 6.6)."""

from __future__ import annotations

from typing import Any

import pytest

from seneschal.api import Outcome, RequestContext
from seneschal.core.conversation import Line, Reply
from tests.fakes.assist import DEVICES, answered, recognised
from tests.fakes.lists import ListsHa
from tests.test_admin_api import Api
from tests.test_asking import NO_ORDERS
from tests.test_timers import house

__all__ = ["house"]

DEBUG = "conversation/agent/homeassistant/debug"
#: These are off until they are set up.
MORE = ("core.skill.music_assistant", "core.skill.mealie")
TRY = "/api/admin/sentences/try"


class Home:
    """The rooms and satellites of `test_timers.house`, with every skill on and the devices of
    `tests.fakes.assist`. What is said of an outcome is its key."""

    def __init__(self, api: Api) -> None:
        self.api = api
        #: What Home Assistant was given to do.
        self.given: list[str] = []
        #: What it cannot do, by what the request begins with.
        self.fails: dict[str, dict[str, Any]] = {}
        #: Its lists, which a skill here reads and changes itself.
        self.lists = ListsHa()
        self.lists.list("todo.jobs", "Jobs", "Ring the plumber")
        self.lists.list("todo.shop", "Weekly shop", "Free-range eggs")
        api.ha.handlers |= self.lists.handlers | {
            DEBUG: lambda m: {"results": [recognised(str(s)) for s in m["sentences"]]},  # pyright: ignore
            "conversation/process": self._process,
            "get_states": self._states,
            "call_service": self._act,
        }

    def _states(self, _message: dict[str, Any]) -> list[dict[str, Any]]:
        states = {
            entity: {"entity_id": entity, "state": "on", "attributes": {"friendly_name": name}}
            for entity, (name, _) in DEVICES.items()
        }
        lists = {str(state["entity_id"]): state for state in self.lists.states()}
        return [*{**states, **lists}.values()]

    def _act(self, message: dict[str, Any]) -> object:
        if message["domain"] == "todo":
            return self.lists.handlers["call_service"](message)
        return None

    def _process(self, message: dict[str, Any]) -> dict[str, Any]:
        text = str(message["text"])
        self.given.append(text)
        fails = (answer for start, answer in self.fails.items() if text.startswith(start))
        return next(fails, answered())

    async def say(self, text: str, device: str | None = "dev-hall", chat: str = "c1") -> Reply:
        self.given.clear()
        satellite = self.api.core.rooms.satellites.get(device) if device else None
        return await self.api.core.conversation.handle(
            self.api.core.known["isabeau"],
            text,
            language="en",
            conversation_id=chat,
            device_id=device,
            satellite_id=satellite.entity_id if satellite else None,
        )

    async def comes(self, text: str, device: str | None = "dev-hall") -> list[str]:
        """What is said of each request in a sentence."""
        return (await self.say(text, device)).text.split(" | ")

    async def parts(self, text: str) -> tuple[str, ...]:
        """What a sentence is taken apart into."""
        talk = self.api.core.conversation
        context = RequestContext(
            character_id="isabeau",
            character_name="Isabeau",
            language="en",
            text=text,
            device_id="dev-hall",
        )
        return await talk.requests(context)

    async def tries(self, text: str) -> dict[str, Any]:
        status, out = await self.api.call("POST", TRY, {"text": text, "locale": "en"})
        assert status == 200, out
        return out


@pytest.fixture
async def home(house: Api, monkeypatch: pytest.MonkeyPatch) -> Home:
    for module in MORE:
        path = f"/api/admin/modules/{module}/enabled"
        status, out = await house.call("PUT", path, {"enabled": True})
        assert status == 200, out
    home, talk = Home(house), house.core.conversation

    def line(outcome: Outcome, _context: RequestContext) -> Line:
        return Line(text=outcome.key.removeprefix("core."))

    monkeypatch.setattr(talk, "_line", line)
    monkeypatch.setattr("seneschal.core.conversation._joined", " | ".join)
    return home


# How it is taken apart.

#: What each request in a sentence is, as it would be said alone.
APART = {
    # For Home Assistant and for a skill, in either order.
    "turn off the lights and play some jazz": "turn off the lights | play some jazz",
    "play some jazz and turn off the lights": "play some jazz | turn off the lights",
    "turn off the lights then play some jazz": "turn off the lights | play some jazz",
    "turn off the lights, and then play some jazz": "turn off the lights | play some jazz",
    "Turn off the lights. Play some jazz.": "Turn off the lights | Play some jazz.",
    "play some jazz and dim the lights": "play some jazz | dim the lights",
    "play some jazz and turn on the dooberry": "play some jazz | turn on the dooberry",
    "play some jazz and turn it up": "play some jazz | turn it up",
    "what time is it and what's the date": "what time is it | what's the date",
    "flip a coin and roll a dice": "flip a coin | roll a dice",
    # More than two, and several for Home Assistant, which takes these together.
    "turn off the lights, set a timer for ten minutes and play some jazz": (
        "turn off the lights | set a timer for ten minutes | play some jazz"
    ),
    "turn off the kitchen lights and the study lights and play some jazz": (
        "turn off the kitchen lights and the study lights | play some jazz"
    ),
    "turn off the kitchen and study lights and play some jazz": (
        "turn off the kitchen and study lights | play some jazz"
    ),
    "add milk and eggs to the shopping list and play some jazz": (
        "add milk and eggs to the shopping list | play some jazz"
    ),
    # Small talk.
    "tell me a joke and turn off the lights": "tell me a joke | turn off the lights",
    "turn off the lights and good night": "turn off the lights | good night",
    # What a part leaves out is in the one before it.
    "turn off the music and the lights": "turn off the music | turn off the lights",
    "turn off the lights and the music": "turn off the lights | turn off the music",
    "turn the music off and the lights": "turn the music off | turn the lights off",
    "turn off the music and the lights and the fan": (
        "turn off the music | turn off the lights and the fan"
    ),
    "pause the music and the timer": "pause the music | pause the timer",
    "what's the weather and the time": "what's the weather | what's the time",
    "tell me a joke and the weather": "tell me a joke | tell me the weather",
    # Of the weather, by its times and places.
    "what's the weather today and tomorrow": (
        "what's the weather today | what's the weather tomorrow"
    ),
    "what's the weather this afternoon and this evening": (
        "what's the weather this afternoon | what's the weather this evening"
    ),
    "what's the weather in Paris and in London": (
        "what's the weather in Paris | what's the weather in London"
    ),
    "is it raining here and in Leeds": "is it raining here | is it raining in Leeds",
    "is it going to rain and do I need a coat": "is it going to rain | do I need a coat",
    "when is sunrise and sunset": "when is sunrise | when is sunset",
    "when does the sun rise and set": "when does the sun rise | when does the sun set",
    "how warm is it outside and in the kitchen": (
        "how warm is it outside | how warm is it in the kitchen"
    ),
    "what's the temperature in the kitchen and outside": (
        "what's the temperature in the kitchen | what's the temperature outside"
    ),
    "will it rain this evening, turn off the lights": (
        "will it rain this evening | turn off the lights"
    ),
    "play jazz in the kitchen and the hall": "play jazz in the kitchen | play jazz in the hall",
    "play jazz in the kitchen and in the hall": "play jazz in the kitchen | play jazz in the hall",
    "play jazz in the kitchen and rock in the hall": (
        "play jazz in the kitchen | play rock in the hall"
    ),
    # What stands before the second place, or list, is for that one.
    "play jazz in the kitchen and rhythm and blues in the hall": (
        "play jazz in the kitchen | play rhythm and blues in the hall"
    ),
    "add milk and eggs to the shopping list and candles, matches and string to the jobs list": (
        "add milk and eggs to the shopping list | add candles, matches and string to the jobs list"
    ),
    "start a timer for an hour and a half, timer ten minutes": (
        "start a timer for an hour and a half | timer ten minutes"
    ),
    "add milk to the shopping list and bread and play some jazz": (
        "add milk to the shopping list and bread | play some jazz"
    ),
    "cancel the eggs timer and the rice timer": "cancel the eggs timer | cancel the rice timer",
    "how long is left on the eggs timer and the rice timer": (
        "how long is left on the eggs timer | how long is left on the rice timer"
    ),
    "add a minute to the eggs timer and two minutes to the rice timer": (
        "add a minute to the eggs timer | add two minutes to the rice timer"
    ),
    # And of a number, what the next one ends with.
    "set a five and a ten minute timer": "set a five minute timer | set a ten minute timer",
    "cancel the five and ten minute timers": (
        "cancel the five minute timers | cancel ten minute timers"
    ),
    "set a timer for the eggs for five minutes and the rice for ten minutes": (
        "set a timer for the eggs for five minutes | set a timer for the rice for ten minutes"
    ),
    # Another of the same.
    "set a timer for five minutes and another for ten": (
        "set a timer for five minutes | set another timer for ten"
    ),
    "set a five minute timer and another one for ten minutes": (
        "set a five minute timer | set another timer for ten minutes"
    ),
    "set a timer for five minutes and one for ten": (
        "set a timer for five minutes | set another timer for ten"
    ),
    "set a timer for five minutes, one for ten and one for fifteen": (
        "set a timer for five minutes | set another timer for ten | set another timer for fifteen"
    ),
    "set a timer for the eggs for five minutes and one for the rice for ten": (
        "set a timer for the eggs for five minutes | set another timer for the rice for ten"
    ),
    "set a five minute timer and another one": "set a five minute timer | set another timer",
    "set a five minute timer and a ten minute one": (
        "set a five minute timer | set a ten minute timer"
    ),
    "set a five minute timer for the eggs and a ten minute one for the rice": (
        "set a five minute timer for the eggs | set a ten minute timer for the rice"
    ),
    "cancel the pasta timer and the rice one": "cancel the pasta timer | cancel the rice timer",
    "pause the pasta timer and the other one": "pause the pasta timer | pause the other timer",
    "cancel the eggs timer and set one for the rice for ten minutes": (
        "cancel the eggs timer | set another timer for the rice for ten minutes"
    ),
    "play a song by queen and one by abba": "play a song by queen | play another song by abba",
    "play a song by queen and queue one by abba": (
        "play a song by queen | queue another song by abba"
    ),
    "play an album by queen and one by abba": "play an album by queen | play an album by abba",
    "find a recipe with chicken and one with beef": (
        "find a recipe with chicken | find a recipe with beef"
    ),
    # But not where that is only a name.
    "turn off the lamp and play one for my baby": "turn off the lamp | play one for my baby",
    # In rooms that there are, and in one that there is not.
    "set a five minute timer in the kitchen and a ten minute one in the hall": (
        "set a five minute timer in the kitchen | set a ten minute timer in the hall"
    ),
    "set a five minute timer in the garage and one for ten in the hall": (
        "set a five minute timer in the garage | set another timer for ten in the hall"
    ),
    # One for each.
    "set timers for five, ten and fifteen minutes": (
        "set a timer for five minutes | set a timer for ten minutes"
        " | set a timer for fifteen minutes"
    ),
    "set two timers for five and ten minutes": (
        "set a timer for five minutes | set a timer for ten minutes"
    ),
    "set two timers, one for five minutes and one for ten": (
        "set a timer for five minutes | set another timer for ten"
    ),
    "set 2 timers, one for 5 minutes and one for 10": (
        "set a timer for 5 minutes | set another timer for 10"
    ),
    # A name ends where another request begins, but not a message.
    "play earth, wind and fire and turn off the lights": (
        "play earth, wind and fire | turn off the lights"
    ),
    "turn off the lights and tell everyone dinner is ready and wash your hands": (
        "turn off the lights | tell everyone dinner is ready and wash your hands"
    ),
    # Lengths with "and" in them.
    "set a timer for an hour and ten minutes and turn off the lights": (
        "set a timer for an hour and ten minutes | turn off the lights"
    ),
    "turn off the lights and set a timer for an hour and a half": (
        "turn off the lights | set a timer for an hour and a half"
    ),
    "turn off the lights in ten minutes and play some jazz": (
        "turn off the lights in ten minutes | play some jazz"
    ),
    # Sums, whose numbers are not cut.
    "what's a hundred and five plus two and turn off the lights": (
        "what's a hundred and five plus two | turn off the lights"
    ),
    "what's six times seven and eight times nine": (
        "what's six times seven | what's eight times nine"
    ),
    "what's 15 and 20% of 60": "what's 15 % of 60 | what's 20% of 60",
    "play some jazz now and then turn off the lights": "play some jazz now | turn off the lights",
    # What asks for nothing is left out.
    "could you turn off the lights, please, and could you play some jazz, please": (
        "turn off the lights | could you play some jazz"
    ),
    "it's dark in here, turn on the lights and play some jazz": (
        "turn on the lights | play some jazz"
    ),
    "turn on the lights, it's dark in here, and play some jazz": (
        "turn on the lights | play some jazz"
    ),
    "turn off the lights, Isabeau, and play some jazz": "turn off the lights | play some jazz",
    # A reason is for the request that it stands beside, with the room and the thing it names.
    "it's dark in the kitchen turn on the lights and play some jazz": (
        "turn on the lights in the kitchen | play some jazz"
    ),
    "turn off the music, it's dark in the kitchen, turn on the lights": (
        "turn off the music | turn on the lights in the kitchen"
    ),
    "the garage door is open, close it and play some jazz": (
        "close the garage door | play some jazz"
    ),
    "it's late and I'm tired, turn off the lights and play some rain sounds": (
        "turn off the lights | play some rain sounds"
    ),
    "turn off the music so the baby can sleep and turn off the lights": (
        "turn off the music | turn off the lights"
    ),
    "I'm going to bed, turn off the lights": "I'm going to bed | turn off the lights",
    # "Can I" is for all that comes after it, until somebody else is asked, or another sentence.
    "can I play some jazz and turn off the lights": "play some jazz | can I turn off the lights",
    "can I play some jazz and could you open the garage door": (
        "play some jazz | could you open the garage door"
    ),
    "Can I play some jazz? Open the garage door.": "play some jazz | Open the garage door.",
    # A time set apart belongs to what comes after it.
    "play some jazz and in half an hour, turn off the lights": (
        "play some jazz | in half an hour, turn off the lights"
    ),
    # A name ends where a sentence does.
    "Play some jazz. It's dark in the kitchen, turn on the lights.": (
        "Play some jazz | turn on the lights in the kitchen"
    ),
    "Turn off the music. And the lights.": "Turn off the music | Turn off the lights.",
    "What time is it? The kitchen light is still on, turn it off.": (
        "What time is it | turn The kitchen light off"
    ),
}

#: These are one request each, or are for nobody here to take apart.
WHOLE = [
    "turn off the lights",
    "play simon and garfunkel",
    "play rock and roll",
    "play hello and goodbye",
    "play the beatles and the stones",
    "play earth, wind and fire",
    "play one more time and get lucky",
    "play one for my baby and one more for the road",
    "set a ten minute timer in the kitchen and the hall",
    "set a timer for an hour and ten minutes",
    "set a timer for two and a half minutes",
    "set a ten minute timer for eggs and bacon",
    "how long is left on the eggs and the rice",
    "cancel the eggs and rice timers",
    "play on and on",
    "play shut up and dance",
    "play get up, stand up",
    "play now and then in the kitchen",
    "play the lion, the witch and the wardrobe",
    "find a recipe for toad in the hole and gravy",
    "play here, there and everywhere",
    "play Thriller and Beat It",
    "play a hundred and one dalmatians",
    "play seven and seven is",
    "play Mr. Blue Sky",
    "play Mrs. Robinson and Ms. Jackson",
    "play Kill Bill Vol. 2",
    "play Panic! At the Disco",
    "what's five and six",
    "what's a hundred and five plus two",
    "what is five and a half plus two and a half",
    "tell everyone dinner is ready and turn off the lights",
    "tell everyone that dinner is ready, and to wash their hands",
    # Home Assistant takes these itself, and the last does nothing.
    "turn off the kitchen lights and the study lights",
    "add milk, eggs and bread to the shopping list",
    "turn off the lights and lock the front door",
    # All of it is for later, or only if.
    "in ten minutes turn off the lights and play some jazz",
    "turn off the lights at ten and play some jazz",
    "if it's dark then turn on the lights",
    "play some jazz and if it rains, close the garage door",
    "play some jazz and this evening, turn off the lights",
    "what's the weather in Paris and turn on the lights if it gets dark",
    # Nobody asks for it, or it is not said who does.
    "he wants to play some jazz and open the garage door",
    "I can't play some jazz and open the garage door",
    "play some jazz and he said, open the garage door",
    # What a reason after a request says of where need not be for what comes after it.
    "turn on the lights, it's dark in the kitchen, and play some jazz",
    # Not all of it is understood.
    "turn off the lights and fly to the moon",
    "fly to the moon and turn off the lights",
    "play some jazz and fly to the moon",
    "Play some jazz. Fly to the moon.",
    "turn off the lights but leave the lamp on and play jazz",
    # The numbers do not add up.
    "set three timers for five and ten minutes",
    "set two timers for five minutes",
    # Too many.
    ", ".join(["play some jazz"] * 7),
    "and",
    "",
]


async def test_a_sentence_is_taken_apart(home: Home) -> None:
    found = {said: " | ".join(await home.parts(said)) for said in APART}
    assert found == APART


async def test_what_is_one_request_stays_whole(home: Home) -> None:
    assert {said: await home.parts(said) for said in WHOLE} == dict.fromkeys(WHOLE, ())


@pytest.mark.parametrize("before", NO_ORDERS)
async def test_no_door_moves_unless_that_is_asked_for(home: Home, before: str) -> None:
    """However that is said beside requests for other skills."""
    for door in ("open the garage door", "unlock the front door"):
        for text in (
            f"play some jazz and {before} {door}",
            f"play some jazz, {before}, {door}",
            f"{before} play some jazz and {door}",
            f"{before} {door} and what time is it",
            f"set a timer for ten minutes and {before}, {door}",
        ):
            await home.say(text)
            assert [given for given in home.given if "door" in given] == [], text


async def test_leave_may_be_asked_after_what_it_is_for(home: Home) -> None:
    for text in (
        "open the garage door, can I",
        "open the garage door, excuse me, can I",
        "play some jazz and open the garage door, may I",
        "what time is it, and unlock the front door, sorry, could we",
    ):
        await home.say(text)
        assert [given for given in home.given if "door" in given] == [], text


async def test_what_home_assistant_does_not_tell_is_left_whole(home: Home) -> None:
    """Without knowing that it has a sentence for a part, that may be the rest of a name."""
    skills = "what time is it and flip a coin"
    assert await home.parts(skills) == ("what time is it", "flip a coin")
    del home.api.ha.handlers[DEBUG]
    assert await home.parts("play some jazz and turn off the lights") == ()
    assert await home.parts(skills) == ("what time is it", "flip a coin")
    # Nor does it without the skill, or when that breaks.
    path = "/api/admin/modules/core.skill.homeassistant/enabled"
    await home.api.call("PUT", path, {"enabled": False})
    assert await home.parts("play some jazz and turn off the lights") == ()
    assert await home.parts(skills) == ("what time is it", "flip a coin")


async def test_the_administrators_phrases(home: Home) -> None:
    phrases = [
        {"says": ["movie night"], "means": "turn off the lights and play some jazz"},
        {"says": ["tea time"], "means": "set a timer for four minutes"},
        {"says": ["and tea"], "means": "flip a coin"},
    ]
    status, out = await home.api.call("PUT", "/api/admin/phrases", {"phrases": phrases})
    assert status == 200, out
    assert await home.comes("movie night") == ["ha.done.turned_off", "music.no_player"]
    # One may be a part, and a phrase for the whole comes first.
    assert await home.parts("turn off the lights and tea time") == (
        "turn off the lights",
        "set a timer for four minutes",
    )
    # What each would do is shown before it is saved.
    means = {"means": "turn off the {room} lights and flip a coin"}
    status, out = await home.api.call("POST", "/api/admin/phrases/check", means)
    assert status == 200, out
    assert (out["tool"], out["home_assistant"], out["last_resort"]) == (None, [], None)
    assert [(r["said"], r["tool"]) for r in out["requests"]] == [
        ("turn off the room lights", None),
        ("flip a coin", "core.random.coin"),
    ]


async def test_a_sentence_of_the_administrators_in_home_assistant_is_one(home: Home) -> None:
    own = "turn off the lights and play some jazz"

    def makes(message: dict[str, Any]) -> dict[str, Any]:
        theirs = {"match": True, "source": "trigger", "sentence_template": own}
        return {"results": [theirs if s == own else recognised(s) for s in message["sentences"]]}

    home.api.ha.handlers[DEBUG] = makes
    assert await home.parts(own) == ()
    await home.say(own)
    assert home.given == [own]
    assert await home.parts("turn off the lights and play some rock") != ()


# What comes of each.


async def test_each_is_answered_in_turn(home: Home) -> None:
    assert await home.comes("what time is it and turn off the lights") == [
        "clock.time",
        "ha.done.turned_off",
    ]
    assert home.given == ["turn off the lights"]
    reply = await home.say("Isabeau, turn off the lights and what time is it")
    assert (reply.text, reply.outcome_key) == ("ha.done.turned_off | clock.time", "core.clock.time")
    assert not reply.continue_conversation
    # All of it is said again, and one that is not understood is answered as before.
    assert await home.comes("say that again") == ["ha.done.turned_off", "clock.time"]
    assert home.given == []
    assert await home.comes("what time is it and fly to the moon") == ["ha.no_match.several"]


async def test_each_reply_is_a_sentence_of_its_own(
    house: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = {"core.clock.time": "It's noon", "core.clock.date": " It's Friday! "}

    def line(outcome: Outcome, _context: RequestContext) -> Line:
        return Line(text=lines.get(outcome.key, ""))

    monkeypatch.setattr(house.core.conversation, "_line", line)
    home = Home(house)
    said = "what's the date, what time is it, flip a coin and what's the date"
    assert (await home.say(said)).text == "It's Friday! It's noon. It's Friday!"


async def test_what_cannot_be_done_keeps_nothing_else_from_it(home: Home) -> None:
    said = "turn off the lights and flip a coin"
    home.fails["turn off"] = answered("error", "Sorry", code="failed_to_handle")
    failed, coin = await home.comes(said)
    assert (failed, coin.rpartition(".")[0]) == ("ha.error.failed_to_handle", "random.coin")
    # What Home Assistant does not follow after all is said last, whichever it is.
    home.fails["turn off"] = answered("error", "Sorry", code="no_intent_match")
    coin, rest = await home.comes(said)
    assert (coin.rpartition(".")[0], rest) == ("random.coin", "ha.partly_done")
    # The same is said once.
    assert await home.comes("turn off the lights and play some jazz") == [
        "music.no_player",
        "ha.partly_done",
    ]
    twice = "play jazz in the attic and play rock in the attic"
    assert await home.comes(twice) == ["music.no_player"]


async def test_a_question_comes_last_and_the_others_wait(home: Home) -> None:
    reply = await home.say("set a timer and what time is it")
    assert reply.text == "clock.time | timer.how_long"
    assert reply.continue_conversation
    assert await home.comes("ten minutes") == ["ha.done.timer_started"]
    assert home.given == ["set a timer for 10 minutes"]

    # In a chat it has to ask where as well, which is for all of them.
    async def chat(text: str) -> list[str]:
        return await home.comes(text, None)

    said = "set a timer for five minutes and set a pasta timer and what time is it"
    assert await chat(said) == ["clock.time", "ask.room"]
    assert await chat("the hall") == ["timer.started", "timer.how_long"]
    assert await chat("ten minutes") == ["timer.started"]
    assert await chat("set timers for five and ten minutes") == ["ask.room"]
    assert await chat("the kitchen") == ["timer.started", "timer.started"]
    # Unless one of them says where.
    assert await chat("set a timer for five minutes in the hall and one for ten") == [
        "timer.started",
        "ask.room",
    ]
    # An answer that does not do keeps none of the others from being asked.
    assert await chat(said) == ["clock.time", "ask.room"]
    assert await chat("in the garage") == ["room.unknown", "timer.how_long"]
    # They go with the question.
    assert await chat(said) == ["clock.time", "ask.room"]
    assert await chat("never mind") == ["ask.cancelled"]
    assert await chat("ten minutes") == ["ha.no_match"]


async def test_an_answer_may_come_with_other_requests(home: Home) -> None:
    async def asks(text: str, question: str, *turns: tuple[str, str]) -> None:
        for said, comes in ((text, question), *turns):
            assert (said, " | ".join(await home.comes(said))) == (said, comes)

    how_long = ("set a timer", "timer.how_long")
    after = "timer_started | ha.done.turned_off"
    await asks(*how_long, ("ten minutes, and turn off the lights", f"ha.done.{after}"))
    assert home.given == ["set a timer for 10 minutes", "turn off the lights"]
    said = "ten minutes and thirty seconds for the eggs and turn off the lights, please"
    await asks(*how_long, (said, f"ha.done.{after}"))
    assert home.given[0] == "set a timer for 10 minutes 30 seconds called eggs"
    said = "ten minutes, what time is it and turn off the lights"
    await asks(*how_long, (said, "ha.done.timer_started | clock.time | ha.done.turned_off"))
    # An answer that is only that, or none: "set a timer for ten minutes" may be one by itself.
    await asks(*how_long, ("ten minutes and thirty seconds", "ha.done.timer_started"))
    await asks(*how_long, ("ten minutes, thank you", "ha.done.timer_started"))
    await asks(*how_long, ("no, turn off the lights", "ha.done.turned_off"))
    said = "set a timer for ten minutes for the eggs and set another timer"
    await asks(*how_long, (said, "ha.done.timer_started | timer.how_long"))
    await asks(
        *how_long, ("what time is it and turn off the lights", "clock.time | ha.done.turned_off")
    )
    # A choice, and a yes.
    need = ("help me", "calls.need")
    await asks(*need, ("yes, and turn on the lights", "calls.alerting | ha.done.turned_on"))
    assert await home.comes("false alarm") == ["calls.stood_down"]  # it was sent at once
    # Somebody's own words are all of them.
    await asks("tell everyone", "calls.what", ("dinner is ready and wash your hands", "calls.told"))
    # And a room, in a chat.
    assert await home.comes("set a timer for five minutes", None) == ["ask.room"]
    both = ["timer.started", "clock.time"]
    assert await home.comes("in the kitchen, and what time is it", None) == both


async def test_the_end_of_a_sentence_may_say_that_it_is_all(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    def keeps(_device: str | None) -> bool:
        return True

    listening = home.api.core.conversation._listening  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(listening, "keeps", keeps)
    for end in ("", " and what time is it"):
        assert (await home.say(f"turn off the lights{end}")).continue_conversation
        for words in (", that's all", " and that's it, thanks", ". That will be all."):
            reply = await home.say(f"turn off the lights{end}{words}")
            assert reply.text == "ha.done.turned_off" + (" | clock.time" if end else ""), words
            assert not reply.continue_conversation, words
            assert home.given == ["turn off the lights"]


async def test_one_taken_back_in_the_same_breath(home: Home) -> None:
    for said in (
        "turn off the lights, never mind",
        "turn off the lights and play some jazz. Oh, forget it.",
        "set a timer for, never mind",
    ):
        reply = await home.say(said)
        assert (reply.outcome_key, home.given) == ("core.ask.cancelled", []), said
        assert (await home.tries(said))["ends"] == "always"
    # These are the words of the message.
    assert await home.comes("tell everyone I'm staying, I changed my mind") == ["calls.told"]
    assert await home.comes("tell everyone") == ["calls.what"]
    assert await home.comes("I'm staying, I changed my mind") == ["calls.told"]
    assert await home.comes("set a timer") == ["timer.how_long"]
    assert await home.comes("ten minutes, no, never mind") == ["ask.cancelled"]


# Emergencies.


async def test_an_emergency_comes_first_whatever_the_rest_is(home: Home) -> None:
    both = ["calls.emergency_number", "ha.done.turned_on"]
    assert await home.comes("turn on the lights and call the police") == both
    # What is not followed is passed over, and what is understood is done all the same.
    said = "call an ambulance, turn on the lights and get everyone out"
    assert await home.comes(said) == both
    assert home.given == ["turn on the lights"]
    # It does not wait for a question, and neither does what was asked for before.
    assert await home.comes("set a timer") == ["timer.how_long"]
    assert await home.comes(said) == both
    assert await home.comes("ten minutes") == ["ha.no_match"]
    # The panel shows the same.
    tried = await home.tries(said)
    assert [(r["said"], r["tool"]) for r in tried["requests"]] == [
        ("call an ambulance", "core.calls.emergency"),
        ("turn on the lights", None),
    ]


async def test_help_is_called_for_among_other_words(home: Home) -> None:
    reply = await home.say("my brother fell down the stairs, call an ambulance and hurry up")
    assert reply.text == "calls.alerting | calls.emergency_number"
    assert reply.continue_conversation  # to call it off
    assert await home.comes("cancel") == ["calls.alert_cancelled"]
    # Where it is asked first whether help is needed, that is the question that waits.
    assert await home.comes("help me and what time is it") == ["clock.time", "calls.need"]
    assert await home.comes("no and turn on the lights") != ["calls.alerting"]


async def test_a_message_about_an_emergency_is_a_message(home: Home) -> None:
    said = "tell everyone there's a fire and call the fire brigade"
    assert await home.comes(said) == ["calls.told"]
    assert (await home.tries(said))["requests"] == []


# The panel.


async def test_trying_a_sentence_shows_each_request(home: Home) -> None:
    status, _ = await home.api.call("POST", "/api/admin/people", {"name": "Sam"})
    assert status == 201
    tried = await home.tries("it's Sam, turn off the lights, tell me a joke and flip a coin")
    assert (tried["person"], tried["matches"], tried["home_assistant"]) == ("Sam", [], [])
    lights, joke, coin = tried["requests"]
    assert (lights["said"], lights["tool"]) == ("turn off the lights", None)
    assert [says["status"] for says in lights["home_assistant"]] == ["understood"]
    assert (joke["said"], joke["tool"], joke["last_resort"]) == (
        "tell me a joke",
        None,
        "core.chat.joke",
    )
    assert (coin["said"], coin["tool"], coin["home_assistant"]) == (
        "flip a coin",
        "core.random.coin",
        [],
    )
    # One request, with all that is said of it, is shown as before.
    tried = await home.tries("it's Sam, could you tell me what time it is, please, that's all")
    assert (tried["person"], tried["requests"]) == ("Sam", [])
    assert [m["tool"] for m in tried["matches"]] == ["core.clock.time"]
