"""Listening for more after a reply (design 6.5, ADR-033): where a satellite does, when it does
not, and what is made of what it hears."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any, cast

import pytest
import seneschal_surface as surface
from seneschal_surface.client import SurfaceClient

from seneschal.api import DisplayClient
from seneschal.core.conversation import OVERHEARD, Reply
from seneschal.core.ending import called, only_called, woken_by
from seneschal.core.listening import (
    AT_ONCE_S,
    KEPT_S,
    UNTOLD_S,
    WAIT_S,
    Listening,
    ListeningSettings,
)
from tests.test_admin_api import Api
from tests.test_display import Screen, screen
from tests.test_surface import client, pair, wait_for
from tests.test_timers import house, say

__all__ = ["house"]

KITCHEN = "assist_satellite.kitchen_a"
RADIO = "media_player.radio"
#: What a satellite does once it has a reply to say, if it was told to listen again.
SAYS_AND_LISTENS = ("processing", "responding", "idle", "listening")


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


# What a satellite does tells how a request came.


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def listening(clock: Clock) -> Listening:
    return Listening(clock=clock)


def does(listening: Listening, *states: str, device: str = "dev-ka") -> None:
    for state in states:
        listening.satellite(device, state)


def test_a_request_while_it_listens_for_more(clock: Clock, listening: Listening) -> None:
    listening.tell("c1", "isabeau", "dev-ka", "more")
    does(listening, "processing", "responding")
    clock.now += 60  # a long reply
    does(listening, "idle", "listening", "processing")
    assert listening.take("c1", "isabeau") == "more"
    assert listening.take("c1", "isabeau") is None


def test_a_request_after_the_wake_word(clock: Clock, listening: Listening) -> None:
    # Nobody spoke while it listened, and somebody woke it later.
    listening.tell("c1", "isabeau", "dev-ka", "asked")
    does(listening, *SAYS_AND_LISTENS, "idle", "listening", "processing")
    assert listening.take("c1", "isabeau") is None
    # It does not listen again by itself, whatever it was told.
    listening.tell("c1", "isabeau", "dev-ka", "more")
    does(listening, "responding", "idle")
    clock.now += AT_ONCE_S + 0.1
    does(listening, "listening", "processing")
    assert listening.take("c1", "isabeau") is None
    # Home Assistant answered what was said by itself.
    listening.tell("c1", "isabeau", "dev-ka", "more")
    does(listening, *SAYS_AND_LISTENS, "processing", "responding", "idle", "listening")
    assert listening.take("c1", "isabeau") is None


def test_other_satellites_characters_and_conversations(listening: Listening) -> None:
    listening.tell("c1", "isabeau", "dev-ka", "more")
    does(listening, *SAYS_AND_LISTENS, device="dev-hall")
    assert listening.take("c1", "isabeau") is None  # this one has not said it yet
    listening.tell("c1", "isabeau", "dev-ka", "more")
    does(listening, *SAYS_AND_LISTENS)
    assert listening.take("c1", "peregrine") is None
    listening.tell("c1", "isabeau", "dev-ka", "more")
    does(listening, *SAYS_AND_LISTENS)
    assert listening.take("c2", "isabeau") is None
    assert listening.take(None, "isabeau") is None


def test_without_a_satellites_states_only_an_answer_counts(
    clock: Clock, listening: Listening
) -> None:
    for why, waited, expected in [
        ("asked", UNTOLD_S - 1, "asked"),
        ("asked", UNTOLD_S + 1, None),
        ("again", 1, "again"),
        ("more", 1, None),
    ]:
        listening.tell("c1", "isabeau", None, why)  # type: ignore[arg-type]
        clock.now += waited
        assert listening.take("c1", "isabeau") == expected
    # What came of nothing is forgotten.
    listening.tell("c1", "isabeau", "dev-ka", "more")
    does(listening, *SAYS_AND_LISTENS)
    clock.now += KEPT_S
    assert listening.take("c1", "isabeau") is None


# Which satellites do.


class Panel:
    """A display client, as far as this is concerned."""

    def __init__(self, satellite: str | None, *capabilities: str, connected: bool = True) -> None:
        self.satellite_device_id = satellite
        self.capabilities = capabilities
        self.connected = connected


@pytest.mark.parametrize(
    ("panels", "mode", "plays", "expected"),
    [
        ([], None, False, False),
        ([Panel("dev-ka", "ends_listening")], None, False, True),
        ([Panel("dev-ka", "ends_listening")], None, True, False),
        ([Panel("dev-ka", "ends_listening")], "off", False, False),
        ([Panel("dev-ka", "ends_listening", connected=False)], None, False, False),
        ([Panel("dev-ka", "captions")], None, False, False),
        ([Panel("dev-kb", "ends_listening"), Panel(None, "ends_listening")], None, False, False),
        ([], "on", True, True),
    ],
)
def test_which_satellites_listen_for_more(
    panels: list[Panel], mode: Any, plays: bool, expected: bool
) -> None:
    found: list[DisplayClient] = panels  # type: ignore[assignment]
    listening = Listening(
        satellites=lambda: {"dev-ka"}, displays=lambda: found, playing=lambda _d: plays
    )
    if mode is not None:
        chosen: dict[str, Any] = {"dev-ka": mode, "dev-phone": "on", "dev-kb": "on"}
        listening.settings = ListeningSettings(satellites=chosen)
    assert listening.keeps("dev-ka") is expected
    # Only a satellite does: a phone does not, and what was one may be gone.
    assert not listening.keeps("dev-phone")
    assert not listening.keeps("dev-kb")
    assert not listening.keeps(None)


# Names.


@pytest.mark.parametrize(
    ("wake_word", "name"),
    [("Okay Nabu", "Nabu"), ("Hey Jarvis (OWW)", "Jarvis"), ("Alexa", "Alexa"), ("Hey", "Hey")],
)
def test_the_name_in_a_wake_word(wake_word: str, name: str) -> None:
    assert woken_by(wake_word) == name


def test_being_called() -> None:
    assert called("Okay, Nabu, what time is it?", "Nabu") == "what time is it?"
    for said in ("Isabeau?", "hey Isabeau", "Isabeau"):
        assert only_called(said, "Isabeau")
    for said in ("Isabeau, stop", "Isabeaux", "", "the Isabeau"):
        assert not only_called(said, "Isabeau")
    assert not only_called("anything", "")


# The whole of it: a satellite, its display and a person.


class Talk:
    """A person at the satellite `dev-ka`, and what comes of it."""

    def __init__(self, api: Api) -> None:
        self.api = api
        self.asked: list[str] = []

    async def does(self, *states: str, entity: str = KITCHEN) -> None:
        core = self.api.core
        known = core.satellite_states if entity == KITCHEN else core.beside.states
        for state in states:
            change: dict[str, object] = {"c": {entity: {"+": {"s": state, "lc": 1.0}}}}
            await self.api.ha.push_to("subscribe_entities", change)
            await wait_for(lambda state=state: known.states.get(entity) == state)

    async def says(self, text: str, *, woke: bool = True, character: str = "isabeau") -> Reply:
        """What someone says after the wake word; or, with `woke` false, once the satellite has
        said the last reply and listens by itself."""
        await self.does(*(("idle", "listening") if woke else SAYS_AND_LISTENS))
        return await self.api.core.conversation.handle(
            self.api.core.known[character],
            text,
            language="en",
            conversation_id="c1",
            device_id="dev-ka",
            satellite_id=KITCHEN,
        )


_OPEN: list[SurfaceClient] = []


@pytest.fixture(autouse=True)
async def _close_clients() -> AsyncIterator[None]:
    yield
    while _OPEN:
        await _OPEN.pop().close()


@pytest.fixture
async def talk(house: Api) -> Talk:
    talk = Talk(house)
    listed = house.ha.handlers["config/entity_registry/list_for_display"]
    more = [
        {"ei": "select.kitchen_a_wake", "di": "dev-ka", "tk": "wake_word"},
        {"ei": "select.kitchen_a_wake_2", "di": "dev-ka", "tk": "wake_word_n"},
        {"ei": RADIO, "ai": "kitchen"},
        {"ei": "media_player.kitchen_a", "di": "dev-ka"},
        {"ei": "media_player.hall", "ai": "hall"},
        {"ei": "light.kitchen", "ai": "kitchen"},
    ]
    rows: dict[str, object] = {"entities": [*cast("Any", listed({}))["entities"], *more]}
    house.ha.handlers["config/entity_registry/list_for_display"] = lambda _m: rows
    house.ha.handlers["subscribe_entities"] = lambda _m: None

    def answer(msg: dict[str, Any]) -> dict[str, Any]:
        talk.asked.append(msg["text"])
        done = {"response_type": "action_done", "speech": {"plain": {"speech": "Done"}}}
        lost = {"response_type": "error", "speech": {}, "data": {"code": "no_intent_match"}}
        known = {"turn on the lights", "dim the lights"}
        return {"response": done if msg["text"].casefold() in known else lost}

    house.ha.handlers["conversation/process"] = answer
    await house.core.satellite_states.follow()
    await house.ha.push_to("subscribe_entities", {"a": {KITCHEN: {"s": "idle"}}})
    assert await house.core.rooms.refresh()
    return talk


async def beside(talk: Talk, *capabilities: str, device: str | None = "dev-ka") -> SurfaceClient:
    """The display that is the satellite's own."""
    where = {"satellite_device_id": device} if device else {"area_id": "kitchen"}
    name = f"panel-{len(_OPEN)}"
    _, token = await pair(talk.api, name, **where)
    display = client(
        talk.api, token, instance=name, capabilities=list(capabilities), namespace=None
    )
    _OPEN.append(display)
    await display.connect()
    await wait_for(lambda: len(talk.api.core.displays.connected) == len(_OPEN))
    return display


