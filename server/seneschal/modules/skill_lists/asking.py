"""What a request about lists is about: which list, which day, and what was spoken of before it."""

from __future__ import annotations

import re
import time
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

from whenever import Date, Instant, TimeZoneNotFoundError, ZonedDateTime

from seneschal.api import Ask, ListFact, Outcome, RequestContext, TextFact
from seneschal.api.days import named, numbered
from seneschal.api.names import alike, joined, same, words
from seneschal.modules.skill_lists.lists import Change, Item, ListRef, Lists, Purpose
from seneschal.modules.skill_lists.things import Thing, Words, ends_with

#: What was done to a list, or only told of it. What is moved was put on the wrong one first.
type Way = Literal["added", "moved", "done", "removed", "cleared", "told"]

#: How long "the list" is the one last spoken of in a place, and for how long what was just done
#: there can be taken back or put right, in seconds.
LIST_S = 600.0
DEED_S = 60.0
#: What stands between a thing and the list that it is on.
_ON = re.compile(r"\s+(?:onto|on|to|in|from)\s+(?:(?:the|my|our)\s+)?", re.IGNORECASE)
_WORD = re.compile(r"[^\W_]+")
#: How well a list's name fits that only sounds like what was said.
HEARD = 3
#: How a request says which list.
WHICH = ("list", "name", "known", "list_id")
#: After which replies a request goes on where the last one ended: "and eggs", "no, the oat milk".
ADDING = (
    "core.lists.added",
    "core.lists.already",
    "core.lists.no_dates",
    "core.lists.what",
    "core.lists.back",
)
GOING_ON: Mapping[str, tuple[str, ...]] = {
    "core.lists.add": ADDING,
    "core.lists.has": ("core.lists.yes", "core.lists.no", "core.lists.added", "core.lists.already"),
    "core.lists.done": ("core.lists.done",),
    "core.lists.remove": ("core.lists.removed",),
}
#: What each of these does to a list.
WAYS: Mapping[str, Way] = {
    "core.lists.add": "added",
    "core.lists.done": "done",
    "core.lists.remove": "removed",
}
#: After these "and eggs" is for the list too, though "eggs" alone is not.
READING = ("core.lists.on_it", "core.lists.empty", "core.lists.count")
#: After these a list's name says where something is to be done, and else that it is to be read out.
OPEN = (
    "core.lists.add_it",
    "core.lists.what",
    "core.lists.clear_all",
    "core.lists.which_list",
    "core.lists.no_list",
    "core.lists.not_on_it",
)
#: How a request says what it follows, what was chosen for it, and other things that say nothing
#: about another list.
PASSING = ("again", "instead", "wrong", "chosen", "sure", "after", "maybe", "new")
#: What only asks, and can ask the same of another list: "and on the packing list?"
QUESTIONS = ("core.lists.read", "core.lists.mine", "core.lists.has")


class Reply(Exception):
    """A request that ends early, with its reply."""

    def __init__(self, key: str, **more: object) -> None:
        super().__init__(key)
        self.outcome = Outcome.model_validate({"key": key, **more})


@dataclass(frozen=True)
class Span:
    """The days that a question is about."""

    first: Date | None
    last: Date
    #: Whether it is also about what should have been done by now.
    late: bool = False

    @property
    def one(self) -> bool:
        return self.first == self.last or (self.first is None and self.late)

    def has(self, day: Date) -> bool:
        return (self.first is None or day >= self.first) and day <= self.last


