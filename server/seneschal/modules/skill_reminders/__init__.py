"""`core.skill.reminders`: alarms, reminders and requests for later, by voice
(docs/modules/skill-reminders.md). They are events in one Home Assistant calendar; Seneschal keeps
only up to when everything is done, and in memory what was last asked for in each place."""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import pairwise
from typing import Final, cast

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
    InstantFact,
    IntentMatch,
    ListFact,
    Manifest,
    Module,
    ModuleHost,
    Outcome,
    RequestContext,
    SettingChoice,
    TextFact,
    ToolSpec,
)
from seneschal.api.days import WEEKDAYS
from seneschal.api.formatting import join
from seneschal.api.names import alike, words
from seneschal.modules.skill_reminders.boards import Boards
from seneschal.modules.skill_reminders.book import Book
from seneschal.modules.skill_reminders.entries import (
    ALARM,
    Entry,
    Household,
    Kind,
    called,
    firsts,
)
from seneschal.modules.skill_reminders.outcomes import MANIFEST, WHEN
from seneschal.modules.skill_reminders.rounds import Rounds, as_row
from seneschal.modules.skill_reminders.settings import RemindersSettings
from seneschal.modules.skill_reminders.when import REPEATS, Missing, Reading, When, repeated
from seneschal.modules.skill_reminders.wording import to_hearer

#: How long what was just asked for can be taken back or put right, and a question be answered.
DEED_S: Final = 60.0
#: How far ahead alarms and reminders are looked for.
AHEAD_DAYS: Final = 366
#: What Home Assistant says a calendar must be able to do: add, remove and change.
FEATURES: Final = 7
WHOLE_DAY: Final = ("day", "date", "month")
TONIGHT: Final = "tonight"
#: From which hour on something is this evening, or tonight.
EVENING: Final = 17
SOON: Final = ("hours", "minutes", "seconds")
_CLOCK: Final = ("hour", "minute", "half", "part")
#: The ways to answer "am or pm?".
HALVES: Final = {
    said: half
    for half, ways in {
        "am": ("am", "a m", "a.m.", "morning", "in the morning", "the morning"),
        "pm": (
            "pm",
            "p m",
            "p.m.",
            "evening",
            "in the evening",
            "the evening",
            "afternoon",
            "in the afternoon",
            "the afternoon",
            "at night",
        ),
    }.items()
    for said in ways
}
#: The ways to answer whether only the next one is meant.
SCOPES: Final = {
    said: scope
    for scope, ways in {
        "next": (
            "only the next one",
            "just the next one",
            "the next one",
            "only that one",
            "just that one",
            "that one",
            "just once",
            "only once",
            "once",
            "next",
        ),
        "every": ("all", "all of them", "every one", "every day", "always", "the lot", "for good"),
    }.items()
    for said in ways
}
HOURS: Final = (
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
)
ORDER: Final = ("first", "second", "third", "fourth", "fifth")

type Said = Mapping[str, object]


@dataclass(frozen=True)
class Deed:
    """What was last asked for in a place: the request, and what came of it, if anything did."""

    at: float
    kind: Kind
    said: Said
    entry: Entry | None = None
    #: Whether it was to move one that there is, or was about one: `said` says which.
    moves: bool = False


