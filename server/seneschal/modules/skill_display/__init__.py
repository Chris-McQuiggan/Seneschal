"""`skill.display`: the voice commands display clients declare, as tools (design 12, ADR-009).

Seneschal knows nothing of any client: each declares its commands, their sentences and the
outcomes a result may carry over the Surface API, and this module offers them. A command `id` on
client `instance` is the tool `display.<instance>.<id>`, with the client's sentences and, after
each, "on the <display>" to name a client elsewhere. A client's lists (`{recipe}`) are matched at
run time, so a list update needs no recompiling; each value can also be said by its position on
screen ("the second one").

Targeting: the client named in the request; else the one paired with the requesting satellite;
else the one in the request's room; with no room known, the only one that has the command.
Several give `display.ambiguous`. The client checks each command against its own rules.

Words: a client's outcome keys are response-pack keys. A client may name one the characters
already word (`timer.started`), or its own (`recipe.opened`), which the pack editor then offers
so that an administrator can word it; until then the character says the client's neutral line.
Seneschal keeps no list of them.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence

from pydantic import BaseModel, ConfigDict, Field

from seneschal.api import (
    MODULE_API_VERSION,
    Ask,
    Command,
    CommandResult,
    CountFact,
    DisplayClient,
    DisplayUnavailable,
    DurationFact,
    Fact,
    FactSpec,
    Health,
    ListFact,
    Manifest,
    Module,
    ModuleHost,
    NumberFact,
    Outcome,
    OutcomeSpec,
    RequestContext,
    RoomFact,
    SlotList,
    TextFact,
    ToolSpec,
    Value,
)

PREFIX = "display."
ACCEPT_OFFER = "display.accept_offer"
#: The list of display clients by spoken name, and the argument it fills.
CLIENTS_LIST = "display_client"
DISPLAY_ARG = "display"
#: The fact holding a client's neutral line for its outcome, which the plain responder says when
#: the character's pack has no line for it.
SPEECH_FACT = "display_speech"
#: Positions on screen people may say, by locale: "the second one".
ORDINALS: dict[str, tuple[str, ...]] = {
    "en": (
        "first",
        "second",
        "third",
        "fourth",
        "fifth",
        "sixth",
        "seventh",
        "eighth",
        "ninth",
        "tenth",
        "eleventh",
        "twelfth",
    ),
}
_LIST_REF = re.compile(r"\{\s*([a-z][a-z0-9_]*)\s*(?::\s*([a-z][a-z0-9_]*))?\s*\}")


class DisplaySettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Per client instance, commands Seneschal does not offer to voice.
    disabled_commands: dict[str, tuple[str, ...]] = Field(
        default_factory=dict[str, tuple[str, ...]]
    )


def list_name(instance: str, name: str) -> str:
    """A client's list under its own name, so that two clients' `{recipe}` stay apart."""
    return f"display_{instance}_{name}"


def rewrite(instance: str, template: str) -> tuple[str, set[str]]:
    """A client's sentence with its list references made its own; returns the lists used."""
    used: set[str] = set()

    def own(match: re.Match[str]) -> str:
        name, slot = match.group(1), match.group(2) or match.group(1)
        used.add(name)
        return f"{{{list_name(instance, name)}:{slot}}}"

    return _LIST_REF.sub(own, template), used


def render(line: str, facts: Mapping[str, Value]) -> str:
    """A client's neutral line with its facts in place; a fact it lacks stays as written."""
    return re.sub(
        r"\{([a-z][a-z0-9_]*)\}",
        lambda m: str(facts.get(m.group(1), m.group(0))),
        line,
    )


def in_locale(texts: Mapping[str, str], language: str) -> str | None:
    """The text for a request's language: the exact tag, its language, then English."""
    tag = language.replace("_", "-")
    for key in (tag, tag.split("-")[0], "en"):
        if key in texts:
            return texts[key]
    return next(iter(texts.values()), None)


