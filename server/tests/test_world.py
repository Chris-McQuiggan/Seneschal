"""The world (design 5.5, ADR-025): its files, its calendar's rules, the holidays read from Home
Assistant and the bridges from real facts to world facts."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import cast

import pytest
from whenever import Date, Instant, Weekday

from seneschal.api import RequestContext, WorldState
from seneschal.core.holidays import read_events
from seneschal.core.world import (
    BridgesFile,
    Calendar,
    CalendarFile,
    HolidayDay,
    WorldError,
    WorldStore,
    easter,
    nth_weekday,
    read_world,
    season,
    time_of_day,
)
from seneschal.modules.responder_templates import conditions
from tests.test_admin_api import Api
from tests.test_archives import upload


def days_off(calendar: Calendar, year: int) -> list[str]:
    found: list[str] = []
    day = Date(year, 1, 1)
    while day.year == year:
        if calendar.on(day)[3]:
            found.append(day.format_iso()[5:])
        day = day.add(days=1)
    return found


def test_easter_and_weekdays() -> None:
    assert [easter(y) for y in (2024, 2025, 2026, 2027, 2038)] == [
        Date(2024, 3, 31),
        Date(2025, 4, 20),
        Date(2026, 4, 5),
        Date(2027, 3, 28),
        Date(2038, 4, 25),
    ]
    assert nth_weekday(2027, 5, Weekday.MONDAY, -1) == Date(2027, 5, 31)
    assert nth_weekday(2027, 5, Weekday.MONDAY, 1) == Date(2027, 5, 3)
    assert nth_weekday(2027, 2, Weekday.MONDAY, 5) is None


#: The Holiday integration's events at the end of 2027, as `calendar.get_events` gives them.
EVENTS_2027 = [
    {"start": "2027-12-25", "end": "2027-12-26", "summary": "Christmas Day", "location": "X"},
    {"start": "2027-12-26", "end": "2027-12-27", "summary": "Boxing Day"},
    {"start": "2027-12-27", "end": "2027-12-28", "summary": "Christmas Day (observed)"},
    {"start": "2027-12-28", "end": "2027-12-29", "summary": "Boxing Day (observed)"},
]


def test_substitute_days_off() -> None:
    """The administrator's own days off, with weekend substitutes as in many countries."""
    calendar = Calendar(
        CalendarFile.model_validate(
            {
                "entries": [
                    {
                        "id": e,
                        "kind": "real",
                        "name": e,
                        "date": {"fixed": {"month": 12, "day": d}},
                        "day_off": True,
                        "substitute": True,
                    }
                    for e, d in (("first", 25), ("second", 26))
                ]
                + [
                    {
                        "id": "spring",
                        "kind": "real",
                        "name": "Spring",
                        "date": {"weekday": {"month": 5, "weekday": "monday", "nth": -1}},
                        "day_off": True,
                    }
                ]
            }
        )
    )
    assert days_off(calendar, 2027) == ["05-31", "12-27", "12-28"]
    # The day is still on its own date, a Saturday in 2027; the day off moves.
    real, _, _, off = calendar.on(Date(2027, 12, 25))
    assert real == ["first"]
    assert off == []
    assert calendar.on(Date(2027, 12, 27))[3] == ["first"]
    assert calendar.on(Date(2027, 12, 28))[3] == ["second"]
    assert days_off(calendar, 2026) == ["05-25", "12-25", "12-28"]


def test_holidays_from_home_assistant() -> None:
    days, names = read_events(EVENTS_2027)
    assert names == {"holiday.christmas_day": "Christmas Day", "holiday.boxing_day": "Boxing Day"}
    assert days[Date(2027, 12, 27)] == [HolidayDay(id="holiday.christmas_day", observed=True)]
    calendar = Calendar(CalendarFile())
    # On its own date it is a real day, and a day off; its substitute is only a day off.
    assert calendar.on(Date(2027, 12, 25), days) == (
        ["holiday.christmas_day"],
        [],
        {"holiday.christmas_day": 1},
        ["holiday.christmas_day"],
    )
    assert calendar.on(Date(2027, 12, 28), days) == ([], [], {}, ["holiday.boxing_day"])
    assert calendar.on(Date(2027, 12, 29), days) == ([], [], {}, [])


