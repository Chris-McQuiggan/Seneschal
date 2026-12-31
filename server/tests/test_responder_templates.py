"""core.responder.templates: conditions, fact formatting, packs, choice and fallback (design
6.2)."""

from __future__ import annotations

import itertools
import json
import random
from collections import Counter
from pathlib import Path

import pytest
from whenever import Instant

from seneschal.api import (
    AgendaFact,
    AgendaItem,
    CountFact,
    DateFact,
    DurationFact,
    Fact,
    InstantFact,
    ListFact,
    NumberFact,
    Outcome,
    PersonRef,
    RequestContext,
    Responder,
    RoomFact,
    TextFact,
    TimerItem,
    TimersFact,
    WorldState,
)
from seneschal.api import formatting as fmt
from seneschal.core import markup
from seneschal.core.characters import (
    CharacterStore,
    default_character,
    portrait_problem,
    shipped_cast,
)
from seneschal.modules.responder_templates import (
    ResponderTemplatesSettings,
    TemplateResponder,
    parse_pack,
)
from seneschal.modules.responder_templates import conditions as cond
from tests.fakes.host import FakeHost

CTX = RequestContext(
    character_id="alpha",
    language="en",
    text="",
    area_id="kitchen",
    person=PersonRef(id="p1", name="Sam", source="voice"),
    timezone="Europe/London",
)

FACTS: dict[str, Fact] = {
    "room": RoomFact(area_id="kitchen", name="Kitchen"),
    "duration": DurationFact(ms=330_000),
    "count": CountFact(value=3),
    "level": NumberFact(value="21.5"),
    "names": ListFact(items=("lamp", "fan")),
    "agenda": AgendaFact(items=(AgendaItem(iso="2026-12-16", name="Soup", slot="lunch"),)),
    "timers": TimersFact(items=(TimerItem(name="pasta", length_ms=600_000, left_ms=60_000),)),
    "said": TextFact(value="hello"),
    "when": InstantFact(epoch_ms=0),
}


def check(source: str) -> bool:
    return cond.parse(source)(FACTS, CTX)


# Conditions


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("facts.room == context.room", True),
        ("facts.room != context.room", False),
        ("facts.room.name == 'Kitchen'", True),
        ("facts.duration > 300", True),
        ("facts.duration >= 330 and facts.duration <= 330", True),
        ("facts.duration < 60", False),
        ("facts.count == 3", True),
        ("facts.level > 21", True),
        ("'lamp' in facts.names", True),
        ("'oven' not in facts.names", True),
        ("'ell' in facts.said", True),
        ("facts.count in [1, 2, 3]", True),
        ("person.name == 'Sam' and person.source == 'voice'", True),
        ("person == 'p1'", True),
        ("person.nope == none", True),
        ("facts.missing == none", True),
        ("facts.missing > 3", False),
        ("not facts.missing", True),
        ("not (facts.count == 3 or false)", False),
        ("true and not false", True),
        ('context.language == "en"', True),
        ("context.unknown == none", True),
        ("context.room.deeper == none", True),
        ("facts.room.type == none", True),
        ("facts.room.nothing == none", True),
        ("facts.room.name.more == none", True),
        ("facts.names.items == facts.names", True),
        ("'Soup' in facts.agenda and 'lunch' not in facts.agenda", True),
        ("facts.agenda.items == facts.agenda", True),
        ("'pasta' in facts.timers and 'rice' not in facts.timers", True),
        ("facts.count.unit == None", True),
        ("'b' > 'a'", True),
        ("'b' > 3", False),
        ("3 in 'abc'", False),
        ("facts.when == 0", True),
        ("facts == facts", True),
        ("'it\\'s' == \"it's\"", True),
    ],
)
def test_conditions(source: str, expected: bool) -> None:
    assert check(source) is expected


def test_person_absent() -> None:
    ctx = CTX.model_copy(update={"person": None})
    assert cond.parse("person == none")(FACTS, ctx)
    assert cond.parse("person.name == none")(FACTS, ctx)


