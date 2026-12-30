"""Module manifests (design 4.2, ADR-003)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from seneschal.api.outcome import Fact

#: The module API version this core offers. Internal (0) until third-party modules are
#: supported (ADR-019).
MODULE_API_VERSION = 0

Kind = Literal[
    "stt", "tts", "speaker_id", "intent", "responder", "skill", "surface", "llm", "trainer"
]
Isolation = Literal["in_process", "companion"]
PersonNeed = Literal["none", "any", "voice"]

_ID = r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$"


class ToolSpec(BaseModel):
    """A tool a skill offers: its ID, its argument schema and the outcomes it may return."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=_ID)
    arguments: dict[str, object] = Field(default_factory=dict[str, object])
    outcomes: tuple[str, ...] = ()
    person: PersonNeed = "none"
    #: What the tool does, for the admin panel (a character's permissions).
    description: str = ""
    #: True when running the tool only reads: it changes nothing in the home or in Seneschal, so
    #: the pack editor may run it to fetch real facts for an outcome it returns.
    read_only: bool = False
    #: True for a tool whose sentences are tried only when neither the other tools nor Home
    #: Assistant understood a request, so that they never take over what someone set up there.
    last_resort: bool = False
    #: True for a tool that passes on what is not for it (`Outcome.yields`), so that others may
    #: have the same sentences: two displays' "go home".
    shared: bool = False
    #: True for a tool that ends a sound, such as an alarm's. One request reaches every one of these
    #: that it matches, before any other tool: one "stop" ends the timer and the doorbell, and only
    #: with neither sounding is it for the music. A tool with nothing to end passes the request on
    #: (`Outcome.yields`), or declines it.
    silences: bool = False
    #: True for a tool that has Home Assistant do what is asked, in words that it has
    #: (`ModuleHost.delegate`). A request that an administrator wrote a sentence for there goes to
    #: it as it was said instead.
    delegates: bool = False
    #: True for a tool for emergencies: a character's permissions, what tools need of a person,
    #: and a question waiting for its answer never keep it from running.
    always: bool = False
    #: The arguments that are one thing however many requests they sound like, such as somebody's
    #: message or a sum. All that the tool takes belongs to them: "tell everyone that dinner is
    #: ready and to wash their hands" is one request.
    verbatim: tuple[str, ...] = ()

    @property
    def anyones(self) -> bool:
        """Whether neither a character's permissions nor what tools need of a person keep it from
        running: anyone may call for help, and end a sound."""
        return self.always or self.silences


FactType = Literal[
    "text",
    "count",
    "number",
    "duration",
    "instant",
    "date",
    "room",
    "list",
    "agenda",
    "timers",
    "weather",
]


class FactSpec(BaseModel):
    """A fact an outcome carries: its type, whether it may be missing, and an example for the
    pack editor's preview (design 6.2); without one the editor makes one up by type."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    type: FactType
    optional: bool = False
    example: Fact | None = None
    description: str = ""


class OutcomeSpec(BaseModel):
    """An outcome a module may produce, with its fact schema (design 4.2, 6.1). A key ending in
    `.*` stands for a family, such as `core.ha.error.*`, whose lines go on the parent key.
    IDs of Seneschal's own begin with `core.`; a module from anyone else begins its keys with its
    own name."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    key: str = Field(pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+(\.\*)?$")
    facts: dict[str, FactSpec] = Field(default_factory=dict[str, FactSpec])
    description: str = ""


class HaAccess(BaseModel):
    """Home Assistant domains, actions and WebSocket commands a module may use."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    domains: tuple[str, ...] = ()
    actions: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()


class Manifest(BaseModel):
    """What a module declares without being started."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=_ID)
    version: str
    api: int = Field(ge=0)
    kinds: tuple[Kind, ...] = Field(min_length=1)
    tools: tuple[ToolSpec, ...] = ()
    outcomes: tuple[OutcomeSpec, ...] = ()
    secrets: tuple[str, ...] = ()
    network: tuple[str, ...] = ()
    ha: HaAccess = HaAccess()
    isolation: Isolation = "in_process"
    resources: str = "negligible"
    locales: tuple[str, ...] = ("en",)
    runtime_tools: bool = False
    #: True for a module the administrator switches on, as for one that needs something few
    #: homes have.
    off_by_default: bool = False
