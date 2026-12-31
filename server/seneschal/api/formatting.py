"""Facts in words, for English (design 6.1): "five and a half minutes", "tomorrow at 7 am".

Shared by the core's plain responder and any responder module.

Other locales fall back to English until their formatter exists (a second language is vx).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Literal

from whenever import Date, Instant, TimeZoneNotFoundError, ZonedDateTime

from seneschal.api.outcome import (
    AgendaFact,
    AgendaItem,
    CountFact,
    DateFact,
    DurationFact,
    Fact,
    InstantFact,
    ListFact,
    NumberFact,
    RoomFact,
    TextFact,
    TimerItem,
    TimersFact,
    WeatherFact,
)

_ONES = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
_TENS = ["_", "_", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
_MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]


def number_words(n: int) -> str:
    """Whole numbers below a million in British English words; larger ones as digits."""
    if n < 0:
        return "minus " + number_words(-n)
    if n < 20:
        return _ONES[n]
    if n < 100:
        tens, ones = divmod(n, 10)
        return _TENS[tens] + (f"-{_ONES[ones]}" if ones else "")
    if n < 1000:
        hundreds, rest = divmod(n, 100)
        head = f"{_ONES[hundreds]} hundred"
        return head + (f" and {number_words(rest)}" if rest else "")
    if n < 1_000_000:
        thousands, rest = divmod(n, 1000)
        head = f"{number_words(thousands)} thousand"
        if not rest:
            return head
        return head + (" and " if rest < 100 else " ") + number_words(rest)
    return str(n)


def _unit(n: int, singular: str) -> str:
    return f"{number_words(n)} {singular}{'' if n == 1 else 's'}"


def join(parts: list[str], last: str = "and") -> str:
    if len(parts) <= 1:
        return "".join(parts)
    return f"{', '.join(parts[:-1])} {last} {parts[-1]}"


def duration(ms: int) -> str:
    seconds = round(ms / 1000)
    if seconds <= 0:
        return "no time at all"
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours == 0 and minutes and secs == 30:
        return f"{number_words(minutes)} and a half minutes"
    if hours and minutes == 30 and secs == 0:
        return f"{number_words(hours)} and a half hours"
    if hours == 0 and minutes == 0 and secs == 30:
        return "half a minute"
    if hours == 0 and minutes == 30 and secs == 0:
        return "half an hour"
    parts: list[str] = []
    if hours:
        parts.append(_unit(hours, "hour"))
    if minutes:
        parts.append(_unit(minutes, "minute"))
    if secs:
        parts.append(_unit(secs, "second"))
    return join(parts)


def clock(hour: int, minute: int) -> str:
    """12-hour clock as people say it: "7 am", "3:45 pm", "noon", "midnight"."""
    if minute == 0 and hour == 12:
        return "noon"
    if minute == 0 and hour == 0:
        return "midnight"
    suffix = "am" if hour < 12 else "pm"
    h = hour % 12 or 12
    return f"{h} {suffix}" if minute == 0 else f"{h}:{minute:02d} {suffix}"


def _in_zone(moment: Instant, zone: str) -> ZonedDateTime:
    return moment.to_tz(zone)  # pyright: ignore[reportUnknownMemberType]


#: Format specs a placeholder may name, as `{name:spec}`.
SPECS = frozenset({"time", "date", "day", "relative", "or", "names", "when", "expect"})
#: A day by how far off it is, where it has a word of its own.
_NEAR = {-1: "yesterday", 0: "today", 1: "tomorrow"}


#: In days: a date no further off than this needs no year.
_HALF_A_YEAR = 182


def ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def date(day: Date, today: Date | None = None) -> str:
    """ "Wednesday the 16th of December", with the year when it is another one and months away."""
    words = f"{day.day_of_week().name.title()} the {ordinal(day.day)} of {_MONTHS[day.month - 1]}"
    return words if today is None else words + _year(day, today)


def _year(day: Date, today: Date) -> str:
    """The year of a day, where the day could be taken for another one of that name."""
    near = abs(int(today.until(day, total="days"))) <= _HALF_A_YEAR
    return "" if near or day.year == today.year else f" {day.year}"


def relative(day: Date, today: Date) -> str:
    """A day as people name one that is near: "today", "tomorrow", "Friday". One a week or more
    away, or past, is said as `date` says it."""
    away = int(today.until(day, total="days"))
    if away in _NEAR:
        return _NEAR[away]
    return day.day_of_week().name.title() if 0 < away < 7 else date(day, today)


#: What a thing in an agenda is there for, where "for" does not say it.
_THERE_FOR = {"side": "as a side", "snack": "as a snack", "drink": "to drink"}


def agenda(
    items: Sequence[AgendaItem], timezone: str, now: Instant | None = None, spec: str | None = None
) -> str:
    """ "Leftovers for lunch and Chicken pie for dinner"; with more than one day, each after its
    day: "today, Pancakes; and on Friday, Tomato soup". What should have been done by now comes
    after "overdue", and what has no day after "with no day set", unless nothing has one. With
    `relative` the only day is said too, and with `day` also a later one by its name alone, for a
    line that says which week it is about."""
    today = _zoned(0, timezone, now)[1].date()
    days: dict[Date | Literal["late"] | None, dict[str | None, list[str]]] = {}
    for item in items:
        name, day = item.name, item.date()
        if item.at_ms is not None and not (item.late and day != today):
            name = f"{name} at {instant(item.at_ms, timezone, now, 'time')}"
        elif item.until_ms is not None:
            name = f"{name} until {instant(item.until_ms, timezone, now, 'time')}"
        days.setdefault("late" if item.late else day, {}).setdefault(item.slot, []).append(name)
    said: list[str] = []
    for day, slots in days.items():
        each = [
            join(names) + (f" {_THERE_FOR.get(slot, f'for {slot}')}" if slot else "")
            for slot, names in slots.items()
        ]
        clear = any(len(names) > 1 for names in slots.values())
        words = f"{', '.join(each[:-1])}, and {each[-1]}" if clear and each[1:] else join(each)
        if day == "late":
            words = f"overdue, {words}"
        elif len(days) > 1 or (day is not None and spec is not None):
            words = f"{_on_day(day, today, spec)}, {words}"
        said.append(words)
    return f"{'; '.join(said[:-1])}; and {said[-1]}" if said[1:] else "".join(said)


def _on_day(day: Date | None, today: Date, spec: str | None) -> str:
    """When something in an agenda is: "today", "on Friday"."""
    if day is None:
        return "with no day set"
    when = relative(day, today)
    if when in _NEAR.values():
        return when
    return f"on {day.day_of_week().name.title() if spec == 'day' else when}"


def _timer(item: TimerItem, items: Sequence[TimerItem]) -> str:
    """ "the pasta timer", "the ten minute timer in the kitchen". Where another of them has the same
    name, its length tells it from that: "the five minute pasta timer"."""

    def known(timer: TimerItem) -> tuple[str, str | None]:
        return (timer.name or "").casefold(), timer.room

    words = item.name or ""
    if not words or sum(known(other) == known(item) for other in items) > 1:
        length = duration(item.length_ms).replace("half an ", "half ").replace("half a ", "half ")
        words = f"{length.removesuffix('s')} {words}".rstrip()
    called = _the(f"{words} timer", noun=True)
    if not item.room:
        return called
    place = _the(item.room, noun=False)
    return f"{called} {_before('in', place)}{place}"


def timers(items: Sequence[TimerItem], spec: str | None = None) -> str:
    """ "four minutes on the pasta timer and eight minutes on the ten minute timer"; with `names`
    or `or` only what they are called: "the pasta timer or the ten minute timer"."""
    called = [_timer(item, items) for item in items]
    if spec is not None:
        return join(called, "or" if spec == "or" else "and")
    left = [duration(item.left_ms) for item in items]
    each = list(zip(items, called, left, strict=True))
    running = [f"{left} on {name}" for item, name, left in each if not item.paused]
    paused = [f"{name} is paused with {left} left" for item, name, left in each if item.paused]
    return ", and ".join(join(part) for part in (running, paused) if part)


def _zoned(
    epoch_ms: int, timezone: str, now: Instant | None
) -> tuple[ZonedDateTime, ZonedDateTime]:
    moment = Instant.from_timestamp(epoch_ms, unit="millisecond")
    now = now or Instant.now()
    try:
        return _in_zone(moment, timezone), _in_zone(now, timezone)
    except TimeZoneNotFoundError:
        return _in_zone(moment, "UTC"), _in_zone(now, "UTC")


def instant(
    epoch_ms: int, timezone: str, now: Instant | None = None, spec: str | None = None
) -> str:
    """An instant in the household's time zone: relative to now by default; `time` gives the
    clock time alone, `date` the date, `day` the day of the week and `relative` the day as people
    name one that is near."""
    local, today = _zoned(epoch_ms, timezone, now)
    if spec == "time":
        return clock(local.hour, local.minute)
    if spec == "date":
        return date(local.date(), today.date())
    if spec == "day":
        return local.date().day_of_week().name.title()
    if spec == "relative":
        return relative(local.date(), today.date())
    at = clock(local.hour, local.minute)
    days = int(today.date().until(local.date(), total="days"))
    if days == 0:
        return f"at {at}"
    if days == 1:
        return f"tomorrow at {at}"
    if days == -1:
        return f"yesterday at {at}"
    if 1 < days < 7:
        return f"on {local.date().day_of_week().name.title()} at {at}"
    day = f"{local.day} {_MONTHS[local.month - 1]}{_year(local.date(), today.date())}"
    return f"on {day} at {at}"


def number(value: str) -> str:
    try:
        d = Decimal(value)
    except InvalidOperation:
        return value
    text = format(d.normalize(), "f")
    return "0" if text in {"-0", ""} else text


def with_unit(amount: str, unit: str | None, plural: bool) -> str:
    if not unit:
        return amount
    return f"{amount} {unit}{'s' if plural and not unit.endswith('s') else ''}"


def fact(value: Fact, timezone: str, now: Instant | None = None, spec: str | None = None) -> str:
    match value:
        case TextFact(value=v):
            return v
        case CountFact(value=v, unit=unit):
            return with_unit(str(v), unit, v != 1)
        case NumberFact(value=v, unit=unit):
            return with_unit(number(v), unit, False)
        case DurationFact(ms=ms):
            return duration(ms)
        case InstantFact(epoch_ms=ms, zone=zone):
            return instant(ms, zone or timezone, now, spec)
        case DateFact():
            if spec == "day":
                return value.date().day_of_week().name.title()
            today = _zoned(0, timezone, now)[1].date()
            return (relative if spec == "relative" else date)(value.date(), today)
        case RoomFact(name=name):
            return name
        case ListFact(items=items):
            return join(list(items), "or" if spec == "or" else "and")
        case AgendaFact(items=items):
            return agenda(items, timezone, now, spec)
        case TimersFact(items=items):
            return timers(items, spec)
        case WeatherFact():
            from seneschal.api.weather import weather  # noqa: PLC0415 - it says times as here

            return weather(value, timezone, now, spec)


PLACEHOLDER = re.compile(r"\{\{|\}\}|\{([a-z_][a-z0-9_]*)(?::([a-z]+))?\}")


#: What a line says before a day that has no word of its own: "on Friday", but "tomorrow".
_ON_DAY = re.compile(r"\bon $", re.IGNORECASE)

#: What a line can say before a name: "the", "in the" or "to the".
_THE = re.compile(r"(?:\b(in|to) )?\b(the) $", re.IGNORECASE)

#: Names that say whose or which they are: "the den", "my study".
_OWN_ARTICLE = re.compile(r"(?:the|an?|my|our|your|his|her|their) ", re.IGNORECASE)

#: "Sam's bedroom", "the boys' room".
_OWNER = re.compile("([^\\W\\d_]+)(?:['\u2019]s|(?<=s)['\u2019]) \\S")

#: Owners who are not named: "the children's room", but "Sam's bedroom".
_SOMEONE = re.compile(
    r"artist|bab(?:y|ies)|baker|boys?|butcher|butler|cats?|chef|child(?:ren)?|collector|cook|doctor"
    r"|dogs?|drivers?|fisherman|gardener|gentlemen|gents|girls?|guests?|kids?|lad(?:y|ies)|lodgers?"
    r"|maids?|m[ae]n|master|mistress|nanny|owners?|parents?|pets?|potter|servants|shepherd|staff"
    r"|students?|teenagers?|tenants?|toddlers?|twins?|visitors?|wom[ae]n|workm[ae]n",
    re.IGNORECASE,
)

#: "Bedroom 2", "Bedroom two", "Studio B".
_NUMBERED = re.compile(r"\S (?:\d+|[A-Z]|(?i:one|two|three|four|five|six|seven|eight|nine|ten))$")
_WHERE = re.compile(r"(?:up|down)stairs|(?:in|out)(?:side|doors)|everywhere", re.IGNORECASE)
#: Times that are their own names: "for next week".
_WHEN = re.compile(r"(?:this|next|last) (?:week|weekend|month|year)", re.IGNORECASE)

#: Places people are on and not in: "on the landing", "on the first floor", "on level 2".
_ON = re.compile(
    r"\b(?:balcony|deck|decking|drive|driveway|floor|landing|level|patio|roof|stairs|staircase"
    r"|store?y|terrace|veranda|verandah)$|^(?:floor|level) \S+$",
    re.IGNORECASE,
)

#: Words the name belongs to, which want the article back: "the upstairs lights".
_NOUN = re.compile(r" (?:\{|(?:alarm|display|light|list|result|screen|timer)s?\b)")


def _the(name: str, noun: bool) -> str:
    """A name as people say it after "the": "the kitchen", "Sam's bedroom", "bedroom 2"."""
    if _OWN_ARTICLE.match(name) or _WHEN.fullmatch(name):
        return name
    if owner := _OWNER.search(name):
        return f"the {name}" if _SOMEONE.fullmatch(owner.group(1)) else name
    if not noun and _WHERE.fullmatch(name):
        return name.lower()
    return name if not noun and _NUMBERED.search(name) else f"the {name}"


def _before(preposition: str, place: str) -> str:
    """What comes before a place where a line says "in" or "to"."""
    if _WHERE.fullmatch(place):
        return ""
    return "on " if preposition == "in" and _ON.search(place) else f"{preposition} "


def _after_the(said: re.Match[str], names: list[str], last: str, rest: str) -> str:
    """The names of a line's "the {room}" or "in the {rooms}", each with the article it needs."""
    preposition = said.group(1) or ""
    noun = _NOUN.match(rest) is not None
    places = [_the(name, noun) for name in names]
    if preposition:
        before = [_before(preposition.lower(), place) for place in places]
        if len(set(before)) > 1:  # "in the hall and upstairs"
            places = [f"{b}{p}" for b, p in zip(before, places, strict=True)]
        else:
            places[0] = f"{before[0]}{places[0]}"
    words = join(places, last)
    start = said.group(0)[0]
    return f"{words[:1].upper()}{words[1:]}" if start.isupper() else words


