"""Alarms and reminders on displays: what each one is sent, and what somebody does there."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, cast

import pytest
import seneschal_surface as surface
from seneschal_surface.client import Refused
from whenever import Instant, OffsetDateTime, ZonedDateTime

from seneschal.api import (
    DisplayClient,
    DisplayRefused,
    HomeAssistantError,
    KnownPerson,
    Message,
    Outcome,
    Rehearsal,
)
from seneschal.core.modules import NoDisplays
from seneschal.modules.skill_reminders import RemindersSettings, RemindersSkill
from tests.fakes.host import FakeHost
from tests.fakes.house import HALL, Places
from tests.test_admin_api import Api
from tests.test_reminders_rounds import Voices
from tests.test_reminders_skill import CALENDAR, NOON, ZONE, Calendar
from tests.test_surface import client, pair, wait_for
from tests.test_timers import house

__all__ = ["house"]


class Screen:
    """A display client, and what it was sent."""

    def __init__(
        self,
        instance: str,
        area: str | None = None,
        satellite: str | None = None,
        capabilities: tuple[str, ...] = ("display", "reminders"),
    ) -> None:
        self.instance, self.area_id, self.satellite_device_id = instance, area, satellite
        self.capabilities = capabilities
        self.connected = True
        self.sent: list[tuple[str, Any]] = []

    async def notify(self, method: str, message: Message) -> None:
        self.sent.append((method.removeprefix("reminders."), message))

    def last(self, method: str) -> Any:
        return next((m for name, m in reversed(self.sent) if name == method), None)

    @property
    def due(self) -> list[str]:
        """The reminders that it was sent last, each with its marks."""
        sent = self.last("due")
        return [
            " ".join([r.text.lower(), *(n for n in ("aloud", "quiet", "missed") if getattr(r, n))])
            for r in (sent.reminders if sent else ())
        ]

    @property
    def coming(self) -> list[str]:
        found: list[str] = []
        for r in self.last("coming").reminders:
            at = OffsetDateTime.parse_iso(r.at)
            when = f"{at.date().day_of_week().name[:3].title()} {at.time().format_iso()[:5]}"
            rooms = " in " + ", ".join(room.name for room in r.rooms) if r.rooms else ""
            who = f" for {r.person}" if r.person else ""
            days = " again" if r.repeats else ""
            found.append(f"{r.kind} {r.text.lower()}, {when}{rooms}{who}{days}")
        return found


class Wall(NoDisplays):
    def __init__(self) -> None:
        self.screens: list[Screen] = []
        self.asks: dict[str, Callable[[Any, Any], Awaitable[Message]]] = {}

    def clients(self) -> list[DisplayClient]:
        return cast("list[DisplayClient]", self.screens)

    def answer(self, method: str, model: Any, handler: Any) -> Callable[[], None]:
        self.asks[method] = handler
        return lambda: self.asks.pop(method, None) and None


class Told(Calendar):
    """A calendar that tells who follows it of each change."""

    async def command(self, type_: str, **payload: Any) -> object:
        answer = await super().command(type_, **payload)
        if type_.startswith("calendar/event/"):
            self.tell()
        return answer

    def tell(self) -> None:
        for type_, payload, handler in list(self.followed):
            if type_ == "calendar/event/subscribe":
                start, end = (Instant.parse_iso(_utc(str(payload[n]))) for n in ("start", "end"))
                rows = [r for r in self.rows if start <= _at(r) < end]
                handler({"events": rows})


def _utc(written: str) -> str:
    return OffsetDateTime.parse_iso(written).to_instant().format_iso()


def _at(row: dict[str, Any]) -> Instant:
    return OffsetDateTime.parse_iso(row["start"]).to_instant()


class Home:
    """The skill at work, with displays on the walls and a clock that a test moves."""

    def __init__(self, *screens: Screen, **settings: object) -> None:
        self.now = NOON
        self.host, self.ha, self.wall = FakeHost(), Told(), Wall()
        self.places, self.voices = Places(), Voices()
        self.host.ha, self.host.where, self.host.speaking = self.ha, self.places, self.voices
        self.host.screens, self.wall.screens = self.wall, list(screens)
        self.host.known = [KnownPerson(id="p1", name="Sam")]
        given = RemindersSettings.model_validate({"calendar": CALENDAR, **settings})
        self.skill = RemindersSkill(self.host, given, now=self.clock)

    def clock(self) -> Instant:
        return self.now.to_instant()

    async def settle(self) -> None:
        for _ in range(20):
            await asyncio.sleep(0)
        await self.skill.rounds.settle()
        await self.skill.boards.look()
        for _ in range(5):
            await asyncio.sleep(0)

    async def until(self, at: ZonedDateTime) -> None:
        self.now = at
        self.ha.tell()
        await self.settle()

    async def ask(self, screen: Screen, method: str, **what: Any) -> str:
        """What a request from a display comes to: "done", or why not."""
        models = {
            "answer": surface.ReminderAnswer,
            "add": surface.ReminderAdd,
            "change": surface.ReminderChange,
            "cancel": surface.ReminderCancel,
        }
        message = models[method].model_validate(what)
        result = await self.wall.asks[f"reminders.{method}"](screen, message)
        assert isinstance(result, surface.ReminderResult)
        assert result.done == (result.reason is None)
        await self.settle()
        return result.reason or "done"

    async def say(self, tool: str, **said: Any) -> str:
        about = HALL.model_copy(update={"timezone": ZONE})
        key = (await self.skill.run(f"core.{tool}", said, about)).key
        await self.settle()
        return key.removeprefix("core.")


_HOMES: list[Home] = []


@pytest.fixture(autouse=True)
async def _stop() -> AsyncIterator[None]:
    yield
    while _HOMES:
        await _HOMES.pop().skill.stop()


async def begin(*screens: Screen, **settings: object) -> Home:
    home = Home(*screens, **settings)
    _HOMES.append(home)
    await home.skill.start()
    await home.settle()
    return home


SIX = "2027-01-06T18:00"
AT_SIX = NOON.add(hours=6)


def id_of(screen: Screen, text: str) -> str:
    return next(r.id for r in screen.last("coming").reminders if r.text.lower() == text)


async def test_what_is_due_is_on_the_displays_of_its_room_until_it_is_answered() -> None:
    hall, kitchen, plain = Screen("hall", "hall"), Screen("k", satellite="kitchen"), Screen("p")
    plain.capabilities = ("display",)
    home = await begin(hall, kitchen, plain)
    assert await home.say("reminders.add", what="feed the cat", hour=6, half="pm") == (
        "reminders.set"
    )
    assert await home.say(
        "reminders.add", what="put the bins out", hour=6, half="pm", everyone=True
    ) == ("reminders.set")
    assert hall.due == kitchen.due == []
    await home.until(AT_SIX)
    assert sorted(hall.due) == ["feed the cat aloud", "put the bins out aloud"]
    assert kitchen.due == ["put the bins out aloud"]
    # By touch in one room, and it is gone from both.
    bins = kitchen.last("due").reminders[0].id
    assert await home.ask(kitchen, "answer", id=bins) == "done"
    assert (hall.due, kitchen.due) == (["feed the cat aloud"], [])
    assert bins in hall.last("due").answered
    # By voice, the other.
    home.skill.rounds.answer("hall")
    await home.settle()
    assert hall.due == []
    # Neither is said again.
    said = len(home.voices.said)
    await home.until(AT_SIX.add(minutes=5))
    assert len(home.voices.said) == said
    assert plain.sent == []


async def test_what_nobody_answered_stays_and_can_still_be_answered() -> None:
    hall = Screen("hall", "hall")
    home = await begin(hall)
    await home.ask(hall, "add", kind="reminder", text="feed the cat", at=SIX, rooms=["hall"])
    await home.until(AT_SIX)
    await home.until(AT_SIX.add(minutes=2))  # once more
    await home.until(AT_SIX.add(minutes=30))
    assert hall.due == ["feed the cat aloud missed"]
    # One that comes later is told of it too, and one that comes back is told nothing twice.
    second = Screen("second", "hall")
    home.wall.screens.append(second)
    before = len(hall.sent)
    await home.settle()
    assert second.due == hall.due
    assert len(hall.sent) == before
    assert await home.ask(second, "answer", id=hall.last("due").reminders[0].id) == "done"
    assert hall.due == []
    # It is forgotten after a day.
    assert len(second.last("due").answered) == 1
    await home.until(AT_SIX.add(hours=26))
    assert second.last("due").answered == ()


async def test_what_was_missed_shows_with_its_time_and_is_not_said() -> None:
    hall = Screen("hall", "hall")
    home = Home(hall)
    _HOMES.append(home)
    home.host.noted = NOON.to_instant().format_iso()
    await home.ha.command(
        "calendar/event/create",
        event={"summary": "Feed the cat", "dtstart": "2027-01-06T18:00:00", "location": "Hall"},
    )
    home.now = AT_SIX.add(hours=3)
    await home.skill.start()
    await home.settle()
    assert hall.due == ["feed the cat"]
    assert hall.last("due").reminders[0].at == "2027-01-06T18:00:00+00:00"
    assert home.voices.said == []


async def test_a_room_without_a_satellite_that_can_say_it() -> None:
    attic, kitchen = Screen("attic", "attic"), Screen("kitchen", "kitchen")
    home = await begin(attic, kitchen)
    # A display is enough for a reminder, though not for an alarm.
    rooms = {room.id: room.alarms for room in attic.last("coming").rooms}
    assert rooms == {"attic": False, "hall": True, "kitchen": True, "study": True}
    assert await home.ask(attic, "add", kind="alarm", at=SIX, rooms=["attic"]) == "no_room"
    assert await home.say(
        "reminders.add", what="feed the cat", hour=6, half="pm", room="attic"
    ) == ("reminders.set")
    await home.ask(kitchen, "add", kind="reminder", text="stir", at=SIX, rooms=["kitchen"])
    home.voices.busy = {"kitchen", "oven"}
    await home.until(AT_SIX)
    # Nothing says it, so each display is to make a sound.
    assert (attic.due, kitchen.due) == (["feed the cat"], ["stir"])
    home.wall.screens = [kitchen]
    assert await home.say("reminders.add", what="feed it", hour=7, half="pm", room="attic") == (
        "room.unknown"
    )


async def test_a_quiet_time_is_kept_by_what_is_for_the_whole_home() -> None:
    hall, kitchen = Screen("hall", "hall"), Screen("kitchen", "kitchen")
    home = await begin(hall, kitchen)
    home.places.quiet = {"hall": AT_SIX.add(hours=9).to_instant()}
    await home.ask(hall, "add", kind="reminder", text="bins", at=SIX)
    await home.ask(hall, "add", kind="reminder", text="cat", at=SIX, rooms=["hall"])
    await home.until(AT_SIX)
    assert sorted(hall.due) == ["bins quiet", "cat aloud"]
    assert kitchen.due == ["bins aloud"]
    home.places.quiet = {}  # when it is over, that one does not begin to make a sound
    await home.settle()
    assert "bins quiet" in hall.due


async def test_putting_one_off() -> None:
    hall = Screen("hall", "hall")
    home = await begin(hall, snooze=20)
    await home.ask(hall, "add", kind="reminder", text="bins", at=SIX, person="sam")
    await home.until(AT_SIX)
    first = hall.last("due").reminders[0]
    assert (first.person, first.text) == ("Sam", "Bins")
    assert await home.ask(hall, "answer", id=first.id, later=True, minutes=10) == "done"
    assert (hall.due, hall.coming) == ([], ["reminder bins, Wed 18:10 for Sam"])
    await home.until(AT_SIX.add(minutes=10))
    assert hall.due == ["bins aloud"]
    again = hall.last("due").reminders[0].id
    assert again != first.id
    await home.ask(hall, "answer", id=again, later=True)
    assert hall.coming == ["reminder bins, Wed 18:30 for Sam"]
    # One that Seneschal does not know any more, as after a restart, is found in the calendar.
    home.skill.rounds.said.clear()
    assert await home.ask(hall, "answer", id=first.id, later=True) == "done"
    assert await home.ask(hall, "answer", id="nothing", later=True) == "gone"
    assert await home.ask(hall, "answer", id="nothing") == "done"


async def test_what_is_coming_is_the_same_everywhere_after_each_change() -> None:
    hall, study = Screen("hall", "hall"), Screen("study", "study")
    home = await begin(hall, study)

    def same(*expected: str) -> None:
        assert hall.coming == study.coming == list(expected)

    same()
    assert hall.last("coming").state == "ok"
    assert hall.last("coming").zone == ZONE
    await home.say("alarms.set", hour=7, every="weekdays")
    same("alarm , Thu 07:00 in Hall again")
    assert hall.last("coming").reminders[0].days == (
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
    )
    asked = {"kind": "reminder", "text": "  bins \n out ", "at": "2027-01-08T19:00"}
    assert await home.ask(study, "add", **asked) == "done"
    same("alarm , Thu 07:00 in Hall again", "reminder bins out, Fri 19:00")
    # Only the next one, then every one.
    alarm = {"id": id_of(hall, ""), "rooms": ["hall"], "text": "School alarm"}
    assert await home.ask(hall, "change", **alarm, at="2027-01-07T08:00") == "done"
    same(
        "alarm school, Thu 08:00 in Hall",
        "alarm , Fri 07:00 in Hall again",
        "reminder bins out, Fri 19:00",
    )
    alarm = {"id": id_of(hall, ""), "rooms": ["study"], "every": True}
    assert await home.ask(hall, "change", **alarm, at="2027-01-08T09:00") == "done"
    same(
        "alarm school, Thu 08:00 in Hall",
        "alarm , Fri 09:00 in Study again",
        "reminder bins out, Fri 19:00",
    )
    alarm["id"] = id_of(hall, "")
    days = ["sunday", "saturday"]
    assert await home.ask(hall, "change", **alarm, at="2027-01-08T09:00", days=days) == "done"
    assert hall.coming[-1] == "alarm , Sat 09:00 in Study again"
    alarm["id"] = id_of(hall, "")
    assert await home.ask(hall, "cancel", id=alarm["id"]) == "done"
    assert hall.coming[-1] == "alarm , Sun 09:00 in Study again"
    assert await home.ask(hall, "cancel", id=alarm["id"]) == "gone"
    assert await home.ask(hall, "cancel", id=id_of(hall, ""), every=True) == "done"
    assert await home.ask(hall, "cancel", id=id_of(hall, "bins out"), every=True) == "done"
    same("alarm school, Thu 08:00 in Hall")
    # It goes when its time comes.
    await home.until(NOON.add(hours=20))
    same()


async def test_one_of_a_room_can_become_one_for_the_whole_home() -> None:
    hall = Screen("hall", "hall")
    home = await begin(hall)
    new = {"text": "bins", "at": SIX}
    await home.ask(hall, "add", kind="reminder", rooms=["study"], **new)
    assert hall.coming == ["reminder bins, Wed 18:00 in Study"]
    assert await home.ask(hall, "change", id=id_of(hall, "bins"), **new) == "done"
    assert hall.coming == ["reminder bins, Wed 18:00"]


async def test_what_cannot_be_done_is_not_and_says_why() -> None:
    hall = Screen("hall", "hall")
    home = await begin(hall)
    new = {"kind": "reminder", "text": "bins", "at": SIX}
    assert await home.ask(hall, "add", **{**new, "at": "2027-01-06T11:59"}) == "past"
    assert await home.ask(hall, "add", **{**new, "text": " ... "}) == "no_text"
    assert await home.ask(hall, "add", **new, rooms=["shed"]) == "no_room"
    assert await home.ask(hall, "add", **new, rooms=["hall", "attic"]) == "no_room"
    assert await home.ask(hall, "add", **new, person="the plumber") == "no_person"
    for wrong in ("2027-02-31T18:00", "tomorrow", "2027-01-06T25:00", "2027-01-06T18:00Z"):
        with pytest.raises(ValueError, match="at"):
            await home.ask(hall, "add", **{**new, "at": wrong})
    assert home.ha.rows == []
    # A time that is over today is the first of those days that is still to come.
    past = {**new, "at": "2027-01-06T07:00", "days": ["wednesday", "monday"]}
    assert await home.ask(hall, "add", **past) == "done"
    assert hall.coming == ["reminder bins, Mon 07:00 again"]
    home.ha.error = HomeAssistantError("no", "no")
    assert await home.ask(hall, "cancel", id=id_of(hall, "bins")) == "away"
    home.ha.error = None
    home.ha.connected = False
    await home.settle()
    assert hall.last("coming").state == "away"
    assert await home.ask(hall, "add", **new) == "away"
    home.ha.connected = True
    await home.settle()
    assert hall.coming == ["reminder bins, Mon 07:00 again"]
    await home.skill.stop()
    assert hall.last("coming").state == "away"
    assert home.wall.asks == {}


async def test_one_that_repeats_in_another_way_keeps_its_rule() -> None:
    hall = Screen("hall", "hall")
    home = await begin(hall)
    event = {"summary": "Pay the rent", "dtstart": SIX + ":00", "rrule": "FREQ=MONTHLY"}
    await home.ha.command("calendar/event/create", event=event)
    await home.settle()
    [rent] = hall.last("coming").reminders
    assert (rent.repeats, rent.days) == (True, ())
    asked = {"id": rent.id, "every": True, "text": "Pay it", "at": "2027-01-06T19:00"}
    assert await home.ask(hall, "change", **asked) == "done"
    assert {row["rrule"] for row in home.ha.rows} == {"FREQ=MONTHLY"}
    # It can be made one that does not repeat.
    asked = {**asked, "id": hall.last("coming").reminders[0].id, "days": ()}
    assert await home.ask(hall, "change", **asked) == "done"
    assert hall.coming == ["reminder pay it, Wed 19:00"]


async def test_one_time_that_was_moved_can_repeat_by_itself() -> None:
    hall = Screen("hall", "hall")
    home = await begin(hall)
    await home.say("alarms.set", hour=7, every="weekdays")
    alarm = {"rooms": ["hall"], "text": "School"}
    asked = {"id": id_of(hall, ""), "at": "2027-01-07T08:00", **alarm}
    assert await home.ask(hall, "change", **asked) == "done"
    asked = {"id": id_of(hall, "school"), "at": "2027-01-07T08:00", **alarm}
    assert await home.ask(hall, "change", **asked, days=["thursday"]) == "done"
    assert hall.coming == [
        "alarm school, Thu 08:00 in Hall again",
        "alarm , Fri 07:00 in Hall again",
    ]


async def test_what_the_administrator_allows() -> None:
    hidden, shown = Screen("hidden", "hall"), Screen("shown", "hall")
    home = await begin(hidden, shown, not_shown_on=["hidden"], not_changed_on=["shown"])
    await home.say("reminders.add", what="feed the cat", hour=6, half="pm")
    await home.until(AT_SIX)
    assert [(name, m.state) for name, m in hidden.sent] == [("coming", "not_allowed")]
    assert shown.due == ["feed the cat aloud"]
    assert not shown.last("coming").changeable
    for screen in (hidden, shown):
        for method, what in {
            "answer": {"id": shown.last("due").reminders[0].id},
            "add": {"kind": "reminder", "text": "x", "at": "2027-01-07T18:00"},
            "cancel": {"id": "x"},
            "change": {"id": "x", "text": "x", "at": "2027-01-07T18:00"},
        }.items():
            with pytest.raises(DisplayRefused):
                await home.ask(screen, method, **what)
    assert shown.due == ["feed the cat aloud"]


async def test_over_the_surface_api(house: Api) -> None:
    pairing, code = await pair(house, area_id="attic")
    display = client(house, code, capabilities=["display", "reminders", "from-the-future"])
    await display.connect()

    def states() -> list[object]:
        sent = [n.params or {} for n in display.notifications if n.method == "reminders.coming"]
        return [params["state"] for params in sent]

    try:
        await wait_for(lambda: states() == ["not_set_up"])
        new = surface.ReminderAdd(kind="reminder", text="x", at="2099-01-07T18:00")
        answer = surface.result_of(surface.ReminderResult, await display.call("reminders.add", new))
        assert answer.reason == "away"
        path = f"/api/admin/displays/{pairing}/voice"
        status, _ = await house.call("PUT", path, {"reminders": False, "change_reminders": False})
        assert status == 204
        await wait_for(lambda: states()[-1] == "not_allowed")
        with pytest.raises(Refused) as refused:
            await display.call("reminders.add", new)
        assert refused.value.code == surface.NOT_ALLOWED
        kept = await house.core.display_reminders()
        assert (kept.not_shown_on, kept.not_changed_on) == (("kitchen",), ("kitchen",))
        _, listed = await house.call("GET", "/api/admin/displays")
        assert listed["displays"][0]["voice"]["reminders"] is False
        assert listed["displays"][0]["capabilities"] == ["display", "reminders"]
        assert (await house.call("PUT", path, {}))[0] == 204
        await wait_for(lambda: states()[-1] == "not_set_up")
    finally:
        await display.close()


async def test_a_request_for_later_on_a_display() -> None:
    hall = Screen("hall", "hall")
    home = await begin(hall)
    assert await home.say("later.add", request="turn off the lights", hour=9) == "later.set"
    assert hall.coming == ["request turn off the lights, Wed 21:00 in Hall"]
    [one] = hall.last("coming").reminders
    assert one.character == "Isabeau"
    why = Outcome(key="core.ha.no_match", severity="warning")
    home.host.asking.comes["fly"] = Rehearsal(instead=why)
    changed: dict[str, Any] = {"id": one.id, "at": "2027-01-06T22:00", "rooms": ["attic"]}
    assert await home.ask(hall, "change", **changed, text="fly") == "not_understood"
    assert await home.ask(hall, "change", **changed, text="") == "no_text"
    assert await home.ask(hall, "change", **changed, text=one.text, person="Sam") == "done"
    assert hall.coming == ["request turn off the lights, Wed 22:00 in Attic"]
    assert home.ha.rows[0]["summary"] == "Isabeau: Turn off the lights"
    assert await home.ask(hall, "cancel", id=hall.last("coming").reminders[0].id) == "done"
    assert hall.coming == home.ha.rows == []
