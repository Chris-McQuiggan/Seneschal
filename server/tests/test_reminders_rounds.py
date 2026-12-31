"""Alarms and reminders at their time: what rings where, what is said, and what was missed."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import pytest
from whenever import Instant, ZonedDateTime

from seneschal.api import (
    Announced,
    Carried,
    HomeAssistantError,
    HomeAssistantUnavailable,
    Outcome,
)
from seneschal.api.outcome import TextFact
from seneschal.modules.skill_reminders.entries import Entry, Kind
from seneschal.modules.skill_reminders.rounds import Rounds
from tests.fakes.host import FakeHa, FakeHost
from tests.fakes.house import Places

ZONE = "Europe/London"
SEVEN = ZonedDateTime(2027, 1, 7, 7, tz=ZONE)


def _time(written: str) -> str:
    at = Instant.parse_iso(written).to_tz(ZONE)  # pyright: ignore[reportUnknownMemberType]
    return at.time().format_iso()


class TimersHa(FakeHa):
    """A Home Assistant whose satellites have timer lists; those in `without` have none."""

    def __init__(self, clock: Clock) -> None:
        super().__init__()
        self.clock = clock
        self.without: set[str] = set()
        self.timers: dict[str, list[dict[str, Any]]] = {}

    async def command(self, type_: str, **payload: Any) -> object:
        if self.error:
            raise self.error
        if type_ == "assist_satellite/get_configuration":
            name = payload["entity_id"].partition(".")[2]
            return {} if name in self.without else {"timer_list_entity_id": f"timer_list.{name}"}
        if type_ == "timer_list/item/list":
            return {"timers": self.timers.get(payload["entity_id"], [])}
        assert (type_, payload["domain"]) == ("call_service", "timer_list")
        entity, data = payload["target"]["entity_id"], payload["service_data"]
        if payload["service"] == "cancel_timer":
            rows = self.timers[entity]
            if data["timer_id"] not in [row["timer_id"] for row in rows]:
                raise HomeAssistantError("home_assistant_error", "No such timer.")
            rows[:] = [row for row in rows if row["timer_id"] != data["timer_id"]]
            return None
        assert payload["service"] == "create_timer"
        hours, minutes, seconds = map(int, data["duration"].split(":"))
        ends = self.clock.now().add(hours=hours, minutes=minutes, seconds=seconds)
        rows = self.timers.setdefault(entity, [])
        timer = f"t{len(rows)}"
        rows.append({"timer_id": timer, "name": data["name"], "finishes_at": ends.format_iso()})
        return {"response": {entity: {"timer_id": timer}}}

    def rings(self) -> dict[str, list[tuple[str, str]]]:
        """Each list's timers, by name and when they ring."""
        return {
            entity.partition(".")[2]: [(row["name"], _time(row["finishes_at"])) for row in rows]
            for entity, rows in self.timers.items()
        }


class Clock:
    def __init__(self, at: ZonedDateTime) -> None:
        self.at = at

    def now(self) -> Instant:
        return self.at.to_instant()


class Voices:
    def __init__(self) -> None:
        self.said: list[tuple[str, str, dict[str, str]]] = []
        self.busy: set[str] = set()

    async def say(self, entity_id: str, outcome: Outcome, *, urgent: bool = False) -> Announced:
        name = entity_id.partition(".")[2]
        if name in self.busy:
            return Announced(result="failed")
        facts = {k: v.value for k, v in outcome.facts.items() if isinstance(v, TextFact)}
        self.said.append((name, outcome.key.removeprefix("core.reminders."), facts))
        return Announced(result="said")

    async def ask(self, entity_id: str, outcome: Outcome) -> Announced:
        raise NotImplementedError


class Page:
    def __init__(self, *entries: Entry) -> None:
        self.zone = ZONE
        self.entries: tuple[Entry, ...] | None = entries
        self.changed = asyncio.Event()

    @property
    def here(self) -> bool:
        return self.entries is not None


