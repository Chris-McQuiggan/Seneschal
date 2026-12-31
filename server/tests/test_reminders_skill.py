"""`core.skill.reminders` by its tools: setting, listing, cancelling, changing, and what it asks."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from itertools import count
from random import Random
from typing import Any

import pytest
from whenever import Instant, OffsetDateTime, PlainDateTime, ZonedDateTime

from seneschal.api import (
    DECLINED,
    AgendaFact,
    CountFact,
    Health,
    HomeAssistantError,
    HomeAssistantUnavailable,
    InstantFact,
    IntentMatch,
    KnownPerson,
    ListFact,
    Outcome,
    Rehearsal,
    RequestContext,
    TextFact,
)
from seneschal.api.manifest import ToolSpec
from seneschal.modules.skill_reminders import RemindersSettings, RemindersSkill
from seneschal.modules.skill_reminders.entries import Entry, Kind
from seneschal.modules.skill_reminders.rounds import Said
from tests.fakes.host import FakeHa, FakeHost
from tests.fakes.house import CHAT, HALL, Places, at

ZONE = "Europe/London"
#: A Wednesday.
NOON = ZonedDateTime(2027, 1, 6, 12, tz=ZONE)
CALENDAR = "calendar.alarms"


class Calendar(FakeHa):
    """Home Assistant with one calendar; events repeat for three weeks."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[dict[str, Any]] = []
        self._ids = count(1)

    async def command(self, type_: str, **payload: Any) -> object:
        if self.error:
            raise self.error
        match type_:
            case "get_config":
                return {"time_zone": ZONE}
            case "get_states":
                states: list[dict[str, Any]] = [
                    {"entity_id": CALENDAR, "attributes": {"supported_features": 7}},
                    {
                        "entity_id": "calendar.family",
                        "attributes": {"supported_features": 7, "friendly_name": "Family"},
                    },
                    {"entity_id": "calendar.bins", "attributes": {"supported_features": 0}},
                    {"entity_id": "light.hall", "attributes": {}},
                ]
                return states
            case "calendar/event/create":
                self._add(payload["event"])
            case "calendar/event/delete":
                self._remove(payload)
            case "calendar/event/update":
                kept = self._remove(payload)  # as Home Assistant does with what is left out
                if "recurrence_id" in payload and "recurrence_range" not in payload:
                    # One time of an event stays a part of it, and gets no rule of its own.
                    kept.pop("rrule", None)
                    event = {**payload["event"]}
                    event.pop("rrule", None)
                    self._add({**kept, **event})
                    self.rows[-1] |= {name: payload[name] for name in ("uid", "recurrence_id")}
                else:
                    self._add({**kept, **payload["event"]})
            case _:
                raise AssertionError(type_)
        return None

    def _add(self, event: Mapping[str, str]) -> None:
        uid, rule = f"u{next(self._ids)}", event.get("rrule")
        # Whole seconds are all that it keeps.
        start = PlainDateTime.parse_iso(event["dtstart"]).replace_time(
            PlainDateTime.parse_iso(event["dtstart"]).time().replace(nanosecond=0)
        )
        for n in range(21 if rule else 1):
            day = start.date().add(days=n)
            if rule and "BYDAY" in rule and day.day_of_week().name[:2] not in rule:
                continue
            on = day.at(start.time()).assume_tz(ZONE)  # pyright: ignore[reportUnknownMemberType]
            row = {
                "uid": uid,
                "summary": event["summary"],
                "start": on.to_fixed_offset().format_iso(),
                "location": event.get("location"),
            }
            self.rows.append({**row, "rrule": rule, "recurrence_id": str(n)} if rule else row)

    def _remove(self, which: Mapping[str, str]) -> dict[str, Any]:
        row = next(row for row in self.rows if row["uid"] == which["uid"])
        one = which.get("recurrence_id")
        onwards = "recurrence_range" in which
        before = len(self.rows)
        self.rows = [
            row
            for row in self.rows
            if row["uid"] != which["uid"]
            or (
                one is not None
                and (
                    int(row["recurrence_id"]) < int(one) if onwards else row["recurrence_id"] != one
                )
            )
        ]
        assert len(self.rows) < before
        return {name: row[name] for name in ("rrule", "location") if row.get(name)}

    async def follow(
        self, handler: Callable[[dict[str, object]], None], type_: str, **payload: object
    ) -> Callable[[], None]:
        stop = await super().follow(handler, type_, **payload)
        start, end = (_moment(str(payload[name])) for name in ("start", "end"))
        handler({"events": [r for r in self.rows if start <= _moment(r["start"]) < end]})
        return stop


