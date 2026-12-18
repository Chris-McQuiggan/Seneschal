"""The world every character belongs to (design 5.5, ADR-025): its files, its calendar and its
bridges, and the state of the world on any day.

`world/` in the data directory holds `meta.json`, `world.json`, `lore.md`, `calendar.json`,
`bridges.json` and an optional `LICENCE`. Nothing in it is about the real household. The state on
a date follows from the calendar's rules alone, so the story repeats each year and nothing about
it is stored.
"""

from __future__ import annotations

import io
import json
import logging
import shutil
import zipfile
from collections.abc import Iterable, Mapping
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from whenever import Date, Instant, Weekday

from seneschal.api import WorldState

log = logging.getLogger(__name__)

#: The layout of `world/` (ADR-025 2), numbered apart from the characters'.
SCHEMA_VERSION = 1
LORE_MAX = 50_000
LICENCE_MAX = 64 * 1024
FILES = ("meta.json", "world.json", "lore.md", "calendar.json", "bridges.json", "LICENCE")

_ID = r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$"
_WEEKDAYS: dict[str, Weekday] = {
    "monday": Weekday.MONDAY,
    "tuesday": Weekday.TUESDAY,
    "wednesday": Weekday.WEDNESDAY,
    "thursday": Weekday.THURSDAY,
    "friday": Weekday.FRIDAY,
    "saturday": Weekday.SATURDAY,
    "sunday": Weekday.SUNDAY,
}


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class WorldMeta(_Model):
    """`meta.json`: the layout's schema version and optional credits, as for a character."""

    schema_version: int = Field(default=SCHEMA_VERSION, ge=1)
    author: str = Field(default="", max_length=128)
    url: str = Field(default="", max_length=2048, pattern=r"^(https?://\S+)?$")
    version: str = Field(default="", max_length=32)


class WorldInfo(_Model):
    """`world.json`."""

    id: str = Field(pattern=r"^[a-z][a-z0-9-]{0,31}$")
    name: str = Field(min_length=1, max_length=64)


# Date rules (ADR-025 5).


class Fixed(_Model):
    """The same day each year: 25 December."""

    month: int = Field(ge=1, le=12)
    day: int = Field(ge=1, le=31)


class NthWeekday(_Model):
    """The nth weekday of a month, or with a negative `nth` counted from its end: the last
    Monday in May is `{"month": 5, "weekday": "monday", "nth": -1}`."""

    month: int = Field(ge=1, le=12)
    weekday: Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    nth: int = Field(ge=-5, le=5)

    @model_validator(mode="after")
    def _not_zero(self) -> NthWeekday:
        if self.nth == 0:
            raise ValueError("nth is 1 to 5, or -1 to -5 from the month's end")
        return self


class DateRule(_Model):
    """Exactly one of: a fixed day, the nth weekday of a month, days after Easter Sunday
    (negative before it: Good Friday is -2), or one dated day (`on`, ISO)."""

    fixed: Fixed | None = None
    weekday: NthWeekday | None = None
    easter: int | None = Field(default=None, ge=-60, le=60)
    on: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")

    @model_validator(mode="after")
    def _one(self) -> DateRule:
        given = [v for v in (self.fixed, self.weekday, self.easter, self.on) if v is not None]
        if len(given) != 1:
            raise ValueError("a date rule is one of fixed, weekday, easter or on")
        if self.on is not None:
            Date.parse_iso(self.on)
        return self

    def in_year(self, year: int) -> Date | None:
        """The rule's date in a year; None when it has none that year (31 February, or a
        dated day in another year)."""
        if self.fixed is not None:
            try:
                return Date(year, self.fixed.month, self.fixed.day)
            except ValueError:
                return None
        if self.weekday is not None:
            return nth_weekday(
                year, self.weekday.month, _WEEKDAYS[self.weekday.weekday], self.weekday.nth
            )
        if self.easter is not None:
            return easter(year).add(days=self.easter)
        assert self.on is not None
        day = Date.parse_iso(self.on)
        return day if day.year == year else None