@dataclass(frozen=True)
class Said:
    """A request about a list."""

    tool_id: str
    arguments: Mapping[str, object]
    context: RequestContext
    words: Words
    now: ZonedDateTime

    @classmethod
    def of(
        cls,
        tool_id: str,
        arguments: Mapping[str, object],
        context: RequestContext,
        *,
        known: Words,
        now: Instant,
    ) -> Said:
        try:
            local = now.to_tz(context.timezone)  # pyright: ignore[reportUnknownMemberType]
        except TimeZoneNotFoundError:
            local = now.to_tz("UTC")  # pyright: ignore[reportUnknownMemberType]
        return cls(tool_id, arguments, context, known, local)

    def text(self, name: str) -> str | None:
        value = self.arguments.get(name)
        return value.strip() or None if isinstance(value, str) else None

    def number(self, name: str) -> int | None:
        value = self.arguments.get(name)
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def saying(self, **arguments: object) -> Said:
        """The same with other arguments."""
        return replace(self, arguments={**self.arguments, **arguments})

    @property
    def names_a_list(self) -> bool:
        return any(self.text(name) for name in WHICH)

    # What may be left out of what is understood of it: a "no" or an "and" at its beginning.

    @property
    def corrects(self) -> bool:
        """Whether it begins with a "no"."""
        return not {*self.words.data["no"]}.isdisjoint(
            _WORD.findall(self.context.text.casefold())[:2]
        )

    @property
    def goes_on(self) -> bool:
        """Whether something is wanted beside what was asked for before: "and on the packing
        list", "on the packing list too"."""
        first, *others = _WORD.findall(self.context.text.casefold()) or ("",)
        also: Mapping[str, Collection[str]] = self.words.data["also"]
        return first in also["first"] or (bool(others) and others[-1] in also["last"])

    @property
    def is_gone(self) -> bool:
        """Whether there is none left of what is named, so that it is to be bought."""
        return self.text("maybe") == "goods" or self.text("either") is not None

    @property
    def belongs(self) -> Purpose | None:
        """The kind of list that what is named is for, where that is plain: "milk" and whatever else
        somebody needs is to be bought, and "ring the school" is to be done."""
        if (text := self.text("things") or self.text("thing")) is None:
            return None
        needs = self.text("maybe") == "yes" and self.tool_id in {"core.lists.add", "core.lists.has"}
        if needs or self.is_gone:
            return "shopping"
        tasks, things = self.words.tasks(text), self.words.either(text)
        if tasks and self.words.is_task(tasks[0]):
            return "to_do"
        return "shopping" if things and all(map(self.words.is_goods, things)) else None

    @property
    def where(self) -> str | None:
        """The satellite, or else the chat, that it comes from."""
        return self.context.device_id or self.context.conversation_id

    @property
    def zone(self) -> str:
        return self.context.timezone

    @property
    def today(self) -> Date:
        return self.now.date()

    def day(self) -> Date | None:
        """The day that something is for; None when that was not said."""
        span = self.span()
        if span is None:
            return None
        whole_week = self.text("day") == "week"  # by the end of it
        return span.last if whole_week or span.first is None else span.first

    def span(self) -> Span | None:
        """The days that a question is about; None when it is about any."""
        today = self.today
        name = self.text("day") or ("today" if self.text("part") else None)  # "this evening"
        if (date := self.number("date")) is not None:
            on = numbered(date, self.number("month"), today)
            return None if on is None else Span(on, on)
        if name is None:
            return None
        sunday = today.add(days=7 - today.day_of_week().value)
        match name:
            case "today":
                return Span(today, today, late=True)
            case "late":
                return Span(None, today, late=True)
            case "week":
                return Span(today, sunday, late=True)
            case "next-week":
                return Span(sunday.add(days=1), sunday.add(days=7))
            case "weekend":
                saturday = sunday.add(days=-1)
                return Span(max(saturday, today), sunday)
            case _:
                on = named(name, today)
                return None if on is None else Span(on, on)


@dataclass(frozen=True)
class Chosen:
    """The list that a request is about."""

    ref: ListRef
    purpose: Purpose
    #: What to call it in the reply.
    called: str

    @property
    def fact(self) -> TextFact:
        return TextFact(value=self.called)


@dataclass(frozen=True)
class Spoken:
    """What was last said of a list in a place, in one turn of the conversation."""

    at: float
    turn: int | None
    chosen: Chosen
    way: Way
    #: What was named, as it was said, and the things on the list that this was.
    things: tuple[Thing, ...] = ()
    uids: tuple[str, ...] = ()
    changes: tuple[Change, ...] = ()
    #: What was to be done with them, though they were not there for it; or what is still to be done
    #: with others, after "not the butter".
    tried: Way | None = None


