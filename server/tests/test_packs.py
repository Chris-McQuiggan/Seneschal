"""The pack editor's catalogue, sample facts and line previews (design 6.2)."""

from __future__ import annotations

import json
from importlib.metadata import entry_points

from whenever import Instant

from seneschal.api import (
    AgendaFact,
    DateFact,
    DurationFact,
    FactSpec,
    InstantFact,
    ListFact,
    Manifest,
    NumberFact,
    Outcome,
    OutcomeSpec,
    PackEditor,
    RequestContext,
    TextFact,
    TimersFact,
)
from seneschal.core.characters import shipped_cast
from seneschal.core.modules import ENTRY_POINT_GROUP
from seneschal.core.packs import (
    SAMPLE_ROOM,
    CatalogueEntry,
    catalogue,
    sample_fact,
    sample_facts,
)
from seneschal.core.responder import BARE_LINES, PLAIN_LINES
from seneschal.modules.responder_templates import ResponderTemplatesSettings, TemplateResponder
from tests.fakes.host import FakeHost

NOW = Instant.from_utc(2026, 12, 17, 9, 30)
CTX = RequestContext(
    character_id="alpha", language="en", text="", area_id="kitchen", timezone="Europe/London"
)


def manifest(module_id: str, *outcomes: OutcomeSpec) -> Manifest:
    return Manifest(id=module_id, version="1", api=0, kinds=("skill",), outcomes=outcomes)


def test_catalogue_joins_modules_and_the_core() -> None:
    entries = catalogue(
        [
            manifest(
                "skill.one",
                OutcomeSpec(key="one.done", facts={"n": FactSpec(type="count")}),
                OutcomeSpec(key="one.error.*", description="errors"),
            ),
            manifest("skill.two", OutcomeSpec(key="one.done"), OutcomeSpec(key="two.done")),
        ]
    )
    by_key = {e.key: e for e in entries}
    assert [e.key for e in entries] == sorted(by_key)
    assert {
        "core.error.internal",
        "core.voice.unavailable",
        "core.stt.unavailable",
    } <= by_key.keys()
    assert by_key["one.done"].source == "skill.one"  # the first declaration wins
    assert by_key["one.done"].facts["n"].type == "count"
    assert by_key["one.error"].family
    assert by_key["one.error"].description == "errors"
    assert by_key["two.done"].source == "skill.two"


def test_every_built_in_outcome_is_declared() -> None:
    from seneschal.core.responder import PLAIN_LINES
    from seneschal.modules.skill_calendar import CalendarSkill
    from seneschal.modules.skill_calls import CallsSkill
    from seneschal.modules.skill_chat import ChatSkill
    from seneschal.modules.skill_clock import ClockSkill
    from seneschal.modules.skill_devices import DevicesSkill
    from seneschal.modules.skill_display import DisplaySkill
    from seneschal.modules.skill_feedback import FeedbackSkill
    from seneschal.modules.skill_homeassistant import HomeAssistantSkill
    from seneschal.modules.skill_lists import ListsSkill
    from seneschal.modules.skill_maths import MathsSkill
    from seneschal.modules.skill_mealie import MealieSkill
    from seneschal.modules.skill_music_assistant import MusicSkill
    from seneschal.modules.skill_random import RandomSkill
    from seneschal.modules.skill_reminders import RemindersSkill
    from seneschal.modules.skill_timers import TimersSkill
    from seneschal.modules.skill_weather import WeatherSkill

    skills = (
        CalendarSkill,
        CallsSkill,
        ChatSkill,
        ClockSkill,
        DevicesSkill,
        DisplaySkill,
        FeedbackSkill,
        HomeAssistantSkill,
        ListsSkill,
        MathsSkill,
        MealieSkill,
        MusicSkill,
        RandomSkill,
        RemindersSkill,
        TimersSkill,
        WeatherSkill,
    )
    keys = {e.key for e in catalogue([s.manifest() for s in skills])}
    assert set(PLAIN_LINES) <= keys


