import asyncio
import logging
import re
from collections.abc import AsyncIterator
from typing import Any

import pytest
from hassil import Intents, recognize_best
from hassil.intents import SlotList, TextSlotList
from home_assistant_intents import get_intents
from pydantic import ValidationError

from seneschal.api import (
    HomeAssistantError,
    HomeAssistantUnavailable,
    IntentMatch,
    RequestContext,
)
from seneschal.modules.skill_homeassistant import (
    AS_SAID,
    WORDS,
    HomeAssistantSkill,
    HomeAssistantSkillSettings,
)
from seneschal.modules.skill_homeassistant.asking import asking
from seneschal.modules.skill_homeassistant.control import DEFAULT_CONTROL, Control
from seneschal.modules.skill_homeassistant.delegate import ConversationIds
from seneschal.modules.skill_homeassistant.outcomes import outcome_from_response
from seneschal.modules.skill_homeassistant.understood import (
    ACTIONS,
    QUESTIONS,
    action,
    understood,
)
from tests.fakes.host import FakeHa, FakeHost


def ctx(**kw: object) -> RequestContext:
    base: dict[str, object] = {"character_id": "alpha", "language": "en", "text": "turn it on"}
    base.update(kw)
    return RequestContext.model_validate(base)


@pytest.fixture
async def skill() -> AsyncIterator[tuple[HomeAssistantSkill, FakeHa]]:
    host = FakeHost()
    s = HomeAssistantSkill(host, HomeAssistantSkillSettings())
    await s.start()
    yield s, host.ha
    await s.stop()


def response(kind: str, speech: str, **data: object) -> dict[str, object]:
    return {
        "response": {
            "response_type": kind,
            "speech": {"plain": {"speech": speech, "extra_data": None}},
            "data": data,
        },
        "conversation_id": "x",
        "continue_conversation": False,
    }


def test_manifest_is_valid() -> None:
    m = HomeAssistantSkill.manifest()
    assert m.id == "core.skill.homeassistant"
    assert "core.ha.delegate" in {t.id for t in m.tools}


def test_response_mapping() -> None:
    done = outcome_from_response(
        response("action_done", "Turned on the light", success=[{"name": "Kitchen", "id": "l"}])
    )
    assert done.key == "core.ha.done"
    assert done.facts["ha_speech"].model_dump()["value"] == "Turned on the light"
    assert done.facts["targets"].model_dump()["items"] == ("Kitchen",)
    assert outcome_from_response(response("query_answer", "It is 20 degrees")).key == (
        "core.ha.query_answer"
    )
    assert outcome_from_response(response("error", "Sorry", code="no_intent_match")).key == (
        "core.ha.no_match"
    )
    assert outcome_from_response(response("error", "Sorry", code="no_valid_targets")).key == (
        "core.ha.error.no_valid_targets"
    )
    assert outcome_from_response({}).key == "core.ha.error.unknown"


async def test_delegate_sends_device_satellite_and_own_conversation_id(
    skill: tuple[HomeAssistantSkill, FakeHa],
) -> None:
    s, ha = skill
    ha.result = response("action_done", "Done")
    c = ctx(device_id="dev1", satellite_id="assist_satellite.k", conversation_id="01ULIDXYZ")
    out = await s.run("core.ha.delegate", {"text": "turn on the light"}, c)
    assert out.key == "core.ha.done"
    kind, payload = ha.sent[0]
    assert kind == "conversation/process"
    assert payload["device_id"] == "dev1"
    assert payload["satellite_id"] == "assist_satellite.k"
    assert payload["agent_id"] == "conversation.home_assistant"
    cid = str(payload["conversation_id"])
    assert cid.startswith("seneschal-alpha-")
    assert cid != "01ULIDXYZ"
    await s.run("core.ha.delegate", {"text": "turn it off"}, c)
    [_first, second] = [p for kind, p in ha.sent if kind == "conversation/process"]
    assert second["conversation_id"] == cid


async def test_unavailable_and_errors_become_outcomes(
    skill: tuple[HomeAssistantSkill, FakeHa],
) -> None:
    s, ha = skill
    ha.error = HomeAssistantUnavailable("down")
    assert (await s.run("core.ha.delegate", {}, ctx())).key == "core.ha.unavailable"
    ha.error = HomeAssistantError("unauthorized", "no")
    assert (await s.run("core.ha.delegate", {}, ctx())).key == "core.ha.error.unauthorized"
    ha.connected = False
    assert (await s.run("core.ha.delegate", {}, ctx())).key == "core.ha.unavailable"
    assert s.health().state == "down"