def _moment(written: str) -> Instant:
    return OffsetDateTime.parse_iso(written).to_instant()


class House:
    def __init__(self, now: ZonedDateTime = NOON, **settings: object) -> None:
        self.now = now
        self.host, self.ha = FakeHost(), Calendar()
        self.host.ha, self.host.where = self.ha, Places()
        self.host.known = [KnownPerson(id="p1", name="Sam")]
        given = RemindersSettings.model_validate({"calendar": CALENDAR, **settings})
        self.skill = RemindersSkill(self.host, given, now=self.now.to_instant)
        self.after = ""
        self.asked: tuple[str, dict[str, object], Outcome] | None = None

    async def do(self, tool: str, context: RequestContext = HALL, **said: Any) -> Outcome:
        about = {"timezone": ZONE, "after": self.after}
        outcome = await self.skill.run(f"core.{tool}", said, context.model_copy(update=about))
        self.after = outcome.key if outcome.key != DECLINED else ""
        self.asked = (tool, said, outcome) if outcome.ask is not None else None
        declared = {o.key for o in RemindersSkill.manifest().outcomes}
        assert outcome.key in {*declared, DECLINED, "core.ask.room", "core.room.unknown"} | {
            "core.ha.unavailable"
        }
        return outcome

    async def key(self, tool: str, context: RequestContext = HALL, **said: Any) -> str:
        return (await self.do(tool, context, **said)).key.removeprefix("core.")

    async def answer(self, words: str) -> str:
        assert self.asked is not None
        tool, said, outcome = self.asked
        assert outcome.ask is not None
        value = outcome.ask.yes if words == "yes" else outcome.ask.choices[words]
        arguments: dict[str, Any] = {**said, outcome.ask.argument: value}
        return await self.key(tool, **arguments)

    @property
    def there(self) -> list[str]:
        """What is in the calendar, each that repeats once, and the times of it that were moved."""
        found: dict[tuple[str, bool], str] = {}
        for row in sorted(self.ha.rows, key=lambda r: _moment(r["start"])):
            at_ = _moment(row["start"]).to_tz(ZONE)  # pyright: ignore[reportUnknownMemberType]
            when = f"{at_.date().day_of_week().name[:3].title()} {at_.time().format_iso()[:5]}"
            place = f" in {row['location']}" if row.get("location") else ""
            found.setdefault((row["uid"], "rrule" in row), f"{row['summary']}, {when}{place}")
        return list(found.values())


def text(outcome: Outcome, name: str) -> str:
    fact = outcome.facts[name]
    assert isinstance(fact, TextFact)
    return fact.value


async def test_alarms() -> None:
    house = House()
    outcome = await house.do("alarms.set", hour=7)
    assert outcome.key == "core.alarms.set"
    assert (text(outcome, "what"), outcome.facts["when"]) == (
        "alarm",
        InstantFact.of(NOON.add(hours=19).to_instant()),
    )
    assert outcome.facts.keys() == {
        "what",
        "when",
    }  # it is for this room, which goes without saying
    outcome = await house.do(
        "alarms.set", name="School", room="kitchen", hour=8, minute=15, every="weekdays"
    )
    assert text(outcome, "every") == "every weekday"
    assert outcome.facts["rooms"] == ListFact(items=("Kitchen",))
    assert await house.key("alarms.set", hour=9, room="attic") == "alarms.no_satellite"
    assert await house.key("alarms.set", CHAT, hour=9) == "ask.room"
    assert house.there == ["Alarm, Thu 07:00 in Hall", "School alarm, Thu 08:15 in Kitchen"]
    # Those of this room, else of the home.
    things = (await house.do("alarms.list")).facts["things"]
    assert isinstance(things, AgendaFact)
    assert [item.name for item in things.items] == ["alarm"]
    outcome = await house.do("alarms.list", at("study"))
    assert outcome.facts["count"].model_dump()["value"] == 2
    assert await house.key("alarms.list", day="friday", context=at("kitchen")) == "alarms.list"
    assert await house.key("reminders.list") == "reminders.none"


