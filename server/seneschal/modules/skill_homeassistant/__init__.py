"""`core.skill.homeassistant`: delegation to Home Assistant's own agent and direct HA tools
(design 9.1, docs/modules/skill-homeassistant.md)."""

from __future__ import annotations

import json
from collections.abc import Collection, Iterator, Mapping, Sequence
from importlib import resources
from string import Formatter

from pydantic import BaseModel, ConfigDict, Field

from seneschal import __version__
from seneschal.api import (
    MODULE_API_VERSION,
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
    Standing,
    TextFact,
    ToolSpec,
)
from seneschal.modules.skill_homeassistant.asking import asking
from seneschal.modules.skill_homeassistant.control import DEFAULT_CONTROL, Control, ControlPattern
from seneschal.modules.skill_homeassistant.delegate import Delegation
from seneschal.modules.skill_homeassistant.outcomes import (
    DELEGATED,
    as_dict,
    as_list,
    as_text,
    key_part,
    unavailable,
)
from seneschal.modules.skill_homeassistant.understood import is_administrators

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

#: The keys of an action's target that name more than one entity at once.
_GROUPED = ("device_id", "area_id", "floor_id", "label_id")


class HomeAssistantSkillSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    delegate: bool = True
    #: What direct tools may control. The panel edits it as rules, by this format.
    control: tuple[ControlPattern, ...] = Field(
        default=DEFAULT_CONTROL, json_schema_extra={"format": "control-patterns"}
    )


def _ways(
    known: Mapping[str, Sequence[str]], call: IntentMatch, context: RequestContext
) -> Iterator[str]:
    """How to ask for what a call does: what was said, and the sentences for just its arguments."""
    for way in known.get(call.tool_id, (AS_SAID,)):
        if way == AS_SAID:
            yield context.text
        elif {name for _, name, _, _ in Formatter().parse(way) if name} == call.arguments.keys():
            yield way.format(**call.arguments)


class HomeAssistantSkill(Module[HomeAssistantSkillSettings]):
    settings_model = HomeAssistantSkillSettings

    def __init__(self, host: ModuleHost, settings: HomeAssistantSkillSettings) -> None:
        super().__init__(host, settings)
        self._control = Control(settings.control)
        self._delegation = Delegation(host)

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
                *DELEGATED,
                OutcomeSpec(
                    key="core.ha.error.*",
                    facts={
                        "ha_speech": FactSpec(
                            type="text",
                            optional=True,
                            example=TextFact(value="Sorry, that did not work."),
                            description="Home Assistant's own reply",
                        )
                    },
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
                return await self._delegation.ask(str(arguments.get("text", context.text)), context)
            if tool_id == "core.ha.call_service":
                return await self._call_service(arguments)
            if tool_id == "core.ha.state":
                return await self._state(str(arguments.get("entity_id", "")))
        except HomeAssistantUnavailable:
            return unavailable()
        except TimeoutError:
            return Outcome(key="core.ha.error.timeout", severity="error")
        except HomeAssistantError as err:
            return Outcome(key=f"core.ha.error.{key_part(err.code)}", severity="error")
        return Outcome(key="core.ha.error.unknown_tool", severity="error")

    async def reword(self, calls: Sequence[IntentMatch], context: RequestContext) -> Sequence[str]:
        """Home Assistant's own words for these calls (`WORDS`). A sentence that an administrator
        wrote there, or as a trigger, goes to it as it was said."""
        known = WORDS.get(context.language.replace("_", "-").split("-")[0], {})
        ways = tuple(dict.fromkeys(way for call in calls for way in _ways(known, call, context)))
        if ways[:1] == (context.text,):
            return ways
        return (context.text,) if await self.written(context) else ways

    async def written(self, context: RequestContext) -> bool:
        """Whether an administrator wrote a sentence there for what was said, or a trigger, with
        or without the words that change nothing (`seneschal.api.OwnSentences`)."""
        how = asking(context.language)
        ways = {context.text, context.text if how is None else how.bare(context.text)}
        found = await self._delegation.recognise(sorted(ways), context)
        return any(is_administrators(one) for one in found or ())

    async def rehearse(
        self, text: str, context: RequestContext, stand_ins: Collection[str] = ()
    ) -> Sequence[str | Outcome]:
        """What would come of a request to the delegate tool (`seneschal.api.Rehearsing`)."""
        planned = await self._delegation.plan(text, context, stand_ins)
        return tuple(one if isinstance(one, Outcome) else one.text for one in planned)

    async def standing(self, text: str, context: RequestContext) -> Standing:
        """Whether a text is a request as it stands (`seneschal.api.Separating`)."""
        if not self.host.home_assistant.connected:
            return "no"
        return await self._delegation.standing(text, context)

    def may_control(self, entity_id: str) -> bool:
        """For other modules' tools (`seneschal.api.ControlList`)."""
        return self._control.allows(entity_id)

    async def _call_service(self, arguments: Mapping[str, object]) -> Outcome:
        domain = str(arguments.get("domain", ""))
        action = str(arguments.get("action", ""))
        data = as_dict(arguments.get("data"))
        # Home Assistant also takes a target from the action's data.
        moved = {k: data[k] for k in ("entity_id", *_GROUPED) if k in data}
        data = {k: v for k, v in data.items() if k not in moved}
        target = {**moved, **as_dict(arguments.get("target"))}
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
            found |= {str(as_dict(s).get("entity_id", "")) for s in as_list(states)}
        if groups or any(target.get(key) for key in _GROUPED):
            resolved = await self.host.home_assistant.command(
                "extract_from_target",
                target={**target, "entity_id": groups},
                expand_group=True,
            )
            found |= {str(e) for e in as_list(as_dict(resolved).get("referenced_entities"))}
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
        for state in as_list(states):
            s = as_dict(state)
            if s.get("entity_id") == entity_id:
                name = as_text(as_dict(s.get("attributes")).get("friendly_name")) or entity_id
                return Outcome(
                    key="core.ha.state",
                    facts={
                        "entity": TextFact(value=name),
                        "state": TextFact(value=as_text(s.get("state"))),
                    },
                )
        return Outcome(key="core.ha.error.no_such_entity", severity="error")


def _names(value: object) -> tuple[str, ...]:
    """Entity IDs given as one, several or a comma-separated text, as Home Assistant takes them."""
    items = value.split(",") if isinstance(value, str) else [str(v) for v in as_list(value)]
    return tuple(name for item in items if (name := item.strip().lower()))
