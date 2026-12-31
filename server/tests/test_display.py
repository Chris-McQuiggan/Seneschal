"""`core.skill.display`: display clients' declared commands as tools, targeted and refused by the
client's own rules (design 12, ADR-009), driven through the reference client."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
import seneschal_surface as surface
from pydantic import ValidationError
from seneschal_surface.client import Refused, SurfaceClient, people_known
from whenever import Instant

from seneschal.api import Fact, Outcome, RequestContext, TextFact
from seneschal.core.characters import Permissions, shipped_cast
from seneschal.core.feedback import Exchange
from seneschal.core.packs import catalogue, sample_facts
from seneschal.core.people import PersonNeeds
from seneschal.modules.responder_templates import ResponderTemplatesSettings, TemplateResponder
from seneschal.modules.skill_display import (
    COMMON,
    DisplaySettings,
    DisplaySkill,
    in_locale,
    render,
    rewrite,
)
from tests.fakes.host import FakeHost
from tests.test_admin_api import Api
from tests.test_surface import client, pair, wait_for
from tests.test_timers import house, say

__all__ = ["house"]

NOW = Instant.from_utc(2026, 12, 17, 9, 30)

RECIPES = surface.ClientList(
    values=(
        surface.ListValue(value="r-pancakes", names=("pancakes", "the pancake recipe")),
        surface.ListValue(value="r-waffles", names=("waffles",)),
    )
)

COMMANDS = (
    surface.Command(id="go_home", sentences={"en": ("go home", "go to the home screen")}),
    surface.Command(
        id="recipes.open",
        arguments={"recipe": "string"},
        sentences={"en": ("open {recipe}",)},
        outcomes=(
            surface.CommandOutcome(
                key="testhub.book_opened", facts={"title": "text"}, lines={"en": "Opening {title}."}
            ),
        ),
        description="Open a recipe",
    ),
    surface.Command(
        id="close", arguments={"widget": "string?"}, sentences={"en": ("close (that|it)",)}
    ),
)


class Screen:
    """A reference client that records what it is asked and answers as told."""

    def __init__(self, display: SurfaceClient, token: str = "") -> None:
        self.display = display
        self.token = token
        self.invoked: list[surface.Invoke] = []
        self.accepted: list[str] = []
        self.answer = surface.CommandResult(status="done")
        self.offer_answer = surface.CommandResult(status="done")
        display.handlers["command.invoke"] = self._invoke
        display.handlers["offer.accept"] = self._accept

    async def _invoke(self, message: surface.Envelope) -> surface.Message:
        self.invoked.append(surface.params(surface.Invoke, message))
        return self.answer

    async def _accept(self, message: surface.Envelope) -> surface.Message:
        self.accepted.append(surface.params(surface.AcceptOffer, message).id)
        return self.offer_answer


_OPEN: list[SurfaceClient] = []


@pytest.fixture(autouse=True)
async def _close_clients() -> AsyncIterator[None]:
    yield
    while _OPEN:
        await _OPEN.pop().close()


async def screen(
    api: Api,
    name: str,
    instance: str,
    area_id: str | None = None,
    device: str | None = None,
    **hello: Any,
) -> Screen:
    _, token = await pair(api, name, area_id=area_id, satellite_device_id=device)
    display = client(api, token, instance=instance, **hello)
    _OPEN.append(display)
    await display.connect()
    found = Screen(display, token)
    await display.declare(COMMANDS, replace=True)
    await wait_for(lambda: f"core.display.{instance}.go_home" in api.core.modules.tools())
    return found


def nobody_else_understands(api: Api, code: str = "no_intent_match") -> None:
    """Home Assistant understands nothing from here on, or finds nothing a request is about."""

    def answer(_msg: dict[str, Any]) -> dict[str, Any]:
        return {
            "response": {
                "speech": {"plain": {"speech": "Sorry, I couldn't understand that"}},
                "response_type": "error",
                "data": {"code": code},
            }
        }

    api.ha.handlers["conversation/process"] = answer


@pytest.fixture
async def kitchen(house: Api) -> Screen:
    return await screen(house, "Kitchen display", "kitchen", device="dev-ka")


async def test_declared_commands_are_tools_with_their_sentences(
    house: Api, kitchen: Screen
) -> None:
    tools = house.core.modules.tools()
    assert tools["core.display.kitchen.recipes.open"][0] == "core.skill.display"
    assert tools["core.display.kitchen.close"][1].arguments == {
        "widget": "string?",
        "display": "string?",
    }
    reply = await say(house, "go home", "dev-ka")
    assert reply.outcome_key == "core.display.done"
    assert kitchen.invoked == [surface.Invoke(command="go_home")]


async def test_lists_fill_the_arguments(house: Api, kitchen: Screen) -> None:
    await kitchen.display.set_lists({"recipe": RECIPES})
    kitchen.answer = surface.CommandResult(
        status="done", outcome="testhub.book_opened", facts={"title": "Waffles"}
    )
    reply = await say(house, "open waffles", "dev-ka")
    assert kitchen.invoked[-1].arguments == {"recipe": "r-waffles"}
    assert reply.outcome_key == "testhub.book_opened"
    assert reply.text == "There we are. Opening Waffles."
    await say(house, "open the pancake recipe", "dev-ka")
    assert kitchen.invoked[-1].arguments == {"recipe": "r-pancakes"}

    # A stale update is dropped; a newer one replaces the list.
    stale = surface.ListsUpdate(seq=0, lists={"recipe": surface.ClientList()})
    await kitchen.display.call("lists.update", stale)
    await say(house, "open waffles", "dev-ka")
    assert kitchen.invoked[-1].arguments == {"recipe": "r-waffles"}
    await kitchen.display.set_lists({"recipe": surface.ClientList()})
    reply = await say(house, "open waffles", "dev-ka")
    assert reply.outcome_key != "testhub.book_opened"
    assert len(kitchen.invoked) == 3


async def test_using_the_screen_recompiles_no_sentences(
    house: Api, kitchen: Screen, monkeypatch: pytest.MonkeyPatch
) -> None:
    recognizer: Any = house.core.modules.instance("core.intent.templates")
    compiles: list[int] = []
    load = recognizer.load_sentences

    def counted(*args: Any) -> Any:
        compiles.append(1)
        return load(*args)

    monkeypatch.setattr(recognizer, "load_sentences", counted)
    # What a screen sends as it is used: its lists, what is shown, offers and availability,
    # and the same commands declared again.
    await kitchen.display.set_lists({"recipe": RECIPES})
    await kitchen.display.set_context({"widget": "w-1"})
    await kitchen.display.set_offers(())
    await kitchen.display.set_availability({"close": {"en": "Nothing is open."}})
    await kitchen.display.declare(COMMANDS, replace=True)
    await kitchen.display.declare(COMMANDS[:1])
    reply = await say(house, "open waffles", "dev-ka")
    assert kitchen.invoked[-1].arguments == {"recipe": "r-waffles"}, reply
    assert compiles == []
    # A command that really changes is compiled.
    more = surface.Command(id="timers.show", sentences={"en": ("show the timers",)})
    await kitchen.display.declare((more,))
    await wait_for(lambda: compiles == [1])
    await say(house, "show the timers", "dev-ka")
    assert kitchen.invoked[-1].command == "timers.show"


async def test_availability_context_and_refusals(house: Api, kitchen: Screen) -> None:
    await kitchen.display.set_availability({"close": {"en": "Nothing is open."}})
    reply = await say(house, "close that", "dev-ka")
    assert reply.outcome_key == "core.display.not_here"
    assert "Nothing is open." in reply.text
    assert kitchen.invoked == []

    await kitchen.display.set_availability({})
    await kitchen.display.set_context({"widget": "w-7"})
    kitchen.answer = surface.CommandResult(status="shown")
    reply = await say(house, "close it", "dev-ka")
    assert kitchen.invoked == [surface.Invoke(command="close", arguments={"widget": "w-7"})]
    assert reply.outcome_key == "core.display.shown"
    assert reply.text  # shown, but the satellite does not fall silent

    kitchen.answer = surface.CommandResult(status="refused", reason={"en": "Not on this screen."})
    reply = await say(house, "go home", "dev-ka")
    assert reply.outcome_key == "core.display.refused"
    assert "Not on this screen." in reply.text


async def test_outcomes_are_pack_keys(house: Api, kitchen: Screen) -> None:
    """A client names one of the replies any display may give, or one of its own, which an
    administrator can word and Seneschal keeps no list of."""
    extra = (
        surface.Command(
            id="media.pause",
            sentences={"en": ("pause",)},
            outcomes=(
                surface.CommandOutcome(key="testhub.paused", lines={"en": "Paused on {display}."}),
                surface.CommandOutcome(key="otherhub.resumed", lines={"en": "Playing again."}),
            ),
        ),
        surface.Command(id="timers.start", sentences={"en": ("start the pasta",)}),
    )
    await kitchen.display.declare(COMMANDS + extra, replace=True)
    await wait_for(lambda: "core.display.kitchen.media.pause" in house.core.modules.tools())
    # The pack editor offers the client's own key, so that an administrator can word it.
    entries = {e.key: e for e in house.core.outcome_catalogue()}
    assert entries["testhub.paused"].source == "core.skill.display"
    assert {"display", "room", "display_speech"} <= entries["testhub.paused"].facts.keys()
    assert entries["testhub.book_opened"].facts["title"].type == "text"
    assert entries["core.timer.started"].source == "core.skill.timers"
    # One that is neither its own nor Seneschal's may be another product's: not offered.
    assert "otherhub.resumed" not in entries

    # No line in the pack: the character's general line, with the client's own words.
    kitchen.answer = surface.CommandResult(status="done", outcome="testhub.paused")
    reply = await say(house, "pause", "dev-ka")
    assert (reply.outcome_key, reply.text) == (
        "testhub.paused",
        "There we are. Paused on Kitchen display.",
    )
    kitchen.answer = surface.CommandResult(status="done", outcome="otherhub.resumed")
    assert (await say(house, "pause", "dev-ka")).text == "There we are. Playing again."
    kitchen.answer = surface.CommandResult(status="done", outcome="testhub.paused")
    # Worded in the character's pack: the character's line.
    pack = house.core.packs("isabeau")["en"]
    edited = pack.replace(
        '"_default": [', '"testhub.paused": [{"say": "Paused, as you wish."}],\n\t"_default": [', 1
    )
    status, out = await house.call(
        "PUT", "/api/admin/characters/isabeau/packs/en", {"text": edited}
    )
    assert status == 200, out
    reply = await say(house, "pause", "dev-ka")
    assert reply.text == "Paused, as you wish."

    # A reply any display may give, without declaring it: the characters' timer lines, in the
    # display's room.
    kitchen.answer = surface.CommandResult(
        status="done", outcome="core.timer.started", facts={"duration": 300, "name": "pasta"}
    )
    reply = await say(house, "start the pasta", "dev-ka")
    assert reply.outcome_key == "core.timer.started"
    assert reply.text == "The pasta timer is set: five minutes, in the Kitchen."
    # An accepted offer may name one too, or any the client declared.
    await kitchen.display.set_offers((surface.Offer(id="o-1", kind="timer"),))
    kitchen.offer_answer = kitchen.answer
    reply = await say(house, "start the timer", "dev-ka")
    assert reply.outcome_key == "core.timer.started"
    # A fact of another type is left out.
    kitchen.answer = surface.CommandResult(
        status="done", outcome="core.timer.started", facts={"duration": "soon"}
    )
    reply = await say(house, "start the pasta", "dev-ka")
    assert "soon" not in reply.text


async def test_targeting(house: Api, kitchen: Screen) -> None:
    hall = await screen(house, "Hall display", "hall", area_id="hall")
    # The client paired with the satellite, then the one in the room.
    await say(house, "go home", "dev-ka")
    await say(house, "go home", "dev-hall")
    assert (len(kitchen.invoked), len(hall.invoked)) == (1, 1)
    # A client named elsewhere.
    await say(house, "go home on the kitchen screen", "dev-hall")
    assert len(kitchen.invoked) == 2
    await say(house, "go home on the hall display", "dev-ka")
    assert len(hall.invoked) == 2
    # No client in the room: the request is passed on. Several with no room known.
    reply = await say(house, "go home", "dev-attic")
    assert reply.outcome_key == "core.ha.done"
    reply = await say(house, "go home", conversation="c-typed")
    assert reply.outcome_key == "core.display.ambiguous"
    assert "Hall display" in reply.text
    assert "Kitchen display" in reply.text
    assert reply.continue_conversation
    # The answer names one, and the command goes there.
    reply = await say(house, "the kitchen one", conversation="c-typed")
    assert reply.outcome_key == "core.display.done"
    assert len(kitchen.invoked) == 3
    reply = await say(house, "go home", conversation="c-typed")
    reply = await say(house, "on the Hall display", conversation="c-typed")
    assert len(hall.invoked) == 3
    # Anything else is a new request.
    await say(house, "go home", conversation="c-typed")
    reply = await say(house, "what's the weather", conversation="c-typed")
    assert reply.outcome_key == "core.ha.done"
    # A command a named client lacks.
    await hall.display.declare((), ["go_home"])
    await wait_for(lambda: "core.display.hall.go_home" not in house.core.modules.tools())
    nobody_else_understands(house)
    reply = await say(house, "go home on the hall display", "dev-ka")
    assert reply.outcome_key == "core.display.no_client"
    assert (len(kitchen.invoked), len(hall.invoked)) == (3, 3)
    reply = await say(house, "go home")
    assert reply.outcome_key == "core.display.done"
    assert len(kitchen.invoked) == 4


async def test_a_display_is_called_what_the_administrator_calls_it(
    house: Api, kitchen: Screen
) -> None:
    hall = await screen(house, "Hall display", "hall", area_id="hall")
    _, listed = await house.call("GET", "/api/admin/displays")
    ids = {d["pairing"]["name"]: d["pairing"]["id"] for d in listed["displays"]}
    path = f"/api/admin/displays/{ids['Kitchen display']}/name"

    # Two of one name could not be told apart, however it is written.
    for taken in ("Hall display", " hall DISPLAY "):
        status, problem = await house.call("PUT", path, {"name": taken})
        assert (status, problem["error"]["code"]) == (409, "name_taken")
    status, problem = await house.call("POST", "/api/admin/displays", {"name": "kitchen display"})
    assert (status, problem["error"]["code"]) == (409, "name_taken")
    for nothing in ("", "  "):
        assert (await house.call("PUT", path, {"name": nothing}))[0] == 422
    assert (await house.call("PUT", "/api/admin/displays/99/name", {"name": "Den"}))[0] == 404

    # The new name counts from the next request on, said by people and by the characters.
    assert (await house.call("PUT", path, {"name": " Big Bertha "}))[0] == 204
    _, listed = await house.call("GET", "/api/admin/displays")
    assert {d["pairing"]["name"] for d in listed["displays"]} == {"Big Bertha", "Hall display"}
    await say(house, "go home on big bertha", "dev-hall")
    assert (len(kitchen.invoked), len(hall.invoked)) == (1, 0)
    reply = await say(house, "go home", conversation="c-typed")
    assert "Big Bertha" in reply.text
    await say(house, "big bertha", conversation="c-typed")
    assert len(kitchen.invoked) == 2
    described = house.core.modules.tools()["core.display.kitchen.go_home"][1].description
    assert described == "Big Bertha: go_home"
    # Its room still names it, and writing the same name in another way is no clash.
    await say(house, "go home on the kitchen screen", "dev-hall")
    assert len(kitchen.invoked) == 3
    assert (await house.call("PUT", path, {"name": "big bertha"}))[0] == 204
    _, audit = await house.call("GET", "/api/admin/audit")
    renamed = [e["detail"] for e in audit if e["action"] == "display.rename"]
    assert {"pairing": ids["Kitchen display"], "name": "Big Bertha"} in renamed


async def test_a_room_without_the_display_leaves_the_request_to_home_assistant(
    house: Api, kitchen: Screen
) -> None:
    """ "Turn it up" in a room with no display is for the speaker there."""
    # Home Assistant understands it.
    reply = await say(house, "go home", "dev-attic")
    assert reply.outcome_key == "core.ha.done"
    # It does not, or it finds nothing the request is about: the reply says why nothing happened,
    # not that nobody understood.
    for code in ("no_intent_match", "no_valid_targets"):
        nobody_else_understands(house, code)
        reply = await say(house, "go home", "dev-attic")
        assert reply.outcome_key == "core.display.no_client"
    # A display named is meant, wherever the person is.
    await say(house, "go home on the kitchen screen", "dev-attic")
    assert len(kitchen.invoked) == 1


async def test_a_tool_of_another_rooms_display_is_left_out(house: Api, kitchen: Screen) -> None:
    """Three displays share their words. Nobody in the kitchen is refused, or asked who they are,
    because of what the others' tools need, whichever comes first."""
    others = [
        await screen(house, f"{name} display", name, area_id="hall") for name in ("attic", "yard")
    ]
    assert not house.core.modules.health()["core.intent.templates"].reason
    denied = Permissions(denied_tools=("core.display.attic.go_home", "core.display.yard.close"))
    character = house.core.known["isabeau"]
    house.core.known["isabeau"] = character.model_copy(update={"permissions": denied})
    house.core.person_needs = PersonNeeds(
        tools={"core.display.attic.close": "any", "core.display.yard.go_home": "voice"}
    )
    for words in ("go home", "close that"):
        reply = await say(house, words, "dev-ka")
        assert reply.outcome_key == "core.display.done", words
    assert [i.command for i in kitchen.invoked] == ["go_home", "close"]
    assert [other.invoked for other in others] == [[], []]
    # Its own tool still has its own rules.
    reply = await say(house, "go home on the attic display", "dev-ka")
    assert reply.outcome_key == "core.character.not_permitted"


