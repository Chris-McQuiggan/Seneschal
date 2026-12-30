"""The sentences on the Modules api: every tool's, the administrator's own, and trying one
(docs/modules/intent-templates.md)."""

from __future__ import annotations

import json
from importlib import resources
from importlib.metadata import entry_points
from typing import Any

import pytest

from seneschal.api import ToolSpec
from seneschal.core.modules import ENTRY_POINT_GROUP
from tests.test_admin_api import Api
from tests.test_intents_and_clock import CTX, EXTRA, EXTRA_TOOLS, recognizer
from tests.test_people import World, world

__all__ = ["world"]

SENTENCES = "/api/admin/sentences"


def groups(out: dict[str, Any], tool: str) -> list[dict[str, Any]]:
    return [g for t in out["tools"] if t["tool"] == tool for g in t["groups"]]


async def try_out(api: Api, text: str) -> dict[str, Any]:
    status, out = await api.call("POST", f"{SENTENCES}/try", {"text": text, "locale": "en"})
    assert status == 200, out
    return out


async def test_an_administrators_sentence_is_matched_at_once_and_kept(api: Api) -> None:
    status, out = await api.call("GET", SENTENCES)
    assert (status, out["locales"], out["problems"]) == (200, ["en"], [])
    [shipped] = groups(out, "core.clock.time")
    assert (shipped["origin"], shipped["source"]) == ("module", "core.skill.clock")
    assert "what time is it [now|right now]" in shipped["sentences"]
    assert (await try_out(api, "how late is it"))["matches"] == []

    status, out = await api.call(
        "PUT", f"{SENTENCES}/core.clock.time/en", {"sentences": ["how late  is it", " "]}
    )
    assert status == 200, out
    own = next(g for g in groups(out, "core.clock.time") if g["origin"] == "own")
    assert own["sentences"] == ["how late is it"]
    assert (await try_out(api, "How late is it?"))["matches"] == [
        {"tool": "core.clock.time", "arguments": {}}
    ]
    saved = api.core.config.data_dir / "sentences" / "en" / "panel.json"
    assert "how late is it" in saved.read_text()

    # A sentence of a module that is switched off stays, and can be taken away.
    await api.call("PUT", "/api/admin/modules/core.skill.clock/enabled", {"enabled": False})
    _, out = await api.call("GET", SENTENCES)
    [clock] = [t for t in out["tools"] if t["tool"] == "core.clock.time"]
    assert (clock["module"], clock["matched"]) == (None, False)
    status, out = await api.call(
        "PUT", f"{SENTENCES}/core.clock.time/en", {"sentences": ["the time"]}
    )
    assert (status, out["error"]["code"]) == (404, "not_found")
    status, out = await api.call("PUT", f"{SENTENCES}/core.clock.time/en", {"sentences": []})
    assert (status, groups(out, "core.clock.time")) == (200, [])
    assert json.loads(saved.read_text()) == {"intents": {}}

    _, audit = await api.call("GET", "/api/admin/audit")
    changes = [e["detail"] for e in audit if e["action"] == "tool.sentences"]
    assert changes == [{"tool": "core.clock.time", "locale": "en"}] * 2


@pytest.mark.parametrize(
    ("tool", "sentence", "why"),
    [
        ("core.clock.time", "how (late is it", "cannot be read"),
        ("core.clock.time", "how late is it {area:room}", "takes no room"),
        ("core.timers.start", "count down <length> <somewhere>", "no <somewhere>"),
        ("core.maths.calculate", "sum {numbers}", "no list {numbers}"),
        ("core.maths.calculate", "do a sum", "also needs expression"),
        ("core.maths.calculate", "double {1..90000:expression}", "too many numbers"),
    ],
)
async def test_a_sentence_that_cannot_work_is_not_saved(
    api: Api, tool: str, sentence: str, why: str
) -> None:
    status, out = await api.call("PUT", f"{SENTENCES}/{tool}/en", {"sentences": [sentence]})
    assert (status, out["error"]["code"]) == (422, "invalid_sentence")
    assert why in out["error"]["message"]
    assert not (api.core.config.data_dir / "sentences").exists()


async def test_a_modules_own_rules_and_lists_can_be_used(api: Api) -> None:
    given = {"sentences": ["count down <length>"]}
    status, out = await api.call("PUT", f"{SENTENCES}/core.timers.start/en", given)
    assert status == 200, out
    assert (await try_out(api, "count down ten minutes"))["matches"] == [
        {"tool": "core.timers.start", "arguments": {"minutes": 10}}
    ]