class Night:
    """The rounds, and a clock that a test moves."""

    def __init__(self, *entries: Entry, now: ZonedDateTime, noted: str = "", **more: Any) -> None:
        self.clock = Clock(now)
        self.host = FakeHost()
        self.ha = TimersHa(self.clock)
        self.places, self.voices = Places(), Voices()
        self.host.ha, self.host.where, self.host.speaking = self.ha, self.places, self.voices
        self.host.noted = noted
        self.page = Page(*entries)
        self.rounds = Rounds(self.host, self.page, now=self.clock.now, **more)

    async def until(self, at: ZonedDateTime) -> None:
        """Go on until a time, waking when the rounds ask for it."""
        while True:
            wait = await self.rounds.step()
            await self.rounds.settle()
            left = (at - self.clock.at).total("seconds")
            if left <= 0:
                return
            self.clock.at = self.clock.at.add(seconds=min(wait, left))

    def again(self, *entries: Entry, at: ZonedDateTime) -> Night:
        """Seneschal started again later, with the same Home Assistant."""
        new = Night(*(entries or self.page.entries or ()), now=at, noted=self.host.noted)
        new.ha.timers = self.ha.timers
        return new


def alarm(at: ZonedDateTime = SEVEN, *rooms: str, text: str = "", **more: Any) -> Entry:
    return Entry(Kind.ALARM, at, text, rooms=rooms or ("study",), uid="a", **more)


def reminder(
    at: ZonedDateTime = SEVEN, *rooms: str, text: str = "take the bins out", **more: Any
) -> Entry:
    return Entry(Kind.REMINDER, at, text, rooms=rooms, uid="r", **more)


async def test_an_alarm_rings_at_its_time() -> None:
    night = Night(alarm(text="School"), now=SEVEN.subtract(hours=9))
    await night.until(SEVEN.subtract(minutes=2))
    assert night.ha.timers == {}
    await night.until(SEVEN.add(minutes=20))
    # On the satellite of its room, once.
    assert night.ha.rings() == {"study": [("School alarm", "07:00:00")]}
    assert night.voices.said == []


async def test_an_alarm_for_several_rooms_and_for_all() -> None:
    night = Night(alarm(SEVEN, "study", "kitchen"), now=SEVEN.subtract(minutes=5))
    await night.until(SEVEN)
    assert night.ha.rings() == {k: [("alarm", "07:00:00")] for k in ("study", "kitchen")}
    whole = Entry(Kind.ALARM, SEVEN, uid="a")
    night = Night(whole, now=SEVEN.subtract(minutes=5))
    await night.until(SEVEN)
    assert set(night.ha.rings()) == {"hall", "kitchen", "study"}
    # A place that is no room is not the whole home.
    night = Night(Entry(Kind.ALARM, SEVEN, uid="a", unknown=("Moon",)), now=SEVEN)
    night.rounds.done = SEVEN.subtract(minutes=1).to_instant()
    await night.until(SEVEN)
    assert night.ha.rings() == {}
    assert "7 am" in night.rounds.problem


async def test_another_satellite_of_the_room_when_the_first_cannot() -> None:
    night = Night(alarm(SEVEN, "kitchen"), now=SEVEN.subtract(minutes=5))
    night.ha.without = {"kitchen"}
    await night.until(SEVEN)
    assert set(night.ha.rings()) == {"oven"}
    night.ha.without = {"kitchen", "oven"}
    night.page.entries = (alarm(SEVEN.add(hours=1), "kitchen"),)
    await night.until(SEVEN.add(hours=1))
    assert "8 am" in night.rounds.problem


async def test_an_alarm_that_home_assistant_lost_is_set_again() -> None:
    night = Night(alarm(), now=SEVEN.subtract(minutes=5))
    await night.until(SEVEN.subtract(seconds=40))
    night.ha.timers.clear()
    await night.until(SEVEN)
    assert night.ha.rings() == {"study": [("alarm", "07:00:00")]}