def test_conversation_ids_expire_after_idle() -> None:
    now = [0.0]
    ids = ConversationIds(clock=lambda: now[0])
    first = ids.for_request("alpha", "p1")
    now[0] = 100
    assert ids.for_request("alpha", "p1") == first
    assert ids.for_request("bravo", "p1") != first
    now[0] = 500
    assert ids.for_request("alpha", "p1") != first
    assert ids.for_request("alpha", None) != ids.for_request("alpha", None)


def test_control_patterns() -> None:
    default = Control(HomeAssistantSkillSettings().control)
    assert default.allows("light.kitchen")
    guarded_entities = (
        "lock.front",
        "alarm_control_panel.home",
        "cover.garage",
        "valve.garden",
        "script.open_up",
    )
    for guarded in guarded_entities:
        assert not default.allows(guarded)
    assert not Control(()).allows("light.kitchen")
    assert Control(("*",)).allows("lock.front")
    # A pattern that denies wins wherever it is.
    for patterns in (("switch.*", "!switch.freezer"), ("!switch.freezer", "switch.*")):
        assert Control(patterns).allows("switch.fan")
        assert not Control(patterns).allows("switch.freezer")
        assert not Control(patterns).allows("light.hall")
    evening = Control(("scene.evening_*",))
    assert evening.allows("scene.evening_calm")
    assert not evening.allows("scene.morning")
    assert not evening.allows("scene_evening_calm")


@pytest.mark.parametrize("bad", ["light", "!", "", "light.*,switch.*", "Light.Kitchen", "a.b/c"])
def test_what_is_not_a_pattern_is_refused(bad: str) -> None:
    with pytest.raises(ValidationError, match="not a pattern"):
        HomeAssistantSkillSettings(control=(bad,))


def test_the_panel_can_edit_the_patterns_one_per_line() -> None:
    control = HomeAssistantSkillSettings.model_json_schema()["properties"]["control"]
    assert control["type"] == "array"
    assert control["items"] == {"type": "string"}
    assert control["format"] == "control-patterns"
    assert control["default"] == list(DEFAULT_CONTROL)


KITCHEN = ["switch.fan", "switch.freezer", "light.kitchen", "lock.back_door"]


async def act(
    control: tuple[str, ...], entities: list[str] | None = None, **arguments: Any
) -> tuple[str, list[tuple[str, dict[str, object]]]]:
    """The outcome of an action under these patterns, and what Home Assistant was sent."""
    host = FakeHost()
    if entities is not None:
        host.ha.result = {"referenced_entities": entities}
    skill = HomeAssistantSkill(host, HomeAssistantSkillSettings(control=control))
    out = await skill.run("core.ha.call_service", arguments, ctx())
    return out.key, host.ha.sent


async def test_an_entity_named_on_its_own_is_allowed_or_refused() -> None:
    target = {"entity_id": "switch.freezer"}
    call: dict[str, Any] = {"domain": "switch", "action": "turn_off"}
    assert await act(("*", "!switch.freezer"), **call, target=target) == ("core.ha.denied", [])
    assert await act((), **call, target=target) == ("core.ha.denied", [])
    # Home Assistant takes a target from the data too.
    assert await act(("*", "!switch.freezer"), **call, data=target) == ("core.ha.denied", [])
    both = {"entity_id": "switch.fan, switch.freezer"}
    assert await act(("*", "!switch.freezer"), **call, target=both) == ("core.ha.denied", [])
    key, sent = await act(("switch.*",), **call, target=target, data={"transition": 2})
    assert key == "core.ha.done"
    assert sent == [
        (
            "call_service",
            {
                "domain": "switch",
                "service": "turn_off",
                "target": {"entity_id": ["switch.freezer"]},
                "service_data": {"transition": 2},
            },
        )
    ]


@pytest.mark.parametrize(
    "target",
    [
        {"area_id": "kitchen"},
        {"floor_id": ["ground"]},
        {"label_id": "x"},
        {"device_id": "d"},
        {"entity_id": "group.kitchen"},
    ],
)
async def test_what_is_denied_is_left_out_of_a_room_or_group(target: dict[str, object]) -> None:
    key, sent = await act(
        ("*", "!switch.freezer"), KITCHEN, domain="switch", action="turn_off", target=target
    )
    assert key == "core.ha.done"
    assert [s[0] for s in sent] == ["extract_from_target", "call_service"]
    assert sent[0][1]["expand_group"] is True
    # The switches by name, never the room.
    assert sent[1][1]["target"] == {"entity_id": ["switch.fan"]}


