"""Satellites: listing, assignment with read-back, and room overrides (design 5.3, 7.4, 8)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import cast

import pytest

from seneschal.api import HomeAssistantError
from seneschal.core.characters import Character
from seneschal.core.rooms import Area, Rooms, RoomSettings
from seneschal.core.satellites import Assignment, SatelliteError, Satellites

ALPHA = Character(id="alpha", name="Alpha", port=10700)
WORDS = {"Okay Nabu": "okay_nabu", "Hey Jarvis": "hey_jarvis"}


class FakeHa:
    """Home Assistant with one ESPHome-protocol satellite (four selects) in the kitchen, and one
    Wyoming-protocol satellite (one assistant select) with no area."""

    connected = True

    def __init__(self) -> None:
        self.states: dict[str, dict[str, object]] = {}
        self.calls: list[tuple[str, str]] = []
        self.active: list[str] = ["okay_nabu"]
        self.ignore: dict[str, int] = {}  # selects that ignore this many settings
        self.drop_second_word = 0  # times the satellite forgets wake word 2
        self.registries: dict[str, object] = {
            "config/area_registry/list": [
                {"area_id": "kitchen", "name": "Kitchen"},
                {"area_id": "hall", "name": "Hall"},
            ],
            "config/floor_registry/list": [],
            "config/device_registry/list": [
                {
                    "id": "dev-esp",
                    "name": "esp-box",
                    "name_by_user": "Kitchen box",
                    "area_id": "kitchen",
                },
                {"id": "dev-wy", "name": "wy-sat", "area_id": None},
                {"id": "dev-light", "name": "lamp", "area_id": "hall"},
            ],
            "config/entity_registry/list_for_display": {
                "entities": [
                    {"ei": "assist_satellite.esp", "di": "dev-esp", "tk": "assist_satellite"},
                    {"ei": "select.esp_wake_word", "di": "dev-esp", "tk": "wake_word"},
                    {"ei": "select.esp_wake_word_2", "di": "dev-esp", "tk": "wake_word_n"},
                    {"ei": "select.esp_assistant", "di": "dev-esp", "tk": "pipeline"},
                    {"ei": "select.esp_assistant_2", "di": "dev-esp", "tk": "pipeline_n"},
                    {"ei": "select.esp_vad", "di": "dev-esp", "tk": "vad_sensitivity"},
                    {"ei": "assist_satellite.wy", "di": "dev-wy"},
                    {"ei": "select.wy_assistant", "di": "dev-wy", "tk": "pipeline"},
                    {"ei": "assist_satellite.loose"},
                    {"ei": "select.lamp_mode", "di": "dev-light", "tk": "pipeline"},
                ]
            },
        }
        words = ["no_wake_word", *sorted(WORDS)]
        pipelines = ["preferred", "Alpha", "Home Assistant"]
        self._set("assist_satellite.esp", "idle")
        self._set("assist_satellite.wy", "unavailable")
        self._set("select.esp_wake_word", "Okay Nabu", words)
        self._set("select.esp_wake_word_2", "no_wake_word", words)
        self._set("select.esp_assistant", "preferred", pipelines)
        self._set("select.esp_assistant_2", "preferred", pipelines)
        self._set("select.wy_assistant", "unavailable", pipelines)

    def _set(self, entity_id: str, state: str, options: list[str] | None = None) -> None:
        attributes: dict[str, object] = {"options": options} if options else {}
        self.states[entity_id] = {"entity_id": entity_id, "state": state, "attributes": attributes}

    async def command(self, type_: str, **payload: object) -> object:
        return self.handle(type_, payload)

    def handle(self, type_: str, payload: dict[str, object]) -> object:
        if type_ in self.registries:
            return self.registries[type_]
        if type_ == "get_states":
            return [*self.states.values(), "junk"]
        if type_ == "call_service":
            return self._select(payload)
        if type_ == "assist_satellite/get_configuration":
            return {
                "available_wake_words": [{"id": i, "wake_word": w} for w, i in WORDS.items()]
                + ["junk"],
                "active_wake_words": list(self.active),
                "max_active_wake_words": 2,
            }
        raise HomeAssistantError("unknown_command", type_)

    def _select(self, payload: dict[str, object]) -> None:
        target = cast("dict[str, object]", payload["target"])
        data = cast("dict[str, object]", payload["service_data"])
        entity_id, option = str(target["entity_id"]), str(data["option"])
        self.calls.append((entity_id, option))
        if self.ignore.get(entity_id, 0) > 0:
            self.ignore[entity_id] -= 1
            return
        self.states[entity_id]["state"] = option
        names = [
            str(self.states[e]["state"])
            for e in ("select.esp_wake_word", "select.esp_wake_word_2")
            if self.states[e]["state"] in WORDS
        ]
        self.active = [WORDS[n] for n in names]
        if self.drop_second_word and len(self.active) == 2:
            self.drop_second_word -= 1
            self.active = self.active[:1]

    async def subscribe(
        self, handler: Callable[[dict[str, object]], None], type_: str, **payload: object
    ) -> None:
        return None

    def on_connect(self, callback: Callable[[], Awaitable[None]]) -> None:
        return None


class Owners:
    def owner(self, pipeline_name: str) -> Character | None:
        return ALPHA if pipeline_name == "Alpha" else None


@pytest.fixture
async def setup() -> tuple[FakeHa, Rooms, Satellites]:
    ha = FakeHa()
    rooms = Rooms(ha)
    assert await rooms.refresh()
    return ha, rooms, Satellites(ha, rooms, Owners(), settle_s=0)


async def test_lists_satellites_with_their_slots(setup: tuple[FakeHa, Rooms, Satellites]) -> None:
    _, rooms, satellites = setup
    assert set(rooms.satellites) == {"dev-esp", "dev-wy"}
    listed = await satellites.list()
    assert [s.name for s in listed] == ["Kitchen box", "wy-sat"]
    esp, wy = listed
    assert esp.online
    assert esp.ha_area is not None
    assert esp.ha_area.name == "Kitchen"
    assert esp.room == esp.ha_area
    assert [s.index for s in esp.slots] == [1, 2]
    first = esp.slots[0]
    assert first.wake_word is not None
    assert first.wake_word.current == "Okay Nabu"
    assert first.assistant is not None
    assert first.assistant.current == "preferred"
    alpha = next(c for c in first.assistant.options if c.value == "Alpha")
    assert (alpha.character_id, alpha.character_name) == ("alpha", "Alpha")
    assert all(c.character_id is None for c in first.wake_word.options)
    assert not wy.online
    assert wy.room is None
    assert len(wy.slots) == 1
    assert wy.slots[0].wake_word is None
    assert wy.slots[0].assistant is not None
    assert not wy.slots[0].assistant.available
    assert wy.slots[0].assistant.current is None
    assert [a.name for a in satellites.areas()] == ["Hall", "Kitchen"]


async def test_assigns_and_reads_back(setup: tuple[FakeHa, Rooms, Satellites]) -> None:
    ha, _, satellites = setup
    result = await satellites.assign(
        "dev-esp", Assignment(wake_word_2="Hey Jarvis", assistant_2="Alpha")
    )
    assert result.settled
    second = result.satellite.slots[1]
    assert second.wake_word is not None
    assert second.wake_word.current == "Hey Jarvis"
    assert second.assistant is not None
    assert second.assistant.current == "Alpha"
    assert ha.active == ["okay_nabu", "hey_jarvis"]
    assert len(ha.calls) == 2


async def test_sets_again_when_a_select_did_not_hold(
    setup: tuple[FakeHa, Rooms, Satellites],
) -> None:
    ha, _, satellites = setup
    ha.ignore["select.esp_assistant"] = 1
    result = await satellites.assign("dev-esp", Assignment(assistant_1="Alpha"))
    assert result.settled
    assert ha.calls == [("select.esp_assistant", "Alpha")] * 2


async def test_sets_wake_words_again_when_the_satellite_disagrees(
    setup: tuple[FakeHa, Rooms, Satellites],
) -> None:
    ha, _, satellites = setup
    ha.drop_second_word = 1
    result = await satellites.assign("dev-esp", Assignment(wake_word_2="Hey Jarvis"))
    assert result.settled
    assert ha.calls == [("select.esp_wake_word_2", "Hey Jarvis")] * 2
    assert ha.active == ["okay_nabu", "hey_jarvis"]


async def test_reports_a_disagreement_that_lasts(setup: tuple[FakeHa, Rooms, Satellites]) -> None:
    ha, _, satellites = setup
    ha.ignore["select.esp_wake_word"] = 99
    result = await satellites.assign("dev-esp", Assignment(wake_word_1="Hey Jarvis"))
    assert not result.settled
    assert len(ha.calls) == 3


async def test_refuses_what_the_satellite_cannot_do(
    setup: tuple[FakeHa, Rooms, Satellites],
) -> None:
    ha, _, satellites = setup
    with pytest.raises(SatelliteError) as unknown:
        await satellites.assign("dev-esp", Assignment(wake_word_1="Hey Nobody"))
    assert unknown.value.code == "unknown_option"
    with pytest.raises(SatelliteError) as slot:
        await satellites.assign("dev-wy", Assignment(wake_word_1="Okay Nabu"))
    assert slot.value.code == "no_such_slot"
    with pytest.raises(SatelliteError) as missing:
        await satellites.assign("dev-light", Assignment())
    assert missing.value.code == "not_found"
    with pytest.raises(SatelliteError):
        await satellites.get("dev-light")
    assert ha.calls == []


async def test_room_override_applies_to_seneschal_only(
    setup: tuple[FakeHa, Rooms, Satellites],
) -> None:
    _, rooms, satellites = setup
    rooms.set_overrides(RoomSettings(overrides={"dev-esp": "hall", "dev-wy": "hall"}))
    assert rooms.room_for("dev-esp", None) == Area("hall", "Hall")
    assert rooms.room_for(None, "assist_satellite.wy") == Area("hall", "Hall")
    assert rooms.ha_area("dev-esp") == Area("kitchen", "Kitchen")
    esp = await satellites.get("dev-esp")
    assert esp.room_override == "hall"
    assert esp.room is not None
    assert esp.room.name == "Hall"
    assert rooms.health().state == "ok"
    rooms.set_overrides(RoomSettings(overrides={"dev-esp": "attic"}))
    assert rooms.room_for("dev-esp", None) == Area("kitchen", "Kitchen")
    health = rooms.health()
    assert health.state == "degraded"
    assert "attic" in health.reason
