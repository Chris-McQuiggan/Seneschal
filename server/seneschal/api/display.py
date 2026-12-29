"""Display clients, as modules see them (design 12, ADR-009).

The core speaks the Surface API (`seneschal_surface`); a module sees each connected client's
declarations and asks it to act through these protocols, never through the connection itself.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict
from seneschal_surface import (
    ACTIONS,
    ITEMS,
    REPLIES,
    AssistantHeard,
    AssistantReply,
    AssistantState,
    AssistantWait,
    Capability,
    CharacterInfo,
    ClientList,
    Command,
    CommandOutcome,
    CommandResult,
    FactValue,
    ListValue,
    Message,
    Named,
    NoCharacter,
    Offer,
    Said,
    Value,
)

from seneschal.api.manifest import OutcomeSpec, ToolSpec


class DisplayUnavailable(Exception):
    """The display client is not connected, or did not answer."""


class DisplayClient(Protocol):
    """One display client: connected, or gone for less than the core's grace period."""

    @property
    def instance(self) -> str: ...

    @property
    def name(self) -> str:
        """What people call it, as the administrator set it."""
        ...

    @property
    def namespace(self) -> str | None:
        """What the client's own outcome keys begin with; None when it has none."""
        ...

    @property
    def satellite_device_id(self) -> str | None: ...

    @property
    def area_id(self) -> str | None: ...

    @property
    def connected(self) -> bool: ...

    @property
    def capabilities(self) -> Sequence[Capability]: ...

    @property
    def revision(self) -> int:
        """Changes whenever the client's commands do."""
        ...

    @property
    def commands(self) -> Mapping[str, Command]: ...

    @property
    def unavailable(self) -> Mapping[str, Mapping[str, str]]:
        """Commands not available on the screen now, with the client's reason by locale."""
        ...

    @property
    def unavailable_outcomes(self) -> Mapping[str, Said]:
        """What to say for some of those instead of the reason."""
        ...

    @property
    def lists(self) -> Mapping[str, ClientList]: ...

    @property
    def context(self) -> Mapping[str, Value]: ...

    @property
    def offers(self) -> Sequence[Offer]: ...

    async def invoke(
        self, command: str, arguments: Mapping[str, Value], person: Named | None = None
    ) -> CommandResult:
        """Run a command on the client, saying who asked; raises DisplayUnavailable."""
        ...

    async def accept_offer(self, offer_id: str) -> CommandResult:
        """Carry out an open offer; raises DisplayUnavailable."""
        ...

    async def notify(self, method: str, message: Message) -> None:
        """Tell the client something; nothing happens if it has gone."""
        ...


class DisplayClients(Protocol):
    """The display clients the core knows now."""

    def clients(self) -> Sequence[DisplayClient]: ...


class SlotList(BaseModel):
    """A list a request's words are matched against at run time: spoken form to value, in
    order, or any words."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    values: tuple[tuple[str, str], ...] = ()
    wildcard: bool = False


@runtime_checkable
class RuntimeTools(Protocol):
    """A skill whose tools come and go while it runs (`Manifest.runtime_tools`). The core asks
    again whenever display clients change."""

    def runtime_tools(self) -> Sequence[ToolSpec]: ...

    def runtime_sentences(self) -> Mapping[str, Mapping[str, str]]:
        """Sentence files by source and then locale, as a module's own `sentences/` holds."""
        ...

    def runtime_lists(self) -> Mapping[str, SlotList]:
        """The lists those sentences use, by name: changed without recompiling the sentences."""
        ...

    def runtime_outcomes(self) -> Sequence[OutcomeSpec]:
        """The outcomes those tools may give, for the pack editor to offer."""
        ...


@runtime_checkable
class SlotLists(Protocol):
    """An `intent` module that takes lists at run time. Optional: without one, runtime
    sentences that use lists do not match."""

    def set_slot_lists(self, lists: Mapping[str, SlotList]) -> None: ...


__all__ = [
    "ACTIONS",
    "ITEMS",
    "REPLIES",
    "AssistantHeard",
    "AssistantReply",
    "AssistantState",
    "AssistantWait",
    "Capability",
    "CharacterInfo",
    "ClientList",
    "Command",
    "CommandOutcome",
    "CommandResult",
    "DisplayClient",
    "DisplayClients",
    "DisplayUnavailable",
    "FactValue",
    "ListValue",
    "Message",
    "Named",
    "NoCharacter",
    "Offer",
    "RuntimeTools",
    "Said",
    "SlotList",
    "SlotLists",
    "Value",
]