async def test_what_time() -> None:
    house = House()
    assert await house.key("reminders.add", what="call my mum") == "reminders.what_time"
    assert await house.key("reminders.instead", hour=6) == "reminders.set"
    assert house.there == ["Call your mum, Wed 18:00 in Hall"]
    # "No, half past seven", and "tomorrow", which has to say which seven.
    assert await house.key("reminders.instead", hour=7, minute=30) == "reminders.changed"
    assert house.there == ["Call your mum, Wed 19:30 in Hall"]
    assert await house.key("reminders.instead", day="tomorrow") == "reminders.which_half"
    house = House()
    said: dict[str, Any] = {"what": "feed his cat", "who": "sam", "hour": 6, "day": "tomorrow"}
    assert await house.key("reminders.add", **said) == "reminders.which_half"
    assert await house.answer("in the evening") == "reminders.set"
    assert house.there == ["Sam: feed your cat, Thu 18:00"]
    assert await house.key("reminders.undo", it="it") == "reminders.cancelled"
    assert house.there == []
    assert await house.key("reminders.undo", it="it") == "router.declined"
    assert await house.key("reminders.instead", hour=6) == "router.declined"


async def test_whom_and_when_it_is_not_for() -> None:
    house = House()
    assert (
        await house.key("reminders.add", what="eat", who="the plumber", hour=6)
        == "reminders.unknown_person"
    )
    assert await house.key("reminders.add", what="eat", event="yes") == "reminders.only_times"
    assert await house.key("reminders.add", what="eat", hour=9, half="am", day="today") == (
        "reminders.past"
    )
    assert await house.key("reminders.add", what="dinner is ready", everyone="yes", hour=7) == (
        "reminders.set"
    )
    assert house.there == ["Dinner is ready, Wed 19:00"]
    assert await house.key("reminders.add", what="eat", room="attic", hour=6) == "room.unknown"


async def test_what_it_is_of() -> None:
    house = House()
    outcome = await house.do("reminders.add", hour=6)
    assert await house.key("reminders.add", what="eat", every="rare") == "reminders.only_days"
    assert await house.key("alarms.set", unclear="with the birds") == "reminders.unclear"
    outcome = await house.do("reminders.add", hour=6)
    assert (outcome.key, outcome.ask and outcome.ask.words) == ("core.reminders.what", True)
    assert await house.key("reminders.add", hour=6, what="It") == "router.declined"
    said: dict[str, Any] = {"what": "dinner is", "that": "yes", "everyone": "yes"}
    assert await house.key("reminders.add", **said, hour=7) == "reminders.set"
    assert await house.key("reminders.add", **said, hour=8, minute=30) == "reminders.set"
    assert house.there == ["Dinner is at 7 pm, Wed 19:00", "Dinner is at 8:30 pm, Wed 20:30"]
    assert await house.key("reminders.cancel", next="yes") == "reminders.cancelled"
    # There is only one left, so nobody asks whether all of them are meant.
    assert await house.key("reminders.cancel", all="yes") == "reminders.cancelled"
    assert house.there == []


async def test_cancelling() -> None:
    house = House()
    assert await house.key("alarms.cancel") == "alarms.none"
    await house.do("alarms.set", hour=7)
    await house.do("alarms.set", hour=8, name="school", every="weekdays")
    assert await house.key("alarms.cancel", hour=9) == "alarms.not_found"
    assert await house.key("alarms.cancel") == "alarms.which"
    assert await house.answer("the seven one") == "alarms.cancelled"
    assert house.there == ["School alarm, Thu 08:00 in Hall"]
    # "No alarm tomorrow."
    assert await house.key("alarms.cancel", day="tomorrow") == "alarms.cancelled"
    assert house.there == ["School alarm, Fri 08:00 in Hall"]
    assert await house.key("alarms.cancel", name="school") == "alarms.which_days"
    assert await house.answer("only the next one") == "alarms.cancelled"
    assert house.there == ["School alarm, Mon 08:00 in Hall"]
    assert await house.key("alarms.cancel") == "alarms.which_days"
    assert await house.answer("all of them") == "alarms.cancelled.every"
    assert house.there == []


