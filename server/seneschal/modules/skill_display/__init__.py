"""`core.skill.display`: what people may ask of displays, as tools (design 12, ADR-009, ADR-032).

Seneschal has the words for what any display may do (`ACTIONS`): "open the calendar", "next step",
"turn it down". Their sentences are this module's. A client only says which of them it can do, and
each is one tool for all clients, under the action's own ID, offered while at least one declares
it. Those about what is playing and how loud are always there: a speaker can do them too, so what
no display takes goes to Home Assistant, in its own words if need be (`Rewording`).

What is peculiar to a client it declares over the Surface API, with sentences and the outcomes a
result may carry, and Seneschal knows nothing of it. Such a command `id` on client `instance` is
the tool `core.display.<instance>.<id>`. Around either kind of sentence people may say which
display they mean: "on the <display>".

A client's lists (`{recipe}`) are matched at run time, so a list update needs no recompiling. A
match gives the words said, and the client's list what they mean (`choosing`); an action's lists
are matched by what all clients have in theirs together. The list `item` is what is on the client's
screen, which can also be said by its place there ("the second one") or by a part of its name ("the
Halfords one"). For words that fit several things the character asks which.

Targeting: the client named in the request; else the one paired with the requesting satellite; else
the one in the request's room; with no room known, the only one that can do it: that has the
command and, in its lists, what the request names. Of several, those that can do it now are meant:
"pause" is for the one that plays. If that leaves several, `core.display.ambiguous` asks which. In
a room with no display that can do it, the request is passed on, since "turn it up" may be for a
speaker there; `core.display.no_client` is said only when nothing else understands it. The client
checks each command against its own rules, may pass a request on itself, and may ask which of
several things was meant.

"Stop" ends every sound in earshot (`ToolSpec.silences`): it goes to all the displays in the room,
rather than ask which of them.

A client is told who asked only for a command that declares it needs that (`Command.person`), and
only where the administrator allows it for that client (`tell_who`).

Words: a client's outcome keys are response-pack keys. A result may name one every character has
words for (`REPLIES`), without declaring it, or one of the client's own, which begins with its
namespace (`skyhold.failed`). No character needs a line for one of those: it says its general line
(`core.display.said`, `core.display.refused` or `core.display.not_here`) with the client's words in
it. The pack editor offers the client's own keys, for an administrator who wants more; a key that
is neither is not offered, so one product never words another's.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from importlib import resources

from pydantic import BaseModel, ConfigDict, Field

from seneschal.api import (
    ACTIONS,
    ITEMS,
    MODULE_API_VERSION,
    REPLIES,
    AreaRef,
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
    Manifest,
    Module,
    ModuleHost,
    Named,
    NumberFact,
    Offer,
    Outcome,
    OutcomeSpec,
    RequestContext,
    RoomFact,
    Said,
    SlotList,
    TextFact,
    ToolSpec,
    Value,
    amounts,
    area_of,
)
from seneschal.modules.skill_display.choosing import (
    ALOUD_WORDS,
    PLACES,
    SCREENS,
    Things,
    aloud,
    choices,
    forms,
    lengths,
    plain,
    tidy,
)

PREFIX = "core.display."
ACCEPT_OFFER = "core.display.accept_offer"
#: The list of display clients by spoken name, and the argument it fills.
CLIENTS_LIST = "display_client"
DISPLAY_ARG = "display"
#: Those names that can only be a display's, for "turn off the kitchen display": not the room's own
#: name, since "turn off the kitchen" is Home Assistant's.
SCREENS_LIST = "display_screen"
#: The offers open now by spoken name, and the argument they fill.
OFFERS_LIST = "display_offer"
OFFER_ARG = "offer"
#: What is on the screens now: by name, by a part of one, and by the places it may be in, of which
#: some say so only with a word for what is there: "the top one", since "go to the top" scrolls.
ITEM_LIST, PART_LIST = "display_item", "display_item_part"
PLACE_LIST, EDGE_LIST = "display_item_place", "display_item_edge"
EDGES = frozenset({"top", "bottom"})
#: The last place, which is said of anything but a song (`LAST_SONG`).
LAST_LIST, LAST = "display_item_last", "last"
#: The fact holding a client's neutral line for its outcome, which the plain responder says when
#: the character's pack has no line for it.
SPEECH_FACT = "display_speech"
#: What was chosen when the character asked which, rather than words to look up: this comes before
#: a display's instance name, or before it and again before a thing of that display's. Nobody can
#: say it.
_CHOSEN = "\x1f"
#: The most choices the character says aloud; more of them are on the screen.
SPOKEN_CHOICES = 3
#: The most things a question can be about.
ASKED_ABOUT = 50
#: The locales with words of the module's own, such as "on the kitchen display" around a client's
#: sentence: those with a sentence file.
WORDED = frozenset(
    file.name.removesuffix(".json")
    for file in (resources.files("seneschal.modules.skill_display") / "sentences").iterdir()
)
_LIST_REF = re.compile(r"\{\s*([a-z][a-z0-9_]*)\s*(?::\s*([a-z][a-z0-9_]*))?\s*\}")
_NOTHING = ClientList()
#: Those of `ACTIONS` that a speaker can do as well.
_SPEAKERS = tuple(a for a in ACTIONS if a.startswith(("core.media.", "core.volume.")))
#: What is said when a display did one of these and named no outcome: one of `REPLIES`, or what is
#: said when a speaker did the same, so that both have the same words.
_DONE = {
    "core.media.next": "core.ha.done.next",
    "core.media.pause": "core.ha.done.paused",
    "core.media.previous": "core.ha.done.previous",
    "core.media.resume": "core.ha.done.resumed",
    "core.media.stop": "core.media.stopped",
    "core.sound.silence": "core.sound.stopped",
    "core.volume.down": "core.ha.done.volume_down",
    "core.volume.mute": "core.ha.done.muted",
    "core.volume.set": "core.ha.done.volume_set",
    "core.volume.unmute": "core.ha.done.unmuted",
    "core.volume.up": "core.ha.done.volume_up",
}
#: The lists `ACTIONS` take, all displays' together, by the name a client gives them: what they hold
#: by its names (`display_recipe`), and any words, where a client's own list takes any.
_SHARED = sorted({name for a in ACTIONS.values() for name in a.lists if name != ITEMS})
#: The general outcomes any display's tool may have.
_GENERAL = (
    "core.display.done",
    "core.display.said",
    "core.display.shown",
    "core.display.refused",
    "core.display.not_here",
    "core.display.no_client",
    "core.display.ambiguous",
    "core.display.which",
    "core.display.no_such_item",
    "core.display.unavailable",
)


def _count(example: int, description: str, *, optional: bool = False) -> FactSpec:
    return FactSpec(
        type="count",
        example=CountFact(value=example),
        description=description,
        optional=optional,
    )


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


#: The replies any display may give (`REPLIES`), for the pack editor. A started timer's is the
#: timers skill's.
COMMON = tuple(
    OutcomeSpec(
        key=reply.key,
        facts={
            name: FactSpec(
                type=fact.type,
                optional=fact.optional,
                example=_fact(fact.type, fact.example),
                description=fact.description,
            )
            for name, fact in reply.facts.items()
        },
        description=reply.description,
    )
    for reply in REPLIES.values()
    if reply.key != "core.timer.started"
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
    """The tool a client's command is: one of `ACTIONS` is the same tool for every client."""
    return command_id if command_id in ACTIONS else f"{PREFIX}{instance}.{command_id}"