@pytest.mark.parametrize(
    "source",
    [
        "__import__('os')",
        "facts.room.name()",
        "facts['room']",
        "open == 1",
        "facts._private",
        "facts.room +",
        "1 ==",
        "(1 == 1",
        "facts.room == 1 extra",
        "facts.room ; 1",
        "[1, 2",
        "facts. == 1",
        "x" * 501,
        "not " * 40 + "true",
        "(" * 40 + "1" + ")" * 40,
    ],
)
def test_bad_conditions_rejected(source: str) -> None:
    with pytest.raises(cond.ConditionError):
        cond.parse(source)


# Formatting


@pytest.mark.parametrize(
    ("n", "words"),
    [
        (0, "zero"),
        (7, "seven"),
        (21, "twenty-one"),
        (40, "forty"),
        (100, "one hundred"),
        (115, "one hundred and fifteen"),
        (1000, "one thousand"),
        (1005, "one thousand and five"),
        (2345, "two thousand three hundred and forty-five"),
        (-3, "minus three"),
        (1_000_000, "1000000"),
    ],
)
def test_number_words(n: int, words: str) -> None:
    assert fmt.number_words(n) == words


@pytest.mark.parametrize(
    ("seconds", "words"),
    [
        (0, "no time at all"),
        (1, "one second"),
        (30, "half a minute"),
        (45, "forty-five seconds"),
        (60, "one minute"),
        (90, "one and a half minutes"),
        (330, "five and a half minutes"),
        (1800, "half an hour"),
        (3600, "one hour"),
        (5400, "one and a half hours"),
        (3725, "one hour, two minutes and five seconds"),
        (7260, "two hours and one minute"),
    ],
)
def test_duration(seconds: int, words: str) -> None:
    assert fmt.duration(seconds * 1000) == words


def test_clock() -> None:
    assert fmt.clock(0, 0) == "midnight"
    assert fmt.clock(12, 0) == "noon"
    assert fmt.clock(7, 0) == "7 am"
    assert fmt.clock(15, 45) == "3:45 pm"
    assert fmt.clock(0, 5) == "12:05 am"


NOW = Instant.from_utc(2026, 12, 16, 10, 0)  # a Wednesday


def at(day: int, hour: int, month: int = 12, year: int = 2026) -> int:
    return Instant.from_utc(year, month, day, hour, 0).timestamp(unit="millisecond")


def test_instant_relative() -> None:
    zone = "Europe/London"
    assert fmt.instant(at(16, 15), zone, NOW) == "at 3 pm"
    assert fmt.instant(at(17, 7), zone, NOW) == "tomorrow at 7 am"
    assert fmt.instant(at(15, 7), zone, NOW) == "yesterday at 7 am"
    assert fmt.instant(at(19, 9), zone, NOW) == "on Saturday at 9 am"
    assert fmt.instant(at(30, 9), zone, NOW) == "on 30 December at 9 am"
    assert fmt.instant(at(2, 9, 1, 2027), zone, NOW) == "on 2 January at 9 am"
    assert fmt.instant(at(2, 9, 8, 2027), zone, NOW) == "on 2 August 2027 at 10 am"
    assert fmt.instant(at(16, 15), "Not/AZone", NOW) == "at 3 pm"
    assert fmt.instant(at(16, 15), "America/New_York", NOW) == "at 10 am"
    assert fmt.instant(at(16, 15), zone).startswith(("at", "on", "tomorrow", "yesterday"))


def agenda(*items: tuple[str, str, str | None]) -> AgendaFact:
    """What there is on days of December 2026, each as its day, its name and what it is for."""
    return AgendaFact(
        items=tuple(AgendaItem(iso=f"2026-12-{day}", name=n, slot=s) for day, n, s in items)
    )