async def test_a_room_where_everything_is_denied_is_refused() -> None:
    room = {"area_id": "kitchen"}
    key, sent = await act(
        ("*", "!switch.*"), KITCHEN, domain="switch", action="turn_off", target=room
    )
    assert (key, [s[0] for s in sent]) == ("core.ha.denied", ["extract_from_target"])
    # Home Assistant said nothing Seneschal understands.
    key, _ = await act(("*",), domain="switch", action="turn_off", target=room)
    assert key == "core.ha.denied"
    assert (
        await act(
            ("*", "!group.*"),
            KITCHEN,
            domain="switch",
            action="turn_off",
            target={"entity_id": "group.kitchen"},
        )
    ) == ("core.ha.denied", [])


async def test_homeassistant_actions_reach_every_domain_allowed() -> None:
    _, sent = await act(
        DEFAULT_CONTROL,
        KITCHEN,
        domain="homeassistant",
        action="turn_off",
        target={"area_id": "kitchen"},
    )
    assert sent[1][1]["target"] == {"entity_id": ["light.kitchen", "switch.fan", "switch.freezer"]}


async def test_actions_without_entities_of_their_own_are_matched_by_name() -> None:
    # A script is an action of its own name, too.
    denied = await act(DEFAULT_CONTROL, domain="script", action="open_up")
    assert denied == ("core.ha.denied", [])
    assert (await act(("notify.*",), domain="notify", action="send"))[0] == "core.ha.done"
    assert (await act(("light.*",), domain="notify", action="send")) == ("core.ha.denied", [])
    vendor: dict[str, Any] = {
        "domain": "vendor",
        "action": "blink",
        "target": {"entity_id": "light.kitchen"},
    }
    assert (await act(("light.*",), **vendor)) == ("core.ha.denied", [])
    assert (await act(("light.*", "vendor.blink"), **vendor))[0] == "core.ha.done"


async def test_all_means_every_entity_allowed() -> None:
    host = FakeHost()
    host.ha.result = [{"entity_id": e} for e in KITCHEN]
    skill = HomeAssistantSkill(host, HomeAssistantSkillSettings(control=("*", "!switch.freezer")))
    call = {"domain": "switch", "action": "turn_off", "target": {"entity_id": "all"}}
    assert (await skill.run("core.ha.call_service", call, ctx())).key == "core.ha.done"
    assert host.ha.sent[-1][1]["target"] == {"entity_id": ["switch.fan"]}


async def test_state_lookup() -> None:
    host = FakeHost()
    s = HomeAssistantSkill(host, HomeAssistantSkillSettings())
    host.ha.result = [
        {
            "entity_id": "sensor.t",
            "state": "21",
            "attributes": {"friendly_name": "Hall temperature"},
        }
    ]
    out = await s.run("core.ha.state", {"entity_id": "sensor.t"}, ctx())
    assert out.key == "core.ha.state"
    assert (
        await s.run("core.ha.state", {"entity_id": "sensor.x"}, ctx())
    ).key == "core.ha.error.no_such_entity"


def recognised(
    intent: str,
    slots: dict[str, Any] | None = None,
    targets: tuple[str, ...] = (),
    **more: Any,
) -> dict[str, Any]:
    """Home Assistant's answer to `conversation/agent/homeassistant/debug` for one sentence."""
    slots = slots or {}
    first = {
        "intent": {"name": intent},
        "slots": slots,
        "details": {k: {"name": k, "value": v, "text": v} for k, v in slots.items()},
        "targets": {t: {"matched": True} for t in targets},
        "match": True,
        "source": "builtin",
        "unmatched_slots": {},
        **more,
    }
    return {"results": [first]}


class SplitHa(FakeHa):
    """Answers a request and its recognition separately, each after a wait."""

    def __init__(self, done: object, found: object, slow: float = 0) -> None:
        super().__init__()
        self.done, self.found, self.slow = done, found, slow
        #: Whether the recognition was over when the request came.
        self.recognised_first = False
        self._recognised = False

    async def command(self, type_: str, **payload: object) -> object:
        self.sent.append((type_, payload))
        if type_ != "conversation/agent/homeassistant/debug":
            self.recognised_first = self._recognised
            if isinstance(self.done, Exception):
                raise self.done
            return self.done
        await asyncio.sleep(self.slow)
        self._recognised = True
        if isinstance(self.found, Exception):
            raise self.found
        return self.found


async def delegate(ha: SplitHa, **context: object) -> Any:
    host = FakeHost()
    host.ha = ha
    return await HomeAssistantSkill(host, HomeAssistantSkillSettings()).run(
        "core.ha.delegate", {"text": "turn on the lights"}, ctx(**context)
    )


