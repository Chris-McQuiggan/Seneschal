"""The Surface API between Seneschal and display clients (design 12, ADR-009).

At 0.x until Seneschal's v1 release: a client and the core are upgraded together, and the core
refuses a client that speaks no version it does (ADR-019). Readers ignore fields they do not know
and check the ones they do. `schema.json` beside this package is generated from these models.

A display client is given a pairing code ([Pairing]). It connects to the core's WebSocket at
`PATH` on its HTTPS port, pinning the core's certificate, with its token as
`Authorization: Bearer <token>`. Text frames carry JSON-RPC 2.0. The client's first message is the
`hello` request ([Hello]); the core answers [Welcome], or an error and closes.
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Iterable, Mapping
from datetime import datetime
from importlib import resources
from typing import Annotated, Any, Literal, cast, get_args

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    ValidationError,
    field_validator,
    model_serializer,
    model_validator,
)

#: The Surface API version these messages are.
PROTOCOL = "0.2"
#: The versions the core speaks, newest first; a client lists its own in `hello`.
PROTOCOLS: tuple[str, ...] = (PROTOCOL,)
PATH = "/api/surface"
#: Where a character's portrait is served, over HTTPS with the client's token (design 11).
PORTRAIT_PATH = PATH + "/characters/{id}/portrait"
#: The same for each of its pictures of a state or a mood.
PORTRAITS_PATH = PATH + "/characters/{id}/portraits/{name}"
#: Where a client's settings page gets what `people.list` answers, in the same way: it need not be
#: the program that is connected, and only one can be.
PEOPLE_PATH = PATH + "/people"

#: What a client can do (design 12): show things; render the assistant's presence; show what was
#: heard and said as text; play media it can duck while the assistant listens or speaks; end its own
#: satellite's listening when nobody speaks (`AssistantWait`); and show alarms and reminders
#: (`RemindersDue`, `RemindersComing`).
Capability = Literal["display", "avatar", "captions", "media", "ends_listening", "reminders"]
_CAPABILITIES: tuple[str, ...] = get_args(Capability)

#: What the assistant is doing (`AssistantState`).
State = Literal["idle", "listening", "thinking", "speaking"]
STATES: tuple[State, ...] = get_args(State)

# JSON-RPC error codes: the standard ones, and the Surface API's own from -32001.
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
VERSION_MISMATCH = -32001
ALREADY_CONNECTED = -32002
#: An update over the core's limits on size or rate; the client keeps its previous vocabulary.
OVER_LIMIT = -32003
#: The client asked for what the administrator has not allowed it.
NOT_ALLOWED = -32004

#: A client's own name for itself, such as `kitchen` or `hub-2`.
INSTANCE = r"^[A-Za-z0-9_-]{1,64}$"
#: A command's ID: one of `ACTIONS` (`core.recipe.open`), or the client's own, unique within the
#: client and never beginning with `core.`: `night_colours` or `theme.use`.
COMMAND = r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$"
#: The first part of the outcome keys that are a client's own: `skyhold` in `skyhold.failed`.
NAMESPACE = r"^[a-z][a-z0-9_]{0,31}$"
#: Namespaces no client may use.
RESERVED_NAMESPACES = frozenset({"core", "seneschal"})
#: An outcome's key, which is the key a character's response pack words it under: one of `REPLIES`
#: (`core.recipe.opened`), or one of the client's own, which begins with its namespace
#: (`skyhold.failed`) and which an administrator words on the panel's Responses page.
OUTCOME = r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$"
#: Facts the core gives every outcome from a client itself.
CORE_FACTS = frozenset({"display", "room", "display_speech"})
#: An argument's type: `string`, `integer`, `number` or `boolean`; a trailing `?` for one that
#: may be left out (and then filled from the client's context, if it reports one).
ARGUMENT = r"^(string|integer|number|boolean)\??$"
#: A list's name, as a command's sentences use it: `{recipe}`. An action of Seneschal's names the
#: lists it takes in `Action.lists`.
LIST = r"^[a-z][a-z0-9_]{0,31}$"
#: The list of what is on the screen to choose from, such as what a search found, in the order
#: shown. `{item}` in a sentence is one of these by its name, by its place ("the second one") or by
#: a part of its name ("the Halfords one"), and fills the argument of the same name.
ITEMS = "item"
_ITEM_AS = re.compile(rf"\{{\s*{ITEMS}\s*:(?!\s*{ITEMS}\s*\}})")
#: A locale, such as `en` or `en-GB`.
LOCALE = r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$"

#: The core's limits on what one client declares.
MAX_COMMANDS = 64
MAX_SENTENCES = 32
MAX_LISTS = 16
MAX_LIST_VALUES = 200
#: Updates a client may send in a burst, and per second after it.
UPDATE_BURST = 20
UPDATE_RATE = 10.0

#: What the IDs and keys of Seneschal's own begin with.
OURS = "core."

type Value = str | int | float | bool
#: A fact's value: a `list` fact is several texts.
type FactValue = Value | tuple[str, ...]
#: A fact's type. A `duration` is sent in seconds, and a `list` as an array of texts.
type FactKind = Literal["text", "count", "number", "duration", "list"]

#: The most texts in a `list` fact.
MAX_FACT_ITEMS = 100
#: The most things a client may ask someone to choose between.
MAX_CHOICES = 10


class Message(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


#: What a pairing code starts with, so that a client can tell one from other text.
PAIRING_PREFIX = "seneschal:"


class Pairing(Message):
    """What a client needs to connect. The panel gives it once, as a pairing code: one line to
    paste into the client, `PAIRING_PREFIX` and then this as JSON in unpadded base64url."""

    #: The core's own address, such as `wss://192.0.2.10:8765`.
    url: str = Field(pattern=r"^wss://[^\s/?#@]+$", max_length=300)
    token: str = Field(min_length=1, max_length=256)
    #: The SHA-256 fingerprint of the core's certificate, `AB:CD:…`.
    fingerprint: str = Field(pattern=r"^([0-9A-F]{2}:){31}[0-9A-F]{2}$")

    def code(self) -> str:
        data = self.model_dump_json().encode("utf-8")
        return PAIRING_PREFIX + base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")

    @classmethod
    def read(cls, code: str) -> Pairing:
        """The pairing in a code as someone pasted it, whose spaces and line breaks do not
        matter; raises SurfaceError if it is no pairing code."""
        text = "".join(code.split())
        if not text.startswith(PAIRING_PREFIX):
            raise SurfaceError(f"a pairing code starts with {PAIRING_PREFIX}")
        data = text.removeprefix(PAIRING_PREFIX)
        try:
            return cls.model_validate_json(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)))
        except ValueError as err:
            raise SurfaceError("the pairing code is not complete: copy it again") from err


class Versions(Message):
    """The part of `hello` the core reads first, so that a client of another version is told
    so whatever else its `hello` holds."""

    #: The Surface API versions the client speaks, MAJOR.MINOR; the core chooses one.
    protocols: tuple[Annotated[str, Field(pattern=r"^\d{1,4}\.\d{1,4}$")], ...] = Field(
        min_length=1, max_length=16
    )


class Hello(Versions):
    """A client's first message: who it is and what it can do. The administrator says where it is
    and what people call it when pairing it; the core tells it where it is ([Welcome])."""

    #: The client's own name for this instance. Two connected clients cannot share one.
    instance: str = Field(pattern=INSTANCE)
    #: The core leaves out those that it does not know, so that a newer client can connect.
    capabilities: tuple[Capability, ...] = Field(default=(), max_length=16)
    #: The client's software, for the panel: never needed to talk to it.
    software: str = Field(default="", max_length=100)
    #: The product's name, the same for every instance of it: the client's own outcome keys begin
    #: with it, so that they cannot be another product's or Seneschal's.
    namespace: str | None = Field(default=None, pattern=NAMESPACE)

    @field_validator("capabilities", mode="before")
    @classmethod
    def _known(cls, v: object) -> object:
        if not isinstance(v, list | tuple):
            return v
        return [
            c for c in cast("Iterable[object]", v) if not isinstance(c, str) or c in _CAPABILITIES
        ]

    @field_validator("namespace")
    @classmethod
    def _namespace(cls, v: str | None) -> str | None:
        if v in RESERVED_NAMESPACES:
            raise ValueError(f"the namespace {v!r} is Seneschal's")
        return v

    @property
    def key(self) -> str:
        """The name Seneschal gives this client's tools and settings: its instance name in lower
        case, with `_` for `-`, after a `d` when it does not start with a letter. Instances that
        differ only in these are the same."""
        name = self.instance.lower().replace("-", "_")
        return name if name[0].isalpha() else f"d{name}"


class Named(Message):
    """Something by its ID, which stays when it is renamed, and its name for people: a satellite
    or an area as Home Assistant has them, or a person as Seneschal does."""

    id: str
    name: str


class Place(Message):
    """Where a client is, as the administrator set it in Seneschal: in [Welcome], and again as
    `display.place` when it changes. Both are None for a client whose place was not set."""

    #: The satellite that is the client's own, whose requests are for it first (design 10.2).
    satellite: Named | None = None
    #: The Home Assistant area the client is in: its satellite's, or the one set.
    area: Named | None = None


class Welcome(Message):
    """The core's answer to [Hello]."""

    #: The version both sides now use: one of those the client listed, or lower.
    protocol: str
    #: The core's version.
    core: str
    place: Place = Place()