class Entry(_Model):
    """A calendar entry: a real day (a holiday, a household date) or a world event, on a date
    rule, lasting `length` days. A real day with `substitute` is also a day off on the next
    weekday that is not already one, when it falls on a weekend, as the UK's rules give."""

    id: str = Field(pattern=_ID, max_length=64)
    kind: Literal["real", "world"]
    name: str = Field(min_length=1, max_length=100)
    date: DateRule
    length: int = Field(default=1, ge=1, le=366)
    #: Whether it is a day off (a bank holiday); only real days are.
    day_off: bool = False
    substitute: bool = False

    @model_validator(mode="after")
    def _real_only(self) -> Entry:
        if self.kind == "world" and (self.day_off or self.substitute):
            raise ValueError("only real days are days off or have substitutes")
        if self.substitute and not self.day_off:
            raise ValueError("only a day off has a substitute")
        return self


Nation = Literal["england_wales", "scotland", "northern_ireland"]


class CalendarFile(_Model):
    """`calendar.json`: the UK's bank holidays for one nation, if any, and the world's own
    entries."""

    uk_bank_holidays: Nation | None = None
    entries: tuple[Entry, ...] = Field(default=(), max_length=1000)

    @model_validator(mode="after")
    def _unique(self) -> CalendarFile:
        ids = [e.id for e in self.all_entries()]
        doubled = sorted({i for i in ids if ids.count(i) > 1})
        if doubled:
            raise ValueError(f"entry IDs used twice: {', '.join(doubled)}")
        return self

    def all_entries(self) -> tuple[Entry, ...]:
        if self.uk_bank_holidays is None:
            return self.entries
        return (*uk_bank_holidays(self.uk_bank_holidays), *self.entries)


# Bridges (ADR-025 6).

RealSource = Literal["season", "time_of_day", "day", "event", "weather"]