async def test_a_typed_request_waits_for_the_recognition() -> None:
    """Home Assistant can mix up the two when they come at once with no satellite to tell them
    apart. A satellite's request is not held up."""
    typed, spoken = SplitHa(SAID, KITCHEN_ON, 0.02), SplitHa(SAID, KITCHEN_ON, 0.02)
    assert (await delegate(typed, device_id="dev1")).key == "core.ha.done.turned_on"
    assert typed.recognised_first
    out = await delegate(spoken, device_id="dev1", satellite_id="assist_satellite.kitchen")
    assert out.key == "core.ha.done.turned_on"
    assert not spoken.recognised_first


KITCHEN_ON = recognised("HassTurnOn", {"area": "kitchen", "domain": "light"}, ("light.k",))
SAID = response(
    "action_done",
    "Turned on the lights",
    success=[
        {"type": "area", "name": "Kitchen", "id": "kitchen"},
        {"type": "entity", "name": "Ceiling", "id": "light.k"},
    ],
    failed=[],
)


async def test_the_outcome_names_the_action_home_assistant_understood() -> None:
    ha = SplitHa(SAID, KITCHEN_ON)
    out = await delegate(ha, device_id="dev1")
    assert out.key == "core.ha.done.turned_on"
    assert out.facts["room"].value == "kitchen"
    assert out.facts["domain"].value == "light"
    assert out.facts["ha_speech"].value == "Turned on the lights"
    assert dict(ha.sent)["conversation/agent/homeassistant/debug"] == {
        "sentences": ["turn on the lights"],
        "language": "en",
        "device_id": "dev1",
    }


@pytest.mark.parametrize(
    "found",
    [
        HomeAssistantError("unknown_command", "Unknown command."),
        HomeAssistantUnavailable("down"),
        TimeoutError(),
        None,
        {"results": []},
        # An administrator's own sentence, whole or in part, and a trigger.
        recognised("HassTurnOn", {"domain": "light"}, source="custom", match=False),
        recognised("HassTurnOn", {"domain": "light"}, source="custom"),
        {"results": [{"match": True, "source": "trigger", "sentence_template": "movie time"}]},
    ],
)
async def test_what_is_not_recognised_keeps_home_assistant_s_words(found: object) -> None:
    out = await delegate(SplitHa(SAID, found))
    assert (out.key, out.facts["ha_speech"].value) == ("core.ha.done", "Turned on the lights")


@pytest.mark.parametrize(
    "found",
    [
        # No sentence matched as a whole: Home Assistant's looser matcher did it.
        {"results": [None]},
        recognised("HassLightSet", {"brightness": "20"}, match=False),
        # Something else was done, and an intent with no words here.
        recognised("HassTurnOn", {"name": "fan"}, ("fan.attic",)),
        recognised("HassSomethingNew"),
    ],
)
async def test_an_action_home_assistant_does_not_name_is_given_as_it_says_it(
    found: object,
) -> None:
    lit = [{"type": "entity", "name": "Ceiling", "id": "light.k"}]
    said = response("action_done", "Brightness set.", success=lit)
    out = await delegate(SplitHa(said, found))
    assert (out.key, out.facts["result"].value) == ("core.ha.done.other", "Brightness set")
    silent = response("action_done", "", success=lit)
    assert (await delegate(SplitHa(silent, found))).key == "core.ha.done"


async def test_a_slow_recognition_does_not_hold_up_the_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("seneschal.modules.skill_homeassistant.delegate.RECOGNISE_GRACE_S", 0.01)
    out = await asyncio.wait_for(delegate(SplitHa(SAID, KITCHEN_ON, slow=30)), 5)
    assert out.key == "core.ha.done"


async def test_a_partial_failure_keeps_home_assistant_s_words() -> None:
    partly = response("action_done", "Some failed", success=[], failed=[{"name": "Porch"}])
    out = await delegate(SplitHa(partly, KITCHEN_ON))
    assert out.key == "core.ha.done"
    assert out.facts["failed"].items == ("Porch",)


@pytest.mark.parametrize(
    ("speech", "success", "key"),
    [
        ("", [], "core.ha.done.never_mind"),
        ("", [{"type": "entity", "name": "Lamp", "id": "light.lamp"}], "core.ha.done"),
        ("Turned it off", [], "core.ha.done.other"),
    ],
)
async def test_silence_about_nothing_is_a_change_of_mind(
    speech: str, success: list[dict[str, str]], key: str
) -> None:
    """The looser matcher does not say what it took "cancel that" for."""
    done = response("action_done", speech, success=success, failed=[])
    out = await delegate(SplitHa(done, {"results": [None]}))
    assert (out.key, out.ends) == (key, key.endswith("never_mind"))