def test_events_are_read_with_care() -> None:
    days, names = read_events(
        [
            # Several days, timed, ending at midnight: 1 to 3 August.
            {
                "start": "2027-08-01T00:00:00+01:00",
                "end": "2027-08-04T00:00:00+01:00",
                "summary": "Festival week",
            },
            # Timed, ending in the afternoon: that day too.
            {"start": "2027-09-01T09:00:00", "end": "2027-09-02T17:00:00", "summary": "2nd fair"},
            # No end.
            {"start": "2027-10-01", "summary": "Saint Someone's Day"},
            # Too long to be a holiday, or not an event at all.
            {"start": "2027-01-01", "end": "2027-12-31", "summary": "The year"},
            {"start": "soon", "summary": "Bad"},
            {"start": "2027-13-01", "summary": "Bad"},
            {"start": "2027-01-01", "summary": "  "},
            {"start": "2027-01-01", "summary": "!!!"},
            "not an event",
        ]
    )
    assert [h.number for h in days[Date(2027, 8, 3)]] == [3]
    assert Date(2027, 8, 4) not in days
    assert [h.id for h in days[Date(2027, 9, 2)]] == ["holiday.day_2nd_fair"]
    assert names["holiday.saint_someones_day"] == "Saint Someone's Day"
    assert "holiday.the_year" not in names
    assert names["holiday.day"] == "!!!"
    assert read_events(None) == ({}, {})
    with pytest.raises(ValueError, match="holiday calendar"):
        CalendarFile.model_validate(
            {
                "entries": [
                    {
                        "id": "holiday.mine",
                        "kind": "real",
                        "name": "Mine",
                        "date": {"fixed": {"month": 1, "day": 1}},
                    }
                ]
            }
        )
    with pytest.raises(ValueError, match="pattern"):
        CalendarFile.model_validate({"holidays": "weather.home"})


def test_world_events_and_arcs_repeat_each_year() -> None:
    calendar = Calendar(
        CalendarFile.model_validate(
            {
                "entries": [
                    {
                        "id": "midwinter.feast",
                        "kind": "world",
                        "name": "Midwinter feast",
                        "date": {"fixed": {"month": 12, "day": 30}},
                        "length": 4,
                    },
                    {
                        "id": "sam_birthday",
                        "kind": "real",
                        "name": "A birthday",
                        "date": {"fixed": {"month": 2, "day": 29}},
                    },
                    {
                        "id": "fair",
                        "kind": "world",
                        "name": "Fair",
                        "date": {"on": "2027-06-01"},
                    },
                ]
            }
        )
    )
    _, events, numbers, _ = calendar.on(Date(2028, 1, 2))
    assert events == ["midwinter.feast"]
    assert numbers == {"midwinter.feast": 4}
    assert calendar.on(Date(2027, 12, 30))[2] == {"midwinter.feast": 1}
    assert calendar.on(Date(2028, 1, 3))[1] == []
    assert calendar.on(Date(2028, 2, 29))[0] == ["sam_birthday"]
    assert calendar.on(Date(2027, 6, 1))[1] == ["fair"]
    assert calendar.on(Date(2028, 6, 1))[1] == []


def test_seasons_and_times_of_day() -> None:
    assert [season(Date(2027, m, 1)) for m in (1, 3, 6, 9, 12)] == [
        "winter",
        "spring",
        "summer",
        "autumn",
        "winter",
    ]
    assert [time_of_day(h) for h in (0, 5, 12, 17, 22)] == [
        "night",
        "morning",
        "afternoon",
        "evening",
        "night",
    ]