def _keys(names: dict[str, Any], pattern: str, what: str) -> None:
    for name in names:
        if not re.fullmatch(pattern, name):
            raise ValueError(f"{what} {name!r} does not match {pattern}")


def _argument_types(v: dict[str, str]) -> dict[str, str]:
    _keys(v, LIST, "argument")
    for name, kind in v.items():
        if not re.fullmatch(ARGUMENT, kind):
            raise ValueError(f"argument {name!r}: {kind!r} does not match {ARGUMENT}")
    if "display" in v:
        raise ValueError("the argument name 'display' is Seneschal's")
    return v


class Action(Message):
    """Something any display may offer, for which Seneschal has the words: a client declares a
    command with this ID and no sentences, sends the lists it takes and carries it out."""

    id: str = Field(pattern=COMMAND)
    description: str
    #: Some of what people may say for it, in English.
    examples: tuple[str, ...]
    arguments: Annotated[dict[str, str], AfterValidator(_argument_types)] = {}
    #: The client's lists that hold its arguments' values, each with the argument.
    lists: dict[str, str] = {}
    #: All that an argument may be, where that is Seneschal's to say. Any other `string` that no
    #: list fills holds the words that were said.
    values: dict[str, tuple[str, ...]] = {}
    #: See `Command.passes`.
    passes: bool = False
    #: It ends a sound: "stop" reaches this before anything that merely plays, and every sound
    #: that one request can end.
    silences: bool = False
    #: Nothing is likely to follow it, or what plays would be heard instead: once it is done, the
    #: satellite does not listen for more (`AssistantWait`).
    ends: bool = False


