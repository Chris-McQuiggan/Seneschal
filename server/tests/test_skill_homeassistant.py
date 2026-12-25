from collections.abc import AsyncIterator
from typing import Any

import pytest
from pydantic import ValidationError

from seneschal.api import HomeAssistantError, HomeAssistantUnavailable, RequestContext
from seneschal.modules.skill_homeassistant import (
    ConversationIds,
    HomeAssistantSkill,
    HomeAssistantSkillSettings,
    outcome_from_response,
)
from seneschal.modules.skill_homeassistant.control import DEFAULT_CONTROL, Control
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
    assert m.id == "skill.homeassistant"
    assert "ha.delegate" in {t.id for t in m.tools}


def test_response_mapping() -> None:
    done = outcome_from_response(
        response("action_done", "Turned on the light", success=[{"name": "Kitchen", "id": "l"}])
    )
    assert done.key == "ha.done"
    assert done.facts["ha_speech"].model_dump()["value"] == "Turned on the light"
    assert done.facts["targets"].model_dump()["items"] == ("Kitchen",)
    assert outcome_from_response(response("query_answer", "It is 20 degrees")).key == (
        "ha.query_answer"
    )
    assert outcome_from_response(response("error", "Sorry", code="no_intent_match")).key == (
        "ha.no_match"
    )
    assert outcome_from_response(response("error", "Sorry", code="no_valid_targets")).key == (
        "ha.error.no_valid_targets"
    )
    assert outcome_from_response({}).key == "ha.error.unknown"


async def test_delegate_sends_device_satellite_and_own_conversation_id(
    skill: tuple[HomeAssistantSkill, FakeHa],
) -> None:
    s, ha = skill
    ha.result = response("action_done", "Done")
    c = ctx(device_id="dev1", satellite_id="assist_satellite.k", conversation_id="01ULIDXYZ")
    out = await s.run("ha.delegate", {"text": "turn on the light"}, c)
    assert out.key == "ha.done"
    kind, payload = ha.sent[0]
    assert kind == "conversation/process"
    assert payload["device_id"] == "dev1"
    assert payload["satellite_id"] == "assist_satellite.k"
    assert payload["agent_id"] == "conversation.home_assistant"
    cid = str(payload["conversation_id"])
    assert cid.startswith("seneschal-alpha-")
    assert cid != "01ULIDXYZ"
    await s.run("ha.delegate", {"text": "turn it off"}, c)
    assert ha.sent[1][1]["conversation_id"] == cid


async def test_unavailable_and_errors_become_outcomes(
    skill: tuple[HomeAssistantSkill, FakeHa],
) -> None:
    s, ha = skill
    ha.error = HomeAssistantUnavailable("down")
    assert (await s.run("ha.delegate", {}, ctx())).key == "ha.unavailable"
    ha.error = HomeAssistantError("unauthorized", "no")
    assert (await s.run("ha.delegate", {}, ctx())).key == "ha.error.unauthorized"
    ha.connected = False
    assert (await s.run("ha.delegate", {}, ctx())).key == "ha.unavailable"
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
    out = await skill.run("ha.call_service", arguments, ctx())
    return out.key, host.ha.sent


async def test_an_entity_named_on_its_own_is_allowed_or_refused() -> None:
    target = {"entity_id": "switch.freezer"}
    call: dict[str, Any] = {"domain": "switch", "action": "turn_off"}
    assert await act(("*", "!switch.freezer"), **call, target=target) == ("ha.denied", [])
    assert await act((), **call, target=target) == ("ha.denied", [])
    # Home Assistant takes a target from the data too.
    assert await act(("*", "!switch.freezer"), **call, data=target) == ("ha.denied", [])
    both = {"entity_id": "switch.fan, switch.freezer"}
    assert await act(("*", "!switch.freezer"), **call, target=both) == ("ha.denied", [])
    key, sent = await act(("switch.*",), **call, target=target, data={"transition": 2})
    assert key == "ha.done"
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
    assert key == "ha.done"
    assert [s[0] for s in sent] == ["extract_from_target", "call_service"]
    assert sent[0][1]["expand_group"] is True
    # The switches by name, never the room.
    assert sent[1][1]["target"] == {"entity_id": ["switch.fan"]}


async def test_a_room_where_everything_is_denied_is_refused() -> None:
    room = {"area_id": "kitchen"}
    key, sent = await act(
        ("*", "!switch.*"), KITCHEN, domain="switch", action="turn_off", target=room
    )
    assert (key, [s[0] for s in sent]) == ("ha.denied", ["extract_from_target"])
    # Home Assistant said nothing Seneschal understands.
    key, _ = await act(("*",), domain="switch", action="turn_off", target=room)
    assert key == "ha.denied"
    assert (
        await act(
            ("*", "!group.*"),
            KITCHEN,
            domain="switch",
            action="turn_off",
            target={"entity_id": "group.kitchen"},
        )
    ) == ("ha.denied", [])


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
    assert denied == ("ha.denied", [])
    assert (await act(("notify.*",), domain="notify", action="send"))[0] == "ha.done"
    assert (await act(("light.*",), domain="notify", action="send")) == ("ha.denied", [])
    vendor: dict[str, Any] = {
        "domain": "vendor",
        "action": "blink",
        "target": {"entity_id": "light.kitchen"},
    }
    assert (await act(("light.*",), **vendor)) == ("ha.denied", [])
    assert (await act(("light.*", "vendor.blink"), **vendor))[0] == "ha.done"


async def test_all_means_every_entity_allowed() -> None:
    host = FakeHost()
    host.ha.result = [{"entity_id": e} for e in KITCHEN]
    skill = HomeAssistantSkill(host, HomeAssistantSkillSettings(control=("*", "!switch.freezer")))
    call = {"domain": "switch", "action": "turn_off", "target": {"entity_id": "all"}}
    assert (await skill.run("ha.call_service", call, ctx())).key == "ha.done"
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
    out = await s.run("ha.state", {"entity_id": "sensor.t"}, ctx())
    assert out.key == "ha.state"
    assert (
        await s.run("ha.state", {"entity_id": "sensor.x"}, ctx())
    ).key == "ha.error.no_such_entity"