class RemindersSkill(Module[RemindersSettings]):
    settings_model = RemindersSettings

    def __init__(
        self,
        host: ModuleHost,
        settings: RemindersSettings,
        now: Callable[[], Instant] = Instant.now,
    ) -> None:
        super().__init__(host, settings)
        self._now = now
        self._book = Book(host, settings.calendar or "", self._household, now)
        self.rounds = Rounds(host, self._book, say_again_s=settings.say_again * 60.0, now=now)
        self.boards = Boards(host, settings, self._book, self.rounds, self._household, now=now)
        self._deeds: dict[str, Deed] = {}
        self._work: list[asyncio.Task[None]] = []

    @classmethod
    def manifest(cls) -> Manifest:
        return MANIFEST

    async def start(self) -> None:
        self.boards.start()
        if self.settings.calendar is not None:
            self._work = [
                asyncio.create_task(self._book.follow()),
                asyncio.create_task(self.rounds.go()),
            ]

    async def stop(self) -> None:
        for task in self._work:
            task.cancel()
        await asyncio.gather(*self._work, return_exceptions=True)
        self._work = []
        await self.boards.stop()

    async def _household(self) -> Household:
        people = await self.host.people()
        names = [person.name for person in people]
        return Household(self.host.places.areas(), names, self.host.requests.characters())

    def health(self) -> Health:
        if self.settings.calendar is None:
            return Health.ok()
        if not self.host.home_assistant.connected:
            return Health.down("Home Assistant unreachable")
        if not self._book.here:
            return Health.degraded("the calendar for alarms is not there, not available, or denied")
        if self.rounds.problem:
            return Health.degraded(self.rounds.problem)
        return Health.ok()

    async def setting_choices(self, field: str) -> Sequence[SettingChoice]:
        """The calendars that events can be added to, changed on and removed from."""
        if field != "calendar":
            return []
        found: list[SettingChoice] = []
        states = await self.host.home_assistant.command("get_states")
        for state in cast("list[object]", states) if isinstance(states, list) else []:
            row = as_row(state)
            attributes = as_row(row.get("attributes"))
            entity, features = str(row.get("entity_id")), attributes.get("supported_features")
            if not entity.startswith("calendar.") or not self.host.may_control(entity):
                continue
            if isinstance(features, int) and features & FEATURES == FEATURES:
                name = str(attributes.get("friendly_name") or entity)
                found.append(SettingChoice(value=entity, name=name))
        return sorted(found, key=lambda choice: choice.name.casefold())

    # Requests.

    def not_for(self, tool_id: str, arguments: Said, context: RequestContext) -> Outcome | None:
        """Without a calendar it is asked for nothing. "Half past seven", "cancel that" and "done"
        are for it only just after it asked, set or said something."""
        after, deed = context.after or "", self._deed(context)
        fits = self.settings.calendar is not None
        match tool_id:
            case "core.reminders.instead":
                fits = fits and deed is not None and after.startswith(_ANSWERED)
            case "core.reminders.undo":
                made = deed is not None and deed.entry is not None
                made = made and after.endswith((".set", ".changed"))
                # "Cancel it" is also for the one just spoken of, to which nothing was done.
                told = deed is not None and deed.moves and not arguments.get("undo")
                told = told and after.endswith(_SPOKEN)
                fits = fits and (made or told) and after.startswith(_OURS)
            case "core.reminders.done" | "core.reminders.again":
                # "Tomorrow" and "thanks" are for what was said last, "remind me again" is not.
                last = not after or after in _SAID or bool(arguments.get("again"))
                fits = fits and last and self.rounds.said_at(context.device_id) is not None
            case "core.later.add":
                fits = fits and not self._others(arguments, context)
            case _:
                pass
        return None if fits else Outcome(key=DECLINED)

    async def run(self, tool_id: str, arguments: Said, context: RequestContext) -> Outcome:
        if self.not_for(tool_id, arguments, context) is not None:
            return Outcome(key=DECLINED)
        try:
            return await self._answer(tool_id, arguments, context)
        except HomeAssistantUnavailable:
            if not self.host.home_assistant.connected:
                return Outcome(key="core.ha.unavailable", severity="error")
        except (HomeAssistantError, TimeoutError) as err:
            self.host.logger.warning("the calendar for alarms failed: %s", type(err).__name__)
        return Outcome(key="core.reminders.failed", severity="error")

    async def _answer(self, tool_id: str, said: Said, context: RequestContext) -> Outcome:
        match tool_id:
            case "core.alarms.set":
                return await self._set(Kind.ALARM, said, context)
            case "core.reminders.add":
                if said.get("event"):
                    return Outcome(key="core.reminders.only_times")
                return await self._set(Kind.REMINDER, said, context)
            case "core.alarms.list":
                return await self._list(Kind.ALARM, said, context)
            case "core.reminders.list":
                return await self._list(Kind.REMINDER, said, context)
            case "core.alarms.cancel" | "core.alarms.change" if said.get("one"):
                kind = await self._one_at(said, context)
                if kind is None:  # it may be a timer's name
                    return Outcome(key=DECLINED)
                do = self._cancel if tool_id.endswith("cancel") else self._change
                return await do(kind, said, context)
            case "core.alarms.cancel":
                return await self._cancel(Kind.ALARM, said, context)
            case "core.reminders.cancel":
                return await self._cancel(Kind.REMINDER, said, context)
            case "core.alarms.change":
                return await self._change(Kind.ALARM, said, context)
            case "core.reminders.change":
                return await self._change(Kind.REMINDER, said, context)
            case "core.later.add":
                return await self._later(said, context)
            case "core.later.list" | "core.later.cancel":
                find = self._list if tool_id.endswith("list") else self._cancel
                outcome = await find(Kind.LATER, said, context)
                missed = outcome.key in {"core.later.none", "core.later.not_found"}
                # "What's planned?" is for the calendar when nothing is to be done.
                return Outcome(key=DECLINED) if missed and said.get("loose") else outcome
            case "core.reminders.instead":
                return await self._instead(said, context)
            case "core.reminders.undo":
                return await self._undo(said, context)
            case "core.reminders.done":
                self.rounds.answer(context.device_id)
                return Outcome(key="core.reminders.done")
            case "core.reminders.again":
                return await self._again(said, context)
            case _:
                raise ValueError(f"unknown tool {tool_id}")

    def _at(self, context: RequestContext) -> ZonedDateTime:
        try:
            return self._now().to_tz(context.timezone)  # pyright: ignore[reportUnknownMemberType]
        except TimeZoneNotFoundError:
            return self._now().to_tz("UTC")  # pyright: ignore[reportUnknownMemberType]

    def _reading(self, kind: Kind, context: RequestContext) -> Reading:
        alarm = kind is Kind.ALARM
        return Reading(self._at(context), alarm=alarm, parts=self.settings.parts())

    # Setting one.

    async def _set(self, kind: Kind, said: Said, context: RequestContext) -> Outcome:
        if said.get("unclear"):
            return Outcome(key="core.reminders.unclear", severity="warning")
        if said.get("every") == "rare":  # each month, every other day
            return Outcome(key="core.reminders.only_days", severity="warning")
        if kind is Kind.REMINDER:
            if _text(said, "what") is None:
                ask = Ask(argument="what", words=True)
                return Outcome(key="core.reminders.what", ask=ask)
            if words(_text(said, "what") or "") in _NOTHING:  # "remind me about it"
                return Outcome(key=DECLINED)
        when = self._reading(kind, context).when(said)
        self._note(context, Deed(time.monotonic(), kind, said))
        if isinstance(when, Missing):
            return _missing(kind, when)
        entry = await self._entry(kind, said, when, context)
        if isinstance(entry, Outcome):
            return entry
        await self._book.add(entry)
        self._note(context, Deed(time.monotonic(), kind, said, entry))
        return Outcome(key=f"{_key(kind)}.set", facts=self._facts(entry, context))

    def _others(self, said: Said, context: RequestContext) -> bool:
        """Whether the whole of a request, with its time, is for another tool: "what's the weather
        at seven", "tell everyone that dinner is at eight". Not when that only takes the time for a
        part of a name, or of a sum: "play the radio at eight" plays nothing called that."""
        others = self.host.requests.matches(context.text, context, (LATER,))
        if not others or not any(name in said for name in ("hour", "every")):
            return bool(others)
        seams = _seams(context.text, _text(said, "request") or "")

        def swallows(match: IntentMatch, tool: ToolSpec) -> bool:
            own = () if tool.read_only else tool.verbatim  # what somebody says to others is theirs
            return any(
                isinstance(value, str) and name not in own and _pairs(_every_word(value)) & seams
                for name, value in match.arguments.items()
            )

        return not all(swallows(match, tool) for match, tool in others)

    async def _later(self, said: Said, context: RequestContext) -> Outcome:
        """A request for later, once it is clear that something would understand it."""
        request = (_text(said, "request") or "").strip(" ,.;")
        comes = await self.host.requests.rehearse(request, context)
        before_on = (*_every_word(request)[-1:], "on")
        if comes.instead is not None and before_on in _seams(context.text, request):
            # "Turn the heating on tomorrow": the "on" is the heating's.
            with_on = await self.host.requests.rehearse(f"{request} on", context)
            if with_on.instead is None:
                comes, request = with_on, f"{request} on"
        said = {**said, "request": request}
        if not any(name in said for name in ("hour", "every")) and (comes.instead or comes.reads):
            return Outcome(key=DECLINED)  # "is anyone home tonight?" is for now
        if (why := comes.instead) is not None:
            if why.key.startswith("core.person."):
                return Outcome(key="core.later.personal", severity="warning")
            if not why.key.startswith(("core.ha.no_match", "core.ha.error.")):
                return why
            return Outcome(key="core.later.not_understood", severity="warning", yields=True)
        return await self._set(Kind.LATER, said, context)

    async def _entry(
        self, kind: Kind, said: Said, when: When, context: RequestContext
    ) -> Entry | Outcome:
        text, person = _text(said, "name") or "", _text(said, "who")
        everywhere = bool(said.get("everywhere") or said.get("everyone"))
        if kind is Kind.REMINDER:
            if person is not None:
                known = await self.host.people()
                named = next((p.name for p in known if called(p.name, person)), None)
                if named is None:  # "remind the plumber": nobody here is called that
                    about: dict[str, Fact] = {"person": TextFact(value=person)}
                    key = "core.reminders.unknown_person"
                    return Outcome(key=key, facts=about, severity="warning", yields=True)
                person = named
            text = to_hearer(_what(said, when), own=person is None and not everywhere)
            if not text:
                return Outcome(key=DECLINED)
        elif kind is Kind.LATER:
            text = _text(said, "request") or ""
        elif words(text) == (ALARM,):
            text = ""
        room = _text(said, "room")
        if room is None and not everywhere and person is None:
            room = context.area_id
            if room is None:
                return Outcome(key="core.ask.room", continue_conversation=True)
        rooms = () if room is None else (room,)
        if not self.boards.reach(kind, rooms):
            if kind is Kind.ALARM:
                return Outcome(key="core.alarms.no_satellite", severity="warning")
            return Outcome(key="core.room.unknown", severity="warning")
        character = context.character_id if kind is Kind.LATER else None
        return Entry(kind, when.at, text, person, character, rooms, rule=when.rule)

    async def _instead(self, said: Said, context: RequestContext) -> Outcome:
        """The answer to at what time, or another time for what was just set."""
        deed = self._deed(context)
        if deed is None:
            return Outcome(key=DECLINED)
        if deed.moves:
            to = {f"to_{n}": value for n, value in said.items() if n not in {"every", "scope"}}
            scope = {"scope": said["scope"]} if "scope" in said else {}
            return await self._change(deed.kind, {**deed.said, **to, **scope}, context)
        together = {**_without(deed.said, said), **said}
        if deed.entry is None:
            return await self._set(deed.kind, together, context)
        when = self._reading(deed.kind, context).when(together)
        if isinstance(when, Missing):
            return _missing(deed.kind, when)
        found = await self._made(deed.entry)
        if found is None:
            return Outcome(key=f"{_key(deed.kind)}.not_found", severity="warning")
        new = replace(deed.entry, at=when.at, rule=when.rule)
        await self._book.change(found, new, every=found.rule is not None)
        self._note(context, Deed(time.monotonic(), deed.kind, together, new))
        return Outcome(key=f"{_key(deed.kind)}.changed", facts=self._facts(new, context))

    async def _undo(self, said: Said, context: RequestContext) -> Outcome:
        deed = self._deed(context)
        if deed is not None and deed.moves:
            scope = {"scope": said["scope"]} if "scope" in said else {}
            return await self._cancel(deed.kind, {**deed.said, **scope}, context)
        found = await self._made(deed.entry) if deed and deed.entry else None
        if deed is None or found is None:
            return Outcome(key=DECLINED)
        await self._book.remove(found, every=found.rule is not None)
        self._deeds.pop(_where(context), None)
        return Outcome(key=f"{_key(deed.kind)}.cancelled", facts=_one(found))

    async def _made(self, entry: Entry) -> Entry | None:
        """An entry as the calendar has it, with its ID, which Home Assistant does not tell when it
        is added. When two are the same, either will do."""
        there = await self._book.look(entry.at.subtract(minutes=1), entry.at.add(minutes=2))
        what = (entry.kind, entry.text.casefold(), entry.person, entry.rooms)
        return next(
            (
                e
                for e in there
                if e.at == entry.at and (e.kind, e.text.casefold(), e.person, e.rooms) == what
            ),
            None,
        )

    # What there is.

    async def _coming(self, kind: Kind, context: RequestContext) -> list[Entry]:
        """Every one that is still to come, the soonest first, each day of one that repeats."""
        now = self._at(context)
        found = await self._book.look(now, now.add(days=AHEAD_DAYS))
        return [e for e in found if e.kind is kind and not e.all_day and e.at > now]

    def _on(
        self, entries: list[Entry], kind: Kind, said: Said, context: RequestContext
    ) -> list[Entry]:
        """Those on the day that was named, if one was; "tonight" leaves out the rest of today."""
        if not any(name in said for name in WHOLE_DAY):
            return entries
        tonight = said.get("day") == TONIGHT
        reading = self._reading(kind, context)
        day = reading.now.date() if tonight else reading.day(said)
        return [e for e in entries if e.at.date() == day and (e.at.hour >= EVENING or not tonight)]

    async def _list(self, kind: Kind, said: Said, context: RequestContext) -> Outcome:
        coming = await self._coming(kind, context)
        found = firsts(self._on(coming, kind, said, context))
        if kind is Kind.ALARM and context.area_id is not None:
            here = [e for e in found if not e.rooms or context.area_id in e.rooms]
            found = here or found
        if found and _text(said, "name" if kind is Kind.ALARM else "what") is not None:
            found = [e for e in found if _fits(e, said)]
            if not found:
                return Outcome(key=f"{_key(kind)}.not_found", severity="warning")
        if not found:
            return Outcome(key=f"{_key(kind)}.none")
        found = found[:1] if said.get("next") else found
        if len(found) == 1:  # "it", from now on
            which = {"which": _id(found[0])}
            self._note(context, Deed(time.monotonic(), kind, which, moves=True))
        facts: dict[str, Fact] = {"things": _things(found), "count": CountFact(value=len(found))}
        return Outcome(key=f"{_key(kind)}.list", facts=facts)

    # Cancelling and changing one.

    async def _one_at(self, said: Said, context: RequestContext) -> Kind | None:
        """What "the half six one" is: an alarm if there is one then, or else a reminder."""
        for kind in (Kind.ALARM, Kind.REMINDER):
            coming = await self._coming(kind, context)
            if self._on([e for e in coming if _fits(e, said)], kind, said, context):
                return kind
        return None

    async def _meant(self, kind: Kind, said: Said, context: RequestContext) -> Entry | Outcome:
        """The one that is meant; or the question which, or that there is none."""
        coming = await self._coming(kind, context)
        key = _key(kind)
        if not coming:
            return Outcome(key=f"{key}.none", severity="warning")
        if (which := _text(said, "which")) is not None:
            chosen = next((e for e in coming if _id(e) == which), None)
            return chosen or Outcome(key=f"{key}.not_found", severity="warning")
        fits = [e for e in coming if _fits(e, said)]
        fits = firsts(self._on(fits, kind, said, context))
        if not fits:
            return Outcome(key=f"{key}.not_found", severity="warning")
        if said.get("next"):
            return fits[0]
        if len(fits) > 1 and kind is Kind.ALARM and context.area_id is not None:
            # "My alarm" is that of this room, where there is one.
            fits = [e for e in fits if context.area_id in e.rooms] or fits
        if len(fits) == 1:
            return fits[0]
        ask = Ask(argument="which", choices=_choices(fits))
        return Outcome(key=f"{key}.which", facts={"things": _things(fits)}, ask=ask)

    def _scope(self, entry: Entry, kind: Kind, said: Said) -> str | Outcome:
        """Whether only one of an entry that repeats is meant, or every one."""
        if entry.rule is None:
            return "next"
        if (scope := _text(said, "scope")) is not None:
            return scope
        if any(name in said for name in WHOLE_DAY):
            return "next"
        facts = {**_one(entry), "every": TextFact(value=_every(entry.rule))}
        ask = Ask(argument="scope", choices=SCOPES)
        return Outcome(key=f"{_key(kind)}.which_days", facts=facts, ask=ask)

    async def _cancel(self, kind: Kind, said: Said, context: RequestContext) -> Outcome:
        if (every := _text(said, "all")) is not None:
            return await self._cancel_all(kind, context, sure=every == "sure")
        entry = await self._meant(kind, said, context)
        if isinstance(entry, Outcome):
            return entry
        scope = self._scope(entry, kind, said)
        if isinstance(scope, Outcome):
            return scope
        return await self._gone(entry, kind, every=scope == "every")

    async def _gone(self, entry: Entry, kind: Kind, *, every: bool) -> Outcome:
        await self._book.remove(entry, every=every)
        key, facts = _key(kind), _one(entry)
        if every and entry.rule is not None:
            facts["every"] = TextFact(value=_every(entry.rule))
            return Outcome(key=f"{key}.cancelled.every", facts=facts)
        return Outcome(key=f"{key}.cancelled", facts=facts)

    async def _cancel_all(self, kind: Kind, context: RequestContext, *, sure: bool) -> Outcome:
        found = firsts(await self._coming(kind, context))
        if not found:
            return Outcome(key=f"{_key(kind)}.none", severity="warning")
        if len(found) == 1:
            return await self._gone(found[0], kind, every=found[0].rule is not None)
        facts: dict[str, Fact] = {"count": CountFact(value=len(found))}
        if not sure:
            facts["things"] = _things(found)
            ask = Ask(argument="all", yes="sure")
            return Outcome(key=f"{_key(kind)}.which_all", facts=facts, ask=ask)
        for entry in found:
            await self._book.remove(entry, every=entry.rule is not None)
        return Outcome(key=f"{_key(kind)}.cancelled.all", facts=facts)

    async def _change(self, kind: Kind, said: Said, context: RequestContext) -> Outcome:
        entry = await self._meant(kind, said, context)
        if isinstance(entry, Outcome):
            return entry
        to = {name: said[f"to_{name}"] for name in WHEN if f"to_{name}" in said}
        if not any(name in to for name in (*WHOLE_DAY, *SOON)):
            # On the day that it is on.
            to |= {"date": entry.at.day, "month": entry.at.month}
        elif not any(name in to for name in (*_CLOCK, *SOON)):
            to |= {"hour": entry.at.hour or 24, "minute": entry.at.minute}
        when = self._reading(kind, context).when(to)
        if isinstance(when, Missing):
            self._note(
                context, Deed(time.monotonic(), kind, {**said, "which": _id(entry)}, moves=True)
            )
            if when is Missing.TIME:
                return Outcome(key=f"{_key(kind)}.what_time", continue_conversation=True)
            outcome = _missing(kind, when)
            if when is Missing.HALF:
                ask = Ask(argument="to_half", choices=HALVES)
                return outcome.model_copy(update={"ask": ask})
            return outcome
        scope = self._scope(entry, kind, said)
        if isinstance(scope, Outcome):
            return scope
        new = replace(entry, at=when.at)
        await self._book.change(entry, new, every=scope == "every")
        if scope != "every":
            new = replace(new, rule=None)
        facts = self._facts(new, context)
        facts.pop("rooms", None)
        return Outcome(key=f"{_key(kind)}.changed", facts=facts)

    # What was just said.

    async def _again(self, said: Said, context: RequestContext) -> Outcome:
        heard = self.rounds.said_at(context.device_id)
        if heard is None:
            return Outcome(key=DECLINED)
        if not any(name in said for name in WHEN):
            said = {"minutes": self.settings.snooze}
        when = self._reading(Kind.REMINDER, context).when(said)
        if isinstance(when, Missing):
            outcome = _missing(Kind.REMINDER, when)
            return outcome.model_copy(update={"continue_conversation": False})
        entry = replace(heard.entry, at=when.at, uid=None, recurrence=None, rule=None)
        await self._book.add(entry)
        self.rounds.answer(context.device_id)
        return Outcome(key="core.reminders.again", facts=_one(entry))

    # Memory.

    def _note(self, context: RequestContext, deed: Deed) -> None:
        kept = {w: d for w, d in self._deeds.items() if time.monotonic() - d.at <= DEED_S}
        self._deeds = {**kept, _where(context): deed}

    def _deed(self, context: RequestContext) -> Deed | None:
        deed = self._deeds.get(_where(context))
        return deed if deed is not None and time.monotonic() - deed.at <= DEED_S else None

    def _facts(self, entry: Entry, context: RequestContext) -> dict[str, Fact]:
        facts = _one(entry)
        if entry.rule is not None:
            facts["every"] = TextFact(value=_every(entry.rule))
        if entry.rooms and entry.rooms != (context.area_id,):
            names = {area.id: area.name for area in self.host.places.areas()}
            facts["rooms"] = ListFact(items=tuple(names.get(r, r) for r in entry.rooms))
        if entry.person is not None:
            facts["person"] = TextFact(value=entry.person)
        return facts


