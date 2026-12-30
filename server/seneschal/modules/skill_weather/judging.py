"""What a forecast says of a time that somebody asks about, and what people make of it: whether it
rains, freezes or blows then (the table in docs/modules/skill-weather.md)."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Final, Literal

from whenever import Date, Instant, TimeDelta

from seneschal.api import Sky, WeatherItem, WeatherSpell
from seneschal.modules.skill_weather.forecast import Forecast, Half, Stretch, Units
from seneschal.modules.skill_weather.when import Period

type What = Literal[
    "rain",
    "snow",
    "sleet",
    "rain_or_snow",
    "hail",
    "thunder",
    "storm",
    "fog",
    "sun",
    "wind",
    "frost",
]
type Answer = Literal["yes", "perhaps", "no"]
#: What there is in a part of a forecast, each with whether that is likely.
type Found = tuple[tuple[What, Answer], ...]
type There = Callable[[Stretch], Found]

#: What there is when a service names it.
NAMED: Final[dict[Sky, What]] = {
    "rainy": "rain",
    "pouring": "rain",
    "lightning-rainy": "storm",
    "snowy": "snow",
    "snowy-rainy": "sleet",
    "hail": "hail",
    "lightning": "thunder",
    "fog": "fog",
}
WET: Final[frozenset[What]] = frozenset({"rain", "storm", "sleet", "rain_or_snow", "hail"})
FALLING: Final[frozenset[What]] = frozenset({*WET, "snow"})
#: What is said of a day beside its sky.
SEEN: Final[frozenset[What]] = frozenset({*FALLING, "thunder", "fog"})
#: What counts as each thing that people ask about, and what is said not to come when it does not.
KINDS: Final[dict[str, tuple[frozenset[What], What]]] = {
    "rain": (WET, "rain"),
    "dry": (FALLING, "rain"),
    "umbrella": (FALLING, "rain"),
    "snow": (frozenset({"snow", "sleet", "rain_or_snow"}), "snow"),
    "storm": (frozenset({"storm", "thunder"}), "storm"),
    "hail": (frozenset({"hail"}), "hail"),
    "fog": (frozenset({"fog"}), "fog"),
}
#: All that people ask about.
THINGS: Final = frozenset({*KINDS, "wind", "frost", "sun", "clear", "coat", "suncream"})
CLEAR: Final[frozenset[Sky]] = frozenset({"sunny", "clear-night"})
BRIGHT: Final[frozenset[Sky]] = frozenset({*CLEAR, "partlycloudy"})

#: In percent: when it is likely to rain, when it may, and when it is as good as sure.
LIKELY, MAYBE, SURE = 50, 30, 90
#: In millimetres an hour, and in a day or half a day: what counts as rain, and what may be a few
#: drops.
RAIN, DROPS = 0.2, 0.05
RAINY_DAY, DAMP_DAY = 1.0, 0.2
#: The same for light rain, which is less than this, and for heavy rain.
LIGHT, HEAVY = 1.0, 4.0
LIGHT_DAY, HEAVY_DAY = 2.5, 15.0
#: In km/h: a strong breeze and a fresh one.
WINDY, BREEZY = 38.0, 29.0
#: In °C: when it freezes and when it may, and when a coat is wanted and when it may be.
FREEZES, MAY_FREEZE = 0.0, 3.0
COAT, MAYBE_COAT = 10.0, 15.0
#: In °C: from where on what a service does not name may be snow, and is.
MAYBE_SNOW, SNOW = 2.0, -2.0
#: From which UV index people need sun cream.
UV = 3.0
#: The hours at which people are out, for whom a coat is.
OUT_FROM, OUT_UNTIL = 8, 22
#: How much warmer or colder it must get to be worth saying.
CHANGE = 3
#: In hours: of longer parts, a forecast does not say when in them it rains.
FINE = 3
#: In hours: for how long it must be light for a time to be one of the day.
LIT = 2
HOUR = TimeDelta(hours=1)
HOUR_MS = 3_600_000


@dataclass(frozen=True)
class Daylight:
    """When it is light, by the hour of the day at home. It is as good for the next few days."""

    zone: str
    rises: float = 6.0
    sets: float = 20.0

    @classmethod
    def of(cls, zone: str, rises: Instant | None, sets: Instant | None) -> Daylight:
        light = cls(zone)
        if rises is None or sets is None:
            return light
        return cls(zone, light.hour(rises), light.hour(sets))

    def hour(self, at: Instant) -> float:
        local = at.to_tz(self.zone)  # pyright: ignore[reportUnknownMemberType]
        return local.hour + local.minute / 60

    def dark(self, at: Instant) -> bool:
        return not self.rises <= self.hour(at) < self.sets

    def by_day(self, part: Stretch) -> bool:
        """Whether most of a part of a day is in the light."""
        return not self.dark(part.start + (part.end - part.start) / 2)


@dataclass(frozen=True)
class View:
    """What there is of a forecast for a time, as fine as it goes."""

    period: Period
    parts: tuple[Stretch, ...]
    units: Units
    #: Whether its parts are hours, or a few, which say when it rains.
    timed: bool
    low: float | None
    high: float | None
    #: Whether they are of much more time than was asked about, as a day is when the evening was:
    #: then what is true of them may not be so then.
    wide: bool = False

    @property
    def wind(self) -> float | None:
        """The strongest."""
        return most(part.wind for part in self.parts)


def look(forecast: Forecast, period: Period, today: Date) -> View | None:
    """What a forecast says of a time: by the hour for today, tomorrow and parts of days, and by the
    day for others; None when it says nothing."""
    units = forecast.units
    entry = next((stretch for day, stretch in forecast.days if day == period.date), None)
    halves = _halves(forecast.halves, period)
    hours = _within(forecast.hours, period, enough=0.75)
    soon = period.moment or period.part or period.date <= today.add(days=1)
    if hours and (soon or not (entry or halves)):
        whole_day = None if period.moment or period.part or period.rest else entry
        lows = [whole_day.low] if whole_day and whole_day.low is not None else []
        highs = [whole_day.high] if whole_day and whole_day.high is not None else []
        low, high = least(lows or [h.low for h in hours]), most(highs or [h.high for h in hours])
        timed = all(part.hours <= FINE for part in hours)
        return View(period, hours, units, timed, low, high)
    known = tuple(half.weather for half in halves) or (() if entry is None else (entry,))
    if not known:
        return None
    night = bool(halves) and not any(half.daytime for half in halves)
    said = Period(known[0].start, known[-1].end, period.date, "night" if night else None)
    wide = (period.end - period.start).total("hours") * 2 <= sum(part.hours for part in known)
    low, high = least(part.low for part in known), most(part.high for part in known)
    return View(said, known, units, False, low, high, wide)


def _halves(halves: Iterable[Half], period: Period) -> tuple[Half, ...]:
    """The half days that a time is in. A day has its own night, and not the one before."""
    if period.moment:
        return tuple(h for h in halves if h.weather.start <= period.start < h.weather.end)
    if period.part is None:
        return tuple(h for h in halves if h.date == period.date and h.weather.end > period.start)
    return tuple(h for h in halves if h.weather.start < period.end and h.weather.end > period.start)


def _within(parts: Iterable[Stretch], period: Period, enough: float) -> tuple[Stretch, ...]:
    """The parts of a forecast in a time; none when there are too few of them to speak of it."""
    if period.moment:
        return tuple(part for part in parts if part.start <= period.start < part.end)[:1]
    found = tuple(p for part in parts if (p := part.within(period.start, period.end)) is not None)
    # The hour that has begun is often left out.
    start = min(period.start + HOUR, period.end) if period.rest else period.start
    wanted = (period.end - start).total("hours")
    return found if found and sum(part.hours for part in found) >= wanted * enough else ()


def least(numbers: Iterable[float | None]) -> float | None:
    return min((n for n in numbers if n is not None), default=None)


def most(numbers: Iterable[float | None]) -> float | None:
    return max((n for n in numbers if n is not None), default=None)


def whole(value: float | None) -> int | None:
    """A number as people say it: a half goes up."""
    return None if value is None else math.floor(value + 0.5)


def ms(at: Instant) -> int:
    return at.timestamp(unit="millisecond")


# Rain, snow and the like.


def _fall(part: Stretch, units: Units) -> float | None:
    """How much falls: in an hour of it, or in all of a day or half a day."""
    if part.fall is None:
        return None
    return units.mm(part.fall) / (1 if part.long else part.hours or 1)


def falls(part: Stretch, units: Units) -> Found:
    """What there is in a part of a forecast, and whether it is likely. A name alone does not say
    so: some services call a day snowy when snow is a one in five chance. Others name what is sure
    to come, and say no chance or nought. A name that is not one of rain does not rule it out."""
    named = NAMED.get(part.sky) if part.sky else None
    chance = part.chance or 0
    by_name: Answer = "perhaps" if 0 < chance < LIKELY else "yes"
    if named in FALLING:
        return ((named, by_name),)
    unnamed = _unnamed(part, units)
    if named == "thunder":  # with rain it is a thunderstorm
        return ((named, by_name),) if unnamed is None else (("storm", unnamed[1]),)
    fog: Found = (("fog", "yes"),) if named == "fog" else ()
    return fog if unnamed is None else (*fog, unnamed)


def _unnamed(part: Stretch, units: Units) -> tuple[What, Answer] | None:
    """The rain that a part has by how much falls and how likely that is."""
    fall, chance = _fall(part, units) or 0, part.chance or 0
    enough, some = (RAINY_DAY, DAMP_DAY) if part.long else (RAIN, DROPS)
    if fall < some and chance < MAYBE:
        return None
    return _wet(part, units), "yes" if fall >= enough or chance >= LIKELY else "perhaps"


def _wet(part: Stretch, units: Units) -> What:
    """What falls when something does, by how warm it is."""
    if part.high is None or (warmest := units.celsius(part.high)) > MAYBE_SNOW:
        return "rain"
    return "snow" if warmest <= SNOW else "rain_or_snow"


def falling(kinds: frozenset[What], units: Units) -> There:
    return lambda part: tuple(one for one in falls(part, units) if one[0] in kinds)


def shining(light: Daylight) -> There:
    """Sunshine, with or without clouds."""

    def there(part: Stretch) -> Found:
        lit = part.sky in BRIGHT and (part.long or light.by_day(part))
        return (("sun", "yes"),) if lit else ()

    return there


@dataclass
class Run:
    """A time for which something lasts."""

    what: What
    parts: list[Stretch]
    broken: bool = False

    @property
    def start(self) -> Instant:
        return self.parts[0].start

    @property
    def until(self) -> Instant:
        return self.parts[-1].end


def runs(parts: Iterable[Stretch], there: There, sure: Answer = "yes") -> list[Run]:
    """The times at which there is something, each as one where it hardly stops, and as one that is
    on and off when there are more than two."""
    found: list[Run] = []
    last: dict[What, Run] = {}
    for part in parts:
        for what, likely in there(part):
            if likely != sure:
                continue
            if (run := last.get(what)) is not None and part.start - run.until <= HOUR:
                run.parts.append(part)
            else:
                last[what] = Run(what, [part])
                found.append(last[what])
    each: list[What] = [run.what for run in found]
    often: set[What] = {what for what in each if each.count(what) > 2}
    for kind in often:
        same = [part for run in found if run.what == kind for part in run.parts]
        found = [run for run in found if run.what != kind] + [Run(kind, same, broken=True)]
    return sorted(found, key=lambda run: run.start)


def spell(run: Run, view: View, sure: Answer) -> WeatherSpell:
    known = [fall for part in run.parts if (fall := _fall(part, view.units))]
    chance = max((part.chance or 0 for part in run.parts), default=0)
    light, heavy = (LIGHT_DAY, HEAVY_DAY) if run.parts[0].long else (LIGHT, HEAVY)
    amount: Literal["trace", "light", "heavy"] | None = None
    if sure == "perhaps":
        amount = None if chance else "trace"
    elif run.what == "rain":
        if any(part.sky == "pouring" for part in run.parts) or max(known, default=0) >= heavy:
            amount = "heavy"
        elif known and max(known) < light:
            amount = "light"
    timed = view.timed and not view.period.moment
    start = ms(run.start) if timed and run.start > view.period.start else None
    until = ms(run.until) if timed and run.until < view.period.end else None
    lasting: Literal["throughout", "on_and_off"] | None = "on_and_off" if run.broken else None
    if timed and not (run.broken or start or until or view.period.soon):
        lasting = "throughout"
    only_likely = sure == "perhaps" or not known
    return WeatherSpell(
        what=run.what,
        amount=amount,
        chance=chance if only_likely and 0 < chance < SURE else None,
        from_ms=start,
        until_ms=until,
        lasting=lasting,
    )


def spells(view: View, there: There) -> tuple[Answer, tuple[WeatherSpell, ...]]:
    """What there is of something in a time, or else what there may be."""
    answers: tuple[Answer, Answer] = ("yes", "perhaps")
    for sure in answers:
        if found := runs(view.parts, there, sure):
            return sure, tuple(spell(run, view, sure) for run in found)
    return "no", ()


def next_hour(at: Instant) -> Instant:
    now = ms(at)
    return Instant.from_timestamp(now - now % HOUR_MS + HOUR_MS, unit="millisecond")


def since(spell: WeatherSpell, at: Instant, begun: bool) -> WeatherSpell:
    """A spell as somebody says it who sees whether it has begun: then it has no start; and one that
    has not, though the forecast says so, starts within the hour."""
    soon = ms(next_hour(at))
    if begun:
        if spell.from_ms is None or spell.from_ms > soon:
            return spell
        lasting = spell.lasting or ("throughout" if spell.until_ms is None else None)
        return spell.model_copy(update={"from_ms": None, "lasting": lasting})
    if spell.from_ms is not None or spell.chance is not None:
        return spell
    if spell.until_ms is not None and spell.until_ms <= soon:
        return spell
    lasting = None if spell.lasting == "throughout" else spell.lasting
    return spell.model_copy(update={"from_ms": soon, "lasting": lasting})


# What is said of a time.


def _sky(view: View, light: Daylight) -> dict[str, object]:
    """What the sky is like where nothing falls from it, whether it only mostly is, and whether that
    is after dark. A day is what it is like by daylight, and a night after that."""
    if view.parts[0].long:
        sky = view.parts[0].sky
        night = view.period.part in {"evening", "night"}
        dark = night and light.dark(view.parts[0].start + HOUR)
        return {"sky": None if sky is None or sky in NAMED else _alike(sky), "dark": dark}
    lit = [part for part in view.parts if light.by_day(part)]
    unlit = [part for part in view.parts if not light.by_day(part)]
    night = view.period.part == "night"
    dark = bool(unlit) and (night or sum(part.hours for part in lit) < LIT)
    counted = lit if not dark else unlit if night else view.parts
    time: dict[Sky, float] = {}
    for part in counted:
        if part.sky is not None and part.sky not in NAMED:
            sky = _alike(part.sky)
            time[sky] = time.get(sky, 0) + part.hours
    dry = sum(time.values())
    if not time or dry * 3 < sum(part.hours for part in counted):
        return {"dark": dark}
    top = max(time, key=lambda sky: time[sky])
    share = time[top] / dry
    if share < 0.5 and "sunny" in time:
        return {"sky": "partlycloudy", "dark": dark}
    return {"sky": top, "mostly": share < 0.8 and top in {"sunny", "cloudy"}, "dark": dark}


def _alike(sky: Sky) -> Sky:
    return "sunny" if sky == "clear-night" else sky


def item(view: View, **said: object) -> WeatherItem:
    """The time that a view is of, with what is said of it."""
    period = view.period
    time: dict[str, object] = {}
    if not period.now:
        at = ms(period.start) if period.moment else None
        time = {"iso": period.date.format_iso(), "part": period.part, "at_ms": at}
    return WeatherItem.model_validate({**time, "rest": period.rest, **said})


def report(view: View, light: Daylight) -> WeatherItem:
    """All that people want to know of a time."""
    wind = wind_of(view) if view.wind and view.units.kmh(view.wind) >= WINDY else {}
    if view.period.moment:
        return item(view, **_at(view, light), **wind)
    sure, there = spells(view, falling(SEEN, view.units))
    sky = _sky(view, light)
    if sure == "yes" and not view.timed and len({part.sky for part in view.parts}) == 1:
        named = view.parts[0].sky
        if named in NAMED and there == (WeatherSpell(what=NAMED[named]),):
            sky, there = {"sky": named}, ()  # "rainy", and no more is known of it
    return item(view, **sky, **_degrees(view), spells=there, **wind)


def wind_of(view: View) -> dict[str, object]:
    return {"wind": whole(view.wind), "wind_unit": view.units.speed}


def _degrees(view: View) -> dict[str, object]:
    return {"low": whole(view.low), "high": whole(view.high)}


def _at(view: View, light: Daylight) -> dict[str, object]:
    """The weather at one moment, for which "raining" says it all, where that is likely."""
    part = view.parts[0]
    _, there = spells(view, falling(SEEN, view.units))
    named = NAMED.get(part.sky) if part.sky else None
    sure = named is None or (named, "yes") in falls(part, view.units)
    return {
        "sky": part.sky if sure else None,
        "dark": light.dark(view.period.start),
        "degrees": whole(part.high),
        "spells": tuple(spell for spell in there if not sure or spell.what != named),
    }


def changes(view: View, light: Daylight, now: WeatherItem, at: Instant) -> WeatherItem:
    """What is different in the rest of the day from how it is now: rain, another sky, and warmer or
    colder hours."""
    later = report(view, light)
    low, high = later.low, later.high
    if now.degrees is not None:
        low = low if low is not None and low <= now.degrees - CHANGE else None
        high = high if high is not None and high >= now.degrees + CHANGE else None
    same = later.sky and now.sky and _alike(later.sky) == _alike(now.sky)
    begun = now.sky in NAMED
    there = [since(spell, at, begun) for spell in later.spells] if view.timed else later.spells
    return later.model_copy(
        update={
            "sky": None if same else later.sky,
            "mostly": later.mostly and not same,
            "low": low,
            "high": high,
            "spells": tuple(there),
        }
    )


def together(views: Sequence[View], light: Daylight) -> WeatherItem:
    """Several days as one: what most of them are like, and which of them are wet."""
    each = [report(view, light) for view in views]
    skies = [i.sky for i in each if i.sky is not None]
    top = max(skies, key=skies.count, default=None)
    if top is not None and skies.count(top) * 2 < len(each) and "sunny" in skies:
        top = "partlycloudy"
    days: dict[What, list[str]] = {}
    for view in views:
        sure, there = spells(view, falling(FALLING, view.units))
        for spell in there if sure == "yes" else ():
            wet = days.setdefault("rain" if spell.what == "storm" else spell.what, [])
            wet.extend([view.period.date.format_iso()] if view.period.date else [])
    return span(
        views,
        sky=top,
        mostly=skies.count(top) < len(each) and top in {"sunny", "cloudy"} if top else False,
        low=whole(least(view.low for view in views)),
        high=whole(most(view.high for view in views)),
        spells=_on(days, len(views)),
    )


def _on(days: Mapping[What, Sequence[str]], many: int) -> list[WeatherSpell]:
    """What falls on which of several days, or on every one of them."""
    return [
        WeatherSpell(what=what, lasting="throughout")
        if len(set(on)) == many
        else WeatherSpell(what=what, days=tuple(dict.fromkeys(on)))
        for what, on in days.items()
    ]


def sum_up(views: Sequence[View], items: Sequence[WeatherItem], many: int) -> WeatherItem:
    """What is said of each of several days, said of all of them: the lowest and the highest of
    their numbers, the commonest sky, and the days on which something falls. `many`: how many days
    there are, with those that nothing is said of."""
    skies = [one.sky for one in items if one.sky is not None]
    days: dict[What, list[str]] = {}
    for one in items:
        for there in one.spells:
            if there.amount != "none" and one.iso is not None:
                days.setdefault(there.what, []).append(one.iso)
    found = _on(days, many)
    if not found:
        found = [there for there in items[0].spells if there.amount == "none"]
    return span(
        views,
        sky=max(skies, key=skies.count, default=None),
        low=least(one.low for one in items),
        high=most(one.high for one in items),
        wind=most(one.wind for one in items),
        wind_unit=items[0].wind_unit,
        humidity=most(one.humidity for one in items),
        uv=most(one.uv for one in items),
        spells=found,
    )


def span(views: Sequence[View], **said: object) -> WeatherItem:
    """Several days together, with what is said of them."""
    first, last = views[0].period.date.format_iso(), views[-1].period.date.format_iso()
    return WeatherItem.model_validate({"iso": first, "last": last, **said})


# Yes, perhaps or no.


@dataclass(frozen=True)
class Verdict:
    #: None when the forecast does not say.
    answer: Answer | None
    #: What it goes by.
    reason: WeatherItem


def judge(thing: str, view: View, light: Daylight) -> Verdict:
    """Whether there is something at a time, or whether it calls for something. What a day has, its
    evening may have, and does have when it is so cold all day."""
    verdict = _judge(thing, view, light)
    if not view.wide or verdict.answer != ("no" if thing == "dry" else "yes"):
        return verdict
    limit = {"frost": FREEZES, "coat": COAT}.get(thing)
    if limit is not None and view.high is not None and view.units.celsius(view.high) < limit:
        return verdict
    return replace(verdict, answer="perhaps")


def _judge(thing: str, view: View, light: Daylight) -> Verdict:
    match thing:
        case "wind":
            return _wind(view)
        case "frost":
            answer = None if view.low is None else _frost(view.units.celsius(view.low))
            low = whole(view.low)
            return Verdict(answer, item(view, **{"degrees" if view.period.moment else "low": low}))
        case "coat":
            return _coat(view, light)
        case "suncream":
            uv = most(part.uv for part in view.parts)
            answer = None if uv is None else "yes" if uv >= UV else "no"
            return Verdict(answer, item(view, uv=whole(uv)))
        case "sun":
            return _sun(view, light)
        case "clear":
            return _clear(view, light)
        case _:
            kinds, none = KINDS[thing]
            answer, there = spells(view, falling(kinds, view.units))
            if thing == "dry":
                opposite: dict[Answer, Answer] = {"yes": "no", "perhaps": "perhaps", "no": "yes"}
                answer = opposite[answer]
            return Verdict(answer, item(view, spells=there or (_none(none, view.period),)))


def hardly(view: View, what: str) -> WeatherSpell:
    """How likely rain or snow is that is not to be expected, for one who asks just that. A chance
    is of whatever falls, so it is one of snow only when it is cold."""
    kinds = FALLING if what == "rain" else KINDS[what][0]
    likely = [part for part in view.parts if part.chance and _wet(part, view.units) in kinds]
    if not likely:
        return _none(KINDS[what][1], view.period)
    part = max(likely, key=lambda part: part.chance or 0)
    return WeatherSpell(what=_wet(part, view.units), chance=part.chance)


def _none(what: What, period: Period) -> WeatherSpell:
    until = ms(period.end) if period.soon else None
    return WeatherSpell(what=what, amount="none", until_ms=until)


def _frost(celsius: float) -> Answer:
    return "yes" if celsius <= FREEZES else "perhaps" if celsius <= MAY_FREEZE else "no"


def _chilly(celsius: float) -> Answer:
    return "yes" if celsius < COAT else "perhaps" if celsius < MAYBE_COAT else "no"


def _wind(view: View) -> Verdict:
    if view.wind is None:
        named = any(part.sky in {"windy", "windy-variant"} for part in view.parts)
        return Verdict("yes" if named else None, item(view, sky="windy" if named else None))
    speed = view.units.kmh(view.wind)
    answer: Answer = "yes" if speed >= WINDY else "perhaps" if speed >= BREEZY else "no"
    return Verdict(answer, item(view, **wind_of(view)))


def _coat(view: View, light: Daylight) -> Verdict:
    """By the coldest that it is while people are out, or else because of rain."""
    low, high = view.low, view.high
    out = [p.low for p in view.parts if OUT_FROM <= light.hour(p.start) < OUT_UNTIL]
    if view.timed and not view.period.moment:
        low = least(out) if out else low
    degrees = low if low is not None else high
    if not view.timed and low is not None and high is not None:
        degrees = (low + high) / 2
    answer = None if degrees is None else _chilly(view.units.celsius(degrees))
    wet, there = spells(view, falling(FALLING, view.units))
    if wet == "yes" and answer != "yes":
        return Verdict("yes", item(view, spells=there))
    if view.period.moment:
        return Verdict(answer, item(view, degrees=whole(high)))
    return Verdict(answer, item(view, low=whole(low), high=whole(high)))


def _seen(view: View, light: Daylight) -> WeatherItem:
    """The sky, and what falls from it."""
    seen = report(view, light)
    return item(view, sky=seen.sky, mostly=seen.mostly, dark=seen.dark, spells=seen.spells)


def _clear(view: View, light: Daylight) -> Verdict:
    """Whether there are no clouds for at least half of the time, as for the stars."""
    known = [part for part in view.parts if part.sky]
    if not known:
        return Verdict(None, _seen(view, light))
    if view.period.moment:
        clear, bright = (known[0].sky in skies for skies in (CLEAR, BRIGHT))
    else:
        half = sum(part.hours for part in known) / 2
        clear, bright = (
            sum(part.hours for part in known if part.sky in skies) >= half
            for skies in (CLEAR, BRIGHT)
        )
    return Verdict("yes" if clear else "perhaps" if bright else "no", _seen(view, light))


def _sun(view: View, light: Daylight) -> Verdict:
    reason = _seen(view, light)
    if not any(part.sky for part in view.parts):
        return Verdict(None, reason)
    found = runs(view.parts, shining(light))
    if not found:
        return Verdict("no", reason)
    day = sum(part.hours for part in view.parts if part.long or light.by_day(part))
    if view.period.moment or sum(p.hours for run in found for p in run.parts) * 2 >= day:
        return Verdict("yes", reason)
    return Verdict("perhaps", item(view, spells=tuple(spell(run, view, "yes") for run in found)))
