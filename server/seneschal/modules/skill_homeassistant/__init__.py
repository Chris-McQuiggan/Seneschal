"""`skill.homeassistant`: delegation to Home Assistant's own agent and direct HA tools
(design 9.1, docs/modules/skill-homeassistant.md)."""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable, Mapping
from typing import cast

from pydantic import BaseModel, ConfigDict

from seneschal import __version__
from seneschal.api import (
    MODULE_API_VERSION,
    FactSpec,
    HaAccess,
    Health,
    HomeAssistantError,
    HomeAssistantUnavailable,
    ListFact,
    Manifest,
    Module,
    ModuleHost,
    Outcome,
    OutcomeSpec,
    RequestContext,
    TextFact,
    ToolSpec,
)

#: How long Home Assistant keeps an idle conversation (its CONVERSATION_TIMEOUT, spike S2).
CONVERSATION_IDLE_S = 300.0

DEFAULT_DENY_LIST = ("lock", "alarm_control_panel", "cover", "valve")


_HA_SPEECH = FactSpec(
    type="text",
    example=TextFact(value="Turned on the lights."),
    description="Home Assistant's own reply",
)


class HomeAssistantSkillSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    delegate: bool = True
    allowlist: tuple[str, ...] = ()
    deny_list: tuple[str, ...] = DEFAULT_DENY_LIST


class ConversationIds:
    """Seneschal's own conversation IDs for delegation, one per character and pipeline
    conversation, kept while Home Assistant keeps the conversation.

    Home Assistant lets only the user who started a conversation continue it, and replaces a
    ULID it does not know, so the pipeline's ID is never reused (spike S2).
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._ids: dict[tuple[str, str], tuple[str, float]] = {}

    def for_request(self, character_id: str, pipeline_conversation_id: str | None) -> str:
        now = self._clock()
        self._ids = {k: v for k, v in self._ids.items() if now - v[1] < CONVERSATION_IDLE_S}
        if pipeline_conversation_id is None:
            return _new_id(character_id)
        key = (character_id, pipeline_conversation_id)
        current = self._ids.get(key)
        cid = current[0] if current else _new_id(character_id)
        self._ids[key] = (cid, now)
        return cid


def _new_id(character_id: str) -> str:
    # Not a ULID: lower-case words and hex, so HA keeps it as given.
    return f"seneschal-{character_id}-{secrets.token_hex(8)}"


def outcome_from_response(result: object) -> Outcome:
    """Map a `conversation/process` result to an outcome, keeping HA's speech as `ha_speech`."""
    res = _dict(result)
    response = _dict(res.get("response"))
    speech = _str(_dict(_dict(response.get("speech")).get("plain")).get("speech")) or ""
    data = _dict(response.get("data"))
    facts: dict[str, TextFact | ListFact] = {"ha_speech": TextFact(value=speech)}
    kind = _str(response.get("response_type"))
    if kind == "action_done":
        names = tuple(_str(_dict(t).get("name")) or "" for t in _list(data.get("success")))
        facts["targets"] = ListFact(items=tuple(n for n in names if n))
        failed = tuple(_str(_dict(t).get("name")) or "" for t in _list(data.get("failed")))
        if failed:
            facts["failed"] = ListFact(items=tuple(n for n in failed if n))
        return Outcome(key="ha.done", facts=dict(facts))
    if kind == "query_answer":
        return Outcome(key="ha.query_answer", facts=dict(facts))
    code = _str(data.get("code")) or "unknown"
    if code == "no_intent_match":
        return Outcome(key="ha.no_match", facts=dict(facts), severity="warning")
    return Outcome(key=f"ha.error.{_key_part(code)}", facts=dict(facts), severity="error")


def unavailable() -> Outcome:
    return Outcome(key="ha.unavailable", severity="error", facts={"ha_speech": TextFact(value="")})


def action_allowed(
    domain: str, entity_ids: tuple[str, ...], settings: HomeAssistantSkillSettings
) -> bool:
    """Direct tools act only inside the allowlist and never inside the deny list (design 13)."""
    if domain in settings.deny_list:
        return False
    for entity in entity_ids:
        if entity.split(".", 1)[0] in settings.deny_list or entity in settings.deny_list:
            return False
    if not settings.allowlist:
        return False
    if domain in settings.allowlist:
        return all(e.split(".", 1)[0] == domain or e in settings.allowlist for e in entity_ids)
    return bool(entity_ids) and all(e in settings.allowlist for e in entity_ids)