async def test_files_edited_by_hand_are_shown_and_never_written_over(api: Api) -> None:
    folder = api.core.config.data_dir / "sentences" / "en"
    folder.mkdir(parents=True)
    mine = {"intents": {"core.clock.date": {"data": [{"sentences": ["what's today called"]}]}}}
    (folder / "mine.json").write_text(json.dumps(mine))
    _, out = await api.call("GET", SENTENCES)
    assert groups(out, "core.clock.date")[0] == {
        "locale": "en",
        "origin": "file",
        "source": "mine.json",
        "sentences": ["what's today called"],
    }
    (folder / "panel.json").write_text("{ half a file")
    status, out = await api.call(
        "PUT", f"{SENTENCES}/core.clock.time/en", {"sentences": ["the time"]}
    )
    assert (status, out["error"]["code"]) == (409, "unreadable")
    assert (folder / "panel.json").read_text() == "{ half a file"


async def test_a_sentence_two_tools_share_is_reported(api: Api) -> None:
    given = {"sentences": ["what time is it [now|right now]"]}
    status, out = await api.call("PUT", f"{SENTENCES}/core.clock.date/en", given)
    assert status == 200
    assert "is a sentence of core.clock.date and core.clock.time" in out["problems"][0]
    tools = [m["tool"] for m in (await try_out(api, "what time is it"))["matches"]]
    assert tools == ["core.clock.date", "core.clock.time"]


async def test_nothing_is_shown_while_the_intent_module_is_off(api: Api) -> None:
    await api.call("PUT", "/api/admin/modules/core.intent.templates/enabled", {"enabled": False})
    status, out = await api.call("GET", SENTENCES)
    assert (status, out["error"]["code"]) == (409, "intent_off")


async def test_trying_a_sentence_hears_who_is_speaking(world: World) -> None:
    await world.api.call("POST", "/api/admin/people", {"name": "Sam"})
    assert await try_out(world.api, "it's Sam, what time is it") == {
        "person": "Sam",
        "meaning": None,
        "matches": [{"tool": "core.clock.time", "arguments": {}}],
        "home_assistant": [],
        "ends": None,
        "again": False,
        "last_resort": None,
        "requests": [],
    }


def test_every_tool_a_text_matches_is_given_best_first() -> None:
    more = json.dumps({"intents": {"test.say": {"data": [{"sentences": ["convert {words}"]}]}}})
    r, _ = recognizer({"x": {"en": EXTRA}, "y": {"en": more}}, EXTRA_TOOLS)
    found = r.recognize("convert 2 grams", CTX)
    assert [m.tool_id for m in found] == ["test.convert", "test.say"]
    assert found[1].arguments == {"words": "2 grams"}
    assert r.recognize(" ", CTX) == ()
    # One whose arguments do not fit is no match.
    unfit = {**EXTRA_TOOLS, "test.convert": ToolSpec(id="test.convert", arguments={})}
    r, _ = recognizer({"x": {"en": EXTRA}, "y": {"en": more}}, unfit)
    assert [m.tool_id for m in r.recognize("convert 2 grams", CTX)] == ["test.say"]


def test_only_tools_that_pass_requests_on_share_sentences() -> None:
    def say(tool: str) -> str:
        return json.dumps({"intents": {tool: {"data": [{"sentences": ["go home"]}]}}})

    sources = {"one": {"en": say("test.one")}, "two": {"en": say("test.two")}}
    alone = {t: ToolSpec(id=t) for t in ("test.one", "test.two")}
    _, problems = recognizer(sources, alone)
    assert problems == ("en: 'go home' is a sentence of test.one and test.two",)
    r, problems = recognizer(sources, {**alone, "test.two": ToolSpec(id="test.two", shared=True)})
    assert problems == ()
    assert {m.tool_id for m in r.recognize("go home", CTX)} == {"test.one", "test.two"}


def test_every_modules_sentences_load_together() -> None:
    """No file has a mistake, no two define a list differently, and no two tools wait for the same
    words."""
    sources: dict[str, dict[str, str]] = {}
    tools: dict[str, ToolSpec] = {}
    for point in entry_points(group=ENTRY_POINT_GROUP):
        module = point.load()
        manifest = module.manifest()
        tools |= {t.id: t for t in manifest.tools}
        folder = resources.files(module.__module__) / "sentences"
        if folder.is_dir():
            files = [f for f in folder.iterdir() if f.name.endswith(".json")]
            sources[manifest.id] = {f.name[:-5]: f.read_text(encoding="utf-8") for f in files}
    assert len(sources) > 5
    r, problems = recognizer(sources, tools)
    assert problems == ()
    assert r.recognize("what time is it", CTX)


def test_a_rule_that_names_itself_ends() -> None:
    rules = json.dumps({"expansion_rules": {"loop": "a [<loop>] b"}})
    r, _ = recognizer({"x": {"en": rules}}, EXTRA_TOOLS)
    assert r.sentence_problem(ToolSpec(id="test.t"), "en", "say <loop>") is None