async def test_asking_for_one_by_its_name() -> None:
    house = House()
    await house.do("reminders.add", what="put the bins out", hour=6)
    await house.do("reminders.add", what="eat", hour=7)
    outcome = await house.do("reminders.list", what="bin")
    assert outcome.facts["count"] == CountFact(value=1)
    # That one is "it" from now on.
    assert await house.key("reminders.undo") == "reminders.cancelled"
    assert len(house.there) == 1
    assert await house.key("reminders.list", what="bin") == "reminders.not_found"


async def test_the_one_at_a_time_may_be_an_alarm_or_a_reminder() -> None:
    house = House()
    half_six: dict[str, Any] = {"hour": 6, "minute": 30, "one": "yes"}
    # Neither, so it is left to the timers.
    assert await house.do("alarms.cancel", **half_six) == Outcome(key=DECLINED)
    await house.do("alarms.set", hour=6, minute=30)
    await house.do("alarms.set", hour=8)
    await house.do("reminders.add", what="eat", hour=6, minute=30, half="pm")
    assert await house.key("alarms.change", **half_six, to_hour=7) == "alarms.changed"
    assert house.there[-1] == "Alarm, Thu 08:00 in Hall"
    assert await house.key("alarms.cancel", day="tonight", hour=6, one="yes") == DECLINED
    assert await house.key("alarms.cancel", **half_six) == "reminders.cancelled"
    assert house.there == ["Alarm, Thu 07:00 in Hall", "Alarm, Thu 08:00 in Hall"]
    assert await house.key("alarms.cancel", day="tomorrow", one="yes") == "alarms.which"
    assert await house.answer("the seven one") == "alarms.cancelled"
    assert await house.key("alarms.cancel", day="friday", one="yes") == DECLINED


async def test_cancelling_all() -> None:
    house = House()
    assert await house.key("reminders.cancel", all="yes") == "reminders.none"
    await house.do("reminders.add", what="eat", hour=6)
    await house.do("reminders.add", what="drink", hour=7, half="pm", every="day")
    await house.do("alarms.set", hour=7)
    assert await house.key("reminders.cancel", all="yes") == "reminders.which_all"
    assert len(house.there) == 3
    assert await house.answer("yes") == "reminders.cancelled.all"
    assert house.there == ["Alarm, Thu 07:00 in Hall"]


async def test_changing() -> None:
    house = House()
    await house.do("alarms.set", hour=7, every="weekdays")
    assert await house.key("alarms.change", to_hour=7, to_minute=30) == "alarms.which_days"
    assert await house.answer("only the next one") == "alarms.changed"
    assert house.there == ["Alarm, Thu 07:30 in Hall", "Alarm, Fri 07:00 in Hall"]
    assert await house.key("alarms.change", hour=7, minute=30, to_day="friday") == "alarms.changed"
    assert house.there == ["Alarm, Fri 07:00 in Hall", "Alarm, Fri 07:30 in Hall"]
    await house.do("reminders.add", what="put the bins out", hour=6)
    assert await house.key("reminders.change", what="bins", to_day="friday", to_hour=5) == (
        "reminders.which_half"
    )
    assert await house.answer("pm") == "reminders.changed"
    assert house.there[-1] == "Put the bins out, Fri 17:00 in Hall"
    assert await house.key("reminders.change", what="bins") == "reminders.what_time"
    assert await house.key("reminders.instead", hour=8, half="pm") == "reminders.changed"
    assert house.there[-1] == "Put the bins out, Fri 20:00 in Hall"


def said(words: str, **about: Any) -> RequestContext:
    return HALL.model_copy(update={"text": words, **about})


