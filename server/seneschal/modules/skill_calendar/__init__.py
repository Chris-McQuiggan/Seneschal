"""`core.skill.calendar`: what is on, when something is, whether a day is free, and adding
something, by voice (docs/modules/skill-calendar.md). The calendars are Home Assistant's;
Seneschal keeps nothing of them, only what was last spoken of in each place, in memory."""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace

from whenever import Instant, TimeZoneNotFoundError, ZonedDateTime

from seneschal.api import (
    DECLINED,
    AgendaFact,
    AgendaItem,
    Ask,
    CountFact,
    Fact,
    Health,
    HomeAssistantError,
    HomeAssistantUnavailable,
    KnownPerson,
    ListFact,
    Manifest,
    Module,
    ModuleHost,
    Outcome,
    RequestContext,
    SettingChoice,
    TextFact,
)
from seneschal.api.names import alike, joined, same, words
from seneschal.modules.skill_calendar.diary import Calendar, Can, Diary, Event, Read, Slot
from seneschal.modules.skill_calendar.outcomes import MANIFEST
from seneschal.modules.skill_calendar.settings import CalendarSettings, Use
from seneschal.modules.skill_calendar.times import Clock, Window

#: How often the calendars are looked at for the Health page, and how soon again when one is
#: missing.
CHECK_S = 900.0
CHECK_AGAIN_S = 60.0
AWAY_S = 10.0
#: How long what was last spoken of in a place counts there, and what was just added can be taken
#: back or put right.
SPOKEN_S = 600.0
DEED_S = 60.0
#: How far ahead something is looked for.
AHEAD_DAYS = 366
#: Where no more than this many things are left after those read at once, they are read too.
FEW = 1
#: The most things of different names that are said when several are called what was asked for.
NEAR = 3
_OF = re.compile(r"['\u2019]s?$", re.IGNORECASE)
_BEFORE = re.compile(r"^(?:the|my|our|an?|some)\s+", re.IGNORECASE)
#: After these, a day or a name alone asks the same once more.
ASKED = (
    "core.calendar.agenda",
    "core.calendar.nothing_on",
    "core.calendar.free",
    "core.calendar.busy",
)
#: After these, a time alone answers, or puts right what was added.
ADDING = ("core.calendar.which_day", "core.calendar.what_time", "core.calendar.added")
WHEN = ("day", "date", "month", "part")
TIMES = (
    "hour",
    "minute",
    "half",
    "to_hour",
    "to_minute",
    "to_half",
    "length",
    "all_day",
    "onwards",
)

type Said = Mapping[str, object]


class Reply(Exception):
    """A request that ends early, with its reply."""

    def __init__(self, outcome: Outcome) -> None:
        super().__init__(outcome.key)
        self.outcome = outcome


@dataclass(frozen=True)
class Whose:
    """The calendars that a request is about."""

    entities: tuple[str, ...]
    #: Whether there is one more that is private, which whoever asks may not hear.
    hidden: bool = False


@dataclass(frozen=True)
class Deed:
    """Something that was just added."""

    at: float
    calendar: str
    title: str
    slot: Slot
    said: Said


@dataclass(frozen=True)
class Asked:
    """The last request in a place."""

    at: float
    tool: str
    said: Said


