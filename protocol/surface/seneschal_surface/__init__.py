"""The Surface API between Seneschal and display clients (design 12, ADR-009).

At 0.x until Seneschal's v1 release: a client and the core are upgraded together, and the core
refuses a client of another 0.x minor version (ADR-019). Readers ignore fields they do not know
and check the ones they do. `schema.json` beside this package is generated from these models.

A display client connects to the core's WebSocket at `PATH` on its HTTPS port, pinning the
core's certificate, with its pairing token as `Authorization: Bearer <token>`. Text frames carry
JSON-RPC 2.0. The client's first message is the `hello` request ([Hello]); the core answers
[Welcome], or an error and closes.
"""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

#: The Surface API version these messages are.
PROTOCOL = "0.1"
PATH = "/api/surface"
#: Where a character's portrait is served, over HTTPS with the client's token (design 11).
PORTRAIT_PATH = PATH + "/characters/{id}/portrait"

#: What a client can do (design 12): show things; render the assistant's presence; play media
#: it can duck while the assistant listens or speaks.
Capability = Literal["display", "avatar", "media"]

# JSON-RPC error codes: the standard ones, and the Surface API's own from -32001.
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
VERSION_MISMATCH = -32001
ALREADY_CONNECTED = -32002
#: An update over the core's limits on size or rate; the client keeps its previous vocabulary.
OVER_LIMIT = -32003

#: A client's instance name: lower case, so that it can name its tools.
INSTANCE = r"^[a-z][a-z0-9_]{0,31}$"
#: A command's ID, unique within the client: `open_recipe` or `recipes.open`.
COMMAND = r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$"
#: An outcome's key, which is the key a character's response pack words it under: one Seneschal
#: already has lines for (`timer.started`), or one of the client's own (`recipe.opened`), which
#: an administrator words on the panel's Responses page.
OUTCOME = r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$"
#: Facts the core gives every outcome from a client itself.
CORE_FACTS = frozenset({"display", "room", "display_speech"})
#: An argument's type: `string`, `integer`, `number` or `boolean`; a trailing `?` for one that
#: may be left out (and then filled from the client's context, if it reports one).
ARGUMENT = r"^(string|integer|number|boolean)\??$"
#: A list's name, as a command's sentences use it: `{recipe}`.
LIST = r"^[a-z][a-z0-9_]{0,31}$"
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

type Value = str | int | float | bool


