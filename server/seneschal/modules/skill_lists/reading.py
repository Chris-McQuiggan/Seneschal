"""What is on a list, whether something is, and which lists there are."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from whenever import Date, Instant

from seneschal.api import (
    DECLINED,
    AgendaFact,
    AgendaItem,
    Ask,
    CountFact,
    DateFact,
    Fact,
    ListFact,
    Outcome,
    TextFact,
)
from seneschal.modules.skill_lists.asking import (
    Chosen,
    Finder,
    Places,
    Reply,
    Said,
    Span,
    open_items,
)
from seneschal.modules.skill_lists.lists import Item, Lists
from seneschal.modules.skill_lists.things import Fit, Thing

#: Where no more than this many things are left after those read at once, they are read too: a
#: question would take as long.
FEW = 2
#: The most things that are named as being like what was asked about.
NEAR = 3


@dataclass(frozen=True)
class Found:
    """What there is of something that somebody asks about, and on which list."""

    thing: Thing
    chosen: Chosen
    #: Whether it is there, or ticked off, or there is only something like it.
    how: Literal["there", "done", "near", "no"]
    items: tuple[Item, ...] = ()


@dataclass(frozen=True)
class Task:
    """Something that is still to be done, with when."""

    item: Item
    day: Date | None
    at: Instant | None
    late: bool


async def items_of(lists: Lists, chosen: Chosen) -> tuple[Item, ...]:
    """What is on a list. Raises `Reply` when its service does not answer."""
    if not chosen.ref.here:
        raise Reply("core.lists.failed", severity="error", facts={"list": chosen.fact})
    return await lists.items(chosen.ref)


class Reading:
    def __init__(self, lists: Lists, finder: Finder, places: Places, at_once: int) -> None:
        self._lists = lists
        self._finder = finder
        self._places = places
        self._at_once = at_once

    # What there is.

    async def read(self, said: Said, *, own: bool = False) -> Outcome:
        """What is on a list, or on the list of whoever asks (`own`)."""
        chosen = await self._which(said, own=own)
        if (text := said.text("thing")) is not None:
            return self._has(said, text, [(chosen, await items_of(self._lists, chosen))])
        items = open_items(await items_of(self._lists, chosen))
        tasks = sorted((self._task(item, said) for item in items), key=_in_turn)
        span = said.span()
        if span is not None and not any(task.day for task in tasks) and span.late:
            if span.first is None:
                return self._nothing(said, chosen, span, tasks)
            span = None  # a list that has no days: all of it is to be done
        if span is not None:
            wanted = [t for t in tasks if (t.late and span.late) or (t.day and span.has(t.day))]
            if span.first is None:
                wanted = [task for task in wanted if task.late]
            if not wanted:
                return self._nothing(said, chosen, span, tasks)
            tasks = wanted
        if not tasks:
            self._places.spoke(said, chosen, "told")
            return Outcome(key="core.lists.empty", facts={"list": chosen.fact})
        if said.text("count"):
            return self._count(said, chosen, len(tasks), span)
        return self._told(said, chosen, tasks, span)

    async def _which(self, said: Said, *, own: bool) -> Chosen:
        """The list to read. Somebody's own is read to them alone; whoever asks for theirs is asked
        who they are where the home has no other."""
        try:
            chosen = await self._finder.which(said)
        except Reply as reply:
            if own and self._finder.people_have_lists and said.context.person is None:
                raise Reply("core.ask.person", continue_conversation=True) from reply
            raise
        person = said.context.person
        claimed = person is not None and person.source == "claimed"
        others = self._finder.is_private(chosen.ref, said)
        if others or (not own and claimed and self._finder.is_own(chosen.ref)):
            raise Reply("core.lists.private", severity="warning", facts={"list": chosen.fact})
        return chosen

    def _task(self, item: Item, said: Said) -> Task:
        day, at = item.day(said.zone), item.moment(said.zone)
        if at is not None:
            return Task(item, day, at, late=at < said.now.to_instant())
        return Task(item, day, at, late=day is not None and day < said.today)

    def _count(self, said: Said, chosen: Chosen, count: int, span: Span | None) -> Outcome:
        self._places.spoke(said, chosen, "told")
        things = CountFact(value=count, unit="thing")
        facts: dict[str, Fact] = {"count": things, "list": chosen.fact}
        if span is None:
            return Outcome(key="core.lists.count", facts=facts)
        name, when = self._when(said, span)
        return Outcome(key=f"core.lists.count.{name}", facts={**facts, name: when})

    @staticmethod
    def _when(said: Said, span: Span) -> tuple[str, Fact]:
        """The days that a question was about: one of them, or by their name, "this week"."""
        if span.one:
            return "day", DateFact.of(span.last)
        return "days", TextFact(value=said.words.data["days"][said.text("day")])

    def _nothing(self, said: Said, chosen: Chosen, span: Span, tasks: Sequence[Task]) -> Outcome:
        self._places.spoke(said, chosen, "told")
        if span.first is None:
            return Outcome(key="core.lists.empty.late", facts={"list": chosen.fact})
        facts: dict[str, Fact] = {"list": chosen.fact, "others": CountFact(value=len(tasks))}
        if not tasks:
            return Outcome(key="core.lists.empty", facts={"list": chosen.fact})
        name, when = self._when(said, span)
        return Outcome(key=f"core.lists.empty.{name}", facts={**facts, name: when})

    def _told(
        self, said: Said, chosen: Chosen, tasks: Sequence[Task], span: Span | None
    ) -> Outcome:
        """The things on a list, from the one after those that were read out before."""
        after = int(said.text("after") or 0)
        at_once = self._at_once if len(tasks) - after > self._at_once + FEW else len(tasks)
        now = tasks[after : after + at_once]
        more = max(0, len(tasks) - after - len(now))
        only_late = span is not None and span.first is None
        facts: dict[str, Fact] = {
            "things": AgendaFact(items=tuple(self._line(t, said, bare=only_late) for t in now)),
            "list": chosen.fact,
        }
        self._places.spoke(
            said,
            chosen,
            "told",
            things=(said.words.thing(task.item.text) for task in now),
            uids=(task.item.uid for task in now),
        )
        ask = None
        if more:
            facts["more"] = CountFact(value=more)
            then = str(after + len(now))
            choices = dict.fromkeys(said.words.data["more"], then)
            ask = Ask(argument="after", yes=then, choices=choices)
        if after:
            return Outcome(key="core.lists.on_it.rest", facts=facts, ask=ask)
        facts["count"] = CountFact(value=len(tasks), unit="thing")
        key = "core.lists.on_it"
        if more:
            key += ".more"
        elif only_late:
            key += ".late"
        elif span is not None and span.one:
            key += ".day"
            facts["day"] = DateFact.of(span.last)
        return Outcome(key=key, facts=facts, ask=ask)

    def _line(self, task: Task, said: Said, *, bare: bool = False) -> AgendaItem:
        """A task as it is said, with when it is due, or `bare` where that was the question."""
        if bare:
            return AgendaItem(name=said.words.as_said(task.item.text))
        return AgendaItem(
            iso=task.day.format_iso() if task.day else None,
            name=said.words.as_said(task.item.text),
            at_ms=task.at.timestamp(unit="millisecond") if task.at else None,
            late=task.late,
        )

    # Whether something is there.

    async def has(self, said: Said) -> Outcome:
        if self._finder.is_said(said):
            some = [await self._which(said, own=False)]
        elif not (some := await self._finder.likely(said)):
            some = [await self._finder.which(said)]
        found = [(chosen, await items_of(self._lists, chosen)) for chosen in some]
        return self._has(said, said.text("thing") or "", found)

    def _has(
        self, said: Said, text: str, lists: Sequence[tuple[Chosen, Sequence[Item]]]
    ) -> Outcome:
        """Whether things are on one of some lists, or else ticked off, or what is like them."""
        found: list[Found] = []
        for thing in self._asked(said, text, lists):
            found.append(self._find(said, thing, lists))
            if found[-1].how == "there":  # the others are looked for beside it
                lists = [one for one in lists if one[0] == found[-1].chosen]
        there = [one for one in found if one.how == "there"]
        others = [one for one in found if one.how != "there"]
        if not others:
            return self._yes(said, there[0].chosen, [item for one in there for item in one.items])
        known = there or any(one.items or said.words.is_goods(one.thing) for one in others)
        if (said.text("maybe") or said.text("again")) and not known:
            raise Reply(DECLINED)
        chosen = (there or others)[0].chosen
        missing = [one.thing for one in others]
        self._places.spoke(said, chosen, "told", things=missing)
        facts: dict[str, Fact] = {"list": chosen.fact}
        if len(others) == 1 and not there and others[0].how == "done":
            facts["things"] = ListFact(items=said.words.named(missing, said.context.text))
            return Outcome(key="core.lists.no.done", facts=facts)
        facts["missing"] = ListFact(items=said.words.named(missing, said.context.text))
        items = [item for one in there or others for item in one.items if not item.done]
        if items:
            facts["things"] = self._names(said, items)
            return Outcome(key=f"core.lists.{'yes.some' if there else 'no.near'}", facts=facts)
        return Outcome(key="core.lists.no", facts=facts)

    @staticmethod
    def _asked(
        said: Said, text: str, lists: Sequence[tuple[Chosen, Sequence[Item]]]
    ) -> list[Thing]:
        """The things that somebody asks about; all of it is one when that is what stands there."""
        whole = said.words.thing(said.words.bare(text) or text)
        on = (said.words.thing(item.text) for _, items in lists for item in items)
        if any(said.words.fit(whole, thing) is Fit.SAME for thing in on):
            return [whole]
        to_do = lists[0][0].purpose == "to_do"
        return (said.words.tasks(text) if to_do else said.words.either(text)) or [whole]

    @staticmethod
    def _find(said: Said, thing: Thing, lists: Sequence[tuple[Chosen, Sequence[Item]]]) -> Found:
        fits = [
            (fit, n, item)
            for n, (_, items) in enumerate(lists)
            for item in items
            if (fit := said.words.fit(thing, said.words.thing(item.text))) is not None
        ]
        sure = [one for one in fits if one[0] is not Fit.PART]
        if wanted := [one for one in sure if not one[2].done]:
            best = min(one[:2] for one in wanted)
            items = tuple(item for fit, n, item in wanted if (fit, n) == best)
            return Found(thing, lists[best[1]][0], "there", items)
        if sure:
            return Found(thing, lists[sure[0][1]][0], "done", (sure[0][2],))
        if near := [one for one in fits if not one[2].done]:
            items = tuple(item for _, _, item in near[:NEAR])
            return Found(thing, lists[near[0][1]][0], "near", items)
        return Found(thing, lists[0][0], "no")

    def _yes(self, said: Said, chosen: Chosen, items: Sequence[Item]) -> Outcome:
        things: list[Thing] = [said.words.thing(item.text) for item in items]
        self._places.spoke(said, chosen, "told", things=things, uids=(item.uid for item in items))
        facts: dict[str, Fact] = {"list": chosen.fact}
        only = things[0]
        if len(things) == 1 and only.amount and not said.text("how"):
            facts["thing"] = TextFact(value=said.words.as_said(only.name))
            facts["amount"] = TextFact(value=said.words.as_said(only.amount))
            return Outcome(key="core.lists.yes.amount", facts=facts)
        facts["things"] = self._names(said, items)
        # "How many lemons": the list may say, or not.
        return Outcome(key=f"core.lists.{'amount' if said.text('how') else 'yes'}", facts=facts)

    @staticmethod
    def _names(said: Said, items: Sequence[Item]) -> ListFact:
        return ListFact(items=tuple(dict.fromkeys(said.words.as_said(i.text) for i in items)))

    # Which lists there are.

    async def which(self, said: Said) -> Outcome:
        lists = await self._lists.all(fresh=True)
        if not lists:
            facts: dict[str, Fact] = {"list": TextFact(value=said.words.data["called"]["shopping"])}
            return Outcome(key="core.lists.no_list", severity="warning", facts=facts)
        names = tuple(self._finder.short(lists, said))
        return Outcome(
            key="core.lists.lists",
            facts={
                "lists": ListFact(items=names),
                "count": CountFact(value=len(names), unit="list"),
            },
        )


def _in_turn(task: Task) -> tuple[int, str, int]:
    """What is late first, then by day and time, and at the end what has no day."""
    day = task.day.format_iso() if task.day else ""
    at = task.at.timestamp(unit="millisecond") if task.at else -1
    return (0 if task.late else 1 if task.day else 2, day, at)


__all__ = ["Reading", "items_of"]