@dataclass
class Request:
    """What was last asked about a list in a place, and what that did."""

    at: float
    said: Said
    changes: list[Change] = field(default_factory=list[Change])

    def on(self, said: Said) -> Said:
        """The same for the list that somebody names now. What was asked about the first list, or
        chosen from it, says nothing about this one."""
        old = self.said.arguments
        kept = {name: value for name, value in old.items() if name not in {*WHICH, *PASSING}}
        if old.get("maybe") == "ended":  # what was in the tin is still to be asked
            kept["maybe"] = "ended"
        tool = self.said.tool_id
        if tool == "core.lists.add":
            kept["sure"] = "yes"
        elif tool in {"core.lists.read", "core.lists.mine"}:
            own = said.text("list") in {"mine", "my"}
            tool = "core.lists.mine" if own else "core.lists.read"
        which = {name: said.arguments[name] for name in WHICH if said.text(name)}
        context = said.context.model_copy(update={"text": self.said.context.text})
        return replace(said, tool_id=tool, arguments={**kept, **which}, context=context)


class Places:
    """What was last spoken of in each place, and what was last done there."""

    def __init__(self) -> None:
        self._spoken: dict[str, Spoken] = {}
        self._deeds: dict[str, Spoken] = {}
        self._asked: dict[str, Request] = {}

    def asked(self, said: Said) -> None:
        """Note a request, which may turn out to be about another list."""
        if said.where is not None:
            self._asked = {w: r for w, r in self._asked.items() if _lately(r, DEED_S)}
            self._asked[said.where] = Request(time.monotonic(), said)

    def request(self, said: Said) -> Request | None:
        """What was last asked there."""
        return _lately(self._asked.get(said.where or ""), DEED_S)

    def ask_again(self, said: Said, before: Request | None) -> None:
        """What came since was no request about a list: the last one is the one `before` it."""
        if said.where is not None:
            self._asked.pop(said.where, None)
            if before is not None:
                self._asked[said.where] = before

    def last(self, said: Said, within: float = LIST_S) -> Spoken | None:
        return _lately(self._spoken.get(said.where or ""), within)

    def deed(self, said: Said) -> Spoken | None:
        """What was last done to a list there, for as long as it can be taken back. Hearing what is
        on the list in between makes no difference to that."""
        return _lately(self._deeds.get(said.where or ""), DEED_S)

    def undone(self, said: Said) -> None:
        """What was done there last is taken back, and so it cannot be again."""
        self._deeds.pop(said.where or "", None)
        if (asked := self.request(said)) is not None:
            asked.changes.clear()

    def moved(self, said: Said, off: Iterable[Change]) -> None:
        """What was just put on a list was on another first, and "undo that" puts it back there."""
        if (deed := self.deed(said)) is not None and said.where is not None:
            changes = (*deed.changes, *(change.back for change in off))
            moved = replace(deed, way="moved", changes=changes)
            self._spoken[said.where] = self._deeds[said.where] = moved

    def spoke(
        self,
        said: Said,
        chosen: Chosen,
        way: Way,
        *,
        things: Iterable[Thing] = (),
        uids: Iterable[str] = (),
        changes: Iterable[Change] = (),
        tried: Way | None = None,
    ) -> None:
        """Note what "it", "them" and "the list" are from now on. What was done to several things
        in one turn of the conversation is taken back together."""
        if said.where is None:
            return
        now, turn = time.monotonic(), said.context.turn
        new = Spoken(now, turn, chosen, way, tuple(things), tuple(uids), tuple(changes), tried)
        if (asked := self.request(said)) is not None:
            asked.changes += new.changes
        before = self.last(said, DEED_S) if way == "told" else self.deed(said)
        if before is not None and turn is not None and before.turn == turn and before.way == way:
            new = replace(
                new,
                things=(*before.things, *new.things),
                uids=(*before.uids, *new.uids),
                changes=(*before.changes, *new.changes),
            )
        self._spoken = {w: s for w, s in self._spoken.items() if _lately(s, LIST_S)}
        self._spoken[said.where] = new
        if way != "told":
            self._deeds = {w: s for w, s in self._deeds.items() if _lately(s, DEED_S)}
            self._deeds[said.where] = new

    def put_right(self, said: Said) -> Said:
        """The same request, with what is wrong and what is right told apart where somebody says no
        more than "not flour, flowers"."""
        text, spoken = said.text("things"), self.last(said, DEED_S)
        after = said.text("again") or said.text("instead")
        if text is None or spoken is None or after is None or said.text("wrong"):
            return said
        if said.text("instead") == "not":
            text = f"not {text}"
        if (found := said.words.put_right(text, spoken.things)) is None:
            return said
        return said.saying(instead="yes", again=None, wrong=found[0], things=found[1])

    def follows(self, said: Said) -> bool:
        """Whether a request that is only one after another, such as "and eggs", "take it off" and
        "undo that", comes after one that it can be about."""
        after, tool_id = said.context.after or "", said.tool_id
        last = self.last(said, DEED_S)
        # After a no to "Shall I clear it?" it is still about that list.
        about_lists = after.startswith(("core.lists.", "core.ask.cancelled")) and last is not None
        if tool_id == "core.lists.other":
            return self._is_of_another(said, after)
        that = said.text("it") is not None or said.text("list") == "it"
        if tool_id == "core.lists.undo" or that:
            return about_lists
        again = said.text("again")
        if again is None and said.text("instead") is None:
            return True
        if last is None or not about_lists:
            return False
        if again == "yes" and tool_id == "core.lists.add" and after.startswith(READING):
            return True
        if said.text("instead") == "not":  # "actually, not the butter"
            return after.startswith((*ADDING, *GOING_ON["core.lists.done"], *GOING_ON[tool_id]))
        if last.tried is not None and tool_id in WAYS:
            if last.tried != WAYS[tool_id]:
                return False
        elif not after.startswith(GOING_ON[tool_id]):
            return False
        if again != "bare":
            return True
        things = said.words.each(said.text("things") or "")
        return said.words.is_said_alone(things, tasks=last.chosen.purpose == "to_do")

    def _is_of_another(self, said: Said, after: str) -> bool:
        """Whether "no, on the packing list" can be about what was asked just before."""
        last = self.request(said)
        if last is None or not after.startswith(("core.lists.", "core.ask.cancelled")):
            return False
        asks = last.said.tool_id in QUESTIONS
        match said.text("again"):
            case "bare":
                is_asked = asks and (said.goes_on or last.said.tool_id == "core.lists.has")
                return is_asked or said.corrects or after.startswith(OPEN)
            case "about":
                return asks
            case _:
                return True