async def test_an_alarm_that_somebody_cancelled_stays_off() -> None:
    night = Night(alarm(), now=SEVEN.subtract(minutes=5))
    await night.until(SEVEN.subtract(seconds=40))
    night.ha.timers["timer_list.study"][0]["status"] = "cancelled"
    await night.until(SEVEN.add(minutes=5))
    assert len(night.ha.timers["timer_list.study"]) == 1


async def test_an_alarm_that_is_taken_out_in_its_last_minute() -> None:
    kept = replace(alarm(SEVEN, "kitchen", text="School"), uid="b")
    night = Night(alarm(SEVEN, "study", "hall"), kept, now=SEVEN.subtract(minutes=5))
    await night.until(SEVEN.subtract(seconds=40))
    assert set(night.ha.rings()) == {"study", "hall", "kitchen"}
    # One of them is not there any more, which is as well.
    night.ha.timers["timer_list.hall"].clear()
    night.page.entries = (kept,)
    # Home Assistant is away for a moment.
    night.ha.error = HomeAssistantUnavailable()
    await night.rounds.step()
    night.ha.error = None
    await night.until(SEVEN)
    assert night.ha.rings() == {"study": [], "hall": [], "kitchen": [("School alarm", "07:00:00")]}


async def test_an_alarm_that_is_moved_in_its_last_minute() -> None:
    night = Night(alarm(), now=SEVEN.subtract(minutes=5))
    await night.until(SEVEN.subtract(seconds=40))
    night.page.entries = (alarm(SEVEN.add(minutes=10)),)
    await night.until(SEVEN.add(minutes=10))
    assert night.ha.rings() == {"study": [("alarm", "07:10:00")]}


async def test_a_restart_in_the_last_minute_rings_once() -> None:
    night = Night(alarm(), now=SEVEN.subtract(minutes=5))
    await night.until(SEVEN.subtract(seconds=40))
    later = night.again(at=SEVEN.subtract(seconds=20))
    await later.until(SEVEN.add(minutes=5))
    assert later.ha.rings() == {"study": [("alarm", "07:00:00")]}


@pytest.mark.parametrize(("late", "rings"), [(5, True), (14, True), (16, False)])
async def test_an_alarm_that_was_missed(late: int, rings: bool) -> None:
    asleep = SEVEN.subtract(hours=1).to_instant().format_iso()
    night = Night(alarm(), now=SEVEN.add(minutes=late), noted=asleep)
    await night.until(night.clock.at.add(minutes=3))
    names = [name for rows in night.ha.rings().values() for name, _ in rows]
    assert names == (["alarm for 7 am"] if rings else [])


async def test_a_reminder_is_said_twice_unless_somebody_answers() -> None:
    night = Night(reminder(SEVEN, "kitchen", person="Sam"), now=SEVEN.subtract(hours=1))
    await night.until(SEVEN)
    said = ("kitchen", "due", {"what": "take the bins out", "person": "Sam"})
    assert night.voices.said == [said]
    await night.until(SEVEN.add(minutes=30))
    assert night.voices.said == [said, said]
    night = Night(reminder(SEVEN, "kitchen"), now=SEVEN.subtract(hours=1))
    await night.until(SEVEN.add(seconds=30))
    assert night.rounds.answer("hall") is None
    answered = night.rounds.answer("kitchen")
    assert answered is not None
    assert answered.entry.text == "take the bins out"
    await night.until(SEVEN.add(minutes=30))
    assert len(night.voices.said) == 1


async def test_a_reminder_may_be_said_once_only() -> None:
    night = Night(reminder(), now=SEVEN.subtract(minutes=1), say_again_s=0)
    await night.until(SEVEN.add(minutes=30))
    assert sorted(name for name, *_ in night.voices.said) == ["hall", "kitchen", "study"]