def test_sample_facts_by_type_and_example() -> None:
    specs = {
        "text": FactSpec(type="text"),
        "named": FactSpec(type="text", example=TextFact(value="the front door")),
        "count": FactSpec(type="count"),
        "number": FactSpec(type="number"),
        "duration": FactSpec(type="duration"),
        "instant": FactSpec(type="instant"),
        "date": FactSpec(type="date"),
        "room": FactSpec(type="room"),
        "list": FactSpec(type="list"),
        "agenda": FactSpec(type="agenda"),
        "timers": FactSpec(type="timers"),
        "maybe": FactSpec(type="count", optional=True),
    }
    entry = CatalogueEntry(key="a.b", source="test", facts=specs)
    facts = sample_facts(entry, NOW, "Europe/London")
    assert facts["text"] == TextFact(value="text")
    assert facts["named"] == TextFact(value="the front door")
    assert facts["number"] == NumberFact(value="2.5")
    assert facts["duration"] == DurationFact(ms=330_000)
    assert facts["instant"] == InstantFact.of(NOW)
    assert facts["date"] == DateFact(iso="2026-12-17")
    assert facts["room"] == SAMPLE_ROOM
    assert isinstance(facts["list"], ListFact)
    assert isinstance(facts["agenda"], AgendaFact)
    assert [item.iso for item in facts["agenda"].items] == ["2026-12-17", "2026-12-18"]
    assert isinstance(facts["timers"], TimersFact)
    assert [item.name for item in facts["timers"].items] == ["pasta", None]
    assert "maybe" in facts
    assert "maybe" not in sample_facts(entry, NOW, "UTC", optional=False)
    assert sample_facts(None, NOW, "UTC") == {}
    assert sample_fact("x", FactSpec(type="count"), NOW, "UTC").type == "count"


def test_the_catalogue_says_which_outcomes_have_plain_words() -> None:
    """The others use a pack's `_default`."""
    keys = ("core.clock.time", "core.ha.done", "own.done")
    entries = catalogue([manifest("skill.one", *(OutcomeSpec(key=k) for k in keys))])
    plain = {e.key: e.plain for e in entries}
    assert plain["core.clock.time"]
    assert not plain["core.ha.done"]  # "Done."
    assert not plain["own.done"]


PACK = json.dumps(
    {
        "core.timer.started": [
            {"when": "facts.room == context.room", "say": "[nod] {duration}, here."},
            {"say": ["{duration} in the {room}.", "Started {missing}."]},
            {"say": "Set.", "when": "facts.room != context.room"},
            {"say": "{bad", "weight": 2},
            {"say": "x", "when": "import os"},
            {"say": 5},
        ],
        "other.key": [{"say": "{{literal}}"}],
    }
)


def responder() -> TemplateResponder:
    return TemplateResponder(FakeHost(), ResponderTemplatesSettings())


def test_preview_lines() -> None:
    module = responder()
    assert isinstance(module, PackEditor)
    outcome = Outcome(
        key="core.pack.preview",
        facts={"duration": DurationFact(ms=330_000), "room": SAMPLE_ROOM},
    )
    lines = module.preview_lines(PACK, "core.timer.started", outcome, CTX)
    got = [(p.group, p.line, p.text, p.reason) for p in lines]
    assert got[0] == (0, 0, "[nod] Five and a half minutes, here.", None)
    assert got[1] == (1, 0, "Five and a half minutes in the Kitchen.", None)
    assert got[2] == (1, 1, None, "needs missing")
    assert got[3] == (2, 0, None, "its condition does not hold")
    assert got[4][:3] == (3, 0, None)
    assert "brace" in (got[4][3] or "")
    assert got[5][:3] == (4, 0, None)
    assert got[5][3]
    assert got[6][:2] == (5, 0)
    assert got[6][3]
    assert module.preview_lines(PACK, "other.key", outcome, CTX)[0].text == "{literal}"
    assert module.preview_lines(PACK, "absent.key", outcome, CTX) == []
    assert module.preview_lines("not json", "a.b", outcome, CTX) == []
    assert module.preview_lines('{"a.b": {"say": "x"}}', "a.b", outcome, CTX) == []


def test_check_pack() -> None:
    module = responder()
    assert module.check_pack('{"a.b": [{"say": "Fine."}]}') == []
    problems = module.check_pack(PACK)
    assert len(problems) == 3
    assert module.check_pack("[") != []