def list_name(instance: str, name: str) -> str:
    """A client's list under its own name, so that two clients' `{recipe}` stay apart."""
    return f"display_{instance}_{name}"


def rewrite(instance: str, template: str, locale: str) -> tuple[str, list[tuple[str, str]]]:
    """A client's sentence with its list references made its own, and with "on the <display>"
    before or after it; returns the lists used, each with the argument it gives."""
    used: list[tuple[str, str]] = []
    worded = locale.split("-", maxsplit=1)[0] in WORDED

    def own(match: re.Match[str]) -> str:
        name, slot = match.group(1), match.group(2) or match.group(1)
        used.append((name, slot))
        if name == ITEMS:
            return "<display_item>" if worded else f"{{{ITEM_LIST}:{slot}}}"
        return f"{{{list_name(instance, name)}:{slot}}}"

    text = _LIST_REF.sub(own, template)
    return f"[<display_where>] {text} [<display_where>]" if worded else text, used


@dataclass(frozen=True)
class _Doubt:
    """A request that names no one thing of a client's."""

    argument: str
    things: Things
    #: Which of them fit; none when it is a place on the screen with nothing there.
    fits: tuple[int, ...]


@dataclass(frozen=True)
class _Choice:
    """One answer to "which one?": what the command receives, and the ways to say it, the first
    of which the character says."""

    value: str
    names: tuple[str, ...]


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


