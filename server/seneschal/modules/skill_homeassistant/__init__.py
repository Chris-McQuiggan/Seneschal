"""`core.skill.homeassistant`: delegation to Home Assistant's own agent and direct HA tools
(design 9.1, docs/modules/skill-homeassistant.md)."""

from __future__ import annotations

import asyncio
import json
import secrets
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from importlib import resources
from string import Formatter
from typing import cast

from pydantic import BaseModel, ConfigDict, Field

from seneschal import __version__
from seneschal.api import (
    MODULE_API_VERSION,
    Fact,
    FactSpec,
    HaAccess,
    Health,
    HomeAssistantError,
    HomeAssistantUnavailable,
    IntentMatch,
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
from seneschal.modules.skill_homeassistant.control import DEFAULT_CONTROL, Control, ControlPattern
from seneschal.modules.skill_homeassistant.understood import (
    ANSWERED_AS_DONE,
    LAST,
    Understood,
    action,
    answer,
    answer_outcomes,
    done_outcomes,
    is_administrators,
    media_facts,
    understood,
)

#: How to ask Home Assistant for what some of Seneschal's own tools do, by language, in the order
#: to try: what was said (`AS_SAID`), or a sentence that Home Assistant has. A sentence is for a
#: call with just the arguments it names; `display` is the room said after "in the". Home Assistant
#: does nothing like a tool that has none. Asked as it was said, it would take "volume five" for 5
#: percent, and "next step" for the next track.
WORDS: Mapping[str, Mapping[str, Sequence[str]]] = json.loads(
    (resources.files(__name__) / "words.json").read_text("utf-8")
)
#: What was said, as it was; all there is for a tool that `WORDS` does not hold.
AS_SAID = "{said}"

#: How long Home Assistant keeps an idle conversation (its CONVERSATION_TIMEOUT, spike S2).
CONVERSATION_IDLE_S = 300.0
#: How much longer than the request itself its recognition may take, before the reply goes out in
#: Home Assistant's words.
RECOGNISE_GRACE_S = 0.3

#: The keys of an action's target that name more than one entity at once.
_GROUPED = ("device_id", "area_id", "floor_id", "label_id")


_HA_SPEECH = FactSpec(
    type="text",
    example=TextFact(value="Turned on the lights."),
    description="Home Assistant's own reply",
)


_DONE = {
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
}


class HomeAssistantSkillSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    delegate: bool = True
    #: What direct tools may control. The panel edits it as rules, by this format.
    control: tuple[ControlPattern, ...] = Field(
        default=DEFAULT_CONTROL, json_schema_extra={"format": "control-patterns"}
    )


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


def outcome_from_response(result: object, found: Understood | None = None) -> Outcome:
    """Map a `conversation/process` result to an outcome, keeping HA's speech as `ha_speech`.
    `found` is what Home Assistant understood, which names the action or the question."""
    res = _dict(result)
    response = _dict(res.get("response"))
    speech = _str(_dict(_dict(response.get("speech")).get("plain")).get("speech")) or ""
    data = _dict(response.get("data"))
    facts: dict[str, Fact] = {"ha_speech": TextFact(value=speech)}
    kind = _str(response.get("response_type"))
    if kind == "action_done" and not (found and found.intent in ANSWERED_AS_DONE):
        success = [_dict(t) for t in _list(data.get("success"))]
        names = tuple(_str(t.get("name")) or "" for t in success)
        facts["targets"] = ListFact(items=tuple(n for n in names if n))
        failed = tuple(_str(_dict(t).get("name")) or "" for t in _list(data.get("failed")))
        if failed:
            # Home Assistant's own sentence says what went wrong.
            facts["failed"] = ListFact(items=tuple(n for n in failed if n))
            return Outcome(key="core.ha.done", facts=facts)
        changed = frozenset(
            str(t["id"]) for t in success if t.get("type") == "entity" and t.get("id")
        )
        name = action(found, changed) if found else None
        if found is None:
            return Outcome(key="core.ha.done", facts=facts)
        if name is None:
            if said := speech.strip().rstrip(".!"):
                return Outcome(
                    key="core.ha.done.other", facts={**facts, "result": TextFact(value=said)}
                )
            return Outcome(key="core.ha.done", facts=facts)
        return Outcome(
            key=f"core.ha.done.{name}",
            facts={**facts, **found.facts, **media_facts(response)},
            ends=name in LAST,
        )
    if kind in {"action_done", "query_answer"}:
        answered = answer(found, speech) if found else None
        if answered is None:
            return Outcome(key="core.ha.query_answer", facts=facts)
        question, more = answered
        return Outcome(key=f"core.ha.query_answer.{question}", facts={**facts, **more})
    code = _str(data.get("code")) or "unknown"
    if code == "no_intent_match":
        return Outcome(key="core.ha.no_match", facts=facts, severity="warning")
    if code == "no_valid_targets" and found is not None and found.unknown:
        facts["unknown"] = TextFact(value=found.unknown)
    return Outcome(key=f"core.ha.error.{_key_part(code)}", facts=facts, severity="error")


def unavailable() -> Outcome:
    return Outcome(
        key="core.ha.unavailable", severity="error", facts={"ha_speech": TextFact(value="")}
    )


def _ways(
    known: Mapping[str, Sequence[str]], call: IntentMatch, context: RequestContext
) -> Iterator[str]:
    """How to ask for what a call does: what was said, and the sentences for just its arguments."""
    for words in known.get(call.tool_id, (AS_SAID,)):
        if words == AS_SAID:
            yield context.text
        elif {name for _, name, _, _ in Formatter().parse(words) if name} == call.arguments.keys():
            yield words.format(**call.arguments)


class HomeAssistantSkill(Module[HomeAssistantSkillSettings]):
    settings_model = HomeAssistantSkillSettings

    def __init__(self, host: ModuleHost, settings: HomeAssistantSkillSettings) -> None:
        super().__init__(host, settings)
        self.conversations = ConversationIds()
        self._control = Control(settings.control)
        self._recognise_failed = False

    @classmethod
    def manifest(cls) -> Manifest:
        return Manifest(
            id="core.skill.homeassistant",
            version=__version__,
            api=MODULE_API_VERSION,
            kinds=("skill",),
            tools=(
                ToolSpec(
                    id="core.ha.delegate",
                    arguments={"text": "string"},
                    description=(
                        "Pass a request Seneschal has no sentence for to Home Assistant, which "
                        "may control devices"
                    ),
                ),
                ToolSpec(
                    id="core.ha.call_service",
                    arguments={"domain": "string", "action": "string", "target": "object"},
                    description="Run a Home Assistant action, such as turning on a light",
                ),
                ToolSpec(
                    id="core.ha.state",
                    arguments={"entity_id": "string"},
                    outcomes=(
                        "core.ha.state",
                        "core.ha.error.no_such_entity",
                        "core.ha.unavailable",
                    ),
                    read_only=True,  # get_states only reads
                    description="Read a device's state",
                ),
            ),
            outcomes=(
                OutcomeSpec(
                    key="core.ha.done",
                    facts=_DONE,
                    description="Done, with no key of its own, or with part of it failed",
                ),
                *done_outcomes({k: v for k, v in _DONE.items() if k != "failed"}),
                OutcomeSpec(
                    key="core.ha.query_answer",
                    facts={
                        "ha_speech": _HA_SPEECH.model_copy(
                            update={"example": TextFact(value="The kitchen is 21 degrees.")}
                        )
                    },
                ),
                *answer_outcomes({"ha_speech": _HA_SPEECH}),
                OutcomeSpec(key="core.ha.no_match", facts={"ha_speech": _HA_SPEECH}),
                OutcomeSpec(
                    key="core.ha.error.no_valid_targets",
                    description="Home Assistant knows no such device, room or floor, or none it "
                    "may use",
                    facts={
                        "ha_speech": _HA_SPEECH.model_copy(
                            update={
                                "example": TextFact(
                                    value="Sorry, I am not aware of any device called reeding lamp"
                                )
                            }
                        ),
                        "unknown": FactSpec(
                            type="text",
                            optional=True,
                            example=TextFact(value="reeding lamp"),
                            description="What it does not know, as it was heard",
                        ),
                    },
                ),
                OutcomeSpec(
                    key="core.ha.error.*",
                    facts={"ha_speech": _HA_SPEECH.model_copy(update={"optional": True})},
                    description="Any error Home Assistant reports, by its code",
                ),
                OutcomeSpec(
                    key="core.ha.error.timeout",
                    description="Home Assistant is slow to answer, as when it searches for music; "
                    "it may still do what was asked",
                ),
                OutcomeSpec(key="core.ha.error.unknown_tool"),
                OutcomeSpec(key="core.ha.error.no_such_entity"),
                OutcomeSpec(key="core.ha.denied"),
                OutcomeSpec(key="core.ha.unavailable"),
                OutcomeSpec(
                    key="core.ha.state",
                    facts={
                        "entity": FactSpec(type="text", example=TextFact(value="the front door")),
                        "state": FactSpec(type="text", example=TextFact(value="closed")),
                    },
                ),
            ),
            secrets=("ha_token",),
            network=("{setting: url}",),
            ha=HaAccess(
                commands=(
                    "conversation/process",
                    "conversation/agent/homeassistant/debug",
                    "call_service",
                    "extract_from_target",
                    "get_states",
                ),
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
            if tool_id == "core.ha.delegate":
                return await self._delegate(str(arguments.get("text", context.text)), context)
            if tool_id == "core.ha.call_service":
                return await self._call_service(arguments)
            if tool_id == "core.ha.state":
                return await self._state(str(arguments.get("entity_id", "")))
        except HomeAssistantUnavailable:
            return unavailable()
        except TimeoutError:
            return Outcome(key="core.ha.error.timeout", severity="error")
        except HomeAssistantError as err:
            return Outcome(key=f"core.ha.error.{_key_part(err.code)}", severity="error")
        return Outcome(key="core.ha.error.unknown_tool", severity="error")

    async def reword(self, calls: Sequence[IntentMatch], context: RequestContext) -> Sequence[str]:
        """Home Assistant's own words for these calls (`WORDS`). A sentence that an administrator
        wrote there, or as a trigger, goes to it as it was said."""
        known = WORDS.get(context.language.replace("_", "-").split("-")[0], {})
        ways = tuple(dict.fromkeys(way for call in calls for way in _ways(known, call, context)))
        if ways[:1] == (context.text,):
            return ways
        theirs = is_administrators(await self._recognition(context.text, context))
        return (context.text,) if theirs else ways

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
        recognising = asyncio.create_task(self._recognise(text, context))
        grace_s = RECOGNISE_GRACE_S
        try:
            if not context.satellite_id:
                # Home Assistant keeps what it has worked out so far by sentence, device and
                # satellite. Asked twice at once, it can take the first one's unfinished result
                # for the answer to the second, and say that it did not follow. The recognition
                # never names a satellite, so a satellite's request cannot meet it.
                await asyncio.wait({recognising}, timeout=grace_s)
                grace_s = 0
            result = await self.host.home_assistant.command("conversation/process", **payload)
            await asyncio.wait({recognising}, timeout=grace_s)
            found = recognising.result() if recognising.done() else None
        finally:
            recognising.cancel()
        return outcome_from_response(result, found)

    async def _recognise(self, text: str, context: RequestContext) -> Understood | None:
        """What Home Assistant understands of the text; None if it does not say, and the reply is
        then in its words, as it is for anything not recognised."""
        return understood(await self._recognition(text, context))

    async def _recognition(self, text: str, context: RequestContext) -> object:
        """What Home Assistant's own sentences make of the text, without running it; None if it
        does not say. The command is one of its panel's own tools, so it may change."""
        payload: dict[str, object] = {"sentences": [text], "language": context.language}
        if context.device_id:
            payload["device_id"] = context.device_id
        try:
            result = await self.host.home_assistant.command(
                "conversation/agent/homeassistant/debug", **payload
            )
        except (HomeAssistantUnavailable, TimeoutError):
            return None
        except HomeAssistantError as err:
            if not self._recognise_failed:
                self._recognise_failed = True
                self.host.logger.warning(
                    "Home Assistant does not say what it understood (%s): replies about the home "
                    "are in its words",
                    err.code,
                )
            return None
        self._recognise_failed = False
        return result

    def may_control(self, entity_id: str) -> bool:
        """For other modules' tools (`seneschal.api.ControlList`)."""
        return self._control.allows(entity_id)

    async def _call_service(self, arguments: Mapping[str, object]) -> Outcome:
        domain = str(arguments.get("domain", ""))
        action = str(arguments.get("action", ""))
        data = _dict(arguments.get("data"))
        # Home Assistant also takes a target from the action's data.
        moved = {k: data[k] for k in ("entity_id", *_GROUPED) if k in data}
        data = {k: v for k, v in data.items() if k not in moved}
        target = {**moved, **_dict(arguments.get("target"))}
        entities: tuple[str, ...] = ()
        if target:
            found = await self._controllable(domain, f"{domain}.{action}", target)
            if found is None:
                return Outcome(key="core.ha.denied", severity="warning")
            entities = found
            target = {"entity_id": list(entities)}
        elif not self._control.allows(f"{domain}.{action}"):
            return Outcome(key="core.ha.denied", severity="warning")
        await self.host.home_assistant.command(
            "call_service",
            domain=domain,
            service=action,
            target=target,
            service_data=data,
        )
        return Outcome(key="core.ha.done", facts={"targets": ListFact(items=entities)})

    async def _controllable(
        self, domain: str, action: str, target: dict[str, object]
    ) -> tuple[str, ...] | None:
        """The target's entities the administrator allows, sorted; None when there are none, or
        when one named on its own is denied. Home Assistant says what a room, floor, label,
        device or group holds, so that what is denied is left out of it."""
        control = self._control
        named = _names(target.get("entity_id"))
        if any(control.denies(e) for e in named):
            return None
        groups = [e for e in named if e.startswith("group.")]
        found = {e for e in named if e != "all" and e not in groups}
        if not all(control.allows(e) for e in found):
            return None
        if "all" in named:
            states = await self.host.home_assistant.command("get_states")
            found |= {str(_dict(s).get("entity_id", "")) for s in _list(states)}
        if groups or any(target.get(key) for key in _GROUPED):
            resolved = await self.host.home_assistant.command(
                "extract_from_target",
                target={**target, "entity_id": groups},
                expand_group=True,
            )
            found |= {str(e) for e in _list(_dict(resolved).get("referenced_entities"))}
        allowed = {e for e in found if control.allows(e)}
        if domain != "homeassistant":
            # An action works on its own domain's entities; one that works on others', such as
            # an integration's own action, must be allowed itself.
            own = {e for e in found if e.split(".", 1)[0] == domain}
            if own:
                allowed &= own
            elif not control.allows(action):
                return None
        return tuple(sorted(allowed)) or None

    async def _state(self, entity_id: str) -> Outcome:
        states = await self.host.home_assistant.command("get_states")
        for state in _list(states):
            s = _dict(state)
            if s.get("entity_id") == entity_id:
                name = _str(_dict(s.get("attributes")).get("friendly_name")) or entity_id
                return Outcome(
                    key="core.ha.state",
                    facts={
                        "entity": TextFact(value=name),
                        "state": TextFact(value=_str(s.get("state")) or ""),
                    },
                )
        return Outcome(key="core.ha.error.no_such_entity", severity="error")


def _dict(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def _list(value: object) -> list[object]:
    return cast(list[object], value) if isinstance(value, list) else []


def _str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _key_part(code: str) -> str:
    cleaned = "".join(c if c.isalnum() else "_" for c in code.lower()).strip("_")
    return cleaned if cleaned and cleaned[0].isalpha() else f"code_{cleaned or 'unknown'}"


def _names(value: object) -> tuple[str, ...]:
    """Entity IDs given as one, several or a comma-separated text, as Home Assistant takes them."""
    items = value.split(",") if isinstance(value, str) else [str(v) for v in _list(value)]
    return tuple(name for item in items if (name := item.strip().lower()))
