"""`core.skill.calendar`: what is on, whose it is, and putting something on, in conversations."""

from __future__ import annotations

import asyncio
from typing import Any, cast

import pytest
from whenever import ZonedDateTime

from seneschal.api import (
    AgendaFact,
    HomeAssistantError,
    HomeAssistantUnavailable,
    PersonRef,
    RequestContext,
)
from seneschal.modules.skill_calendar import CalendarSettings, CalendarSkill
from tests.fakes.calendars import (
    ANY,
    FAMILY,
    NOW,
    SAMS,
    SCHOOL,
    SECRET,
    USED,
    ZONE,
    CalendarsHa,
    Talk,
    event,
    home,
)
from tests.fakes.host import FakeHost
from tests.fakes.house import HALL


def by(name: str, source: Any = "voice") -> RequestContext:
    person = PersonRef(id={"Sam": "p1", "Alex": "p2"}[name], name=name, source=source)
    return HALL.model_copy(update={"person": person})


async def talk(ha: CalendarsHa | None = None, now: ZonedDateTime = NOW, **settings: Any) -> Talk:
    return await Talk(ha or home(), now, **{"calendars": USED, **settings}).looked()


def only(*events: Any, **more: Any) -> CalendarsHa:
    ha = CalendarsHa()
    ha.calendar(FAMILY, "Family", *events, **more)
    return ha


ONE: dict[str, object] = {FAMILY: {}}


# What is on.


async def test_what_is_on_and_other_days_after_it() -> None:
    house = await talk()
    await house.hold(
        # What is over is left out, and what has begun says until when.
        ("what's on today?", "Today: Bins and Plumber until noon."),
        ("and tomorrow?", "There's nothing on the calendar tomorrow."),
        ("and on Friday?", "On Friday: Dentist at 3 pm."),
        ("what about the weekend?", "On Saturday: Party at 10 pm."),
    )


async def test_several_days_say_which_is_on_when() -> None:
    house = await talk()
    assert await house.say("what's on the calendar this week") == (
        "This week: today, Bins and Plumber until noon; on Friday, Dentist at 3 pm; "
        "and on Saturday, Party at 10 pm."
    )
    # The rest is a request of its own: a time that is asked for by its month.
    assert await house.say("what's on the calendar in March") == (
        "On Thursday the 4th of March: School play at 6 pm."
    )
    assert await house.say("what's on the calendar in June") == (
        "There's nothing on the calendar in June."
    )


@pytest.mark.parametrize(
    ("text", "reply"),
    [
        ("what's on on Friday afternoon", "On Friday afternoon: Dentist at 3 pm."),
        ("what's on on Friday morning", "There's nothing on the calendar on Friday morning."),
        ("are we free on Friday morning", "The calendar is free on Friday morning."),
        ("are we free on Saturday", "On Saturday there's something on: Party at 10 pm."),
        ("is Saturday free", "On Saturday there's something on: Party at 10 pm."),
        # It goes on after midnight, so it is on both days.
        ("what's on on Sunday", "On Sunday: Party until 2 am."),
        ("what's on on Saturday night", "On Saturday night: Party at 10 pm."),
    ],
)
async def test_parts_of_days(text: str, reply: str) -> None:
    assert await (await talk()).say(text) == reply


@pytest.mark.parametrize(
    ("text", "reply"),
    [
        ("are we free on Friday at half past three", "On Friday at 3:30 pm there's something on: "),
        ("are we free at nine tomorrow morning", "The calendar is free tomorrow at 9 am."),
        ("are we free between four and six on Friday", "The calendar is free on Friday from 4 pm"),
        ("are we free on Friday at two for two hours", "On Friday from 2 pm to 4 pm there's some"),
        ("are we free after six on Friday", "The calendar is free on Friday after 6 pm."),
        ("are we free from nine pm onwards on Saturday", "On Saturday after 9 pm there's someth"),
        ("is Sam free on Friday from five to seven", "On Friday from 5 pm to 7 pm there's som"),
        ("what are we doing at three on Friday", "On Friday at 3 pm: Dentist at 3 pm."),
        ("what are we doing at 11", "Today at 11 am: Bins and Plumber until noon."),
        # A time on several days says no more than the days.
        ("are we free at three this weekend", "On Saturday there's something on: Party at 10 pm."),
    ],
)
async def test_a_time_on_a_day(text: str, reply: str) -> None:
    assert (await (await talk()).say(text) or "").startswith(reply)


