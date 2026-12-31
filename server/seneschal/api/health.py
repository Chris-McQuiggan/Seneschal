"""Health that every module reports (design 14)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

HealthState = Literal["ok", "degraded", "down"]


class Health(BaseModel):
    """A module's or a connection's health, with a reason the admin panel can show."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    state: HealthState
    reason: str = ""
    #: It has never been set up, rather than having stopped working.
    needs_setup: bool = False
    #: The part it waits for, by its name in the health summary: that one is what to look at.
    because: str = ""

    @classmethod
    def ok(cls) -> Health:
        return cls(state="ok")

    @classmethod
    def not_set_up(cls, reason: str, state: HealthState = "down") -> Health:
        return cls(state=state, reason=reason, needs_setup=True)

    @classmethod
    def without_home_assistant(cls) -> Health:
        """Down for as long as Home Assistant cannot be reached."""
        return cls(state="down", reason="Home Assistant unreachable", because="home_assistant")

    @classmethod
    def degraded(cls, reason: str) -> Health:
        return cls(state="degraded", reason=reason)

    @classmethod
    def down(cls, reason: str) -> Health:
        return cls(state="down", reason=reason)