async def test_a_request_for_later() -> None:
    house = House()
    lights: dict[str, Any] = {"request": "turn off the lights"}
    outcome = await house.do("later.add", **lights, hour=10)
    assert (outcome.key, text(outcome, "what")) == ("core.later.set", "turn off the lights")
    assert house.there == ["Isabeau: turn off the lights, Wed 22:00 in Hall"]
    assert await house.key("reminders.instead", hour=11) == "later.changed"
    assert await house.key("reminders.undo", it="it") == "later.cancelled"
    assert await house.key("later.add", **lights, hour=7, every="day") == "later.which_half"
    assert await house.answer("am") == "later.set"
    assert await house.key("later.add", **lights, every="day") == "later.what_time"
    assert await house.key("later.add", **lights, hour=9, every="rare") == "reminders.only_days"
    assert await house.key("later.add", CHAT, **lights, hour=9) == "ask.room"
    assert await house.key("later.add", CHAT, **lights, hour=9, room="attic") == "later.set"
    assert house.there == [
        "Isabeau: turn off the lights, Wed 21:00 in Attic",
        "Isabeau: turn off the lights, Thu 07:00 in Hall",
    ]


async def test_a_request_that_nobody_would_understand() -> None:
    house = House()
    for key, comes, spoken in (
        ("core.ha.no_match", "later.not_understood", True),
        ("core.ha.error.no_valid_targets", "later.not_understood", True),
        ("core.person.unknown", "later.personal", False),
    ):
        why = Outcome(key=key, severity="warning")
        house.host.asking.comes["fly to the moon"] = Rehearsal(instead=why)
        outcome = await house.do("later.add", request="fly to the moon", hour=9)
        assert (outcome.key, outcome.yields) == (f"core.{comes}", spoken)
        # Without a time it may well be for now, or for Home Assistant.
        assert await house.key("later.add", request="fly to the moon", day="today") == (
            "router.declined"
        )
    refused = Outcome(key="core.character.not_permitted", severity="warning")
    house.host.asking.comes["unlock the door"] = Rehearsal(instead=refused)
    declared = {"timezone": ZONE}
    context = HALL.model_copy(update=declared)
    asked = {"request": "unlock the door", "hour": 9}
    assert await house.skill.run("core.later.add", asked, context) == refused
    house.host.asking.comes["is anyone home"] = Rehearsal(reads=True)
    assert await house.key("later.add", request="is anyone home", part="tonight") == (
        "router.declined"
    )
    assert await house.key("later.add", request="is anyone home", hour=9) == "later.set"
    assert await house.key("later.add", request="lock up", part="tonight") == "later.set"
    assert house.there == [
        "Isabeau: lock up, Wed 20:00 in Hall",
        "Isabeau: is anyone home, Wed 21:00 in Hall",
    ]


async def test_the_on_before_a_day_may_be_the_requests() -> None:
    house = House()
    why = Outcome(key="core.ha.no_match", severity="warning")
    house.host.asking.comes["turn the heating"] = Rehearsal(instead=why)
    for words, there in (
        (
            "turn the heating on tomorrow at 6 pm",
            ["Isabeau: turn the heating on, Thu 18:00 in Hall"],
        ),
        ("turn the heating tomorrow at 6 pm", []),
    ):
        asked = {"request": "turn the heating", "day": "tomorrow", "hour": 6, "half": "pm"}
        await house.do("later.add", said(words), **asked)
        assert house.there == there
        house.ha.rows = []


@pytest.mark.parametrize(
    ("words", "request_", "tool", "arguments", "ours"),
    [
        ("play the radio at eight", "play the radio", {}, {"title": "the radio at eight"}, True),
        ("at eight play the radio", "play the radio", {}, {"title": "at eight play"}, True),
        ("what's the weather at seven", "what's the weather", {}, {"hour": 7}, False),
        ("add 2 at 8", "add 2", {"read_only": True}, {"sum": "2 at 8"}, True),
        ("tell Sam to eat at 8", "tell Sam to eat", {}, {"sum": "eat at 8"}, False),
    ],
)
async def test_what_another_tool_takes_with_its_time(
    words: str, request_: str, tool: dict[str, Any], arguments: dict[str, Any], ours: bool
) -> None:
    house = House()
    spec = ToolSpec(id="core.other.do", verbatim=("sum",), **tool)
    house.host.asking.others = [(IntentMatch(tool_id=spec.id, arguments=arguments), spec)]
    asked = {"request": request_, "hour": 8}
    declined = house.skill.not_for("core.later.add", asked, said(words))
    assert (declined is None) == ours
    # Without a time there is nothing to tell them apart by.
    alone = {"request": request_, "day": "today"}
    assert house.skill.not_for("core.later.add", alone, said(words)) is not None