class CalendarSkill(Module[CalendarSettings]):
    settings_model = CalendarSettings

    def __init__(
        self, host: ModuleHost, settings: CalendarSettings, now: Callable[[], Instant] = Instant.now
    ) -> None:
        super().__init__(host, settings)
        self._now = now
        self._diary = Diary(host)
        #: What the calendars are called and can do, as they were found last.
        self._known: dict[str, Calendar] | None = None
        self._asked: dict[str, Asked] = {}
        self._deeds: dict[str, Deed] = {}
        self._watching: asyncio.Task[None] | None = None

    @classmethod
    def manifest(cls) -> Manifest:
        return MANIFEST

    async def start(self) -> None:
        self._watching = asyncio.create_task(self._watch())

    async def stop(self) -> None:
        if self._watching is not None:
            self._watching.cancel()
            await asyncio.gather(self._watching, return_exceptions=True)

    async def _watch(self) -> None:
        while self.settings.calendars:
            wait = await self._check()
            await asyncio.sleep(wait)

    async def _check(self) -> float:
        """Look which calendars there are; how long until the next look."""
        try:
            await self._look()
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            if not self.host.home_assistant.connected:  # which the core has said already
                return AWAY_S
            self.host.logger.info("the calendars cannot be read: %s", err)
            return CHECK_AGAIN_S
        return CHECK_AGAIN_S if self._missing() else CHECK_S

    async def _look(self) -> dict[str, Calendar]:
        self._known = {one.entity_id: one for one in await self._diary.all()}
        return self._known

    def _missing(self) -> list[str]:
        if self._known is None:
            return []
        found = {entity for entity, one in self._known.items() if one.here}
        return [self._name(entity) for entity in self.settings.calendars if entity not in found]

    def _name(self, entity: str) -> str:
        known = (self._known or {}).get(entity)
        return known.name if known else entity.partition(".")[2].replace("_", " ")

    def health(self) -> Health:
        if not self.settings.calendars:
            return Health.ok()
        if not self.host.home_assistant.connected:
            return Health.down("Home Assistant unreachable")
        if missing := self._missing():
            return Health.degraded(f"{', '.join(missing)}: not there, not available, or denied")
        return Health.ok()

    async def setting_choices(self, field: str) -> Sequence[SettingChoice]:
        if field not in {"calendars", "add_to"}:
            return []
        found = await self._look()
        return [
            SettingChoice(value=one.entity_id, name=one.name)
            for one in found.values()
            if field == "calendars"
            or (one.entity_id in self.settings.calendars and Can.ADD in one.can)
        ]

    # Requests.

    def not_for(self, tool_id: str, arguments: Said, context: RequestContext) -> Outcome | None:
        """Without a calendar it is asked for nothing. "And on Friday?" is for it only just after it
        said what is on or was asked to add something."""
        after = context.after or ""
        fits = bool(self.settings.calendars)
        if tool_id == "core.calendar.undo":
            fits = fits and after.startswith("core.calendar.added") and bool(self._deed(context))
        elif tool_id == "core.calendar.other":
            fits = fits and self._last(context) is not None
            fits = fits and after.startswith((*ASKED, *ADDING))
        return None if fits else Outcome(key=DECLINED)

    async def run(self, tool_id: str, arguments: Said, context: RequestContext) -> Outcome:
        if self.not_for(tool_id, arguments, context) is not None:
            return Outcome(key=DECLINED)
        try:
            return await self._answer(tool_id, arguments, context)
        except Reply as reply:
            return reply.outcome
        except (HomeAssistantError, HomeAssistantUnavailable, TimeoutError) as err:
            if arguments.get("maybe"):  # perhaps it is about something else
                return Outcome(key=DECLINED)
            return self._failed(err)

    def _failed(self, err: Exception) -> Outcome:
        if isinstance(err, HomeAssistantUnavailable):
            if not self.host.home_assistant.connected:
                return Outcome(key="core.ha.unavailable", severity="error")
        else:
            self.host.logger.warning("a calendar does not answer: %s", type(err).__name__)
        return Outcome(key="core.calendar.failed", severity="error")

    async def _answer(self, tool_id: str, said: Said, context: RequestContext) -> Outcome:
        if tool_id == "core.calendar.undo":
            return await self._undo(context)
        if tool_id == "core.calendar.other":
            return await self._other(said, context)
        if where := _where(context):
            self._asked = {w: a for w, a in self._asked.items() if _lately(a.at, SPOKEN_S)}
            self._asked[where] = Asked(time.monotonic(), tool_id, said)
        match tool_id:
            case "core.calendar.agenda":
                return await self._agenda(said, context)
            case "core.calendar.next":
                return await self._next(said, context)
            case "core.calendar.find":
                return await self._find(said, context)
            case "core.calendar.free":
                return await self._agenda(said, context, free=True)
            case "core.calendar.add":
                return await self._add(said, context)
            case _:
                raise ValueError(f"unknown tool {tool_id}")

    def _clock(self, context: RequestContext) -> Clock:
        try:
            return Clock(self._now().to_tz(context.timezone))  # pyright: ignore[reportUnknownMemberType]
        except TimeZoneNotFoundError:
            return Clock(self._now().to_tz("UTC"))  # pyright: ignore[reportUnknownMemberType]

    # Whose calendars.

    async def _whose(self, said: Said, context: RequestContext, *, anyones: bool = False) -> Whose:
        """The calendars that a request is about. With nobody named those are everyone's, or with
        `anyones` all that whoever asks may hear."""
        used = self.settings.calendars
        speaker = context.person
        own = speaker is not None and speaker.source == "voice"

        def allowed(entity: str) -> bool:
            use = used[entity]
            return not use.private or (own and speaker is not None and use.person == speaker.id)

        def chosen(*entities: str) -> Whose:
            heard = tuple(filter(allowed, entities))
            return Whose(heard, hidden=len(heard) < len(entities))

        shared = [entity for entity, use in used.items() if use.person is None]
        if name := _text(said, "who"):
            return chosen(*await self._named(name))
        if said.get("whose") == "mine" and len(shared) < len(used):
            if speaker is None:
                raise Reply(Outcome(key="core.ask.person", continue_conversation=True))
            return chosen(*(e for e, use in used.items() if use.person in {None, speaker.id}))
        if anyones:
            return Whose(tuple(filter(allowed, used)))
        if not shared:  # a home where each calendar is somebody's
            return Whose(tuple(entity for entity, use in used.items() if not use.private))
        return Whose(tuple(shared))

    async def _named(self, name: str) -> list[str]:
        """The calendars of a person, or the one of that name. Somebody who has none, or whom nobody
        knows, is not for the calendar."""
        asked = words(_OF.sub("", name.strip()))
        used = self.settings.calendars

        def called(other: str) -> bool:
            have = words(other)
            return len(have) == len(asked) and all(map(alike, asked, have))

        people: Sequence[KnownPerson] = await self.host.people()
        for person in people:
            if called(person.name) and (
                own := [e for e, use in used.items() if use.person == person.id]
            ):
                return own
        found = [entity for entity in used if called(self._name(entity))]
        if not found:
            raise Reply(Outcome(key=DECLINED))
        return found

    # What is on.

    async def _read(self, whose: Whose, start: ZonedDateTime, end: ZonedDateTime) -> Read:
        if not whose.entities:
            raise Reply(Outcome(key="core.calendar.private", severity="warning"))
        return await self._diary.read(whose.entities, start, end)

    def _partly(self, key: str, facts: dict[str, Fact], read: Read) -> Outcome:
        if not read.missing:
            return Outcome(key=key, facts=facts)
        missing = ListFact(items=tuple(map(self._name, read.missing)))
        return Outcome(key=f"{key}.partly", facts={**facts, "missing": missing})

    async def _agenda(self, said: Said, context: RequestContext, *, free: bool = False) -> Outcome:
        clock = self._clock(context)
        window = clock.window(said) or clock.window({"day": "today"})
        if window is None:
            return Outcome(key=DECLINED)
        whose = await self._whose(said, context)
        from_ = clock.midnight(clock.today) if window.today else window.start
        read = await self._read(whose, from_, window.end)
        start, end = window.start.to_instant(), window.end.to_instant()
        events = [event for event in read.events if event.overlaps(start, end)]
        facts: dict[str, Fact] = {"when": TextFact(value=window.phrase)}
        if not events:
            if whose.hidden:  # "nothing" would not be true
                raise Reply(Outcome(key="core.calendar.private", severity="warning"))
            if free:
                return self._partly("core.calendar.free", facts, read)
            if read.events and window.today and "part" not in said and not read.missing:
                return Outcome(key="core.calendar.nothing_on.more", facts=facts)
            return self._partly("core.calendar.nothing_on", facts, read)
        facts["count"] = CountFact(value=len(events), unit="thing")
        after = int(_text(said, "after") or 0)
        many = self.settings.read_at_once
        many = len(events) if len(events) - after <= many + FEW else many
        now, more = events[after : after + many], max(0, len(events) - after - many)
        items = tuple(_item(event, window) for event in now)
        facts["things"] = AgendaFact(items=items)
        days = {day for item in items if (day := item.date()) is not None}
        if window.several and len(days) == 1:
            # "What's on this week?" "On Friday, the dentist": the week alone would not say when.
            facts["when"] = TextFact(value=clock.phrase(days.pop()))
        if free:
            return Outcome(key="core.calendar.busy", facts=facts)
        if more:
            facts["more"] = CountFact(value=more)
            ask = Ask(argument="after", yes=str(after + many))
            return Outcome(key="core.calendar.agenda.more", facts=facts, ask=ask)
        if after:
            return Outcome(key="core.calendar.agenda.rest", facts=facts)
        return self._partly("core.calendar.agenda", facts, read)

    async def _ahead(self, whose: Whose, clock: Clock) -> Read:
        """What is on from now on, for a year."""
        read = await self._read(whose, clock.now, clock.midnight(clock.today.add(days=AHEAD_DAYS)))
        return replace(read, events=tuple(e for e in read.events if e.end > clock.now))

    async def _next(self, said: Said, context: RequestContext) -> Outcome:
        clock = self._clock(context)
        whose = await self._whose(said, context)
        read = await self._ahead(whose, clock)
        coming = next((event for event in read.events if event.start > clock.now), None)
        if coming is None:
            if whose.hidden:
                raise Reply(Outcome(key="core.calendar.private", severity="warning"))
            return self._partly("core.calendar.nothing_ahead", {}, read)
        return self._partly("core.calendar.next", {"things": _agenda_of(coming)}, read)

    async def _find(self, said: Said, context: RequestContext) -> Outcome:
        what = _BEFORE.sub("", (_text(said, "what") or "").strip())
        # "When is Sam's dentist appointment?" is about Sam's, where Sam has a calendar.
        whose = await self._whose({**said, "whose": ""}, context, anyones=True)
        read = await self._ahead(whose, self._clock(context))
        found = self._called(what, read.events)
        if not found:
            if said.get("maybe"):  # perhaps it is about something else
                return Outcome(key=DECLINED)
            if whose.hidden:
                raise Reply(Outcome(key="core.calendar.private", severity="warning"))
            return self._partly("core.calendar.not_found", {"what": TextFact(value=what)}, read)
        first = found[0]
        if said.get("where"):
            facts: dict[str, Fact] = {"things": _agenda_of(first)}
            if first.place is None:
                return Outcome(key="core.calendar.found.no_place", facts=facts)
            place = TextFact(value=first.place.replace("\n", ", "))
            return Outcome(key="core.calendar.found.place", facts={**facts, "place": place})
        return Outcome(key="core.calendar.found", facts={"things": _agenda_of(*found[:NEAR])})

    def _called(self, what: str, events: Sequence[Event]) -> list[Event]:
        """The next of each thing that is called what was said: by its whole name, else by a part of
        it, else by the name of its calendar, else by a name that only sounds like it."""
        asked = words(what)
        rest = tuple(w for w in asked if w not in {"appointment", "day", "next"}) or asked
        titles = [(event, words(event.title)) for event in events]

        def having(fits: Callable[[str, str], bool]) -> list[Event]:
            return [
                event
                for event, have in titles
                if all(any(fits(a, h) for h in have) for a in rest) or joined(rest, have)
            ]

        exact = [e for e, have in titles if len(have) == len(asked) and all(map(same, asked, have))]
        named = [
            event
            for event in events
            if len(have := words(self._name(event.calendar))) == len(rest)
            and all(map(same, rest, have))
        ]
        found = exact or having(same) or named[:1] or having(alike)
        firsts: dict[str, Event] = {}
        for event in found:
            firsts.setdefault(event.title.casefold(), event)
        return list(firsts.values())

    # Putting something on.

    async def _add(self, said: Said, context: RequestContext) -> Outcome:
        clock = self._clock(context)
        what = _BEFORE.sub("", (_text(said, "what") or "").strip())
        if not what:
            return Outcome(key=DECLINED)
        named = TextFact(value=what)
        calendar = await self._to(said, context)
        days = clock.day(said)
        if days is None:
            return Outcome(
                key="core.calendar.which_day", facts={"what": named}, continue_conversation=True
            )
        if days[0] < days[1]:
            said = {**said, "all_day": "yes"} if "hour" not in said else said
        slot = clock.slot(said, days)
        if slot is None:
            when = TextFact(value=clock.phrase(days[0]))
            facts: dict[str, Fact] = {"what": named, "when": when}
            return Outcome(key="core.calendar.what_time", facts=facts, continue_conversation=True)
        title = what[:1].upper() + what[1:]
        await self._diary.add(calendar.entity_id, title, slot)
        self._note(context, Deed(time.monotonic(), calendar.entity_id, title, slot, said))
        return Outcome(key="core.calendar.added", facts={"things": _of(title, slot)})

    async def _to(self, said: Said, context: RequestContext) -> Calendar:
        """The calendar for something new: the person's whose it is said to be for, else
        everyone's."""
        used: Mapping[str, Use] = self.settings.calendars
        known = await self._look()
        shared = [entity for entity, use in used.items() if use.person is None]
        first = [self.settings.add_to] if self.settings.add_to else []
        order = [*first, *shared] or [e for e, use in used.items() if not use.private]
        if name := _text(said, "who"):
            order = await self._named(name)
        elif said.get("whose") == "mine" and len(shared) < len(used):
            if context.person is None:
                raise Reply(Outcome(key="core.ask.person", continue_conversation=True))
            own = [e for e, use in used.items() if use.person == context.person.id]
            order = own or order
        for entity in order:
            if (one := known.get(entity)) is not None and one.here and Can.ADD in one.can:
                return one
        raise Reply(Outcome(key="core.calendar.read_only", severity="warning"))

    def _note(self, context: RequestContext, deed: Deed) -> None:
        if where := _where(context):
            self._deeds = {w: d for w, d in self._deeds.items() if _lately(d.at, DEED_S)}
            self._deeds[where] = deed

    def _deed(self, context: RequestContext) -> Deed | None:
        deed = self._deeds.get(_where(context) or "")
        return deed if deed is not None and _lately(deed.at, DEED_S) else None

    def _last(self, context: RequestContext) -> Asked | None:
        asked = self._asked.get(_where(context) or "")
        return asked if asked is not None and _lately(asked.at, SPOKEN_S) else None

    async def _undo(self, context: RequestContext) -> Outcome:
        deed = self._deed(context)
        if deed is None:
            return Outcome(key=DECLINED)
        facts: dict[str, Fact] = {"things": _of(deed.title, deed.slot)}
        known = await self._look()
        one = known.get(deed.calendar)
        if one is None or Can.REMOVE not in one.can:
            return Outcome(key="core.calendar.stays", severity="warning", facts=facts)
        if not await self._diary.take_off(deed.calendar, deed.title, deed.slot):
            return Outcome(key="core.calendar.stays", severity="warning", facts=facts)
        self._deeds.pop(_where(context) or "", None)
        return Outcome(key="core.calendar.removed", facts=facts)

    async def _other(self, said: Said, context: RequestContext) -> Outcome:
        """The last request with what is said now: another day or somebody else, the answer to what
        was asked, or what was meant instead."""
        last, deed = self._last(context), self._deed(context)
        if last is None:
            return Outcome(key=DECLINED)
        old = {name: value for name, value in last.said.items() if name != "after"}
        new = {name: value for name, value in said.items() if name != "again"}
        adding = last.tool == "core.calendar.add"
        if adding and deed is not None and (context.after or "").startswith("core.calendar.added"):
            old = dict(deed.said)
        for names in (WHEN, TIMES, ("whose", "who")):
            if any(name in new for name in names) and not _adds_to(names, new):
                old = {name: value for name, value in old.items() if name not in names}
        if "hour" in new and "hour" in last.said and str(old.get("part")).endswith("morning"):
            del old["part"]  # "at nine in the morning?", "and at five?"
        together = {**old, **new}
        if not adding or not (context.after or "").startswith("core.calendar.added"):
            return await self._answer(last.tool, together, context)
        if deed is None:
            return Outcome(key=DECLINED)
        # The new one first: when that fails, what was said to be there still is.
        calendar = (await self._look()).get(deed.calendar)
        if calendar is None or Can.REMOVE not in calendar.can:
            facts: dict[str, Fact] = {"things": _of(deed.title, deed.slot)}
            return Outcome(key="core.calendar.stays", severity="warning", facts=facts)
        outcome = await self._answer(last.tool, together, context)
        if outcome.key != "core.calendar.added":
            return outcome
        if not await self._diary.take_off(deed.calendar, deed.title, deed.slot):
            facts = {"things": _of(deed.title, deed.slot)}
            return Outcome(key="core.calendar.stays", severity="warning", facts=facts)
        return outcome.model_copy(update={"key": "core.calendar.added.instead"})