async def test_a_time_that_is_over_today_is_tomorrow_s() -> None:
    house = await talk(only(), now=NOW.add(hours=12), calendars=ONE)
    assert await house.say("are we free at nine") == "The calendar is free tomorrow at 9 am."


async def test_other_times_after_the_first() -> None:
    house = await talk()
    await house.hold(
        ("are we free at nine tomorrow morning", "The calendar is free tomorrow at 9 am."),
        ("and at five?", "The calendar is free tomorrow at 5 pm."),
    )
    await house.hold(
        (
            "are we free at three on Friday",
            "On Friday at 3 pm there's something on: Dentist at 3 pm.",
        ),
        ("and at five?", "The calendar is free on Friday at 5 pm."),
        ("and on Saturday?", "The calendar is free on Saturday at 5 pm."),
        (
            "what about after nine pm",
            "On Saturday after 9 pm there's something on: Party at 10 pm.",
        ),
    )


async def test_nothing_more_today() -> None:
    ha = only(event("Breakfast club", "2027-01-06T08:00:00", "2027-01-06T09:00:00"))
    house = await talk(ha, calendars=ONE)
    assert await house.say("what's on today") == "There's nothing more on the calendar today."


async def test_many_things_are_read_in_parts() -> None:
    many = [
        event(f"Thing {n}", f"2027-01-07T{n + 9:02}:00:00", f"2027-01-07T{n + 9:02}:30:00")
        for n in range(1, 9)
    ]
    house = await talk(only(*many), calendars=ONE, read_at_once=3)
    await house.hold(
        (
            "what's on tomorrow",
            "Tomorrow: Thing 1 at 10 am, Thing 2 at 11 am and Thing 3 at noon, "
            "and 5 more. Shall I go on?",
        ),
        ("yes", ANY),
        # One that is left alone is read with the others.
        ("yes", "Then tomorrow, Thing 7 at 4 pm and Thing 8 at 5 pm."),
    )
    house = await talk(only(*many[:4]), calendars=ONE, read_at_once=3)
    assert await house.key("what's on tomorrow") == "agenda"


async def test_something_that_takes_several_days() -> None:
    trip = event("Trip", "2027-01-05", "2027-01-09")
    house = await talk(only(trip), calendars=ONE)
    assert await house.say("what's on tomorrow") == "Tomorrow: Trip."
    assert await house.say("what's on on Friday") == "On Friday: Trip."
    # An all-day thing ends before the day that Home Assistant gives as its end.
    assert await house.key("what's on on Saturday") == "nothing_on"


@pytest.mark.parametrize("day", ["2027-03-28", "2027-10-31"])
async def test_the_days_when_the_clocks_change(day: str) -> None:
    ha = only(
        event("Early", f"{day}T00:30:00", f"{day}T04:00:00"),
        event("Late", f"{day}T23:00:00", f"{day}T23:30:00"),
    )
    year, month, date = map(int, day.split("-"))
    before = ZonedDateTime(year, month, date - 1, 12, tz=ZONE)
    house = await talk(ha, before, calendars=ONE)
    assert await house.say("what's on tomorrow") == (
        "Tomorrow: Early at 12:30 am and Late at 11 pm."
    )
    fact = (await house.outcome("what's on tomorrow")).facts["things"]  # type: ignore[union-attr]
    assert isinstance(fact, AgendaFact)
    assert [item.iso for item in fact.items] == [day, day]