async def test_a_request_goes_to_a_display_that_has_what_it_names(
    house: Api, kitchen: Screen
) -> None:
    hall = await screen(house, "Hall display", "hall", area_id="hall")
    await kitchen.display.set_lists({"recipe": RECIPES})
    soup = surface.ListValue(value="hall-soup", names=("Leek Soup",))
    waffles = surface.ListValue(value="hall-waffles", names=("waffles",))
    await hall.display.set_lists({"recipe": surface.ClientList(values=(soup, waffles))})
    # Typed, with no room known: only the hall's has it.
    reply = await say(house, "open leek soup")
    assert reply.outcome_key == "core.display.done"
    assert hall.invoked[-1].arguments == {"recipe": "hall-soup"}
    # Both have it, each under a value of its own.
    reply = await say(house, "open waffles")
    assert reply.outcome_key == "core.display.ambiguous"
    assert "Hall display or Kitchen display" in reply.text
    reply = await say(house, "the second one")
    assert reply.outcome_key == "core.display.done"
    assert kitchen.invoked[-1].arguments == {"recipe": "r-waffles"}
    await say(house, "open waffles")
    await say(house, "hall")
    assert hall.invoked[-1].arguments == {"recipe": "hall-waffles"}
    # It is on a display, but not on the one here.
    nobody_else_understands(house)
    reply = await say(house, "open leek soup", "dev-ka")
    assert reply.outcome_key == "core.display.no_client"