#: The reminders that somebody may answer.
_SAID: Final = ("core.reminders.due", "core.reminders.late")
#: What is no thing to be reminded of by itself.
_NOTHING: Final = (("it",), ("that",), ("this",), ("something",))
#: "Remind everyone that dinner is at seven" is about seven, and for then.
_AT_THAT_TIME: Final = ("is", "are", "s", "starts", "start", "begins", "begin", "leaves", "ends")
_OURS: Final = ("core.alarms.", "core.reminders.", "core.later.")
LATER: Final = "core.later.add"
#: After these, a time alone is an answer, or puts right what was just set.
_ANSWERED: Final = tuple(
    f"{ours}{name}"
    for ours in _OURS
    for name in ("what_time", "which_half", "past", "set", "changed", "list", "which_days")
)
#: After these, "it" is the one that was spoken of.
_SPOKEN: Final = (".list", ".which_days")


def _what(said: Said, when: When) -> str:
    """What is to be remembered, with the time where that is part of it."""
    text = _text(said, "what") or ""
    if said.get("that") and words(text)[-1:] and words(text)[-1] in _AT_THAT_TIME:
        hour, minute = when.at.hour % 12 or 12, when.at.minute
        half = "am" if when.at.hour < 12 else "pm"
        text += f" at {hour}:{minute:02} {half}" if minute else f" at {hour} {half}"
    return text


