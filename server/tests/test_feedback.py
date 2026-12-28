"""`core.skill.feedback`: a reply was wrong, and the administrator hears of it."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from seneschal.api import Ask, HomeAssistantError, RequestContext
from seneschal.core import feedback as core_feedback
from seneschal.core.characters import shipped_cast
from seneschal.core.conversation import PENDING_S, Reply
from seneschal.core.feedback import DAY_MS, RECENT_S, Exchange, Feedback
from seneschal.modules.intent_templates import IntentTemplatesSettings, TemplateIntents
from seneschal.modules.skill_feedback import FeedbackSettings, FeedbackSkill
from tests.fakes.host import FakeHost
from tests.test_admin_api import Api

CTX = RequestContext(character_id="isabeau", character_name="Isabeau", language="en", text="")
PATH = "/api/admin/feedback"
KEYS = [o.key for o in FeedbackSkill.manifest().outcomes]


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


class Box:
    """A feedback box that keeps what it is sent."""

    def __init__(self, heard: str | None = "turn on the lamp") -> None:
        self.heard = heard
        self.ready = True
        self.keeps = True
        self.sent: list[str] = []

    def last(self, context: RequestContext) -> str | None:
        return self.heard

    async def send(self, context: RequestContext, expected: str) -> bool:
        self.sent.append(expected)
        return self.keeps


def skill(box: Box, notify: str = "") -> tuple[FeedbackSkill, FakeHost]:
    host = FakeHost()
    host.box = box
    return FeedbackSkill(host, FeedbackSettings(notify=notify)), host


# The sentences.


@pytest.fixture(scope="module")
def recognizer() -> TemplateIntents:
    file = resources.files("seneschal.modules.skill_feedback") / "sentences" / "en.json"
    r = TemplateIntents(FakeHost(), IntentTemplatesSettings())
    tools = {t.id: t for t in FeedbackSkill.manifest().tools}
    assert r.load_sentences({"feedback": {"en": file.read_text(encoding="utf-8")}}, tools) == ()
    return r


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("That's wrong.", None),
        ("No, that's not what I meant!", None),
        ("that's not what I asked for", None),
        ("you misheard me", None),
        ("report a problem", None),
        ("I'd like to report a mistake", None),
        ("send feedback", None),
        ("That's wrong, I wanted the kitchen lamp", "the kitchen lamp"),
        ("that's not what I meant, I said ten minutes", "ten minutes"),
        ("report a problem, it should have been the hall", "the hall"),
    ],
)
def test_complaints_are_heard(recognizer: TemplateIntents, said: str, expected: str | None) -> None:
    match, *_ = recognizer.recognize(said, CTX)
    assert match.arguments.get("expected") == expected


@pytest.mark.parametrize(
    "said", ["you're useless", "I wanted the kitchen lamp", "what's wrong", "I don't like you"]
)
def test_other_grumbles_are_not_reports(recognizer: TemplateIntents, said: str) -> None:
    assert not recognizer.recognize(said, CTX)


# The skill.


async def test_it_asks_and_then_sends() -> None:
    box = Box()
    it, host = skill(box)
    asked = await it.run("core.feedback.report", {}, CTX)
    assert (asked.key, asked.ask) == (
        "core.feedback.ask",
        Ask(argument="expected", words=True, cancelled="core.feedback.cancelled"),
    )
    assert box.sent == []
    assert (
        await it.run("core.feedback.report", {"expected": "x"}, CTX)
    ).key == "core.feedback.sent"
    assert box.sent == ["x"]
    assert host.ha.sent == []
    assert it.health().state == "ok"


async def test_what_cannot_be_reported() -> None:
    it, _ = skill(Box(heard=None))
    assert (await it.run("core.feedback.report", {}, CTX)).key == "core.feedback.error.nothing"
    box = Box()
    it, _ = skill(box)
    box.keeps = False
    assert (
        await it.run("core.feedback.report", {"expected": "x"}, CTX)
    ).key == "core.feedback.error.not_kept"
    box.ready = False
    assert (await it.run("core.feedback.report", {}, CTX)).key == "core.feedback.error.not_kept"
    assert it.health().state == "down"
    with pytest.raises(ValueError, match="unknown tool"):
        await it.run("feedback.other", {}, CTX)


async def test_a_notification_holds_none_of_the_words() -> None:
    it, host = skill(Box(), "notify.phone")
    await it.run("core.feedback.report", {"expected": "the kitchen"}, CTX)
    await asyncio.sleep(0)
    ((type_, payload),) = host.ha.sent
    assert (type_, payload["domain"], payload["service"]) == (
        "call_service",
        "notify",
        "send_message",
    )
    assert payload["target"] == {"entity_id": "notify.phone"}
    text = json.dumps(payload)
    assert "Isabeau" in text
    assert "lamp" not in text
    assert "kitchen" not in text
    host.ha.error = HomeAssistantError("not_found", "gone")
    assert (
        await it.run("core.feedback.report", {"expected": "x"}, CTX)
    ).key == "core.feedback.sent"
    await asyncio.sleep(0)
    assert it.health().state == "degraded"
    await it.stop()


def test_a_question_has_choices_or_takes_any_words() -> None:
    for wrong in ({}, {"choices": {"a": "a"}}, {"choices": {"a": "a", "b": "b"}, "words": True}):
        with pytest.raises(ValidationError):
            Ask.model_validate({"argument": "x", **wrong})
    with pytest.raises(ValidationError):
        FeedbackSettings(notify="light.hall")


@pytest.mark.parametrize("character_id", sorted(shipped_cast()))
def test_each_character_has_lines_for_every_outcome(character_id: str) -> None:
    lines = json.loads(shipped_cast()[character_id].packs["en"])
    assert set(KEYS) <= set(lines)
    assert "{heard}" in json.dumps(lines["core.feedback.ask"])


# Through the core.


@pytest.fixture
async def home(api: Api) -> Api:
    """Home Assistant does whatever it is asked, but for "gibberish"."""

    def answer(msg: dict[str, Any]) -> dict[str, Any]:
        response: dict[str, Any] = {
            "response_type": "action_done",
            "data": {"targets": [], "success": [], "failed": []},
            "speech": {"plain": {"speech": "The hall lamp is on."}},
        }
        return {"response": response, "conversation_id": msg["conversation_id"]}

    api.ha.handlers["conversation/process"] = answer
    return api


async def say(api: Api, text: str, place: str = "sat1", conversation: str = "c1") -> Reply:
    return await api.core.conversation.handle(
        api.core.known["isabeau"],
        text,
        language="en",
        conversation_id=conversation,
        device_id=place or None,
        satellite_id=None,
    )


def asked_of_ha(api: Api) -> list[str]:
    return [str(m["text"]) for m in api.ha.received if m["type"] == "conversation/process"]


async def test_a_complaint_becomes_a_report(home: Api) -> None:
    done = await say(home, "turn on the lamp")
    # A satellite's next conversation has an ID of its own.
    asked = await say(home, "That's not what I meant.", conversation="c2")
    assert (asked.outcome_key, asked.continue_conversation) == ("core.feedback.ask", True)
    assert "turn on the lamp" in asked.text
    reply = await say(home, "Turn on the one in the kitchen.", conversation="c2")
    assert reply.outcome_key == "core.feedback.sent"
    assert asked_of_ha(home) == ["turn on the lamp"]  # the answer was not acted on
    status, count = await home.call("GET", f"{PATH}/count")
    assert (status, count) == (200, {"new": 1})
    status, (report,) = await home.call("GET", PATH)
    assert status == 200
    assert len(report["trace_id"]) == 32
    report_id = report["id"]
    for name in ("id", "at_ms", "trace_id", "outcome", "room"):
        del report[name]
    assert report == {
        "done": False,
        "character_id": "isabeau",
        "character": "Isabeau",
        "heard": "turn on the lamp",
        "expected": "Turn on the one in the kitchen.",
        "reply": done.text,
        "tool": "core.ha.delegate",
        "person": None,
    }
    rows = await home.core.db.query("SELECT action FROM audit")
    assert ("feedback.read",) in rows
    # Encrypted, and in no trace.
    raw = (await home.core.db.query("SELECT report FROM feedback"))[0][0]
    assert isinstance(raw, bytes)
    assert b"lamp" not in raw
    await home.core.tracing.flush()
    spans = await home.core.db.query("SELECT attributes FROM trace_spans")
    assert not [s for s in spans if "lamp" in str(s) or "kitchen" in str(s)]
    # Reported once.
    assert (await say(home, "that's wrong")).outcome_key == "core.feedback.error.nothing"
    status, count = await home.call("PUT", f"{PATH}/{report_id}", {"done": True})
    assert (status, count) == (200, {"new": 0})
    status, count = await home.call("DELETE", f"{PATH}/{report_id}")
    assert (status, count) == (200, {"new": 0})
    assert (await home.call("DELETE", f"{PATH}/{report_id}"))[0] == 404
    assert (await home.call("GET", PATH)) == (200, [])


@pytest.mark.parametrize("ending", ["Never mind.", "no", "nothing"])
async def test_changing_ones_mind_keeps_nothing(home: Api, ending: str) -> None:
    await say(home, "turn on the lamp")
    await say(home, "that's wrong")
    assert (await say(home, ending)).outcome_key == "core.feedback.cancelled"
    assert await home.core.feedback.all() == []
    # It can still be reported.
    assert (await say(home, "that's wrong, I wanted the fan")).outcome_key == "core.feedback.sent"
    (kept,) = await home.core.feedback.all()
    assert (kept.report.heard, kept.report.expected) == ("turn on the lamp", "the fan")


async def test_no_answer_and_nothing_recent(home: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock()
    monkeypatch.setattr(home.core.conversation, "_clock", clock)
    monkeypatch.setattr(home.core.feedback, "_clock", clock)
    assert (await say(home, "that's wrong")).outcome_key == "core.feedback.error.nothing"
    await say(home, "turn on the lamp")
    assert (
        await say(home, "that's wrong", place="sat2")
    ).outcome_key == "core.feedback.error.nothing"
    await say(home, "that's wrong")
    clock.now += PENDING_S
    # Too late to be the answer: it is a request.
    assert (await say(home, "turn on the fan")).outcome_key != "core.feedback.sent"
    assert asked_of_ha(home)[-1] == "turn on the fan"
    clock.now += RECENT_S
    assert (await say(home, "that's wrong")).outcome_key == "core.feedback.error.nothing"
    assert await home.core.feedback.all() == []


async def test_a_chat_is_a_place_of_its_own(home: Api) -> None:
    await say(home, "turn on the lamp", place="")
    assert (await say(home, "that's wrong", "", "c2")).outcome_key == "core.feedback.error.nothing"
    assert (await say(home, "that's wrong", "")).outcome_key == "core.feedback.ask"


async def test_locked_secrets_keep_nothing(home: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    await say(home, "turn on the lamp")
    monkeypatch.setattr(home.core.secrets, "_data_key", None)
    assert (await say(home, "that's wrong")).outcome_key == "core.feedback.error.not_kept"


# The store.


def exchange(text: str = "hello", **given: Any) -> Exchange:
    return Exchange(character_id="isabeau", text=text, outcome="core.ha.done", **given)


async def test_an_answer_is_reported_with_its_request(home: Api) -> None:
    box = Feedback(home.core.db, home.core.secrets)
    here = CTX.model_copy(update={"conversation_id": "c1"})
    box.remember("c1", exchange("the kitchen", first="set a timer"))
    box.remember("c1", exchange("my voice", request=False))
    box.remember(None, exchange("nowhere"))
    assert box.last(here) == "set a timer, the kitchen"


async def test_reports_go_after_their_time(home: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    box = home.core.feedback
    here = CTX.model_copy(update={"conversation_id": "c1"})
    now = exchange().at_ms
    for age in (31, 29, 1):
        box.remember("c1", exchange(f"{age} days", at_ms=now - age * DAY_MS))
        assert await box.send(here, "x")
    assert [k.report.heard for k in await box.all()] == ["1 days", "29 days"]
    assert await box.new() == 2
    await home.core.housekeep()
    assert len(await home.core.db.query("SELECT id FROM feedback")) == 2
    monkeypatch.setattr(core_feedback, "REPORTS_KEPT", 1)
    await box.prune()
    assert [k.report.heard for k in await box.all()] == ["1 days"]
    status, _ = await home.call("PUT", "/api/admin/settings/retention", {"feedback_days": None})
    assert (status, box.kept_days) == (200, None)


async def test_reports_are_in_no_snapshot(home: Api) -> None:
    here = CTX.model_copy(update={"conversation_id": "c1"})
    home.core.feedback.remember("c1", exchange())
    assert await home.core.feedback.send(here, "x")
    folder: Path = home.core.config.data_dir
    await home.core.db.daily_snapshot()
    snapshots = [p for p in folder.rglob("*.db") if p.name != "seneschal.db"]
    assert snapshots
    for path in snapshots:
        with sqlite3.connect(path) as conn:
            assert conn.execute("SELECT COUNT(*) FROM feedback").fetchone() == (0,)


async def test_what_can_be_notified(home: Api) -> None:
    home.core.rooms.notifiers = {"notify.tablet": "tablet", "notify.phone": "Phone"}
    assert await home.call("GET", f"{PATH}/notifiers") == (
        200,
        [
            {"entity_id": "notify.phone", "name": "Phone"},
            {"entity_id": "notify.tablet", "name": "tablet"},
        ],
    )