async def test_a_refused_recognition_is_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    host = FakeHost()
    host.ha = SplitHa(SAID, HomeAssistantError("unauthorized", "no"))
    skill = HomeAssistantSkill(host, HomeAssistantSkillSettings())
    with caplog.at_level(logging.WARNING):
        await skill.run("core.ha.delegate", {}, ctx())
        await skill.run("core.ha.delegate", {}, ctx())
    [record] = [r for r in caplog.records if "understood" in r.getMessage()]
    assert "unauthorized" in record.getMessage()


async def test_a_request_home_assistant_is_slow_to_answer() -> None:
    """A search for music can take longer than a command may."""
    out = await delegate(SplitHa(TimeoutError(), KITCHEN_ON))
    assert (out.key, out.severity) == ("core.ha.error.timeout", "error")


async def test_music_is_named_by_the_title_that_was_found() -> None:
    playing = response("action_done", "Playing media", success=[], failed=[])
    playing["response"]["speech_slots"] = {  # type: ignore[index]
        "media": {"title": "Clair de Lune", "media_class": "track", "can_play": True}
    }
    found = recognised(
        "HassMediaSearchAndPlay",
        {"search_query": "claire de loon", "area": "kitchen", "media_class": "track"},
    )
    out = await delegate(SplitHa(playing, found))
    assert out.key == "core.ha.done.playing"
    assert out.facts["media"].value == "Clair de Lune"
    assert out.facts["search"].value == "claire de loon"
    assert out.facts["room"].value == "kitchen"


@pytest.mark.parametrize(
    ("intent", "slots", "targets", "key"),
    [
        ("HassTurnOff", {"domain": "light"}, (), "turned_off"),
        ("HassTurnOn", {"name": "blinds"}, ("cover.b",), "opened"),
        ("HassTurnOff", {"name": "blinds"}, ("cover.b",), "closed"),
        ("HassTurnOn", {"name": "front door"}, ("lock.f",), "locked"),
        ("HassTurnOff", {"name": "front door"}, ("lock.f",), "unlocked"),
        ("HassTurnOn", {"name": "evening"}, ("scene.e",), "activated"),
        ("HassTurnOn", {"name": "bell"}, ("button.b",), "pressed"),
        ("HassTurnOn", {"area": "den"}, ("light.d", "fan.d"), "turned_on"),
        ("HassSetVolumeRelative", {"volume_step": "up"}, (), "volume_up"),
        ("HassSetVolumeRelative", {"volume_step": "down"}, (), "volume_down"),
        ("HassSetVolumeRelative", {"volume_step": -10}, (), "volume_down"),
        ("HassNevermind", {}, (), "never_mind"),
    ],
)
async def test_actions(
    intent: str, slots: dict[str, Any], targets: tuple[str, ...], key: str
) -> None:
    done = response("action_done", "x", success=[], failed=[])
    out = await delegate(SplitHa(done, recognised(intent, slots, targets)))
    assert out.key == f"core.ha.done.{key}"
    assert key in ACTIONS


def test_numbers_come_from_the_value_where_words_were_said() -> None:
    result = recognised("HassLightSet", {"name": "lamp", "temperature": "warm"})
    first = result["results"][0]
    first["slots"]["brightness"] = "full"
    first["details"]["brightness"] = {"name": "brightness", "value": 100, "text": "full"}
    found = understood(first)
    assert found is not None
    assert found.facts["brightness"].model_dump()["value"] == "100"
    # How warm a light's white is, not degrees.
    assert "temperature" not in found.facts
    result = recognised("HassSetVolumeRelative", {"volume_step": "20"})
    result["results"][0]["details"]["volume_step"]["value"] = -20.0
    found = understood(result["results"][0])
    assert found is not None
    assert action(found, frozenset()) == "volume_down"
    [first] = recognised("HassClimateSetTemperature", {"temperature": "20.50"})["results"]
    found = understood(first)
    assert found is not None
    assert found.facts["temperature"].model_dump()["value"] == "20.5"


def test_every_action_is_declared() -> None:
    declared = {o.key for o in HomeAssistantSkill.manifest().outcomes}
    assert {f"core.ha.done.{a}" for a in ACTIONS} <= declared
    assert {f"core.ha.query_answer.{q}" for q in QUESTIONS} <= declared