class Fact(Message):
    """What a fact of a reply holds."""

    type: FactKind
    description: str
    example: FactValue
    optional: bool = False
    #: Its words may hold amounts, times and temperatures as a display shows them, such as
    #: "1 ½ tbsp": Seneschal has them said in full.
    amounts: bool = False


class Reply(Message):
    """Something any display may answer, which each of Seneschal's characters says in words of
    their own: a result may name its key without declaring it. A character without words for it
    says its line."""

    key: str = Field(pattern=OUTCOME)
    description: str
    facts: dict[str, Fact] = {}
    lines: dict[str, str]
    #: See `Action.ends`.
    ends: bool = False


class _Common(Message):
    actions: tuple[Action, ...]
    replies: tuple[Reply, ...]


_common = _Common.model_validate_json((resources.files(__name__) / "common.json").read_bytes())
#: What any display may offer and answer, by ID and key: `common.json`, for clients in any language.
ACTIONS: Mapping[str, Action] = {action.id: action for action in _common.actions}
REPLIES: Mapping[str, Reply] = {reply.key: reply for reply in _common.replies}


class CommandOutcome(Message):
    """An outcome of the client's own that a command's result may carry: its key in the characters'
    response packs (`OUTCOME`), its facts' types, and a neutral line per locale that the character
    says when its pack has no line for the key (`{fact}` for a fact). The core adds `display`, the
    client's name, and `room`, its room when known. `REPLIES` need no declaring."""

    key: str = Field(pattern=OUTCOME, max_length=64)
    facts: dict[str, FactKind] = Field(default={}, max_length=16)
    lines: dict[str, str] = Field(default={}, max_length=16)

    @field_validator("facts")
    @classmethod
    def _facts(cls, v: dict[str, str]) -> dict[str, str]:
        _keys(v, LIST, "fact")
        taken = sorted(CORE_FACTS & v.keys())
        if taken:
            raise ValueError(f"the core gives {', '.join(taken)} itself")
        return v

    @field_validator("lines")
    @classmethod
    def _lines(cls, v: dict[str, str]) -> dict[str, str]:
        _keys(v, LOCALE, "locale")
        if any(len(line) > 500 for line in v.values()):
            raise ValueError("a line is at most 500 characters")
        return v


#: What Seneschal says of an action of its own, and a client does not.
_DEFINED = {"arguments", "sentences", "description", "passes"}