FILES = {
    "world.json": json.dumps({"id": "manor", "name": "The Manor"}),
    "calendar.json": json.dumps(
        {
            "holidays": "calendar.holidays",
            "entries": [
                {
                    "id": "feast",
                    "kind": "world",
                    "name": "Feast",
                    "date": {"fixed": {"month": 12, "day": 25}},
                }
            ],
        }
    ),
    "bridges.json": json.dumps(
        {
            "bridges": [
                {"source": "season", "map": {"winter": {"grounds": "snow"}}},
                {"source": "time_of_day", "map": {"evening": {"lamps": "lit"}}},
                {"source": "day", "map": {"holiday.christmas_day": {"hall": "feasting"}}},
                {"source": "event", "map": {"feast": {"cooks": "busy"}}},
                {
                    "source": "weather",
                    "entity_id": "weather.home",
                    "map": {"rainy": {"sky": "rain"}},
                },
            ]
        }
    ),
}


def test_the_state_of_the_world() -> None:
    world = read_world(FILES)
    assert world.weather_entities() == ["weather.home"]
    evening = Instant.from_utc(2027, 12, 25, 18)
    holidays, _names = read_events(EVENTS_2027)
    state = world.state(evening, "Europe/London", {"weather.home": "rainy"}, holidays)
    assert state == WorldState(
        date="2027-12-25",
        days=("holiday.christmas_day",),
        days_off=("holiday.christmas_day",),
        events=("feast",),
        event_day={"holiday.christmas_day": 1, "feast": 1},
        facts={
            "grounds": "snow",
            "lamps": "lit",
            "hall": "feasting",
            "cooks": "busy",
            "sky": "rain",
        },
    )
    # The household's time zone decides the date.
    late = world.state(Instant.from_utc(2027, 12, 25, 23, 30), "Pacific/Kiritimati")
    assert late.date == "2027-12-26"
    assert "sky" not in late.facts

    # Packs read it in conditions.
    context = RequestContext(character_id="c", language="en", text="", world=state)
    for source, expected in [
        ("'holiday.christmas_day' in world.days", True),
        ("world.days_off == ['holiday.christmas_day']", True),
        ("world.day.feast == 1", True),
        ("world.sky == 'rain'", True),
        ("world.date", "2027-12-25"),
        ("world.nothing == none", True),
        ("world.day == none", True),
        ("world.sky.deeper == none", True),
    ]:
        value = conditions.value_of(conditions.paths(conditions.parse(source))[0], {}, context)
        if expected is True:
            assert conditions.parse(source)({}, context), source
        else:
            assert value == expected
    bare = RequestContext(character_id="c", language="en", text="")
    assert not conditions.parse("'holiday.christmas_day' in world.days")({}, bare)


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"world.json": "{}"}, "world.json: id"),
        ({"meta.json": json.dumps({"schema_version": 9})}, "schema version 9"),
        ({"lore.md": "x" * 50_001}, "lore.md"),
        ({"LICENCE": "x" * 70_000}, "LICENCE"),
        ({"bridges.json": json.dumps({"bridges": [{"source": "weather", "map": {}}]})}, "weather"),
        (
            {
                "calendar.json": json.dumps(
                    {
                        "entries": [
                            {
                                "id": "x",
                                "kind": "world",
                                "name": "X",
                                "date": {"easter": 1, "on": "2027-01-01"},
                            }
                        ]
                    }
                )
            },
            "one of fixed",
        ),
        (
            {
                "calendar.json": json.dumps(
                    {
                        "entries": [
                            {
                                "id": "good_friday",
                                "kind": "real",
                                "name": n,
                                "date": {"easter": -2},
                            }
                            for n in ("Once", "Again")
                        ],
                    }
                )
            },
            "used twice",
        ),
        (
            {
                "calendar.json": json.dumps(
                    {
                        "entries": [
                            {
                                "id": "x",
                                "kind": "world",
                                "name": "X",
                                "date": {"easter": 1},
                                "day_off": True,
                            }
                        ]
                    }
                )
            },
            "only real days",
        ),
    ],
)
def test_bad_worlds_are_refused_with_the_file_to_blame(
    change: dict[str, str], problem: str
) -> None:
    with pytest.raises(WorldError, match=problem):
        read_world({**FILES, **change})