#: A bridge's world facts: names to values.
type WorldFacts = dict[Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$")], str]


class Bridge(_Model):
    """Maps a real value to world facts: a season (`winter`), a time of day (`evening`), a
    real day or world event that is on today (by ID), or a Home Assistant weather condition
    (`rainy`, from the `weather` entity `entity_id`)."""

    source: RealSource
    entity_id: str | None = Field(default=None, pattern=r"^weather\.[a-z0-9_]+$")
    map: dict[str, WorldFacts] = Field(max_length=200)

    @model_validator(mode="after")
    def _entity(self) -> Bridge:
        if (self.source == "weather") != (self.entity_id is not None):
            raise ValueError("a weather bridge names its weather entity; no other bridge does")
        return self


class BridgesFile(_Model):
    bridges: tuple[Bridge, ...] = Field(default=(), max_length=50)


# The calendar's arithmetic.


def easter(year: int) -> Date:
    """Easter Sunday in the Gregorian calendar (the anonymous Gregorian algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    el = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * el) // 451
    month, day = divmod(h + el - 7 * m + 114, 31)
    return Date(year, month, day + 1)


def nth_weekday(year: int, month: int, weekday: Weekday, nth: int) -> Date | None:
    """The nth `weekday` of a month (from its end when `nth` is negative)."""
    if nth > 0:
        first = Date(year, month, 1)
        ahead = (weekday.value - first.day_of_week().value) % 7
        day = first.add(days=ahead + 7 * (nth - 1))
    else:
        last = (Date(year, month, 1).add(months=1)).subtract(days=1)
        back = (last.day_of_week().value - weekday.value) % 7
        day = last.subtract(days=back + 7 * (-nth - 1))
    return day if day.month == month else None


def _weekend(day: Date) -> bool:
    return day.day_of_week() in {Weekday.SATURDAY, Weekday.SUNDAY}


def _entry(id_: str, name: str, rule: DateRule, *, substitute: bool = False) -> Entry:
    return Entry(
        id=f"uk.{id_}", kind="real", name=name, date=rule, day_off=True, substitute=substitute
    )


def _fixed(month: int, day: int) -> DateRule:
    return DateRule(fixed=Fixed(month=month, day=day))


def _monday(month: int, nth: int) -> DateRule:
    return DateRule(weekday=NthWeekday(month=month, weekday="monday", nth=nth))


@lru_cache(maxsize=3)
def uk_bank_holidays(nation: Nation) -> tuple[Entry, ...]:
    """The UK's regular bank holidays for one nation, from GOV.UK's list. One-off bank
    holidays (for a coronation, say) are not regular: add them as dated days."""
    common = [
        _entry("new_years_day", "New Year's Day", _fixed(1, 1), substitute=True),
        _entry("good_friday", "Good Friday", DateRule(easter=-2)),
        _entry("early_may", "Early May bank holiday", _monday(5, 1)),
        _entry("spring", "Spring bank holiday", _monday(5, -1)),
        _entry("christmas_day", "Christmas Day", _fixed(12, 25), substitute=True),
        _entry("boxing_day", "Boxing Day", _fixed(12, 26), substitute=True),
    ]
    if nation == "scotland":
        extra = [
            _entry("second_january", "2nd January", _fixed(1, 2), substitute=True),
            _entry("summer", "Summer bank holiday", _monday(8, 1)),
            _entry("st_andrews_day", "St Andrew's Day", _fixed(11, 30), substitute=True),
        ]
    else:
        extra = [
            _entry("easter_monday", "Easter Monday", DateRule(easter=1)),
            _entry("summer", "Summer bank holiday", _monday(8, -1)),
        ]
        if nation == "northern_ireland":
            extra += [
                _entry("st_patricks_day", "St Patrick's Day", _fixed(3, 17), substitute=True),
                _entry(
                    "battle_of_the_boyne",
                    "Battle of the Boyne (Orangemen's Day)",
                    _fixed(7, 12),
                    substitute=True,
                ),
            ]
    extra += [e for nations, e in _ONE_OFF if nation in nations]
    return tuple(common + extra)


#: One-off bank holidays GOV.UK announces, from 2026 on.
_ONE_OFF: tuple[tuple[tuple[Nation, ...], Entry], ...] = (
    (
        ("scotland",),
        _entry("world_cup_2026", "World Cup bank holiday", DateRule(on="2026-06-15")),
    ),
)


class Year:
    """One year of a calendar: each entry's days, and the days off with their substitutes."""

    def __init__(self, entries: Iterable[Entry], year: int) -> None:
        #: Entry ID to (first day, length), for entries that start this year or last year
        #: (a long event that began in December runs on into January).
        self.spans: dict[str, list[tuple[Date, int]]] = {}
        self.days_off: dict[Date, list[str]] = {}
        dated: list[tuple[Date, Entry]] = []
        for entry in entries:
            for y in (year - 1, year):
                start = entry.date.in_year(y)
                if start is not None:
                    self.spans.setdefault(entry.id, []).append((start, entry.length))
                    if y == year and entry.day_off:
                        dated.append((start, entry))
        dated.sort(key=lambda d: (d[0], d[1].id))
        taken = {day for day, entry in dated if not (entry.substitute and _weekend(day))}
        for day, entry in dated:
            for n in range(entry.length):
                observed = day.add(days=n)
                if entry.substitute and _weekend(observed):
                    observed = observed.add(days=1)
                    while _weekend(observed) or observed in taken:
                        observed = observed.add(days=1)
                    taken.add(observed)
                self.days_off.setdefault(observed, []).append(entry.id)


class Calendar:
    def __init__(self, file: CalendarFile) -> None:
        self._entries = file.all_entries()
        self._kinds = {e.id: e.kind for e in self._entries}
        self._years: dict[int, Year] = {}

    def _year(self, year: int) -> Year:
        found = self._years.get(year)
        if found is None:
            found = self._years[year] = Year(self._entries, year)
        return found

    def on(self, day: Date) -> tuple[list[str], list[str], dict[str, int], list[str]]:
        """What is on: real days, world events, each one's day number (1 on its first day),
        and the days off (bank holidays observed, substitutes included)."""
        real: list[str] = []
        events: list[str] = []
        numbers: dict[str, int] = {}
        for entry_id, spans in self._year(day.year).spans.items():
            for start, length in spans:
                offset = day.to_stdlib().toordinal() - start.to_stdlib().toordinal()
                if 0 <= offset < length:
                    (real if self._kinds[entry_id] == "real" else events).append(entry_id)
                    numbers[entry_id] = offset + 1
                    break
        off = sorted(set(self._year(day.year).days_off.get(day, [])))
        return sorted(real), sorted(events), numbers, off


def season(day: Date) -> str:
    """The meteorological season in the northern hemisphere."""
    return ("winter", "spring", "summer", "autumn")[day.month % 12 // 3]


def time_of_day(hour: int) -> str:
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 17:
        return "afternoon"
    if 17 <= hour < 22:
        return "evening"
    return "night"


class World:
    """The world as loaded from `world/`."""

    def __init__(  # noqa: PLR0917 - one argument per file
        self,
        info: WorldInfo,
        meta: WorldMeta,
        lore: str,
        calendar: CalendarFile,
        bridges: BridgesFile,
        licence: str = "",
    ) -> None:
        self.info = info
        self.meta = meta
        self.lore = lore
        self.calendar_file = calendar
        self.bridges_file = bridges
        self.licence = licence
        self.calendar = Calendar(calendar)

    def weather_entities(self) -> list[str]:
        return sorted({b.entity_id for b in self.bridges_file.bridges if b.entity_id})

    def state(
        self, now: Instant, timezone: str, weather: Mapping[str, str] | None = None
    ) -> WorldState:
        """The world now, in the household's time zone; `weather` gives each weather entity's
        condition, as Home Assistant last reported it."""
        local = now.to_tz(timezone)  # pyright: ignore[reportUnknownMemberType]
        day = local.date()
        real, events, numbers, off = self.calendar.on(day)
        values: dict[RealSource, list[str]] = {
            "season": [season(day)],
            "time_of_day": [time_of_day(local.hour)],
            "day": real,
            "event": events,
        }
        facts: dict[str, str] = {}
        for bridge in self.bridges_file.bridges:
            if bridge.source == "weather":
                condition = (weather or {}).get(bridge.entity_id or "")
                found = [condition] if condition else []
            else:
                found = values[bridge.source]
            for value in found:
                facts.update(bridge.map.get(value, {}))
        return WorldState(
            date=day.format_iso(),
            days=tuple(real),
            days_off=tuple(off),
            events=tuple(events),
            event_day=numbers,
            facts=facts,
        )


class WorldError(ValueError):
    """A world folder or file that does not follow the format, with the file to blame."""


def _parse[M: BaseModel](model: type[M], name: str, text: str) -> M:
    try:
        return model.model_validate_json(text)
    except ValidationError as err:
        first = err.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        raise WorldError(
            f"{name}: {where}: {first['msg']}" if where else f"{name}: {first['msg']}"
        ) from err


def read_world(texts: Mapping[str, str]) -> World:
    """A world from its files' texts; raises WorldError naming the file at fault."""
    for required in ("world.json", "calendar.json", "bridges.json"):
        if required not in texts:
            raise WorldError(f"{required} is missing")
    meta = _parse(WorldMeta, "meta.json", texts.get("meta.json", "{}"))
    if meta.schema_version > SCHEMA_VERSION:
        raise WorldError(
            f"meta.json: schema version {meta.schema_version} is newer than this Seneschal "
            f"reads ({SCHEMA_VERSION})"
        )
    lore = texts.get("lore.md", "")
    licence = texts.get("LICENCE", "")
    if len(lore) > LORE_MAX:
        raise WorldError(f"lore.md: longer than {LORE_MAX} characters")
    if len(licence) > LICENCE_MAX:
        raise WorldError(f"LICENCE: longer than {LICENCE_MAX} characters")
    return World(
        _parse(WorldInfo, "world.json", texts["world.json"]),
        meta,
        lore,
        _parse(CalendarFile, "calendar.json", texts["calendar.json"]),
        _parse(BridgesFile, "bridges.json", texts["bridges.json"]),
        licence,
    )


class WorldStore:
    """`world/` in the data directory, filled from the shipped world the first time. A world
    that stops loading leaves the last one that loaded in use, with the problem reported."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.world: World | None = None
        self.problem = ""

    def load(self) -> World | None:
        if not self.folder.exists():
            self.folder.mkdir(parents=True)
            self._ship()
        texts: dict[str, str] = {}
        for name in FILES:
            path = self.folder / name
            if path.is_file():
                try:
                    texts[name] = path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError) as err:
                    self.problem = f"{name} is unreadable: {err}"
                    log.error("the world: %s", self.problem)
                    return None
        try:
            self.world = read_world(texts)
        except WorldError as err:
            self.problem = str(err)
            log.error("the world could not be loaded: %s", err)
            return None
        self.problem = ""
        return self.world

    def _ship(self) -> None:
        shipped = resources.files("seneschal.core") / "default_world"
        for name in FILES:
            source = shipped / name
            if source.is_file():
                with resources.as_file(source) as path:
                    shutil.copyfile(path, self.folder / name)

    def save(self, world: World) -> World:
        """Write a world's files, each replaced whole, and remove a LICENCE it lacks."""
        self.folder.mkdir(parents=True, exist_ok=True)
        texts = world_texts(world)
        for name, text in texts.items():
            temporary = self.folder / f".{name}.new"
            temporary.write_text(text, encoding="utf-8")
            temporary.replace(self.folder / name)
        if "LICENCE" not in texts:
            (self.folder / "LICENCE").unlink(missing_ok=True)
        self.world, self.problem = world, ""
        return world

    def reset(self) -> World | None:
        """Put the shipped world back, replacing the folder's files."""
        self.folder.mkdir(parents=True, exist_ok=True)
        for name in FILES:
            (self.folder / name).unlink(missing_ok=True)
        self._ship()
        return self.load()


def dump(model: BaseModel) -> str:
    """A world file's JSON as Seneschal writes it: tabs, as rumdl and the shipped files do."""
    return json.dumps(model.model_dump(mode="json", exclude_defaults=True), indent="\t") + "\n"


# Saving, and archives (ADR-025 2): a zip of the folder's files, and nothing else.

ARCHIVE_MAX_FILE = 256 * 1024
ARCHIVE_MAX_TOTAL = 1024 * 1024


def world_texts(world: World) -> dict[str, str]:
    """The world as its folder's files."""
    meta = world.meta.model_dump(exclude_defaults=True, exclude={"schema_version"})
    texts = {
        "meta.json": json.dumps({"schema_version": SCHEMA_VERSION, **meta}, indent="\t") + "\n",
        "world.json": dump(world.info),
        "lore.md": world.lore,
        "calendar.json": dump(world.calendar_file),
        "bridges.json": dump(world.bridges_file),
    }
    if world.licence.strip():
        texts["LICENCE"] = world.licence
    return texts


def write_archive(world: World) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, text in world_texts(world).items():
            archive.writestr(name, text)
    return out.getvalue()


def read_archive(data: bytes) -> World:
    """The world in an archive; raises WorldError saying what is wrong. Reads only the files a
    world has, within size limits, and writes nothing."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as err:
        raise WorldError("This is not a world archive (a zip file).") from err
    with archive:
        entries = [i for i in archive.infolist() if not i.is_dir()]
        unknown = sorted(i.filename for i in entries if i.filename not in FILES)
        if unknown:
            raise WorldError(
                f"The archive holds files a world does not have: {', '.join(unknown)}."
            )
        if sum(i.file_size for i in entries) > ARCHIVE_MAX_TOTAL:
            raise WorldError("The archive is too large.")
        texts: dict[str, str] = {}
        for info in entries:
            with archive.open(info) as f:
                raw = f.read(ARCHIVE_MAX_FILE + 1)  # the size in the header may lie
            if len(raw) > ARCHIVE_MAX_FILE:
                raise WorldError(f"{info.filename} is too large.")
            try:
                texts[info.filename] = raw.decode("utf-8")
            except UnicodeDecodeError as err:
                raise WorldError(f"{info.filename} is not UTF-8 text.") from err
    return read_world(texts)