def states(intent: str, slots: dict[str, Any], **targets: bool) -> dict[str, Any]:
    """A question about these entities (`light__a` is light.a), each in the state asked or not."""
    result = recognised(intent, slots)
    result["results"][0]["targets"] = {
        name.replace("__", "."): {"matched": yes} for name, yes in targets.items()
    }
    return result


@pytest.mark.parametrize(
    ("found", "speech", "key", "facts"),
    [
        (
            recognised("HassClimateGetTemperature", {"area": "den"}),
            "21,5 degrees",
            "temperature",
            {"temperature": "21.5", "room": "den"},
        ),
        (recognised("HassGetWeather"), "12 °C and raining", "weather", {}),
        (recognised("HassTimerStatus"), "No timers.", "timer", {"answer": "No timers"}),
        (
            states("HassGetState", {"name": "door"}, cover__d=True),
            "Door is open",
            "state",
            {"answer": "Door is open"},
        ),
        (
            states("HassGetState", {"name": "Alex"}, person__a=True),
            "Alex is away",
            "whereabouts",
            {},
        ),
        (
            states("HassGetState", {"name": "door", "state": "open"}, cover__d=True),
            "Yes",
            "yes",
            {"state": "open"},
        ),
        (
            states("HassGetState", {"name": "door", "state": "open"}, cover__d=False),
            "No, closed",
            "no",
            {"answer": "No, closed"},
        ),
        (
            states("HassGetState", {"domain": "light", "state": "on"}, light__a=True),
            "1",
            "count",
            {"count": 1},
        ),
        (
            states("HassGetState", {"domain": "light", "state": "on"}, light__a=True),
            "Yes, Lamp",
            "check",
            {"answer": "Yes, Lamp"},
        ),
    ],
)
async def test_questions(found: object, speech: str, key: str, facts: dict[str, object]) -> None:
    out = await delegate(SplitHa(response("query_answer", speech), found))
    assert out.key == f"core.ha.query_answer.{key}"
    assert key in QUESTIONS
    assert out.facts["ha_speech"].value == speech
    assert {name: out.facts[name].value for name in facts} == facts


@pytest.mark.parametrize(
    ("found", "speech"),
    [
        (None, "It is so"),
        (recognised("HassGetWeather", source="custom"), "It is so"),
        (recognised("HassGetWeather"), ""),
    ],
)
async def test_other_answers_keep_home_assistant_s_words(found: object, speech: str) -> None:
    out = await delegate(SplitHa(response("query_answer", speech), found))
    assert (out.key, out.facts["ha_speech"].value) == ("core.ha.query_answer", speech)


@pytest.mark.parametrize(
    "found",
    [
        {"results": [None]},
        # Answered by the looser matcher: the closest sentence is not what was asked.
        recognised("HassTurnOn", match=False, unmatched_slots={"name": "kitchen ", "area": "is "}),
        recognised("HassGetSomethingNew"),
        recognised("HassClimateGetTemperature"),
    ],
)
async def test_an_answer_to_a_question_not_named_is_given_as_it_is(found: object) -> None:
    out = await delegate(SplitHa(response("query_answer", "Yes, Kitchen Lights."), found))
    assert (out.key, out.facts["answer"].value) == (
        "core.ha.query_answer.other",
        "Yes, Kitchen Lights",
    )


async def test_a_timer_s_time_left_is_an_answer_though_reported_as_done() -> None:
    done = response("action_done", "10 minutes left.", success=[], failed=[])
    out = await delegate(SplitHa(done, recognised("HassTimerStatus")))
    assert (out.key, out.facts["answer"].value) == ("core.ha.query_answer.timer", "10 minutes left")


async def test_what_home_assistant_does_not_know_is_named() -> None:
    sorry = response("error", "Sorry, I am not aware of any device", code="no_valid_targets")
    part = recognised("HassTurnOn", match=False, unmatched_slots={"name": " reeding  lamp "})
    out = await delegate(SplitHa(sorry, part))
    assert out.key == "core.ha.error.no_valid_targets"
    assert out.facts["unknown"].value == "reeding lamp"
    # It knows the words, but nothing it may use fits them.
    out = await delegate(SplitHa(sorry, KITCHEN_ON))
    assert out.key == "core.ha.error.no_valid_targets"
    assert "unknown" not in out.facts