@pytest.mark.parametrize(
    ("iso", "said"),
    [
        ("2026-12-16", "today"),
        ("2026-12-17", "tomorrow"),
        ("2026-12-15", "yesterday"),
        ("2026-12-18", "Friday"),
        ("2026-12-22", "Tuesday"),
        ("2026-12-23", "Wednesday the 23rd of December"),
        ("2026-12-14", "Monday the 14th of December"),
        ("2027-01-02", "Saturday the 2nd of January"),
        ("2027-08-07", "Saturday the 7th of August 2027"),
        ("2025-12-20", "Saturday the 20th of December 2025"),
    ],
)
def test_a_day_that_is_near_is_said_by_name(iso: str, said: str) -> None:
    zone = "Europe/London"
    day = DateFact(iso=iso)
    assert fmt.fact(day, zone, NOW, "relative") == said
    # "On" is said only before a day without a word of its own.
    own = said in {"today", "tomorrow", "yesterday"}
    facts = {"date": day}
    line = fmt.render("Nothing on {date:relative}.", facts, zone, NOW)
    assert line == (f"Nothing {said}." if own else f"Nothing on {said}.")
    line = fmt.render("On {date:relative}: soup.", facts, zone, NOW)
    assert line == (f"{said.capitalize()}: soup." if own else f"On {said}: soup.")
    # It ends no other word, and the other formats keep it.
    assert fmt.render("Upon {date:relative}", facts, zone, NOW) == f"Upon {said}"
    assert fmt.render("on {date:day}", facts, zone, NOW).startswith("on ")


def test_an_instants_day_is_the_households() -> None:
    late = InstantFact(epoch_ms=at(16, 23))
    assert fmt.fact(late, "Europe/London", NOW, "relative") == "today"
    assert fmt.fact(late, "Asia/Tokyo", NOW, "relative") == "tomorrow"


@pytest.mark.parametrize(
    ("items", "said"),
    [
        ([("16", "Soup", None)], "Soup"),
        ([("16", "Soup", None), ("16", "Garlic bread", "side")], "Soup and Garlic bread as a side"),
        (
            [("16", "Leftovers", "lunch"), ("16", "Pie", "dinner")],
            "Leftovers for lunch and Pie for dinner",
        ),
        # What several names share is clear.
        (
            [("16", "Leftovers", "lunch"), ("16", "Pie", "dinner"), ("16", "Peas", "dinner")],
            "Leftovers for lunch, and Pie and Peas for dinner",
        ),
        (
            [
                ("16", "Toast", "breakfast"),
                ("16", "Nuts", "snack"),
                ("16", "Pie", "dinner"),
                ("16", "Lemonade", "drink"),
            ],
            "Toast for breakfast, Nuts as a snack, Pie for dinner and Lemonade to drink",
        ),
        (
            [
                ("16", "Soup", None),
                ("17", "Pie", None),
                ("18", "Eggs", "lunch"),
                ("18", "Pasta", None),
            ],
            "today, Soup; tomorrow, Pie; and on Friday, Eggs for lunch and Pasta",
        ),
        (
            [("17", "Pie", None), ("30", "Soup", None)],
            "tomorrow, Pie; and on Wednesday the 30th of December, Soup",
        ),
        ([], ""),
    ],
)
def test_an_agenda_is_said_by_day(items: list[tuple[str, str, str | None]], said: str) -> None:
    assert fmt.fact(agenda(*items), "Europe/London", NOW) == said


def test_an_agenda_whose_line_says_which_week() -> None:
    def said(*items: tuple[str, str, str | None]) -> str:
        return fmt.render("{plan:day}", {"plan": agenda(*items)}, "Europe/London", NOW)

    assert said(("22", "Soup", None)) == "on Tuesday, Soup"
    assert said(("16", "Soup", None)) == "today, Soup"
    assert (
        said(("17", "Pie", None), ("23", "Soup", "lunch"))
        == "tomorrow, Pie; and on Wednesday, Soup for lunch"
    )


BOOKS = AgendaItem(iso="2026-12-14", name="return the books", late=True)
PLUMBER = AgendaItem(iso="2026-12-16", name="ring the plumber", at_ms=at(16, 15))
CAR = AgendaItem(iso="2026-12-18", name="wash the car")
FENCE = AgendaItem(name="paint the fence")
TAP = AgendaItem(name="fix the tap")


