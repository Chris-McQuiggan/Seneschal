"""Speaking on satellites through Home Assistant, and tools for emergencies in the router."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from seneschal.api import Announced, HomeAssistantError, Outcome, TextFact
from seneschal.core import announcing
from seneschal.core.characters import Character, Permissions
from seneschal.core.conversation import AGAIN, Reply
from seneschal.modules import skill_calls
from tests.test_admin_api import Api

KITCHEN, STUDY = "assist_satellite.kitchen", "assist_satellite.study"
MESSAGE = Outcome(key="core.calls.message", facts={"message": TextFact(value="dinner's ready")})
QUESTION = Outcome(key="core.calls.question", facts={"question": TextFact(value="do you want tea")})


class Home:
    def __init__(self, api: Api) -> None:
        self.api = api
        self.states = {"select.kitchen": "Isabeau", "select.study": "Another assistant"}
        self.errors: list[HomeAssistantError] = []
        self.services: dict[str, Any] = {}
        ha = api.ha
        ha.handlers["config/area_registry/list"] = lambda _m: [
            {"area_id": a, "name": a.capitalize()} for a in ("kitchen", "study")
        ]
        ha.handlers["config/floor_registry/list"] = lambda _m: []
        ha.handlers["config/device_registry/list"] = lambda _m: (
            [{"id": f"dev-{a}", "area_id": a, "name": a} for a in ("kitchen", "study")]
            + [{"id": "dev-chat", "name": "Chat"}, {"id": "dev-phone", "name": "Phone"}]
        )
        ha.handlers["config/entity_registry/list_for_display"] = lambda _m: {
            "entities": [
                {"ei": KITCHEN, "di": "dev-kitchen"},
                {"ei": "select.kitchen", "di": "dev-kitchen", "tk": "pipeline"},
                {"ei": STUDY, "di": "dev-study"},
                {"ei": "select.study", "di": "dev-study", "tk": "pipeline"},
                {"ei": "notify.chat", "di": "dev-chat", "pl": "telegram_bot"},
                {"ei": "notify.phone", "di": "dev-phone", "pl": "mobile_app"},
            ]
        }
        #: What each satellite supports: to announce (1), and to start a conversation (2).
        self.features = {KITCHEN: 3, STUDY: 1}
        ha.handlers["get_states"] = lambda _m: (
            [{"entity_id": e, "state": s} for e, s in self.states.items()]
            + [
                {"entity_id": e, "state": "idle", "attributes": {"supported_features": f}}
                for e, f in self.features.items()
            ]
        )
        ha.handlers["get_services"] = lambda _m: {
            "notify": {"send_message": {}, "mobile_app_phone": {}}
        }
        ha.handlers["call_service"] = lambda m: self.services.get(str(m["service"]))

    def spoken(self) -> list[tuple[str, str]]:
        """What was sent to be said: the satellite, and the words."""
        found: list[tuple[str, str]] = []
        for m in self.api.ha.received:
            message: Any = m
            if m.get("type") != "call_service" or m.get("domain") != "assist_satellite":
                continue
            data = message["service_data"]
            entity = data.get("entity_id") or message["target"]["entity_id"]
            found.append((entity, data.get("message") or data["question"]))
        return found

    async def say(self, text: str, conversation: str = "c1", device: str | None = None) -> Reply:
        return await self.api.core.conversation.handle(
            self.api.core.known["isabeau"],
            text,
            language="en",
            conversation_id=conversation,
            device_id=device,
            satellite_id=None,
        )

    @property
    def speaking(self) -> Any:
        return self.api.core.modules._announcements  # pyright: ignore[reportPrivateUsage]


@pytest.fixture
async def home(api: Api, monkeypatch: pytest.MonkeyPatch) -> Home:
    home = Home(api)
    assert await api.core.rooms.refresh()
    isabeau = api.core.known["isabeau"]

    def owner(name: str) -> Character | None:
        return isabeau if name == "Isabeau" else None

    monkeypatch.setattr(api.core.pipelines, "owner", owner)
    return home


async def test_the_character_who_answers_there_words_it(home: Home) -> None:
    assert await home.speaking.say(KITCHEN, MESSAGE) == Announced(result="said")
    assert await home.speaking.say(STUDY, MESSAGE) == Announced(result="said")
    (_, isabeau), (_, plain) = home.spoken()
    assert isabeau == "A message for this room: dinner's ready"
    assert plain == "A message for you: dinner's ready"


async def test_a_satellite_that_is_not_there(home: Home) -> None:
    failed = Announced(result="failed")
    assert await home.speaking.say("assist_satellite.moat", MESSAGE) == failed
    home.api.core.satellite_states.states[KITCHEN] = "unavailable"
    assert await home.speaking.say(KITCHEN, MESSAGE) == failed
    assert await home.speaking.ask(KITCHEN, QUESTION) == failed
    assert home.spoken() == []


async def test_one_that_is_answering_is_waited_for(home: Home) -> None:
    states = home.api.core.satellite_states
    states.states[KITCHEN] = "responding"
    waiting = asyncio.create_task(home.speaking.say(KITCHEN, MESSAGE))
    await asyncio.sleep(0.05)
    assert home.spoken() == []
    states._event({"c": {KITCHEN: {"+": {"s": "idle"}}}})  # pyright: ignore[reportPrivateUsage]
    assert (await waiting).result == "said"
    # An urgent announcement does not wait.
    states.states[KITCHEN] = "listening"
    assert (await home.speaking.say(KITCHEN, MESSAGE, urgent=True)).result == "said"


async def test_the_answer_to_a_question(home: Home) -> None:
    core = home.api.core
    home.services["ask_question"] = {
        "response": {"id": None, "sentence": " Yes please ", "slots": {}}
    }
    core.identity.ledger.record("isabeau", "yes please")
    assert await home.speaking.ask(KITCHEN, QUESTION) == Announced(
        result="said", answer="Yes please"
    )
    # No request follows the answer, so it must not count as one that went astray.
    assert len(core.identity.ledger) == 0
    home.services["ask_question"] = {"response": {"sentence": ""}}
    assert await home.speaking.ask(KITCHEN, QUESTION) == Announced(result="no_answer")


async def test_a_question_is_put_again_to_someone_who_did_not_catch_it(home: Home) -> None:
    answers = ["Pardon?", "Say that again", "yes", "What?", "what", "what", "never reached"]
    home.api.ha.handlers["call_service"] = lambda _m: {"response": {"sentence": answers.pop(0)}}
    assert await home.speaking.ask(KITCHEN, QUESTION) == Announced(result="said", answer="yes")
    assert len(home.spoken()) == 3
    # Three times is enough.
    assert await home.speaking.ask(KITCHEN, QUESTION) == Announced(result="no_answer")
    assert answers == ["never reached"]


async def test_what_was_said_can_be_heard_again(home: Home) -> None:
    await home.speaking.say(KITCHEN, MESSAGE)
    again = await home.say("Say that again", device="dev-kitchen")
    assert (again.outcome_key, again.text) == (AGAIN, "A message for this room: dinner's ready")
    # Only where it was said.
    nothing = await home.say("Say that again", device="dev-study")
    assert nothing.outcome_key == "core.ask.nothing_again"


async def test_a_satellite_that_cannot_listen_is_not_asked(home: Home) -> None:
    assert await home.speaking.ask(STUDY, QUESTION) == Announced(result="cannot_ask")
    assert home.spoken() == []


async def test_errors_are_told_apart(home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(announcing, "RETRY_S", 0.01)
    code = "home_assistant_error"
    errors: list[HomeAssistantError] = []

    async def command_within(_within: float, _type: str, **_payload: object) -> object:
        if errors:
            raise errors.pop(0)
        return None

    monkeypatch.setattr(home.api.core.ha, "command_within", command_within)

    async def answering(_device: str) -> tuple[Character | None, ...]:
        return ()

    monkeypatch.setattr(home.api.core.satellites, "answering", answering)
    errors[:] = [HomeAssistantError(code, "")]
    assert (await home.speaking.say(KITCHEN, MESSAGE)).result == "busy"
    errors[:] = [HomeAssistantError(code, "")] * 2
    assert (await home.speaking.say(KITCHEN, MESSAGE, urgent=True)).result == "said"
    errors[:] = [HomeAssistantError(code, "No answer received", "no_answer")]
    assert (await home.speaking.ask(KITCHEN, QUESTION)).result == "no_answer"
    errors[:] = [HomeAssistantError("service_validation_error", "Not supported")]
    assert (await home.speaking.say(KITCHEN, MESSAGE)).result == "failed"


# Emergencies in the router.


async def test_permissions_never_block_a_call_for_help(home: Home) -> None:
    known = home.api.core.known
    known["isabeau"] = known["isabeau"].model_copy(
        update={"permissions": Permissions(denied_skills=("core.skill.calls",))}
    )
    assert (await home.say("tell the kitchen hello")).outcome_key == "core.character.not_permitted"
    assert (await home.say("call 999")).outcome_key == "core.calls.emergency_number"
    reply = await home.say("Isabeau, call for help")
    assert reply.outcome_key == "core.calls.alerting"
    assert reply.continue_conversation
    # "Cancel" would otherwise only end the conversation.
    assert (await home.say("cancel")).outcome_key == "core.calls.alert_cancelled"
    assert (await home.say("never mind")).outcome_key == "core.ask.cancelled"


async def test_a_waiting_question_does_not_swallow_a_call_for_help(home: Home) -> None:
    assert (await home.say("send a message to the kitchen")).outcome_key == "core.calls.what"
    assert (await home.say("call for help")).outcome_key == "core.calls.alerting"
    assert (await home.say("false alarm")).outcome_key == "core.calls.alert_cancelled"
    assert home.spoken() == []


async def test_a_message_asked_for_is_then_said(home: Home) -> None:
    assert (await home.say("send a message to the kitchen")).outcome_key == "core.calls.what"
    assert (await home.say("stop")).outcome_key == "core.ask.cancelled"
    await home.say("send a message to the kitchen")
    reply = await home.say("Dinner is ready")
    assert reply.outcome_key == "core.calls.told"
    assert home.spoken() == [(KITCHEN, "A message for this room: Dinner is ready")]


async def test_help_me_is_answered_with_yes_or_no(home: Home) -> None:
    asked = await home.say("help me")
    assert (asked.outcome_key, asked.continue_conversation) == ("core.calls.need", True)
    assert (await home.say("no, I'm fine")).outcome_key == "core.ask.cancelled"
    await home.say("please help me")
    assert (await home.say("yes please, Isabeau")).outcome_key == "core.calls.alerting"
    assert home.spoken() == []
    await asyncio.sleep(0.05)  # it was confirmed, so it does not wait
    assert [where for where, _ in home.spoken()] == [KITCHEN, STUDY]


async def test_a_question_that_is_not_answered_is_dropped(home: Home) -> None:
    assert (await home.say("I've hurt myself")).outcome_key == "core.calls.need"
    assert (await home.say("flip a coin")).outcome_key.startswith("core.random")
    assert (await home.say("yes please")).outcome_key != "core.calls.alerting"


@pytest.mark.parametrize(
    ("answer", "where"),
    [
        ("no, just the kitchen", [KITCHEN]),
        ("say it in the kitchen please", [KITCHEN]),
        ("yes", [KITCHEN, STUDY]),
        ("I don't know", [KITCHEN, STUDY]),
        ("yes, everywhere", [KITCHEN, STUDY]),
    ],
)
async def test_it_asks_where_somebody_is(home: Home, answer: str, where: list[str]) -> None:
    assert (await home.say("tell the kids dinner's ready")).outcome_key == "core.calls.where"
    assert (await home.say(answer)).outcome_key == "core.calls.told"
    assert sorted(entity for entity, _ in home.spoken()) == where


async def test_the_people_it_knows_can_be_told_by_name(home: Home) -> None:
    core = home.api.core
    assert (await home.say("tell sam dinner's ready")).outcome_key != "core.calls.where"
    sam = await core.people.add("Sam")
    assert (await home.say("tell sam dinner's ready")).outcome_key == "core.calls.where"
    await core.people.rename(sam.id, "Alex")
    assert (await home.say("tell sam dinner's ready")).outcome_key != "core.calls.where"
    assert (await home.say("tell alex dinner's ready")).outcome_key == "core.calls.where"
    await core.people.delete(sam.id)
    assert (await home.say("tell alex dinner's ready")).outcome_key != "core.calls.where"


async def test_a_phrase_of_the_administrators_can_call_for_help(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    meaning = {"red door": "call for help"}
    monkeypatch.setattr(home.api.core.conversation, "_meaning", meaning.get)
    assert (await home.say("red door")).outcome_key == "core.calls.alerting"
    await home.say("cancel")


async def test_calling_somebody_else_goes_to_home_assistant(home: Home) -> None:
    home.api.ha.handlers["conversation/process"] = lambda m: {
        "response": {"response_type": "action_done", "speech": {"plain": {"speech": "Calling"}}},
        "conversation_id": m["conversation_id"],
    }
    assert (await home.say("call Sam")).outcome_key == "core.ha.done"


# The panel's part.


async def test_devices_are_offered_and_tested(home: Home) -> None:
    api = home.api
    status, devices = await api.call("GET", "/api/admin/calls/devices")
    assert (status, devices) == (
        200,
        [
            {"id": "notify.chat", "name": "Chat", "critical": False},
            {"id": "notify.mobile_app_phone", "name": "Phone", "critical": True},
        ],
    )
    status, _ = await api.call(
        "POST", "/api/admin/calls/test", {"device": "notify.mobile_app_phone"}
    )
    assert status == 204
    sent = [m for m in api.ha.received if m.get("domain") == "notify"]
    assert sent[-1]["service"] == "mobile_app_phone"
    del api.ha.handlers["call_service"]
    status, body = await api.call("POST", "/api/admin/calls/test", {"device": "notify.chat"})
    assert (status, body["error"]["code"]) == (502, "not_sent")
    del api.ha.handlers["get_services"]
    assert (await api.call("GET", "/api/admin/calls/devices"))[0] == 502
    await api.core.modules.set_enabled(skill_calls.CallsSkill.manifest().id, False, "test")
    assert (await api.call("GET", "/api/admin/calls/devices"))[0] == 409
