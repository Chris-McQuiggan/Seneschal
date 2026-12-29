"""`core.surface.display`: the answering character, the assistant's state and what was heard and
said reach the display clients where a request was made (design 11, ADR-010)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from itertools import groupby

import aiohttp
import pytest
from seneschal_surface.client import SurfaceClient

from seneschal.core.characters import CharacterDraft
from seneschal.core.entity_states import SATELLITES, DomainStates
from seneschal.modules.surface_display import PresenceSettings
from tests.test_admin_api import Api
from tests.test_surface import client, pair, wait_for
from tests.test_timers import house, say

__all__ = ["house"]

KITCHEN = "assist_satellite.kitchen_a"
KITCHEN_B = "assist_satellite.kitchen_b"


@pytest.fixture
async def home(house: Api) -> Api:
    house.ha.handlers["subscribe_entities"] = lambda _m: None
    await house.core.satellite_states.follow()
    await house.ha.push_to("subscribe_entities", {"a": {KITCHEN: {"s": "idle"}}})
    await wait_for(lambda: house.core.satellite_states.states.get(KITCHEN) == "idle")
    return house


_OPEN: list[SurfaceClient] = []


@pytest.fixture(autouse=True)
async def _close_clients() -> AsyncIterator[None]:
    yield
    while _OPEN:
        await _OPEN.pop().close()


async def connect(
    api: Api,
    instance: str,
    *capabilities: str,
    device: str | None = "dev-ka",
    area: str | None = None,
) -> SurfaceClient:
    """A display client with a satellite, or else in an area."""
    where = {"area_id": area} if area is not None else {"satellite_device_id": device}
    _, token = await pair(api, instance, **where)
    display = client(api, token, instance=instance, capabilities=list(capabilities))
    _OPEN.append(display)
    await display.connect()
    return display


def sent(display: SurfaceClient, method: str) -> list[dict[str, object]]:
    return [n.params or {} for n in display.notifications if n.method == method]


def states(display: SurfaceClient) -> list[object]:
    return [p["state"] for p in sent(display, "assistant.state")]


def shown(display: SurfaceClient) -> list[object]:
    """The characters a display was told to show, one after another."""
    return [who for who, _ in groupby(c["id"] for c in sent(display, "assistant.character"))]


async def change(api: Api, state: str, entity: str = KITCHEN) -> None:
    await api.ha.push_to("subscribe_entities", {"c": {entity: {"+": {"s": state, "lc": 1.0}}}})


async def test_state_and_character_reach_the_satellites_clients(home: Api) -> None:
    avatar = await connect(home, "kitchen", "display", "avatar")
    media = await connect(home, "speaker", "media")
    plain = await connect(home, "panel", "display")
    elsewhere = await connect(home, "hall", "avatar", device="dev-hall")
    # A client that connects is told what its satellite is doing.
    for display in (avatar, media, elsewhere):
        await wait_for(lambda display=display: states(display) == ["idle"])

    await change(home, "listening")
    await wait_for(lambda: states(avatar)[-1:] == ["listening"])
    await say(home, "go home", "dev-ka")
    # As the request arrives, and with its answer.
    await wait_for(lambda: len(sent(avatar, "assistant.character")) == 2)
    character, again = sent(avatar, "assistant.character")
    assert character == again
    assert character["id"] == "isabeau"
    assert character["name"] == home.core.known["isabeau"].name
    await change(home, "processing")
    await change(home, "responding")
    await change(home, "idle")
    expected = ["idle", "listening", "thinking", "speaking", "idle"]
    await wait_for(lambda: states(avatar) == expected)
    await wait_for(lambda: states(media) == expected)
    assert sent(media, "assistant.character") == []
    assert plain.notifications == []
    assert states(elsewhere) == ["idle"]
    assert sent(elsewhere, "assistant.character") == []


async def test_speaking_waits_for_the_clients_offset(home: Api) -> None:
    await home.core.modules.configure(
        "core.surface.display", PresenceSettings(speaking_offset_ms={"kitchen": 200}), "test"
    )
    avatar = await connect(home, "kitchen", "avatar")
    await wait_for(lambda: states(avatar) == ["idle"])
    started = time.monotonic()
    await change(home, "responding")
    await wait_for(lambda: states(avatar)[-1:] == ["speaking"])
    assert time.monotonic() - started >= 0.2
    # A state before the offset ends cancels the speaking.
    await change(home, "idle")
    await change(home, "responding")
    await change(home, "idle")
    await asyncio.sleep(0.3)
    assert states(avatar) == ["idle", "speaking", "idle"]


async def test_satellite_events() -> None:
    class Ha:
        async def subscribe(self, *_a: object, **_k: object) -> None:
            raise AssertionError

        def on_connect(self, _callback: object) -> None:
            pass

    followed = DomainStates(Ha(), SATELLITES)  # type: ignore[arg-type]
    seen: list[tuple[str, str]] = []
    followed.followers.follow(lambda s: seen.append((s.entity_id, s.state)))
    followed._event({"a": {KITCHEN: {"s": "idle"}, "light.x": {"s": "on"}}})  # pyright: ignore[reportPrivateUsage]
    followed._event({"c": {KITCHEN: {"+": {"lc": 2.0}}}})  # pyright: ignore[reportPrivateUsage]
    followed._event({"c": {KITCHEN: {"+": {"s": "idle"}}}})  # pyright: ignore[reportPrivateUsage]
    followed._event({"r": [KITCHEN]})  # pyright: ignore[reportPrivateUsage]
    assert seen == [(KITCHEN, "idle"), (KITCHEN, "unavailable")]
    assert followed.states == {}


async def test_an_entity_removed_while_home_assistant_was_away_is_forgotten() -> None:
    events: list[dict[str, object]] = [
        {"a": {KITCHEN: {"s": "idle"}, "assist_satellite.hall": {"s": "idle"}}},
        {"a": {KITCHEN: {"s": "idle"}}},
        {"a": {}},
    ]

    class Ha:
        async def subscribe(
            self,
            handler: Callable[[dict[str, object]], None],
            type_: str,
            **payload: object,
        ) -> None:
            handler(events.pop(0))

        def on_connect(self, callback: Callable[[], Awaitable[None]]) -> None:
            raise AssertionError

    followed = DomainStates(Ha(), SATELLITES)
    seen: list[tuple[str, str]] = []
    followed.followers.follow(lambda s: seen.append((s.entity_id, s.state)))
    await followed.follow()
    seen.clear()
    await followed.follow()
    assert seen == [("assist_satellite.hall", "unavailable")]
    assert followed.states == {KITCHEN: "idle"}
    await followed.follow()
    assert followed.states == {}


async def test_avatar_clients_get_the_portrait_with_their_token(home: Api) -> None:
    avatar = await connect(home, "kitchen", "avatar")
    await say(home, "go home", "dev-ka")
    await wait_for(lambda: bool(sent(avatar, "assistant.character")))
    path = sent(avatar, "assistant.character")[0]["portrait"]
    assert isinstance(path, str)
    assert path.startswith("/api/surface/characters/isabeau/portrait?v=")
    shipped = home.core.characters.portrait("isabeau")
    assert shipped is not None
    assert await avatar.portrait(path) == shipped

    async with aiohttp.ClientSession() as http:
        url = home.base + path
        async with http.get(url, ssl=False) as r:
            assert r.status == 401
        async with http.get(url, ssl=False, headers={"Authorization": "Bearer nope"}) as r:
            assert r.status == 401
    assert await avatar.portrait("/api/surface/characters/nobody/portrait") is None

    # A new portrait has a new path; no portrait, none.
    new = b"RIFF\x04\x00\x00\x00WEBPVP8 " + b"\x00" * 20
    await home.core.set_portrait("isabeau", new, "test")
    changed = home.core.pictures("isabeau").portrait
    assert changed is not None
    assert changed != path
    assert home.core.pictures("isabeau").portrait == changed
    assert await avatar.portrait(changed) == new
    await home.core.set_portrait("isabeau", None, "test")
    assert home.core.pictures("isabeau").portrait is None
    assert await avatar.portrait(path) is None


async def test_displays_follow_changes_to_the_character_they_show(home: Api) -> None:
    core = home.core
    avatar = await connect(home, "kitchen", "avatar")
    media = await connect(home, "speaker", "media")
    elsewhere = await connect(home, "hall", "avatar", device="dev-hall")
    for display in (avatar, media, elsewhere):
        await wait_for(lambda display=display: states(display) == ["idle"])
    assert sent(avatar, "assistant.character") == []  # nobody has answered there yet

    def last(display: SurfaceClient) -> dict[str, object]:
        return sent(display, "assistant.character")[-1]

    await say(home, "go home", "dev-ka")
    await wait_for(lambda: len(sent(avatar, "assistant.character")) == 2)
    before = last(avatar)
    await core.set_portrait("isabeau", None, "test")
    await wait_for(lambda: len(sent(avatar, "assistant.character")) == 3)
    assert last(avatar) == {**before, "portrait": None}

    def draft(**changed: object) -> CharacterDraft:
        fields = {f: getattr(core.known["isabeau"], f) for f in CharacterDraft.model_fields}
        return CharacterDraft.model_validate({**fields, **changed})

    await core.update_character("isabeau", draft(lore="Unseen."), "test")  # shows no difference
    await core.update_character("isabeau", draft(name="Isa", accent="#112233"), "test")
    await wait_for(lambda: len(sent(avatar, "assistant.character")) == 4)
    assert last(avatar)["name"] == "Isa"
    assert last(avatar)["accent"] == "#112233"

    # A client that connects later gets the character that answered last.
    late = await connect(home, "late", "avatar")
    await wait_for(lambda: bool(sent(late, "assistant.character")))
    assert last(late) == last(avatar)

    # Deleted: the displays showing it show none, and one that connects then is told so.
    await core.add_shipped("peregrine", "test")
    await core.delete_character("isabeau", "test")
    for display in (avatar, late):
        await wait_for(lambda display=display: bool(sent(display, "assistant.no_character")))
    later = await connect(home, "later", "avatar")
    await wait_for(lambda: bool(sent(later, "assistant.no_character")))
    assert sent(later, "assistant.character") == []
    for display in (media, elsewhere):
        assert sent(display, "assistant.character") == []
        assert sent(display, "assistant.no_character") == []


async def test_a_client_that_comes_straight_back_is_told_again(home: Api) -> None:
    """A page that reloads connects again within a moment, knowing nothing."""
    _, token = await pair(home, "kitchen", satellite_device_id="dev-ka")

    async def load() -> SurfaceClient:
        display = client(home, token, instance="kitchen", capabilities=["avatar"])
        _OPEN.append(display)
        await display.connect()
        return display

    page = await load()
    await wait_for(lambda: states(page) == ["idle"])
    await say(home, "go home", "dev-ka")
    await wait_for(lambda: bool(sent(page, "assistant.character")))
    await page.close()
    await wait_for(lambda: home.core.displays.connected == {})
    page = await load()
    await wait_for(lambda: bool(sent(page, "assistant.character")))
    await wait_for(lambda: states(page) == ["idle"])


async def test_a_display_moved_to_another_satellite_follows_that_one(home: Api) -> None:
    avatar = await connect(home, "kitchen", "avatar")
    await wait_for(lambda: states(avatar) == ["idle"])
    await say(home, "go home", "dev-ka")
    await wait_for(lambda: bool(sent(avatar, "assistant.character")))
    await change(home, "listening")
    await wait_for(lambda: states(avatar)[-1] == "listening")
    [pairing] = home.core.displays.connected

    async def place(**where: str) -> None:
        status, _ = await home.call("PUT", f"/api/admin/displays/{pairing}/place", where)
        assert status == 204

    # Nobody has answered in the hall yet, and nothing is happening there.
    await place(satellite_device_id="dev-hall")
    await wait_for(lambda: bool(sent(avatar, "assistant.no_character")))
    await wait_for(lambda: states(avatar)[-1] == "idle")
    seen = len(states(avatar))
    await change(home, "responding")
    await place(satellite_device_id="dev-ka")
    await wait_for(lambda: len(sent(avatar, "assistant.character")) == 3)
    await wait_for(lambda: states(avatar)[seen:] == ["speaking"])
    # In no satellite's place it shows no one.
    await place()
    await wait_for(lambda: len(sent(avatar, "assistant.no_character")) == 2)
    await wait_for(lambda: states(avatar)[-1] == "idle")


def words(display: SurfaceClient) -> list[tuple[str, object]]:
    """What a display was told was heard and said, in order."""
    return [
        (n.method.removeprefix("assistant."), (n.params or {})["text"])
        for n in display.notifications
        if n.method in ("assistant.heard", "assistant.reply")
    ]


async def test_displays_show_what_was_heard_and_said(home: Api) -> None:
    beside = await connect(home, "beside", "captions")
    across = await connect(home, "across", "display", "captions", device="dev-kb")
    plain = await connect(home, "plain", "avatar", "media")
    elsewhere = await connect(home, "hall", "captions", area="hall")
    for display in (beside, across, plain, elsewhere):
        await wait_for(lambda display=display: states(display) == ["idle"])

    reply = await say(home, "Go home.", "dev-ka")
    await wait_for(lambda: len(words(beside)) == 2)
    # As it was heard, then as it is said, before the satellite says it.
    assert words(beside) == [("heard", "Go home."), ("reply", reply.text)]
    [heard], [said] = sent(beside, "assistant.heard"), sent(beside, "assistant.reply")
    assert heard["turn"] == said["turn"]
    assert said["listening"] is False
    # With who says it and what the assistant is doing, but not who asked.
    assert shown(beside) == ["isabeau"]
    assert states(beside) == ["idle", "thinking", "idle"]
    # Not on one that does not show it, nor where it was not said.
    assert words(plain) == words(elsewhere) == []
    # The other satellite in the kitchen has a display of its own.
    assert words(across) == []

    # A question says that the satellite then listens. Each request has a number of its own.
    assert (await say(home, "that's not what I meant", "dev-ka")).continue_conversation
    await wait_for(lambda: len(words(beside)) == 4)
    asked = sent(beside, "assistant.reply")[-1]
    assert asked["listening"] is True
    assert asked["turn"] == sent(beside, "assistant.heard")[-1]["turn"] != heard["turn"]

    # Typed on a phone or in a browser, it is on no display.
    seen = [len(words(d)) for d in (beside, across, elsewhere)]
    await say(home, "go home", None)
    await say(home, "go home", "dev-phone")
    await asyncio.sleep(0.1)
    assert [len(words(d)) for d in (beside, across, elsewhere)] == seen
    # The core keeps none of it.
    last = home.core.activity.last("dev-ka")
    assert last is not None
    assert (last.text, last.listening) == ("", False)


async def test_a_request_that_fails_leaves_nothing_on_the_display(
    home: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    display = await connect(home, "kitchen", "captions")
    await wait_for(lambda: states(display) == ["idle"])

    async def broken(*_a: object, **_k: object) -> None:
        raise RuntimeError("broken")

    monkeypatch.setattr(home.core.conversation, "_handle", broken)
    with pytest.raises(RuntimeError):
        await say(home, "go home", "dev-ka")
    await wait_for(lambda: len(words(display)) == 2)
    assert words(display) == [("heard", "go home"), ("reply", "")]
    assert states(display) == ["idle", "thinking", "idle"]


async def test_the_administrator_keeps_what_was_said_off_a_display(home: Api) -> None:
    display = await connect(home, "kitchen", "avatar", "captions")
    only = await connect(home, "strip", "captions")
    for each in (display, only):
        await wait_for(lambda each=each: states(each) == ["idle"])
    await home.core.set_display_voice("kitchen", (), 0, "test", captions=False)
    await home.core.set_display_voice("strip", (), 0, "test", captions=False)
    _, presence = await home.core.display_voice()
    assert presence.captions_off == ("kitchen", "strip")
    await wait_for(lambda: len(states(display)) == 3)  # told again at each change
    seen = len(only.notifications)
    await say(home, "go home", "dev-ka")
    await wait_for(lambda: len(sent(display, "assistant.character")) == 2)
    assert words(display) == words(only) == []
    # With nothing else to show, a display is told nothing.
    assert len(only.notifications) == seen

    await home.core.set_display_voice("kitchen", (), 0, "test")
    await wait_for(lambda: len(sent(display, "assistant.character")) == 3)
    await say(home, "go home", "dev-ka")
    await wait_for(lambda: len(words(display)) == 2)
    assert words(only) == []


async def test_a_display_shows_the_satellites_in_its_room(home: Api) -> None:
    wall = await connect(home, "wall", "avatar", "media", area="kitchen")
    hall = await connect(home, "hall", "avatar", area="hall")
    for display in (wall, hall):
        await wait_for(lambda display=display: states(display) == ["idle"])
    await change(home, "listening")
    await wait_for(lambda: states(wall)[-1] == "listening")
    # With two satellites busy, the last to change is shown, and then the one still busy.
    await change(home, "listening", KITCHEN_B)
    await change(home, "responding", KITCHEN_B)
    await wait_for(lambda: states(wall)[-1] == "speaking")
    await change(home, "idle", KITCHEN_B)
    await wait_for(lambda: states(wall)[-1] == "listening")
    await change(home, "idle")
    await wait_for(lambda: states(wall)[-1] == "idle")
    assert states(hall) == ["idle"]

    # The character is the last to have answered in the room.
    await home.core.add_shipped("peregrine", "test")
    await say(home, "go home", "dev-kb")
    await wait_for(lambda: shown(wall) == ["isabeau"])
    await home.core.conversation.handle(
        home.core.known["peregrine"],
        "go home",
        language="en",
        conversation_id="c9",
        device_id="dev-ka",
        satellite_id=KITCHEN,
    )
    await wait_for(lambda: shown(wall) == ["isabeau", "peregrine"])
    # A change to the one before is not shown over it.
    await home.core.set_portrait("isabeau", None, "test")
    await home.core.set_portrait("peregrine", None, "test")
    await wait_for(lambda: sent(wall, "assistant.character")[-1]["portrait"] is None)
    assert shown(wall) == ["isabeau", "peregrine"]

    # A satellite that gets a display of its own is shown there instead.
    before = len(states(wall))
    own = await connect(home, "own", "avatar", device="dev-ka")
    await wait_for(lambda: shown(wall)[-1] == "isabeau")
    await wait_for(lambda: bool(sent(own, "assistant.character")))
    await change(home, "listening")
    await wait_for(lambda: states(own)[-1] == "listening")
    assert len(states(wall)) == before
    assert sent(hall, "assistant.character") == []