def waits(display: SurfaceClient) -> list[object]:
    return [n.params for n in display.notifications if n.method == "assistant.wait"]


def shown(display: SurfaceClient) -> list[str]:
    """What a display was given to show of what was said, in both directions."""
    texts = ("assistant.heard", "assistant.reply")
    return [str((n.params or {})["text"]) for n in display.notifications if n.method in texts]


async def set_more(talk: Talk, more: str) -> dict[str, Any]:
    path = "/api/admin/satellites/dev-ka/more"
    status, satellite = await talk.api.call("PUT", path, {"more": more})
    assert status == 200, satellite
    return satellite


async def test_by_itself_only_where_a_display_can_end_it(talk: Talk) -> None:
    assert not (await talk.says("what's two and two")).continue_conversation
    await beside(talk, "display", "captions")
    assert not (await talk.says("what's two and two")).continue_conversation

    panel = await beside(talk, "ends_listening", "captions")
    wall = await beside(talk, "ends_listening", "captions", device=None)
    reply = await talk.says("what's two and two")
    assert (reply.outcome_key, reply.continue_conversation) == ("core.maths.result", True)
    # The satellite's own display is told how long to wait, and no other.
    await wait_for(lambda: waits(panel) == [{"seconds": WAIT_S}])
    said = [n.params for n in panel.notifications if n.method == "assistant.reply"]
    assert said[-1] == {"turn": said[-1]["turn"], "text": reply.text, "listening": True}  # type: ignore[index]
    assert waits(wall) == []
    # A question may take as long as the satellite allows.
    assert (await talk.says("that's not what I meant")).continue_conversation
    await asyncio.sleep(0.05)
    assert len(waits(panel)) == 1

    # It has gone: nobody could end the wait.
    await panel.close()
    await wait_for(lambda: len(talk.api.core.displays.connected) == 2)
    assert not (await talk.says("what's two and two")).continue_conversation