async def test_quiet_rooms_hear_only_what_names_them() -> None:
    night = Night(reminder(), now=SEVEN.subtract(minutes=1), say_again_s=0)
    night.places.quiet = {"study": SEVEN.add(hours=1).to_instant()}
    await night.until(SEVEN)
    assert sorted(name for name, *_ in night.voices.said) == ["hall", "kitchen"]
    night = Night(reminder(SEVEN, "study"), now=SEVEN.subtract(minutes=1), say_again_s=0)
    night.places.quiet = {"study": SEVEN.add(hours=1).to_instant()}
    await night.until(SEVEN)
    assert [name for name, *_ in night.voices.said] == ["study"]


async def test_the_other_satellite_says_it_when_the_first_cannot() -> None:
    night = Night(reminder(SEVEN, "kitchen"), now=SEVEN.subtract(minutes=1), say_again_s=0)
    night.voices.busy = {"kitchen"}
    await night.until(SEVEN)
    assert [name for name, *_ in night.voices.said] == ["oven"]


@pytest.mark.parametrize(("late", "key"), [(1, "due"), (30, "late"), (59, "late"), (61, None)])
async def test_a_reminder_that_was_missed(late: int, key: str | None) -> None:
    asleep = SEVEN.subtract(hours=1).to_instant().format_iso()
    night = Night(reminder(SEVEN, "hall"), now=SEVEN.add(minutes=late), noted=asleep, say_again_s=0)
    await night.until(night.clock.at)
    assert [said for _, said, _ in night.voices.said] == ([key] if key else [])
    if key == "late":
        assert night.voices.said[0][2]["when"] == "7 am"


async def test_nothing_is_said_twice_over_a_restart() -> None:
    night = Night(reminder(SEVEN, "hall"), now=SEVEN.subtract(minutes=1))
    await night.until(SEVEN)
    later = night.again(at=SEVEN.add(seconds=20))
    await later.until(SEVEN.add(hours=2))
    assert later.voices.said == []


async def test_what_is_new_and_for_the_past_is_left() -> None:
    night = Night(now=SEVEN)
    await night.until(SEVEN.add(minutes=5))
    night.page.entries = (reminder(SEVEN.add(minutes=1), "hall"),)
    await night.until(SEVEN.add(minutes=10))
    assert night.voices.said == []


async def test_nothing_is_lost_while_the_calendar_is_away() -> None:
    entry = reminder(SEVEN, "hall")
    night = Night(entry, now=SEVEN.subtract(minutes=10), say_again_s=0)
    await night.until(SEVEN.subtract(minutes=5))
    night.page.entries = None
    await night.until(SEVEN.add(minutes=10))
    assert night.voices.said == []
    night.page.entries = (entry,)
    await night.until(SEVEN.add(minutes=11))
    assert [said for _, said, _ in night.voices.said] == ["late"]


async def test_a_whole_day_has_no_time_to_be_said_at() -> None:
    night = Night(reminder(SEVEN, "hall", all_day=True), now=SEVEN.subtract(minutes=1))
    await night.until(SEVEN.add(minutes=5))
    assert night.voices.said == []


async def test_a_list_that_fails_is_tried_until_it_is_time() -> None:
    night = Night(alarm(), now=SEVEN.subtract(seconds=50))
    night.ha.error = HomeAssistantError("failed", "no")
    await night.rounds.step()
    assert night.rounds.problem
    night.ha.error = None
    await night.until(SEVEN)
    assert night.ha.rings() == {"study": [("alarm", "07:00:00")]}
    assert night.rounds.problem == ""


async def test_it_wakes_when_the_calendar_changes() -> None:
    night = Night(now=SEVEN)
    going = asyncio.create_task(night.rounds.go())
    await asyncio.sleep(0.01)
    night.page.entries = (alarm(SEVEN.add(seconds=30)),)
    night.page.changed.set()
    await asyncio.sleep(0.01)
    going.cancel()
    assert night.ha.rings() == {"study": [("alarm", "07:00:30")]}


