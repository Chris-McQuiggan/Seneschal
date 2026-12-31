"""`core.skill.timers`: ringing a timer in several rooms (docs/modules/skill-timers.md)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from typing import Any, cast

import pytest
from whenever import Instant

from seneschal.api import (
    DECLINED,
    Announced,
    AreaRef,
    CountFact,
    FloorRef,
    HomeAssistantError,
    HomeAssistantUnavailable,
    ListFact,
    Outcome,
    RequestContext,
    RoomFact,
    SatellitePlace,
    TextFact,
    TimerItem,
    TimersFact,
)
from seneschal.core.modules import NoAnnouncements, NoPlaces
from seneschal.modules.skill_timers import TimersSettings, TimersSkill, ringing
from tests.fakes.host import FakeHa, FakeHost

HALL = RequestContext(
    character_id="isabeau",
    language="en",
    text="",
    device_id="hall",
    satellite_id="assist_satellite.hall",
    area_id="hall",
)


class Places(NoPlaces):
    """A hall and a kitchen; a study and a loft upstairs, with a satellite each; and an attic with
    none on a floor of its own."""

    def __init__(self) -> None:
        #: When the quiet time of a room starts and ends, by area ID.
        self.quiet: dict[str, tuple[Instant, Instant]] = {}

    def areas(self) -> list[AreaRef]:
        floors = {"hall": None, "kitchen": None, "study": "up", "loft": "up", "attic": "roof"}
        also = {"kitchen": ("Scullery",)}
        return [
            AreaRef(id=n, name=n.capitalize(), aliases=also.get(n, ()), floor_id=f)
            for n, f in floors.items()
        ]

    def floors(self) -> list[FloorRef]:
        return [
            FloorRef(id="up", name="First floor", aliases=("Upstairs",)),
            FloorRef(id="roof", name="Roof"),
        ]

    def quiet_until(self, area_id: str | None, at: Instant | None = None) -> Instant | None:
        start, end = self.quiet.get(area_id or "", (Instant.MAX, Instant.MIN))
        return end if start <= (at or Instant.now()) < end else None

    def satellites(self) -> list[SatellitePlace]:
        return [
            SatellitePlace(device_id=n, entity_id=f"assist_satellite.{n}", name=n, area_id=n)
            for n in ("hall", "kitchen", "study", "loft")
        ]


class Speaking(NoAnnouncements):
    def __init__(self) -> None:
        self.said: list[tuple[str, Outcome]] = []

    async def say(self, entity_id: str, outcome: Outcome, *, urgent: bool = False) -> Announced:
        self.said.append((entity_id.removeprefix("assist_satellite."), outcome))
        return Announced(result="said")

    def rooms(self) -> list[str]:
        return [room for room, _ in self.said]


class House(FakeHa):
    """Home Assistant's timer lists, satellites and ringing switches."""

    def __init__(self) -> None:
        super().__init__()
        #: Satellites with a switch, which each has renamed.
        self.switches: dict[str, str] = {"hall": "off", "study": "off"}
        self.cannot = {"loft"}
        #: When each switch was turned last.
        self.turned: dict[str, Instant] = {}
        self.timers: dict[str, dict[str, Any]] = {}
        self.created = 0
        self.stuck: set[str] = set()

    async def command(self, type_: str, **payload: object) -> object:
        await super().command(type_, **payload)
        p: dict[str, Any] = payload
        match type_:
            case "get_states":
                return self._states()
            case "call_service":
                return self._service(p)
            case "assist_satellite/get_configuration":
                name = str(p["entity_id"]).replace("assist_satellite", "timer_list")
                return {"timer_list_entity_id": name}
            case "timer_list/item/list":
                return {"timers": [t for t in self.timers.values() if t["list"] == p["entity_id"]]}
            case "config/entity_registry/list_for_display":
                kinds = ("switch", "mute"), ("switch", "bell"), ("light", "led")
                rows = [{"ei": f"{k}.{r}_{n}", "di": r} for r in self.switches for k, n in kinds]
                return {"entities": rows}
            case "config/entity_registry/get":
                bell = str(p["entity_id"]).endswith("_bell")
                return {"original_name": "Timer ringing" if bell else "Mute"}
            case _:
                raise AssertionError(type_)

    def _states(self) -> object:
        satellites = [
            {
                "entity_id": f"assist_satellite.{s}",
                "state": "idle",
                "attributes": {"supported_features": 0 if s in self.cannot else 1},
            }
            for s in ("hall", "kitchen", "study", "loft")
        ]
        switches = [
            {
                "entity_id": f"switch.{s}_bell",
                "state": state,
                "last_changed": self.turned.get(s, Instant.MIN).format_iso(),
            }
            for s, state in self.switches.items()
        ]
        return [*satellites, *switches]

    def _service(self, p: dict[str, Any]) -> object:
        entity = str(p["target"]["entity_id"])
        if p["domain"] == "switch":
            assert entity.endswith("_bell")
            room = entity.removeprefix("switch.").removesuffix("_bell")
            if room not in self.stuck:
                self.turn(room, p["service"].removeprefix("turn_"))
            return None
        data = p["service_data"]
        if p["service"] == "cancel_timer":
            assert self.timers[data["timer_id"]]["list"] == entity
            self.finish(data["timer_id"], "cancelled")
            return None
        assert p["service"] == "create_timer"
        self.created += 1
        timer_id = f"t{self.created}"
        h, m, s = (int(v) for v in data["duration"].split(":"))
        self.start(timer_id, entity.removeprefix("timer_list."), h * 3600 + m * 60 + s, **data)
        found = {"timer_id": timer_id}
        return {"response": {entity: found}} if p["return_response"] else None

    def start(self, timer_id: str, room: str, seconds: float, name: str = "", **_: object) -> None:
        self.timers[timer_id] = {
            "timer_id": timer_id,
            "list": f"timer_list.{room}",
            "name": name or None,
            "status": "active",
            "created_duration": seconds,
            "finishes_at": Instant.now().add(seconds=seconds).format_iso(),
        }

    def turn(self, room: str, state: str, ago: float = 0) -> None:
        self.switches[room] = state
        self.turned[room] = Instant.now().subtract(seconds=ago)
        switch = f"switch.{room}_bell"
        for type_, payload, handler in list(self.followed):
            if type_ == "subscribe_entities" and switch in cast("list[str]", payload["entity_ids"]):
                handler({"c": {switch: {"+": {"s": state}}}})

    def send(self, type_: str, event: dict[str, object]) -> None:
        for followed, _payload, handler in list(self.followed):
            if followed == type_:
                handler(event)

    def finish(self, timer_id: str, status: str = "finished", ago: float = 0) -> None:
        """It stays on the list, as the last ones do."""
        timer = self.timers[timer_id]
        timer |= {"status": status, "ended_at": Instant.now().subtract(seconds=ago).format_iso()}
        event: dict[str, object] = {"type": "change", "event_type": "updated", "timer": timer}
        self.send("timer_list/item/subscribe", event)