async def test_what_is_next_and_when_something_is() -> None:
    house = await talk()
    await house.hold(
        ("what's next on the calendar", "Next: on Friday, Dentist at 3 pm."),
        ("when is the dentist", "On Friday, Dentist at 3 pm."),
        ("where is the dentist", "On Friday, Dentist at 3 pm. The place is 12 High Street."),
        (
            "where is the party",
            "The calendar doesn't say where, only when: on Saturday, Party at 10 pm.",
        ),
        ("when's the school play", "On Thursday the 4th of March, School play at 6 pm."),
        ("is the flower show on the calendar", "I can't find flower show on the calendar."),
        # That may be about anything, so another skill gets it.
        ("when is the flower show", None),
        ("where is the milk", None),
    )


async def test_a_calendar_name_finds_what_is_on_it() -> None:
    ha = home()
    ha.calendar("calendar.bins", "Bins", event("Recycling", "2027-01-12", "2027-01-13"))
    ha.calendars[FAMILY].events.pop(0)
    house = await talk(ha, calendars={**USED, "calendar.bins": {}})
    assert await house.say("when do the bins go out") == "On Tuesday, Recycling."


async def test_nothing_ahead() -> None:
    house = await talk(only(), calendars=ONE)
    assert await house.key("what's next on the calendar") == "nothing_ahead"


# Whose.


async def test_my_calendar_is_of_who_asks() -> None:
    house = await talk()
    outcome = await house.outcome("what's on my calendar on Friday")
    assert outcome is not None
    assert outcome.key == "core.ask.person"
    assert await house.say("what's on my calendar on Friday", by("Sam")) == (
        "On Friday: Dentist at 3 pm and Swimming at 6 pm."
    )
    assert await house.say("what am I doing on Friday", by("Alex")) == "On Friday: Dentist at 3 pm."
    assert (
        await house.say("what are we doing on Friday", by("Sam")) == "On Friday: Dentist at 3 pm."
    )


async def test_where_every_calendar_is_everyones_nobody_is_asked_who() -> None:
    house = await talk(only(), calendars=ONE)
    assert await house.key("what's on my calendar today") == "nothing_on"


async def test_what_somebody_else_does() -> None:
    house = await talk()
    await house.hold(
        ("what is Sam doing on Friday", "On Friday: Swimming at 6 pm."),
        ("is Sam free on Friday", "On Friday there's something on: Swimming at 6 pm."),
        ("what's on Sam's calendar this week", "On Friday: Swimming at 6 pm."),
        ("what's on the school calendar in March", ANY),
        # Nobody by that name has a calendar, so it is about something else.
        ("is the washing machine free tomorrow", None),
        ("what is Alex doing on Friday", None),
    )


async def test_a_private_calendar_is_read_to_the_voice_of_its_person_only() -> None:
    house = await talk()
    assert await house.say("what's on my calendar on Saturday", by("Sam")) == (
        "On Saturday: Surprise at noon and Party at 10 pm."
    )
    assert await house.say("when is the surprise", by("Sam")) == "On Saturday, Surprise at noon."
    for other in (HALL, by("Alex"), by("Sam", "claimed")):
        house = await talk()
        # "Nothing" would not be true, and neither its name nor what is on it is said.
        said = await house.say("what is Sam doing on Saturday", other)
        assert said == "That calendar is somebody's own."
        assert await house.say("when is the surprise", other) is None
        assert await house.key("is the surprise on the calendar", other) == "not_found"
        assert await house.key("what's on this weekend", other) == "agenda"


async def test_only_chosen_calendars_are_read() -> None:
    house = await talk(calendars={SCHOOL: {}})
    await house.key("what's on this week")
    asked = {
        cast("Any", sent["target"])["entity_id"]
        for kind, sent in house.ha.sent
        if kind == "call_service"
    }
    assert asked == {SCHOOL}
    house = await talk(calendars={})
    assert await house.say("what's on the calendar today") is None


