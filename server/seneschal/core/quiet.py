"""Quiet times (design 8): when nothing is said in a room that nobody there asked for.

The administrator sets them for each room on the panel's **Messages and help** page. A module that
would speak in a room nobody has just spoken in asks whether it may
(`seneschal.api.Places.quiet_until`). The household alert does not ask, and a timer rings all the
same in a room that somebody named for it.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field
from whenever import Instant, TimeZoneNotFoundError, ZonedDateTime

QUIET_SETTINGS = "quiet_times"


class QuietTime(BaseModel):
    """When a room is quiet, in Home Assistant's time zone. It runs over midnight when it ends
    before it starts."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    start: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    end: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")

    def until(self, now: ZonedDateTime) -> Instant | None:
        """When it ends; None when it is not on."""
        minute = now.hour * 60 + now.minute
        start, end = (int(t[:2]) * 60 + int(t[3:]) for t in (self.start, self.end))
        on = start <= minute < end if start <= end else minute >= start or minute < end
        if not on:
            return None
        day = now.date() if minute < end else now.date().add(days=1)
        return (
            ZonedDateTime(day.year, day.month, day.day, end // 60, end % 60, tz=now.tz_id)
        ).to_instant()


class QuietTimes(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    #: By area ID.
    rooms: dict[str, QuietTime] = Field(default_factory=dict[str, QuietTime], max_length=200)

    def until(self, area_id: str | None, at: Instant, timezone: str) -> Instant | None:
        """When the quiet time that is on in a room at a moment ends; None when none is."""
        quiet = self.rooms.get(area_id or "")
        if quiet is None:
            return None
        try:
            local = at.to_tz(timezone)  # pyright: ignore[reportUnknownMemberType]
        except TimeZoneNotFoundError:
            local = at.to_tz("UTC")  # pyright: ignore[reportUnknownMemberType]
        return quiet.until(local)
