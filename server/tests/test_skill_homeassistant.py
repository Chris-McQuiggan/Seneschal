from collections.abc import AsyncIterator

import pytest

from seneschal.api import HomeAssistantError, HomeAssistantUnavailable, RequestContext
from seneschal.modules.skill_homeassistant import (
    ConversationIds,
    HomeAssistantSkill,
    HomeAssistantSkillSettings,
    action_allowed,
    outcome_from_response,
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


def test_action_allowed_rules() -> None:
    none = HomeAssistantSkillSettings()
    assert not action_allowed("light", ("light.kitchen",), none)
    lights = HomeAssistantSkillSettings(allowlist=("light",))
    assert action_allowed("light", ("light.kitchen",), lights)
    assert not action_allowed(
        "lock", ("lock.front",), HomeAssistantSkillSettings(allowlist=("lock",))
    )
    one = HomeAssistantSkillSettings(allowlist=("switch.fan",))
    assert action_allowed("switch", ("switch.fan",), one)
    assert not action_allowed("switch", ("switch.heater",), one)
    assert not action_allowed("light", ("lock.front",), lights)


async def test_call_service_denied_and_allowed() -> None:
    host = FakeHost()
    s = HomeAssistantSkill(host, HomeAssistantSkillSettings(allowlist=("light",)))
    out = await s.run(
        "ha.call_service",
        {"domain": "lock", "action": "unlock", "target": {"entity_id": "lock.f"}},
        ctx(),
    )
    assert out.key == "ha.denied"
    assert host.ha.sent == []
    out = await s.run(
        "ha.call_service",
        {"domain": "light", "action": "turn_on", "target": {"entity_id": ["light.k"]}},
        ctx(),
    )
    assert out.key == "ha.done"
    assert host.ha.sent[0][0] == "call_service"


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