@pytest.mark.parametrize(
    ("items", "spec", "said"),
    [
        # A list without any days is only what is on it.
        ([FENCE, TAP], None, "paint the fence and fix the tap"),
        ([FENCE, TAP], "relative", "paint the fence and fix the tap"),
        ([TAP], "day", "fix the tap"),
        (
            [BOOKS, PLUMBER, CAR, FENCE, TAP],
            None,
            "overdue, return the books; today, ring the plumber at 3 pm; on Friday, wash the car; "
            "and with no day set, paint the fence and fix the tap",
        ),
        ([CAR, FENCE], None, "on Friday, wash the car; and with no day set, paint the fence"),
        # What is overdue is always said to be. The only day is, when a line wants it.
        ([BOOKS], None, "overdue, return the books"),
        ([BOOKS, PLUMBER], None, "overdue, return the books; and today, ring the plumber at 3 pm"),
        ([PLUMBER], None, "ring the plumber at 3 pm"),
        ([PLUMBER], "relative", "today, ring the plumber at 3 pm"),
        ([CAR], "relative", "on Friday, wash the car"),
        # A time is only said with its day.
        (
            [PLUMBER.model_copy(update={"late": True}), BOOKS.model_copy(update={"at_ms": 0})],
            None,
            "overdue, ring the plumber at 3 pm and return the books",
        ),
    ],
)
def test_tasks_are_said_by_day(items: list[AgendaItem], spec: str | None, said: str) -> None:
    assert fmt.fact(AgendaFact(items=tuple(items)), "UTC", NOW, spec) == said


def test_a_time_in_an_agenda_is_the_households() -> None:
    fact = AgendaFact(items=(PLUMBER,))
    assert fmt.fact(fact, "Europe/Berlin", NOW) == "ring the plumber at 4 pm"


def test_what_has_begun_is_said_with_its_end() -> None:
    begun = PLUMBER.model_copy(update={"at_ms": None, "until_ms": PLUMBER.at_ms})
    fact = AgendaFact(items=(begun,))
    assert fmt.fact(fact, "Europe/Berlin", NOW) == "ring the plumber until 4 pm"


def timers(*items: tuple[str | None, float, float] | TimerItem) -> TimersFact:
    """Timers, each as its name, its length and what is left, in minutes."""
    return TimersFact(
        items=tuple(
            item
            if isinstance(item, TimerItem)
            else TimerItem(
                name=item[0], length_ms=round(item[1] * 60_000), left_ms=round(item[2] * 60_000)
            )
            for item in items
        )
    )


@pytest.mark.parametrize(
    ("items", "called", "said"),
    [
        ([("pasta", 10, 4)], "the pasta timer", "four minutes on the pasta timer"),
        ([(None, 10, 1)], "the ten minute timer", "one minute on the ten minute timer"),
        (
            [(None, 30, 1.5), ("rice", 12, 12)],
            "the half hour timer and the rice timer",
            "one and a half minutes on the half hour timer and twelve minutes on the rice timer",
        ),
        # A name that another has too tells nothing.
        (
            [("egg", 5, 2), ("Egg", 6, 3), ("tea", 4, 4)],
            "the five minute egg timer, the six minute Egg timer and the tea timer",
            "two minutes on the five minute egg timer, three minutes on the six minute Egg timer "
            "and four minutes on the tea timer",
        ),
    ],
)
def test_timers_are_said_by_name_or_length(
    items: list[tuple[str | None, float, float]], called: str, said: str
) -> None:
    fact = timers(*items)
    assert fmt.fact(fact, "UTC", spec="names") == called
    assert fmt.fact(fact, "UTC", spec="or") == called.replace(" and ", " or ")
    assert fmt.fact(fact, "UTC") == said


def test_timers_that_are_paused_or_in_another_room() -> None:
    rice = TimerItem(name="rice", length_ms=600_000, left_ms=300_000, paused=True)
    cake = TimerItem(name="cake", length_ms=3_600_000, left_ms=900_000, room="Kitchen")
    assert fmt.fact(timers(rice), "UTC") == "the rice timer is paused with five minutes left"
    said = fmt.fact(timers(rice, cake), "UTC")
    assert said == (
        "fifteen minutes on the cake timer in the Kitchen, and the rice timer is paused with "
        "five minutes left"
    )
    # A name that is said of one in each room needs no length.
    here = TimerItem(name="cake", length_ms=600_000, left_ms=60_000)
    assert fmt.fact(timers(here, cake), "UTC", spec="names") == (
        "the cake timer and the cake timer in the Kitchen"
    )
    assert fmt.fact(timers(), "UTC") == ""