async def test_words_for_something_else_are_passed_on(
    house: Api, kitchen: Screen, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ "Stop" with nothing playing on the display may be for something else."""
    stop = surface.Command(
        id="stop",
        sentences={"en": ("stop [the] video", "flip a coin")},
        outcomes=(
            surface.CommandOutcome(key="testhub.quiet", lines={"en": "Nothing is playing."}),
        ),
        passes=True,
    )
    await kitchen.display.declare((*COMMANDS, stop), replace=True)
    await wait_for(lambda: "core.display.kitchen.stop" in house.core.modules.tools())
    answers = (
        surface.CommandResult(status="passed", outcome="testhub.quiet"),
        surface.CommandResult(status="passed", reason={"en": "Nothing is playing."}),
        surface.CommandResult(status="passed"),
    )

    async def flipped() -> bool:
        reply = await say(house, "flip a coin", "dev-ka")
        return reply.outcome_key.startswith("core.random.coin.")

    # Another tool with the same words is next, then Home Assistant.
    for kitchen.answer in answers:
        assert await flipped()
        assert (await say(house, "stop the video", "dev-ka")).outcome_key == "core.ha.done"
    assert len(kitchen.invoked) == 2 * len(answers)
    # A refusal goes no further: the request was for the display, which says no.
    kitchen.answer = surface.CommandResult(status="refused", outcome="testhub.quiet")
    assert not await flipped()
    assert (await say(house, "stop the video", "dev-ka")).outcome_key == "testhub.quiet"
    nobody_else_understands(house)
    kept: list[Exchange] = []

    def keep(_place: str | None, exchange: Exchange) -> None:
        kept.append(exchange)

    monkeypatch.setattr(house.core.conversation, "_remember", keep)
    said: list[tuple[str, str]] = []
    for kitchen.answer in answers:
        reply = await say(house, "stop the video", "dev-ka")
        said.append((reply.outcome_key, reply.text.partition(": ")[2]))
        # The reply is the display's, should someone report it as wrong.
        assert kept[-1].tool == "core.display.kitchen.stop"
    assert said == [
        ("testhub.quiet", "Nothing is playing."),
        ("core.display.not_here", "Nothing is playing."),
        ("core.display.not_here", ""),
    ]
    # The same while the command is not available, and while the display is gone.
    asked = len(kitchen.invoked)
    await kitchen.display.set_availability({"stop": {"en": "Nothing is playing."}})
    assert await flipped()
    reply = await say(house, "stop the video", "dev-ka")
    assert reply.outcome_key == "core.display.not_here"
    assert len(kitchen.invoked) == asked
    await kitchen.display.close()
    await wait_for(lambda: house.core.displays.gone)
    assert await flipped()
    assert (await say(house, "stop the video", "dev-ka")).outcome_key == "core.display.unavailable"


async def test_a_tool_a_character_may_not_use_leaves_the_others(
    house: Api, kitchen: Screen
) -> None:
    now = surface.Command(id="now", sentences={"en": ("what time is it",)})
    await kitchen.display.declare((*COMMANDS, now), replace=True)
    await wait_for(lambda: "core.display.kitchen.now" in house.core.modules.tools())
    character = house.core.known["isabeau"]
    for denied, outcome in (
        (("core.clock.time",), "core.display.done"),
        (("core.display.kitchen.now",), "core.clock.time"),
        (("core.clock.time", "core.display.kitchen.now"), "core.character.not_permitted"),
    ):
        house.core.known["isabeau"] = character.model_copy(
            update={"permissions": Permissions(denied_tools=denied)}
        )
        assert (await say(house, "what time is it", "dev-ka")).outcome_key == outcome


PLAY = surface.Command(
    id="play",
    arguments={"title": "string", "times": "integer?"},
    sentences={"en": ("play {title} [{times} times]",)},
    outcomes=(surface.CommandOutcome(key="testhub.which", facts={"kind": "text"}),),
)


def choices(*names: str) -> tuple[surface.ListValue, ...]:
    return tuple(surface.ListValue(value=f"v-{n}", names=(n, f"{n} clip")) for n in names)


async def test_a_display_asks_which_of_several_things_was_meant(
    house: Api, kitchen: Screen
) -> None:
    await kitchen.display.declare((*COMMANDS, PLAY), replace=True)
    await wait_for(lambda: "core.display.kitchen.play" in house.core.modules.tools())
    twice = surface.ListValue(value="2", names=("two",))
    await kitchen.display.set_lists(
        {
            "title": surface.ClientList(wildcard=True),
            "times": surface.ClientList(values=(twice,)),
        }
    )
    lasagnes = choices("Beef lasagne", "Vegetable lasagne")
    which = surface.CommandResult(status="ask", argument="title", choices=lasagnes)
    done = surface.CommandResult(status="done")

    async def answered(words: str) -> list[dict[str, Any]]:
        kitchen.invoked.clear()
        kitchen.answer = which
        reply = await say(house, "play lasagne two times", "dev-ka")
        assert reply.outcome_key == "core.display.which"
        assert reply.text == "Which would you like: Beef lasagne or Vegetable lasagne?"
        assert reply.continue_conversation
        kitchen.answer = done
        await say(house, words, "dev-ka")
        return [dict(i.arguments) for i in kitchen.invoked]

    asked = {"title": "lasagne", "times": 2}
    for words in (
        "Vegetable lasagne",
        "the vegetable lasagne, please",
        "the vegetable one",
        "vegetable lasagne clip",
        "the second one",
        "I meant the second",
    ):
        assert await answered(words) == [asked, {"title": "v-Vegetable lasagne", "times": 2}], words
    # What fits both, or neither, or is a request of its own, does not run it again.
    for words in ("lasagne", "the fish one", "go home", "never mind", "stop"):
        invoked = await answered(words)
        assert invoked[0] == asked
        assert all("title" not in arguments for arguments in invoked[1:]), words

    # A question may follow another. More than a few choices are on the screen, not read out.
    kitchen.answer = which
    await say(house, "play lasagne", "dev-ka")
    many = choices("one", "two", "three", "four")
    kitchen.answer = surface.CommandResult(status="ask", argument="title", choices=many)
    reply = await say(house, "the first one", "dev-ka")
    assert reply.outcome_key == "core.display.which"
    assert reply.text == "There are a few of those, on the screen. Which would you like?"
    # The client may put it in an outcome of its own.
    kitchen.answer = surface.CommandResult(
        status="ask", argument="title", choices=lasagnes, outcome="testhub.which"
    )
    reply = await say(house, "the fourth one", "dev-ka")
    assert kitchen.invoked[-1].arguments == {"title": "v-four"}
    assert (reply.outcome_key, reply.continue_conversation) == ("testhub.which", True)
    assert reply.text == "Which would you like: Beef lasagne or Vegetable lasagne?"
    # Or in one that every display may use. What it does not show is read out, all of it.
    kitchen.answer = surface.CommandResult(
        status="ask",
        argument="title",
        choices=many,
        on_screen=False,
        outcome="core.search.where",
        facts={"query": "lasagne"},
    )
    reply = await say(house, "play lasagne", "dev-ka", conversation="c3")
    assert (reply.outcome_key, reply.continue_conversation) == ("core.search.where", True)
    assert reply.text == "Where shall I look: one, two, three or four?"
    kitchen.answer = done
    await say(house, "in the fourth", "dev-ka", conversation="c3")
    assert kitchen.invoked[-1].arguments == {"title": "v-four"}
    # It asks about an argument of the command's, and not about an offer.
    for argument in ("times", "colour"):
        kitchen.answer = surface.CommandResult(status="ask", argument=argument, choices=lasagnes)
        reply = await say(house, "play lasagne", "dev-ka", conversation="c2")
        assert (reply.outcome_key, reply.continue_conversation) == ("core.display.refused", False)
    kitchen.offer_answer = which
    await kitchen.display.set_offers((surface.Offer(id="o-1", kind="timer"),))
    reply = await say(house, "start the timer", "dev-ka", conversation="c2")
    assert reply.outcome_key == "core.display.refused"


async def test_which_display_then_which_of_its_things(house: Api, kitchen: Screen) -> None:
    hall = await screen(house, "Hall display", "hall", area_id="hall")
    for each in (kitchen, hall):
        await each.display.declare((*COMMANDS, PLAY), replace=True)
        await each.display.set_lists({"title": surface.ClientList(wildcard=True)})
    await wait_for(lambda: "core.display.hall.play" in house.core.modules.tools())
    reply = await say(house, "play lasagne")
    assert reply.outcome_key == "core.display.ambiguous"
    hall.answer = surface.CommandResult(
        status="ask", argument="title", choices=choices("Beef", "Vegetable")
    )
    reply = await say(house, "the hall one")
    assert reply.outcome_key == "core.display.which"
    hall.answer = surface.CommandResult(status="done")
    # The answer is for the display that asked, though the kitchen's could play anything too.
    reply = await say(house, "beef")
    assert reply.outcome_key == "core.display.done"
    assert [i.arguments for i in hall.invoked] == [{"title": "lasagne"}, {"title": "v-Beef"}]
    assert kitchen.invoked == []


async def test_list_values_have_the_arguments_type(house: Api, kitchen: Screen) -> None:
    channel = surface.Command(
        id="tune",
        arguments={"channel": "integer", "loud": "boolean?", "gain": "number?"},
        sentences={"en": ("tune to {channel} [{loud}] [{gain}]",)},
    )
    await kitchen.display.declare((*COMMANDS, channel), replace=True)
    await wait_for(lambda: "core.display.kitchen.tune" in house.core.modules.tools())

    def named(**values: str) -> surface.ClientList:
        return surface.ClientList(
            values=tuple(surface.ListValue(value=v, names=(n,)) for n, v in values.items())
        )

    await kitchen.display.set_lists(
        {
            "channel": named(News="7", Film="film"),
            "loud": named(loudly="true"),
            "gain": named(half="0.5"),
        }
    )
    await say(house, "tune to news loudly half", "dev-ka")
    assert kitchen.invoked[-1].arguments == {"channel": 7, "loud": True, "gain": 0.5}
    # One that does not fit is not something the display has.
    reply = await say(house, "tune to film", "dev-ka")
    assert reply.outcome_key == "core.ha.done"
    assert len(kitchen.invoked) == 1


async def test_refusals_have_a_type_and_facts(house: Api, kitchen: Screen) -> None:
    steps = surface.Command(
        id="recipe.step",
        sentences={"en": ("next step",)},
        outcomes=(
            surface.CommandOutcome(
                key="testhub.oven_cold", facts={"things": "list"}, lines={"en": "First: {things}."}
            ),
            surface.CommandOutcome(key="testhub.oven_broken"),
        ),
    )
    await kitchen.display.declare((*COMMANDS, steps), replace=True)
    await wait_for(lambda: "core.display.kitchen.recipe.step" in house.core.modules.tools())

    async def next_step(**answer: Any) -> Any:
        kitchen.answer = surface.CommandResult.model_validate(answer)
        return await say(house, "next step", "dev-ka")

    # In the character's words, with the facts in place.
    facts = {"recipe": "Lasagne", "step": 2, "steps": 8, "text": "Chop 2 onions."}
    reply = await next_step(status="done", outcome="core.recipe.step", facts=facts)
    assert reply.text == "Step 2 of 8: Chop 2 onions."
    reply = await next_step(
        status="refused", outcome="core.recipe.last_step", facts={"recipe": "Lasagne"}
    )
    assert reply.outcome_key == "core.recipe.last_step"
    assert "Lasagne" in reply.text
    # Where the character has none: its general refusal, with the client's line, else its reason.
    things = {"things": ["heat it", "grease the tin"]}
    reply = await next_step(status="refused", outcome="testhub.oven_cold", facts=things)
    declines = "Kitchen display declines, I'm afraid: "
    assert reply.text == declines + "First: heat it, grease the tin."
    broken = {"en": "The oven is broken."}
    reply = await next_step(status="refused", outcome="testhub.oven_broken", reason=broken)
    assert (reply.outcome_key, reply.text) == (
        "testhub.oven_broken",
        declines + "The oven is broken.",
    )
    # One it never declared is a plain refusal with its reason.
    reply = await next_step(status="refused", outcome="testhub.oven_lost", reason=broken)
    assert reply.outcome_key == "core.display.refused"
    assert "The oven is broken." in reply.text

    # A command not available now says why in the same way, and is not invoked.
    asked = len(kitchen.invoked)
    reason = {"recipe.step": {"en": "No recipe is open here."}}
    why = {"recipe.step": surface.Said(outcome="core.recipe.none_open")}
    await kitchen.display.set_availability(
        {}, why
    )  # its reason is needed only without words for it
    reply = await say(house, "next step", "dev-ka")
    assert reply.outcome_key == "core.recipe.none_open"
    assert reply.text != "No recipe is open here."
    why = {"recipe.step": surface.Said(outcome="testhub.oven_broken")}
    await kitchen.display.set_availability(reason, why)
    reply = await say(house, "next step", "dev-ka")
    assert reply.outcome_key == "testhub.oven_broken"
    assert reply.text == "Not just now, I'm afraid: No recipe is open here."
    await kitchen.display.set_availability(
        reason, {"recipe.step": surface.Said(outcome="testhub.oven_lost")}
    )
    reply = await say(house, "next step", "dev-ka")
    assert reply.outcome_key == "core.display.not_here"
    assert "No recipe is open here." in reply.text
    assert len(kitchen.invoked) == asked


async def test_a_client_without_a_namespace_has_no_keys_of_its_own(house: Api) -> None:
    await screen(house, "Hall display", instance="hall", area_id="hall", namespace=None)
    assert "testhub.book_opened" not in {e.key for e in house.core.outcome_catalogue()}


@pytest.mark.parametrize("namespace", ["core", "seneschal", "Hub", "my.hub", ""])
def test_a_namespace_is_one_word_that_is_not_seneschals(namespace: str) -> None:
    with pytest.raises(ValidationError):
        surface.Hello(protocols=surface.PROTOCOLS, instance="hall", namespace=namespace)


@pytest.mark.parametrize("character_id", sorted(shipped_cast()))
def test_each_character_words_what_any_display_does(character_id: str) -> None:
    responder = TemplateResponder(FakeHost(), ResponderTemplatesSettings())
    assert responder.load_packs(character_id, shipped_cast()[character_id].packs) == ()
    context = RequestContext(character_id=character_id, language="en", text="x")
    entries = {e.key: e for e in catalogue([DisplaySkill.manifest()])}
    for spec in COMMON:
        for optional in (True, False):
            facts = sample_facts(entries[spec.key], NOW, "UTC", optional=optional)
            # The client's own words are never needed: the character has some.
            own: dict[str, Fact] = {"display_speech": TextFact(value="plain words")}
            for _ in range(4):
                line = responder.respond(Outcome(key=spec.key, facts={**facts, **own}), context)
                assert line, spec.key
                assert "plain words" not in line, spec.key
                assert not line.split("] ")[-1][0].islower(), line
    # A step is read as the client gave it.
    step = sample_facts(entries["core.recipe.step"], NOW, "UTC")
    line = responder.respond(Outcome(key="core.recipe.step", facts=step), context)
    assert line == "Step 3 of 8: Simmer for 20 minutes, stirring now and then."


@pytest.mark.parametrize("character_id", sorted(shipped_cast()))
@pytest.mark.parametrize(
    "like", ["core.display.said", "core.display.refused", "core.display.not_here"]
)
def test_no_character_needs_a_line_for_one_product(character_id: str, like: str) -> None:
    responder = TemplateResponder(FakeHost(), ResponderTemplatesSettings())
    responder.load_packs(character_id, shipped_cast()[character_id].packs)
    context = RequestContext(character_id=character_id, language="en", text="x")
    words = TextFact(value="Not after ten at night.")
    facts: dict[str, Fact] = {
        "display": TextFact(value="Kitchen display"),
        "display_speech": words,
        "reason": words,
    }
    line = responder.respond(Outcome(key="somehub.late", like=like, facts=facts), context)
    assert line is not None
    assert words.value in line
    assert line == responder.respond(Outcome(key=like, facts=facts), context)


async def test_offers_are_accepted_on_the_targeted_client(house: Api, kitchen: Screen) -> None:
    hall = await screen(house, "Hall display", "hall", area_id="hall")
    await hall.display.set_offers((surface.Offer(id="o-hall", kind="timer"),))
    # With none here, "start the timer" is for a new one.
    reply = await say(house, "start the timer", "dev-ka")
    assert reply.outcome_key == "core.timer.how_long"
    nobody_else_understands(house)
    reply = await say(house, "accept the offer", "dev-ka")
    assert reply.outcome_key == "core.display.no_offer"
    await kitchen.display.set_offers(
        (surface.Offer(id="o-1", kind="timer"), surface.Offer(id="o-2", kind="timer"))
    )
    reply = await say(house, "start the timer", "dev-ka")
    assert reply.outcome_key == "core.display.done"
    assert kitchen.accepted == ["o-2"]
    assert hall.accepted == []


async def test_a_client_that_goes_answers_unavailable_until_forgotten(
    house: Api, kitchen: Screen, monkeypatch: pytest.MonkeyPatch
) -> None:
    displays = house.core.displays
    [pairing_id] = displays.connected
    await kitchen.display.close()
    await wait_for(lambda: pairing_id in displays.gone)
    health = house.core.modules.health()["core.skill.display"]
    assert health.state == "degraded"
    reply = await say(house, "go home", "dev-ka")
    assert reply.outcome_key == "core.display.unavailable"
    assert "Kitchen display" in reply.text
    displays.forget(pairing_id, displays.gone[pairing_id])  # as the grace period ends
    assert "core.display.kitchen.go_home" not in house.core.modules.tools()
    assert house.core.modules.health()["core.skill.display"].reason == "no display client connected"
    reply = await say(house, "go home", "dev-ka")
    assert reply.outcome_key == "core.ha.done"


async def test_a_reconnecting_client_keeps_its_commands(house: Api, kitchen: Screen) -> None:
    displays = house.core.displays
    [pairing_id] = displays.connected
    token = kitchen.token
    await kitchen.display.close()
    await wait_for(lambda: pairing_id in displays.gone)
    again = client(house, token)
    _OPEN.append(again)
    await again.connect()
    await wait_for(lambda: pairing_id in displays.connected)
    assert not displays.gone
    back = Screen(again)
    assert (await say(house, "go home", "dev-ka")).outcome_key == "core.display.done"
    assert len(back.invoked) == 1
    # Its sequence numbers start again.
    await again.set_lists({"recipe": RECIPES})
    assert displays.connected[pairing_id].lists["recipe"] == RECIPES
    await again.close()


async def test_a_client_over_the_rate_is_told(house: Api, kitchen: Screen) -> None:
    errors: list[int] = []
    for _ in range(surface.UPDATE_BURST + 5):
        try:
            await kitchen.display.set_context({})
        except Refused as err:
            errors.append(err.code)
    assert surface.OVER_LIMIT in errors
    too_many = tuple(
        surface.Command(id=f"c{i}", sentences={"en": (f"command {i}",)}) for i in range(40)
    )
    await asyncio.sleep(surface.UPDATE_BURST / surface.UPDATE_RATE)
    await kitchen.display.declare(too_many)
    with pytest.raises(Refused) as over:
        await kitchen.display.declare(tuple(surface.Command(id=f"d{i}") for i in range(30)))
    assert over.value.code == surface.OVER_LIMIT
    [display] = house.core.displays.connected.values()
    assert len(display.commands) == 43


async def test_disabled_commands_are_not_offered(house: Api, kitchen: Screen) -> None:
    await house.core.modules.configure(
        "core.skill.display", DisplaySettings(disabled_commands={"kitchen": ("go_home",)}), "test"
    )
    assert "core.display.kitchen.go_home" not in house.core.modules.tools()
    reply = await say(house, "go home", "dev-ka")
    assert reply.outcome_key == "core.ha.done"
    assert kitchen.invoked == []


def test_helpers() -> None:
    text, used = rewrite("kitchen", "open {recipe} in {where:place}", "fr")
    assert text == "open {display_kitchen_recipe:recipe} in {display_kitchen_where:place}"
    assert used == [("recipe", "recipe"), ("where", "place")]
    # In a language Seneschal has words for, with "on the kitchen display" on either side.
    text, used = rewrite("kitchen", "open {item}", "en-GB")
    assert text == "[<display_where>] open <display_item> [<display_where>]"
    assert used == [("item", "item")]
    assert rewrite("kitchen", "open {item}", "fr")[0] == "open {display_item:item}"
    assert render("Opening {title} at {time}.", {"title": "Soup"}) == "Opening Soup at {time}."
    assert render("For {all}.", {"all": ("a", "b")}) == "For a, b."
    assert in_locale({"en": "x", "de": "y"}, "de-AT") == "y"
    assert in_locale({"fr": "z"}, "de") == "z"
    assert in_locale({}, "en") is None


def test_messages_are_checked() -> None:
    bad: list[dict[str, Any]] = [
        {"id": "x", "arguments": {"a": "text"}},
        {"id": "x", "arguments": {"display": "string"}},
        {"id": "x", "sentences": {"EN!": ("hi",)}},
        {"id": "x", "sentences": {"en": ("",)}},
        {"id": "x", "outcomes": [{"key": "o", "facts": {"Bad": "text"}}]},
        {"id": "x", "outcomes": [{"key": "o", "lines": {"en": "x" * 501}}]},
    ]
    for fields in bad:
        with pytest.raises(ValueError, match="validation error"):
            surface.Command.model_validate(fields)
    with pytest.raises(ValueError, match="validation error"):
        surface.Availability.model_validate({"seq": 1, "unavailable": {"c": {"en": "x" * 301}}})
    with pytest.raises(ValueError, match="validation error"):
        surface.ListsUpdate.model_validate({"seq": 1, "lists": {"Bad": {}}})
    with pytest.raises(ValueError, match="validation error"):
        surface.ListValue.model_validate({"value": "v", "names": [" "]})
    with pytest.raises(ValueError, match="validation error"):
        surface.CommandResult.model_validate({"status": "done", "reason": {"en": "x" * 301}})
    many = {"all": ["x"] * (surface.MAX_FACT_ITEMS + 1)}
    with pytest.raises(ValueError, match="at most 100 items"):
        surface.CommandResult.model_validate({"status": "done", "facts": many})
    with pytest.raises(ValueError, match="at most 100 items"):
        surface.Said.model_validate({"outcome": "a.b", "facts": many})


async def test_the_panel_lists_commands_and_sets_voice(house: Api, kitchen: Screen) -> None:
    await kitchen.display.set_availability({"close": {"en": "Nothing is open."}})
    _, listed = await house.call("GET", "/api/admin/displays")
    [entry] = listed["displays"]
    commands = {c["id"]: c for c in entry["commands"]}
    assert commands["recipes.open"]["sentences"] == ["open {recipe}"]
    assert commands["recipes.open"]["description"] == "Open a recipe"
    assert commands["close"]["unavailable"] == "Nothing is open."
    assert all(c["voice"] for c in commands.values())
    assert entry["voice"] == {
        "disabled_commands": [],
        "speaking_offset_ms": 0,
        "tell_who": False,
        "captions": True,
        "reminders": True,
        "change_reminders": True,
    }

    pairing = entry["pairing"]["id"]
    voice = {
        "disabled_commands": ["go_home"],
        "speaking_offset_ms": 250,
        "tell_who": True,
        "captions": False,
        "reminders": True,
        "change_reminders": True,
    }
    status, _ = await house.call("PUT", f"/api/admin/displays/{pairing}/voice", voice)
    assert status == 204
    assert "core.display.kitchen.go_home" not in house.core.modules.tools()
    assert (await say(house, "go home", "dev-ka")).outcome_key == "core.ha.done"
    _, listed = await house.call("GET", "/api/admin/displays")
    [entry] = listed["displays"]
    assert entry["voice"] == voice
    assert not next(c for c in entry["commands"] if c["id"] == "go_home")["voice"]

    # Switching everything back on leaves no settings behind.
    back: dict[str, object] = {"disabled_commands": [], "speaking_offset_ms": 0}
    await house.call("PUT", f"/api/admin/displays/{pairing}/voice", back)
    assert "core.display.kitchen.go_home" in house.core.modules.tools()

    status, _ = await house.call("PUT", "/api/admin/displays/999/voice", back)
    assert status == 404
    await pair(house, "Hall display")
    _, listed = await house.call("GET", "/api/admin/displays")
    idle = next(d for d in listed["displays"] if d["pairing"]["name"] == "Hall display")
    assert idle["commands"] == []
    status, problem = await house.call(
        "PUT", f"/api/admin/displays/{idle['pairing']['id']}/voice", back
    )
    assert (status, problem["error"]["code"]) == (409, "not_connected")


async def test_a_display_is_told_who_asked_only_where_allowed(house: Api, kitchen: Screen) -> None:
    mine = surface.Command(id="my_videos", sentences={"en": ("open my videos",)}, person=True)
    await kitchen.display.declare((*COMMANDS, mine), replace=True)
    await wait_for(lambda: "core.display.kitchen.my_videos" in house.core.modules.tools())
    status, _ = await house.call("POST", "/api/admin/people", {"name": "Sam"})
    assert status == 201
    _, listed = await house.call("GET", "/api/admin/displays")
    [entry] = listed["displays"]
    assert {c["id"] for c in entry["commands"] if c["person"]} == {"my_videos"}
    voice = f"/api/admin/displays/{entry['pairing']['id']}/voice"

    [known] = (await house.call("GET", "/api/admin/people"))[1]["people"]
    sam = surface.Named(id=known["person"]["id"], name="Sam")

    async def told(text: str, conversation: str) -> surface.Named | None:
        reply = await say(house, text, "dev-ka", conversation=conversation)
        assert reply.outcome_key == "core.display.done"
        return kitchen.invoked[-1].person

    # Not until the administrator allows it, and never for a command that did not ask.
    assert await told("it's Sam, open my videos", "c-1") is None
    with pytest.raises(Refused) as refused:
        await kitchen.display.people()
    assert refused.value.code == surface.NOT_ALLOWED
    # The display's settings page may be a program of its own, which cannot connect beside it.
    page = surface.Pairing.read(kitchen.token)
    with pytest.raises(Refused) as refused:
        await people_known(page)
    assert refused.value.code == 403
    status, _ = await house.call("PUT", voice, {"tell_who": True})
    assert status == 204
    # It counts for this display, not for another that has only been paired.
    _, other = await pair(house, "Study display")
    with pytest.raises(Refused) as refused:
        await people_known(surface.Pairing.read(other))
    assert refused.value.code == 403
    assert await told("it's Sam, open my videos", "c-2") == sam
    assert await kitchen.display.people() == (sam,)
    assert await people_known(page) == (sam,)
    assert await told("it's Sam, go home", "c-3") is None
    # Nobody known: the command still runs, and nobody is asked who they are.
    assert await told("open my videos", "c-4") is None
    # The page need not wait for the display to be connected.
    await kitchen.display.close()
    await wait_for(lambda: not house.core.displays.connected)
    assert await people_known(page) == (sam,)
    house.core.displays.gone.clear()
    assert await people_known(page) == (sam,)
    # Revoking the pairing takes the permission with it: another display of that name has none.
    status, _ = await house.call("DELETE", voice.removesuffix("/voice"))
    assert status == 204
    commands, _ = await house.core.display_voice()
    assert commands.tell_who == ()
    with pytest.raises(Refused) as refused:
        await people_known(page)
    assert refused.value.code == 401


async def test_offline_displays_are_remembered_until_forgotten(house: Api, kitchen: Screen) -> None:
    core = house.core
    pairing = next(iter(core.displays.connected))
    await kitchen.display.close()
    await wait_for(lambda: pairing in core.displays.gone)
    core.displays.forget(pairing, core.displays.gone[pairing])

    # Offline and past its grace period, the panel still shows it and sets its voice.
    _, listed = await house.call("GET", "/api/admin/displays")
    [entry] = listed["displays"]
    assert (entry["connected"], entry["instance"]) == (False, "kitchen")
    assert entry["last_seen_ms"] is not None
    assert {c["id"] for c in entry["commands"]} == {"go_home", "recipes.open", "close"}
    assert listed["memory"] == {"forget_after_days": 30}
    voice = {"disabled_commands": ["go_home"], "speaking_offset_ms": 300, "captions": False}
    status, _ = await house.call("PUT", f"/api/admin/displays/{pairing}/voice", voice)
    assert status == 204
    commands, presence = await core.display_voice()
    assert commands.disabled_commands == {"kitchen": ("go_home",)}
    assert presence.speaking_offset_ms == {"kitchen": 300}
    assert presence.captions_off == ("kitchen",)

    # Never forgotten when the administrator says never; after the days given otherwise,
    # with its voice settings.
    await core.db.transaction(
        lambda conn: conn.execute("UPDATE display_seen SET seen_ms = 0").rowcount
    )
    status, _ = await house.call("PUT", "/api/admin/displays/memory", {"forget_after_days": None})
    assert status == 204
    await core.forget_old_displays()
    assert pairing in await core.display_pairings.remembered()
    status, _ = await house.call("PUT", "/api/admin/displays/memory", {"forget_after_days": 0})
    assert status == 422
    status, _ = await house.call("PUT", "/api/admin/displays/memory", {"forget_after_days": 7})
    assert status == 204
    assert pairing not in await core.display_pairings.remembered()
    commands, presence = await core.display_voice()
    assert (commands.disabled_commands, presence.speaking_offset_ms) == ({}, {})
    assert presence.captions_off == ()
    _, audit = await house.call("GET", "/api/admin/audit")
    assert "display.forget" in str(audit)
    _, listed = await house.call("GET", "/api/admin/displays")
    assert listed["displays"][0]["last_seen_ms"] is None
    assert listed["displays"][0]["commands"] == []


async def test_the_administrator_forgets_a_display(house: Api, kitchen: Screen) -> None:
    core = house.core
    pairing = next(iter(core.displays.connected))
    status, problem = await house.call("DELETE", f"/api/admin/displays/{pairing}/remembered")
    assert (status, problem["error"]["code"]) == (409, "connected")
    hello = core.displays.connected[pairing].hello
    await kitchen.display.close()
    await wait_for(lambda: pairing not in core.displays.connected)
    # A client that reconnects and has not declared yet keeps the commands remembered.
    await core.display_pairings.remember(pairing, hello, None)
    remembered = (await core.display_pairings.remembered())[pairing]
    assert len(remembered.commands) == len(COMMANDS)
    status, _ = await house.call("DELETE", f"/api/admin/displays/{pairing}/remembered")
    assert status == 204
    status, _ = await house.call("DELETE", f"/api/admin/displays/{pairing}/remembered")
    assert status == 404
    # Revoking a pairing forgets its client too.
    await core.display_pairings.remember(pairing, hello, ())
    status, _ = await house.call("DELETE", f"/api/admin/displays/{pairing}")
    assert status in {200, 204}
    assert await core.display_pairings.remembered() == {}