class DisplaySkill(Module[DisplaySettings]):
    settings_model = DisplaySettings

    def __init__(self, host: ModuleHost, settings: DisplaySettings) -> None:
        super().__init__(host, settings)
        self._cache_key: tuple[tuple[str, int], ...] | None = None
        self._tools: dict[str, tuple[str, str, ToolSpec]] = {}
        self._sentences: dict[str, dict[str, str]] = {}
        self._lists_used: dict[str, set[str]] = {}

    @classmethod
    def manifest(cls) -> Manifest:
        display = FactSpec(type="text", optional=True, description="The display's name")
        reason = FactSpec(type="text", optional=True, description="The display's reason")
        return Manifest(
            id="skill.display",
            version="0.1.0",
            api=MODULE_API_VERSION,
            kinds=("skill",),
            runtime_tools=True,
            tools=(
                ToolSpec(
                    id=ACCEPT_OFFER,
                    arguments={"kind": "string?", DISPLAY_ARG: "string?"},
                    outcomes=(
                        "display.done",
                        "display.shown",
                        "display.refused",
                        "display.no_offer",
                        "display.ambiguous",
                        "display.unavailable",
                    ),
                    description="Accept what a display is offering, such as a recipe's timer",
                ),
            ),
            outcomes=(
                OutcomeSpec(
                    key="display.done",
                    facts={"display": display},
                    description="A display did what was asked",
                ),
                OutcomeSpec(
                    key="display.shown",
                    description="A display showed something; nothing needs saying",
                ),
                OutcomeSpec(
                    key="display.refused",
                    facts={"display": display, "reason": reason},
                    description="A display would not do it, and why",
                ),
                OutcomeSpec(
                    key="display.not_here",
                    facts={"display": display, "reason": reason},
                    description="The command does not apply to what the display shows now",
                ),
                OutcomeSpec(
                    key="display.no_client",
                    facts={"display": display},
                    description="No display here, or none by that name, can do it",
                ),
                OutcomeSpec(
                    key="display.ambiguous",
                    facts={
                        "displays": FactSpec(
                            type="list",
                            example=ListFact(items=("Kitchen display", "Hall display")),
                            description="The displays that could",
                        )
                    },
                    description="Several displays could; the person should name one",
                ),
                OutcomeSpec(
                    key="display.no_offer",
                    description="The display is offering nothing of the kind",
                ),
                OutcomeSpec(
                    key="display.unavailable",
                    facts={"display": display},
                    description="The display is not connected or did not answer",
                ),
            ),
            resources="negligible",
        )

    def health(self) -> Health:
        clients = self.host.displays.clients()
        if not clients:
            # Display clients are optional: none is not a fault (design 12, independence).
            return Health(state="ok", reason="no display client connected")
        gone = [c.name for c in clients if not c.connected]
        if gone:
            return Health.degraded(f"reconnecting: {', '.join(sorted(gone))}")
        return Health.ok()

    # Runtime tools (seneschal.api.RuntimeTools).

    def _refresh(self) -> None:
        clients = self.host.displays.clients()
        key = tuple(sorted((c.instance, c.revision) for c in clients))
        if key == self._cache_key:
            return
        tools: dict[str, tuple[str, str, ToolSpec]] = {}
        sentences: dict[str, dict[str, str]] = {}
        used: dict[str, set[str]] = {}
        for client in clients:
            off = set(self.settings.disabled_commands.get(client.instance, ()))
            by_locale: dict[str, dict[str, object]] = {}
            for command in client.commands.values():
                if command.id in off:
                    continue
                spec = self._spec(client, command)
                tools[spec.id] = (client.instance, command.id, spec)
                for locale, templates in command.sentences.items():
                    written: list[str] = []
                    for template in templates:
                        text, names = rewrite(client.instance, template)
                        used.setdefault(client.instance, set()).update(names)
                        written += [text, f"{text} on [the] {{{CLIENTS_LIST}:{DISPLAY_ARG}}}"]
                    by_locale.setdefault(locale, {})[spec.id] = {"data": [{"sentences": written}]}
            if by_locale:
                sentences[client.instance] = {
                    locale: json.dumps({"intents": intents})
                    for locale, intents in sorted(by_locale.items())
                }
        self._cache_key = key
        self._tools, self._sentences, self._lists_used = tools, sentences, used

    @staticmethod
    def _spec(client: DisplayClient, command: Command) -> ToolSpec:
        keys = [o.key for o in command.outcomes]
        return ToolSpec(
            id=f"{PREFIX}{client.instance}.{command.id}",
            arguments={**command.arguments, DISPLAY_ARG: "string?"},
            outcomes=(
                *keys,
                "display.done",
                "display.shown",
                "display.refused",
                "display.not_here",
                "display.no_client",
                "display.ambiguous",
                "display.unavailable",
            ),
            description=command.description or f"{client.name}: {command.id}",
        )

    def runtime_tools(self) -> list[ToolSpec]:
        self._refresh()
        return [spec for _i, _c, spec in self._tools.values()]

    def runtime_sentences(self) -> dict[str, dict[str, str]]:
        self._refresh()
        return self._sentences

    def runtime_outcomes(self) -> list[OutcomeSpec]:
        """Each outcome key the clients declare, once, with the facts it carries."""
        found: dict[str, OutcomeSpec] = {}
        for client in self.host.displays.clients():
            for command in client.commands.values():
                for declared in command.outcomes:
                    if declared.key in found:
                        continue
                    facts = {
                        "display": FactSpec(type="text", description="The display's name"),
                        "room": FactSpec(
                            type="room", optional=True, description="The display's room"
                        ),
                        SPEECH_FACT: FactSpec(
                            type="text",
                            optional=True,
                            example=TextFact(value=in_locale(declared.lines, "en") or "Done."),
                            description="The display's own words for it",
                        ),
                        **{
                            name: FactSpec(type=kind, optional=True, description=f"From {name}")
                            for name, kind in declared.facts.items()
                        },
                    }
                    found[declared.key] = OutcomeSpec(
                        key=declared.key,
                        facts=facts,
                        description=f"{client.name}: {command.description or command.id}",
                    )
        return [found[k] for k in sorted(found)]

    def runtime_lists(self) -> dict[str, SlotList]:
        self._refresh()
        lists: dict[str, SlotList] = {CLIENTS_LIST: self._client_names()}
        for client in self.host.displays.clients():
            names = self._lists_used.get(client.instance, set()) | set(client.lists)
            for name in sorted(names):
                given = client.lists.get(name)
                if given is None:
                    lists[list_name(client.instance, name)] = SlotList()
                    continue
                values: list[tuple[str, str]] = []
                for position, item in enumerate(given.values):
                    spoken = {n.strip() for n in item.names if n.strip()}
                    spoken |= {n.casefold() for n in spoken}
                    values += [(n, item.value) for n in sorted(spoken)]
                    values += [(n, item.value) for n in _positions(position)]
                lists[list_name(client.instance, name)] = SlotList(
                    values=tuple(values), wildcard=given.wildcard
                )
        return lists

    def _client_names(self) -> SlotList:
        areas = {a.id: a.name for a in self.host.places.areas()}
        values: set[tuple[str, str]] = set()
        for client in self.host.displays.clients():
            names = {client.name, client.name.casefold()}
            area = areas.get(self._area(client) or "")
            if area:
                for word in ("screen", "display"):
                    names |= {f"{area} {word}", f"{area.casefold()} {word}"}
            values |= {(n, client.instance) for n in names}
        return SlotList(values=tuple(sorted(values)))

    def _area(self, client: DisplayClient) -> str | None:
        if client.area_id:
            return client.area_id
        if client.satellite_device_id:
            for place in self.host.places.satellites():
                if place.device_id == client.satellite_device_id:
                    return place.area_id
        return None

    # Running a tool.

    async def run(
        self, tool_id: str, arguments: Mapping[str, Value], context: RequestContext
    ) -> Outcome:
        args = dict(arguments)
        named = args.pop(DISPLAY_ARG, None)
        named = named if isinstance(named, str) else None
        if tool_id == ACCEPT_OFFER:
            kind = args.get("kind")
            return await self._accept(kind if isinstance(kind, str) else None, named, context)
        self._refresh()
        found = self._tools.get(tool_id)
        if found is None:
            return Outcome(key="display.unavailable", severity="warning")
        _instance, command_id = found[0], found[1]

        def has(client: DisplayClient) -> bool:
            off = self.settings.disabled_commands.get(client.instance, ())
            return command_id in client.commands and command_id not in off

        target = self._target(has, named, context)
        if isinstance(target, Outcome):
            return target
        facts: dict[str, Fact] = {"display": TextFact(value=target.name)}
        if not target.connected:
            return Outcome(key="display.unavailable", severity="warning", facts=facts)
        reasons = target.unavailable.get(command_id)
        if reasons is not None:
            reason = in_locale(reasons, context.language)
            if reason:
                facts["reason"] = TextFact(value=reason)
            return Outcome(key="display.not_here", severity="warning", facts=facts)
        command = target.commands[command_id]
        for name in command.arguments:
            if name not in args and name in target.context:
                args[name] = target.context[name]
        try:
            result = await target.invoke(command_id, args)
        except DisplayUnavailable as err:
            self.host.logger.warning("%s", err)
            return Outcome(key="display.unavailable", severity="warning", facts=facts)
        return self._result(target, command, result, context)

    async def _accept(
        self, kind: str | None, named: str | None, context: RequestContext
    ) -> Outcome:
        def has(client: DisplayClient) -> bool:
            return any(kind is None or o.kind == kind for o in client.offers)

        target = self._target(has, named, context)
        if isinstance(target, Outcome):
            return (
                Outcome(key="display.no_offer", severity="warning")
                if target.key == "display.no_client"
                else target
            )
        facts: dict[str, Fact] = {"display": TextFact(value=target.name)}
        offer = next(o for o in reversed(target.offers) if kind is None or o.kind == kind)
        try:
            result = await target.accept_offer(offer.id)
        except DisplayUnavailable as err:
            self.host.logger.warning("%s", err)
            return Outcome(key="display.unavailable", severity="warning", facts=facts)
        return self._result(target, None, result, context)

    def _target(
        self, has: Callable[[DisplayClient], bool], named: str | None, context: RequestContext
    ) -> DisplayClient | Outcome:
        """The client a request is for, or the outcome saying why there is none."""
        clients = self.host.displays.clients()
        if named is not None:
            client = next((c for c in clients if c.instance == named), None)
            if client is None or not has(client):
                facts: dict[str, Fact] = {}
                if client is not None:
                    facts["display"] = TextFact(value=client.name)
                return Outcome(key="display.no_client", severity="warning", facts=facts)
            return client
        able = [c for c in clients if has(c)]
        if context.device_id is not None:
            own = [c for c in able if c.satellite_device_id == context.device_id]
            if own:
                return self._one(own)
        if context.area_id is not None:
            return self._one([c for c in able if self._area(c) == context.area_id])
        return self._one(able)

    def _one(self, candidates: Sequence[DisplayClient]) -> DisplayClient | Outcome:
        if not candidates:
            return Outcome(key="display.no_client", severity="warning")
        if len(candidates) > 1:
            names = tuple(sorted(c.name for c in candidates))
            return Outcome(
                key="display.ambiguous",
                severity="warning",
                facts={"displays": ListFact(items=names)},
                ask=self._which(candidates),
            )
        return candidates[0]

    def _which(self, candidates: Sequence[DisplayClient]) -> Ask | None:
        """The question "which display?": each candidate by its name, its room's name, and
        its room's name with "screen" or "display". A room with two candidates names neither."""
        areas = {a.id: a.name for a in self.host.places.areas()}
        rooms = [areas.get(self._area(c) or "") for c in candidates]
        choices: dict[str, str] = {}
        for client, room in zip(candidates, rooms, strict=True):
            choices[client.name] = client.instance
            if room and rooms.count(room) == 1:
                for spoken in (room, f"{room} screen", f"{room} display"):
                    choices.setdefault(spoken, client.instance)
        if len(set(choices.values())) < 2:
            return None
        return Ask(argument=DISPLAY_ARG, choices=choices)

    def _result(
        self,
        client: DisplayClient,
        command: Command | None,
        result: CommandResult,
        context: RequestContext,
    ) -> Outcome:
        facts: dict[str, Fact] = {"display": TextFact(value=client.name)}
        area = self._area(client)
        room = next((a for a in self.host.places.areas() if a.id == area), None)
        if room is not None:
            facts["room"] = RoomFact(area_id=room.id, name=room.name)
        if result.status == "shown":
            return Outcome(key="display.shown", facts=facts, speakable=False)
        if result.status == "refused":
            reason = in_locale(result.reason, context.language)
            if reason:
                facts["reason"] = TextFact(value=reason)
            return Outcome(key="display.refused", severity="warning", facts=facts)
        # An offer belongs to no command: its result may name any of the client's outcomes.
        commands = [command] if command is not None else list(client.commands.values())
        outcomes = [o for c in commands for o in c.outcomes]
        declared = next((o for o in outcomes if o.key == result.outcome), None)
        if declared is None:
            return Outcome(key="display.done", facts=facts)
        for name, kind in declared.facts.items():
            fact = _fact(kind, result.facts.get(name))
            if fact is not None:
                facts[name] = fact
        line = in_locale(declared.lines, context.language)
        if line:
            named = {"display": client.name, **({"room": room.name} if room else {})}
            facts[SPEECH_FACT] = TextFact(value=render(line, {**named, **result.facts}))
        return Outcome(key=declared.key, facts=facts)


def _fact(kind: str, value: Value | None) -> Fact | None:
    """A client's fact value as the type its outcome declared; None when it does not fit."""
    if value is None or isinstance(value, bool):
        return None
    if kind == "count":
        return CountFact(value=value) if isinstance(value, int) else None
    if kind == "number":
        return NumberFact(value=str(value)) if isinstance(value, int | float) else None
    if kind == "duration":
        if not isinstance(value, int | float) or not 0 < value <= 31 * 86400:
            return None
        return DurationFact(ms=round(value * 1000))
    return TextFact(value=str(value))


def _positions(position: int) -> list[str]:
    """How people say an item's position on screen, in every locale known."""
    said: list[str] = []
    for words in ORDINALS.values():
        if position < len(words):
            word = words[position]
            said += [f"the {word} one", f"{word} one", f"the {word}", word]
    return said


__all__ = ["DisplaySettings", "DisplaySkill"]
