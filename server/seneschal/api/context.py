"""The request context the core builds for each conversation request (design 3.3)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class PersonRef(BaseModel):
    """Who is speaking, and how the core knows (design 7.3). Context, never authorisation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    source: Literal["voice", "claimed"]


class RequestContext(BaseModel):
    """Everything a tool may know about a request. Room and person may be unknown."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    character_id: str
    language: str
    text: str
    conversation_id: str | None = None
    device_id: str | None = None
    satellite_id: str | None = None
    area_id: str | None = None
    person: PersonRef | None = None
    #: Home Assistant's time zone, for saying instants in local time.
    timezone: str = "UTC"