async def test_not_while_something_plays_in_the_room(talk: Talk) -> None:
    await beside(talk, "ends_listening")
    players = {e: {"s": "idle"} for e in (RADIO, "media_player.kitchen_a", "media_player.hall")}
    followed = talk.api.core.beside.states.states
    asked = [cast("list[str]", m.get("entity_ids", [])) for m in talk.api.ha.received]
    assert any(RADIO in entities for entities in asked)
    assert not any("media_player.hall" in entities for entities in asked)
    await talk.api.ha.push_to("subscribe_entities", {"a": players})
    await wait_for(lambda: followed.get(RADIO) == "idle")
    for player, state, expected in [
        (RADIO, "playing", False),
        (RADIO, "paused", True),
        ("media_player.kitchen_a", "playing", False),
        ("media_player.kitchen_a", "off", True),
        (RADIO, "on", False),
    ]:
        await talk.does(state, entity=player)
        reply = await talk.says("what's two and two")
        assert reply.continue_conversation is expected, (player, state)
    # Unless the administrator says so.
    await set_more(talk, "on")
    assert (await talk.says("what's two and two")).continue_conversation


async def test_the_administrator_chooses_for_each_satellite(talk: Talk) -> None:
    async def shown() -> tuple[str, bool]:
        _, data = await talk.api.call("GET", "/api/admin/satellites")
        [kitchen] = [s for s in data["satellites"] if s["device_id"] == "dev-ka"]
        return kitchen["more"], kitchen["more_ends"]

    talk.api.ha.handlers["get_states"] = lambda _m: []
    assert await shown() == ("auto", False)
    await beside(talk, "ends_listening")
    assert await shown() == ("auto", True)
    assert (await set_more(talk, "off"))["more"] == "off"
    assert not (await talk.says("what's two and two")).continue_conversation
    # A question still waits for its answer.
    assert (await talk.says("that's not what I meant")).continue_conversation
    await set_more(talk, "on")
    assert await shown() == ("on", True)
    # It is kept, exported with the other settings, and its removal leaves nothing.
    stored = await talk.api.core.settings.get("listening", ListeningSettings)
    assert stored.satellites == {"dev-ka": "on"}
    sections = await talk.api.core.current_settings(talk.api.core.settings_sections())
    assert sections["listening"] == stored
    await set_more(talk, "auto")
    assert talk.api.core.listening.settings == ListeningSettings()

    for path, more, status in [
        ("dev-light/more", "on", 404),
        ("dev-ka/more", "sometimes", 422),
    ]:
        found, _ = await talk.api.call("PUT", f"/api/admin/satellites/{path}", {"more": more})
        assert found == status