# Requests for later.


def later(
    text: str = "Turn off the lights", *rooms: str, at: ZonedDateTime = SEVEN, **more: Any
) -> Entry:
    return Entry(Kind.LATER, at, text, character="isabeau", rooms=rooms, uid=text, **more)


async def test_a_request_is_carried_out_in_its_room() -> None:
    night = Night(later("Turn off the lights", "kitchen", "attic"), now=SEVEN.add(minutes=-5))
    await night.until(SEVEN.add(seconds=-1))
    assert night.host.asking.carried == []
    await night.until(SEVEN.add(minutes=5))
    assert night.host.asking.carried == [
        ("Turn off the lights", "isabeau", "kitchen", "kitchen"),
        ("Turn off the lights", "isabeau", None, "attic"),
    ]
    assert night.voices.said == []  # it worked, which can be seen
    again = night.again(at=SEVEN.add(minutes=6))
    await again.until(SEVEN.add(minutes=7))
    assert again.host.asking.carried == []


async def test_an_answer_is_said_and_so_is_what_did_not_work() -> None:
    night = Night(
        later("What's the time", "hall"),
        later("Fly", "study"),
        later("Play it", "kitchen"),
        now=SEVEN.add(minutes=-5),
    )
    night.voices.busy = {"kitchen"}  # the other satellite there says it
    asks = Outcome(key="core.music.which", continue_conversation=True)
    night.host.asking.done = {
        "What's the time": (Carried(outcome=Outcome(key="core.clock.time"), reads=True),),
        "Fly": (
            Carried(outcome=Outcome(key="core.ha.done")),
            Carried(outcome=Outcome(key="core.ha.no_match", severity="warning")),
        ),
        # Nobody hears a question back.
        "Play it": (Carried(outcome=asks, reads=True),),
    }
    await night.until(SEVEN)
    assert sorted(night.voices.said) == [
        ("hall", "core.clock.time", {}),
        ("oven", "core.later.not_done", {"what": "play it", "when": "7 am"}),
        ("study", "core.later.not_done", {"what": "fly", "when": "7 am"}),
    ]


async def test_a_request_for_the_whole_home_is_done_once() -> None:
    night = Night(later(), later("Lock up", unknown=("Shed",)), now=SEVEN.add(minutes=-5))
    night.places.quiet = {"study": SEVEN.add(hours=1).to_instant()}
    failed = Carried(outcome=Outcome(key="core.error.internal", severity="error"))
    night.host.asking.done = {"Turn off the lights": (failed,)}
    await night.until(SEVEN)
    assert night.host.asking.carried == [("Turn off the lights", "isabeau", None, None)]
    assert sorted(name for name, *_ in night.voices.said) == ["hall", "kitchen"]


@pytest.mark.parametrize(("minutes", "said"), [(5, ["core.later.not_done.late"]), (90, [])])
async def test_a_request_that_was_missed_is_not_done_late(minutes: int, said: list[str]) -> None:
    noted = SEVEN.add(minutes=-5).to_instant().format_iso()
    late = SEVEN.add(minutes=minutes)
    night = Night(later("Lock up", "hall"), now=late, noted=noted)
    await night.until(late.add(minutes=1))
    assert night.host.asking.carried == []
    assert [key for _, key, _ in night.voices.said] == said


async def test_a_request_that_breaks_is_said_to_have_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    night = Night(later("Lock up", "hall"), now=SEVEN.add(minutes=-1))

    async def broken(*_: object) -> None:
        raise RuntimeError

    monkeypatch.setattr(night.host.asking, "carry_out", broken)
    await night.until(SEVEN)
    assert [key for _, key, _ in night.voices.said] == ["core.later.not_done"]
