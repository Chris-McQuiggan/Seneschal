"""`surface.display`: the answering character and the assistant's state reach the display
clients paired with the satellite (design 11, ADR-010)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator

import pytest
from seneschal_surface.client import SurfaceClient

from seneschal.core.entity_states import SATELLITES, DomainStates
from seneschal.modules.surface_display import PresenceSettings
from tests.test_admin_api import Api
from tests.test_surface import client, pair, wait_for
from tests.test_timers import house, say

__all__ = ["house"]

KITCHEN = "assist_satellite.kitchen_a"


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
    api: Api, instance: str, *capabilities: str, device: str = "dev-ka"
) -> SurfaceClient:
    _, token = await pair(api, instance)
    display = client(
        api,
        token,
        instance=instance,
        name=instance,
        satellite_device_id=device,
        capabilities=list(capabilities),
    )
    _OPEN.append(display)
    await display.connect()
    return display


def sent(display: SurfaceClient, method: str) -> list[dict[str, object]]:
    return [n.params or {} for n in display.notifications if n.method == method]


def states(display: SurfaceClient) -> list[object]:
    return [p["state"] for p in sent(display, "assistant.state")]


async def change(api: Api, state: str, entity: str = KITCHEN) -> None:
    await api.ha.push_to("subscribe_entities", {"c": {entity: {"+": {"s": state, "lc": 1.0}}}})


async def test_state_and_character_reach_the_satellites_clients(home: Api) -> None:
    avatar = await connect(home, "kitchen", "display", "avatar")
    media = await connect(home, "speaker", "media")
    plain = await connect(home, "panel", "display")
    elsewhere = await connect(home, "hall", "avatar", device="dev-hall")
    # A client that connects is told what its satellite is doing.
    await wait_for(lambda: states(avatar) == ["idle"] and states(media) == ["idle"])

    await change(home, "listening")
    await wait_for(lambda: states(avatar)[-1:] == ["listening"])
    await say(home, "go home", "dev-ka")
    await wait_for(lambda: bool(sent(avatar, "assistant.character")))
    [character] = sent(avatar, "assistant.character")
    assert character["id"] == "seneschal"
    assert character["name"] == home.core.known["seneschal"].name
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
        "surface.display", PresenceSettings(speaking_offset_ms={"kitchen": 200}), "test"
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