def _adds_to(names: tuple[str, ...], new: Said) -> bool:
    """Whether what is said now only says more of the time: "in the morning"."""
    return names == WHEN and set(new) & set(WHEN) == {"part"}


def _item(event: Event, window: Window) -> AgendaItem:
    """Something that is on, on the first of the days asked about that it takes place on."""
    day = max(event.start.date(), window.start.date())
    iso = day.format_iso()
    if event.all_day:
        return AgendaItem(iso=iso, name=event.title)
    if event.start >= window.start:
        return AgendaItem(iso=iso, name=event.title, at_ms=_ms(event.start))
    ends = _ms(event.end) if event.end.date() == day else None
    return AgendaItem(iso=iso, name=event.title, until_ms=ends)


def _agenda_of(*events: Event) -> AgendaFact:
    items = (
        AgendaItem(
            iso=event.start.date().format_iso(),
            name=event.title,
            at_ms=None if event.all_day else _ms(event.start),
        )
        for event in events
    )
    return AgendaFact(items=tuple(items))


def _of(title: str, slot: Slot) -> AgendaFact:
    at = None if slot.all_day else _ms(slot.start)
    return AgendaFact(items=(AgendaItem(iso=slot.start.date().format_iso(), name=title, at_ms=at),))


def _ms(at: ZonedDateTime) -> int:
    return at.to_instant().timestamp(unit="millisecond")


def _where(context: RequestContext) -> str | None:
    """The satellite, or else the chat, that a request comes from."""
    return context.device_id or context.conversation_id


def _lately(at: float, within: float) -> bool:
    return time.monotonic() - at <= within


def _text(said: Said, name: str) -> str | None:
    value = said.get(name)
    return value.strip() or None if isinstance(value, str) else None


__all__ = ["CalendarSettings", "CalendarSkill"]
