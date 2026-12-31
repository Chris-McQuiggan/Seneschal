"""`core.skill.timers`: a timer in a named room, on that room's timer list; anything else is Home
Assistant's own (design 10.1, ADR-008)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from typing import Any

import pytest
from pydantic import BaseModel

from seneschal.api import HomeAssistantUnavailable, Rings
from seneschal.core.characters import Permissions
from seneschal.core.conversation import Reply
from seneschal.modules.skill_timers import TimersSkill, seconds
from seneschal.modules.skill_timers.lists import clock
from tests.test_admin_api import Api

LISTS = {
    "assist_satellite.kitchen_a": "timer_list.kitchen_a",
    "assist_satellite.kitchen_b": "timer_list.kitchen_b",
    "assist_satellite.hall": "timer_list.hall",
}


def configuration(msg: dict[str, Any]) -> dict[str, Any]:
    entity = msg["entity_id"]
    if entity == "assist_satellite.broken":
        raise PermissionError(entity)  # the fake answers with an error result
    return {"timer_list_entity_id": LISTS.get(entity)}


@pytest.fixture
async def house(api: Api) -> Api:
    ha = api.ha
    ha.handlers["config/area_registry/list"] = lambda _m: [
        {"area_id": "kitchen", "name": "Kitchen", "aliases": ["Scullery", " ", 3], "floor_id": "g"},
        {"area_id": "hall", "name": "Hall", "aliases": ["kitchen"]},
        {"area_id": "attic", "name": "Attic"},
        {"area_id": "cellar", "name": "Cellar"},
    ]
    ha.handlers["config/floor_registry/list"] = lambda _m: [
        {"floor_id": "g", "name": "Ground floor", "aliases": ["Downstairs"]}
    ]
    ha.handlers["config/device_registry/list"] = lambda _m: [
        {"id": "dev-kb", "area_id": "kitchen", "name": "Kitchen B"},
        {"id": "dev-ka", "area_id": "kitchen", "name": "Kitchen A"},
        {"id": "dev-hall", "area_id": "hall", "name": "Hall"},
        {"id": "dev-attic", "area_id": "attic", "name": "Attic"},
        {"id": "dev-cellar", "area_id": "cellar", "name": "Cellar"},
    ]
    ha.handlers["config/entity_registry/list_for_display"] = lambda _m: {
        "entities": [
            {"ei": "assist_satellite.kitchen_b", "di": "dev-kb"},
            {"ei": "assist_satellite.kitchen_a", "di": "dev-ka"},
            {"ei": "assist_satellite.hall", "di": "dev-hall"},
            {"ei": "assist_satellite.attic", "di": "dev-attic"},
            {"ei": "assist_satellite.broken", "di": "dev-cellar"},
        ]
    }
    ha.handlers["assist_satellite/get_configuration"] = configuration
    ha.handlers["get_states"] = lambda _m: []
    ha.handlers["conversation/process"] = lambda msg: {
        "response": {"response_type": "action_done", "speech": {"plain": {"speech": "HA did it"}}},
        "conversation_id": msg["conversation_id"],
    }
    assert await api.core.rooms.refresh()
    return api


async def say(
    api: Api, text: str, device: str | None = None, conversation: str | None = "c1"
) -> Reply:
    satellite = None
    if device is not None:
        known = api.core.rooms.satellites.get(device)
        satellite = known.entity_id if known else None
    return await api.core.conversation.handle(
        api.core.known["isabeau"],
        text,
        language="en",
        conversation_id=conversation,
        device_id=device,
        satellite_id=satellite,
    )


def created(api: Api) -> list[dict[str, Any]]:
    return [
        m
        for m in api.ha.received
        if m.get("type") == "call_service" and m.get("domain") == "timer_list"
    ]


async def test_a_timer_starts_in_the_room_named(house: Api) -> None:
    reply = await say(house, "set a pasta timer for ten minutes in the kitchen", "dev-hall")
    assert reply.outcome_key == "core.timer.started"
    assert "Kitchen" in reply.text
    [call] = created(house)
    assert call["service"] == "create_timer"
    # The kitchen's first satellite by name holds it.
    assert call["target"] == {"entity_id": "timer_list.kitchen_a"}
    assert call["service_data"] == {"duration": "00:10:00", "name": "pasta"}

    # The length may come before the name.
    reply = await say(house, "set a five minute egg timer in the kitchen", "dev-hall")
    assert reply.outcome_key == "core.timer.started"
    assert created(house)[-1]["service_data"] == {"duration": "00:05:00", "name": "egg"}

    reply = await say(house, "start a timer in the hall for an hour and a half")
    assert reply.outcome_key == "core.timer.started"
    assert created(house)[-1]["service_data"] == {"duration": "01:30:00"}
    assert created(house)[-1]["target"] == {"entity_id": "timer_list.hall"}


async def test_without_a_room_home_assistant_starts_it_on_the_satellite(house: Api) -> None:
    reply = await say(house, "set a timer for an hour and a quarter", "dev-hall")
    assert reply.outcome_key == "core.ha.done.timer_started"
    sent = [m for m in house.ha.received if m.get("type") == "conversation/process"]
    assert sent[-1]["text"] == "set a timer for 1 hour 15 minutes"  # in words that it has
    assert sent[-1]["device_id"] == "dev-hall"
    assert created(house) == []
    # Other timer requests are Home Assistant's own too.
    assert (await say(house, "cancel the pasta timer", "dev-hall")).outcome_key == "core.ha.done"


async def test_a_text_request_asks_which_room(house: Api) -> None:
    reply = await say(house, "set a timer for 5 minutes", None, "chat")
    assert reply.outcome_key == "core.ask.room"
    assert reply.continue_conversation
    reply = await say(house, "the kitchen", None, "chat")
    assert reply.outcome_key == "core.timer.started"
    assert created(house)[-1]["target"] == {"entity_id": "timer_list.kitchen_a"}

    # A room nobody has is said so; anything else is a new request.
    assert (
        await say(house, "set a timer for 5 minutes", None, "c2")
    ).outcome_key == "core.ask.room"
    reply = await say(house, "in the garage", None, "c2")
    assert reply.outcome_key == "core.room.unknown"
    assert "garage" in reply.text
    assert (
        await say(house, "set a timer for 5 minutes", None, "c3")
    ).outcome_key == "core.ask.room"
    assert (await say(house, "what time is it", None, "c3")).outcome_key == "core.clock.time"
    # With nowhere to keep the question, there is nothing to ask.
    reply = await say(house, "set a timer for 5 minutes", None, None)
    assert reply.outcome_key == "core.room.unknown"


@pytest.mark.parametrize("said", ["never mind", "Stop.", "Cancel that, please", "no thanks"])
async def test_a_question_can_be_ended(house: Api, said: str) -> None:
    assert (await say(house, "set a timer for 5 minutes", None, "c")).outcome_key == "core.ask.room"
    asked = len(house.ha.received)
    reply = await say(house, said, None, "c")
    assert (reply.outcome_key, reply.continue_conversation) == ("core.ask.cancelled", False)
    assert reply.text
    assert len(house.ha.received) == asked  # nothing reached Home Assistant
    # The question is gone: a room is no longer its answer.
    assert (await say(house, "the kitchen", None, "c")).outcome_key == "core.ha.done"
    assert created(house) == []


async def test_only_plain_words_end_a_conversation_that_is_not_listening(house: Api) -> None:
    assert (
        await say(house, "stop", "dev-hall")
    ).outcome_key == "core.ha.done"  # it may be the music
    assert (await say(house, "never mind", "dev-hall")).outcome_key == "core.ask.cancelled"
    # Another conversation's question is not this one's.
    assert (await say(house, "set a timer for 5 minutes", None, "c")).outcome_key == "core.ask.room"
    assert (await say(house, "stop", None, "other")).outcome_key == "core.ha.done"


async def test_a_phrase_can_mean_never_mind(house: Api) -> None:
    status, _ = await house.call(
        "PUT",
        "/api/admin/phrases",
        {"phrases": [{"says": ["as you were"], "means": "never mind"}]},
    )
    assert status == 200
    assert (await say(house, "as you were", "dev-hall")).outcome_key == "core.ask.cancelled"


async def test_a_room_with_no_timer_list(house: Api) -> None:
    reply = await say(house, "set a timer for two minutes in the attic", "dev-hall")
    assert reply.outcome_key == "core.timer.no_timer_list"
    assert "Attic" in reply.text
    reply = await say(house, "set a timer for two minutes in the cellar", "dev-hall")
    assert reply.outcome_key == "core.timer.no_timer_list"
    assert created(house) == []


async def test_home_assistant_refusing_the_timer(house: Api) -> None:
    def refuse(msg: dict[str, Any]) -> None:
        if msg.get("domain") == "timer_list":
            raise PermissionError(msg["service"])

    house.ha.handlers["call_service"] = refuse
    reply = await say(house, "set a timer for 3 minutes in the kitchen", "dev-hall")
    assert reply.outcome_key == "core.timer.failed"


async def test_the_chosen_satellite_holds_the_rooms_timers(house: Api) -> None:
    timers = house.core.modules.instance("core.skill.timers")
    assert timers is not None
    timers.settings = timers.settings.model_copy(
        update={"room_timer_satellite": {"kitchen": "dev-kb"}}
    )
    await say(house, "set a timer for 3 minutes in the kitchen", "dev-hall")
    assert created(house)[-1]["target"] == {"entity_id": "timer_list.kitchen_b"}


def test_lengths() -> None:
    assert seconds({"hours": 1, "minutes": 30.0, "seconds": 5}) == 5405
    assert seconds({"minutes": True, "name": "x"}) == 0
    assert clock(5405) == "01:30:05"


@pytest.mark.parametrize(
    ("length", "duration"),
    [
        ("an hour and a half", "01:30:00"),
        ("an hour and a quarter", "01:15:00"),
        ("an hour and three quarters", "01:45:00"),
        ("two and a half hours", "02:30:00"),
        ("one and a half hours", "01:30:00"),
        ("two hours and a half", "02:30:00"),
        ("three hours and a quarter", "03:15:00"),
        ("an hour and half an hour", "01:30:00"),
        ("half an hour", "00:30:00"),
        ("an hour", "01:00:00"),
        ("two hours and ten minutes", "02:10:00"),
        ("5 and a half minutes", "00:05:30"),
        ("five and a half minutes", "00:05:30"),
        ("five minutes and a half", "00:05:30"),
        ("ten and a quarter minutes", "00:10:15"),
        ("a minute and a half", "00:01:30"),
        ("half a minute", "00:00:30"),
        ("5 minutes", "00:05:00"),
        ("a minute", "00:01:00"),
        ("one minute and thirty seconds", "00:01:30"),
        ("an hour and ten minutes", "01:10:00"),
    ],
)
async def test_spoken_lengths(house: Api, length: str, duration: str) -> None:
    reply = await say(house, f"set a timer for {length} in the kitchen", "dev-hall")
    assert reply.outcome_key == "core.timer.started", length
    assert created(house)[-1]["service_data"] == {"duration": duration}


async def test_the_devices_page_chooses_a_rooms_timer_satellite(house: Api) -> None:
    path = "/api/admin/areas/kitchen/timer-satellite"
    status, devices = await house.call("GET", "/api/admin/satellites")
    assert status == 200, devices
    assert devices["timer_satellites"] == {}
    assert (await house.call("PUT", "/api/admin/areas/nowhere/timer-satellite", {}))[0] == 404
    status, err = await house.call("PUT", path, {"device_id": "dev-hall"})
    assert (status, err["error"]["code"]) == (422, "not_in_room")
    status, err = await house.call("PUT", path, {"device_id": "dev-ghost"})
    assert (status, err["error"]["code"]) == (422, "unknown_satellite")

    assert (await house.call("PUT", path, {"device_id": "dev-kb"}))[0] == 204
    _, devices = await house.call("GET", "/api/admin/satellites")
    assert devices["timer_satellites"] == {"kitchen": "dev-kb"}
    await say(house, "set a timer for 3 minutes in the kitchen", "dev-hall")
    assert created(house)[-1]["target"] == {"entity_id": "timer_list.kitchen_b"}

    assert (await house.call("PUT", path, {"device_id": None}))[0] == 204
    await say(house, "set a timer for 4 minutes in the kitchen", "dev-hall")
    assert created(house)[-1]["target"] == {"entity_id": "timer_list.kitchen_a"}
    _, audit = await house.call("GET", "/api/admin/audit")
    assert "module.core.skill.timers" in str(audit)


async def test_choices_saved_at_once_are_all_kept(
    house: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = house.core.settings.set_many

    async def slowly(values: Mapping[str, BaseModel], actor: str) -> None:
        await asyncio.sleep(0.05)
        await store(values, actor)

    monkeypatch.setattr(house.core.settings, "set_many", slowly)

    async def at_once(*calls: tuple[str, Mapping[str, object]]) -> None:
        answers = await asyncio.gather(
            *(house.call("PUT", f"/api/admin/{path}", dict(body)) for path, body in calls)
        )
        assert [status for status, _ in answers if status >= 300] == []

    await at_once(
        ("satellites/dev-ka/room", {"area_id": "hall"}),
        ("satellites/dev-kb/room", {"area_id": "hall"}),
    )
    assert house.core.rooms.overrides == {"dev-ka": "hall", "dev-kb": "hall"}
    await at_once(
        ("satellites/dev-ka/room", {"area_id": None}),
        ("satellites/dev-kb/room", {"area_id": None}),
    )
    await at_once(
        ("areas/kitchen/timer-satellite", {"device_id": "dev-kb"}),
        ("areas/hall/timer-satellite", {"device_id": "dev-hall"}),
    )
    _, devices = await house.call("GET", "/api/admin/satellites")
    assert devices["timer_satellites"] == {"kitchen": "dev-kb", "hall": "dev-hall"}
    tools = sorted(house.core.modules.tools())[:2]
    await at_once(*((f"tools/{tool}/person", {"person": "any"}) for tool in tools))
    assert sorted(house.core.person_needs.tools) == tools


async def test_rooms_by_their_aliases(house: Api) -> None:
    """An area's aliases name it too; its own name wins over another area's alias."""
    reply = await say(house, "set a timer for ten minutes in the scullery", "dev-hall")
    assert reply.outcome_key == "core.timer.started"
    assert created(house)[-1]["target"] == {"entity_id": "timer_list.kitchen_a"}
    reply = await say(house, "set a timer for ten minutes in the kitchen", "dev-hall")
    assert created(house)[-1]["target"] == {"entity_id": "timer_list.kitchen_a"}
    assert (await say(house, "set a timer for 5 minutes", None, "c")).outcome_key == "core.ask.room"
    reply = await say(house, "the Scullery", None, "c")
    assert reply.outcome_key == "core.timer.started"
    assert created(house)[-1]["target"] == {"entity_id": "timer_list.kitchen_a"}


async def test_the_area_and_floor_lists(house: Api) -> None:
    lists = json.loads(house.core._core_lists({"en"})["en"])["lists"]  # pyright: ignore[reportPrivateUsage]
    areas = {v["in"]: v["out"] for v in lists["area"]["values"]}
    assert areas["Scullery"] == areas["scullery"] == areas["Kitchen"] == "kitchen"
    assert areas["Hall"] == "hall"
    assert "  " not in areas
    floors = {v["in"]: v["out"] for v in lists["floor"]["values"]}
    assert floors == {
        "Ground floor": "g",
        "ground floor": "g",
        "Downstairs": "g",
        "downstairs": "g",
    }


def announcing(api: Api) -> list[dict[str, Any]]:
    """Both satellites can announce; the kitchen has a timer on its list."""

    def service(msg: dict[str, Any]) -> object:
        target = msg["target"]["entity_id"]
        return {"response": {target: {"timer_id": "t1"}}} if msg.get("return_response") else None

    api.ha.handlers["call_service"] = service
    api.ha.handlers["get_states"] = lambda _m: [
        {"entity_id": e, "state": "idle", "attributes": {"supported_features": 1}}
        for e in ("assist_satellite.kitchen_a", "assist_satellite.hall")
    ]
    running: list[dict[str, Any]] = []
    api.ha.handlers["timer_list/item/list"] = lambda m: {
        "timers": running if m["entity_id"] == "timer_list.kitchen_a" else []
    }
    api.ha.handlers["timer_list/item/subscribe"] = lambda _m: None
    return running


@pytest.mark.parametrize(
    ("text", "timers", "rings"),
    [
        ("set a ten minute timer and ring it in the hall too", "timer_list.kitchen_a", "Hall"),
        (
            "set a pasta timer for ten minutes in the hall and ring it in the kitchen",
            "timer_list.hall",
            "Kitchen",
        ),
        ("please set a timer for 10 minutes and ring it everywhere", "timer_list.kitchen_a", None),
        ("start a timer in the kitchen for ten minutes then ring everywhere", None, None),
        (
            "set a ten minute egg timer in the kitchen and ring it in the hall",
            "timer_list.kitchen_a",
            "Hall",
        ),
    ],
)
async def test_a_timer_said_to_ring_elsewhere(
    house: Api, text: str, timers: str | None, rings: str | None
) -> None:
    announcing(house)
    reply = await say(house, text, "dev-ka")
    assert reply.outcome_key == "core.timer.started_ringing", reply
    assert (rings or "") in reply.text
    [call] = created(house)
    assert call["target"] == {"entity_id": timers or "timer_list.kitchen_a"}
    assert call["service_data"]["duration"] == "00:10:00"


async def test_ringing_is_changed_by_voice(house: Api) -> None:
    running = announcing(house)
    running += [
        {"timer_id": "a", "name": "pasta", "status": "active", "created_duration": 600},
        {"timer_id": "b", "name": None, "status": "paused", "created_duration": 300},
    ]
    skill = house.core.modules.instance("core.skill.timers")
    assert isinstance(skill, TimersSkill)

    async def rings(text: str) -> str:
        reply = await say(house, text, "dev-ka")
        assert reply.outcome_key == "core.timer.ringing_changed", (text, reply)
        return reply.text

    assert "Hall" in await rings("ring the pasta timer in the hall too")
    assert "Hall" in await rings("please also ring my pasta timer in the hall")
    assert set(skill.ringing_now.watches) == {"a"}
    await rings("don't ring the pasta timer in the hall")
    assert skill.ringing_now.watches == {}

    reply = await say(house, "ring my timer everywhere", "dev-ka")
    assert (reply.outcome_key, reply.continue_conversation) == ("core.timer.which", True)
    assert "pasta" in reply.text
    reply = await say(house, "the five minute timer", "dev-ka")
    assert reply.outcome_key == "core.timer.ringing_changed", reply
    assert set(skill.ringing_now.watches) == {"b"}
    del running[0]
    await rings("only ring it here")
    assert skill.ringing_now.watches == {}
    await rings("ring it in the hall")
    await rings("don't ring it anywhere else")
    assert skill.ringing_now.watches == {}


async def test_stop_reaches_whatever_rings_and_else_home_assistant(house: Api) -> None:
    skill = house.core.modules.instance("core.skill.timers")
    assert isinstance(skill, TimersSkill)
    for text in ("stop", "stop the timer", "turn off the timer", "silence", "be quiet"):
        assert (await say(house, text, "dev-hall")).outcome_key == "core.ha.done", text
    silenced: list[str] = []

    def silence(name: str | None = None) -> bool:
        silenced.append(name or "any")
        return True

    skill.ringing_now.silence = silence
    # Even while another question waits for its answer.
    assert (await say(house, "set a timer for 5 minutes", None, "c")).outcome_key == "core.ask.room"
    assert (await say(house, "Stop!", None, "c")).outcome_key == "core.timer.silenced"
    assert (await say(house, "stop the pasta timer")).outcome_key == "core.timer.silenced"
    assert silenced == ["any", "pasta"]
    # Anyone may, whatever the character may do.
    denied = Permissions(denied_skills=("core.skill.timers",))
    character = house.core.known["isabeau"]
    house.core.known["isabeau"] = character.model_copy(update={"permissions": denied})
    assert (await say(house, "stop")).outcome_key == "core.timer.silenced"
    assert (await say(house, "ring the timer in the hall")).outcome_key == (
        "core.character.not_permitted"
    )


async def test_the_devices_page_says_which_can_ring(house: Api) -> None:
    announcing(house)
    _, devices = await house.call("GET", "/api/admin/satellites")
    assert devices["ringing"]["dev-ka"] == "speaks"
    assert devices["ringing"]["dev-kb"] == "no"

    async def away() -> dict[str, Rings]:
        raise HomeAssistantUnavailable("gone")

    skill = house.core.modules.instance("core.skill.timers")
    assert isinstance(skill, TimersSkill)
    skill.ringing = away
    status, devices = await house.call("GET", "/api/admin/satellites")
    assert (status, devices["ringing"]) == (200, {})
