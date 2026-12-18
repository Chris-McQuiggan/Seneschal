"""The household's holidays, read from a Home Assistant calendar (design 5.5): the Holiday
integration's, or any other the world's calendar names.

`calendar.get_events` gives the events in a window; a non-admin user may call it, and it answers
with the events when asked for a response. Each event becomes a real day and a day off under the
ID `holiday.<its name>` (`holiday.christmas_day`). The Holiday integration gives a weekend
holiday's substitute as an event of its own, named with ` (observed)`: that day is a day off
under the holiday's ID, and not the holiday itself.

The events are read a calendar year at a time, when Home Assistant connects, when the world names
another calendar, and once a day; the last ones read stay in use when a read fails.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from typing import Protocol, cast

from whenever import Date

from seneschal.api import HomeAssistantError, HomeAssistantUnavailable
from seneschal.core.world import HOLIDAY_PREFIX, HolidayDay

log = logging.getLogger(__name__)

#: The days read before today (for a holiday of several days that began earlier) and after it.
DAYS_BEFORE = 7
DAYS_AFTER = 400
#: The longest event read as a holiday; a longer one is not a holiday, and is left out.
LONGEST_DAYS = 31
OBSERVED = " (observed)"


class _Ha(Protocol):
    async def command(self, type_: str, **payload: object) -> object: ...

    def on_connect(self, callback: Callable[[], Awaitable[None]]) -> None: ...


def holiday_id(name: str) -> str:
    """`Saint Andrew's Day` is `holiday.saint_andrews_day`; a name with nothing in it to keep
    is `holiday.day`."""
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower().replace("'", "")).strip("_")[:48]
    if not slug or not slug[0].isalpha():
        slug = f"day_{slug}".rstrip("_")
    return HOLIDAY_PREFIX + slug


def _date(value: object) -> tuple[Date, bool] | None:
    """An event's start or end: a date (all day), or a local date and time; with whether it
    was at midnight."""
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        day = Date.parse_iso(value[:10])
    except ValueError:
        return None
    return day, len(value) == 10 or value[11:19] == "00:00:00"


def read_events(events: object) -> tuple[dict[Date, list[HolidayDay]], dict[str, str]]:
    """The days of `calendar.get_events`' events, and each holiday's name by ID."""
    days: dict[Date, list[HolidayDay]] = {}
    names: dict[str, str] = {}
    if not isinstance(events, list):
        return days, names
    for event in cast("list[object]", events):
        if not isinstance(event, dict):
            continue
        fields = cast("dict[str, object]", event)
        summary = fields.get("summary")
        start = _date(fields.get("start"))
        end = _date(fields.get("end"))
        if not isinstance(summary, str) or not summary.strip() or start is None:
            continue
        observed = summary.endswith(OBSERVED)
        name = summary.removesuffix(OBSERVED).strip()[:100]
        id_ = holiday_id(name)
        first = start[0]
        # The end is exclusive: midnight, or the day after an all-day event.
        last = first if end is None else (end[0].subtract(days=1) if end[1] else end[0])
        length = last.to_stdlib().toordinal() - first.to_stdlib().toordinal() + 1
        if length > LONGEST_DAYS:
            continue
        names.setdefault(id_, name)
        for n in range(max(length, 1)):
            day = first.add(days=n)
            found = days.setdefault(day, [])
            if all(h.id != id_ for h in found):
                found.append(HolidayDay(id=id_, number=n + 1, observed=observed))
    return days, names


def windows(today: Date) -> list[tuple[Date, Date]]:
    """The days to read, one calendar year at a time: asked for a window over three years, the
    Holiday integration gives the events of only the first and the last."""
    start = today.subtract(days=DAYS_BEFORE)
    end = today.add(days=DAYS_AFTER)
    found: list[tuple[Date, Date]] = []
    while start < end:
        year_end = min(Date(start.year + 1, 1, 1), end)
        found.append((start, year_end))
        start = year_end
    return found


class HolidayCalendar:
    """The holiday calendar's days around today, as last read."""

    def __init__(
        self, ha: _Ha, entity: Callable[[], str | None], today: Callable[[], Date]
    ) -> None:
        self._ha = ha
        #: The calendar the world names now.
        self._entity = entity
        self._today = today
        self.days: dict[Date, list[HolidayDay]] = {}
        self.names: dict[str, str] = {}
        self.problem = ""
        #: The calendar and the day it was last read for.
        self.read_for: tuple[str, Date] | None = None

    def attach(self) -> None:
        self._ha.on_connect(self.refresh)

    async def refresh(self) -> None:
        """Read the calendar's events, now; none when the world names no calendar."""
        entity = self._entity()
        if entity is None:
            self.days, self.names, self.problem, self.read_for = {}, {}, "", None
            return
        today = self._today()
        events: list[object] = []
        try:
            for start, end in windows(today):
                result = await self._ha.command(
                    "call_service",
                    domain="calendar",
                    service="get_events",
                    target={"entity_id": entity},
                    service_data={
                        "start_date_time": f"{start.format_iso()}T00:00:00",
                        "end_date_time": f"{end.format_iso()}T00:00:00",
                    },
                    return_response=True,
                )
                found = _get(_get(_get(result, "response"), entity), "events")
                if not isinstance(found, list):
                    self.problem = f"{entity} gave no events: is it a calendar?"
                    log.warning("%s", self.problem)
                    return
                events.extend(cast("list[object]", found))
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            self.problem = f"cannot read the holidays from {entity}: {err}"
            log.warning("%s", self.problem)
            if self.read_for is not None and self.read_for[0] != entity:
                self.days, self.names, self.read_for = {}, {}, None
            return
        self.days, self.names = read_events(events)
        self.problem = ""
        self.read_for = (entity, today)
        log.info("read %d holidays from %s", len(self.names), entity)

    async def refresh_if_stale(self) -> None:
        """Read again when the day or the world's calendar has changed since the last read."""
        entity = self._entity()
        wanted = None if entity is None else (entity, self._today())
        if wanted != self.read_for:
            await self.refresh()


def _get(value: object, key: str) -> object:
    if isinstance(value, dict):
        return cast("dict[str, object]", value).get(key)
    return None