_WORD: Final = re.compile(r"[^\W_]+(?:['\u2019][^\W_]+)*")


def _pairs(said: Sequence[str]) -> set[tuple[str, str]]:
    return set(pairwise(said))


def _every_word(text: str) -> list[str]:
    """Also the small ones, which `words` leaves out."""
    return _WORD.findall(text.casefold())


def _seams(text: str, request: str) -> set[tuple[str, str]]:
    """The last word of a request and the first of its time, or the other way round, as said."""
    said, asked = _every_word(text), _every_word(request)
    found: set[tuple[str, str]] = set()
    size = len(asked)
    for start in range(len(said) - size + 1):
        if said[start : start + size] == asked:
            before, after = said[max(start - 1, 0) : start + 1], said[start + size - 1 :][:2]
            found |= _pairs(before) | _pairs(after)
    return found


def _key(kind: Kind) -> str:
    return {Kind.ALARM: "core.alarms", Kind.LATER: "core.later"}.get(kind, "core.reminders")


def _missing(kind: Kind, why: Missing) -> Outcome:
    if why is Missing.HALF:
        ask = Ask(argument="half", choices=HALVES)
        return Outcome(key=f"{_key(kind)}.which_half", ask=ask)
    if why is Missing.TIME:
        return Outcome(key=f"{_key(kind)}.what_time", continue_conversation=True)
    return Outcome(key=f"{_key(kind)}.past", severity="warning", continue_conversation=True)


