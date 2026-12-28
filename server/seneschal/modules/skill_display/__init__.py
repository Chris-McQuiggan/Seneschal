"""`core.skill.display`: the voice commands display clients declare, as tools (design 12, ADR-009).

Seneschal knows nothing of any client: each declares its commands, their sentences and the
outcomes a result may carry over the Surface API, and this module offers them. A command `id` on
client `instance` is the tool `core.display.<instance>.<id>`, with the client's sentences and, after
each, "on the <display>" to name a client elsewhere. A client's lists (`{recipe}`) are matched at
run time, so a list update needs no recompiling; each value can also be said by its position on
screen ("the second one"). A match gives the words said, and the client's list what they mean.

Targeting: the client named in the request; else the one paired with the requesting satellite;
else the one in the request's room; with no room known, the only one that can do it: that has the
command and, in its lists, what the request names. Several give `core.display.ambiguous`, which asks
which. A tool runs only for its own client, so two displays may share their sentences. In a room
with no display that can do it, the request is passed on, since "turn it up" may be for a speaker
there; `core.display.no_client` is said only when nothing else understands it. The client checks
each command against its own rules, may pass a request on itself, and may ask which of several
things was meant.

A client is told who asked only for a command that declares it needs that (`Command.person`), and
only where the administrator allows it for that client (`tell_who`).

Words: a client's outcome keys are response-pack keys. A client may name one the characters
already word (`core.timer.started`, or one of `COMMON`, which are what any display may do), or its
own, which begins with its namespace (`skyhold.failed`). No character needs a line for one of
those: it says its general line (`core.display.said`, `core.display.refused` or
`core.display.not_here`) with the client's words in it. The pack editor offers the client's own
keys, for an administrator who wants more; a key that is neither is not offered, so one product
never words another's.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence

from pydantic import BaseModel, ConfigDict, Field

from seneschal.api import (
    MODULE_API_VERSION,
    Ask,
    ClientList,
    Command,
    CommandResult,
    CountFact,
    DisplayClient,
    DisplayUnavailable,
    DurationFact,
    Fact,
    FactSpec,
    FactValue,
    Health,
    ListFact,
    ListValue,
    Manifest,
    Module,
    ModuleHost,
    Named,
    NumberFact,
    Outcome,
    OutcomeSpec,
    RequestContext,
    RoomFact,
    Said,
    SlotList,
    TextFact,
    ToolSpec,
    Value,
)

PREFIX = "core.display."
ACCEPT_OFFER = "core.display.accept_offer"
#: The list of display clients by spoken name, and the argument it fills.
CLIENTS_LIST = "display_client"
DISPLAY_ARG = "display"
#: The fact holding a client's neutral line for its outcome, which the plain responder says when
#: the character's pack has no line for it.
SPEECH_FACT = "display_speech"
#: What a client gave as a choice when it asked, rather than words to look up in its lists: this,
#: the client's instance and this again come before it. Nobody can say it.
_CHOSEN = "\x1f"
#: The most choices the character says aloud; more of them are on the screen.
SPOKEN_CHOICES = 3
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


def _text(example: str, description: str) -> FactSpec:
    return FactSpec(type="text", example=TextFact(value=example), description=description)


def _count(example: int, description: str, *, optional: bool = False) -> FactSpec:
    return FactSpec(
        type="count",
        example=CountFact(value=example),
        description=description,
        optional=optional,
    )


_RECIPE = _text("Lasagne", "The recipe's name")
_APP = _text("Calendar", "The app's name")
_QUERY = _text("bike repairs", "What was searched for")

#: What any display may do or refuse, whose words the shipped characters have. Clients declare
#: these keys, with these facts, like any other.
COMMON = (
    OutcomeSpec(key="core.app.opened", facts={"app": _APP}, description="A display opened an app"),
    OutcomeSpec(key="core.app.closed", facts={"app": _APP}, description="A display closed an app"),
    OutcomeSpec(
        key="core.app.unknown",
        facts={"app": _text("Crossword", "What was asked for")},
        description="A display has no such app",
    ),
    OutcomeSpec(
        key="core.list.opened",
        facts={"list": _text("Shopping", "The list's name")},
        description="A display opened a list",
    ),
    OutcomeSpec(
        key="core.media.stopped", description="A display stopped the music or video it was playing"
    ),
    OutcomeSpec(
        key="core.recipe.opened", facts={"recipe": _RECIPE}, description="A display opened a recipe"
    ),
    OutcomeSpec(
        key="core.recipe.step",
        facts={
            "recipe": _RECIPE,
            "step": _count(3, "The step's number"),
            "steps": _count(8, "How many steps there are"),
            "text": _text("Simmer for 20 minutes, stirring now and then.", "What to do"),
        },
        description="Reads a step of the recipe on a display",
    ),
    OutcomeSpec(
        key="core.recipe.first_step",
        facts={"recipe": _RECIPE},
        description="Asked for the step before the first",
    ),
    OutcomeSpec(
        key="core.recipe.last_step",
        facts={"recipe": _RECIPE},
        description="Asked for the step after the last",
    ),
    OutcomeSpec(
        key="core.recipe.none_open",
        description="Asked about a recipe with none open on the display",
    ),
    OutcomeSpec(
        key="core.search.shown",
        facts={
            "app": _text("YouTube", "Where it searched"),
            "query": _QUERY,
            "count": _count(12, "How many were found, when known", optional=True),
        },
        description="A display shows what a search found",
    ),
    OutcomeSpec(
        key="core.search.nothing",
        facts={"app": _text("YouTube", "Where it searched"), "query": _QUERY},
        description="A display's search found nothing",
    ),
    OutcomeSpec(
        key="core.sound.silenced",
        description="A display silenced an alert, such as the doorbell; it stays on the screen",
    ),
    OutcomeSpec(
        key="core.video.playing",
        facts={"title": _text("How to fix a puncture", "The video's title")},
        description="A display started a video",
    ),
)


class DisplaySettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Per client instance, commands Seneschal does not offer to voice.
    disabled_commands: dict[str, tuple[str, ...]] = Field(
        default_factory=dict[str, tuple[str, ...]]
    )
    #: The client instances told who asked, for the commands that declare they need it.
    tell_who: tuple[str, ...] = ()


def tool_name(instance: str, command_id: str) -> str:
    return f"{PREFIX}{instance}.{command_id}"


def list_name(instance: str, name: str) -> str:
    """A client's list under its own name, so that two clients' `{recipe}` stay apart."""
    return f"display_{instance}_{name}"


def rewrite(instance: str, template: str) -> tuple[str, list[tuple[str, str]]]:
    """A client's sentence with its list references made its own; returns the lists used, each
    with the argument it gives."""
    used: list[tuple[str, str]] = []

    def own(match: re.Match[str]) -> str:
        name, slot = match.group(1), match.group(2) or match.group(1)
        used.append((name, slot))
        return f"{{{list_name(instance, name)}:{slot}}}"

    return _LIST_REF.sub(own, template), used


def spoken(items: Sequence[ListValue]) -> dict[str, str]:
    """The ways to say each of the things on a screen, in lower case, to its value: by its names,
    then by its position. A way to say two of them is the first one's."""
    ways: dict[str, str] = {}
    for item in items:
        for name in item.names:
            ways.setdefault(_words(name), item.value)
    for position, item in enumerate(items):
        for name in _positions(position):
            ways.setdefault(name, item.value)
    return ways


