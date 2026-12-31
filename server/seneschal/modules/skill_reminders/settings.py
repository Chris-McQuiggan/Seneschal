"""Which calendar holds alarms and reminders, and how they behave."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from pydantic import BaseModel, ConfigDict, Field
from whenever import Time

_TIME: Final = r"^([01]\d|2[0-3]):[0-5]\d$"


class RemindersSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    calendar: str | None = Field(
        default=None,
        pattern=r"^calendar\.[a-z0-9_]+$",
        title="Calendar",
        description="Holds the alarms and reminders. Best one of its own, as whatever is on it "
        "rings or is said aloud. Without one there are none.",
        json_schema_extra={"format": "module-choice"},
    )
    say_again: int = Field(
        default=2,
        ge=0,
        le=60,
        title="Say a reminder again after (minutes)",
        description="Once more, unless somebody answers. 0 for never.",
    )
    snooze: int = Field(
        default=9,
        ge=1,
        le=120,
        title="Put a reminder off for (minutes)",
        description='When somebody says "later" and no time.',
    )
    #: The display clients, by instance name, that are sent none of it, and those that may only show
    #: it. Set on the panel's Display clients page.
    not_shown_on: tuple[str, ...] = Field(default=(), title="Displays that do not show them")
    not_changed_on: tuple[str, ...] = Field(default=(), title="Displays that only show them")
    morning: str = Field(default="08:00", pattern=_TIME, title="In the morning")
    lunchtime: str = Field(default="12:00", pattern=_TIME, title="At lunchtime")
    afternoon: str = Field(default="15:00", pattern=_TIME, title="In the afternoon")
    evening: str = Field(default="19:00", pattern=_TIME, title="In the evening")
    night: str = Field(default="20:00", pattern=_TIME, title="Tonight")

    def parts(self) -> Mapping[str, Time]:
        """At what time each part of the day is."""
        return {
            "morning": _time(self.morning),
            "lunchtime": _time(self.lunchtime),
            "afternoon": _time(self.afternoon),
            "evening": _time(self.evening),
            "night": _time(self.night),
        }


def _time(written: str) -> Time:
    hour, minute = written.split(":")
    return Time(int(hour), int(minute))