@pytest.fixture
async def home(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[tuple[TimersSkill, House]]:
    monkeypatch.setattr(ringing, "REPEAT_S", 0.05)
    monkeypatch.setattr(ringing, "SWITCH_WAIT_S", 0.2)
    host = FakeHost()
    host.ha = ha = House()
    host.where = Places()
    host.speaking = Speaking()
    skill = TimersSkill(host, TimersSettings())
    yield skill, ha
    await skill.stop()


def said(skill: TimersSkill) -> Speaking:
    speaking = skill.host.announcements
    assert isinstance(speaking, Speaking)
    return speaking


async def until(what: Callable[[], object]) -> None:
    for _ in range(200):
        if what():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("not in time")


async def start(skill: TimersSkill, ha: House, **arguments: object) -> Outcome:
    outcome = await skill.run("core.timers.start", {"minutes": 10, **arguments}, HALL)
    if skill.ringing_now.watches:
        await until(lambda: any(t == "timer_list/item/subscribe" for t, _, _ in ha.followed))
        await asyncio.sleep(0.02)
    return outcome


def quiet(skill: TimersSkill, area_id: str, start: float, end: float) -> None:
    """Give a room a quiet time from one moment to another, in seconds from now."""
    places = skill.host.places
    assert isinstance(places, Places)
    now = Instant.now()
    places.quiet[area_id] = (now.add(seconds=start), now.add(seconds=end))


type Home = tuple[TimersSkill, House]


async def test_it_rings_in_the_other_room_until_stopped_there(home: Home) -> None:
    skill, ha = home
    outcome = await start(skill, ha, ring="study", name="pasta")
    assert outcome.key == "core.timer.started_ringing"
    assert outcome.facts["rings"] == ListFact(items=("Study",))
    assert outcome.facts["room"] == RoomFact(area_id="hall", name="Hall")
    assert not {"everywhere", "silent"} & set(outcome.facts)
    # On the requester's own list, although no room was named.
    assert ha.timers["t1"]["list"] == "timer_list.hall"

    ha.turn("hall", "on")  # its own satellite rings by itself
    ha.finish("t1")
    await until(lambda: ha.switches["study"] == "on")
    [(room, finished)] = said(skill).said
    assert (room, finished.key) == ("study", "core.timer.finished")
    assert finished.facts["name"] == TextFact(value="pasta")
    # The first state comes with the subscription.
    ha.send("subscribe_entities", {"a": {"switch.hall_bell": {"s": "on"}}})
    ha.turn("study", "off")
    await until(lambda: ha.switches["hall"] == "off")
    await until(lambda: ha.followed == [])
    assert said(skill).rooms() == ["study"]
    assert skill.ringing_now.watches == {}


async def test_asking_to_stop_silences_every_room(home: Home) -> None:
    skill, ha = home
    assert (await skill.run("core.timers.silence", {}, HALL)).key == DECLINED
    await start(skill, ha, room="kitchen", ring="study")
    assert (await skill.run("core.timers.silence", {}, HALL)).key == DECLINED  # still running
    ha.finish("t1")
    await until(lambda: ha.switches["study"] == "on")
    assert (await skill.run("core.timers.silence", {}, HALL)).key == "core.timer.silenced"
    await until(lambda: ha.switches["study"] == "off")
    assert (await skill.run("core.timers.silence", {}, HALL)).key == DECLINED


async def test_a_switch_whose_state_is_not_heard_of_is_still_turned_off(home: Home) -> None:
    skill, ha = home
    ha.stuck = {"study"}
    await start(skill, ha, ring="study")
    ha.finish("t1")
    turned = [("switch", "turn_on")]

    def calls() -> list[tuple[object, object]]:
        services = [p for t, p in ha.sent if t == "call_service"]
        return [(p["domain"], p["service"]) for p in services if p["domain"] == "switch"]

    await until(lambda: calls() == turned)
    await skill.run("core.timers.silence", {}, HALL)
    await until(lambda: calls() == [*turned, ("switch", "turn_off")])


async def test_without_a_switch_it_is_said_three_times(home: Home) -> None:
    skill, ha = home
    ha.switches = {}
    await start(skill, ha, ring="study")
    ha.finish("t1")
    await until(lambda: said(skill).rooms() == ["study"] * 3)
    await until(lambda: not skill.ringing_now.now)
    assert len(said(skill).said) == 3


async def test_without_a_switch_it_is_repeated_while_another_rings(home: Home) -> None:
    skill, ha = home
    await start(skill, ha, ring="kitchen")
    ha.finish("t1")
    await until(lambda: any(t == "subscribe_entities" for t, _, _ in ha.followed))
    ha.turn("hall", "on")
    await until(lambda: len(said(skill).said) > 4)
    ha.turn("hall", "off")
    await until(lambda: not skill.ringing_now.now)
    count = len(said(skill).said)
    await asyncio.sleep(0.15)
    assert len(said(skill).said) == count


async def test_everywhere_names_the_rooms_that_cannot(home: Home) -> None:
    skill, ha = home
    outcome = await start(skill, ha, ring="*")
    assert outcome.facts["rings"] == ListFact(items=("Kitchen", "Study"))
    assert outcome.facts["silent"] == ListFact(items=("Loft",))  # the attic has no satellite
    assert "everywhere" in outcome.facts
    ha.finish("t1")
    await until(lambda: {"kitchen", "study"} <= set(said(skill).rooms()))


async def test_a_room_that_cannot_or_is_its_own(home: Home) -> None:
    skill, ha = home
    outcome = await start(skill, ha, ring="attic")
    assert outcome.key == "core.timer.started_ringing"
    assert outcome.facts["silent"] == ListFact(items=("Attic",))
    assert "rings" not in outcome.facts
    assert (await start(skill, ha, ring="hall")).key == "core.timer.started"
    assert skill.ringing_now.watches == {}


@pytest.mark.parametrize("status", ["cancelled", "removed", "old", "gone"])
async def test_nothing_rings_for_a_timer_that_did_not_just_finish(home: Home, status: str) -> None:
    skill, ha = home
    await start(skill, ha, ring="study")
    if status == "old":
        ha.finish("t1", ago=120)
    elif status == "cancelled":
        ha.finish("t1", "cancelled")
    elif status == "removed":
        gone = ha.timers.pop("t1")
        ha.send(
            "timer_list/item/subscribe",
            {"type": "change", "event_type": "removed", "timer": gone},
        )
    else:  # Home Assistant restarted, and forgot it
        ha.timers.clear()
        ha.send("timer_list/item/subscribe", {"type": "timers", "timers": []})
    await until(lambda: ha.followed == [])
    assert said(skill).said == []
    assert skill.ringing_now.watches == {}


async def test_one_that_finished_while_away_rings_from_the_list(home: Home) -> None:
    skill, ha = home
    await start(skill, ha, ring="study")
    ended = Instant.now().subtract(seconds=20).format_iso()
    rows = [ha.timers.pop("t1") | {"status": "finished", "ended_at": ended}]
    ha.send("timer_list/item/subscribe", {"type": "timers", "timers": rows})
    await until(lambda: said(skill).rooms() == ["study"])


async def test_a_list_that_cannot_be_read_is_tried_again(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    skill, ha = home
    monkeypatch.setattr(ringing, "CHECK_S", 0.01)
    await start(skill, ha, ring="study")
    ha.error = HomeAssistantError("not_found", "no such list")
    skill.ringing_now.watch(skill.ringing_now.watches["t1"])
    await until(lambda: ha.followed == [])
    ha.error = None
    await until(lambda: ha.followed != [])
    ha.finish("t1")
    await until(lambda: said(skill).rooms() == ["study"])


async def test_rooms_are_added_to_a_running_timer_and_taken_away(home: Home) -> None:
    skill, ha = home
    ha.start("own", "hall", 600, "Pasta")
    ha.start("other", "kitchen", 300)

    async def ring(**arguments: object) -> Outcome:
        return await skill.run("core.timers.ring", arguments, HALL)

    outcome = await ring(ring="study")  # the only one on the requester's own list
    assert outcome.key == "core.timer.ringing_changed"
    assert outcome.facts == {"rings": ListFact(items=("Study",)), "name": TextFact(value="Pasta")}
    outcome = await ring(ring="kitchen", name="pasta")
    assert outcome.facts["rings"] == ListFact(items=("Study", "Kitchen"))
    assert set(skill.ringing_now.watches) == {"own"}
    outcome = await ring(ring="study", change="remove")
    assert outcome.facts["rings"] == ListFact(items=("Kitchen",))
    assert "everywhere" in (await ring(ring="*")).facts
    outcome = await ring(change="only")
    assert "rings" not in outcome.facts
    assert skill.ringing_now.watches == {}

    outcome = await ring(ring="study", name="egg")
    assert outcome.key == "core.timer.not_found"
    assert outcome.facts == {
        "name": TextFact(value="egg"),
        "timers": TimersFact(
            items=(
                TimerItem(name="Pasta", length_ms=600_000, left_ms=600_000),
                TimerItem(length_ms=300_000, left_ms=300_000, room="Kitchen"),
            )
        ),
    }
    ha.timers.clear()
    assert (await ring(ring="study")).facts == {}


async def test_it_asks_which_timer(home: Home) -> None:
    skill, ha = home
    ha.start("a", "hall", 600, "pasta")
    ha.start("b", "hall", 300)
    outcome = await skill.run("core.timers.ring", {"ring": "study"}, HALL)
    assert outcome.key == "core.timer.which"
    told = outcome.facts["timers"]
    assert isinstance(told, TimersFact)
    assert [(t.name, t.length_ms) for t in told.items] == [(None, 300_000), ("pasta", 600_000)]
    assert outcome.ask is not None
    choices = outcome.ask.choices
    assert (choices["pasta timer"], choices["5 minute timer"]) == ("a", "b")
    assert (choices["first"], choices["second"], choices["both"]) == ("b", "a", "b,a")
    assert "Hall" not in choices  # both are there
    outcome = await skill.run("core.timers.ring", {"ring": "study", "timer": "b"}, HALL)
    assert outcome.key == "core.timer.ringing_changed"
    assert set(skill.ringing_now.watches) == {"b"}
    # Two that nothing tells apart: one of them, or both.
    ha.start("a", "hall", 300)
    outcome = await skill.run("core.timers.ring", {"ring": "kitchen"}, HALL)
    assert outcome.key == "core.timer.which_alike"
    assert outcome.ask is not None
    both = outcome.ask.choices["both"]
    outcome = await skill.run("core.timers.ring", {"ring": "kitchen", "timer": both}, HALL)
    assert outcome.key == "core.timer.ringing_changed"
    assert "name" not in outcome.facts
    rings = {t: set(w.rings) for t, w in skill.ringing_now.watches.items()}
    assert rings == {"a": {"kitchen"}, "b": {"study", "kitchen"}}


async def test_the_house_is_searched_when_the_requester_has_none(home: Home) -> None:
    skill, ha = home
    ha.start("b", "kitchen", 300)
    assert (
        await skill.run("core.timers.ring", {"ring": "study"}, HALL)
    ).key == "core.timer.ringing_changed"
    ha.start("c", "loft", 300)
    outcome = await skill.run("core.timers.ring", {"ring": "study"}, HALL)
    assert outcome.ask is not None
    choices = outcome.ask.choices
    assert {w: t for w, t in choices.items() if w[0].isupper()} == {
        "Kitchen": "b",
        "Kitchen timer": "b",
        "Scullery": "b",
        "Scullery timer": "b",
        "Loft": "c",
        "Loft timer": "c",
    }
    assert not any("minute" in way for way in choices)  # both are five minutes long


async def test_it_rings_in_two_rooms_at_once(home: Home) -> None:
    skill, ha = home
    outcome = await start(skill, ha, ring="study", also="kitchen")
    assert outcome.facts["rings"] == ListFact(items=("Study", "Kitchen"))
    ha.finish("t1")
    await until(lambda: {"kitchen", "study"} <= set(said(skill).rooms()))
    # One of them is where it runs, or both are the same.
    outcome = await start(skill, ha, ring="hall", also="study")
    assert outcome.facts["rings"] == ListFact(items=("Study",))
    outcome = await start(skill, ha, ring="study", also="study")
    assert outcome.facts["rings"] == ListFact(items=("Study",))


async def test_here_is_where_it_was_said(home: Home) -> None:
    skill, ha = home
    outcome = await start(skill, ha, room="kitchen", ring="here")
    assert outcome.key == "core.timer.started_ringing"
    assert ha.timers["t1"]["list"] == "timer_list.kitchen"
    assert outcome.facts["rings"] == ListFact(items=("Hall",))
    ha.start("own", "hall", 60, "egg")

    async def ring(**arguments: object) -> Outcome:
        return await skill.run("core.timers.ring", arguments, HALL)

    # Its own satellite rings by itself.
    outcome = await ring(ring="here", name="egg")
    assert (outcome.key, outcome.facts) == (
        "core.timer.rings_here",
        {"name": TextFact(value="egg")},
    )
    assert set(skill.ringing_now.watches) == {"t1"}


async def test_only_here_ends_the_rest(home: Home) -> None:
    skill, ha = home
    ha.start("t", "kitchen", 600)

    async def ring(text: str, **arguments: object) -> list[str]:
        context = HALL.model_copy(update={"text": text})
        outcome = await skill.run("core.timers.ring", arguments, context)
        assert outcome.key == "core.timer.ringing_changed"
        rings = outcome.facts.get("rings", ListFact(items=()))
        assert isinstance(rings, ListFact)
        return list(rings.items)

    assert await ring("ring it in the study", ring="study") == ["Study"]
    assert await ring("ring it here too", ring="here") == ["Study", "Hall"]
    assert await ring("just ring it here as well", ring="here") == ["Study", "Hall"]
    assert await ring("just ring it here", ring="here") == ["Hall"]
    await ring("ring it in the study", ring="study")
    assert await ring("only ring it here", ring="here", change="only") == ["Hall"]
    assert await ring("don't ring it here", ring="here", change="remove") == []


async def test_it_rings_on_a_floor(home: Home) -> None:
    skill, ha = home
    outcome = await start(skill, ha, floor="up")
    assert outcome.facts["rings"] == ListFact(items=("Study",))
    assert outcome.facts["silent"] == ListFact(items=("Loft",))
    assert "everywhere" not in outcome.facts
    # Said as a word that a home may call a floor by, or not.
    outcome = await start(skill, ha, storey="upstairs")
    assert outcome.facts["rings"] == ListFact(items=("Study",))
    count = len(ha.timers)
    assert (await start(skill, ha, storey="downstairs")).key == "core.room.unknown"
    outcome = await skill.run("core.timers.ring", {"storey": "downstairs"}, HALL)
    assert outcome.key == "core.room.unknown"
    assert len(ha.timers) == count
    # One with nothing on it that could ring.
    outcome = await start(skill, ha, floor="roof")
    assert outcome.key == "core.timer.started_ringing"
    assert outcome.facts["silent"] == ListFact(items=("Roof",))
    assert "rings" not in outcome.facts


async def test_everywhere_leaves_out_a_room_in_its_quiet_time(home: Home) -> None:
    skill, ha = home
    quiet(skill, "study", -60, 3600)
    outcome = await start(skill, ha, ring="*")  # for ten minutes
    assert outcome.facts["rings"] == ListFact(items=("Kitchen",))
    assert outcome.facts["everywhere"] == CountFact(value=1)
    assert outcome.facts["silent"] == ListFact(items=("Loft", "Study"))
    ha.finish("t1")
    await until(lambda: said(skill).rooms()[1:] == ["kitchen"])  # it has no switch
    assert "study" not in said(skill).rooms()


async def test_a_quiet_time_counts_when_it_finishes(home: Home) -> None:
    skill, ha = home
    quiet(skill, "study", -60, 300)
    outcome = await start(skill, ha, ring="*")  # for ten minutes: it is over by then
    assert outcome.facts["rings"] == ListFact(items=("Kitchen", "Study"))
    quiet(skill, "study", 300, 3600)
    outcome = await start(skill, ha, ring="*")
    assert outcome.facts["rings"] == ListFact(items=("Kitchen",))
    # It was made longer or shorter since: what counts is when it finishes.
    ha.finish("t2")
    await until(lambda: "study" in said(skill).rooms())


async def test_a_room_that_is_named_rings_in_its_quiet_time(home: Home) -> None:
    skill, ha = home
    quiet(skill, "study", -60, 3600)
    outcome = await start(skill, ha, ring="study")
    assert outcome.facts["rings"] == ListFact(items=("Study",))
    ha.finish("t1")
    await until(lambda: said(skill).rooms() == ["study"])
    # Also when it was among all of them before.
    outcome = await start(skill, ha, ring="*")
    assert outcome.facts["silent"] == ListFact(items=("Loft", "Study"))
    outcome = await skill.run("core.timers.ring", {"ring": "study"}, HALL)
    assert outcome.facts["rings"] == ListFact(items=("Kitchen", "Study"))
    outcome = await skill.run("core.timers.ring", {"ring": "*"}, HALL)
    assert outcome.facts["rings"] == ListFact(items=("Kitchen", "Study"))
    said(skill).said.clear()
    ha.finish("t2")
    await until(lambda: "study" in said(skill).rooms())


async def test_a_timer_is_called_by_its_name_its_length_or_its_room(home: Home) -> None:
    skill, ha = home
    ha.start("egg", "hall", 300, "egg")
    ha.start("ten", "hall", 600)
    ha.start("long", "kitchen", 5400)

    async def called(name: str) -> object:
        skill.ringing_now.watches.clear()
        outcome = await skill.run("core.timers.ring", {"ring": "study", "name": name}, HALL)
        if outcome.key == "core.timer.ringing_changed":
            [timer] = skill.ringing_now.watches
            return timer
        return outcome.key

    assert await called("Egg") == "egg"
    assert await called("ten minute") == "ten"
    assert await called("10 minutes") == "ten"
    assert await called("90 minute") == "long"
    assert await called("Kitchen") == await called("scullery") == "long"
    assert await called("hall") == "core.timer.which"
    assert await called("pasta") == "core.timer.not_found"


async def test_one_of_two_that_ring_is_silenced_by_its_name(home: Home) -> None:
    skill, ha = home
    ha.switches["kitchen"] = "off"
    await start(skill, ha, ring="study", name="Pasta")
    await start(skill, ha, ring="kitchen", name="egg")
    ha.finish("t1")
    ha.finish("t2")
    await until(lambda: ha.switches == {"hall": "off", "kitchen": "on", "study": "on"})

    async def silence(**arguments: object) -> str:
        return (await skill.run("core.timers.silence", arguments, HALL)).key

    assert await silence(name="rice") == DECLINED
    assert await silence(name="pasta") == "core.timer.silenced"
    await until(lambda: ha.switches["study"] == "off")
    assert ha.switches["kitchen"] == "on"
    assert await silence() == "core.timer.silenced"
    await until(lambda: ha.switches["kitchen"] == "off")


async def test_when_it_is_done_may_be_about_something_else(home: Home) -> None:
    skill, ha = home
    asked = {"ring": "here", "it": "yes"}
    assert (await skill.run("core.timers.ring", asked, HALL)).key == DECLINED
    ha.start("t", "kitchen", 600)
    outcome = await skill.run("core.timers.ring", asked, HALL)
    assert outcome.facts == {"rings": ListFact(items=("Hall",))}


async def test_home_assistant_away(home: Home) -> None:
    skill, ha = home
    ha.error = HomeAssistantUnavailable("gone")
    assert (
        await skill.run("core.timers.ring", {"ring": "study"}, HALL)
    ).key == "core.ha.unavailable"


async def test_what_each_satellite_can_do(home: Home) -> None:
    skill, _ha = home
    can = {"hall": "rings", "kitchen": "speaks", "study": "rings", "loft": "no"}
    assert await skill.ringing() == can


# Its own satellite, which rings by itself.


def told(skill: TimersSkill) -> list[str]:
    """What Home Assistant's own agent was asked."""
    host = skill.host
    assert isinstance(host, FakeHost)
    return host.delegated


async def cancel(skill: TimersSkill, **arguments: object) -> str:
    return (await skill.run("core.timers.cancel", arguments, HALL)).key


async def test_stop_is_for_a_satellite_that_rings_first(home: Home) -> None:
    skill, ha = home
    ha.start("done", "hall", 600, "pasta")
    ha.start("runs", "hall", 300)
    ha.finish("done", ago=300)
    ha.turn("hall", "on", ago=300)
    assert await cancel(skill) == "core.timer.silenced"
    assert ha.switches["hall"] == "off"
    # Its wake word may have done that, before "stop the timer" was said.
    assert await cancel(skill, name="pasta") == "core.timer.silenced"
    assert told(skill) == []
    ha.turn("hall", "off", ago=60)
    assert await cancel(skill, name="pasta") == "core.timer.over"
    assert await cancel(skill) == "core.ha.done.timer_cancelled"
    assert ha.timers["runs"]["status"] == "cancelled"


async def test_a_satellite_that_does_not_tell_whether_it_rings(home: Home) -> None:
    skill, ha = home
    ha.start("done", "hall", 600)
    ha.start("runs", "hall", 300)
    ha.finish("done", ago=5)
    for switches in ({}, {"hall": "off"}):
        ha.switches = switches
        # It rang just now, so it is that which is meant.
        assert await cancel(skill) == "core.timer.silenced"
    ha.finish("done", ago=90)
    assert await cancel(skill) == "core.ha.done.timer_cancelled"
    assert ha.timers["runs"]["status"] == "cancelled"
    ha.timers.pop("runs")
    assert await cancel(skill) == "core.timer.over"


async def test_whether_it_rings_cannot_be_asked(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    skill, ha = home
    [satellite] = [s for s in skill.host.places.satellites() if s.device_id == "hall"]
    ha.turn("hall", "on")

    def refuse() -> object:
        raise HomeAssistantError("unauthorized", "not yours")

    with monkeypatch.context() as patched:
        patched.setattr(ha, "_states", refuse)
        assert not await skill.ringing_now.hush(satellite)
    with monkeypatch.context() as patched:
        patched.setattr(ha, "_states", list[object])
        assert not await skill.ringing_now.hush(satellite)
    assert await skill.ringing_now.hush(satellite)


async def test_one_that_is_started_again_rings_where_it_did(home: Home) -> None:
    skill, ha = home

    async def ask(tool: str, **arguments: object) -> str:
        after = HALL.model_copy(update={"after": last[-1]})
        last.append((await skill.run(f"core.timers.{tool}", arguments, after)).key)
        return last[-1]

    def rings() -> dict[str, list[str]]:
        return {t: list(w.rings) for t, w in skill.ringing_now.watches.items()}

    last = [(await start(skill, ha, ring="study", name="pasta")).key]
    assert rings() == {"t1": ["study"]}
    # For another length, after it was cancelled, and once it has rung.
    assert await ask("change", way="to", minutes=15, it="it") == "core.timer.started_ringing"
    assert rings() == {"t2": ["study"]}
    assert (ha.timers["t2"]["name"], ha.timers["t2"]["created_duration"]) == ("pasta", 900)
    assert await ask("cancel", it="it") == "core.ha.done.timer_cancelled"
    await until(lambda: rings() == {})
    assert await ask("cancel", it="undo") == "core.timer.started_ringing"
    assert rings() == {"t3": ["study"]}
    ha.finish("t3")
    await until(lambda: rings() == {})
    assert await ask("change", way="add", minutes=5) == "core.timer.started_ringing"
    assert rings() == {"t4": ["study"]}


async def test_only_the_last_that_rang_are_remembered(home: Home) -> None:
    skill, ha = home
    for _ in range(ringing.KEPT + 2):
        await start(skill, ha, ring="kitchen")
        ha.finish(f"t{ha.created}")
        await until(lambda: skill.ringing_now.watches == {})
        await skill.run("core.timers.silence", {}, HALL)
    kept = [n for n in range(1, ha.created + 1) if skill.ringing_now.where(f"t{n}") is not None]
    assert kept == list(range(3, ringing.KEPT + 3))