@pytest.mark.parametrize(
    "said", ["never mind", "thank you", "goodbye", "good night, Isabeau", "well done"]
)
async def test_not_after_the_end_of_a_conversation(talk: Talk, said: str) -> None:
    await set_more(talk, "on")
    reply = await talk.says(said)
    assert reply.text
    assert not reply.continue_conversation


async def test_not_after_playing_silence_or_a_failure(talk: Talk) -> None:
    await set_more(talk, "on")
    panel: Screen = await screen(talk.api, "Kitchen display", "kitchen", device="dev-ka")
    can = ("core.media.pause", "core.volume.up", "core.item.open", "core.sound.silence")
    await panel.display.declare([surface.Command(id=a) for a in can])
    await wait_for(lambda: set(can) <= talk.api.core.modules.tools().keys())
    item = surface.ListValue(value="v1", names=("Bike repair",))
    await panel.display.set_lists({"item": surface.ClientList(values=(item,))})

    async def answers(said: str, **result: Any) -> tuple[str, bool]:
        panel.answer = surface.CommandResult(**result)
        reply = await talk.says(said)
        return reply.outcome_key, reply.continue_conversation

    assert await answers("pause", status="done") == ("core.ha.done.paused", False)
    assert await answers("turn it up", status="done") == ("core.ha.done.volume_up", False)
    playing = {"outcome": "core.video.playing", "facts": {"title": "Bike repair"}}
    assert await answers("play the first one", status="done", **playing) == (
        "core.video.playing",
        False,
    )
    # What opens instead, or would not play, may bring another request.
    assert await answers("open the first one", status="done") == ("core.display.done", True)
    assert await answers("play the first one", status="refused") == ("core.display.refused", True)
    silent = {"outcome": "core.sound.silenced"}
    assert await answers("stop", status="done", **silent) == ("core.sound.silenced", False)
    # Home Assistant does not answer: the next request would fail too.
    del talk.api.ha.handlers["conversation/process"]
    reply = await talk.says("turn on the lights")
    assert (reply.outcome_key, reply.continue_conversation) == (
        "core.ha.error.unknown_command",
        False,
    )


