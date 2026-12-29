"""Rooms from Home Assistant's registries (design 8, ADR-007), and the client's subscriptions."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable

import pytest

from seneschal.api import AreaRef, FloorRef, HomeAssistantError
from seneschal.core.rooms import Area, Floor, RoomPlaces, Rooms
from seneschal.transports.home_assistant import HomeAssistantClient, HomeAssistantConfig
from tests.fakes.home_assistant import TOKEN, FakeHomeAssistant

AREAS = [
    {"area_id": "kitchen", "name": "Kitchen", "floor_id": "ground"},
    {"area_id": "hall", "name": "Hall", "floor_id": None},
]


@pytest.fixture
async def ha() -> AsyncIterator[FakeHomeAssistant]:
    fake = FakeHomeAssistant()
    fake.handlers["config/area_registry/list"] = lambda _m: AREAS
    fake.handlers["config/floor_registry/list"] = lambda _m: [
        {"floor_id": "ground", "name": "Ground floor"}
    ]
    fake.handlers["config/device_registry/list"] = lambda _m: [
        {"id": "dev-kitchen", "area_id": "kitchen"},
        {"id": "dev-none", "area_id": None},
        {"id": "dev-sat", "area_id": "hall"},
        "junk",
    ]
    fake.handlers["config/entity_registry/list_for_display"] = lambda _m: {
        "entities": [
            {"ei": "assist_satellite.porch", "ai": "hall"},
            {"ei": "assist_satellite.box", "di": "dev-sat"},
            {"ei": "light.x"},
        ]
    }
    fake.handlers["subscribe_events"] = lambda _m: None
    await fake.start()
    yield fake
    await fake.close()


async def client(fake: FakeHomeAssistant) -> HomeAssistantClient:
    c = HomeAssistantClient(HomeAssistantConfig(url=fake.url, token=TOKEN))
    return c


async def wait_for(check: object, within: float = 2.0) -> None:
    for _ in range(int(within / 0.01)):
        if callable(check) and check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not met")


async def test_rooms_follow_the_registries(ha: FakeHomeAssistant) -> None:
    c = await client(ha)
    rooms = Rooms(c, debounce_s=0.01)
    rooms.attach()
    assert rooms.health().state == "degraded"
    await c.start()
    try:
        await wait_for(lambda: rooms.health().state == "ok")
        assert rooms.room_for("dev-kitchen", None) == Area("kitchen", "Kitchen", "ground")
        assert rooms.room_for("dev-none", "assist_satellite.porch") == Area("hall", "Hall")
        assert rooms.room_for(None, "assist_satellite.box") == Area("hall", "Hall")
        assert rooms.room_for("dev-none", None) is None
        assert rooms.room_for(None, "light.x") is None
        assert rooms.room_for(None, None) is None
        assert rooms.floors == {"ground": Floor("ground", "Ground floor")}
        await wait_for(
            lambda: len([m for m in ha.received if m["type"] == "subscribe_events"]) == 4
        )

        ha.handlers["config/device_registry/list"] = lambda _m: [
            {"id": "dev-kitchen", "area_id": "hall"}
        ]
        assert await ha.push_event("device_registry_updated") == 1
        await wait_for(lambda: rooms.room_for("dev-kitchen", None) == Area("hall", "Hall"))

        # After a reconnection the registries are read and followed again.
        await ha.drop_connections()
        await wait_for(
            lambda: len([m for m in ha.received if m["type"] == "subscribe_events"]) == 8, 5
        )
        ha.handlers["config/area_registry/list"] = lambda _m: [
            {"area_id": "hall", "name": "Entrance hall"}
        ]
        assert await ha.push_event("area_registry_updated") >= 1
        await wait_for(lambda: rooms.areas.get("hall") == Area("hall", "Entrance hall"))
    finally:
        await rooms.close()
        await c.stop()


def test_modules_see_rooms_and_floors_with_their_other_names(ha: FakeHomeAssistant) -> None:
    rooms = Rooms(HomeAssistantClient(HomeAssistantConfig(url=ha.url, token=TOKEN)))
    rooms.areas = {"hall": Area("hall", "Hall", "ground", ("Lobby",))}
    rooms.floors = {"ground": Floor("ground", "Ground floor", ("Downstairs",))}
    places = RoomPlaces(rooms)
    assert places.areas() == [
        AreaRef(id="hall", name="Hall", aliases=("Lobby",), floor_id="ground")
    ]
    assert places.floors() == [FloorRef(id="ground", name="Ground floor", aliases=("Downstairs",))]


async def test_registries_unavailable(ha: FakeHomeAssistant) -> None:
    def refuse(_m: dict[str, object]) -> object:
        raise PermissionError

    ha.handlers["config/device_registry/list"] = refuse
    del ha.handlers["subscribe_events"]
    c = await client(ha)
    rooms = Rooms(c)
    rooms.attach()
    await c.start()
    try:
        await wait_for(lambda: rooms.problem != "")
        assert rooms.health().state == "degraded"
        assert rooms.room_for("dev-kitchen", None) is None
    finally:
        await rooms.close()
        await c.stop()


async def test_subscribe_needs_a_connection_and_handlers_are_isolated(
    ha: FakeHomeAssistant,
) -> None:
    c = await client(ha)
    with pytest.raises(Exception, match=r".*"):
        await c.subscribe(lambda _e: None, "subscribe_events", event_type="x")
    seen: list[dict[str, object]] = []

    def broken(_e: dict[str, object]) -> None:
        raise RuntimeError("boom")

    async def failing_callback() -> None:
        raise RuntimeError("callback boom")

    c.on_connect(failing_callback)
    await c.start()
    try:
        assert await c.wait_connected(2)
        await c.subscribe(broken, "subscribe_events", event_type="a")
        await c.subscribe(seen.append, "subscribe_events", event_type="b")
        await ha.push_event("a")
        await ha.push_event("b", {"k": 1})
        await wait_for(lambda: len(seen) == 1)
        assert seen[0]["data"] == {"k": 1}
        ha.handlers.pop("subscribe_events")
        with pytest.raises(HomeAssistantError):
            await c.subscribe(seen.append, "subscribe_events", event_type="c")
    finally:
        await c.stop()


async def test_a_change_while_the_registries_are_read_is_not_missed() -> None:
    names = ["Kitchen"]
    subscribed: list[object] = []

    class Ha:
        connected = True
        rooms: Rooms
        change_on = "config/entity_registry/list_for_display"

        async def command(self, type_: str, **payload: object) -> object:
            await asyncio.sleep(0)
            if type_ == "config/area_registry/list":
                return [{"area_id": "a", "name": names[-1]}]
            if type_ == self.change_on:
                self.change_on = ""
                names.append("Pantry")  # renamed after the areas were read
                self.rooms._changed({})  # pyright: ignore[reportPrivateUsage]
            return []

        async def subscribe(
            self, handler: Callable[[dict[str, object]], None], type_: str, **payload: object
        ) -> None:
            assert not self.rooms.areas, "followed before the first read"
            subscribed.append(payload["event_type"])

        def on_connect(self, callback: Callable[[], Awaitable[None]]) -> None: ...

    ha = Ha()
    ha.rooms = rooms = Rooms(ha, debounce_s=0.01)
    await rooms._connected()  # pyright: ignore[reportPrivateUsage]
    assert len(subscribed) == 4
    await wait_for(lambda: rooms.areas["a"].name == "Pantry")

    ha.change_on = "config/entity_registry/list_for_display"
    names.append("Larder")
    rooms._changed({})  # pyright: ignore[reportPrivateUsage]
    names_read: list[str] = []
    rooms.on_areas_changed = lambda: names_read.append(rooms.areas["a"].name)
    await wait_for(lambda: names_read == ["Larder", "Pantry"])
    await rooms.close()