def _without(old: Said, new: Said) -> dict[str, object]:
    """What was said before, but for the time or the day that is said anew. "In the evening" only
    says more of the time."""
    gone: set[str] = set()
    if any(name in new for name in SOON):
        gone = set(WHEN)
    if "hour" in new:  # "seven in the evening", "make it eight": that is in the evening too
        gone |= {"hour", "minute", *SOON}
    if any(name in new for name in ("half", "part")):
        gone |= {"half", "part"}
    if any(name in new for name in (*WHOLE_DAY, "every")):
        gone |= {*WHOLE_DAY, "every", *SOON}
    return {name: value for name, value in old.items() if name not in gone}


def _fits(entry: Entry, said: Said) -> bool:
    """Whether an entry may be what is called so and is at that time."""
    asked = words(_text(said, "name") or _text(said, "what") or "")
    have = words(entry.text)
    if asked and not all(any(alike(a, h) for h in have) for a in asked):
        return False
    at, minute = entry.at.hour, said.get("minute") or 0
    hour = said.get("hour")
    if not isinstance(hour, int) or not isinstance(minute, int):
        return True
    if minute < 0:
        hour, minute = hour - 1, minute + 60
    half = said.get("half") or {"morning": "am", None: None}.get(_text(said, "part"), "pm")
    hours = {hour % 24} if hour > 12 or hour == 0 else {hour % 12, hour % 12 + 12}
    if half is not None:
        hours = {h for h in hours if (h >= 12) == (half == "pm")} or hours
    return at in hours and entry.at.minute == minute