class HomeAssistantSkill(Module[HomeAssistantSkillSettings]):
    settings_model = HomeAssistantSkillSettings

    def __init__(self, host: ModuleHost, settings: HomeAssistantSkillSettings) -> None:
        super().__init__(host, settings)
        self.conversations = ConversationIds()

    @classmethod
    def manifest(cls) -> Manifest:
        return Manifest(
            id="skill.homeassistant",
            version=__version__,
            api=MODULE_API_VERSION,
            kinds=("skill",),
            tools=(
                ToolSpec(
                    id="ha.delegate",
                    arguments={"text": "string"},
                    description=(
                        "Pass a request Seneschal has no sentence for to Home Assistant, which "
                        "may control devices"
                    ),
                ),
                ToolSpec(
                    id="ha.call_service",
                    arguments={"domain": "string", "action": "string", "target": "object"},
                    description="Run a Home Assistant action, such as turning on a light",
                ),
                ToolSpec(
                    id="ha.state",
                    arguments={"entity_id": "string"},
                    outcomes=("ha.state", "ha.error.no_such_entity", "ha.unavailable"),
                    read_only=True,  # get_states only reads
                    description="Read a device's state",
                ),
            ),
            outcomes=(
                OutcomeSpec(
                    key="ha.done",
                    facts={
                        "ha_speech": _HA_SPEECH,
                        "targets": FactSpec(
                            type="list",
                            optional=True,
                            example=ListFact(items=("the kitchen light", "the hall light")),
                            description="What Home Assistant changed",
                        ),
                        "failed": FactSpec(
                            type="list",
                            optional=True,
                            example=ListFact(items=("the porch light",)),
                            description="What it could not change",
                        ),
                    },
                ),
                OutcomeSpec(
                    key="ha.query_answer",
                    facts={
                        "ha_speech": _HA_SPEECH.model_copy(
                            update={"example": TextFact(value="The kitchen is 21 degrees.")}
                        )
                    },
                ),
                OutcomeSpec(key="ha.no_match", facts={"ha_speech": _HA_SPEECH}),
                OutcomeSpec(
                    key="ha.error.*",
                    facts={"ha_speech": _HA_SPEECH.model_copy(update={"optional": True})},
                    description="Any error Home Assistant reports, by its code",
                ),
                OutcomeSpec(key="ha.error.unknown_tool"),
                OutcomeSpec(key="ha.error.no_such_entity"),
                OutcomeSpec(key="ha.denied"),
                OutcomeSpec(key="ha.unavailable"),
                OutcomeSpec(
                    key="ha.state",
                    facts={
                        "entity": FactSpec(type="text", example=TextFact(value="the front door")),
                        "state": FactSpec(type="text", example=TextFact(value="closed")),
                    },
                ),
            ),
            secrets=("ha_token",),
            network=("{setting: url}",),
            ha=HaAccess(
                commands=("conversation/process", "call_service", "get_states"),
            ),
        )

    def health(self) -> Health:
        if self.host.home_assistant.connected:
            return Health.ok()
        return Health.down("Home Assistant is not connected")

    async def run(
        self, tool_id: str, arguments: Mapping[str, object], context: RequestContext
    ) -> Outcome:
        if not self.host.home_assistant.connected:
            return unavailable()
        try:
            if tool_id == "ha.delegate":
                return await self._delegate(str(arguments.get("text", context.text)), context)
            if tool_id == "ha.call_service":
                return await self._call_service(arguments)
            if tool_id == "ha.state":
                return await self._state(str(arguments.get("entity_id", "")))
        except HomeAssistantUnavailable:
            return unavailable()
        except HomeAssistantError as err:
            return Outcome(key=f"ha.error.{_key_part(err.code)}", severity="error")
        return Outcome(key="ha.error.unknown_tool", severity="error")

    async def _delegate(self, text: str, context: RequestContext) -> Outcome:
        cid = self.conversations.for_request(context.character_id, context.conversation_id)
        payload: dict[str, object] = {
            "text": text,
            "language": context.language,
            "agent_id": "conversation.home_assistant",
            "conversation_id": cid,
        }
        if context.device_id:
            payload["device_id"] = context.device_id
        if context.satellite_id:
            payload["satellite_id"] = context.satellite_id
        result = await self.host.home_assistant.command("conversation/process", **payload)
        return outcome_from_response(result)

    async def _call_service(self, arguments: Mapping[str, object]) -> Outcome:
        domain = str(arguments.get("domain", ""))
        action = str(arguments.get("action", ""))
        target = _dict(arguments.get("target"))
        entities = tuple(str(e) for e in _list(target.get("entity_id"))) or (
            (str(target["entity_id"]),) if isinstance(target.get("entity_id"), str) else ()
        )
        if not action_allowed(domain, entities, self.settings):
            return Outcome(key="ha.denied", severity="warning")
        await self.host.home_assistant.command(
            "call_service",
            domain=domain,
            service=action,
            target=target,
            service_data=_dict(arguments.get("data")),
        )
        return Outcome(key="ha.done", facts={"targets": ListFact(items=entities)})

    async def _state(self, entity_id: str) -> Outcome:
        states = await self.host.home_assistant.command("get_states")
        for state in _list(states):
            s = _dict(state)
            if s.get("entity_id") == entity_id:
                name = _str(_dict(s.get("attributes")).get("friendly_name")) or entity_id
                return Outcome(
                    key="ha.state",
                    facts={
                        "entity": TextFact(value=name),
                        "state": TextFact(value=_str(s.get("state")) or ""),
                    },
                )
        return Outcome(key="ha.error.no_such_entity", severity="error")


def _dict(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def _list(value: object) -> list[object]:
    return cast(list[object], value) if isinstance(value, list) else []


def _str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _key_part(code: str) -> str:
    cleaned = "".join(c if c.isalnum() else "_" for c in code.lower()).strip("_")
    return cleaned if cleaned and cleaned[0].isalpha() else f"code_{cleaned or 'unknown'}"