def _lately[S: (Spoken, Request)](last: S | None, within: float) -> S | None:
    return last if last is not None and time.monotonic() - last.at < within else None


class Finder:
    """Which list is meant."""

    def __init__(
        self,
        lists: Lists,
        places: Places,
        *,
        shopping: str | None,
        to_do: str | None,
        of_people: Mapping[str, str],
        rooms: Callable[[], Iterable[str]] = tuple,
    ) -> None:
        self._lists = lists
        self._places = places
        self._rooms = rooms
        self._set: Mapping[str, str | None] = {"shopping": shopping, "to_do": to_do}
        self._of_people = of_people

    def missing(self) -> list[str]:
        """The lists that the administrator chose and that are not there."""
        if (known := self._lists.known) is None:
            return []
        there = {ref.entity_id for ref in known}
        chosen = {*filter(None, self._set.values()), *self._of_people.values()}
        return sorted(chosen - there)

    async def which(self, said: Said) -> Chosen:
        """The list that a request says, or the one that it means when it says none. Raises `Reply`
        when there is none, or when several are meant."""
        lists = await self._lists.all()
        if (entity := said.text("list_id")) is not None:
            return self.chosen(self._by_id(entity, lists, said), said)
        if (name := said.text("name") or said.text("known")) is not None:
            return await self._by_name(name, lists, said)
        kind = said.text("list") or "the"
        kind = "the" if kind == "it" else kind
        if kind in {"mine", "my", "me"}:
            if (own := self._own(said)) is not None:
                ref = self._by_id(own, lists, said)
                return Chosen(ref, "to_do", said.words.data["called"]["own"])
            if kind != "me" and self._of_people and said.context.person is None:
                raise Reply("core.ask.person", continue_conversation=True)
            kind = "the" if kind == "my" else "to_do"
        if kind == "the":
            if (last := self._last(said, lists)) is not None:
                return last
            return self._of_kind("shopping", lists, said, only=True)
        return self._of_kind(kind, lists, said)

    def elsewhere(self, said: Said) -> Purpose | None:
        """The kind of list that something is for, where nobody says which list, or only "the list",
        and the one last spoken of is none for it: "milk" after the to-do list was read out, "ring
        the school" after the shopping list. None where it is for that one all the same, as "and
        eggs" is, or where nothing tells."""
        named = any(said.text(name) for name in ("name", "known", "list_id"))
        if named or said.text("list") not in {None, "the"} or said.text("again"):
            return None
        kind, last = said.belongs, self._places.last(said)
        if last is None:
            return kind if kind == "to_do" else None
        if kind is None or last.chosen.purpose == kind:
            return None
        if last.chosen.purpose == "other":  # what is packed may be food, and may have run out
            return kind if said.is_gone else None
        # Whoever has just put milk among the tasks wants the eggs there too.
        put_there = last.way in {"added", "moved"}
        there = put_there and all(map(said.words.is_goods, last.things))
        return None if kind == "shopping" and there else kind

    def is_said(self, said: Said) -> bool:
        """Whether it is said which list is meant, if only by "the list"."""
        return said.names_a_list and self.elsewhere(said) is None

    async def likely(self, said: Said) -> list[Chosen]:
        """The lists that a thing may be on, when it was not said which: the one last spoken of,
        the shopping list, and the to-do lists of whoever asks and of the home. One of the kind that
        the thing is for comes before one that it is not for."""
        lists = await self._lists.all()
        found: list[Chosen | None] = []
        for kind in sorted(("shopping", "to_do"), key=lambda kind: kind != said.belongs):
            some = self._some(kind, lists, said.words)
            found += [self.chosen(ref, said) for ref in some[:3]]
        own = self._own(said)
        found += [self.chosen(ref, said) for ref in lists if ref.entity_id == own]
        found.insert(len(found) if self.elsewhere(said) else 0, self._last(said, lists))
        each = {one.ref.entity_id: one for one in found if one is not None}
        if not each and len(lists) == 1:
            return [self.chosen(lists[0], said)]
        return [one for one in each.values() if not self.is_private(one.ref, said)]

    async def others(self, said: Said, than: Iterable[Chosen]) -> list[Chosen]:
        """The other lists, where something may be that is on none of the likely ones."""
        seen = {chosen.ref.entity_id for chosen in than}
        return [
            self.chosen(ref, said)
            for ref in await self._lists.all()
            if ref.here and ref.entity_id not in seen and not self.is_private(ref, said)
        ]

    def is_private(self, ref: ListRef, said: Said) -> bool:
        """Whether a list is somebody's own, and it is not they who ask."""
        owners = {person for person, entity in self._of_people.items() if entity == ref.entity_id}
        person = said.context.person
        return bool(owners) and (person is None or person.id not in owners)

    def called(self, ref: ListRef, said: Said) -> str:
        """What to call a list where nobody has named it."""
        return self.chosen(ref, said).called

    def short(self, refs: Iterable[ListRef], said: Said) -> list[str]:
        """What to call some lists among each other: without the word "list", but by their own names
        where two would be the same."""
        names: list[tuple[ListRef, str]] = []
        for ref in refs:
            first, _, last = (called := self.called(ref, said)).rpartition(" ")
            is_list = bool(first) and last.casefold() in said.words.data["list"]
            names.append((ref, first if is_list else called))
        some = Counter(name for _, name in names)
        return [
            name if some[name] == 1 else said.words.as_said(ref.name, title=True)
            for ref, name in names
        ]

    def is_own(self, ref: ListRef) -> bool:
        return ref.entity_id in self._of_people.values()

    def _own(self, said: Said) -> str | None:
        person = said.context.person
        return None if person is None else self._of_people.get(person.id)

    @property
    def people_have_lists(self) -> bool:
        return bool(self._of_people)

    def _last(self, said: Said, lists: Sequence[ListRef]) -> Chosen | None:
        """The list last spoken of there, unless it is somebody else's own."""
        if (spoken := self._places.last(said)) is None:
            return None
        ref = next((r for r in lists if r.entity_id == spoken.chosen.ref.entity_id), None)
        if ref is None or self.is_private(ref, said):
            return None
        return replace(spoken.chosen, ref=ref)

    def _by_id(self, entity: str, lists: Sequence[ListRef], said: Said) -> ListRef:
        for ref in lists:
            if ref.entity_id == entity:
                return ref
        raise self._none(said.words.data["called"]["own"], lists, said)

    def is_called(self, name: str, known: Words) -> bool:
        """Whether a list has a name, as far as is known without looking. One that is a room's too
        is for the room: "put the heating on in the kitchen"."""
        likeness, found = _by_name(name, self._lists.known or (), known)
        is_name = likeness == 0 and bool(found)
        return is_name and all(words(room) != words(name) for room in self._rooms())

    def named(self, name: str, known: Words) -> dict[str, str] | None:
        """The list that a name says, as a request says it; None when there is none called that."""
        for kind in ("shopping", "to_do"):
            if _bare(name, known) == _bare(known.data["called"][kind], known):
                return {"list": kind}
        return {"known": name} if self.is_called(name, known) else None

    def names_only_a_list(self, text: str, known: Words) -> bool:
        """Whether somebody says no more than which list: "no, on the packing list"."""
        said, leading = words(text), {*known.data["leading"]}
        starts = (n for n in range(len(said)) if leading.issuperset(said[:n]))
        return any(self.named(" ".join(said[n:]), known) is not None for n in starts)

    def with_its_list(self, said: Said, argument: str = "things") -> Said:
        """The same request with the list that is named at the end of the things, where there is one
        called that: "everything on Sam's jobs", but not "the label on the bottle"."""
        text = said.text(argument) or ""
        for at in () if argument == "things" and said.names_a_list else _ON.finditer(text):
            if (which := self.named(text[at.end() :], said.words)) is not None:
                nothing = dict.fromkeys(WHICH)
                return said.saying(**{**nothing, **which, argument: text[: at.start()]})
        return said

    async def another(self, said: Said, than: Request) -> Chosen:
        """The list that somebody means who only says that it was the wrong one. Raises `Reply`
        with the question which, when there are several others."""
        last = self._last(said, lists := await self._lists.all())
        wrong = {change.ref.entity_id for change in than.changes} or {last and last.ref.entity_id}
        found = [
            ref
            for ref in lists
            if ref.here and ref.entity_id not in wrong and not self.is_private(ref, said)
        ]
        if len(found) != 1:
            raise self._which_of(found or lists, said)
        return self.chosen(found[0], said)

    async def _by_name(self, name: str, lists: Sequence[ListRef], said: Said) -> Chosen:
        likeness, found = _by_name(name, lists, said.words)
        if not found:  # it may be new
            lists = await self._lists.all(fresh=True)
            likeness, found = _by_name(name, lists, said.words)
        called = name if said.text("known") else said.words.data["called"]["any"].format(name=name)
        if not found:
            for purpose in ("shopping", "to_do"):
                if ends_with(name, said.words.data[purpose]):
                    return self._of_kind(purpose, lists, said)
            raise self._none(called, lists, said)
        if len(found) > 1:
            raise self._which_of(found, said)
        chosen = self.chosen(found[0], said)
        # "The groceries", but neither "the packing" nor "the shipping list".
        is_name = likeness < HEARD and (said.text("known") is None or name.endswith("s"))
        return replace(chosen, called=called) if is_name else chosen

    def _some(self, kind: str, lists: Sequence[ListRef], known: Words) -> list[ListRef]:
        """The lists that may be the home's shopping list or to-do list: the one that the
        administrator chose, else one that is called so, else all those whose names say it."""
        if (chosen := self._set.get(kind)) is not None:
            return [ref for ref in lists if ref.entity_id == chosen]
        homes = [ref for ref in lists if not self.is_own(ref)]
        plainly = _bare(known.data["called"][kind], known)
        named = [ref for ref in homes if any(_bare(n, known) == plainly for n in ref.names)]
        if named:
            return named
        return [
            ref
            for ref in homes
            if any(ends_with(" ".join(_bare(n, known)), known.data[kind]) for n in ref.names)
        ]

    def _of_kind(
        self, kind: str, lists: Sequence[ListRef], said: Said, *, only: bool = False
    ) -> Chosen:
        """The home's shopping list or to-do list; with `only`, else the only list there is."""
        some = self._some(kind, lists, said.words)
        called: str = said.words.data["called"][kind]
        if len(some) > 1:
            last = self._last(said, lists)
            if last is not None and last.ref in some:
                return replace(last, called=called)
            raise self._which_of(some, said)
        if some:
            return Chosen(some[0], _purpose(kind), called)
        if only and len(lists) == 1:
            return self.chosen(lists[0], said)
        raise self._none(called, lists, said)

    def chosen(self, ref: ListRef, said: Said) -> Chosen:
        """A list with what it is for, and what to call it where nobody has named it."""
        data = said.words.data
        for kind in ("shopping", "to_do"):
            some = self._some(kind, self._lists.known or (ref,), said.words)
            if some == [ref]:
                return Chosen(ref, _purpose(kind), data["called"][kind])
        if ref.entity_id == self._own(said):
            return Chosen(ref, "to_do", data["called"]["own"])
        tasks = self.is_own(ref) or any(ends_with(n, data["to_do"]) for n in ref.names)
        shopping = any(ends_with(n, data["shopping"]) for n in ref.names)
        name = said.words.as_said(ref.name, title=True)
        plain = _bare(name, said.words) == words(name)
        called = data["called"]["any"].format(name=name) if plain else name
        return Chosen(ref, "to_do" if tasks else "shopping" if shopping else "other", called)

    def _which_of(self, found: Sequence[ListRef], said: Said) -> Reply:
        some = found[:8]
        short = self.short(some, said)
        names = {name: ref.entity_id for name, ref in zip(short, some, strict=True)}
        others = {name: ref.entity_id for ref in some for name in ref.names}
        if len(names) < 2:  # they have the same name
            return Reply(
                "core.lists.no_list",
                severity="warning",
                facts={"list": TextFact(value=found[0].name)},
            )
        return Reply(
            "core.lists.which_list",
            facts={"lists": ListFact(items=tuple(names))},
            ask=Ask(argument="list_id", choices={**others, **names}),
        )

    def _none(self, called: str, lists: Sequence[ListRef], said: Said) -> Reply:
        facts: dict[str, object] = {"list": TextFact(value=called)}
        if others := self.short(lists[:8], said):
            facts["lists"] = ListFact(items=tuple(others))
        return Reply("core.lists.no_list", severity="warning", facts=facts, yields=True)