def _in_full(value: FactValue) -> FactValue:
    """Words with the amounts in them said in full; a number as it is."""
    if isinstance(value, tuple):
        return tuple(map(amounts.in_full, value))
    return amounts.in_full(value) if isinstance(value, str) else value


def in_locale(texts: Mapping[str, str], language: str) -> str | None:
    """The text for a request's language: the exact tag, its language, then English."""
    tag = language.replace("_", "-")
    for key in (tag, tag.split("-")[0], "en"):
        if key in texts:
            return texts[key]
    return next(iter(texts.values()), None)


#: The tools `ACTIONS` are. Each is offered while a display declares its command, or always when a
#: speaker can do it too.
_ACTION_SPECS = {
    action.id: ToolSpec(
        id=action.id,
        arguments={**action.arguments, DISPLAY_ARG: "string?"},
        outcomes=tuple(
            dict.fromkeys((*REPLIES, *_GENERAL, _DONE.get(action.id, "core.display.done")))
        ),
        description=action.description,
        shared=True,
        silences=action.silences,
    )
    for action in ACTIONS.values()
}


class DisplaySkill(Module[DisplaySettings]):
    settings_model = DisplaySettings

    def __init__(self, host: ModuleHost, settings: DisplaySettings) -> None:
        super().__init__(host, settings)
        self._cache_key: tuple[tuple[str, int, str], ...] | None = None
        #: By tool: the client whose own it is, if only one's; its command's ID; and its spec.
        self._tools: dict[str, tuple[str | None, str, ToolSpec]] = {}
        self._sentences: dict[str, dict[str, str]] = {}
        #: By tool, the client's lists each of its arguments may come from.
        self._slots: dict[str, dict[str, tuple[str, ...]]] = {}
        #: By client and list, what it holds by the ways to say it, worked out once per update.
        self._things: dict[tuple[str, str], tuple[ClientList, Things]] = {}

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
                    arguments={"kind": "string?", OFFER_ARG: "string?", DISPLAY_ARG: "string?"},
                    outcomes=(
                        "core.display.done",
                        "core.display.shown",
                        "core.display.refused",
                        "core.display.no_offer",
                        "core.display.ambiguous",
                        "core.display.which",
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
                            description="What fits, unless the screen shows it better",
                        ),
                        "count": _count(5, "How many things fit"),
                    },
                    description="Several things on a display fit; asks which. More than "
                    f"{SPOKEN_CHOICES} are on the screen rather than said",
                ),
                OutcomeSpec(
                    key="core.display.no_such_item",
                    facts={"display": display, "count": _count(3, "How many things there are")},
                    description="Asked for a place on the screen with nothing there, such as "
                    "the fifth of three",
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
        key = tuple(sorted((c.instance, c.revision, c.name) for c in clients))
        if key == self._cache_key:
            return
        tools: dict[str, tuple[str | None, str, ToolSpec]] = {
            action: (None, action, _ACTION_SPECS[action]) for action in _SPEAKERS
        }
        sentences: dict[str, dict[str, str]] = {}
        slots: dict[str, dict[str, tuple[str, ...]]] = {}
        for client in clients:
            off = set(self.settings.disabled_commands.get(client.instance, ()))
            by_locale: dict[str, dict[str, object]] = {}
            for command in client.commands.values():
                if command.id in off:
                    continue
                tool = tool_name(client.instance, command.id)
                if command.id in ACTIONS:
                    tools[tool] = (None, command.id, _ACTION_SPECS[tool])
                    slots[tool] = {a: (name,) for name, a in ACTIONS[tool].lists.items()}
                    continue
                used: dict[str, list[str]] = {}
                for locale, templates in command.sentences.items():
                    written: list[str] = []
                    for template in templates:
                        text, names = rewrite(client.instance, template, locale)
                        for name, argument in names:
                            used.setdefault(argument, []).append(name)
                        written.append(text)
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
            outcomes=(*keys, *REPLIES, *_GENERAL),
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
        clients = self.host.displays.clients()
        known = {client.instance for client in clients}
        self._things = {key: held for key, held in self._things.items() if key[0] in known}
        lists: dict[str, SlotList] = {}
        items: dict[str, None] = {}
        parts: dict[str, None] = {}
        shared = {name: dict[str, None]() for name in _SHARED}
        any_words = set[str]()
        for client in clients:
            names = set(client.lists)
            for command_id in client.commands:
                for used in self._slots.get(tool_name(client.instance, command_id), {}).values():
                    names.update(used)
            for name in sorted(names):
                things = self._known(client, name)
                if name == ITEMS:
                    items |= dict.fromkeys(things.names())
                    parts |= dict.fromkeys(things.parts())
                    continue
                wildcard = name in client.lists and client.lists[name].wildcard
                lists[list_name(client.instance, name)] = _sayable(things.names(), wildcard)
                if name in shared:
                    shared[name] |= dict.fromkeys(things.names())
                    any_words |= {name} if wildcard else set()
        for name, ways in shared.items():
            lists[f"display_{name}"] = _sayable(ways)
            lists[f"display_{name}_any"] = _sayable((), wildcard=name in any_words)
        rooms = [area.name for area in self.host.places.areas()]
        called = [n for c in clients for n in (c.name, *self._room_names(c))]
        screens = [n for n in called if tidy(n) not in {tidy(room) for room in rooms}]
        offered = [n for c in clients for o in c.offers for n in _offer_names(o)]
        return {
            **lists,
            ITEM_LIST: _sayable(items),
            PART_LIST: _sayable(parts),
            PLACE_LIST: _sayable(place for place in PLACES if place not in {*EDGES, LAST}),
            LAST_LIST: _sayable((LAST,)),
            EDGE_LIST: _sayable(sorted(EDGES)),
            CLIENTS_LIST: _sayable(form for name in (*called, *rooms) for form in forms(name)),
            SCREENS_LIST: _sayable(form for name in screens for form in forms(name)),
            OFFERS_LIST: _sayable(form for name in offered for form in forms(name)),
        }

    def _known(self, client: DisplayClient, name: str) -> Things:
        """A client's list, by the ways to say what is in it."""
        given = client.lists.get(name, _NOTHING)
        held = self._things.get((client.instance, name))
        if held is None or held[0] is not given:
            held = (given, Things(given.values, shown=name == ITEMS))
            self._things[client.instance, name] = held
        return held[1]

    def _room(self, client: DisplayClient) -> AreaRef | None:
        area = area_of(client, self.host.places)
        return next((a for a in self.host.places.areas() if a.id == area), None)

    def _room_names(self, client: DisplayClient) -> tuple[str, ...]:
        """A client's room alone and with each word for a display: "kitchen", "kitchen screen"."""
        room = self._room(client)
        return (room.name, *(f"{room.name} {word}" for word in SCREENS)) if room else ()

    # Running a tool.

    def not_for(
        self, tool_id: str, arguments: Mapping[str, Value], context: RequestContext
    ) -> Outcome | None:
        """Another display's tool, when the request is for one of the others or for none; or a
        common one that no display it could be for has."""
        self._refresh()
        found = self._tools.get(tool_id)
        if found is None:  # an offer is accepted on whichever display has it
            return None
        instance, command_id, _spec = found
        target = self._command_target(command_id, arguments, context)
        if isinstance(target, Outcome):
            return None if target.key == "core.display.ambiguous" else target
        if instance is None or target.instance == instance:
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
        if tool_id in ACTIONS and ACTIONS[tool_id].silences:
            return await self._silence(command_id, arguments, context)
        target = self._command_target(command_id, arguments, context)
        if isinstance(target, Outcome):
            return target
        return await self._carry_out(target, command_id, arguments, context)

    async def _silence(
        self, command_id: str, arguments: Mapping[str, Value], context: RequestContext
    ) -> Outcome:
        """End every sound where the request was made, rather than ask on which display. The first
        display to end one answers for all."""
        clients = self._within_earshot(arguments.get(DISPLAY_ARG), context)
        able = [c for c in clients if self._offers(c, command_id)]
        if not able:
            return Outcome(key="core.display.no_client", severity="warning", yields=True)
        came = await asyncio.gather(
            *(self._carry_out(c, command_id, arguments, context) for c in able)
        )
        return min(came, key=lambda outcome: (outcome.severity == "warning", outcome.yields))

    async def _carry_out(
        self,
        client: DisplayClient,
        command_id: str,
        arguments: Mapping[str, Value],
        context: RequestContext,
    ) -> Outcome:
        """What came of a command on a client, and whether there is nothing to listen for after."""
        outcome = await self._invoke(client, client.commands[command_id], arguments, context)
        if outcome.severity != "warning" and command_id in ACTIONS and ACTIONS[command_id].ends:
            return outcome.model_copy(update={"ends": True})
        return outcome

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
        if isinstance(args, _Doubt):
            return self._doubtful(client, args)
        if command.id not in ACTIONS:  # a display knows itself what "close that" is about
            for name in command.arguments:
                if name not in args and name in client.context:
                    args[name] = client.context[name]
        try:
            who = self._who(client, command, context)
            result = await client.invoke(command.id, args, who)
        except DisplayUnavailable as err:
            self.host.logger.warning("%s", err)
            return gone
        return self._result(client, command, result, context, args)

    def _values(
        self, client: DisplayClient, command_id: str, arguments: Mapping[str, Value]
    ) -> dict[str, Value] | _Doubt | None:
        """A command's arguments as the client knows them, the words of a request looked up in
        its lists; or the doubt about one of them. None when it has nothing by one of the names."""
        declared = client.commands[command_id].arguments
        slots = self._slots.get(tool_name(client.instance, command_id), {})
        values: dict[str, Value] = {}
        doubt: _Doubt | None = None
        for name, given in arguments.items():
            if name == DISPLAY_ARG:
                continue
            value: Value | _Doubt | None = given
            if isinstance(given, str) and given.startswith(_CHOSEN):
                value = _chosen(client, given)
            elif isinstance(given, str) and name in slots:
                value = self._meant(client, name, slots[name], given)
            elif isinstance(given, str) and command_id not in ACTIONS:
                # An administrator's own sentence may take any words for the argument.
                value = self._meant(client, name, (name,), given) or given
            if isinstance(value, _Doubt):
                doubt = doubt or value
                continue
            if isinstance(value, str) and name in declared:
                value = _typed(declared[name], value)
            if value is None or name not in declared:
                return None
            values[name] = value
        return doubt or values

    def _meant(
        self, client: DisplayClient, argument: str, lists: Iterable[str], words: str
    ) -> str | _Doubt | None:
        """What the words mean in the first of a client's lists that has them; the words
        themselves where one takes any. None when they mean nothing there."""
        given = [name for name in lists if name in client.lists]
        for name in given:
            things = self._known(client, name)
            fits = things.find(words)
            if fits is None:
                continue
            if not things.shown:
                # Two of one name cannot be told apart by asking, so only the first counts.
                called = {plain(things.items[n].names[0]): n for n in reversed(fits)}
                fits = tuple(sorted(called.values()))
            return things.items[fits[0]].value if len(fits) == 1 else _Doubt(argument, things, fits)
        return words if any(client.lists[name].wildcard for name in given) else None

    def _who(
        self, client: DisplayClient, command: Command, context: RequestContext
    ) -> Named | None:
        """Who asked, for a command that needs to know on a client that may be told."""
        person = context.person
        if person is None or not command.person or client.instance not in self.settings.tell_who:
            return None
        return Named(id=person.id, name=person.name)

    async def _accept(self, arguments: Mapping[str, Value], context: RequestContext) -> Outcome:
        kind, words = arguments.get("kind"), arguments.get(OFFER_ARG)

        def fitting(client: DisplayClient) -> list[Offer]:
            offers = [o for o in client.offers if kind is None or o.kind == kind]
            if not isinstance(words, str):
                return offers
            if words.startswith(_CHOSEN):
                return [o for o in offers if o.id == _chosen(client, words)]
            said = {tidy(words), plain(words)}
            return [o for o in offers if any(said & forms(n).keys() for n in _offer_names(o))]

        target = self._target(lambda c: bool(fitting(c)), arguments.get(DISPLAY_ARG), context)
        if isinstance(target, Outcome):
            return (
                Outcome(key="core.display.no_offer", severity="warning", yields=True)
                if target.key == "core.display.no_client"
                else target
            )
        facts: dict[str, Fact] = {"display": TextFact(value=target.name)}
        offers = fitting(target)
        apart = _told_apart(offers)
        if len(apart) > 1:
            return self._ask_which(target, OFFER_ARG, apart, read=True)
        try:
            result = await target.accept_offer(offers[-1].id)
        except DisplayUnavailable as err:
            self.host.logger.warning("%s", err)
            return Outcome(key="core.display.unavailable", severity="warning", facts=facts)
        return self._result(target, None, result, context)

    def _command_target(
        self, command_id: str, arguments: Mapping[str, Value], context: RequestContext
    ) -> DisplayClient | Outcome:
        """The client a command is for: one that has it, and what the request names. "The fifth
        one" is for one that shows as many; else for one that can say how many there are."""

        def can(client: DisplayClient, *, short: bool) -> bool:
            if not self._offers(client, command_id):
                return False
            values = self._values(client, command_id, arguments)
            if isinstance(values, _Doubt):
                return short or bool(values.fits)
            return values is not None

        named = arguments.get(DISPLAY_ARG)
        target = self._target(lambda c: can(c, short=False), named, context, command_id)
        if isinstance(target, Outcome) and target.key == "core.display.no_client":
            nearest = self._target(lambda c: can(c, short=True), named, context, command_id)
            if not isinstance(nearest, Outcome):
                return nearest
            if command_id in _SPEAKERS and "display" not in target.facts:
                return _nothing_playing()
        return target

    def _offers(self, client: DisplayClient, command_id: str) -> bool:
        """Whether a client has a command that is open to voice."""
        off = self.settings.disabled_commands.get(client.instance, ())
        return command_id in client.commands and command_id not in off

    def _target(
        self,
        has: Callable[[DisplayClient], bool],
        named: Value | None,
        context: RequestContext,
        command_id: str | None = None,
    ) -> DisplayClient | Outcome:
        """The client a request is for, or the outcome saying why there is none, which passes
        the request on; or the question which of several. For a command, those that can carry it out
        now come first: "pause" is for the one display that plays."""

        def one(found: list[DisplayClient]) -> DisplayClient | Outcome:
            if command_id is not None and len(found) > 1:
                now = [c for c in found if c.connected and command_id not in c.unavailable]
                found = now or found[:1]
            return self._one(found)

        if named is not None:
            called = self._called(str(named))
            able = [c for c in called if has(c)]
            if able:
                return one(able)
            facts: dict[str, Fact] = {}
            if len(called) == 1:
                facts["display"] = TextFact(value=called[0].name)
            return Outcome(
                key="core.display.no_client", severity="warning", facts=facts, yields=True
            )
        able = [c for c in self.host.displays.clients() if has(c)]
        if own := [c for c in able if _with(c, context)]:
            return one(own)
        if context.area_id is not None:
            able = [c for c in able if area_of(c, self.host.places) == context.area_id]
        return one(able)

    def _within_earshot(self, named: Value | None, context: RequestContext) -> list[DisplayClient]:
        """The clients whose sound a request can be about: the one it names, else all in the
        room, or all there are when the room is not known."""
        if named is not None:
            return self._called(str(named))
        clients = self.host.displays.clients()
        if context.area_id is None:
            return [c for c in clients if _with(c, context)] or list(clients)
        return [
            c
            for c in clients
            if _with(c, context) or area_of(c, self.host.places) == context.area_id
        ]

    def _called(self, words: str) -> list[DisplayClient]:
        """The clients the words may name: by their own name, else by their room's."""
        clients = self.host.displays.clients()
        if words.startswith(_CHOSEN):
            return [c for c in clients if _CHOSEN + c.instance == words]
        said = {tidy(words), plain(words)}
        by_name = [c for c in clients if said & forms(c.name).keys()]
        return by_name or [
            c for c in clients if any(said & forms(name).keys() for name in self._room_names(c))
        ]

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

    def _which(self, candidates: Sequence[DisplayClient]) -> Ask:
        """The question "which display?": each candidate by its name, its room's, and its place
        among those named. A room with two candidates names neither."""
        rooms = [self._room(client) for client in candidates]
        named = [
            (
                (client.name, *(self._room_names(client) if rooms.count(room) == 1 else ())),
                _CHOSEN + client.instance,
            )
            for client, room in zip(candidates, rooms, strict=True)
        ]
        return Ask(argument=DISPLAY_ARG, choices=choices(named, range(len(named))))

    def _result(
        self,
        client: DisplayClient,
        command: Command | None,
        result: CommandResult,
        context: RequestContext,
        args: Mapping[str, Value] | None = None,
    ) -> Outcome:
        reason = in_locale(result.reason, context.language)
        match result.status:
            case "shown":
                return Outcome(key="core.display.shown", facts=self._place(client), speakable=False)
            case "done":
                said = self._said(client, command, result, reason, context)
                return said or self._done(client, command, args or {}, context)
            case "refused":
                return self._declined(
                    client, command, result, reason, "core.display.refused", context
                )
            case "passed":
                if result.outcome is None and not reason and command and command.id in _SPEAKERS:
                    return _nothing_playing(self._place(client))
                outcome = self._declined(
                    client, command, result, reason, "core.display.not_here", context
                )
                return outcome.model_copy(update={"yields": True})
            case "ask":
                return self._question(client, command, result, context)

    def _done(
        self,
        client: DisplayClient,
        command: Command | None,
        args: Mapping[str, Value],
        context: RequestContext,
    ) -> Outcome:
        """The outcome of something a client did and named none for."""
        facts = self._place(client)
        key = _DONE.get(command.id) if command is not None else None
        if key is None:
            return Outcome(key="core.display.done", facts=facts)
        said = self._said(client, command, Said(outcome=key), None, context)
        if said is not None:
            return said
        if key == "core.ha.done.volume_set" and "percent" in args:
            facts["volume"] = NumberFact(value=str(args["percent"]))
        return Outcome(key=key, facts=facts)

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
        found = [_Choice(c.value, c.names) for c in result.choices]
        said = self._said(client, command, result, None, context)
        read = not result.on_screen
        return self._ask_which(client, result.argument, found, read=read, said=said)

    def _doubtful(self, client: DisplayClient, doubt: _Doubt) -> Outcome:
        """The question which of the things that fit is meant; or how many there are, when the
        request was for a place with nothing there."""
        items = doubt.things.items
        if not doubt.fits:
            facts = {**self._place(client), "count": CountFact(value=len(items))}
            return Outcome(key="core.display.no_such_item", severity="warning", facts=facts)
        fits = doubt.fits[:ASKED_ABOUT]
        found = [_Choice(items[n].value, items[n].names) for n in fits]
        if doubt.things.shown:
            return self._ask_which(client, doubt.argument, found, places=fits)
        return self._ask_which(client, doubt.argument, found, read=True)

    def _ask_which(
        self,
        client: DisplayClient,
        argument: str,
        found: Sequence[_Choice],
        *,
        places: Sequence[int] | None = None,
        read: bool = False,
        said: Outcome | None = None,
    ) -> Outcome:
        """The question which of the things found is meant. It names them when there are a few,
        or always with `read`, for what is not on the screen. "The second one" is then the second
        named; otherwise the one at that place on the screen, by `places`."""
        facts = dict(said.facts) if said is not None else self._place(client)
        facts["count"] = CountFact(value=len(found))
        names = None
        if read or len(found) <= SPOKEN_CHOICES:
            most_words = 100 if read else ALOUD_WORDS
            names = aloud([c.names[0] for c in found], most_words)
        if names is not None:
            facts["choices"] = ListFact(items=names)
        if names is not None or places is None:
            places = range(len(found))
        mark = f"{_CHOSEN}{client.instance}{_CHOSEN}"
        return Outcome(
            key=said.key if said is not None else "core.display.which",
            like="core.display.which" if said is not None else None,
            facts=facts,
            ask=Ask(
                argument=argument,
                choices=choices([(c.names, mark + c.value) for c in found], places),
            ),
        )

    def _place(self, client: DisplayClient) -> dict[str, Fact]:
        """The facts every outcome from a client has: its name, and its room when known."""
        facts: dict[str, Fact] = {"display": TextFact(value=client.name)}
        room = self._room(client)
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
        """The outcome a client named, one of `REPLIES` or one it declared, with its facts and
        words for a character that has none: its neutral line, else the client's reason. None when
        there is no such outcome."""
        if given is None or given.outcome is None:
            return None
        ends = False
        values = given.facts
        if (reply := REPLIES.get(given.outcome)) is not None:
            key, lines, ends = reply.key, reply.lines, reply.ends
            kinds = {name: fact.type for name, fact in reply.facts.items()}
            if context.language.replace("_", "-").split("-")[0] == "en":
                written = {name for name, fact in reply.facts.items() if fact.amounts}
                values = {n: _in_full(v) if n in written else v for n, v in values.items()}
        else:
            # An offer belongs to no command: its result may name any of the client's outcomes.
            commands = [command] if command is not None else list(client.commands.values())
            outcomes = [o for c in commands for o in c.outcomes]
            declared = next((o for o in outcomes if o.key == given.outcome), None)
            if declared is None:
                return None
            key, lines, kinds = declared.key, declared.lines, declared.facts
        facts = self._place(client)
        room = facts.get("room")
        for name, kind in kinds.items():
            fact = _fact(kind, values.get(name))
            if fact is not None:
                facts[name] = fact
        line = in_locale(lines, context.language)
        if line:
            named = {"display": client.name}
            if isinstance(room, RoomFact):
                named["room"] = room.name
            facts[SPEECH_FACT] = TextFact(value=render(line, {**named, **values}))
        elif reason:
            facts[SPEECH_FACT] = TextFact(value=reason)
        like = "core.display.said" if SPEECH_FACT in facts else "core.display.done"
        return Outcome(key=key, facts=facts, like=like, ends=ends)


def _nothing_playing(facts: Mapping[str, Fact] | None = None) -> Outcome:
    """What is said of a request about what is playing that no display and no speaker takes."""
    return Outcome(
        key="core.media.nothing_playing", severity="warning", facts=dict(facts or {}), yields=True
    )


def _with(client: DisplayClient, context: RequestContext) -> bool:
    """Whether a client is with the satellite a request came from."""
    device = context.device_id
    return device is not None and client.satellite_device_id == device


def _sayable(ways: Iterable[str], wildcard: bool = False) -> SlotList:
    """A list whose values are the words themselves."""
    return SlotList(values=tuple((way, way) for way in dict.fromkeys(ways)), wildcard=wildcard)


def _chosen(client: DisplayClient, given: str) -> str | None:
    """The value a person chose when the character asked; None when another client's was."""
    instance, _, value = given.removeprefix(_CHOSEN).partition(_CHOSEN)
    return value if instance == client.instance else None


def _offer_names(offer: Offer) -> tuple[str, ...]:
    """What people may call an offer: its names, and how long it lasts."""
    return (*offer.names, *(lengths(offer.duration) if offer.duration else ()))


def _told_apart(offers: Sequence[Offer]) -> list[_Choice]:
    """The offers that a name or a length of time tells apart, the newest of each."""
    names = [offer.names[0].strip() if offer.names else None for offer in offers]
    times = [lengths(offer.duration)[0] if offer.duration else None for offer in offers]
    either = [name or time for name, time in zip(names, times, strict=True)]
    said = times if len(set(times)) > len(set(either)) else either
    apart = {name: offer for name, offer in zip(said, offers, strict=True) if name is not None}
    return [_Choice(offer.id, (name, *_offer_names(offer))) for name, offer in apart.items()]


__all__ = ["DisplaySettings", "DisplaySkill"]