def test_fact_formatting() -> None:
    zone = "UTC"
    assert fmt.fact(TextFact(value="hi"), zone) == "hi"
    assert fmt.fact(CountFact(value=1, unit="light"), zone) == "1 light"
    assert fmt.fact(CountFact(value=3, unit="light"), zone) == "3 lights"
    assert fmt.fact(CountFact(value=2, unit="lens"), zone) == "2 lens"
    assert fmt.fact(CountFact(value=4), zone) == "4"
    assert fmt.fact(NumberFact(value="21.50", unit="degrees"), zone) == "21.5 degrees"
    assert fmt.fact(NumberFact(value="1E+2"), zone) == "100"
    assert fmt.fact(NumberFact(value="-0.0"), zone) == "0"
    assert fmt.fact(NumberFact(value="about ten"), zone) == "about ten"
    assert fmt.fact(DurationFact(ms=60_000), zone) == "one minute"
    assert fmt.fact(RoomFact(area_id="k", name="Kitchen"), zone) == "Kitchen"
    assert fmt.fact(ListFact(items=("a",)), zone) == "a"
    assert fmt.fact(ListFact(items=("a", "b", "c")), zone) == "a, b and c"
    assert fmt.fact(InstantFact(epoch_ms=at(16, 15)), zone, NOW) == "at 3 pm"


@pytest.mark.parametrize(
    ("line", "names", "said"),
    [
        ("It's dark in the {room}.", ["Kitchen"], "It's dark in the Kitchen."),
        ("It's dark in the {room}.", ["The den"], "It's dark in The den."),
        ("It's dark in the {room}.", ["Sam's bedroom"], "It's dark in Sam's bedroom."),
        (
            "It's dark in the {room}.",
            ["Uncle Bob\u2019s room"],
            "It's dark in Uncle Bob\u2019s room.",
        ),
        ("It's dark in the {room}.", ["James' study"], "It's dark in James' study."),
        ("It's dark in the {room}.", ["Children's room"], "It's dark in the Children's room."),
        ("It's dark in the {room}.", ["Boys' room"], "It's dark in the Boys' room."),
        ("It's dark in the {room}.", ["My study"], "It's dark in My study."),
        ("It's dark in the {room}.", ["Bedroom 2"], "It's dark in Bedroom 2."),
        ("It's dark in the {room}.", ["Bedroom two"], "It's dark in Bedroom two."),
        ("It's dark in the {room}.", ["Studio B"], "It's dark in Studio B."),
        ("It's dark in the {room}.", ["Upstairs"], "It's dark upstairs."),
        ("Music plays in the {room}.", ["Everywhere"], "Music plays everywhere."),
        ("It's dark in the {room}.", ["Upstairs landing"], "It's dark on the Upstairs landing."),
        ("It's dark in the {room}.", ["First floor"], "It's dark on the First floor."),
        ("It's dark in the {room}.", ["Floor 2"], "It's dark on Floor 2."),
        ("I'm off to the {room}.", ["Landing"], "I'm off to the Landing."),
        ("A message from the {room}.", ["Outside"], "A message from outside."),
        ("Off to the {room} I go.", ["Outside"], "Off outside I go."),
        # What follows the name may want the article back.
        ("The {room} lights are on.", ["Upstairs"], "The Upstairs lights are on."),
        ("The {room} lights are on.", ["Bedroom 2"], "The Bedroom 2 lights are on."),
        ("The {room} lights are on.", ["Sam's bedroom"], "Sam's bedroom lights are on."),
        # A time that is its own name.
        ("Nothing for the {room}.", ["next week"], "Nothing for next week."),
        ("Nothing for the {room}.", ["week"], "Nothing for the week."),
        ("Nothing for the {room}.", ["next few days"], "Nothing for the next few days."),
        # A sentence still starts with a capital.
        ("[nod] The {room}, then.", ["outside"], "[nod] Outside, then."),
        ("The {room}, then.", ["mum's room"], "Mum's room, then."),
        # Each name of a list has its own.
        ("I'll ring it in the {room}.", ["Hall"], "I'll ring it in the Hall."),
        (
            "I'll ring it in the {room}.",
            ["Hall", "Sam's bedroom", "Attic"],
            "I'll ring it in the Hall, Sam's bedroom and the Attic.",
        ),
        (
            "I'll ring it in the {room}.",
            ["Upstairs", "Hall"],
            "I'll ring it upstairs and in the Hall.",
        ),
        (
            "I'll ring it in the {room}.",
            ["Hall", "Landing"],
            "I'll ring it in the Hall and on the Landing.",
        ),
        ("The {room:or}?", ["Hall", "Attic"], "The Hall or the Attic?"),
        # Without "the" before it, a name is said as it is.
        ("{room} lights, on.", ["The den"], "The den lights, on."),
        ("Breathe in {room}.", ["Kitchen"], "Breathe in Kitchen."),
    ],
)
def test_the_is_said_only_where_a_name_wants_it(line: str, names: list[str], said: str) -> None:
    listed = ListFact(items=tuple(names))
    assert fmt.render(line, {"room": listed}, "UTC") == said
    if len(names) == 1:
        text, room = TextFact(value=names[0]), RoomFact(area_id="r", name=names[0])
        assert fmt.render(line, {"room": text}, "UTC") == said
        assert fmt.render(line, {"room": room}, "UTC") == said


