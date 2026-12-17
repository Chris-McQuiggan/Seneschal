"""Module manifests (design 4.2, ADR-003)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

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
    outcomes: tuple[str, ...] = ()
    secrets: tuple[str, ...] = ()
    network: tuple[str, ...] = ()
    ha: HaAccess = HaAccess()
    isolation: Isolation = "in_process"
    resources: str = "negligible"
    locales: tuple[str, ...] = ("en",)
    runtime_tools: bool = False