async def test_a_home_where_every_calendar_is_somebodys() -> None:
    house = await talk(
        calendars={SAMS: {"person": "p1"}, SECRET: {"person": "p1", "private": True}}
    )
    assert await house.say("what's on on Friday") == "On Friday: Swimming at 6 pm."


# Putting something on.


@pytest.mark.parametrize(
    ("text", "said", "start", "end"),
    [
        ("on Friday at three", "on Friday, Party at 3 pm", "08T15:00", "08T16:00"),
        ("on Friday at 3 am", "on Friday, Party at 3 am", "08T03:00", "08T04:00"),
        ("on Friday at nine", "on Friday, Party at 9 am", "08T09:00", "08T10:00"),
        ("today at nine", "today, Party at 9 pm", "06T21:00", "06T22:00"),
        ("on Friday evening at seven", "on Friday, Party at 7 pm", "08T19:00", "08T20:00"),
        ("tomorrow at half past seven pm for two hours", ANY, "07T19:30", "07T21:30"),
        ("tomorrow at quarter to four", ANY, "07T15:45", "07T16:45"),
        ("on Saturday from ten to eleven", ANY, "09T10:00", "09T11:00"),
        ("on Saturday from 10 to 1", ANY, "09T10:00", "09T13:00"),
        ("on Saturday from 7 to 9 pm", ANY, "09T19:00", "09T21:00"),
        ("on Saturday from 10 pm until 2", ANY, "09T22:00", "10T02:00"),
        ("on the 12th at noon", ANY, "12T12:00", "12T13:00"),
        ("tomorrow all day", "tomorrow, Party", "07", "08"),
    ],
)
async def test_adding(text: str, said: str, start: str, end: str) -> None:
    house = await talk(only(), calendars=ONE)
    reply = await house.say(f"add party to the calendar {text}")
    assert reply == (said if said is ANY else f"It's on the calendar: {said}.")
    added = house.ha.calendars[FAMILY].events
    full = [f"2027-01-{at}:00" if "T" in at else f"2027-01-{at}" for at in (start, end)]
    assert [(one["summary"], one["start"], one["end"]) for one in added] == [("Party", *full)]


async def test_what_is_missing_is_asked_for() -> None:
    house = await talk(only(), calendars=ONE)
    await house.hold(
        ("add swimming to the calendar", "Which day is swimming?"),
        ("tomorrow", "What time is swimming tomorrow?"),
        ("at four", "It's on the calendar: tomorrow, Swimming at 4 pm."),
        ("no, at five", "Changed: tomorrow, Swimming at 5 pm."),
        ("on Friday", "Changed: on Friday, Swimming at 5 pm."),
    )
    assert house.ha.on() == ["Swimming @ 2027-01-08T17:00:00"]
    assert await house.key("undo that") == "removed"
    assert house.ha.on() == []
    # There is nothing more to take back.
    assert await house.say("undo that") is None
    await house.hold(
        ("add running to the calendar tomorrow", "What time is running tomorrow?"),
        ("in the morning", "What time is running tomorrow?"),
        ("at seven", "It's on the calendar: tomorrow, Running at 7 am."),
        ("add bins to the calendar tomorrow", "What time is bins tomorrow?"),
        ("all day", "It's on the calendar: tomorrow, Bins."),
    )


async def test_only_what_was_just_added_is_taken_off() -> None:
    mine = event("Dentist", "2027-01-08T15:00:00", "2027-01-08T16:00:00", uid="mine")
    weekly = event("Dentist", "2027-01-08T16:00:00", "2027-01-08T17:00:00", uid="w", rrule="FREQ")
    house = await talk(only(mine, weekly), calendars=ONE)
    assert await house.say("undo that") is None
    await house.key("add dentist to the calendar on Friday at four")
    assert await house.key("undo that") == "removed"
    assert [one["uid"] for one in house.ha.calendars[FAMILY].events] == ["mine", "w"]


async def test_after_a_while_it_is_not_put_right(monkeypatch: pytest.MonkeyPatch) -> None:
    house = await talk(only(), calendars=ONE)
    await house.key("add dentist to the calendar on Friday at four")
    monkeypatch.setattr("seneschal.modules.skill_calendar.DEED_S", -1.0)
    assert await house.say("undo that") is None