def test_sources_are_read_only_tools_that_return_the_outcome() -> None:
    from seneschal.modules.skill_clock import ClockSkill
    from seneschal.modules.skill_homeassistant import HomeAssistantSkill
    from seneschal.modules.skill_maths import MathsSkill

    by_key = {
        e.key: e
        for e in catalogue(
            [ClockSkill.manifest(), HomeAssistantSkill.manifest(), MathsSkill.manifest()]
        )
    }
    assert [s.tool for s in by_key["core.clock.time"].sources] == ["core.clock.time"]
    assert by_key["core.maths.result"].sources[0].arguments == {"expression": "string"}
    assert by_key["core.maths.converted"].sources[0].arguments["ingredient"] == "string?"
    assert [s.tool for s in by_key["core.ha.state"].sources] == ["core.ha.state"]
    assert [s.tool for s in by_key["core.ha.error"].sources] == ["core.ha.state"]  # a family
    # Only a request that changes something gives Home Assistant's own reply.
    assert by_key["core.ha.done"].sources == ()
    assert by_key["core.ha.no_match"].sources == ()
    assert by_key["core.error.internal"].sources == ()


def test_references_name_every_way_to_use_the_facts() -> None:
    module = responder()
    outcome = Outcome(
        key="core.pack.preview",
        facts={
            "now": InstantFact.of(NOW),
            "room": SAMPLE_ROOM,
            "wait": DurationFact(ms=90_000),
            "names": ListFact(items=("a", "b")),
            "day": DateFact(iso="2026-12-18"),
        },
    )
    refs = {(r.kind, r.text): r for r in module.references(outcome, CTX)}
    assert refs["line", "{now:time}"].value == "9:30 am"
    assert refs["line", "{now:day}"].value
    assert refs["line", "{day:day}"].value == "Friday"
    assert refs["line", "{room}"].value == "Kitchen"
    assert refs["line", "{room}"].fact == "room"
    assert refs["condition", "facts.now"].value == str(InstantFact.of(NOW).epoch_ms)
    assert refs["condition", "facts.room"].value == '"kitchen"'
    assert refs["condition", "facts.room.name"].value == '"Kitchen"'
    assert refs["condition", "facts.wait"].value == "90"
    assert refs["condition", "facts.wait.ms"].value == "90000"
    assert refs["condition", "facts.names"].value == '["a", "b"]'
    assert refs["condition", "context.room"].value == '"kitchen"'
    assert refs["condition", "context.device"].value == "none"
    assert refs["condition", "person"].value == "none"
    assert refs["condition", "person"].fact is None
    assert ("line", "{wait:time}") not in refs


def test_preview_points_at_likely_typos() -> None:
    module = responder()
    outcome = Outcome(key="core.pack.preview", facts={"ha_speech": TextFact(value="Done.")})
    pack = json.dumps(
        {
            "core.ha.done": [
                {"say": "{ha_speach}"},
                {
                    "when": "facts.ha_speach != none and facts.ha_speech.valu == 'x'",
                    "say": "Hm.",
                },
                {"when": "context.rooom == none and person.nme == none", "say": "Ok."},
                {"when": "facts.ha_speech.value.x == 1 or facts.zzz == 1", "say": "No."},
            ]
        }
    )
    first, second, third, fourth = module.preview_lines(pack, "core.ha.done", outcome, CTX)
    assert first.reason == "needs ha_speach (did you mean ha_speech?)"
    assert second.warnings == (
        "facts.ha_speach: no fact ha_speach (did you mean ha_speech?) here, so none",
        "facts.ha_speech.valu: no field valu (did you mean value?)",
    )
    assert "context offers room" in third.warnings[0]
    assert "person offers id, name, source" in third.warnings[1]
    assert third.text == "Ok."
    assert fourth.warnings == (
        "facts.ha_speech.value.x: too many parts",
        "facts.zzz: no fact zzz here, so none",
    )


def test_every_id_of_seneschals_own_begins_with_core() -> None:
    manifests = [p.load().manifest() for p in entry_points(group=ENTRY_POINT_GROUP)]
    keys = {e.key for e in catalogue(manifests)}
    keys |= {o for m in manifests for t in m.tools for o in t.outcomes}
    keys |= {m.id for m in manifests} | {t.id for m in manifests for t in m.tools}
    keys |= PLAIN_LINES.keys() | BARE_LINES.keys()
    for character in shipped_cast().values():
        for text in character.packs.values():
            keys |= json.loads(text).keys() - {"_default"}
    assert not {k for k in keys if not k.startswith("core.")}