def _choices(entries: Sequence[Entry]) -> dict[str, str]:
    """The ways to say which of several is meant: its place, its name, its time or its day, where
    no other has the same."""
    ways: dict[str, list[str]] = {}
    for entry in entries:
        half = "am" if entry.at.hour < 12 else "pm"
        day = WEEKDAYS[entry.at.day_of_week().value - 1]
        called = [day, f"on {day}"]
        for clock in _clocks(entry.at.hour, entry.at.minute):
            called += [clock, f"{clock} {half}", f"{clock}{half}"]
        if entry.text:
            called += [entry.text, f"{entry.text} {ALARM}"]
        for way in called:
            for said in (way, f"the {way} one", f"at {way}"):
                ways.setdefault(said.casefold(), []).append(_id(entry))
    choices = {way: ids[0] for way, ids in ways.items() if len(set(ids)) == 1}
    for place, entry in zip(ORDER, entries, strict=False):
        for said in (place, f"the {place}", f"the {place} one"):
            choices.setdefault(said, _id(entry))
    return choices


def _spoken(title: str) -> str:
    """A title within a sentence, without the capital letter that it begins with in the calendar."""
    first = title.split(" ", 1)[0]
    return title[:1].lower() + title[1:] if first[1:].islower() or len(first) == 1 else title