def test_rules_are_checked() -> None:
    with pytest.raises(ValueError, match="nth"):
        CalendarFile.model_validate(
            {
                "entries": [
                    {
                        "id": "x",
                        "kind": "real",
                        "name": "X",
                        "date": {"weekday": {"month": 1, "weekday": "monday", "nth": 0}},
                    }
                ]
            }
        )
    with pytest.raises(ValueError, match="substitute"):
        CalendarFile.model_validate(
            {
                "entries": [
                    {
                        "id": "x",
                        "kind": "real",
                        "name": "X",
                        "date": {"fixed": {"month": 1, "day": 1}},
                        "substitute": True,
                    }
                ]
            }
        )
    with pytest.raises(WorldError, match="missing"):
        read_world({"world.json": FILES["world.json"]})
    assert BridgesFile().bridges == ()
    feb = Calendar(
        CalendarFile.model_validate(
            {
                "entries": [
                    {
                        "id": "x",
                        "kind": "real",
                        "name": "X",
                        "date": {"fixed": {"month": 2, "day": 31}},
                    }
                ]
            }
        )
    )
    assert feb.on(Date(2027, 3, 3))[0] == []


def test_the_store_seeds_the_shipped_world(tmp_path: Path) -> None:
    store = WorldStore(tmp_path / "world")
    world = store.load()
    assert world is not None
    assert world.info.id == "manor"
    assert world.calendar_file.holidays is None
    assert world.lore.startswith("# The Holo-Scriptorium")
    state = world.state(Instant.from_utc(2027, 12, 28, 9), "Europe/London")
    assert state.days_off == ()
    christmas = world.state(Instant.from_utc(2027, 12, 25, 12), "Europe/London")
    assert christmas.events == ("christmas_feast",)
    easter = world.state(Instant.from_utc(2027, 3, 28, 12), "Europe/London")
    assert easter.events == ("easter_egg_hunt",)
    fair = world.state(Instant.from_utc(2027, 9, 26, 12), "Europe/London")
    assert fair.event_day == {"harvest_fair": 3}
    assert state.facts == {"season": "winter", "time_of_day": "morning"}
    # A file the administrator broke is reported, and nothing else stops.
    (tmp_path / "world" / "calendar.json").write_text("{", encoding="utf-8")
    assert store.load() is None
    assert store.problem.startswith("calendar.json")
    (tmp_path / "world" / "lore.md").write_bytes(b"\xff")
    assert store.load() is None
    assert "unreadable" in store.problem


async def test_the_core_loads_the_world(api: Api) -> None:
    assert api.core.world.world is not None
    assert api.core.health().components["world"].state == "ok"
    reply = await api.core.conversation.handle(
        api.core.known["isabeau"],
        "what is two plus two",
        language="en",
        conversation_id=None,
        device_id=None,
        satellite_id=None,
    )
    assert reply.text


async def test_the_weather_bridge_follows_home_assistant(api: Api) -> None:
    core = api.core
    # The shipped world has no weather bridge, so the core does not follow the weather.
    assert not core.weather_states.following
    assert not [m for m in api.ha.received if m.get("include") == {"domains": ["weather"]}]

    folder = core.config.data_dir / "world"
    (folder / "bridges.json").write_text(FILES["bridges.json"], encoding="utf-8")
    assert core.world.load() is not None
    api.ha.handlers["subscribe_entities"] = lambda _m: None
    await core.weather_states.follow()
    assert core.weather_states.following
    await api.ha.push_to(
        "subscribe_entities",
        {"a": {"weather.home": {"s": "rainy"}, "weather.away": {"s": "sunny"}}},
    )
    for _ in range(100):
        if core.weather_states.states.get("weather.home") == "rainy":
            break
        await asyncio.sleep(0.01)
    state = core._world_state("UTC")  # pyright: ignore[reportPrivateUsage]
    assert state is not None
    assert state.facts["sky"] == "rain"

    api.ha.handlers.pop("subscribe_entities")
    await core.weather_states.follow()
    assert core.health().components["world"].state == "degraded"


