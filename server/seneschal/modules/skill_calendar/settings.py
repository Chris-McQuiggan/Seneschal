"""Which calendars the skill uses, and whose they are."""

from __future__ import annotations

from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

_CALENDAR = r"^calendar\.[a-z0-9_]+$"


class Use(BaseModel):
    """Whom a calendar is for."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: The person's ID; None for one that is everyone's.
    person: str | None = Field(default=None, min_length=1, max_length=200)
    #: Whether only that person's own voice may hear what is on it.
    private: bool = False

    @model_validator(mode="after")
    def _somebodys(self) -> Self:
        if self.private and self.person is None:
            raise ValueError("only a calendar that is one person's can be private")
        return self


class CalendarSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    #: By the calendar's entity ID. None is used until it is chosen.
    calendars: dict[Annotated[str, Field(pattern=_CALENDAR)], Use] = Field(
        default_factory=dict[str, Use],
        title="Calendars",
        description="Which calendars are used, and whom each is for.",
        json_schema_extra={"format": "module-choices-of-people"},
    )
    add_to: str | None = Field(
        default=None,
        pattern=_CALENDAR,
        title="Calendar for new things",
        description="When not set, the first of everyone's that something can be added to.",
        json_schema_extra={"format": "module-choice"},
    )
    read_at_once: int = Field(
        default=5,
        ge=1,
        le=50,
        title="Things read out at once",
        description="With more than that on, the character asks whether to go on.",
    )

    @model_validator(mode="after")
    def _used(self) -> Self:
        if self.add_to is not None and self.add_to not in self.calendars:
            raise ValueError("the calendar for new things has to be one of those that are used")
        return self