def test_the_before_what_is_no_name_stays() -> None:
    facts = {"n": CountFact(value=2, unit="light"), "now": InstantFact(epoch_ms=at(16, 15))}
    said = fmt.render("The {n} and the {now:time}.", facts, "UTC", NOW)
    assert said == "The 2 lights and the 3 pm."
    assert fmt.render("the {{n}}", facts, "UTC") == "the {n}"
    assert fmt.render("In the {room}.", {"room": ListFact(items=())}, "UTC") == "In the ."


# Packs


def test_parse_pack_problems() -> None:
    assert parse_pack("{")[1][0].startswith("not valid JSON")
    assert parse_pack('{"a.b": [], "a.b": []}')[1][0].startswith("not valid JSON")
    assert parse_pack("[]")[1] == ["a pack is an object of outcome keys"]
    text = json.dumps(
        {
            "Bad Key": [{"say": "x"}],
            "a.b": {"say": "x"},
            "c.d": [
                {"say": "fine {x}"},
                {"say": "", "weight": 1},
                {"say": "x", "weight": 0},
                {"say": "x", "extra": 1},
                {"say": "a { b"},
                {"say": "x", "when": "open()"},
                {"say": ["ok", " "]},
                {"say": []},
                {"say": "y" * 1001},
            ],
        }
    )
    pack, problems = parse_pack(text)
    assert list(pack) == ["c.d"]
    assert [v.line for v in pack["c.d"]] == ["fine {x}", "ok"]
    assert len(problems) == 10
    assert problems[0] == "Bad Key: not an outcome key"
    assert problems[1] == "a.b: expected a list of variants"


def responder(packs: dict[str, object], seed: int = 1, **settings: int) -> TemplateResponder:
    r = TemplateResponder(
        FakeHost(),
        ResponderTemplatesSettings.model_validate(settings),
        rng=random.Random(seed),
    )
    assert r.load_packs("alpha", {"en": json.dumps(packs)}) == ()
    return r


def say(r: TemplateResponder, key: str, ctx: RequestContext = CTX, **facts: Fact) -> str | None:
    return r.respond(Outcome(key=key, facts=facts), ctx)


def test_is_a_responder_with_a_manifest() -> None:
    r = responder({})
    assert isinstance(r, Responder)
    assert r.manifest().kinds == ("responder",)
    assert r.health().state == "ok"


