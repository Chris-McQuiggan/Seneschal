"""Requests that nobody makes just now (`seneschal.api.Requests`), with the whole core."""

from __future__ import annotations

from typing import Any

import pytest

from seneschal.api import Carried, RequestContext
from seneschal.core import ha_sentences
from seneschal.core.characters import Permissions
from seneschal.core.people import PersonNeeds
from seneschal.core.unasked import Unasked
from tests.test_admin_api import Api
from tests.test_people import World, world

__all__ = ["world"]


class Later:
    def __init__(self, api: Api) -> None:
        self.api, self.core = api, api.core
        self.requests = Unasked(self.core)
        [self.character] = self.core.known.values()
        self.context = RequestContext(
            character_id=self.character.id, language="en", text="", area_id="study"
        )
        #: What Home Assistant understands: a sentence, and its intent.
        self.knows = {"turn on the lights": "HassTurnOn", "is the door open": "HassGetState"}
        self.unknown: dict[str, str] = {}
        api.ha.handlers["get_states"] = lambda _m: []
        api.ha.handlers[ha_sentences.DEBUG] = self._debug

    def _debug(self, message: dict[str, Any]) -> object:
        def one(sentence: str) -> object:
            if (intent := self.knows.get(sentence.casefold())) is None:
                return None
            return {
                "intent": {"name": intent},
                "slots": {},
                "match": not self.unknown,
                "source": "builtin",
                "unmatched_slots": self.unknown,
            }

        return {"results": [one(s) for s in message["sentences"]]}

    async def comes(self, text: str) -> str:
        found = await self.requests.rehearse(text, self.context)
        if found.instead is not None:
            return found.instead.key.removeprefix("core.")
        return "answered" if found.reads else "done"

    async def do(self, text: str) -> tuple[Carried, ...]:
        return await self.requests.carry_out(text, self.character.id, None, "study")

    def sent(self) -> list[str]:
        """What was asked of Home Assistant's agent since this was last looked at."""
        found = [m["text"] for m in self.api.ha.received if m["type"] == "conversation/process"]
        self.api.ha.received.clear()
        return [str(text) for text in found]


async def test_what_would_come_of_a_request(world: World) -> None:
    later = Later(world.api)
    name = later.character.name
    assert later.requests.characters() == {later.character.id: name}
    assert await later.comes("what time is it") == "answered"
    assert await later.comes("turn on the lights") == "done"
    assert await later.comes("is the door open") == "answered"
    assert await later.comes("tell me a joke") == "answered"  # which is tried last
    assert await later.comes("what time is it and turn on the lights") == "done"
    assert await later.comes("fly to the moon") == "ha.no_match"
    assert await later.comes("what time is it and fly to the moon") != "done"
    assert await later.comes("never mind") == "ha.no_match"
    assert await later.comes("say that again") == "ha.no_match"
    later.unknown = {"name": "lights"}
    assert await later.comes("turn on the lights") == "ha.no_match"
    assert later.sent() == []  # nothing was run
    nobody = later.context.model_copy(update={"character_id": "ghost"})
    found = await later.requests.rehearse("what time is it", nobody)
    assert found.instead is not None


async def test_what_the_character_may_not_do(world: World) -> None:
    later = Later(world.api)
    denied = Permissions(denied_tools=("core.clock.time", "core.ha.delegate"))
    later.core.known[later.character.id] = later.character.model_copy(
        update={"permissions": denied}
    )
    assert await later.comes("what time is it") == "character.not_permitted"
    assert await later.comes("turn on the lights") == "character.not_permitted"
    assert await later.comes("what's the date") == "answered"
    [done] = await later.do("what time is it")
    assert done.outcome.key == "core.character.not_permitted"
    # What it may not do now, although it might when it was asked.
    [done] = await later.do("turn on the lights")
    assert (done.outcome.key, later.sent()) == ("core.character.not_permitted", [])


@pytest.mark.parametrize("need", ["any", "voice"])
async def test_what_depends_on_who_asks(world: World, need: Any) -> None:
    later = Later(world.api)
    later.core.person_needs = PersonNeeds(tools={"core.clock.time": need})
    assert await later.comes("what time is it") == "person.unknown"
    [done] = await later.do("what time is it")
    assert done.outcome.key.startswith("core.person.")
    assert done.outcome.severity == "warning"


async def test_carrying_out_a_request(world: World) -> None:
    later = Later(world.api)
    [done] = await later.do("What time is it?")
    assert (done.outcome.key, done.reads) == ("core.clock.time", True)
    [done] = await later.do("turn on the lights")
    assert (done.outcome.severity, done.reads) == ("info", False)
    assert later.sent() == ["turn on the lights"]
    first, second = await later.do("turn on the lights and what time is it")
    assert (first.reads, second.reads) == (False, True)
    assert (await later.requests.carry_out("sing", "ghost", None, None))[0].outcome.severity == (
        "error"
    )
    # Nothing of it is a reply that somebody could ask to hear again, or take for theirs.
    said = await later.core.conversation.handle(
        later.character,
        "say that again",
        language="en",
        conversation_id="c1",
        device_id=None,
        satellite_id=None,
    )
    assert said.outcome_key == "core.ask.nothing_again"