def _purpose(kind: str) -> Purpose:
    return "shopping" if kind == "shopping" else "to_do"


def _bare(name: str, known: Words) -> tuple[str, ...]:
    """A list's name without the word "list"."""
    said = words(name)
    return tuple(w for w in said if w not in known.data["list"]) or said


def _by_name(name: str, lists: Sequence[ListRef], known: Words) -> tuple[int, list[ListRef]]:
    """The lists that a name may mean, with how well it fits: those that have it (0), else those
    with all of it in their own, else those that sound like it (`HEARD`)."""
    asked = _bare(name, known)
    ranks: dict[int, list[ListRef]] = {}
    for ref in lists:
        fits = [rank for n in ref.names if (rank := _likeness(asked, _bare(n, known))) is not None]
        if fits:
            ranks.setdefault(min(fits), []).append(ref)
    return min(ranks.items(), key=lambda rank: rank[0]) if ranks else (HEARD, [])


def _likeness(asked: Sequence[str], have: Sequence[str]) -> int | None:
    if "".join(asked) == "".join(have) or (len(asked) == len(have) and all(map(same, asked, have))):
        return 0
    if all(any(same(a, h) for h in have) for a in asked) or joined(asked, have):
        return 1
    if all(any(same(a, h) for a in asked) for h in have):
        return 2
    return HEARD if all(any(alike(a, h) for h in have) for a in asked) else None


def open_items(items: Collection[Item]) -> list[Item]:
    return [item for item in items if not item.done]


__all__ = [
    "ADDING",
    "DEED_S",
    "LIST_S",
    "Chosen",
    "Finder",
    "Places",
    "Reply",
    "Said",
    "Span",
    "Spoken",
    "Way",
    "open_items",
]
