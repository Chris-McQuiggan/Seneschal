"""What comes of each question, from what Home Assistant says of the weather."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field

from seneschal.api import (
    DateFact,
    Fact,
    InstantFact,
    Outcome,
    TextFact,
    WeatherFact,
    WeatherItem,
    WeatherSpell,
)
from seneschal.modules.skill_weather import judging
from seneschal.modules.skill_weather.forecast import Forecast, Station, Stretch
from seneschal.modules.skill_weather.judging import (
    Answer,
    Daylight,
    Found,
    There,
    Verdict,
    View,
    What,
)
from seneschal.modules.skill_weather.outcomes import FEELS, HOT
from seneschal.modules.skill_weather.when import Clock, Period, When

#: Of so many days or fewer, each is described.
FEW = 2
#: What people ask of all day, and how much of the day is all of it.
WHOLE = frozenset(judging.KINDS) - {"dry"}
MOST_OF_IT = 0.8


class Reply(Exception):
    """A request that ends early, with its reply."""

    def __init__(self, key: str, **more: object) -> None:
        super().__init__(key)
        self.outcome = Outcome.model_validate({"key": key, **more})


@dataclass(frozen=True)
class Asked:
    """A question, for the one that follows it."""

    tool: str
    what: str = ""
    #: Its time, as it was said.
    times: Mapping[str, object] = field(default_factory=dict[str, object])
    place: str | None = None
    #: Other arguments.
    more: Mapping[str, object] = field(default_factory=dict[str, object])
    at: float = 0.0


@dataclass(frozen=True)
class Outlook:
    """All that there is to answer a question from."""

    station: Station
    #: The place, when it is not home.
    place: str | None
    now: Stretch | None
    forecast: Forecast
    clock: Clock
    light: Daylight

    def view(self, period: Period) -> View | None:
        if period.now:
            now, units = self.now, self.station.units
            return View(period, (now,), units, True, now.low, now.high) if now else None
        return judging.look(self.forecast, period, self.clock.today)

    def views(self, when: When) -> list[View]:
        """What there is for each of some times. Raises `Reply` when there is nothing for any."""
        found = [view for period in when.periods if (view := self.view(period)) is not None]
        if found:
            return found
        last = self.forecast.last(self.clock.zone)
        if last is None or all(period.now for period in when.periods):
            raise Reply("core.weather.unavailable", severity="error")
        if when.periods[0].date <= last:
            raise Reply("core.weather.unknown", severity="warning")
        facts = {"until": DateFact.of(last)}
        raise Reply("core.weather.too_far", severity="warning", facts=facts)

    def fact(self, items: Sequence[WeatherItem], span: str | None = None) -> WeatherFact:
        return WeatherFact.model_validate({"items": items, "place": self.place, "span": span})

    def days(self, views: Sequence[View], when: When) -> WeatherFact:
        """Several days: each of a weekend, and more of them as one."""
        if len(views) <= FEW:
            each = [judging.report(view, self.light) for view in views]
            return self.fact(each, when.span if when.span == "weekend" else None)
        return self.fact([judging.together(views, self.light)], _span(views, when))

    def feels(self, celsius: float | None) -> dict[str, Fact]:
        if celsius is None:
            return {}
        words = next((word for most, word in FEELS if celsius <= most), HOT)
        return {"feels": TextFact(value=words)}

    def begun(self, there: There) -> bool:
        """Whether there is something now, as somebody at the window sees."""
        return self.now is not None and bool(there(self.now))


def _span(views: Sequence[View], when: When) -> str | None:
    """What several days are called, when the forecast has all of them."""
    return when.span if len(views) == len(when.periods) else None


def _warmest(views: Sequence[View]) -> float | None:
    highest = judging.most(view.high for view in views)
    return None if highest is None else views[0].units.celsius(highest)


# What it is like.


def report(asked: Asked, outlook: Outlook) -> Outcome:
    when = outlook.clock.said(asked.times)
    first = (when or outlook.clock.unsaid()).periods[0]
    if when is None or first.now or (first.rest and when.span is None):
        if outlook.now is not None:
            return _now(outlook, None if first.now else when or outlook.clock.unsaid())
        when = outlook.clock.unsaid()
    views = outlook.views(when)
    if len(views) == 1 and when.span != "weekend":
        weather = outlook.fact([judging.report(views[0], outlook.light)])
        key = "core.weather.day"
    else:
        weather, key = outlook.days(views, when), "core.weather.days"
    return Outcome(key=key, facts={"weather": weather, **outlook.feels(_warmest(views))})


def _now(outlook: Outlook, when: When | None) -> Outcome:
    """What it is like now, and later where there is a forecast: what is different in the rest of
    the day, or in the evening the night and tomorrow."""
    clock, light = outlook.clock, outlook.light
    period = Period(clock.at, clock.at, clock.today, now=True)
    view = outlook.view(period)
    assert view is not None
    assert outlook.now is not None
    now = judging.report(view, light)
    facts: dict[str, Fact] = {"now": outlook.fact([now])}
    views = [v for p in when.periods if (v := outlook.view(p)) is not None] if when else []
    if len(views) == 1 and views[0].period.date == clock.today and views[0].period.part is None:
        later = judging.changes(views[0], light, now, clock.at)
        facts["later"] = WeatherFact(items=(later,))
    elif views:
        facts["later"] = WeatherFact(items=tuple(judging.report(view, light) for view in views))
    return Outcome(key="core.weather.now", facts={**facts, **outlook.feels(_warmest([view]))})


# Yes, perhaps or no.


def expect(asked: Asked, outlook: Outlook) -> Outcome:
    when = outlook.clock.said(asked.times) or outlook.clock.unsaid()
    views = outlook.views(when)
    verdicts = [(view, _judged(asked.what, view, outlook)) for view in views]
    known = [(view, verdict) for view, verdict in verdicts if verdict.answer is not None]
    if not known:
        raise Reply("core.weather.unknown", severity="warning")
    answers: tuple[Answer, ...] = ("yes", "perhaps", "no")
    if asked.what == "dry":  # one wet day is enough
        answers = ("no", "perhaps", "yes")
    answer = next(one for one in answers if any(v.answer == one for _, v in known))
    chosen = [(view, verdict) for view, verdict in known if verdict.answer == answer]
    if asked.more.get("whole") and answer == "yes" and asked.what in WHOLE:
        if len(views) == 1 and not views[0].timed:  # it does not say for how long
            return report(asked, outlook)
        answer = "yes" if _all_along(views, [verdict for _, verdict in chosen]) else "no"
    all_of_it = [view for view, _ in chosen]
    reasons = [verdict.reason for _, verdict in chosen]
    if when.span is None or (len(reasons) <= FEW and answer != answers[-1]):
        reason = outlook.fact(reasons)
    else:
        item = judging.sum_up(all_of_it, reasons, len(when.periods))
        reason = outlook.fact([item], _span(all_of_it, when))
    if len(views) == 1:
        wind = judging.wind_of(views[0]) if asked.what == "wind" else {}
        all_known = judging.report(views[0], outlook.light)
        weather = outlook.fact([all_known.model_copy(update=wind)])
    else:
        weather = outlook.days(views, when)
    facts = {
        "what": TextFact(value=asked.what),
        "reason": reason,
        "weather": weather,
        **outlook.feels(_warmest(all_of_it)),
    }
    now = ".now" if when.periods[0].now and answer != "perhaps" else ""
    ends = next((spell.until_ms for spell in reasons[0].spells), None)
    if now and answer == "yes" and ends is not None:
        facts["until"] = InstantFact(epoch_ms=ends)
    return Outcome(key=f"core.weather.{answer}{now}", facts=facts)


def _all_along(views: Sequence[View], found: Sequence[Verdict]) -> bool:
    """Whether what was found is there for most of a day, or on each of several."""
    if len(views) > 1:
        return len(found) == len(views)
    start, end = judging.ms(views[0].period.start), judging.ms(views[0].period.end)
    lasts = [(s.until_ms or end) - (s.from_ms or start) for s in found[0].reason.spells]
    return max(lasts, default=0) >= MOST_OF_IT * (end - start)


def _judged(what: str, view: View, outlook: Outlook) -> Verdict:
    """What to make of a time: of now and of the rest of today by what somebody at the window sees,
    who asks whether it rains and gets the time that it stops."""
    verdict = judging.judge(what, view, outlook.light)
    if what not in judging.KINDS or not (view.period.now or view.period.rest):
        return verdict
    there = judging.falling(judging.KINDS[what][0], view.units)
    begun = outlook.begun(there)
    if not begun and view.period.now:
        return verdict
    rest = outlook.view(outlook.clock.rest()) if view.period.now else view
    said: Sequence[WeatherSpell] = ()
    if rest is not None:
        _, said = judging.spells(rest, there)
        if rest.timed:
            said = [judging.since(spell, outlook.clock.at, begun) for spell in said]
    if begun and (not said or said[0].from_ms is not None):
        # The forecast knows nothing of what falls now.
        assert outlook.now is not None
        said = [WeatherSpell(what=what_falls) for what_falls, _ in there(outlook.now)]
    if view.period.now:
        said = said[:1]
    if not said:
        return verdict
    answer: Answer | None = verdict.answer
    if begun:
        answer = "no" if what == "dry" else "yes"
    return Verdict(answer, verdict.reason.model_copy(update={"spells": tuple(said)}))


# When it starts, and when it stops.


def _there(what: str, outlook: Outlook) -> There:
    """What counts as the thing that somebody waits for."""
    units = outlook.station.units
    if what in judging.KINDS:
        return judging.falling(judging.KINDS[what][0], units)
    if what == "sun":
        return judging.shining(outlook.light)

    def there(part: Stretch) -> Found:
        if what == "frost":
            cold = part.low is not None and units.celsius(part.low) <= judging.FREEZES
            return (("frost", "yes"),) if cold else ()
        strong = part.wind is not None and units.kmh(part.wind) >= judging.WINDY
        return (("wind", "yes"),) if strong else ()

    return there


def _ahead(outlook: Outlook) -> Iterator[View]:
    """Every day of the forecast from now on."""
    clock, last = outlook.clock, outlook.forecast.last(outlook.clock.zone)
    day = clock.today
    while last is not None and day <= last:
        if (view := outlook.view(clock.day(day))) is not None:
            yield view
        day = day.add(days=1)


def when(asked: Asked, outlook: Outlook) -> Outcome:
    there = _there(asked.what, outlook)
    if asked.more.get("stops"):
        return _stops(asked, there, outlook)
    views, begun = list(_ahead(outlook)), outlook.begun(there)
    what: dict[str, Fact] = {"what": TextFact(value=asked.what)}
    answers: tuple[Answer, ...] = ("yes", "perhaps")
    for sure in answers:
        for view in views:
            if not (found := judging.runs(view.parts, there, sure)):
                continue
            spell = judging.spell(found[0], view, sure)
            if view.period.rest and view.timed:
                spell = judging.since(spell, outlook.clock.at, begun)
            elif view.timed and spell.from_ms is None and spell.lasting != "throughout":
                # It is not there the evening before, so it starts at midnight.
                spell = spell.model_copy(update={"from_ms": judging.ms(found[0].start)})
            item = judging.item(view, spells=(spell,))
            if sure == "yes":
                facts = {**what, "weather": outlook.fact([item])}
                return Outcome(key="core.weather.starts", facts=facts)
            all_of_it = outlook.fact([judging.report(view, outlook.light)])
            facts = {**what, "reason": outlook.fact([item]), "weather": all_of_it}
            return Outcome(key="core.weather.perhaps", facts=facts)
    last = outlook.forecast.last(outlook.clock.zone)
    if last is None:
        raise Reply("core.weather.unavailable", severity="error")
    none = WeatherSpell(what=_name(asked.what), amount="none")
    today, until = outlook.clock.today.format_iso(), last.format_iso()
    item = WeatherItem(iso=today, last=until, spells=(none,))
    facts = {**what, "weather": outlook.fact([item]), "until": DateFact.of(last)}
    return Outcome(key="core.weather.not_in_sight", facts=facts)


def _name(what: str) -> What:
    names: dict[str, What] = {"sun": "sun", "wind": "wind", "frost": "frost"}
    return names.get(what) or judging.KINDS[what][1]


def _stops(asked: Asked, there: There, outlook: Outlook) -> Outcome:
    what: dict[str, Fact] = {"what": TextFact(value=asked.what)}
    at, hours = outlook.clock.at, outlook.forecast.hours
    if not outlook.begun(there):
        if outlook.now is None:
            raise Reply("core.weather.unavailable", severity="error")
        now = _now(outlook, None).facts["now"]
        return Outcome(key="core.weather.stops.none", facts={**what, "weather": now})
    if outlook.place:
        what["place"] = TextFact(value=outlook.place)
    ahead = [part for part in hours if part.end > at]
    if not ahead:
        raise Reply("core.weather.unknown", severity="warning")
    found = judging.runs(ahead, there)
    end = judging.next_hour(at)
    if found and found[0].start <= end:
        end = found[0].until
    if end >= ahead[-1].end:
        until = DateFact.of(outlook.clock.date_of(ahead[-1].end))
        return Outcome(key="core.weather.not_in_sight.end", facts={**what, "until": until})
    return Outcome(key="core.weather.stops", facts={**what, "at": InstantFact.of(end)})


# How warm, how windy.


def measure(asked: Asked, outlook: Outlook) -> Outcome:
    clock = outlook.clock
    when = clock.said(asked.times) or When(clock.unsaid().periods[:1])
    views = outlook.views(when)
    what: dict[str, Fact] = {"what": TextFact(value=asked.what)}
    if len(views) > 1 and asked.what in judging.KINDS:
        weather = _chances(asked, outlook, when)
        return Outcome(key="core.weather.measured", facts={**what, "weather": weather})
    if (day := _peak(asked.what, views)) is not None:
        views = [day]
    items = [item for view in views if (item := _measured(asked.what, view)) is not None]
    if not items:
        raise Reply("core.weather.unknown", severity="warning")
    if len(items) == 1:
        weather = outlook.fact(items if day is None else [_dated(items[0])])
    else:
        weather = outlook.fact(
            [judging.sum_up(views, items, len(when.periods))], _span(views, when)
        )
    degrees = least = judging.least(view.low for view in views)
    if asked.what != "low" or least is None:
        degrees = judging.most(view.high for view in views)
    celsius = None if degrees is None else outlook.station.units.celsius(degrees)
    warmth = outlook.feels(celsius) if asked.what in {"temperature", "low", "high"} else {}
    return Outcome(key="core.weather.measured", facts={**what, "weather": weather, **warmth})


def _peak(what: str, views: Sequence[View]) -> View | None:
    """The first of several days on which it is as cold, warm or windy as it gets. None when each
    is alike, or when somebody asks about all of them."""

    def much(view: View) -> float | None:
        match what:
            case "low":
                return None if view.low is None else -view.low
            case "high":
                return view.high
            case "wind":
                return view.wind
            case "uv":
                return judging.most(part.uv for part in view.parts)
            case _:
                return None

    known = [(most, view) for view in views if (most := much(view)) is not None]
    if len({judging.whole(most) for most, _ in known}) < 2:
        return None
    return max(known, key=lambda one: one[0])[1]


def _chances(asked: Asked, outlook: Outlook, when: When) -> WeatherFact:
    """How likely rain or snow is on several days: the days on which it is to be expected, else
    those on which it may come, else those with any chance of it. Of many of these it is the one on
    which it is likeliest."""
    views = outlook.views(when)
    there = judging.falling(_kinds(asked.what), outlook.station.units)
    found: dict[Answer, list[WeatherItem]] = {"yes": [], "perhaps": [], "no": []}
    sure: list[View] = []
    for view in views:
        answer, spells = judging.spells(view, there)
        spells = spells or (judging.hardly(view, asked.what),)
        found[answer].append(_dated(judging.item(view, spells=spells)))
        sure += [view] if answer == "yes" else []
    if len(sure) > FEW:
        item = judging.sum_up(sure, found["yes"], len(when.periods))
        return outlook.fact([item], _span(sure, when))
    items = found["yes"] or found["perhaps"] or [one for one in found["no"] if _chance(one)]
    if not items:
        none = judging.span(views, spells=found["no"][0].spells)
        return outlook.fact([none], _span(views, when))
    return outlook.fact(items if len(items) <= FEW else [max(items, key=_chance)])


def _chance(item: WeatherItem) -> int:
    return max((spell.chance or 0 for spell in item.spells), default=0)


def _dated(item: WeatherItem) -> WeatherItem:
    """With its day, also for what is left of today, as one of several."""
    return item.model_copy(update={"rest": False})


def _kinds(what: str) -> frozenset[What]:
    """What counts for how likely something is: for rain it is whatever falls."""
    return judging.FALLING if what == "rain" else judging.KINDS[what][0]


def _measured(what: str, view: View) -> WeatherItem | None:
    """What was asked for, at one time; None when the forecast does not say."""
    low, high = judging.whole(view.low), judging.whole(view.high)
    said: dict[str, object] = {}
    match what:
        case "temperature" | "low" | "high" if view.period.moment:
            said = {"degrees": high if high is not None else low}
        case "temperature":
            said = {"low": low, "high": high}
        case "low":
            said = {"low": low}
        case "high":
            said = {"high": high}
        case "wind":
            said = judging.wind_of(view)
        case "humidity":
            damp = [part.humidity for part in view.parts if part.humidity is not None]
            said = {"humidity": judging.whole(sum(damp) / len(damp)) if damp else None}
        case "uv":
            said = {"uv": judging.whole(judging.most(part.uv for part in view.parts))}
        case _:
            _, spells = judging.spells(view, judging.falling(_kinds(what), view.units))
            return judging.item(view, spells=spells or (judging.hardly(view, what),))
    known = any(value is not None for name, value in said.items() if name != "wind_unit")
    return judging.item(view, **said) if known else None
