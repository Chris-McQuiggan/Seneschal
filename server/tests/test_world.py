"""The world (design 5.5, ADR-025): its files, its calendar's rules, the UK's bank holidays and
the bridges from real facts to world facts."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from whenever import Date, Instant, Weekday

from seneschal.api import RequestContext, WorldState
from seneschal.core.world import (
    BridgesFile,
    Calendar,
    CalendarFile,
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

#: GOV.UK's bank holidays (www.gov.uk/bank-holidays), as month-day.
ENGLAND_AND_WALES = {
    2026: ["01-01", "04-03", "04-06", "05-04", "05-25", "08-31", "12-25", "12-28"],
    2027: ["01-01", "03-26", "03-29", "05-03", "05-31", "08-30", "12-27", "12-28"],
}
SCOTLAND_2026 = [
    "01-01", "01-02", "04-03", "05-04", "05-25", "06-15", "08-03", "11-30", "12-25", "12-28",
]  # fmt: skip
NORTHERN_IRELAND_2026_EXTRA = ["03-17", "07-13"]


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


def test_the_uk_bank_holidays() -> None:
    england = Calendar(CalendarFile(uk_bank_holidays="england_wales"))
    for year, expected in ENGLAND_AND_WALES.items():
        assert days_off(england, year) == expected
    assert days_off(Calendar(CalendarFile(uk_bank_holidays="scotland")), 2026) == SCOTLAND_2026
    ni = days_off(Calendar(CalendarFile(uk_bank_holidays="northern_ireland")), 2026)
    assert sorted(ni) == sorted(ENGLAND_AND_WALES[2026] + NORTHERN_IRELAND_2026_EXTRA)
    # Christmas is still Christmas on its own day, a Saturday in 2027; the day off moves.
    real, _, _, off = england.on(Date(2027, 12, 25))
    assert real == ["uk.christmas_day"]
    assert off == []
    assert england.on(Date(2027, 12, 27))[3] == ["uk.christmas_day"]
    assert england.on(Date(2027, 12, 28))[3] == ["uk.boxing_day"]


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
            "uk_bank_holidays": "england_wales",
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
                {"source": "day", "map": {"uk.christmas_day": {"hall": "feasting"}}},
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
    state = world.state(evening, "Europe/London", {"weather.home": "rainy"})
    assert state == WorldState(
        date="2027-12-25",
        days=("uk.christmas_day",),
        days_off=(),
        events=("feast",),
        event_day={"uk.christmas_day": 1, "feast": 1},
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
        ("'uk.christmas_day' in world.days", True),
        ("world.days_off == []", True),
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
    assert not conditions.parse("'uk.christmas_day' in world.days")({}, bare)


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
                        "uk_bank_holidays": "england_wales",
                        "entries": [
                            {
                                "id": "uk.good_friday",
                                "kind": "real",
                                "name": "Again",
                                "date": {"easter": -2},
                            }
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
    assert world.calendar_file.uk_bank_holidays == "england_wales"
    assert "placeholder" in world.lore
    state = world.state(Instant.from_utc(2027, 12, 28, 9), "Europe/London")
    assert state.days_off == ("uk.boxing_day",)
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
        api.core.known["seneschal"],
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
    assert out["world"]["info"] == {"id": "manor", "name": "The Manor"}
    assert out["names"]["uk.christmas_day"] == "Christmas Day"
    assert out["today"]["facts"]["season"] in {"winter", "spring", "summer", "autumn"}
    assert all(day["date"] > out["today"]["date"] for day in out["coming"])

    edited = dict(out["world"])
    edited["calendar"] = {
        "uk_bank_holidays": "scotland",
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
    assert out["names"]["uk.st_andrews_day"] == "St Andrew's Day"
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
    assert out["world"]["lore"].startswith("# The Manor")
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