class Message(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


class Hello(Message):
    """A client's first message: who it is, where, and what it can do."""

    #: The Surface API version the client speaks, MAJOR.MINOR.
    protocol: str = Field(pattern=r"^\d+\.\d+$")
    #: The client's own name for this instance; its tools are named after it.
    instance: str = Field(pattern=INSTANCE)
    #: A name for people, such as "Kitchen display".
    name: str = Field(min_length=1, max_length=64)
    #: The Home Assistant satellite device that is this display's own, if any (design 10.2).
    satellite_device_id: str | None = Field(default=None, max_length=128)
    #: The Home Assistant area the client is in, when it has no satellite of its own.
    area_id: str | None = Field(default=None, max_length=128)
    capabilities: tuple[Capability, ...] = Field(default=(), max_length=3)
    #: The client's software, for the panel: never needed to talk to it.
    software: str = Field(default="", max_length=100)


class Welcome(Message):
    """The core's answer to [Hello]."""

    protocol: str
    #: The core's version.
    core: str


def _keys(names: dict[str, Any], pattern: str, what: str) -> None:
    for name in names:
        if not re.fullmatch(pattern, name):
            raise ValueError(f"{what} {name!r} does not match {pattern}")


class CommandOutcome(Message):
    """An outcome a command's result may carry: its key in the characters' response packs
    (`OUTCOME`), its facts' types, and a neutral line per locale that the character says when
    its pack has no line for the key (`{fact}` for a fact). A `duration` fact is sent in seconds.
    The core adds `display`, the client's name, and `room`, its room when known."""

    key: str = Field(pattern=OUTCOME, max_length=64)
    facts: dict[str, Literal["text", "count", "number", "duration"]] = Field(
        default={}, max_length=16
    )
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


class Command(Message):
    """A voice command the client offers (design 12): Seneschal makes it a tool, and its
    sentences, in hassil's template syntax, match it. A `{name}` in a sentence is one of the
    client's lists, filled by `lists.update`."""

    id: str = Field(pattern=COMMAND, max_length=64)
    arguments: dict[str, str] = Field(default={}, max_length=16)
    #: Sentence templates by locale.
    sentences: dict[str, tuple[str, ...]] = Field(default={}, max_length=16)
    outcomes: tuple[CommandOutcome, ...] = Field(default=(), max_length=16)
    #: What it does, for the panel.
    description: str = Field(default="", max_length=200)

    @field_validator("arguments")
    @classmethod
    def _arguments(cls, v: dict[str, str]) -> dict[str, str]:
        _keys(v, LIST, "argument")
        for name, kind in v.items():
            if not re.fullmatch(ARGUMENT, kind):
                raise ValueError(f"argument {name!r}: {kind!r} does not match {ARGUMENT}")
        if "display" in v:
            raise ValueError("the argument name 'display' is Seneschal's")
        return v

    @field_validator("sentences")
    @classmethod
    def _sentences(cls, v: dict[str, tuple[str, ...]]) -> dict[str, tuple[str, ...]]:
        _keys(v, LOCALE, "locale")
        for templates in v.values():
            if len(templates) > MAX_SENTENCES:
                raise ValueError(f"at most {MAX_SENTENCES} sentences per locale")
            if any(not t.strip() or len(t) > 300 for t in templates):
                raise ValueError("a sentence is 1 to 300 characters")
        return v


class CommandsUpdate(Message):
    """`commands.update`: commands added or changed, and IDs removed; with `replace`, the
    commands are the whole set. The first after `hello` declares them."""

    seq: int = Field(ge=0)
    commands: tuple[Command, ...] = Field(default=(), max_length=MAX_COMMANDS)
    removed: tuple[str, ...] = Field(default=(), max_length=MAX_COMMANDS)
    replace: bool = False


class Availability(Message):
    """`commands.availability`: the commands not available on the screen now, each with the
    client's reason by locale. Replaces the previous set."""

    seq: int = Field(ge=0)
    unavailable: dict[str, dict[str, str]] = Field(default={}, max_length=MAX_COMMANDS)

    @field_validator("unavailable")
    @classmethod
    def _reasons(cls, v: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
        for reasons in v.values():
            _keys(reasons, LOCALE, "locale")
            if len(reasons) > 16 or any(len(r) > 300 for r in reasons.values()):
                raise ValueError("at most 16 reasons of 300 characters")
        return v


class ListValue(Message):
    """One value of a list: what the command receives, and the ways people say it."""

    value: str = Field(min_length=1, max_length=200)
    names: tuple[str, ...] = Field(min_length=1, max_length=8)

    @field_validator("names")
    @classmethod
    def _spoken(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        if any(not n.strip() or len(n) > 100 for n in v):
            raise ValueError("a name is 1 to 100 characters")
        return v


class ClientList(Message):
    """A list's values in the order shown, so that "the second one" is the second. A wildcard
    list takes any words instead, and needs a free-speech upstream STT (design 7.1)."""

    values: tuple[ListValue, ...] = Field(default=(), max_length=MAX_LIST_VALUES)
    wildcard: bool = False


class ListsUpdate(Message):
    """`lists.update`: lists replaced; lists not named keep their values."""

    seq: int = Field(ge=0)
    lists: dict[str, ClientList] = Field(default={}, max_length=MAX_LISTS)

    @field_validator("lists")
    @classmethod
    def _names(cls, v: dict[str, ClientList]) -> dict[str, ClientList]:
        _keys(v, LIST, "list")
        return v


class ContextUpdate(Message):
    """`context.update`: what is on screen now, as argument values: a command's argument left
    out of a request is taken from here ("close that"). Replaces the previous context."""

    seq: int = Field(ge=0)
    values: dict[str, Value] = Field(default={}, max_length=32)


class Offer(Message):
    """An action the client has ready, such as a recipe step's timer."""

    id: str = Field(min_length=1, max_length=64)
    kind: str = Field(pattern=COMMAND, max_length=64)


class OffersUpdate(Message):
    """`offers.update`: the offers open now, oldest first. Replaces the previous set."""

    seq: int = Field(ge=0)
    offers: tuple[Offer, ...] = Field(default=(), max_length=16)


class Invoke(Message):
    """`command.invoke`, from the core: run a command with these arguments."""

    command: str
    arguments: dict[str, Value] = {}


class AcceptOffer(Message):
    """`offer.accept`, from the core: carry out an open offer."""

    id: str


class CommandResult(Message):
    """A client's answer to `command.invoke` or `offer.accept`: done, with an outcome it
    declared and its facts; shown, with nothing to say; or refused, with its reason by locale.
    An offer's result may name an outcome declared on any of the client's commands."""

    status: Literal["done", "shown", "refused"]
    outcome: str | None = Field(default=None, pattern=COMMAND, max_length=64)
    facts: dict[str, Value] = Field(default={}, max_length=16)
    reason: dict[str, str] = Field(default={}, max_length=16)

    @field_validator("reason")
    @classmethod
    def _reason(cls, v: dict[str, str]) -> dict[str, str]:
        _keys(v, LOCALE, "locale")
        if any(len(r) > 300 for r in v.values()):
            raise ValueError("a reason is at most 300 characters")
        return v


class CharacterInfo(Message):
    """`assistant.character`, from the core to avatar clients: the character answering on the
    client's satellite. Sent with each answer, again when that character changes, and to a client
    that connects."""

    id: str
    name: str
    #: The character's accent colour, `#rrggbb`, if it has one.
    accent: str | None = None
    #: The path of the character's portrait on the core, a WebP image fetched over HTTPS with
    #: the client's token; it changes when the portrait does. None when it has none.
    portrait: str | None = None


class NoCharacter(Message):
    """`assistant.no_character`, from the core to avatar clients: the character last shown for the
    client's satellite no longer exists. The client shows none until the next
    `assistant.character`."""


class AssistantState(Message):
    """`assistant.state`, from the core to avatar and media clients: what the assistant on the
    client's satellite is doing. `speaking` starts when the satellite starts its reply, plus the
    client's offset."""

    state: Literal["idle", "listening", "thinking", "speaking"]


class RpcError(Message):
    code: int
    message: str = Field(max_length=1000)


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


def compatible(theirs: str, ours: str = PROTOCOL) -> bool:
    """Whether two Surface API versions can talk: during 0.x, the same minor version; from 1.0,
    the same major version (ADR-019)."""
    a, b = theirs.split("."), ours.split(".")
    return a == b if b[0] == "0" else a[0] == b[0]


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


def error(id_: int | None, code: int, message: str) -> str:
    return json.dumps(
        {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message[:1000]}}
    )


#: Every message, by name, for `schema.json`.
MESSAGES: tuple[type[Message], ...] = (
    Hello,
    Welcome,
    CommandsUpdate,
    Availability,
    ListsUpdate,
    ContextUpdate,
    OffersUpdate,
    Invoke,
    AcceptOffer,
    CommandResult,
    CharacterInfo,
    NoCharacter,
    AssistantState,
    Envelope,
)
