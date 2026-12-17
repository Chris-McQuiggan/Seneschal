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

    @classmethod
    def ok(cls) -> Health:
        return cls(state="ok")

    @classmethod
    def degraded(cls, reason: str) -> Health:
        return cls(state="degraded", reason=reason)

    @classmethod
    def down(cls, reason: str) -> Health:
        return cls(state="down", reason=reason)