class Command(Message):
    """A voice command the client offers (design 12), which Seneschal makes a tool. It is one of
    `ACTIONS`, by its ID alone: its words, its arguments and all else of it are then Seneschal's.
    Or it is the client's own, with sentences in hassil's template syntax to match it by: a
    `{name}` in one is one of the client's lists, filled by `lists.update`: see [ClientList]."""

    id: str = Field(pattern=COMMAND, max_length=64)
    arguments: dict[str, str] = Field(default={}, max_length=16)
    #: Sentence templates by locale.
    sentences: dict[str, tuple[str, ...]] = Field(default={}, max_length=16)
    outcomes: tuple[CommandOutcome, ...] = Field(default=(), max_length=16)
    #: What it does, for the panel.
    description: str = Field(default="", max_length=200)
    #: True when its words may be meant for something else, such as "stop" or "next". While the
    #: command is not available or the client has gone, the request then goes on to whatever else
    #: could answer it, and why it is not available is said only if nothing does.
    passes: bool = False
    #: The command needs to know who asked, such as to open that person's own app. The core then
    #: says so in `Invoke.person`, if its administrator allows it for this client.
    person: bool = False

    @model_validator(mode="before")
    @classmethod
    def _action(cls, data: Any) -> Any:
        """One of `ACTIONS` as Seneschal defines it: a client says no more of it than its ID,
        outcomes of its own and `person`."""
        if not isinstance(data, Mapping):
            return data
        given = cast("Mapping[str, Any]", data)
        id_ = given.get("id")
        if not isinstance(id_, str) or not id_.startswith(OURS):
            return given
        action = ACTIONS.get(id_)
        if action is None:
            raise ValueError(
                f"{id_} is none of Seneschal's actions: an ID of your own cannot begin "
                f"with {OURS!r}"
            )
        if said := sorted(k for k in _DEFINED if given.get(k)):
            raise ValueError(f"{id_} is Seneschal's, with its {', '.join(said)}: leave those out")
        return {**given, **action.model_dump(include=_DEFINED), "sentences": {}}

    @model_serializer(mode="wrap")
    def _declared(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        """As a client declares it."""
        written: dict[str, Any] = handler(self)
        if self.id in ACTIONS:
            return {k: v for k, v in written.items() if k not in _DEFINED}
        return written

    @field_validator("arguments")
    @classmethod
    def _arguments(cls, v: dict[str, str]) -> dict[str, str]:
        return _argument_types(v)

    @field_validator("sentences")
    @classmethod
    def _sentences(cls, v: dict[str, tuple[str, ...]]) -> dict[str, tuple[str, ...]]:
        _keys(v, LOCALE, "locale")
        for templates in v.values():
            if len(templates) > MAX_SENTENCES:
                raise ValueError(f"at most {MAX_SENTENCES} sentences per locale")
            if any(not t.strip() or len(t) > 300 for t in templates):
                raise ValueError("a sentence is 1 to 300 characters")
            if any(_ITEM_AS.search(t) for t in templates):
                raise ValueError(f"{{{ITEMS}}} fills the argument {ITEMS!r} and no other")
        return v

    @field_validator("outcomes")
    @classmethod
    def _outcomes(cls, v: tuple[CommandOutcome, ...]) -> tuple[CommandOutcome, ...]:
        if ours := sorted(o.key for o in v if o.key.startswith(OURS)):
            raise ValueError(
                f"{', '.join(ours)}: a reply of Seneschal's is named in a result, not declared"
            )
        return v


class CommandsUpdate(Message):
    """`commands.update`: commands added or changed, and IDs removed; with `replace`, the
    commands are the whole set. The first after `hello` declares them."""

    seq: int = Field(ge=0)
    commands: tuple[Command, ...] = Field(default=(), max_length=MAX_COMMANDS)
    removed: tuple[str, ...] = Field(default=(), max_length=MAX_COMMANDS)
    replace: bool = False


def _checked_facts(facts: dict[str, FactValue]) -> dict[str, FactValue]:
    if any(isinstance(v, tuple) and len(v) > MAX_FACT_ITEMS for v in facts.values()):
        raise ValueError(f"a list has at most {MAX_FACT_ITEMS} items")
    return facts


class Said(Message):
    """One of `REPLIES`, or an outcome one of the client's commands declared, with its facts."""

    outcome: str = Field(pattern=OUTCOME, max_length=64)
    facts: dict[str, FactValue] = Field(default={}, max_length=16)

    @field_validator("facts")
    @classmethod
    def _facts(cls, v: dict[str, FactValue]) -> dict[str, FactValue]:
        return _checked_facts(v)


class Availability(Message):
    """`commands.availability`: the commands not available on the screen now. Each is in
    `outcomes`, with what the character answers in their own words, or in `unavailable`, with the
    client's reason by locale, or in both: the reason is then for a character with no words for the
    outcome. Replaces the previous set."""

    seq: int = Field(ge=0)
    unavailable: dict[str, dict[str, str]] = Field(default={}, max_length=MAX_COMMANDS)
    outcomes: dict[str, Said] = Field(default={}, max_length=MAX_COMMANDS)

    @field_validator("unavailable")
    @classmethod
    def _reasons(cls, v: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
        for reasons in v.values():
            _keys(reasons, LOCALE, "locale")
            if len(reasons) > 16 or any(len(r) > 300 for r in reasons.values()):
                raise ValueError("at most 16 reasons of 300 characters")
        return v


def _names(v: tuple[str, ...]) -> tuple[str, ...]:
    if any(not n.strip() or len(n) > 100 for n in v):
        raise ValueError("a name is 1 to 100 characters")
    return v


#: The ways people say one thing, the first of which the character says. Accents, punctuation,
#: what is in brackets and how numbers are written do not matter.
Names = Annotated[tuple[str, ...], Field(max_length=8), AfterValidator(_names)]


class ListValue(Message):
    """One value of a list: what the command receives, and the ways people say it."""

    value: str = Field(min_length=1, max_length=200)
    names: Names = Field(min_length=1)


class ClientList(Message):
    """A list's values. Those of the list `ITEMS` are what is on the screen to choose from, in
    the order shown. A wildcard list takes any words instead, and needs a free-speech upstream STT
    (design 7.1); `ITEMS` cannot be one."""

    values: tuple[ListValue, ...] = Field(default=(), max_length=MAX_LIST_VALUES)
    wildcard: bool = False


class ListsUpdate(Message):
    """`lists.update`: lists replaced; lists not named keep their values. With nothing on the
    screen to choose from, `ITEMS` is sent empty."""

    seq: int = Field(ge=0)
    lists: dict[str, ClientList] = Field(default={}, max_length=MAX_LISTS)

    @field_validator("lists")
    @classmethod
    def _names(cls, v: dict[str, ClientList]) -> dict[str, ClientList]:
        _keys(v, LIST, "list")
        if ITEMS in v and v[ITEMS].wildcard:
            raise ValueError(f"{ITEMS!r} is what is on the screen: it cannot take any words")
        return v


class ContextUpdate(Message):
    """`context.update`: what is on screen now, as argument values: a command's argument left
    out of a request is taken from here ("close that"). Replaces the previous context."""

    seq: int = Field(ge=0)
    values: dict[str, Value] = Field(default={}, max_length=32)


class Offer(Message):
    """An action the client has ready, such as a recipe step's timer. With several open, its names
    and duration tell it apart: "start the pasta timer", "start the twelve minute timer"."""

    id: str = Field(min_length=1, max_length=64)
    kind: str = Field(pattern=COMMAND, max_length=64)
    names: Names = ()
    #: How long it lasts, in seconds.
    duration: float | None = Field(default=None, gt=0, le=31 * 86400)


class OffersUpdate(Message):
    """`offers.update`: the offers open now, oldest first. Replaces the previous set."""

    seq: int = Field(ge=0)
    offers: tuple[Offer, ...] = Field(default=(), max_length=16)


class Invoke(Message):
    """`command.invoke`, from the core: run a command with these arguments."""

    command: str
    arguments: dict[str, Value] = {}
    #: Who asked, for a command that declared `person`; None when nobody is known or the
    #: administrator has not allowed it. It comes from a voice or from what someone said, so it
    #: proves nothing: never a reason to allow what the client would otherwise refuse.
    person: Named | None = None


class People(Message):
    """The core's answer to `people.list`, and at `PEOPLE_PATH`: the people it knows, so that the
    client's own settings can say which of its people each one is. `NOT_ALLOWED` unless the
    administrator lets this client be told who asked."""

    people: tuple[Named, ...] = ()


class AcceptOffer(Message):
    """`offer.accept`, from the core: carry out an open offer."""

    id: str


class CommandResult(Message):
    """A client's answer to `command.invoke` or `offer.accept`:

    - `done`, with one of `REPLIES` or an outcome it declared, and its facts;
    - `shown`, with nothing to say;
    - `refused`, with such an outcome (`core.recipe.none_open`), its reason by locale, or both: the
      reason is then for a character with no words for the outcome. The request goes no further;
    - `passed`, when the request was not for it after all, such as "stop" with nothing playing: it
      goes on to whatever else could answer it, and the outcome or reason, if the client gives
      one, is said only if nothing does;
    - `ask`, when several things fit: the character asks which of `choices` is meant, and the core
      invokes the command again with the value of the one chosen as `argument`. An offer cannot ask.

    An offer's result may name one of `REPLIES`, or an outcome declared on any of the client's
    commands."""

    status: Literal["done", "shown", "refused", "passed", "ask"]
    outcome: str | None = Field(default=None, pattern=COMMAND, max_length=64)
    facts: dict[str, FactValue] = Field(default={}, max_length=16)
    reason: dict[str, str] = Field(default={}, max_length=16)
    #: With `ask`: the command's `string` argument that the answer gives.
    argument: str | None = Field(default=None, pattern=LIST)
    #: With `ask`: what may be meant, in the order shown. A person may answer with any of a
    #: choice's names or its position; the first name is the one the character says.
    choices: tuple[ListValue, ...] = Field(default=(), max_length=MAX_CHOICES)
    #: With `ask`: whether the choices are on the screen, in this order. The character reads out all
    #: of those that are not, and only a few of those that are.
    on_screen: bool = True

    @field_validator("facts")
    @classmethod
    def _facts(cls, v: dict[str, FactValue]) -> dict[str, FactValue]:
        return _checked_facts(v)

    @field_validator("reason")
    @classmethod
    def _reason(cls, v: dict[str, str]) -> dict[str, str]:
        _keys(v, LOCALE, "locale")
        if any(len(r) > 300 for r in v.values()):
            raise ValueError("a reason is at most 300 characters")
        return v

    @model_validator(mode="after")
    def _question(self) -> CommandResult:
        if self.status == "ask" and (
            self.argument is None or len({c.value for c in self.choices}) < 2
        ):
            raise ValueError("a question names an argument and at least two choices")
        return self


class CharacterInfo(Message):
    """`assistant.character`, from the core to avatar and captions clients: the character answering
    where the client is. Sent as a request arrives and with its answer, before something else that
    the character says there, again when that character changes, and to a client that connects or
    is moved."""

    id: str
    name: str
    #: The character's accent colour, `#rrggbb`, if it has one.
    accent: str | None = None
    #: The path of the character's portrait on the core, a WebP image fetched over HTTPS with
    #: the client's token; it changes when the portrait does. None when it has none.
    portrait: str | None = None
    #: The same for its other pictures, by name: those of `STATES`, and moods, which
    #: `assistant.state` names. Most characters have few or none. Only for avatar clients.
    portraits: dict[str, str] = Field(default_factory=dict[str, str])


class NoCharacter(Message):
    """`assistant.no_character`, from the core to avatar and captions clients: the character last
    shown no longer exists, or the client is somewhere else now, where none has answered yet. The
    client shows none until the next `assistant.character`."""


class AssistantState(Message):
    """`assistant.state`, from the core to avatar, captions and media clients: what the assistant
    is doing where the client is. `speaking` starts when the satellite starts its reply, plus the
    client's offset."""

    state: State
    #: The mood of what is being said, for avatar clients: one of the character's `portraits`.
    #: None when it has none, and in every other state.
    mood: str | None = None


class AssistantHeard(Message):
    """`assistant.heard`, from the core to captions clients: what someone just said where the client
    is, as it was understood. An `assistant.reply` of the same `turn` always follows."""

    #: Says which reply is to which request; it means nothing else.
    turn: int
    text: str


class AssistantReply(Message):
    """`assistant.reply`, from the core to captions clients: what the character is about to say,
    sent as soon as that is known. `text` is empty when it says nothing: there is then nothing to
    show, nor any longer of what was heard."""

    turn: int
    text: str
    #: Whether the satellite listens again afterwards: for the answer to a question, or in case
    #: there is more.
    listening: bool = False


class AssistantWait(Message):
    """`assistant.wait`, from the core to the client whose own satellite is about to listen in case
    there is more, if it said that it `ends_listening`. When nobody has begun to speak this long
    after the satellite began to listen, the client ends that. Not sent with a question, whose
    answer may take as long as the satellite allows."""

    seconds: float = Field(gt=0, le=60)


#: The days that something repeats on.
Day = Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
#: A time at home, without a zone: the household's, which `RemindersComing.zone` names.
HOME_TIME = r"^\d{4}-\d\d-\d\dT\d\d:\d\d$"


def _home_time(v: str) -> str:
    datetime.fromisoformat(v)  # raises ValueError for a day or a time that there is not
    return v


type HomeTime = Annotated[str, Field(pattern=HOME_TIME), AfterValidator(_home_time)]
#: How much of what is coming a client is sent.
MAX_COMING = 200


class DueReminder(Message):
    """A reminder whose time has come, and that nobody has answered."""

    #: The same after the client or the core was started again. Of one that repeats, each time has
    #: its own.
    id: str
    text: str
    #: When it was for, as ISO 8601 with an offset. That may be hours ago, when Seneschal or Home
    #: Assistant was not running then.
    at: str
    #: Whom it is for; None when nobody was named.
    person: str | None = None
    #: The rooms it is for; none is the whole home.
    rooms: tuple[Named, ...] = ()
    #: Whether a satellite says it where the client is. When none does, the client makes a sound for
    #: it, once, unless it is `quiet`.
    aloud: bool = False
    #: Whether it is a quiet time where the client is: show it, but light nothing up and make no
    #: sound.
    quiet: bool = False
    #: Whether nobody answered it for a while. It is then something to be found later, no longer
    #: something to answer now.
    missed: bool = False


class RemindersDue(Message):
    """`reminders.due`, from the core to a client that can show `reminders`: those that are due
    where it is, the oldest first, and the IDs of those that somebody answered or put off, here,
    elsewhere or by voice. Sent when it connects and again after each change. The client shows what
    it has not shown, and takes away what was answered. One that it shows and that is in neither
    stays, as after a restart of the core."""

    reminders: tuple[DueReminder, ...] = ()
    answered: tuple[str, ...] = ()


class ComingReminder(Message):
    """An alarm, a reminder or a request for later that is set. Of one that repeats, its next
    time."""

    #: What a request about it names. It changes when the time does.
    id: str
    #: `request`: a character does what the text asks for then. Others may follow: a client leaves
    #: out what it does not know.
    kind: Literal["alarm", "reminder", "request"]
    #: What it says or asks for, or what the alarm is called; empty for an alarm without a name.
    text: str = ""
    #: The name of the character that carries out a request.
    character: str | None = None
    #: When it is next, as ISO 8601 with an offset.
    at: str
    person: str | None = None
    #: The rooms it is for; none is the whole home.
    rooms: tuple[Named, ...] = ()
    #: Whether there are more after this one, and on which days, where it is by days of the week.
    #: Others, such as each month, can be made in Home Assistant only.
    repeats: bool = False
    days: tuple[Day, ...] = ()


class ReminderRoom(Named):
    """A room that something can be set for."""

    #: Whether an alarm can ring there: that needs a satellite.
    alarms: bool = False


class RemindersComing(Message):
    """`reminders.coming`, from the core to a client that can show `reminders`: every alarm,
    reminder and request for later that is set at home, the soonest first, at most `MAX_COMING`.
    Sent when it connects and again after each change."""

    #: `ok`; `away` while Home Assistant or its calendar cannot be read: the client keeps what it
    #: had, as out of date, and nothing can be changed; `not_set_up` when no calendar was chosen,
    #: and `not_allowed` when the administrator keeps them off this client, which then shows
    #: nothing of this.
    state: Literal["ok", "away", "not_set_up", "not_allowed"]
    #: Whether the administrator lets them be answered, added, changed and cancelled there.
    changeable: bool = False
    #: The household's time zone, by its IANA name.
    zone: str = "UTC"
    reminders: tuple[ComingReminder, ...] = ()
    #: The rooms that something can be set for.
    rooms: tuple[ReminderRoom, ...] = ()


class ReminderAnswer(Message):
    """`reminders.answer`, from a client: somebody saw to a reminder that is due, or puts it off."""

    id: str = Field(min_length=1, max_length=64)
    #: Put it off, for this long; None: as long as the administrator chose.
    later: bool = False
    minutes: int | None = Field(default=None, ge=1, le=1440)


class ReminderAdd(Message):
    """`reminders.add`, from a client: set one."""

    kind: Literal["alarm", "reminder"]
    #: What a reminder says, which it needs; an alarm may have a name.
    text: str = Field(default="", max_length=200)
    #: When it is first. With `days` it is on the first of those from then on.
    at: HomeTime
    days: tuple[Day, ...] = Field(default=(), max_length=7)
    #: The rooms' IDs; none is the whole home.
    rooms: tuple[str, ...] = Field(default=(), max_length=100)
    #: Whom a reminder is for: the name of somebody Seneschal knows.
    person: str | None = Field(default=None, max_length=100)


class ReminderChange(Message):
    """`reminders.change`, from a client: what one that is coming is to be instead, whole. A request
    stays with its character, and is for no person."""

    id: str = Field(min_length=1, max_length=64)
    #: Of one that repeats, whether every one from this on changes, or only this one.
    every: bool = False
    text: str = Field(default="", max_length=200)
    at: HomeTime
    #: None: as they are, which is the only way for one that repeats otherwise than by days of the
    #: week. A single one of those that repeat has no days.
    days: tuple[Day, ...] | None = Field(default=None, max_length=7)
    rooms: tuple[str, ...] = Field(default=(), max_length=100)
    person: str | None = Field(default=None, max_length=100)


class ReminderCancel(Message):
    """`reminders.cancel`, from a client: take one that is coming away."""

    id: str = Field(min_length=1, max_length=64)
    #: Of one that repeats, whether every one from this on goes, or only this one.
    every: bool = False


class ReminderResult(Message):
    """The core's answer to a request about alarms and reminders: whether it was done, and why not.
    What is due and coming follows as it then is. A client that may not ask gets the error
    `NOT_ALLOWED`."""

    done: bool = True
    #: `gone`: there is no such one any more; `past`: that time is over; `no_text`: a reminder
    #: needs something to say; `no_room`: there is no such room, or nothing in it that could ring or
    #: say it; `no_person`: Seneschal knows nobody of that name; `away`: the calendar cannot be
    #: reached or did not take it; `not_understood`: nothing would understand a request that way, or
    #: its character may not do that.
    reason: (
        Literal["gone", "past", "no_text", "no_room", "no_person", "away", "not_understood"] | None
    ) = None


class RpcError(Message):
    code: int
    message: str = Field(max_length=1000)
    #: What a program needs of the reason: `protocols`, the versions the core speaks, with
    #: `VERSION_MISMATCH`.
    data: dict[str, Any] | None = None


class Envelope(Message):
    """One JSON-RPC 2.0 message: a request (method and id), a notification (method, no id), or
    a response (id with result or error)."""

    jsonrpc: Literal["2.0"]
    id: int | None = None
    method: str | None = Field(default=None, max_length=64)
    params: dict[str, Any] | None = None
    result: dict[str, Any] | None = None
    error: RpcError | None = None


class SurfaceError(ValueError):
    """A frame that does not follow the Surface API."""


def agree(theirs: Iterable[str], ours: Iterable[str] = PROTOCOLS) -> str | None:
    """The version two sides speaking these versions use, or None: during 0.x, one both name;
    from 1.0, the highest major both speak, at the lower of its two minors (ADR-019)."""

    def parts(versions: Iterable[str]) -> list[tuple[int, int]]:
        split = (v.split(".") for v in versions)
        return [(int(major), int(minor)) for major, minor in split]

    common = [
        (major, min(minor, our_minor))
        for major, minor in parts(theirs)
        for our_major, our_minor in parts(ours)
        if major == our_major and (major > 0 or minor == our_minor)
    ]
    return "{}.{}".format(*max(common)) if common else None


def parse(text: str) -> Envelope:
    try:
        return Envelope.model_validate_json(text)
    except ValidationError as err:
        raise SurfaceError(f"not a JSON-RPC 2.0 message: {err.errors()[0]['msg']}") from err


def params[M: Message](model: type[M], envelope: Envelope) -> M:
    """A message's params as `model`; raises SurfaceError if they do not fit."""
    try:
        return model.model_validate(envelope.params or {})
    except ValidationError as err:
        raise SurfaceError(f"invalid params: {err.errors()[0]['msg']}") from err


def result_of[M: Message](model: type[M], envelope: Envelope) -> M:
    try:
        return model.model_validate(envelope.result or {})
    except ValidationError as err:
        raise SurfaceError(f"invalid result: {err.errors()[0]['msg']}") from err


def _dump(message: Message | None) -> dict[str, Any] | None:
    return None if message is None else message.model_dump(mode="json")


def request(id_: int, method: str, message: Message | None = None) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": id_, "method": method, "params": _dump(message)})


def notification(method: str, message: Message | None = None) -> str:
    return json.dumps({"jsonrpc": "2.0", "method": method, "params": _dump(message)})


def result(id_: int, message: Message | None = None) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": id_, "result": _dump(message) or {}})


def error(id_: int | None, code: int, message: str, data: dict[str, Any] | None = None) -> str:
    said: dict[str, Any] = {"code": code, "message": message[:1000]}
    if data is not None:
        said["data"] = data
    return json.dumps({"jsonrpc": "2.0", "id": id_, "error": said})


#: Every message, by name, for `schema.json`.
MESSAGES: tuple[type[Message], ...] = (
    Pairing,
    Hello,
    Welcome,
    Place,
    CommandsUpdate,
    Availability,
    ListsUpdate,
    ContextUpdate,
    OffersUpdate,
    Invoke,
    People,
    AcceptOffer,
    CommandResult,
    CharacterInfo,
    NoCharacter,
    AssistantState,
    AssistantHeard,
    AssistantReply,
    AssistantWait,
    RemindersDue,
    RemindersComing,
    ReminderAnswer,
    ReminderAdd,
    ReminderChange,
    ReminderCancel,
    ReminderResult,
    Envelope,
)