def failed(
    code: str, speech: str, intent: str, slots: dict[str, Any], *targets: str, **more: Any
) -> tuple[str, dict[str, Any]]:
    """The outcome of a request that Home Assistant could not carry out, and its facts."""
    [first] = recognised(intent, slots, targets, **more)["results"]
    said = response("error", speech, code=code)
    out = outcome_from_response(said, understood(first), asking("en"), "turn it on")
    declared = {spec.key for spec in HomeAssistantSkill.manifest().outcomes}
    assert out.key in declared or code == "failed_to_handle"  # one of `core.ha.error.*`
    facts = {name: fact.model_dump()["value"] for name, fact in out.facts.items()}
    return out.key.removeprefix("core.ha."), facts


def test_why_home_assistant_could_not_do_it() -> None:
    none = "no_valid_targets"
    attic = {"area": "attic", "domain": "light"}
    key, facts = failed(none, "No light", "HassTurnOn", attic)
    assert key == "error.no_valid_targets"
    assert (facts["kind"], facts["room"]) == ("lights", "attic")
    # Named as it was said, or as Home Assistant calls the kind.
    curtains = {"floor": "upstairs", "domain": "cover", "device_class": "curtains"}
    key, facts = failed(none, "None", "HassTurnOn", curtains)
    assert (facts["kind"], facts["floor"]) == ("curtains", "upstairs")
    key, facts = failed(none, "None", "HassTurnOn", {"area": "attic", "domain": "siren"})
    assert "kind" not in facts
    key, facts = failed(none, "Push is not exposed", "HassTurnOn", {"name": "Push"})
    assert (key, facts["name"]) == ("error.not_exposed", "Push")
    lamps = ("light.a", "light.b")
    key, facts = failed(none, "Two lamps", "HassTurnOn", {"name": "lamp"}, *lamps)
    assert (key, facts["name"]) == ("error.several", "lamp")
    key, facts = failed(none, "Not there", "HassTurnOn", {"name": "lamp", "area": "attic"})
    assert key == "error.no_valid_targets"
    assert (facts["unknown"], facts["room"]) == ("lamp", "attic")
    # Without a speaker, or with several of which none is playing.
    key, facts = failed(none, "Not understood", "HassSetVolumeRelative", {"volume_step": "up"})
    assert (key, facts["kind"]) == ("error.no_valid_targets", "speakers")
    two = ("media_player.a", "media_player.b")
    key, facts = failed(none, "?", "HassSetVolumeRelative", {"volume_step": "up"}, *two)
    assert key == "error.which_one"
    song = {"search_query": "clair de lune"}
    key, facts = failed("failed_to_handle", "An error", "HassMediaSearchAndPlay", song)
    assert (key, facts["search"]) == ("error.nothing_found", "clair de lune")


@pytest.mark.parametrize("intent", ["HassMediaSearchAndPlay", ""])
def test_several_that_would_do_when_none_was_named(intent: str) -> None:
    speech = "Sorry, more than one device matched your request"
    key, facts = failed("no_valid_targets", speech, intent, {})
    assert (key, facts["ha_speech"]) == ("error.which_one", speech)


def test_a_reply_that_says_nothing_is_not_repeated() -> None:
    oops = "An unexpected error occurred."
    key, facts = failed("failed_to_handle", oops, "HassVacuumStart", {})
    assert (key, facts["ha_speech"]) == ("error.failed_to_handle", "")
    # What it does not know is no name: it did not follow, then.
    nameless: dict[str, Any] = {"match": False, "unmatched_slots": {"name": "up the heating"}}
    key, facts = failed("no_valid_targets", "Sorry", "HassTurnOn", {}, **nameless)
    assert (key, "unknown" in facts) == ("no_match", False)


# In Home Assistant's own words.


#: What each tool is in Home Assistant.
INTENTS = {
    "core.media.next": "HassMediaNext",
    "core.media.pause": "HassMediaPause",
    "core.media.previous": "HassMediaPrevious",
    "core.media.resume": "HassMediaUnpause",
    "core.media.stop": "HassMediaPause",
    "core.volume.down": "HassSetVolumeRelative",
    "core.volume.mute": "HassMediaPlayerMute",
    # It can mute only the room it is asked in.
    "set the volume to 0 percent in the {display}": "HassSetVolume",
    "set the volume to 30 percent in the {display}": "HassSetVolume",
    "core.volume.set": "HassSetVolume",
    "core.volume.unmute": "HassMediaPlayerUnmute",
    "core.volume.up": "HassSetVolumeRelative",
}
VALUES = {"percent": 20, "display": "hall", "kind": "book"}