async def test_what_is_planned() -> None:
    house = House()
    assert await house.key("later.list", loose="yes") == "router.declined"
    assert await house.key("later.list") == "later.none"
    assert await house.key("later.cancel", what="sing", loose="yes") == "router.declined"
    assert await house.key("later.add", request="lock up", hour=3) == "later.set"
    assert await house.key("later.add", request="turn off the lights", hour=10) == "later.set"
    assert await house.key("reminders.add", what="eat", hour=6) == "reminders.set"

    async def listed(**said: Any) -> list[str]:
        things = (await house.do("later.list", loose="yes", **said)).facts["things"]
        assert isinstance(things, AgendaFact)
        return [item.name for item in things.items]

    assert await listed() == ["lock up", "turn off the lights"]
    assert await listed(day="tonight") == ["turn off the lights"]
    assert await house.key("later.list", day="tomorrow", loose="yes") == "router.declined"
    assert await house.key("later.cancel", what="sing", loose="yes") == "router.declined"
    assert await house.key("later.cancel", what="turn off the lights", loose="yes") == (
        "later.cancelled"
    )
    assert await house.key("later.cancel", hour=3) == "later.cancelled"
    assert house.there == ["Eat, Wed 18:00 in Hall"]


async def test_after_a_reminder_is_said() -> None:
    house = House()
    assert await house.key("reminders.done") == "router.declined"
    entry = Entry(Kind.REMINDER, NOON, "take the bins out", rooms=("hall",), uid="x")
    said = Said(entry, NOON.to_instant(), where=("hall",))
    house.skill.rounds.said[entry.key] = said
    assert await house.key("reminders.done", at("kitchen")) == "router.declined"
    assert await house.key("reminders.again", minutes=10) == "reminders.again"
    assert house.there == ["Take the bins out, Wed 12:10 in Hall"]
    assert await house.key("reminders.done") == "router.declined"
    house.skill.rounds.said[entry.key] = said
    # After something else "thanks" and "tomorrow" are about that, but not "remind me again".
    house.after = "core.weather.now"
    assert await house.key("reminders.done") == "router.declined"
    house.after = "core.weather.now"
    assert await house.key("reminders.again", again="yes") == "reminders.again"
    assert house.there[0] == "Take the bins out, Wed 12:09 in Hall"
    house.skill.rounds.said[entry.key] = said
    house.after = "core.reminders.due"
    assert await house.key("reminders.done") == "reminders.done"


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (HomeAssistantError("failed", "no"), "reminders.failed"),
        (TimeoutError(), "reminders.failed"),
        (HomeAssistantUnavailable(), "reminders.failed"),
    ],
)
async def test_a_calendar_that_fails(error: Exception, key: str) -> None:
    house = House()
    house.ha.error = error
    assert await house.key("alarms.set", hour=7) == key


async def test_without_a_calendar() -> None:
    house = House(calendar=None)
    assert await house.key("alarms.set", hour=7) == "router.declined"
    assert house.skill.health() == Health.ok()
    assert [c.name for c in await house.skill.setting_choices("calendar")] == [
        CALENDAR,
        "Family",
    ]
    assert await house.skill.setting_choices("say_again") == []


def _rows(house: House) -> set[tuple[str, str]]:
    return {(row["summary"], row["start"]) for row in house.ha.rows}


