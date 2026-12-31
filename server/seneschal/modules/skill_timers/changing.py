"""What people want of the timers that run: to cancel one, pause it, give it more time, or hear how
long is left (docs/modules/skill-timers.md).

The lists say which timers there are, and so which one is meant. That one is cancelled, paused or
changed by its ID. How long is left Home Assistant's own agent says, asked in words of its own that
are for that very timer; so it is told what a list cannot do. The rest is done here: asking which,
telling of several, taking back what was just done, and what is said of one that has rung.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import takewhile
from typing import Literal

from whenever import Instant, TimeDelta

from seneschal.api import (
    DECLINED,
    Ask,
    CountFact,
    DurationFact,
    Fact,
    HomeAssistantError,
    ModuleHost,
    Outcome,
    RequestContext,
    SatellitePlace,
    TextFact,
    TimersFact,
)
from seneschal.modules.skill_timers.lists import (
    Here,
    Status,
    Timer,
    TimerLists,
    about,
    clock,
    lengths,
)
from seneschal.modules.skill_timers.ringing import LONGEST_S
from seneschal.modules.skill_timers.words import STATUS, Way, Words, words_for

#: Starts a timer like one there was, for so many seconds.
type Again = Callable[[int, RequestContext], Awaitable[Outcome]]
#: What was done to a timer.
type Did = Way | Literal["start"]

#: What comes of asking Home Assistant for a timer that it does not find, or finds several of.
NOT_FOUND = "core.ha.error.failed_to_handle"
#: What comes of each thing that is asked for. Home Assistant's outcomes, so that a character says
#: the same whoever understood the request.
STARTED = "core.ha.done.timer_started"
CANCELLED = "core.ha.done.timer_cancelled"
PAUSED = "core.ha.done.timer_paused"
CHANGED = "core.ha.done.timer_changed"
DONE: Mapping[Way, str] = {
    "cancel": CANCELLED,
    "pause": PAUSED,
    "resume": "core.ha.done.timer_resumed",
    "add": CHANGED,
    "take": CHANGED,
    "left": "core.ha.query_answer.timer",
}
#: The action of a timer list for each.
ACTIONS: Mapping[Way, str] = {
    "cancel": "cancel_timer",
    "pause": "pause_timer",
    "resume": "unpause_timer",
    "add": "add_time",
    "take": "subtract_time",
}
#: What becomes of a timer.
AFTER: Mapping[Way, Status] = {"pause": "paused", "resume": "active"}
#: Which ways to change a timer, by the `way` argument, give it more time or less.
BY: Mapping[str | None, Way] = {"add": "add", "take": "take"}
#: What takes each back.
OPPOSITE: Mapping[Did, Way] = {
    "start": "cancel",
    "pause": "resume",
    "resume": "pause",
    "add": "take",
    "take": "add",
}
#: After these replies "it" is a timer; after a timer was started or changed, a length alone puts
#: that right: "no, fifteen minutes".
ABOUT_TIMERS = ("core.timer.", "core.ha.done.timer_", "core.ha.query_answer.timer")
STARTING = frozenset({STARTED, CHANGED, "core.timer.started", "core.timer.started_ringing"})
#: Said in the other rooms that a timer rings in.
RINGS = "core.timer.finished"
#: For how long, in seconds, "stop the timer" and "five more minutes" are for one that has rung
#: rather than for another that runs; for how long the latter is when none does; and for how long it
#: is told that one of a name has rung.
JUST_RUNG_S = 60.0
RUNG_S = 300.0
OVER_S = 3600.0
#: How long the timers that a place spoke of last are remembered, in seconds.
REMEMBERED_S = 600.0


@dataclass(frozen=True)
class Request:
    """A request about running timers, with what there is to know of them."""

    arguments: Mapping[str, object]
    context: RequestContext
    words: Words
    here: Here
    #: All of them, those that finished not long ago as well.
    timers: Sequence[Timer]

    @property
    def running(self) -> list[Timer]:
        return [t for t in self.timers if t.running]

    def text(self, name: str) -> str | None:
        return text(self.arguments, name)

    @property
    def of_length(self) -> int:
        """How long the timer that is meant was started for; 0 when that was not said."""
        return seconds(self.arguments, "of_")

    @property
    def nth(self) -> int | None:
        """The place of the timer that is meant among those spoken of last, from 1."""
        nth = self.arguments.get("nth")
        return nth if isinstance(nth, int) else None

    @property
    def names_one(self) -> bool:
        """Whether something in it tells the timer that is meant from others."""
        said = ("timer", "name", "room", "newest", "other", "every")
        told = self.of_length > 0 or self.nth is not None
        return told or any(self.text(name) is not None for name in said)

    @property
    def for_all(self) -> bool:
        """Whether it is for every timer that it may mean: it says so, or it is the answer to
        which."""
        said = (self.text("every"), self.text("timer"))
        return self.text("it") in {"them", "paused"} or any(s is not None for s in said)


@dataclass(frozen=True)
class Deed:
    """What a request did to timers, or told of them (`left`)."""

    way: Did
    #: None for one that was just started: Home Assistant does not say its ID, so that is found
    #: once it is on the lists.
    timer_ids: tuple[str, ...] | None
    #: How much more time they got, or less, in seconds.
    amount: int = 0
    #: What starts one like each that was cancelled, for what was left of it.
    again: tuple[tuple[int, Again], ...] = ()


@dataclass(frozen=True)
class Spoken:
    """The timers last spoken of in a place, and what was done to them: in one turn of the
    conversation, which may have been several requests in one sentence."""

    at: Instant
    turn: int | None
    deeds: tuple[Deed, ...]

    @property
    def timer_ids(self) -> set[str]:
        return {timer_id for deed in self.deeds for timer_id in deed.timer_ids or ()}


def text(values: Mapping[str, object], name: str) -> str | None:
    value = values.get(name)
    return value.strip() or None if isinstance(value, str) else None


def seconds(arguments: Mapping[str, object], prefix: str = "") -> int:
    """A length from its `hours`, `minutes` and `seconds` arguments."""
    total = 0
    for name, scale in (("hours", 3600), ("minutes", 60), ("seconds", 1)):
        value = arguments.get(prefix + name)
        if isinstance(value, int | float) and not isinstance(value, bool):
            total += round(value * scale)
    return total


def lasting(total: float) -> DurationFact:
    return DurationFact(ms=round(total * 1000))


def done(outcome: Outcome) -> bool:
    """Whether Home Assistant did what it was asked."""
    return outcome.key == "core.ha.done" or outcome.key.startswith("core.ha.done.")


class Changing:
    """Which timer a request means, and what becomes of it."""

    def __init__(
        self,
        host: ModuleHost,
        lists: TimerLists,
        start_like: Callable[[Timer], Again],
        hush: Callable[[SatellitePlace], Awaitable[bool]],
        snooze_s: int,
    ) -> None:
        self._host = host
        self._lists = lists
        self._start_like = start_like
        #: Stops a satellite that rings; whether it did, or had until just now.
        self._hush = hush
        #: After how long something rings again when nobody says it.
        self._snooze_s = snooze_s
        #: By satellite or chat.
        self._spoken: dict[str, Spoken] = {}

    def spoke_of(self, context: RequestContext, deed: Deed) -> None:
        """Note which timers are "it" from now on, or with others of the same turn "them"."""
        now, place = Instant.now(), _place(context)
        self._spoken = {
            where: s
            for where, s in self._spoken.items()
            if (now - s.at).total("seconds") < REMEMBERED_S
        }
        before = self._spoken.get(place)
        same = before is not None and context.turn is not None and before.turn == context.turn
        deeds = before.deeds if before is not None and same else ()
        self._spoken[place] = Spoken(now, context.turn, (*deeds, deed))

    def started(self, context: RequestContext, timer_id: str | None = None) -> None:
        """Note a timer that was started just now, which "cancel that" cancels."""
        self.spoke_of(context, Deed("start", None if timer_id is None else (timer_id,)))

    def _settle(self, request: Request) -> None:
        """Find those that were started here since the lists were read last: the newest ones."""
        place = _place(request.context)
        spoken = self._spoken.get(place)
        if spoken is None or all(deed.timer_ids is not None for deed in spoken.deeds):
            return
        others = [t for t in request.running if t.timer_id not in spoken.timer_ids]
        newest = sorted(request.here.nearest(others), key=lambda t: t.created)
        deeds: list[Deed] = []
        for deed in reversed(spoken.deeds):
            found = deed.timer_ids
            if found is None:
                found = (newest.pop().timer_id,) if newest else ()
            deeds.append(replace(deed, timer_ids=found))
        self._spoken[place] = replace(spoken, deeds=tuple(reversed(deeds)))

    async def request(
        self, arguments: Mapping[str, object], context: RequestContext
    ) -> Request | None:
        """What a request is about; None in a language that Home Assistant's sentences for it are
        not known in."""
        if (words := words_for(context.language)) is None:
            return None
        timers = await self._lists.read()
        request = Request(arguments, context, words, self._lists.here(context), timers)
        self._settle(request)
        if both := self._together(request):
            chosen = ",".join(t.timer_id for t in both)
            return replace(request, arguments={**arguments, "timer": chosen})
        return request

    async def run(
        self, tool: str, arguments: Mapping[str, object], context: RequestContext
    ) -> Outcome:
        if not _for_a_timer(arguments, context):
            return Outcome(key=DECLINED)
        request = await self.request(arguments, context)
        if request is None:
            return Outcome(key=DECLINED)
        match tool:
            case "core.timers.cancel":
                return await self._taken_back(request) or await self._cancel(request)
            case "core.timers.pause":
                return await self._switch(request, "pause")
            case "core.timers.resume":
                return await self._switch(request, "resume")
            case "core.timers.change":
                return await self._change(request)
            case "core.timers.left":
                return await self._left(request)
            case _:
                return Outcome(key=DECLINED)

    # Which timer is meant.

    def meant(self, request: Request, status: Status | None = None) -> list[Timer]:
        """The timers that a request may mean: more than one when it does not tell them apart. One
        of a `status` is meant rather than any other, such as a paused one to go on."""
        running, here = request.running, request.here
        if (chosen := request.text("timer")) is not None:
            return [t for t in running if t.timer_id in chosen.split(",")]
        if not request.names_one and self._follows(request):
            last, it = self._last(request), request.text("it")
            if last or (it is not None and _place(request.context) in self._spoken):
                return last  # "it" is no other timer when that one has ended
        running, last = self._fitting(request, running), self._last(request)
        if (nth := request.nth) is not None:
            return self._in_order(request, last or here.nearest(running))[nth - 1 : nth]
        if request.text("other") is not None and last:
            running = [t for t in running if t not in last]
        if (every := request.text("every")) is not None:
            everywhere = every == "all" or request.text("room") is not None
            return running if everywhere else here.nearest(running)
        if request.text("newest") is not None:
            return sorted(running, key=lambda t: t.created)[-1:]
        if status is not None:
            running = [t for t in running if t.status == status] or running
        return here.nearest(running)

    def _together(self, request: Request) -> list[Timer]:
        """The timers of a request that names several: "the pasta and rice timers". None when there
        is one with all of that for its name, or when one of the names does not tell which."""
        name, running = request.text("name"), request.running
        if name is None or request.text("timer") is not None:
            return []
        names = request.words.each(name)
        if len(names) < 2 or any((t.name or "").casefold() == name.casefold() for t in running):
            return []
        only, several = request.text("maybe") is not None, request.text("every") is not None
        both: dict[str, Timer] = {}
        for one in names:
            timers = request.here.nearest(self._lists.called(one, running, only=only))
            if not timers or (len(timers) > 1 and not several):
                return []
            both.update((t.timer_id, t) for t in timers)
        return list(both.values())

    def _fitting(self, request: Request, timers: Iterable[Timer]) -> list[Timer]:
        """Those of some timers with the room, the name or the length that a request says."""
        timers = list(timers)
        if (room := request.text("room")) is not None:
            timers = [t for t in timers if t.satellite.area_id == room]
        if (name := request.text("name")) is not None:
            return self._lists.called(name, timers, only=request.text("maybe") is not None)
        if length := request.of_length:
            return [t for t in timers if round(t.length) == length]
        return timers

    def _follows(self, request: Request) -> bool:
        """Whether the last reply here was about timers, and the request is for one of them unless
        it names another: not "how long is left?", which is about them all, nor "cancel a timer"."""
        about_one = request.text("bare") is None or request.text("way") is not None
        if request.text("any") is not None and request.text("it") is None:
            return False
        after = request.context.after or ""
        return about_one and after != RINGS and after.startswith(ABOUT_TIMERS)

    def _last(self, request: Request) -> list[Timer]:
        """The timers last spoken of here that still run."""
        spoken = self._spoken.get(_place(request.context))
        ids = set[str]() if spoken is None else spoken.timer_ids
        return [t for t in request.running if t.timer_id in ids]

    def _in_order(self, request: Request, timers: Iterable[Timer]) -> list[Timer]:
        """Timers in the order in which they are told: the nearest first, and what ends first."""
        return sorted(timers, key=lambda t: (request.here.nearness(t), t.left))

    def listed(self, request: Request, timers: Iterable[Timer]) -> TimersFact:
        told = self._in_order(request, timers)
        return TimersFact(items=tuple(self._lists.item(t, request.here) for t in told))

    def _rung(self, request: Request, within: float) -> Timer | None:
        """The timer that rang last, within some seconds, if a request may be for that. One that
        tells which it means is for one like it that still runs, if there is one; any other is for
        one that rang here, unless a timer was spoken of since."""
        apart = ("timer", "every", "newest", "other")
        if request.nth is not None or any(request.text(said) is not None for said in apart):
            return None
        now = Instant.now()
        rung = [
            (t, t.ended)
            for t in request.timers
            if t.ended is not None and (now - t.ended).total("seconds") < within
        ]
        if request.names_one:
            alike = self._fitting(request, (t for t, _ in rung))
            fits = [] if self._fitting(request, request.running) else alike
            rung = [(t, ended) for t, ended in rung if t in fits]
        else:
            spoken = self._spoken.get(_place(request.context))
            since = spoken.at if spoken is not None and self._last(request) else Instant.MIN
            anywhere = request.context.after == RINGS
            rung = [
                (t, ended)
                for t, ended in rung
                if ended > since and (anywhere or request.here.nearness(t) <= 1)
            ]
        return max(rung, key=lambda t: t[1])[0] if rung else None

    def none(self, request: Request) -> Outcome:
        """That there is no such timer: that it has rung, or which ones there are."""
        facts: dict[str, Fact] = {}
        rung = self._rung(request, OVER_S if request.names_one else RUNG_S)
        if rung is not None and rung.ended is not None:
            if rung.name is not None:
                facts["name"] = TextFact(value=rung.name)
            facts["ago"] = lasting(about((Instant.now() - rung.ended).total("seconds")))
            return Outcome(key="core.timer.over", facts=facts)
        if request.text("maybe") is not None:  # "is the pasta ready?", which may be no timer's
            return Outcome(key=DECLINED)
        if (name := request.text("name")) is not None:
            facts["name"] = TextFact(value=name)
        elif length := request.of_length:
            facts["duration"] = lasting(length)
        if request.running:
            facts["timers"] = self.listed(request, request.running)
        # "How long is left?" does not say of what.
        yields = request.text("bare") is not None
        return Outcome(key="core.timer.not_found", severity="warning", facts=facts, yields=yields)

    def which(self, request: Request, timers: Iterable[Timer], way: Way | None = None) -> Outcome:
        """Ask which timer is meant: by its name, its length, its room, or its place in the
        question."""
        timers = self._in_order(request, timers)
        said: dict[str, list[str]] = {}
        for timer in timers:
            long, name = lengths(timer.length), timer.name
            labels = [name, *long, *(f"{length} {name}" for length in long)] if name else long
            for label in dict.fromkeys([*labels, *self._lists.rooms(timer)]):
                for called in request.words.called(label):
                    said.setdefault(called, []).append(timer.timer_id)
        ways = {called: ids[0] for called, ids in said.items() if len(ids) == 1}
        if not ways:
            return self._alike(request, timers, way)
        for place, timer in zip(request.words.order, timers, strict=False):
            ways.setdefault(place, timer.timer_id)
        for called in request.words.all:
            ways.setdefault(called, ",".join(t.timer_id for t in timers))
        facts: dict[str, Fact] = {"timers": self.listed(request, timers)}
        return Outcome(key="core.timer.which", facts=facts, ask=Ask(argument="timer", choices=ways))

    def _alike(self, request: Request, timers: Sequence[Timer], way: Way | None) -> Outcome:
        """Ask whether all of these timers are meant or only the first, as nothing in their names
        tells them apart."""
        facts: dict[str, Fact] = {"timers": self.listed(request, timers)}
        timers = self._in_order(request, timers)
        every = ",".join(t.timer_id for t in timers)
        choices = dict.fromkeys(request.words.all, every)
        for place, timer in zip(request.words.order, timers, strict=False):
            for called in request.words.called(place):
                choices.setdefault(called, timer.timer_id)
        if way == "cancel":
            ask = Ask(argument="timer", yes=every, choices=choices)
            return Outcome(key="core.timer.cancel_alike", facts=facts, ask=ask)
        ask = Ask(argument="timer", choices=choices)
        return Outcome(key="core.timer.which_alike", facts=facts, ask=ask)

    # Having Home Assistant do it.

    async def _do(
        self, request: Request, timers: Sequence[Timer], timer: Timer, way: Way, amount: int = 0
    ) -> Outcome:
        """Do something to this very timer, whatever others are called. A list that cannot is left
        to Home Assistant's agent. A character that may not ask that agent may not do this."""
        if (refused := self._host.refusal(request.context)) is not None:
            return refused
        data = {"timer_id": timer.timer_id, **({"duration": clock(amount)} if amount else {})}
        try:
            await self._host.home_assistant.command(
                "call_service",
                domain="timer_list",
                service=ACTIONS[way],
                service_data=data,
                target={"entity_id": timer.list_id},
            )
        except HomeAssistantError as err:
            self._host.logger.info("%s failed for a timer: %s", ACTIONS[way], err)
        else:
            return Outcome(key=DONE[way])
        outcome = Outcome(key=DONE[way])
        for part in request.words.amounts(amount) if amount else [""]:
            outcome = await self._tell(request, timers, timer, way, part)
            if not done(outcome):
                break
        return outcome

    async def _tell(
        self, request: Request, timers: Sequence[Timer], timer: Timer, way: Way, length: str = ""
    ) -> Outcome:
        """What comes of asking Home Assistant for something of one of the timers there are. It is
        not asked when it has no words for that very one."""
        areas = self._host.places.areas()
        calling = request.words.calling(way, timer, timers, request.here, areas)
        for called in calling:
            said = request.words.about(way, called, length)
            outcome = await self._host.delegate(said, request.context)
            if outcome.key != NOT_FOUND:
                return outcome
        if calling:  # it has ended meanwhile
            named: dict[str, Fact] = {"name": TextFact(value=timer.name)} if timer.name else {}
            return Outcome(key="core.timer.not_found", severity="warning", facts=named)
        same = [
            t for t in timers if t.name == timer.name and round(t.length) == round(timer.length)
        ]
        facts: dict[str, Fact] = {"timers": self.listed(request, same)}
        return Outcome(key="core.timer.alike", severity="warning", facts=facts)

    async def _unlisted(self, request: Request, way: Way, amount: int = 0) -> Outcome:
        """What comes of a request that no timer on the lists is meant by. With none on them at
        all, Home Assistant may have one on a device that keeps its timers in another way."""
        nothing, words = self.none(request), request.words
        known = nothing.key != "core.timer.not_found" or nothing.yields
        if known or request.running or request.text("it") is not None:
            return nothing
        if way == "cancel" and request.text("every") is not None:
            outcome = await self._host.delegate(words.cancel_all(), request.context)
            count = _number(outcome, "ha_speech")
            if not done(outcome) or count is None:
                return nothing
            some: dict[str, Fact] = {"count": CountFact(value=count)} if count > 1 else {}
            return Outcome(key=CANCELLED, facts=some)
        called = words.unlisted(request.text("name"), request.of_length)
        outcome = nothing
        for part in words.amounts(amount) if way in {"add", "take"} else [""]:
            outcome = await self._host.delegate(words.about(way, called, part), request.context)
            if outcome.key == NOT_FOUND:
                return nothing
        # "No timers", it answers when asked how long is left.
        return nothing if way == "left" and _number(outcome, "answer") is None else outcome

    def _did(self, request: Request, way: Way, timers: Sequence[Timer], **more: Fact) -> Outcome:
        """What to say once Home Assistant did something to timers: to which, and what is left."""
        facts: dict[str, Fact] = dict(more)
        if len(timers) > 1:
            facts["count"] = CountFact(value=len(timers))
            return Outcome(key=DONE[way], facts=facts)
        [timer] = timers
        item = self._lists.item(timer, request.here)
        if item.name is not None:
            facts["name"] = TextFact(value=item.name)
        elif len(request.running) > 1:
            facts["duration"] = lasting(timer.length)
        if item.room is not None:
            facts["room"] = TextFact(value=item.room)
        if way != "cancel":
            facts["left"] = lasting(about(timer.left))
        return Outcome(key=DONE[way], facts=facts)

    # What is asked for.

    async def _taken_back(self, request: Request) -> Outcome | None:
        """What comes of "undo that", and of "cancel that", which is for what was just done where
        something was. None when it is a timer that is to be cancelled."""
        said, cancelled = request.text("it"), request.context.after == CANCELLED
        if said not in {"that", "done", "undo"}:
            return None
        spoken = self._spoken.get(_place(request.context))
        undone = spoken.deeds if spoken is not None and spoken.deeds[-1].way != "left" else ()
        if undone and (said == "undo" or not cancelled):
            return await self._undo(request, undone)
        return None if said == "that" and not cancelled else Outcome(key=DECLINED)

    async def _undo(self, request: Request, deeds: Sequence[Deed]) -> Outcome:
        """Take back what was done last, with the same that was done to others in that turn: two
        timers that were set in one sentence are both cancelled."""
        way = deeds[-1].way
        same = [*takewhile(lambda deed: deed.way == way, reversed(deeds))][::-1]
        if way == "cancel":
            again = [one for deed in same for one in deed.again]
            outcomes = [await start(left, request.context) for left, start in again]
            return self._of_several(outcomes, "resume")
        amounts: dict[str, int] = {}
        for deed in same:
            for timer_id in deed.timer_ids or ():
                amounts[timer_id] = amounts.get(timer_id, 0) + deed.amount
        back, running = OPPOSITE[way], [t for t in request.running if t.timer_id in amounts]
        if not running:
            return self.none(request)
        if back not in {"add", "take"}:
            return await self._each(request, back, running)
        alike = {n: [t for t in running if amounts[t.timer_id] == n] for n in amounts.values()}
        outcomes = [await self._lengthen(request, t, n, back) for n, t in alike.items() if t]
        return self._of_several(outcomes, back, len(running))

    @staticmethod
    def _of_several(outcomes: Sequence[Outcome], way: Way, count: int | None = None) -> Outcome:
        """One outcome for what came of doing the same to one timer after another."""
        failed = next((outcome for outcome in outcomes if outcome.severity != "info"), None)
        if failed is not None or len(outcomes) == 1:
            return failed or outcomes[0]
        return Outcome(key=DONE[way], facts={"count": CountFact(value=count or len(outcomes))})

    async def _cancel(self, request: Request) -> Outcome:
        if (rung := self._rung(request, LONGEST_S)) is not None:
            # It is that which is to stop, unless it was dealt with long ago.
            just = not request.names_one and self._rung(request, JUST_RUNG_S) is not None
            if await self._hush(rung.satellite) or just:
                return Outcome(key="core.timer.silenced")
        timers = self.meant(request)
        if not timers:
            return await self._unlisted(request, "cancel")
        if len(timers) > 1 and not request.for_all:
            return self.which(request, timers, "cancel")
        return await self._each(request, "cancel", timers)

    async def _each(self, request: Request, way: Way, timers: Sequence[Timer]) -> Outcome:
        """Cancel timers, pause them or let them go on, one after another. What stops it is said
        only when it did nothing before."""
        now = {t.timer_id: t for t in request.running}
        again = self._again(timers) if way == "cancel" else ()
        changed: list[Timer] = []
        for timer in timers:
            outcome = await self._do(request, list(now.values()), timer, way)
            if not done(outcome):
                if changed:
                    break
                return outcome
            changed.append(timer)
            if way == "cancel":
                del now[timer.timer_id]
            else:
                now[timer.timer_id] = replace(timer, status=AFTER[way])
        ids = tuple(t.timer_id for t in changed)
        self.spoke_of(request.context, Deed(way, ids, again=again[: len(changed)]))
        return self._did(request, way, changed)

    def _again(self, timers: Iterable[Timer]) -> tuple[tuple[int, Again], ...]:
        """What starts timers again that are about to be cancelled, as where they ring is forgotten
        then."""
        return tuple((max(1, round(t.left)), self._start_like(t)) for t in timers)

    async def _switch(self, request: Request, way: Literal["pause", "resume"]) -> Outcome:
        """Pause timers, or let them go on."""
        timers = self.meant(request, STATUS[way])
        if not timers:
            return await self._unlisted(request, way)
        if len(timers) > 1 and not request.for_all:
            return self.which(request, timers)
        to_do = [t for t in timers if t.status == STATUS[way]]
        # One that is so already is as it was wanted.
        return await self._each(request, way, to_do) if to_do else self._did(request, way, timers)

    async def _change(self, request: Request) -> Outcome:
        """Give a timer more time or less, or have it start anew."""
        way, amount = request.text("way"), seconds(request.arguments)
        if (said := request.text("length")) is not None:
            if (heard := request.words.heard(said)) is None:
                return Outcome(key=DECLINED)
            amount = seconds(heard)
        if way == "snooze":
            return await self._snooze(request, amount or self._snooze_s)
        timers, by = self.meant(request, "paused" if way == "again" else None), BY.get(way)
        rung = self._rung(request, JUST_RUNG_S if timers else RUNG_S) if by == "add" else None
        if rung is not None and amount:
            return await self._start_like(rung)(amount, request.context)
        if not timers:
            return (
                await self._unlisted(request, by, amount) if by and amount else self.none(request)
            )
        if len(timers) > 1 and not request.for_all:
            return self.which(request, timers)
        if by is not None and amount:
            return await self._lengthen(request, timers, amount, by)
        if by is not None:
            facts: dict[str, Fact] = {"less": CountFact(value=1)} if by == "take" else {}
            ask = Ask(argument="length", words=True)
            return Outcome(key="core.timer.how_much", facts=facts, ask=ask)
        if way == "again" and all(t.status == "paused" for t in timers):
            return await self._each(request, "resume", timers)
        outcomes = [await self._replace(request, timer, amount) for timer in timers]
        return self._of_several(outcomes, "add")

    async def _snooze(self, request: Request, amount: int) -> Outcome:
        """Have what rings, or did just now, ring again later. An alarm is a timer by then."""
        rung = self._rung(request, LONGEST_S)
        if rung is None:
            return Outcome(key=DECLINED)
        again = self._start_like(rung)
        await self._hush(rung.satellite)
        outcome = await again(amount, request.context)
        if outcome.severity != "info":
            return outcome
        facts: dict[str, Fact] = {"duration": DurationFact.of(TimeDelta(seconds=amount))}
        if rung.name is not None:
            facts["name"] = TextFact(value=rung.name)
        return Outcome(key="core.timer.snoozed", facts=facts)

    async def _lengthen(
        self, request: Request, timers: Sequence[Timer], amount: int, way: Way
    ) -> Outcome:
        """Give timers more time, or less, but not so little that one would ring."""
        if way == "take" and (short := next((t for t in timers if t.left <= amount), None)):
            facts: dict[str, Fact] = {"left": lasting(about(short.left))}
            if short.name is not None:
                facts["name"] = TextFact(value=short.name)
            return Outcome(key="core.timer.too_much", severity="warning", facts=facts)
        for timer in timers:
            outcome = await self._do(request, request.running, timer, way, amount)
            if not done(outcome):
                return outcome
        self.spoke_of(request.context, Deed(way, tuple(t.timer_id for t in timers), amount))
        by = amount if way == "add" else -amount
        changed = {"added" if way == "add" else "taken": lasting(amount)}
        return self._did(request, way, [replace(t, left=t.left + by) for t in timers], **changed)

    async def _replace(self, request: Request, timer: Timer, amount: int) -> Outcome:
        """Start a timer anew, for another length when one is given: "no, fifteen minutes"."""
        number = request.arguments.get("number")
        if isinstance(number, int) and not amount:
            length = round(timer.length)  # "no, fifteen" is in what the timer was said in
            amount = number * next((u for u in (3600, 60) if length % u == 0), 1)
        start = self._start_like(timer)
        outcome = await self._do(request, request.running, timer, "cancel")
        if not done(outcome):
            return outcome
        return await start(amount or round(timer.length), request.context)

    async def _left(self, request: Request) -> Outcome:
        """How long is left: Home Assistant says it of one timer, and this of several."""
        timers = self.meant(request)
        if not timers:
            return await self._unlisted(request, "left")
        self.spoke_of(request.context, Deed("left", tuple(t.timer_id for t in timers)))
        if len(timers) == 1 and request.text("every") is None:
            outcome = await self._tell(request, request.running, timers[0], "left")
            if not outcome.key.startswith("core.timer."):
                return outcome
        facts: dict[str, Fact] = {
            "timers": self.listed(request, timers),
            "count": CountFact(value=len(timers)),
        }
        return Outcome(key="core.timer.left", facts=facts)


def _place(context: RequestContext) -> str:
    return context.device_id or context.conversation_id or ""


def _number(outcome: Outcome, fact: str) -> int | None:
    """The first number above none that Home Assistant says in its answer."""
    said = outcome.facts.get(fact)
    found = re.search(r"[1-9]\d*", said.value) if isinstance(said, TextFact) else None
    return None if found is None else int(found.group())


def _for_a_timer(arguments: Mapping[str, object], context: RequestContext) -> bool:
    """Whether "it", or a length alone, can be a timer's: only just after one was spoken of. Only
    a timer is "the ten minute one", at any time."""
    after, it = context.after or "", text(arguments, "it")
    if it == "paused":  # "go on"
        return after == PAUSED
    if text(arguments, "way") == "to" and text(arguments, "bare") is not None:
        return after in STARTING
    return it is None or seconds(arguments, "of_") > 0 or after.startswith(ABOUT_TIMERS)
