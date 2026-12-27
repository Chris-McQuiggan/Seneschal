"""`skill.display`: display clients' declared commands as tools, targeted and refused by the
client's own rules (design 12, ADR-009), driven through the reference client."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
import seneschal_surface as surface
from seneschal_surface.client import Refused, SurfaceClient

from seneschal.modules.skill_display import DisplaySettings, in_locale, render, rewrite
from tests.test_admin_api import Api
from tests.test_surface import client, pair, wait_for
from tests.test_timers import house, say

__all__ = ["house"]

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
                key="recipe.opened", facts={"title": "text"}, lines={"en": "Opening {title}."}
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
    api: Api, name: str, instance: str, area_id: str | None = None, device: str | None = None
) -> Screen:
    _, token = await pair(api, name, area_id=area_id, satellite_device_id=device)
    display = client(api, token, name=name, instance=instance)
    _OPEN.append(display)
    await display.connect()
    found = Screen(display, token)
    await display.declare(COMMANDS, replace=True)
    await wait_for(lambda: f"display.{instance}.go_home" in api.core.modules.tools())
    return found


@pytest.fixture
async def kitchen(house: Api) -> Screen:
    return await screen(house, "Kitchen display", "kitchen", device="dev-ka")


async def test_declared_commands_are_tools_with_their_sentences(
    house: Api, kitchen: Screen
) -> None:
    tools = house.core.modules.tools()
    assert tools["display.kitchen.recipes.open"][0] == "skill.display"
    assert tools["display.kitchen.close"][1].arguments == {
        "widget": "string?",
        "display": "string?",
    }
    reply = await say(house, "go home", "dev-ka")
    assert reply.outcome_key == "display.done"
    assert kitchen.invoked == [surface.Invoke(command="go_home")]


async def test_lists_and_positions_on_screen(house: Api, kitchen: Screen) -> None:
    await kitchen.display.set_lists({"recipe": RECIPES})
    kitchen.answer = surface.CommandResult(
        status="done", outcome="recipe.opened", facts={"title": "Waffles"}
    )
    reply = await say(house, "open the second one", "dev-ka")
    assert kitchen.invoked[-1].arguments == {"recipe": "r-waffles"}
    assert reply.outcome_key == "recipe.opened"
    assert reply.text == "Opening Waffles."
    await say(house, "open the pancake recipe", "dev-ka")
    assert kitchen.invoked[-1].arguments == {"recipe": "r-pancakes"}

    # A stale update is dropped; a newer one replaces the list.
    stale = surface.ListsUpdate(seq=0, lists={"recipe": surface.ClientList()})
    await kitchen.display.call("lists.update", stale)
    await say(house, "open waffles", "dev-ka")
    assert kitchen.invoked[-1].arguments == {"recipe": "r-waffles"}
    await kitchen.display.set_lists({"recipe": surface.ClientList()})
    reply = await say(house, "open waffles", "dev-ka")
    assert reply.outcome_key != "recipe.opened"
    assert len(kitchen.invoked) == 3


async def test_using_the_screen_recompiles_no_sentences(
    house: Api, kitchen: Screen, monkeypatch: pytest.MonkeyPatch
) -> None:
    recognizer: Any = house.core.modules.instance("intent.templates")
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
    assert reply.outcome_key == "display.not_here"
    assert "Nothing is open." in reply.text
    assert kitchen.invoked == []

    await kitchen.display.set_availability({})
    await kitchen.display.set_context({"widget": "w-7"})
    kitchen.answer = surface.CommandResult(status="shown")
    reply = await say(house, "close it", "dev-ka")
    assert kitchen.invoked == [surface.Invoke(command="close", arguments={"widget": "w-7"})]
    assert reply.outcome_key == "display.shown"
    assert reply.text  # shown, but the satellite does not fall silent

    kitchen.answer = surface.CommandResult(status="refused", reason={"en": "Not on this screen."})
    reply = await say(house, "go home", "dev-ka")
    assert reply.outcome_key == "display.refused"
    assert "Not on this screen." in reply.text


async def test_outcomes_are_pack_keys(house: Api, kitchen: Screen) -> None:
    """A client names any key the characters' packs word, or one of its own for an
    administrator to word; Seneschal keeps no list of them."""
    extra = (
        surface.Command(
            id="media.pause",
            sentences={"en": ("pause",)},
            outcomes=(
                surface.CommandOutcome(key="media.paused", lines={"en": "Paused on {display}."}),
            ),
        ),
        surface.Command(
            id="timers.start",
            sentences={"en": ("start the pasta",)},
            outcomes=(
                surface.CommandOutcome(
                    key="timer.started", facts={"duration": "duration", "name": "text"}
                ),
            ),
        ),
    )
    await kitchen.display.declare(COMMANDS + extra, replace=True)
    await wait_for(lambda: "display.kitchen.media.pause" in house.core.modules.tools())
    # The pack editor offers the client's own key, so that an administrator can word it.
    entries = {e.key: e for e in house.core.outcome_catalogue()}
    assert entries["media.paused"].source == "skill.display"
    assert {"display", "room", "display_speech"} <= entries["media.paused"].facts.keys()
    assert entries["recipe.opened"].facts["title"].type == "text"
    assert entries["timer.started"].source == "skill.timers"

    # No line in the pack: the client's own words, not the pack's catch-all.
    kitchen.answer = surface.CommandResult(status="done", outcome="media.paused")
    reply = await say(house, "pause", "dev-ka")
    assert (reply.outcome_key, reply.text) == ("media.paused", "Paused on Kitchen display.")
    # Worded in the character's pack: the character's line.
    pack = house.core.packs("isabeau")["en"]
    edited = pack.replace(
        '"_default": [', '"media.paused": [{"say": "Paused, as you wish."}],\n\t"_default": [', 1
    )
    status, out = await house.call(
        "PUT", "/api/admin/characters/isabeau/packs/en", {"text": edited}
    )
    assert status == 200, out
    reply = await say(house, "pause", "dev-ka")
    assert reply.text == "Paused, as you wish."

    # A key the characters already word: their timer lines, in the display's room.
    kitchen.answer = surface.CommandResult(
        status="done", outcome="timer.started", facts={"duration": 300, "name": "pasta"}
    )
    reply = await say(house, "start the pasta", "dev-ka")
    assert reply.outcome_key == "timer.started"
    assert reply.text == "The pasta timer is set: five minutes, in Kitchen."
    # An accepted offer may name any of the client's outcomes.
    await kitchen.display.set_offers((surface.Offer(id="o-1", kind="timer"),))
    kitchen.offer_answer = kitchen.answer
    reply = await say(house, "start the timer", "dev-ka")
    assert reply.outcome_key == "timer.started"
    # A fact of another type is left out.
    kitchen.answer = surface.CommandResult(
        status="done", outcome="timer.started", facts={"duration": "soon"}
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
    # No client in the room; several with no room known.
    reply = await say(house, "go home", "dev-attic")
    assert reply.outcome_key == "display.no_client"
    reply = await say(house, "go home", conversation="c-typed")
    assert reply.outcome_key == "display.ambiguous"
    assert "Hall display" in reply.text
    assert "Kitchen display" in reply.text
    assert reply.continue_conversation
    # The answer names one, and the command goes there.
    reply = await say(house, "the kitchen one", conversation="c-typed")
    assert reply.outcome_key == "display.done"
    assert len(kitchen.invoked) == 3
    reply = await say(house, "go home", conversation="c-typed")
    reply = await say(house, "on the Hall display", conversation="c-typed")
    assert len(hall.invoked) == 3
    # Anything else is a new request.
    await say(house, "go home", conversation="c-typed")
    reply = await say(house, "what's the weather", conversation="c-typed")
    assert reply.outcome_key == "ha.done"
    # A command a named client lacks.
    await hall.display.declare((), ["go_home"])
    await wait_for(lambda: "display.hall.go_home" not in house.core.modules.tools())
    reply = await say(house, "go home on the hall display", "dev-ka")
    assert reply.outcome_key == "display.no_client"
    assert (len(kitchen.invoked), len(hall.invoked)) == (3, 3)
    reply = await say(house, "go home")
    assert reply.outcome_key == "display.done"
    assert len(kitchen.invoked) == 4


async def test_offers_are_accepted_on_the_targeted_client(house: Api, kitchen: Screen) -> None:
    hall = await screen(house, "Hall display", "hall", area_id="hall")
    await hall.display.set_offers((surface.Offer(id="o-hall", kind="timer"),))
    reply = await say(house, "start the timer", "dev-ka")
    assert reply.outcome_key == "display.no_offer"
    await kitchen.display.set_offers(
        (surface.Offer(id="o-1", kind="timer"), surface.Offer(id="o-2", kind="timer"))
    )
    reply = await say(house, "start the timer", "dev-ka")
    assert reply.outcome_key == "display.done"
    assert kitchen.accepted == ["o-2"]
    assert hall.accepted == []


async def test_a_client_that_goes_answers_unavailable_until_forgotten(
    house: Api, kitchen: Screen, monkeypatch: pytest.MonkeyPatch
) -> None:
    displays = house.core.displays
    [pairing_id] = displays.connected
    await kitchen.display.close()
    await wait_for(lambda: pairing_id in displays.gone)
    health = house.core.modules.health()["skill.display"]
    assert health.state == "degraded"
    reply = await say(house, "go home", "dev-ka")
    assert reply.outcome_key == "display.unavailable"
    assert "Kitchen display" in reply.text
    displays.forget(pairing_id, displays.gone[pairing_id])  # as the grace period ends
    assert "display.kitchen.go_home" not in house.core.modules.tools()
    assert house.core.modules.health()["skill.display"].reason == "no display client connected"
    reply = await say(house, "go home", "dev-ka")
    assert reply.outcome_key == "ha.done"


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
    assert (await say(house, "go home", "dev-ka")).outcome_key == "display.done"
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
        "skill.display", DisplaySettings(disabled_commands={"kitchen": ("go_home",)}), "test"
    )
    assert "display.kitchen.go_home" not in house.core.modules.tools()
    reply = await say(house, "go home", "dev-ka")
    assert reply.outcome_key == "ha.done"
    assert kitchen.invoked == []


def test_helpers() -> None:
    text, used = rewrite("kitchen", "open {recipe} in {where:place}")
    assert text == "open {display_kitchen_recipe:recipe} in {display_kitchen_where:place}"
    assert used == {"recipe", "where"}
    assert render("Opening {title} at {time}.", {"title": "Soup"}) == "Opening Soup at {time}."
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


async def test_the_panel_lists_commands_and_sets_voice(house: Api, kitchen: Screen) -> None:
    await kitchen.display.set_availability({"close": {"en": "Nothing is open."}})
    _, listed = await house.call("GET", "/api/admin/displays")
    [entry] = listed["displays"]
    commands = {c["id"]: c for c in entry["commands"]}
    assert commands["recipes.open"]["sentences"] == ["open {recipe}"]
    assert commands["recipes.open"]["description"] == "Open a recipe"
    assert commands["close"]["unavailable"] == "Nothing is open."
    assert all(c["voice"] for c in commands.values())
    assert entry["voice"] == {"disabled_commands": [], "speaking_offset_ms": 0}

    pairing = entry["pairing"]["id"]
    voice = {"disabled_commands": ["go_home"], "speaking_offset_ms": 250}
    status, _ = await house.call("PUT", f"/api/admin/displays/{pairing}/voice", voice)
    assert status == 204
    assert "display.kitchen.go_home" not in house.core.modules.tools()
    assert (await say(house, "go home", "dev-ka")).outcome_key == "ha.done"
    _, listed = await house.call("GET", "/api/admin/displays")
    [entry] = listed["displays"]
    assert entry["voice"] == voice
    assert not next(c for c in entry["commands"] if c["id"] == "go_home")["voice"]

    # Switching everything back on leaves no settings behind.
    back: dict[str, object] = {"disabled_commands": [], "speaking_offset_ms": 0}
    await house.call("PUT", f"/api/admin/displays/{pairing}/voice", back)
    assert "display.kitchen.go_home" in house.core.modules.tools()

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
    voice = {"disabled_commands": ["go_home"], "speaking_offset_ms": 300}
    status, _ = await house.call("PUT", f"/api/admin/displays/{pairing}/voice", voice)
    assert status == 204
    commands, presence = await core.display_voice()
    assert commands.disabled_commands == {"kitchen": ("go_home",)}
    assert presence.speaking_offset_ms == {"kitchen": 300}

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