@pytest.mark.parametrize("language", sorted(WORDS))
def test_home_assistant_has_these_sentences(language: str) -> None:
    data = get_intents(language)
    assert data is not None
    intents = Intents.from_dict(data)
    lists: dict[str, SlotList] = {
        "area": TextSlotList.from_strings(["kitchen", "hall"], name="area"),
        "name": TextSlotList.from_strings([], name="name"),
        "floor": TextSlotList.from_strings([], name="floor"),
    }
    assert {tool for tool, ways in WORDS[language].items() if ways} <= INTENTS.keys()
    for tool, ways in WORDS[language].items():
        for words in ways:
            if words == AS_SAID:
                continue
            said, here = words.format(**VALUES), {"area": "kitchen"}
            found = recognize_best(said, intents, slot_lists=lists, intent_context=here)
            assert found is not None, words
            assert found.intent.name == INTENTS.get(words, INTENTS[tool]), words
            heard = {name: slot.value for name, slot in found.entities.items()}
            assert heard["area"] == ("hall" if "{display}" in words else "kitchen"), words
            numbers = [abs(n) for n in heard.values() if isinstance(n, (int, float))]
            assert numbers == [int(n) for n in re.findall(r"\d+", said)], words


ASKED: list[tuple[list[tuple[str, dict[str, Any]]], list[str]]] = [
    ([("core.volume.set", {"percent": 50})], ["set the volume to 50 percent"]),
    (
        [("core.volume.up", {"percent": 20, "display": "hall"})],
        ["volume up by 20 percent in the hall"],
    ),
    ([("core.media.stop", {})], ["as said", "pause"]),
    ([("core.volume.mute", {"display": "hall"})], ["set the volume to 0 percent in the hall"]),
    ([("core.volume.unmute", {"display": "hall"})], ["set the volume to 30 percent in the hall"]),
    # Nothing that was said is left out, but what it could not know: what was paused there.
    ([("core.media.pause", {"percent": 20})], []),
    ([("core.media.resume", {"kind": "book"})], ["resume"]),
    ([("core.media.resume", {"kind": "book", "display": "hall"})], ["resume in the hall"]),
    ([("core.recipe.next", {})], []),
    ([("core.screen.next", {}), ("core.media.next", {})], ["next track"]),
    # A tool with no words here keeps what was said.
    ([("core.app.close", {})], ["as said"]),
    ([("core.timers.silence", {}), ("core.media.stop", {})], ["as said", "pause"]),
]


@pytest.mark.parametrize(("calls", "ways"), ASKED)
async def test_a_request_in_its_own_words(
    skill: tuple[HomeAssistantSkill, FakeHa],
    calls: list[tuple[str, dict[str, Any]]],
    ways: list[str],
) -> None:
    s, _ha = skill
    matches = [IntentMatch(tool_id=tool, arguments=arguments) for tool, arguments in calls]
    for language in ("en", "en-GB", "en_AU"):
        assert list(await s.reword(matches, ctx(text="as said", language=language))) == ways
    assert list(await s.reword(matches, ctx(text="as said", language="xx"))) == ["as said"]


@pytest.mark.parametrize(
    ("found", "theirs"),
    [
        ({"source": "trigger"}, True),
        ({"source": "custom", "match": True}, True),
        ({"source": "custom", "match": False}, False),
        ({"source": "builtin", "match": True}, False),
        (None, False),
    ],
)
async def test_an_administrators_own_sentence_stays_as_it_was_said(
    skill: tuple[HomeAssistantSkill, FakeHa], found: dict[str, Any] | None, theirs: bool
) -> None:
    s, ha = skill
    ha.result = {"results": [found]}
    louder = [IntentMatch(tool_id="core.volume.up")]
    ways = await s.reword(louder, ctx(text="turn it up"))
    assert list(ways) == ["turn it up" if theirs else "volume up"]
    assert await s.written(ctx(text="turn it up")) is theirs
    # It is not asked about words it has itself.
    ha.sent.clear()
    assert list(await s.reword(louder, ctx(text="volume up"))) == ["volume up"]
    assert ha.sent == []


async def test_an_administrators_sentence_said_politely(
    skill: tuple[HomeAssistantSkill, FakeHa],
) -> None:
    s, ha = skill
    polite = "could you please turn it up"
    ha.result = {"results": [None, {"source": "trigger"}]}
    assert await s.written(ctx(text=polite))
    assert ha.sent[-1][1]["sentences"] == [polite, "turn it up"]
    # What is only polite is not known in every language.
    ha.result = {"results": [None]}
    assert not await s.written(ctx(text=polite, language="xx"))
    assert ha.sent[-1][1]["sentences"] == [polite]
    ha.error = HomeAssistantUnavailable("gone")
    assert not await s.written(ctx(text=polite))
