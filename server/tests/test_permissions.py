"""A character's permissions: which skills and tools it may use (design 5.1)."""

from __future__ import annotations

from typing import Any

from seneschal.core.characters import Character
from seneschal.core.conversation import Reply
from tests.test_admin_api import Api


async def ask(api: Api, character_id: str, text: str) -> Reply:
    character = api.core.known[character_id]
    return await api.core.conversation.handle(
        character, text, language="en", conversation_id=None, device_id=None, satellite_id=None
    )


async def set_permissions(api: Api, character_id: str, **permissions: Any) -> Character:
    current = api.core.known[character_id].model_dump(exclude={"id", "port"})
    status, out = await api.call(
        "PUT",
        f"/api/admin/characters/{character_id}",
        {**current, "permissions": permissions},
    )
    assert status == 200, out
    return Character.model_validate(out["character"])


async def test_a_denied_skill_is_refused_in_character(api: Api) -> None:
    delegated: list[object] = []
    api.ha.handlers["conversation/process"] = lambda msg: (
        delegated.append(msg)
        or {"response": {"response_type": "action_done", "speech": {"plain": {"speech": "Done."}}}}
    )
    assert (await ask(api, "isabeau", "what time is it")).outcome_key == "core.clock.time"

    status, made = await api.call("POST", "/api/admin/characters", {"name": "Cook"})
    assert status == 201, made
    character = await set_permissions(
        api, "isabeau", denied_skills=["core.skill.clock"], denied_tools=["core.ha.delegate"]
    )
    assert character.permissions.denied_skills == ("core.skill.clock",)

    reply = await ask(api, "isabeau", "what time is it")
    assert reply.outcome_key == "core.character.not_permitted"
    assert "Cook" in reply.text  # the shipped lines send the person to who may
    assert (await ask(api, "cook", "what time is it")).outcome_key == "core.clock.time"

    # Denying Home Assistant's own handling refuses what Seneschal has no sentence for.
    reply = await ask(api, "isabeau", "open the garage")
    assert reply.outcome_key == "core.character.not_permitted"
    assert delegated == []
    assert (await ask(api, "cook", "open the garage")).outcome_key == "core.ha.done"
    assert len(delegated) == 1


async def test_a_denied_tool_and_no_one_else_allowed(api: Api) -> None:
    await set_permissions(api, "isabeau", denied_tools=["core.maths.calculate"])
    reply = await ask(api, "isabeau", "what is 6 times 7")
    assert reply.outcome_key == "core.character.not_permitted"
    assert "Cook" not in reply.text
    assert reply.text  # the shipped line for when no other character may
    reply = await ask(api, "isabeau", "convert 2 cups to millilitres")
    assert reply.outcome_key == "core.maths.converted"  # the skill's other tool is allowed


async def test_permissions_are_checked_and_skills_listed(api: Api) -> None:
    current = api.core.known["isabeau"].model_dump(exclude={"id", "port"})
    status, err = await api.call(
        "PUT",
        "/api/admin/characters/isabeau",
        {**current, "permissions": {"denied_skills": ["Not An ID"]}},
    )
    assert status == 422, err

    status, skills = await api.call("GET", "/api/admin/skills")
    assert status == 200
    by_id = {s["id"]: s for s in skills}
    assert by_id["core.skill.clock"]["running"]
    tools = {t["id"]: t for s in skills for t in s["tools"]}
    assert tools["core.clock.time"] == {
        "id": "core.clock.time",
        "description": "Say the time",
        "read_only": True,
        "person": "none",
        "person_default": "none",
        "always": False,
    }
    assert not tools["core.ha.delegate"]["read_only"]
    assert "Home Assistant" in tools["core.ha.delegate"]["description"]
    assert "core.responder.templates" not in by_id  # not a skill