def _one(entry: Entry) -> dict[str, Fact]:
    """What an alarm is called or a reminder is of, and when it is."""
    name = _thing(entry).name if entry.kind is Kind.ALARM else _spoken(entry.text)
    at = InstantFact.of(entry.at.to_instant())
    return {"what": TextFact(value=name), "when": at}


def _clocks(hour: int, minute: int) -> tuple[str, ...]:
    """The ways that a time is said and written, without its half of the day."""
    hour, after = hour % 12 or 12, hour % 12 + 1
    if minute == 0:
        return str(hour), HOURS[hour - 1], f"{hour} o'clock", f"{HOURS[hour - 1]} o'clock"
    written = f"{hour}:{minute:02}", f"{hour} {minute}"
    past = {15: ("quarter past", hour), 30: ("half past", hour), 45: ("quarter to", after)}
    if minute not in past:
        return written
    words_, of = past[minute]
    return *written, f"{words_} {of}", f"{words_} {HOURS[of - 1]}"


def _things(entries: Sequence[Entry]) -> AgendaFact:
    return AgendaFact(items=tuple(map(_thing, entries)))


def _thing(entry: Entry) -> AgendaItem:
    name = _spoken(entry.text)
    if entry.kind is Kind.ALARM:
        name = f"{name} {ALARM}".strip()
    elif entry.person is not None:
        name = f"{entry.person}: {name}"
    at = entry.at.to_instant().timestamp(unit="millisecond")
    return AgendaItem(iso=entry.at.date().format_iso(), name=name, at_ms=at)


def _every(rule: str) -> str:
    """The days that a rule repeats on, as people say them."""
    days = repeated(
        day for day in WEEKDAYS if day[:2].upper() in rule.partition("BYDAY=")[2].split(";")[0]
    )
    if "FREQ=DAILY" in rule:
        return "every day"
    if days == REPEATS["weekdays"]:
        return "every weekday"
    if days == REPEATS["weekends"]:
        return "every weekend"
    if "FREQ=WEEKLY" in rule and days:
        return f"every {join([day.title() for day in days])}"
    return "again and again"


def _id(entry: Entry) -> str:
    return f"{entry.uid}|{entry.recurrence or ''}|{entry.at.to_instant().timestamp()}"


def _where(context: RequestContext) -> str:
    return context.device_id or context.conversation_id or ""


def _text(said: Said, name: str) -> str | None:
    value = said.get(name)
    return value.strip() or None if isinstance(value, str) else None


__all__ = ["RemindersSettings", "RemindersSkill"]