def _words(text: str) -> str:
    return " ".join(text.casefold().split())


def _typed(kind: str, text: str) -> Value | None:
    """A list's value as the type its argument declared; None when it does not fit."""
    try:
        match kind.removesuffix("?"):
            case "integer":
                return int(text)
            case "number":
                return float(text)
            case "boolean":
                return {"true": True, "false": False}.get(text)
            case _:
                return text
    except ValueError:
        return None


def render(line: str, facts: Mapping[str, FactValue]) -> str:
    """A client's neutral line with its facts in place; a fact it lacks stays as written."""

    def said(match: re.Match[str]) -> str:
        value = facts.get(match.group(1), match.group(0))
        return ", ".join(value) if isinstance(value, tuple) else str(value)

    return re.sub(r"\{([a-z][a-z0-9_]*)\}", said, line)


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
        #: By tool, the client's lists each of its arguments may come from.
        self._slots: dict[str, dict[str, tuple[str, ...]]] = {}

    @classmethod
    def manifest(cls) -> Manifest:
        display = FactSpec(type="text", optional=True, description="The display's name")
        reason = FactSpec(type="text", optional=True, description="The display's reason")
        return Manifest(
            id="core.skill.display",
            version="0.1.0",
            api=MODULE_API_VERSION,
            kinds=("skill",),
            runtime_tools=True,
            tools=(
                ToolSpec(
                    id=ACCEPT_OFFER,
                    arguments={"kind": "string?", DISPLAY_ARG: "string?"},
                    outcomes=(
                        "core.display.done",
                        "core.display.shown",
                        "core.display.refused",
                        "core.display.no_offer",
                        "core.display.ambiguous",
                        "core.display.unavailable",
                    ),
                    description="Accept what a display is offering, such as a recipe's timer",
                ),
            ),
            outcomes=(
                OutcomeSpec(
                    key="core.display.done",
                    facts={"display": display},
                    description="A display did what was asked",
                ),
                OutcomeSpec(
                    key="core.display.said",
                    facts={
                        "display": display,
                        SPEECH_FACT: FactSpec(
                            type="text",
                            example=TextFact(value="The night colours are on."),
                            description="What the display says of it, in plain words",
                        ),
                    },
                    description="A display did something that only it can do, and says what",
                ),
                OutcomeSpec(
                    key="core.display.shown",
                    description="A display showed something; nothing needs saying",
                ),
                OutcomeSpec(
                    key="core.display.refused",
                    facts={"display": display, "reason": reason},
                    description="A display would not do it, and why",
                ),
                OutcomeSpec(
                    key="core.display.not_here",
                    facts={"display": display, "reason": reason},
                    description="The command does not apply to what the display shows now",
                ),
                OutcomeSpec(
                    key="core.display.no_client",
                    facts={"display": display},
                    description="No display here, or none by that name, can do it",
                ),
                OutcomeSpec(
                    key="core.display.ambiguous",
                    facts={
                        "displays": FactSpec(
                            type="list",
                            example=ListFact(items=("Kitchen display", "Hall display")),
                            description="The displays that could",
                        )
                    },
                    description="Several displays could; asks which",
                ),
                OutcomeSpec(
                    key="core.display.which",
                    facts={
                        "display": display,
                        "choices": FactSpec(
                            type="list",
                            optional=True,
                            example=ListFact(items=("Beef lasagne", "Vegetable lasagne")),
                            description=f"What fits, when it is {SPOKEN_CHOICES} things or fewer",
                        ),
                        "count": _count(5, "How many things fit"),
                    },
                    description="Several things on a display fit; asks which. More than "
                    f"{SPOKEN_CHOICES} are on the screen rather than said",
                ),
                OutcomeSpec(
                    key="core.display.no_offer",
                    description="The display is offering nothing of the kind",
                ),
                OutcomeSpec(
                    key="core.display.unavailable",
                    facts={"display": display},
                    description="The display is not connected or did not answer",
                ),
                *COMMON,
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
        slots: dict[str, dict[str, tuple[str, ...]]] = {}
        for client in clients:
            off = set(self.settings.disabled_commands.get(client.instance, ()))
            by_locale: dict[str, dict[str, object]] = {}
            for command in client.commands.values():
                if command.id in off:
                    continue
                tool = tool_name(client.instance, command.id)
                used: dict[str, list[str]] = {}
                for locale, templates in command.sentences.items():
                    written: list[str] = []
                    for template in templates:
                        text, names = rewrite(client.instance, template)
                        for name, argument in names:
                            used.setdefault(argument, []).append(name)
                        written += [text, f"{text} on [the] {{{CLIENTS_LIST}:{DISPLAY_ARG}}}"]
                    by_locale.setdefault(locale, {})[tool] = {"data": [{"sentences": written}]}
                slots[tool] = {a: tuple(dict.fromkeys(names)) for a, names in used.items()}
                spec = self._spec(client, command, slots[tool])
                tools[tool] = (client.instance, command.id, spec)
            if by_locale:
                sentences[client.instance] = {
                    locale: json.dumps({"intents": intents})
                    for locale, intents in sorted(by_locale.items())
                }
        self._cache_key = key
        self._tools, self._sentences, self._slots = tools, sentences, slots

    @staticmethod
    def _spec(client: DisplayClient, command: Command, named: Iterable[str]) -> ToolSpec:
        """The command as a tool, whose arguments `named` from the client's lists are words."""
        keys = [o.key for o in command.outcomes]
        words = {
            name: "string?" if kind.endswith("?") else "string"
            for name, kind in command.arguments.items()
            if name in named
        }
        return ToolSpec(
            id=tool_name(client.instance, command.id),
            arguments={**command.arguments, **words, DISPLAY_ARG: "string?"},
            outcomes=(
                *keys,
                "core.display.done",
                "core.display.said",
                "core.display.shown",
                "core.display.refused",
                "core.display.not_here",
                "core.display.no_client",
                "core.display.ambiguous",
                "core.display.which",
                "core.display.unavailable",
            ),
            description=command.description or f"{client.name}: {command.id}",
            shared=True,
        )

    def runtime_tools(self) -> list[ToolSpec]:
        self._refresh()
        return [spec for _i, _c, spec in self._tools.values()]

    def runtime_sentences(self) -> dict[str, dict[str, str]]:
        self._refresh()
        return self._sentences

    def runtime_outcomes(self) -> list[OutcomeSpec]:
        """Each outcome key that is a client's own, once, with the facts it carries."""
        found: dict[str, OutcomeSpec] = {}
        for client in self.host.displays.clients():
            if client.namespace is None:
                continue
            for command in client.commands.values():
                for declared in command.outcomes:
                    own = declared.key.startswith(f"{client.namespace}.")
                    if not own or declared.key in found:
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
            names = set(client.lists)
            for command_id in client.commands:
                for used in self._slots.get(tool_name(client.instance, command_id), {}).values():
                    names.update(used)
            for name in sorted(names):
                given = client.lists.get(name, ClientList())
                lists[list_name(client.instance, name)] = SlotList(
                    values=tuple((way, way) for way in spoken(given.values)),
                    wildcard=given.wildcard,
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

    def not_for(
        self, tool_id: str, arguments: Mapping[str, Value], context: RequestContext
    ) -> Outcome | None:
        """Another display's tool, when the request is for one of the others or for none."""
        self._refresh()
        found = self._tools.get(tool_id)
        if found is None:  # an offer is accepted on whichever display has it
            return None
        instance, command_id, _spec = found
        target = self._command_target(command_id, arguments, context)
        if isinstance(target, Outcome):
            return None if target.key == "core.display.ambiguous" else target
        if target.instance == instance:
            return None
        return Outcome(key="core.display.no_client", severity="warning", yields=True)

    async def run(
        self, tool_id: str, arguments: Mapping[str, Value], context: RequestContext
    ) -> Outcome:
        if tool_id == ACCEPT_OFFER:
            return await self._accept(arguments, context)
        self._refresh()
        found = self._tools.get(tool_id)
        if found is None:
            return Outcome(key="core.display.unavailable", severity="warning")
        command_id = found[1]
        target = self._command_target(command_id, arguments, context)
        if isinstance(target, Outcome):
            return target
        return await self._invoke(target, target.commands[command_id], arguments, context)

    async def _invoke(
        self,
        client: DisplayClient,
        command: Command,
        arguments: Mapping[str, Value],
        context: RequestContext,
    ) -> Outcome:
        """What came of a command on a client. One that `passes` yields while the client is gone or
        cannot do it now; once asked, the client alone says whether the request goes on."""
        gone = Outcome(
            key="core.display.unavailable",
            severity="warning",
            facts={"display": TextFact(value=client.name)},
            yields=command.passes,
        )
        if not client.connected:
            return gone
        reasons = client.unavailable.get(command.id)
        if reasons is not None:
            reason = in_locale(reasons, context.language)
            why = client.unavailable_outcomes.get(command.id)
            outcome = self._declined(client, command, why, reason, "core.display.not_here", context)
            return outcome.model_copy(update={"yields": command.passes})
        args = self._values(client, command.id, arguments) or {}
        for name in command.arguments:
            if name not in args and name in client.context:
                args[name] = client.context[name]
        try:
            who = self._who(client, command, context)
            result = await client.invoke(command.id, args, who)
        except DisplayUnavailable as err:
            self.host.logger.warning("%s", err)
            return gone
        return self._result(client, command, result, context)

    def _values(
        self, client: DisplayClient, command_id: str, arguments: Mapping[str, Value]
    ) -> dict[str, Value] | None:
        """A command's arguments as the client knows them, the words of a request looked up in
        its lists; None when they have nothing by one of those names."""
        declared = client.commands[command_id].arguments
        slots = self._slots.get(tool_name(client.instance, command_id), {})
        values: dict[str, Value] = {}
        for name, given in arguments.items():
            if name == DISPLAY_ARG:
                continue
            value: Value | None = given
            if isinstance(given, str) and given.startswith(_CHOSEN):
                instance, _, chosen = given.removeprefix(_CHOSEN).partition(_CHOSEN)
                value = chosen if instance == client.instance else None
            elif isinstance(given, str):
                # An administrator's own sentence may use the list of the argument's name.
                lists = [client.lists[n] for n in slots.get(name, (name,)) if n in client.lists]
                known = (spoken(held.values).get(_words(given)) for held in lists)
                value = next((v for v in known if v is not None), None)
                if value is None and (name not in slots or any(held.wildcard for held in lists)):
                    value = given
            if isinstance(value, str) and name in declared:
                value = _typed(declared[name], value)
            if value is None or name not in declared:
                return None
            values[name] = value
        return values

    def _who(
        self, client: DisplayClient, command: Command, context: RequestContext
    ) -> Named | None:
        """Who asked, for a command that needs to know on a client that may be told."""
        person = context.person
        if person is None or not command.person or client.instance not in self.settings.tell_who:
            return None
        return Named(id=person.id, name=person.name)

    async def _accept(self, arguments: Mapping[str, Value], context: RequestContext) -> Outcome:
        kind = arguments.get("kind")

        def has(client: DisplayClient) -> bool:
            return any(kind is None or o.kind == kind for o in client.offers)

        target = self._target(has, arguments.get(DISPLAY_ARG), context)
        if isinstance(target, Outcome):
            return (
                Outcome(key="core.display.no_offer", severity="warning", yields=True)
                if target.key == "core.display.no_client"
                else target
            )
        facts: dict[str, Fact] = {"display": TextFact(value=target.name)}
        offer = next(o for o in reversed(target.offers) if kind is None or o.kind == kind)
        try:
            result = await target.accept_offer(offer.id)
        except DisplayUnavailable as err:
            self.host.logger.warning("%s", err)
            return Outcome(key="core.display.unavailable", severity="warning", facts=facts)
        return self._result(target, None, result, context)

    def _command_target(
        self, command_id: str, arguments: Mapping[str, Value], context: RequestContext
    ) -> DisplayClient | Outcome:
        """The client a command is for: one that has it, and what the request names."""

        def can(client: DisplayClient) -> bool:
            off = self.settings.disabled_commands.get(client.instance, ())
            return (
                command_id in client.commands
                and command_id not in off
                and self._values(client, command_id, arguments) is not None
            )

        return self._target(can, arguments.get(DISPLAY_ARG), context)

    def _target(
        self, has: Callable[[DisplayClient], bool], named: Value | None, context: RequestContext
    ) -> DisplayClient | Outcome:
        """The client a request is for, or the outcome saying why there is none, which passes
        the request on; or the question which of several."""
        clients = self.host.displays.clients()
        if named is not None:
            client = next((c for c in clients if c.instance == named), None)
            if client is None or not has(client):
                facts: dict[str, Fact] = {}
                if client is not None:
                    facts["display"] = TextFact(value=client.name)
                return Outcome(
                    key="core.display.no_client", severity="warning", facts=facts, yields=True
                )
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
            return Outcome(key="core.display.no_client", severity="warning", yields=True)
        if len(candidates) > 1:
            candidates = sorted(candidates, key=lambda c: c.name)
            return Outcome(
                key="core.display.ambiguous",
                severity="warning",
                facts={"displays": ListFact(items=tuple(c.name for c in candidates))},
                ask=self._which(candidates),
            )
        return candidates[0]

    def _which(self, candidates: Sequence[DisplayClient]) -> Ask | None:
        """The question "which display?": each candidate by its name, its room's name, its
        room's name with "screen" or "display", and its place among those named. A room with two
        candidates names neither."""
        areas = {a.id: a.name for a in self.host.places.areas()}
        rooms = [areas.get(self._area(c) or "") for c in candidates]
        choices: dict[str, str] = {}
        for client, room in zip(candidates, rooms, strict=True):
            choices[client.name] = client.instance
            if room and rooms.count(room) == 1:
                for way in (room, f"{room} screen", f"{room} display"):
                    choices.setdefault(way, client.instance)
        for position, client in enumerate(candidates):
            for way in _positions(position):
                choices.setdefault(way, client.instance)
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
        reason = in_locale(result.reason, context.language)
        match result.status:
            case "shown":
                return Outcome(key="core.display.shown", facts=self._place(client), speakable=False)
            case "done":
                said = self._said(client, command, result, reason, context)
                return said or Outcome(key="core.display.done", facts=self._place(client))
            case "refused":
                return self._declined(
                    client, command, result, reason, "core.display.refused", context
                )
            case "passed":
                outcome = self._declined(
                    client, command, result, reason, "core.display.not_here", context
                )
                return outcome.model_copy(update={"yields": True})
            case "ask":
                return self._question(client, command, result, context)

    def _declined(  # noqa: PLR0917 - one outcome's parts
        self,
        client: DisplayClient,
        command: Command | None,
        given: Said | CommandResult | None,
        reason: str | None,
        like: str,
        context: RequestContext,
    ) -> Outcome:
        """What a client would not or cannot do: the outcome it gave for it, whose general line
        gives the client's words as the reason, else the general outcome with its reason."""
        said = self._said(client, command, given, reason, context)
        facts = dict(said.facts) if said is not None else self._place(client)
        if SPEECH_FACT in facts:
            facts.setdefault("reason", facts[SPEECH_FACT])
        elif reason:
            facts["reason"] = TextFact(value=reason)
        return Outcome(
            key=said.key if said is not None else like,
            severity="warning",
            like=like if said is not None else None,
            facts=facts,
        )

    def _question(
        self,
        client: DisplayClient,
        command: Command | None,
        result: CommandResult,
        context: RequestContext,
    ) -> Outcome:
        """The client's question which of several things was meant."""
        kind = command.arguments.get(result.argument or "") if command is not None else None
        if result.argument is None or kind is None or not kind.startswith("string"):
            self.host.logger.warning(
                "%s asked about %r, which is no text argument of its command",
                client.name,
                result.argument,
            )
            return Outcome(
                key="core.display.refused", severity="warning", facts=self._place(client)
            )
        said = self._said(client, command, result, None, context)
        facts = dict(said.facts) if said is not None else self._place(client)
        facts["count"] = CountFact(value=len(result.choices))
        names = tuple(choice.names[0].strip() for choice in result.choices)
        if len(names) <= SPOKEN_CHOICES and len(set(names)) == len(names):
            facts["choices"] = ListFact(items=names)
        mark = f"{_CHOSEN}{client.instance}{_CHOSEN}"
        return Outcome(
            key=said.key if said is not None else "core.display.which",
            like="core.display.which" if said is not None else None,
            facts=facts,
            ask=Ask(
                argument=result.argument,
                choices={way: mark + value for way, value in spoken(result.choices).items()},
            ),
        )

    def _place(self, client: DisplayClient) -> dict[str, Fact]:
        """The facts every outcome from a client has: its name, and its room when known."""
        facts: dict[str, Fact] = {"display": TextFact(value=client.name)}
        area = self._area(client)
        room = next((a for a in self.host.places.areas() if a.id == area), None)
        if room is not None:
            facts["room"] = RoomFact(area_id=room.id, name=room.name)
        return facts

    def _said(
        self,
        client: DisplayClient,
        command: Command | None,
        given: Said | CommandResult | None,
        reason: str | None,
        context: RequestContext,
    ) -> Outcome | None:
        """The declared outcome a client named, with its facts and the client's own words for a
        character that has none: its neutral line, else its reason. None when it declared no
        such outcome."""
        if given is None or given.outcome is None:
            return None
        # An offer belongs to no command: its result may name any of the client's outcomes.
        commands = [command] if command is not None else list(client.commands.values())
        outcomes = [o for c in commands for o in c.outcomes]
        declared = next((o for o in outcomes if o.key == given.outcome), None)
        if declared is None:
            return None
        values = given.facts
        facts = self._place(client)
        room = facts.get("room")
        for name, kind in declared.facts.items():
            fact = _fact(kind, values.get(name))
            if fact is not None:
                facts[name] = fact
        line = in_locale(declared.lines, context.language)
        if line:
            named = {"display": client.name}
            if isinstance(room, RoomFact):
                named["room"] = room.name
            facts[SPEECH_FACT] = TextFact(value=render(line, {**named, **values}))
        elif reason:
            facts[SPEECH_FACT] = TextFact(value=reason)
        like = "core.display.said" if SPEECH_FACT in facts else "core.display.done"
        return Outcome(key=declared.key, facts=facts, like=like)


def _fact(kind: str, value: FactValue | None) -> Fact | None:
    """A client's fact value as the type its outcome declared; None when it does not fit."""
    if value is None or isinstance(value, bool):
        return None
    if kind == "list":
        return ListFact(items=value) if isinstance(value, tuple) else None
    if isinstance(value, tuple):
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