async def test_what_nobody_understands_was_not_for_the_character(talk: Talk) -> None:
    panel = await beside(talk, "ends_listening", "captions")
    assert (await talk.says("what's two and two")).continue_conversation
    asked = len(talk.asked)
    reply = await talk.says("the cat looks hungry", woke=False)
    assert reply == Reply(text="", outcome_key=OVERHEARD)
    assert talk.asked[asked:] == ["the cat looks hungry"]
    # The display takes it away again, and it cannot be reported.
    await wait_for(lambda: shown(panel)[-2:] == ["the cat looks hungry", ""])
    reply = await talk.says("that's not what I meant")
    assert "two and two" in reply.text
    assert "cat" not in reply.text


@pytest.mark.parametrize(
    ("said", "outcome"),
    [
        # People ask each other such things.
        ("did you feed the cat", OVERHEARD),
        ("what are you doing tomorrow", OVERHEARD),
        # These are for whoever sees to the home.
        ("turn off the lights at ten", "core.ha.no_match.later"),
        ("turn off the lights when we leave", "core.ha.no_match.rule"),
        ("remind me to feed the cat", "core.ha.no_match.reminder"),
    ],
)
async def test_what_home_assistant_is_never_asked_may_have_been(
    talk: Talk, said: str, outcome: str
) -> None:
    await set_more(talk, "on")
    assert (await talk.says("what's two and two")).continue_conversation
    asked = len(talk.asked)
    reply = await talk.says(said, woke=False)
    assert (reply.outcome_key, bool(reply.text)) == (outcome, outcome != OVERHEARD)
    assert talk.asked[asked:] == []


async def test_what_nothing_takes_was_not_for_the_character_either(talk: Talk) -> None:
    """People say "carry on" to each other as well, with nothing playing."""
    await set_more(talk, "on")
    for said in ("carry on", "next"):
        assert (await talk.says("what's two and two")).continue_conversation
        assert (await talk.says(said, woke=False)).outcome_key == OVERHEARD
        # After the wake word, or by name, it is told so.
        assert (await talk.says(said)).outcome_key == "core.media.nothing_playing"
        reply = await talk.says(f"Isabeau, {said}", woke=False)
        assert reply.outcome_key == "core.media.nothing_playing"


async def test_what_is_understood_goes_on_the_conversation(talk: Talk) -> None:
    await set_more(talk, "on")
    assert (await talk.says("what's two and two")).continue_conversation
    reply = await talk.says("turn on the lights", woke=False)
    assert (reply.outcome_key, reply.continue_conversation) == ("core.ha.done", True)
    # "Stop" and the like are for the character while it listens.
    reply = await talk.says("no, that's all", woke=False)
    assert (reply.outcome_key, reply.continue_conversation) == ("core.ask.cancelled", False)
    assert reply.text