async def test_a_calendar_that_cannot_take_things_off() -> None:
    house = await talk(only(features=1), calendars=ONE)
    await house.key("add dentist to the calendar on Friday at four")
    assert await house.key("no, at five") == "stays"
    await house.key("add plumber to the calendar on Friday at four")
    assert await house.key("undo that") == "stays"
    assert len(house.ha.on()) == 2


async def test_where_something_new_goes() -> None:
    house = await talk()
    assert await house.key("add gym to Sam's calendar tomorrow at five") == "added"
    assert house.ha.on(SAMS)[-1] == "Gym @ 2027-01-07T17:00:00"
    assert await house.key("add gym to the school calendar tomorrow at five") == "read_only"
    assert await house.key("add gym to my calendar tomorrow at five") == "core.ask.person"
    assert await house.key("add yoga to my calendar tomorrow at six", by("Sam")) == "added"
    assert "Yoga @ 2027-01-07T18:00:00" in house.ha.on(SAMS)
    # Alex has none, so it goes where everyone's things go.
    assert await house.key("add chess to my calendar tomorrow at six", by("Alex")) == "added"
    assert "Chess @ 2027-01-07T18:00:00" in house.ha.on(FAMILY)
    house = await talk(add_to=SAMS)
    assert await house.key("add gym to the calendar tomorrow at five") == "added"
    assert "Gym @ 2027-01-07T17:00:00" in house.ha.on(SAMS)
    house = await talk(calendars={SCHOOL: {}})
    assert await house.key("add gym to the calendar tomorrow at five") == "read_only"


# When it does not work.


async def test_a_calendar_that_does_not_answer_is_named() -> None:
    ha = home()
    ha.fail[SCHOOL] = HomeAssistantError("failed", "no")
    house = await talk(ha)
    await house.hold(
        (
            "what's on on Friday",
            "On Friday: Dentist at 3 pm. School didn't answer, so there may be more.",
        ),
        ("what's on tomorrow", "I can't see anything tomorrow, but School didn't answer."),
        ("are we free tomorrow", "The calendar looks free tomorrow, but School didn't answer."),
        (
            "is the flower show on the calendar",
            "I can't find flower show, but School didn't answer.",
        ),
        ("what's next on the calendar", ANY),
    )


async def test_no_calendar_answers() -> None:
    ha = home()
    for entity in USED:
        ha.fail[entity] = HomeAssistantError("failed", "no")
    house = await talk(ha)
    assert await house.say("what's on today") == "Sorry, the calendar isn't answering."
    # What may be about anything is left to others.
    assert await house.say("where is the milk") is None
    ha.connected = False
    ha.error = HomeAssistantUnavailable("away")
    outcome = await house.outcome("what's on today")
    assert outcome is not None
    assert outcome.key == "core.ha.unavailable"


async def test_health_names_what_is_missing() -> None:
    skill = CalendarSkill(FakeHost(), CalendarSettings())
    assert skill.health().state == "ok"
    ha = home()
    ha.calendars[SCHOOL].state = "unavailable"
    house = await talk(ha)
    health = house.skill.health()
    assert (health.state, "School" in (health.reason or "")) == ("degraded", True)
    house.ha.connected = False
    assert house.skill.health().state == "down"


async def test_the_choices_on_the_settings_page() -> None:
    house = await talk()
    names = [one.name for one in await house.skill.setting_choices("calendars")]
    assert names == ["Family", "Sam", "Sam's own", "School"]
    names = [one.name for one in await house.skill.setting_choices("add_to")]
    assert "School" not in names
    assert "Family" in names
    assert await house.skill.setting_choices("read_at_once") == []


async def test_it_looks_again() -> None:
    house = Talk(home(), calendars=USED)
    await house.skill.start()
    await asyncio.sleep(0)
    await house.skill.stop()