@pytest.mark.parametrize("seed", range(40))
async def test_nothing_else_changes(seed: int) -> None:
    """In a calendar made up at random, only the one that is meant is cancelled or moved."""
    dice = Random(seed)
    house = House()
    times = dice.sample([(hour, minute) for hour in range(13, 24) for minute in (0, 15, 40)], 8)
    things = ["bins", "cat", "oven", "plants", "bank", "post", "bath", "keys"]
    for (hour, minute), thing in zip(times, things, strict=True):
        said: dict[str, Any] = {"hour": hour, "minute": minute}
        if dice.random() < 0.4:
            said["every"] = dice.choice(["day", "weekdays", "monday,friday"])
        else:
            said["day"] = dice.choice(["today", "tomorrow", "friday", "next-monday"])
        kind = dice.choice(["alarms.set", "reminders.add"])
        named = {"name": thing} if kind == "alarms.set" else {"what": f"see to the {thing}"}
        assert (await house.do(kind, **named, **said)).severity == "info"
    before = _rows(house)
    for thing in dice.sample(things, 4):
        mine = {row for row in before if thing in row[0].lower()}
        kind, name = (
            ("alarms", "name") if "alarm" in min(mine)[0].lower() else ("reminders", "what")
        )
        way = dice.choice(["cancel", "change"])
        to: dict[str, Any] = {"to_minute": 5, "to_hour": 22} if way == "change" else {}
        key = await house.key(f"{kind}.{way}", **{name: thing}, **to)
        one = True
        if key.endswith("which_days"):
            one = dice.random() < 0.5
            key = await house.answer("only the next one" if one else "all of them")
        assert key.startswith((f"{kind}.cancelled", f"{kind}.changed")), key
        after = _rows(house)
        gone, new = before - after, after - before
        assert gone <= mine
        assert gone == ({min(mine, key=lambda row: row[1])} if one else mine) or way == "change"
        assert all(thing in row[0].lower() for row in new)
        assert bool(new) == (way == "change")
        before = after


async def test_one_set_by_a_length_can_be_taken_back_and_changed() -> None:
    house = House(NOON.add(nanoseconds=123_456_789))
    assert await house.key("alarms.set", minutes=20) == "alarms.set"
    assert await house.key("reminders.undo", it="it") == "alarms.cancelled"
    assert house.there == []
    assert await house.key("reminders.add", what="stir", hours=1) == "reminders.set"
    # "Actually, make that two hours."
    assert await house.key("reminders.instead", hours=2) == "reminders.changed"
    assert len(house.there) == 1
    assert "14:00" in house.there[0]


async def test_it_is_the_one_just_spoken_of() -> None:
    house = House()
    assert await house.key("alarms.set", hour=7, day="tomorrow") == "alarms.set"
    assert await house.key("alarms.list") == "alarms.list"
    # "Change it to eight": on the day that it is on.
    assert await house.key("reminders.instead", hour=8) == "alarms.changed"
    assert house.there == ["Alarm, Thu 08:00 in Hall"]
    # Nothing was done that "undo that" could be for, but "cancel it" is for the alarm.
    assert await house.key("alarms.list") == "alarms.list"
    assert await house.key("reminders.undo", it="it", undo="yes") == "router.declined"
    assert await house.key("alarms.list") == "alarms.list"
    assert await house.key("reminders.undo", it="it") == "alarms.cancelled"
    assert house.there == []


async def test_it_is_none_of_several_or_of_what_was_said_before() -> None:
    house = House()
    for hour in (7, 9):
        assert await house.key("alarms.set", hour=hour, day="tomorrow") == "alarms.set"
    assert await house.key("alarms.list") == "alarms.list"
    house.after = "core.weather.now"
    assert await house.key("reminders.instead", hour=8) == "router.declined"
    # The next one alone is one again.
    assert await house.key("alarms.list", next="yes") == "alarms.list"
    assert await house.key("reminders.undo", it="it") == "alarms.cancelled"
    assert house.there == ["Alarm, Thu 09:00 in Hall"]


async def test_it_may_repeat() -> None:
    house = House()
    assert await house.key("alarms.set", hour=7, every="weekdays") == "alarms.set"
    assert await house.key("alarms.list") == "alarms.list"
    assert await house.key("reminders.instead", hour=8) == "alarms.which_days"
    assert await house.answer("all of them") == "alarms.changed"
    assert house.there == ["Alarm, Thu 08:00 in Hall"]
    assert await house.key("alarms.list") == "alarms.list"
    assert await house.key("reminders.undo", it="it") == "alarms.which_days"
    assert await house.answer("all of them") == "alarms.cancelled.every"
    assert house.there == []