def test_conditions_choose_the_line() -> None:
    r = responder(
        {
            "core.timer.started": [
                {"when": "facts.room == context.room", "say": "{duration} on the clock."},
                {"when": "facts.room != context.room", "say": "{duration} in the {room}."},
            ]
        }
    )
    here = RoomFact(area_id="kitchen", name="kitchen")
    there = RoomFact(area_id="hall", name="hall")
    d = DurationFact(ms=90_000)
    assert (
        say(r, "core.timer.started", duration=d, room=here)
        == "One and a half minutes on the clock."
    )
    assert (
        say(r, "core.timer.started", duration=d, room=there)
        == "One and a half minutes in the hall."
    )


def test_lines_say_the_next_sunrise_and_sunset_when_known() -> None:
    """`{sunset}` is the world's next sunset while Home Assistant reports it; without it, the
    line is skipped, and an outcome's own fact of the name comes first."""
    r = responder(
        {
            "a.b": [
                {"say": "The sun sets at {sunset:time}."},
                {"when": "world.sunset == none", "say": "No sun today."},
            ]
        }
    )
    sunset = Instant.from_utc(2027, 12, 21, 15, 55).timestamp(unit="millisecond")
    known = CTX.model_copy(update={"world": WorldState(date="2027-12-21", sunset_ms=sunset)})
    assert say(r, "a.b", known) == "The sun sets at 3:55 pm."
    unknown = CTX.model_copy(update={"world": WorldState(date="2027-12-21")})
    for _ in range(5):
        assert say(r, "a.b", unknown) == "No sun today."
    own = InstantFact.of(Instant.from_utc(2027, 12, 21, 16, 30))
    assert say(r, "a.b", known, sunset=own) == "The sun sets at 4:30 pm."
    assert cond.parse("world.sunset > 0")({}, known)


def test_placeholders_need_their_facts_and_braces_escape() -> None:
    r = responder({"a.b": [{"say": "Hello {name}."}, {"say": "{{literal}} hello."}]})
    for _ in range(5):
        assert say(r, "a.b") == "{literal} hello."
    assert say(r, "a.b", name=TextFact(value="Sam")) in {"Hello Sam.", "{literal} hello."}


def test_fallback_to_parent_then_default_then_none() -> None:
    r = responder({"core.ha.error": [{"say": "Parent."}], "_default": [{"say": "Default."}]})
    assert say(r, "core.ha.error.timeout") == "Parent."
    assert say(r, "other.key") == "Default."
    assert responder({}).respond(Outcome(key="x.y"), CTX) is None


def test_say_list_expands_like_separate_variants() -> None:
    listed = responder({"a.b": [{"say": ["one", "two", "three"], "weight": 2}]}, seed=7)
    separate = responder(
        {"a.b": [{"say": s, "weight": 2} for s in ("one", "two", "three")]}, seed=7
    )
    assert [say(listed, "a.b") for _ in range(30)] == [say(separate, "a.b") for _ in range(30)]


def test_avoids_recent_repeats() -> None:
    r = responder({"a.b": [{"say": ["one", "two", "three", "four"]}]}, avoid_repeats=3)
    lines = [say(r, "a.b") for _ in range(40)]
    for i in range(3, len(lines)):
        assert lines[i] not in lines[i - 3 : i]


def test_a_few_lines_take_turns() -> None:
    """Fewer lines than `avoid_repeats`: still never the same one twice in a row."""
    r = responder({"a.b": [{"say": ["one", "two", "three"]}]}, avoid_repeats=3)
    lines = [say(r, "a.b") for _ in range(40)]
    assert all(a != b for a, b in itertools.pairwise(lines))


def test_repeats_allowed_when_nothing_else_fits() -> None:
    r = responder({"a.b": [{"say": "only"}]}, avoid_repeats=3)
    assert [say(r, "a.b") for _ in range(3)] == ["only"] * 3
    r0 = responder({"a.b": [{"say": ["x", "y"]}]}, avoid_repeats=0)
    assert {say(r0, "a.b") for _ in range(30)} == {"x", "y"}


def test_weights() -> None:
    # With two lines, avoiding repeats alternates them, so weights show only without it.
    r = responder(
        {"a.b": [{"say": "rare", "weight": 1}, {"say": "common", "weight": 9}]}, avoid_repeats=0
    )
    counts = Counter(say(r, "a.b") for _ in range(2000))
    assert counts["common"] > counts["rare"] * 5