async def test_after_the_wake_word_every_request_is_answered(talk: Talk) -> None:
    await set_more(talk, "on")
    assert (await talk.says("what's two and two")).continue_conversation
    # Nobody spoke, so the satellite went idle; then somebody woke it again.
    await talk.does(*SAYS_AND_LISTENS, "idle")
    reply = await talk.says("did you feed the cat")
    assert reply.outcome_key == "core.ha.no_match.question"
    assert reply.text
    await talk.does(*SAYS_AND_LISTENS, "idle")
    # "Stop" is then a request like any other.
    talk.asked.clear()
    assert (await talk.says("stop")).outcome_key == "core.media.nothing_playing"
    assert talk.asked[0] == "stop"


async def test_a_request_nobody_understands_may_be_said_again(talk: Talk) -> None:
    await set_more(talk, "on")
    reply = await talk.says("make it cosy")
    assert (reply.outcome_key, reply.continue_conversation) == ("core.ha.no_match", True)
    # The second time it is told so again, and that is the end: it may be a television.
    reply = await talk.says("I said make it cosy", woke=False)
    assert (reply.outcome_key, reply.continue_conversation) == ("core.ha.no_match", False)
    assert reply.text
    # Said in other words, it goes on.
    await talk.says("make it cosy")
    reply = await talk.says("dim the lights", woke=False)
    assert (reply.outcome_key, reply.continue_conversation) == ("core.ha.done", True)


async def test_being_called_while_it_listens(talk: Talk) -> None:
    core = talk.api.core
    await core.add_shipped("peregrine", "test")
    await set_more(talk, "on")
    selects = {
        "select.kitchen_a_wake": {"s": "Okay Nabu"},
        "select.kitchen_a_wake_2": {"s": "no_wake_word"},
    }
    await talk.api.ha.push_to("subscribe_entities", {"a": selects})
    await wait_for(lambda: core.beside.wake_words("dev-ka") == ["Okay Nabu"])

    await talk.says("what's two and two")
    # People say the wake word again, though the satellite listens already.
    for said in ("Okay, Nabu, what's two and three?", "Nabu what's two and three"):
        assert (await talk.says(said, woke=False)).outcome_key == "core.maths.result"
    # Or another character's name: the one that listens answers.
    reply = await talk.says("Peregrine, turn on the lights", woke=False)
    assert (reply.outcome_key, talk.asked[-1]) == ("core.ha.done", "turn on the lights")
    # Whoever is called by name says so when they did not understand.
    for said in ("Isabeau, did you feed the cat", "Okay Nabu, did you feed the cat"):
        await talk.says("what's two and two")
        reply = await talk.says(said, woke=False)
        assert reply.outcome_key == "core.ha.no_match.question"
        assert reply.text

    # A name alone is answered, and waits for what is wanted.
    for said in ("Isabeau?", "Okay Nabu."):
        await talk.says("what's two and two")
        reply = await talk.says(said, woke=False)
        assert (reply.outcome_key, reply.continue_conversation) == ("core.ask.called", True)
    reply = await talk.says("turn on the lights", woke=False)
    assert reply.outcome_key == "core.ha.done"


async def test_one_that_may_not_ask_home_assistant_says_nothing_either(talk: Talk) -> None:
    await set_more(talk, "on")
    core = talk.api.core
    isabeau = core.known["isabeau"]
    denied = isabeau.permissions.model_copy(update={"denied_tools": ("core.ha.delegate",)})
    core.known["isabeau"] = isabeau.model_copy(update={"permissions": denied})
    assert (await talk.says("did you feed the cat")).outcome_key == "core.character.not_permitted"
    assert (await talk.says("what's two and two")).continue_conversation
    assert (await talk.says("did you feed the cat", woke=False)).outcome_key == OVERHEARD
    assert talk.asked == []


async def test_a_chat_does_not_wait_for_more(talk: Talk) -> None:
    await set_more(talk, "on")
    for device in (None, "dev-phone"):
        assert not (await say(talk.api, "what's two and two", device)).continue_conversation