def render(line: str, facts: Mapping[str, Fact], timezone: str, now: Instant | None = None) -> str:
    """Fill `{name}` and `{name:spec}` placeholders from facts; `{{` and `}}` are braces.
    "the" before a name is said only where the name wants it: "in the {room}" gives "in the
    kitchen", "in Sam's bedroom" or "upstairs"; and "on" only before a day that wants it: "on
    {date:relative}" gives "on Friday" or "tomorrow". Raises KeyError for a placeholder with no
    fact."""
    said = ""
    end = 0
    for m in PLACEHOLDER.finditer(line):
        said += line[end : m.start()]
        end = m.end()
        if m.group(0) in {"{{", "}}"}:
            said += m.group(0)[0]
            continue
        value = facts[m.group(1)]
        names = _names(value)
        if names and (the := _THE.search(said)):
            last = "or" if m.group(2) == "or" else "and"
            said = said[: the.start()] + _after_the(the, names, last, line[end:])
            continue
        words = fact(value, timezone, now, m.group(2))
        if m.group(2) == "relative" and words in _NEAR.values() and (on := _ON_DAY.search(said)):
            said = said[: on.start()]
            words = words.capitalize() if on.group(0)[0] == "O" else words
        said += words
    return said + line[end:]


def _names(value: Fact) -> list[str]:
    match value:
        case TextFact(value=name) | RoomFact(name=name):
            return [name]
        case ListFact(items=items):
            return list(items)
        case _:
            return []