def test_locale_resolution() -> None:
    r = TemplateResponder(FakeHost(), ResponderTemplatesSettings())
    packs = {"en-GB": json.dumps({"a.b": [{"say": "British"}]})}
    r.load_packs("alpha", packs)
    assert r.respond(Outcome(key="a.b"), CTX) == "British"
    assert r.respond(Outcome(key="a.b"), CTX.model_copy(update={"language": "en_GB"})) == "British"
    assert r.respond(Outcome(key="a.b"), CTX.model_copy(update={"language": "fr"})) is None
    assert r.respond(Outcome(key="a.b"), CTX.model_copy(update={"character_id": "x"})) is None


def test_bad_pack_degrades_health() -> None:
    host = FakeHost()
    r = TemplateResponder(host, ResponderTemplatesSettings())
    problems = r.load_packs("alpha", {"en": "{"})
    assert problems
    assert r.health().state == "degraded"
    assert host.reports[-1].state == "degraded"
    r.load_packs("alpha", {"en": "{}"})
    assert r.health().state == "ok"


def test_shipped_default_pack_is_clean(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path)
    [character] = store.load()
    assert character == default_character()
    packs = store.packs(character.id)
    assert set(packs) == {"en"}
    r = TemplateResponder(FakeHost(), ResponderTemplatesSettings())
    assert r.load_packs(character.id, packs) == ()
    ctx = CTX.model_copy(update={"character_id": character.id})
    speech = TextFact(value="Turned on the light")
    empty = TextFact(value="")
    for _ in range(10):
        answer = r.respond(Outcome(key="core.ha.query_answer", facts={"ha_speech": speech}), ctx)
        assert answer == "Turned on the light"
        # HA's action speech may be an answer ("10:51 PM"), so it is said as it is.
        done = r.respond(Outcome(key="core.ha.done", facts={"ha_speech": speech}), ctx)
        assert done == "Turned on the light"
        bare = r.respond(Outcome(key="core.ha.done", facts={"ha_speech": empty}), ctx)
        assert bare is not None
        assert "{" not in bare
    for key in (
        "core.ha.no_match",
        "core.ha.unavailable",
        "core.stt.unavailable",
        "core.error.internal",
        "x.y",
    ):
        line = r.respond(Outcome(key=key), ctx)
        assert line
        assert markup.plain(line) == markup.plain(line).strip()
        assert "[" not in markup.plain(line)


@pytest.mark.parametrize("character_id", sorted(shipped_cast()))
def test_the_shipped_cast_packs(character_id: str) -> None:
    """Every shipped character's packs load cleanly, say something for every outcome, and give
    the Christmas line on Christmas Day only (acceptance criterion 12)."""
    shipped = shipped_cast()[character_id]
    assert set(shipped.packs) == {"en"}
    assert shipped.portrait is not None
    assert portrait_problem(shipped.portrait) is None
    r = TemplateResponder(FakeHost(), ResponderTemplatesSettings())
    assert r.load_packs(character_id, shipped.packs) == ()
    keys = set(json.loads(shipped.packs["en"]))
    assert keys == set(json.loads(shipped_cast()["isabeau"].packs["en"]))
    ctx = CTX.model_copy(update={"character_id": character_id})
    christmas = ctx.model_copy(
        update={"world": WorldState(date="2027-12-25", events=("christmas_feast",))}
    )
    ordinary = ctx.model_copy(update={"world": WorldState(date="2027-12-24")})
    date = Outcome(key="core.clock.date", facts={"date": DateFact(iso="2027-12-25")})
    for _ in range(8):
        assert "great hall" in markup.plain(r.respond(date, christmas) or "")
        assert "great hall" not in markup.plain(r.respond(date, ordinary) or "")
        assert "great hall" not in markup.plain(r.respond(date, ctx) or "")


def test_unreadable_pack_is_a_notice(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path)
    store.load()
    (tmp_path / "isabeau" / "packs" / "fr.json").write_bytes(b"\xff\xfe")
    assert set(store.packs("isabeau")) == {"en"}
    assert store.notices