async def test_the_world_page(api: Api) -> None:
    status, out = await api.call("GET", "/api/admin/world")
    assert status == 200
    assert out["problem"] is None
    assert out["world"]["info"] == {"id": "manor", "name": "The Holo-Scriptorium"}
    assert out["names"]["christmas_feast"] == "The Christmas feast in the great hall"
    assert out["calendars"] == []
    assert out["today"]["facts"]["season"] in {"winter", "spring", "summer", "autumn"}
    assert all(day["date"] > out["today"]["date"] for day in out["coming"])

    edited = dict(out["world"])
    edited["calendar"] = {
        "entries": [
            {
                "id": "fair",
                "kind": "world",
                "name": "Fair",
                "date": {"easter": 0},
                "length": 3,
            }
        ],
    }
    edited["lore"] = "# A different manor\n"
    edited["licence"] = "CC BY 4.0"
    status, out = await api.call("PUT", "/api/admin/world", edited)
    assert status == 200, out
    folder = api.core.config.data_dir / "world"
    assert (folder / "lore.md").read_text(encoding="utf-8") == "# A different manor\n"
    assert (folder / "LICENCE").exists()
    assert (
        json.loads((folder / "calendar.json").read_text(encoding="utf-8"))["entries"][0]["id"]
        == "fair"
    )

    # Refused whole, with the reason.
    bad = {**edited, "calendar": {"entries": [edited["calendar"]["entries"][0]] * 2}}
    status, problem = await api.call("PUT", "/api/admin/world", bad)
    assert status == 422
    assert "used twice" in problem["error"]["message"]

    # Exported, and imported back after a reset.
    exported = await api.http.get(f"{api.base}/api/admin/world/export", ssl=False)
    assert exported.status == 200
    archive = await exported.read()
    status, out = await api.call("POST", "/api/admin/world/reset")
    assert status == 200
    assert out["world"]["lore"].startswith("# The Holo-Scriptorium")
    assert not (folder / "LICENCE").exists()
    status, out = await upload(api, "/api/admin/world/import", archive, "application/zip")
    assert status == 200, out
    assert out["world"]["lore"] == "# A different manor\n"
    status, out = await upload(api, "/api/admin/world/import", b"not a zip", "application/zip")
    assert (status, out["error"]["code"]) == (422, "invalid_archive")
    status, _ = await upload(api, "/api/admin/world/import", archive, "text/plain")
    assert status == 415
    _, audit = await api.call("GET", "/api/admin/audit")
    for action in ("world.update", "world.export", "world.reset", "world.import"):
        assert action in json.dumps(audit)

    # A broken world says why, and cannot be exported until fixed.
    (folder / "world.json").write_text("{", encoding="utf-8")
    api.core.world.load()
    _, out = await api.call("GET", "/api/admin/world")
    assert out["world"] is None
    assert out["problem"].startswith("world.json")
    exported = await api.http.get(f"{api.base}/api/admin/world/export", ssl=False)
    assert exported.status == 409


async def test_holidays_come_from_home_assistant(api: Api) -> None:
    status, out = await api.call("GET", "/api/admin/world")
    assert status == 200
    asked: list[dict[str, object]] = []

    def get_events(message: dict[str, object]) -> object:
        asked.append(message)
        target = message["target"]
        assert isinstance(target, dict)
        entity = cast("dict[str, str]", target)["entity_id"]
        start = Instant.now().format_iso()[:10]
        return {
            "response": {
                entity: {
                    "events": [{"start": start, "end": start, "summary": "Saint Andrew's Day"}]
                }
            }
        }

    api.ha.handlers["call_service"] = get_events
    edited = dict(out["world"])
    edited["calendar"] = {"holidays": "calendar.holidays", "entries": []}
    status, out = await api.call("PUT", "/api/admin/world", edited)
    assert status == 200, out
    assert out["names"]["holiday.saint_andrews_day"] == "Saint Andrew's Day"
    assert out["holidays_problem"] is None
    assert asked[0]["domain"] == "calendar"
    assert asked[0]["service"] == "get_events"
    assert asked[0]["return_response"] is True
    # Read once a day, and again for another calendar.
    read = len(asked)
    assert read in {2, 3}
    await api.core.housekeep()
    assert len(asked) == read
    api.ha.handlers.pop("call_service")
    await api.core.holidays.refresh()
    assert api.core.health().components["world"].state == "degraded"
    status, out = await api.call("GET", "/api/admin/world")
    assert "calendar.holidays" in out["holidays_problem"]
