"""Putting things on a list, ticking them off, taking them off and clearing it; and taking back what
was just done."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher

from seneschal.api import (
    DECLINED,
    Ask,
    CountFact,
    DateFact,
    Fact,
    HomeAssistantError,
    HomeAssistantUnavailable,
    ListFact,
    Outcome,
    TextFact,
    without_politeness,
)
from seneschal.api.names import ways
from seneschal.modules.skill_lists.asking import (
    DEED_S,
    Chosen,
    Finder,
    Places,
    Reply,
    Said,
    Spoken,
    Way,
    open_items,
)
from seneschal.modules.skill_lists.lists import Can, Change, Item, Lists, take_back
from seneschal.modules.skill_lists.reading import items_of
from seneschal.modules.skill_lists.things import Fit, Thing

#: The most things that somebody is asked to choose from.
CHOICES = 8
#: The most things that are named when they are put back.
NAMED = 5
#: How much of a thing must be as what was misheard for it.
ALIKE = 0.5


@dataclass(frozen=True)
class Match:
    """The things on a list that somebody may mean by one."""

    said: Thing
    chosen: Chosen
    items: tuple[Item, ...]
    #: Whether it is plain that they mean it, though perhaps not which.
    sure: bool = True
    #: Whether each has just the name that was said, in whatever amount: then all are meant.
    same: bool = False


@dataclass
class Meant:
    """What somebody means, by list, and what of it is on none."""

    items: dict[str, tuple[Chosen, list[Item]]] = field(
        default_factory=dict[str, tuple[Chosen, list[Item]]]
    )
    missing: list[Thing] = field(default_factory=list[Thing])
    #: What each list held.
    before: dict[str, Sequence[Item]] = field(default_factory=dict[str, Sequence[Item]])
    #: Where something was looked for first.
    first: Chosen | None = None
    #: What was done there just before in the same way: it may only be said again.
    deed: Spoken | None = None
    #: Whether something that was named has just been taken off.
    again: bool = False

    def put(self, chosen: Chosen, items: Iterable[Item]) -> None:
        _, there = self.items.setdefault(chosen.ref.entity_id, (chosen, []))
        there += (item for item in items if item not in there)

    @property
    def uids(self) -> list[str]:
        return [item.uid for _, items in self.items.values() for item in items]


class Changing:
    def __init__(
        self, lists: Lists, finder: Finder, places: Places, logger: logging.Logger
    ) -> None:
        self._lists = lists
        self._finder = finder
        self._places = places
        self._logger = logger

    # Putting things on a list.

    async def add(self, said: Said) -> Outcome:
        if said.text("instead"):
            return await self._put_right(said)
        is_new = said.text("new") is not None
        if is_new and not said.names_a_list:
            return Outcome(key="core.lists.no_list.new", severity="warning")
        if (answer := said.text("answer")) is not None:
            if self._finder.names_only_a_list(answer, said.words):
                return Outcome(key=DECLINED)
            answer = without_politeness(answer, said.context.language)
            said = self._finder.with_its_list(said.saying(answer=answer), "answer")
        try:
            chosen = await self._for(said)
        except Reply as reply:
            if is_new and reply.outcome.key == "core.lists.no_list":
                facts = {"list": reply.outcome.facts["list"]}
                raise Reply("core.lists.no_list.new", severity="warning", facts=facts) from reply
            raise
        things = self._things(said, chosen)
        if said.text("answer") and not self._is_answer(said, chosen, things):
            return Outcome(key=DECLINED)
        if not things:
            self._places.spoke(said, chosen, "told")
            ask = Ask(argument="answer", words=True)
            return Outcome(key="core.lists.what", facts={"list": chosen.fact}, ask=ask)
        items = await items_of(self._lists, chosen)
        unsure = said.text("maybe") == "yes" and not said.text("sure")
        if unsure and not self._known(said, things, items):
            self._places.spoke(said, chosen, "told", things=things)
            return Outcome(
                key="core.lists.add_it",
                facts={"things": self._names(said, things), "list": chosen.fact},
                ask=Ask(argument="sure", yes="yes"),
            )
        return await self._put(said, chosen, things, items)

    async def _for(self, said: Said) -> Chosen:
        """The list that something is for. Nobody wants milk among the tasks, nor "ring the school"
        on the shopping list, only because that was the last one spoken of. In a home that has no
        other it goes there all the same."""
        if (kind := self._finder.elsewhere(said)) is None:
            return await self._finder.which(said)
        try:
            return await self._finder.which(said.saying(list="me" if kind == "to_do" else kind))
        except Reply as reply:
            if reply.outcome.key != "core.lists.no_list":
                raise
            return await self._finder.which(said)

    def _things(self, said: Said, chosen: Chosen) -> list[Thing]:
        """What is to go on a list. "It" is what was last spoken of."""
        if said.text("it"):
            spoken = self._places.last(said, DEED_S)
            return [*spoken.things] if spoken is not None else []
        text = ", ".join(filter(None, map(said.text, ("things", "answer", "also"))))
        to_do = chosen.purpose == "to_do"
        some = said.words.either if said.text("either") else said.words.each
        things = said.words.tasks(text) if to_do else some(text)
        if said.text("maybe") == "ended":  # "the tin is empty, add some": what was in it is asked
            things = [thing for thing in things if not said.words.is_container(thing)]
        # What a list has no place of its own for is kept in words: "at 3", "for the party".
        more = [said.text("part")] if to_do else []
        for name, word in (("at", "at"), ("purpose", "for")):
            if (rest := said.text(name)) is not None:
                more.append(f"{word} {rest}")
        end = "".join(f" {words}" for words in more if words)
        return [replace(t, text=f"{t.text}{end}", name=f"{t.name}{end}") for t in things]

    @staticmethod
    def _is_answer(said: Said, chosen: Chosen, things: Sequence[Thing]) -> bool:
        """Whether what somebody says when asked what to put on a list is for it, and not another
        request: "what time is it?", or "turn off the lights" where the list is for shopping."""
        if not things or said.words.is_question(said.text("answer") or ""):
            return False
        return chosen.purpose == "to_do" or not any(map(said.words.is_task, things))

    def _known(self, said: Said, things: Sequence[Thing], items: Sequence[Item]) -> bool:
        """Whether all of them are things to buy, as far as is known: common ones, or some that
        were on the list before."""

        def was_there(thing: Thing) -> bool:
            fits = (said.words.fit(thing, said.words.thing(item.text)) for item in items)
            return any(fit is not None and fit <= Fit.KIND for fit in fits)

        return all(said.words.is_goods(thing) or was_there(thing) for thing in things)

    async def _put(
        self, said: Said, chosen: Chosen, things: Sequence[Thing], items: Sequence[Item]
    ) -> Outcome:
        """Put things on a list, but for those that it has. What was ticked off is put back."""
        ref, day = chosen.ref, said.day()
        due = day.format_iso() if day is not None and Can.HAVE_DAYS in ref.can else None
        added: list[Thing] = []
        already: list[Item] = []
        failed: list[Thing] = []
        for n, thing in enumerate(things):
            there = [item for item in items if self._is_there(said, thing, item)]
            try:
                if there and not there[0].done and due in {None, there[0].due}:
                    already.append(there[0])
                    continue
                if there:
                    await self._want_again(chosen, there[0], due)
                else:
                    await self._lists.add(ref, said.words.as_written(thing.text), due)
                added.append(thing)
            except HomeAssistantError as err:
                self._logger.warning("%s did not take a thing: %s", ref.entity_id, err)
                failed.append(thing)
            except HomeAssistantUnavailable as err:
                self._logger.warning("%s does not answer: %s", ref.entity_id, err)
                failed += things[n:]
                break
        change = await self._changed(said, chosen, items, added)
        uids = [uid for one in change for uid in one.after]
        self._places.spoke(said, chosen, "added", things=things, uids=uids, changes=change)
        facts: dict[str, Fact] = {"list": chosen.fact}
        if failed:
            if not added:
                facts["things"] = self._names(said, failed)
                return Outcome(key="core.lists.failed", severity="error", facts=facts)
            facts |= {"things": self._names(said, added), "failed": self._names(said, failed)}
            return Outcome(key="core.lists.added.partly", severity="warning", facts=facts)
        if not added:
            facts["things"] = self._items(said, already)
            return Outcome(key="core.lists.already", facts=facts)
        facts["things"] = self._names(said, added)
        # "This evening" is in the thing's name, and says the day as well.
        if day is not None and (said.text("day") or said.number("date") or due is None):
            facts["day"] = DateFact.of(day)
            key = "core.lists.added.day" if due is not None else "core.lists.no_dates"
            return Outcome(key=key, facts=facts)
        if already:
            facts["already"] = self._items(said, already)
            return Outcome(key="core.lists.added.some", facts=facts)
        return Outcome(key="core.lists.added", facts=facts)

    def _is_there(self, said: Said, thing: Thing, item: Item) -> bool:
        """Whether a thing is on the list, and needs no second place there: one that is to be
        bought in whatever amount, or one that was ticked off and is wanted again just so."""
        on = said.words.thing(item.text)
        if said.words.fit(thing, on) is not Fit.SAME:
            return not (thing.amount or item.done) and said.words.is_enough(thing, on)
        enough = not thing.amount and not item.done
        whole = Thing(thing.text, thing.text).words == Thing(on.text, on.text).words
        return enough or whole or thing.is_as_much(on)

    async def _want_again(self, chosen: Chosen, item: Item, due: str | None) -> None:
        if item.done:
            await self._lists.tick(chosen.ref, item, done=False)
        if due is not None and item.due != due:
            await self._lists.change(chosen.ref, item, due_date=due)

    async def _changed(
        self, said: Said, chosen: Chosen, before: Sequence[Item], things: Sequence[Thing]
    ) -> list[Change]:
        """What putting these things on a list did to it. Another may change it meanwhile, and that
        is not to be taken back."""
        if not things:
            return []
        try:
            after = await self._lists.items(chosen.ref)
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            self._logger.warning("%s cannot be read again: %s", chosen.ref.entity_id, err)
            return []
        change = Change.of(chosen.ref, before, after)
        ours: dict[str, str] = {}
        for uid, item in change.after.items():
            on = said.words.thing(item.text)  # a list may keep only a part of it as its name
            fits = ((said.words.fit(thing, on), thing.fits(on)) for thing in things)
            best = [min((f for f in some if f is not None), default=None) for some in fits]
            found = [(fit, n) for n, fit in enumerate(best) if fit is not None and fit <= Fit.PART]
            if found:
                ours[uid] = things[min(found)[1]].text
        return [replace(change.only(ours or change.after), said=ours)]

    async def _put_right(self, said: Said) -> Outcome:
        """Put right what was misheard: "no, I said oat milk"."""
        spoken = self._places.last(said, DEED_S)
        if spoken is None or not spoken.things:
            return Outcome(key=DECLINED)
        chosen = spoken.chosen
        meant, was = self._things(said, chosen), [*spoken.things]
        is_likely = said.words.is_said_alone(meant, tasks=chosen.purpose == "to_do") or all(
            max(_likeness(one, thing) for one in was) >= ALIKE for thing in meant
        )
        if not meant or not is_likely:  # "no, I said turn on the lights" is about no list
            return Outcome(key=DECLINED)
        named = said.words.each(said.text("wrong") or "") or meant
        wrong: list[Thing] = []
        for thing in named[: len(was)]:
            nearest = max(was, key=lambda one: _likeness(one, thing))
            was.remove(nearest)
            wrong.append(nearest)
        off = await self._take_off_again(said, wrong)
        # A thing that is kept has no second place: "no, I said milk and eggs".
        outcome = await self._put(said, chosen, meant, await items_of(self._lists, chosen))
        if off and outcome.key == "core.lists.added":
            facts = {**outcome.facts, "instead": self._names(said, off)}
            return Outcome(key="core.lists.added.instead", facts=facts)
        return outcome

    async def moved(self, said: Said, wrong: Sequence[Change], outcome: Outcome) -> Outcome:
        """Take back what a request did to the `wrong` list, now that the right one has it."""
        for change in reversed(wrong):
            await take_back(self._lists, change)
        asked = self._places.request(said)
        if asked is not None and asked.said.tool_id == "core.lists.add":
            self._places.moved(said, wrong)
        elif asked is None or not asked.changes:
            self._places.undone(said)
        if outcome.key != "core.lists.added":
            return outcome
        return Outcome(key="core.lists.added.moved", facts=outcome.facts)

    async def _take_off_again(self, said: Said, things: Sequence[Thing]) -> list[Thing]:
        """Take back that some things were put on a list just now; which of them that was."""
        spoken, off = self._places.deed(said), list[Thing]()
        for change in spoken.changes if spoken is not None else ():
            for thing in things:
                fits = (
                    uid
                    for uid, item in change.after.items()
                    if said.words.fit(thing, said.words.thing(item.text)) is not None
                )
                if uids := [*fits]:
                    await take_back(self._lists, change.only(uids))
                    off.append(thing)
        return off

    # Ticking things off, and taking them off.

    async def done(self, said: Said) -> Outcome:
        said = self._finder.with_its_list(said)
        if self._is_all(said):
            # "We've got everything" is about a list only while that is spoken of.
            if said.text("maybe") and not said.names_a_list and self._places.last(said) is None:
                return Outcome(key=DECLINED)
            return await self._all_done(said)
        if said.text("instead"):
            return await self._instead(said, "done")
        meant = await self._meant(said, "done")
        now = {entity: open_items(items) for entity, (_, items) in meant.items.items()}
        if meant.items and not any(now.values()):
            chosen, items = next(iter(meant.items.values()))
            things = [said.words.thing(item.text) for item in items]
            self._places.spoke(said, chosen, "told", things=things, tried="done")
            facts: dict[str, Fact] = {"things": self._items(said, items), "list": chosen.fact}
            return Outcome(key="core.lists.done.already", facts=facts)
        return await self._change(said, meant, "done")

    @staticmethod
    def _is_all(said: Said) -> bool:
        """Whether somebody means all that there is, by "everything"."""
        text = said.text("things")
        return text is not None and text.casefold() in said.words.data["all"]

    async def _all_done(self, said: Said) -> Outcome:
        chosen = await self._finder.which(said)
        if self._finder.is_private(chosen.ref, said):
            raise Reply("core.lists.private", severity="warning", facts={"list": chosen.fact})
        items = await items_of(self._lists, chosen)
        wanted = open_items(items)
        if not wanted:
            self._places.spoke(said, chosen, "told")
            return Outcome(key="core.lists.empty", facts={"list": chosen.fact})
        for item in wanted:
            await self._lists.tick(chosen.ref, item)
        change = Change.of(chosen.ref, items, await self._lists.items(chosen.ref))
        self._places.spoke(said, chosen, "done", changes=[change.only(item.uid for item in wanted)])
        facts: dict[str, Fact] = {
            "count": CountFact(value=len(wanted), unit="thing"),
            "list": chosen.fact,
        }
        return Outcome(key="core.lists.done.all", facts=facts)

    async def remove(self, said: Said) -> Outcome:
        said = self._finder.with_its_list(said)
        if self._is_all(said):
            return await self.clear(said.saying(what="all"))
        if said.text("instead") == "yes":
            return await self._instead(said, "removed")
        last, deed = self._places.last(said, DEED_S), self._places.deed(said)
        if said.text("it") and last is not None and last.way == "added" and last.changes:
            return await self.undo(said)
        if said.text("instead") and deed is not None and deed.way != "added":
            return await self._put_some_back(said, deed)
        # What is on the list instead of "not the butter" may be said next.
        tried: Way | None = "added" if said.text("instead") else None
        return await self._change(said, await self._meant(said, "removed"), "removed", tried)

    async def _put_some_back(self, said: Said, deed: Spoken) -> Outcome:
        """Take back what was done to some of the things only: "not the eggs"."""
        named, back = said.words.each(said.text("things") or ""), list[Item]()
        for change in deed.changes:
            some = [
                item
                for item in change.before.values()
                if any(said.words.fit(t, said.words.thing(item.text)) is not None for t in named)
            ]
            if some:
                await take_back(self._lists, change.only(item.uid for item in some))
                back += some
        if not back:
            return Outcome(key=DECLINED)
        self._places.undone(said)
        self._places.spoke(said, deed.chosen, "told", things=named, tried=deed.way)
        facts: dict[str, Fact] = {
            "things": self._items(said, back),
            "count": CountFact(value=len(back), unit="thing"),
            "list": self._called(said, deed),
        }
        return Outcome(key="core.lists.back", facts=facts)

    async def _instead(self, said: Said, way: Way) -> Outcome:
        """Put right what was misheard as another thing: "no, the oat milk"."""
        last, deed = self._places.last(said, DEED_S), self._places.deed(said)
        in_vain = last is not None and last.tried == way  # there is nothing to put back
        before = last if in_vain else deed
        if before is None or not (in_vain or (before.way == way and before.changes)):
            return Outcome(key=DECLINED)
        there = said if in_vain else said.saying(list_id=before.chosen.ref.entity_id)
        meant = await self._meant(there, way)
        likely = max((_likeness(o, t) for o in before.things for t in meant.missing), default=1.0)
        if not meant.items and likely < ALIKE:  # "no, I said turn on the lights" is about no list
            return Outcome(key=DECLINED)
        if in_vain:
            return await self._change(said, meant, way)
        back = await self.undo(said)
        if not meant.items:
            return back
        # What it held before was read while the wrong one was off it.
        entity, (chosen, _) = next(iter(meant.items.items()))
        meant.before[entity] = await items_of(self._lists, chosen)
        outcome = await self._change(said, meant, way)
        facts = {**outcome.facts, "instead": self._names(said, before.things)}
        return Outcome(key=f"core.lists.{way}.instead", facts=facts)

    async def _change(
        self, said: Said, meant: Meant, way: Way, tried: Way | None = None
    ) -> Outcome:
        """Tick off or take off the things that are meant, and say so, and what is on no list."""
        if not meant.items:
            by_the_way = said.text("maybe") or said.text("again") == "bare"
            if (by_the_way and not meant.again) or not meant.missing:
                return Outcome(key=DECLINED)
            facts: dict[str, Fact] = {"things": self._missing(said, meant)}
            if meant.first is not None:  # "add it then"
                self._places.spoke(said, meant.first, "told", things=meant.missing, tried=way)
                facts["list"] = meant.first.fact
            return Outcome(key="core.lists.not_on_it", severity="warning", facts=facts)
        things: list[Item] = []
        changes: list[Change] = []
        left = 0
        for entity, (chosen, items) in meant.items.items():
            if way == "removed":
                await self._lists.remove(chosen.ref, items)
            for item in open_items(items) if way == "done" else ():
                await self._lists.tick(chosen.ref, item)
            after = await self._lists.items(chosen.ref)
            uids = {item.uid for item in items}
            changes.append(Change.of(chosen.ref, meant.before[entity], after).only(uids))
            things += items
            left += len(open_items(after))
        chosen = next(iter(meant.items.values()))[0]
        named = [said.words.thing(item.text) for item in things]
        uids = meant.uids
        self._places.spoke(said, chosen, way, things=named, uids=uids, changes=changes, tried=tried)
        several = ListFact(items=tuple(one.called for one, _ in meant.items.values()))
        facts = {
            "things": self._items(said, things),
            "list": several if way == "removed" else chosen.fact,
            "left": CountFact(value=left),
        }
        if meant.missing:
            facts["missing"] = self._missing(said, meant)
        some = ".some" if meant.missing else ""
        return Outcome(key=f"core.lists.{way}{some}", facts=facts)

    async def _meant(self, said: Said, way: Way) -> Meant:
        """The things on a list that somebody means. Raises `Reply` with the question which, when
        what they said does not tell."""
        spoken = self._places.last(said, DEED_S) if said.text("it") else None
        is_said = self._finder.is_said(said)
        if spoken is not None:
            some = [spoken.chosen]
        elif is_said or not (some := await self._finder.likely(said)):
            some = [await self._finder.which(said)]
        lists: list[tuple[Chosen, Sequence[Item]]] = []
        for chosen in some:
            if self._finder.is_private(chosen.ref, said):
                raise Reply("core.lists.private", severity="warning", facts={"list": chosen.fact})
            if chosen.ref.here or len(some) == 1:
                lists.append((chosen, await items_of(self._lists, chosen)))
        meant = Meant(before={chosen.ref.entity_id: items for chosen, items in lists})
        deed = self._places.deed(said)
        if deed is not None and deed.way == way and deed.chosen.ref.entity_id in meant.before:
            meant.deed = deed
        meant.first = some[0]
        if said.text("did"):
            meant.first = next((one for one in some if one.purpose == "to_do"), some[0])
        matches: list[Match] = []
        if spoken is not None:
            chosen, items = lists[0]
            some_items = tuple(item for item in items if item.uid in spoken.uids)
            if not some_items:  # what was put back is another one there
                matches = self._matches(said, lists, meant, [[thing] for thing in spoken.things])
            elif said.text("it") == "them":
                meant.put(chosen, some_items)
            else:
                matches.append(Match(Thing("", ""), chosen, some_items))
        else:
            matches = self._matches(said, lists, meant)
            meant.again = any(_again(said, [thing], meant.deed) for thing in meant.missing)
            if meant.missing and not (matches or meant.again or is_said):
                some = await self._finder.others(said, some)
                lists = [(chosen, await items_of(self._lists, chosen)) for chosen in some]
                meant.before |= {chosen.ref.entity_id: items for chosen, items in lists}
                meant.missing.clear()
                matches = self._matches(said, lists, meant)
        for match in matches:
            meant.put(match.chosen, self._which_of(said, match))
        return meant

    def _matches(
        self,
        said: Said,
        lists: Sequence[tuple[Chosen, Sequence[Item]]],
        meant: Meant,
        things: Sequence[Sequence[Thing]] | None = None,
    ) -> list[Match]:
        """What fits each thing that somebody names, or that they are known to mean; what is on none
        of these lists is `missing`."""
        found: list[Match] = []
        items = [item for _, items in lists for item in items]
        for ways_ in self._said_things(said, items) if things is None else things:
            match = self._match(said, ways_, lists, meant.deed)
            if match is None:
                meant.missing.append(ways_[0])
            else:
                found.append(match)
        return found

    def _said_things(self, said: Said, items: Iterable[Item]) -> list[list[Thing]]:
        """The things that somebody names, each in the ways that it may be written. All of it is
        one when that is what stands there."""
        if (did := said.text("did")) is not None:
            return [said.words.did(thing.text) for thing in said.words.each(did)]
        text = said.text("things") or ""
        whole = said.words.thing(said.words.bare(text))
        on = [said.words.thing(item.text) for item in items]
        if any(said.words.fit(whole, thing) is Fit.SAME for thing in on):
            return [[whole]]
        return [[thing] for thing in said.words.each(text)]

    def _match(
        self,
        said: Said,
        thing: Sequence[Thing],
        lists: Sequence[tuple[Chosen, Sequence[Item]]],
        deed: Spoken | None,
    ) -> Match | None:
        """What fits a thing best: what is still to be done, then what is ticked off, then what is
        only like it. What was ticked off or taken off just before may be said again, by somebody
        who did not hear the reply, and then no other is meant."""
        plainly = said.text("maybe") is not None or said.text("did") is not None
        ranks: defaultdict[tuple[int, Fit, int, int], list[Item]] = defaultdict(list)
        for fit, less in _again(said, thing, deed):
            ranks[0, fit, less, 0] += ()  # it is not there any more
        for n, (_, items) in enumerate(lists):
            for item in items:
                fits = _fits(said, thing, said.words.thing(item.text))
                if fits is None:
                    continue
                fit, less = fits
                again = deed is not None and item.uid in deed.uids
                turn = (1 if item.done and not again else 0) if fit <= Fit.KIND else 2
                if (turn == 2 and item.done) or (plainly and turn):
                    continue
                if said.text("did") and fit is not Fit.SAME:
                    continue
                ranks[turn, fit, less, n].append(item)
        if not ranks:
            return None
        (turn, fit, _, n), items = min(ranks.items())
        if not items:
            return None
        items = open_items(items) or items
        chosen = lists[n][0]
        # "The fence" is "paint the fence", but "the apples" are no "apple juice".
        only = said.words.thing(items[0].text) if len(items) == 1 else None
        task = only is not None and fit == Fit.PART and said.words.is_task(only)
        same = fit == Fit.SAME and not thing[0].amount
        return Match(thing[0], chosen, tuple(items), sure=turn < 2 or task, same=same)

    def _which_of(self, said: Said, match: Match) -> list[Item]:
        """The things of a match that are meant: all of them when they are the same thing. Raises
        `Reply` with the question which."""
        before = [uid for uid in (said.text("chosen") or "").split("\n") if uid]
        if picked := [item for item in match.items if item.uid in before]:
            return picked
        things = [said.words.thing(item.text) for item in match.items]
        alike = {(thing.words, thing.measure) for thing in things}
        if match.sure and (match.same or len(alike) == 1):
            return [*match.items]
        names: dict[str, list[str]] = {}
        for item in match.items:
            names.setdefault(said.words.as_said(item.text), []).append(item.uid)
        values = {name: "\n".join((*before, *uids)) for name, uids in [*names.items()][:CHOICES]}
        facts: dict[str, Fact] = {
            "things": ListFact(items=tuple(values)),
            "list": match.chosen.fact,
        }
        if match.said.name:  # not for "it"
            facts["thing"] = TextFact(value=match.said.name)
        uids = [item.uid for item in match.items]
        self._places.spoke(said, match.chosen, "told", things=[match.said], uids=uids)
        if len(values) == 1:
            ask = Ask(argument="chosen", yes=next(iter(values.values())))
            raise Reply("core.lists.which_thing.one", facts=facts, ask=ask)
        every = "\n".join((*before, *(item.uid for item in match.items)))
        choices = {
            **dict.fromkeys(said.words.data["all"], every),
            **ways(values.items(), match.said.name),
        }
        raise Reply(
            "core.lists.which_thing", facts=facts, ask=Ask(argument="chosen", choices=choices)
        )

    # Clearing a list.

    async def clear(self, said: Said) -> Outcome:
        """Take everything off a list, or only what is ticked off."""
        chosen = await self._finder.which(said)
        if self._finder.is_private(chosen.ref, said):
            raise Reply("core.lists.private", severity="warning", facts={"list": chosen.fact})
        items = await items_of(self._lists, chosen)
        wanted = open_items(items)
        facts: dict[str, Fact] = {"list": chosen.fact}
        only_done = said.text("what") == "done"
        if only_done or not wanted:
            done = [item for item in items if item.done]
            if not done:
                self._places.spoke(said, chosen, "told")
                key = "core.lists.empty.done" if only_done else "core.lists.empty"
                return Outcome(key=key, facts=facts)
            await self._lists.remove_done(chosen.ref)
            await self._cleared(said, chosen, items, done)
            facts["count"] = CountFact(value=len(done), unit="thing")
            return Outcome(key="core.lists.cleared.done", facts=facts)
        # What somebody has added since the question stays.
        off = [item for item in items if item.uid in (said.text("sure") or "").split("\n")]
        if not off:
            facts["count"] = CountFact(value=len(wanted), unit="thing")
            self._places.spoke(said, chosen, "told")
            ask = Ask(argument="sure", yes="\n".join(item.uid for item in items))
            return Outcome(key="core.lists.clear_all", facts=facts, ask=ask)
        await self._lists.remove(chosen.ref, off)
        await self._cleared(said, chosen, items, off)
        facts["count"] = CountFact(value=len(open_items(off)), unit="thing")
        return Outcome(key="core.lists.cleared", facts=facts)

    async def _cleared(
        self, said: Said, chosen: Chosen, before: Sequence[Item], off: Sequence[Item]
    ) -> None:
        after = await self._lists.items(chosen.ref)
        change = Change.of(chosen.ref, before, after).only(item.uid for item in off)
        self._places.spoke(said, chosen, "cleared", changes=[change])

    # Taking it back.

    async def undo(self, said: Said) -> Outcome:
        """Take back what was just done to a list: all of it that was said in one sentence."""
        spoken = self._places.deed(said)
        if spoken is None or not spoken.changes:
            return Outcome(key="core.lists.nothing_back", severity="warning")
        chosen = spoken.chosen
        if spoken.way == "moved":  # it goes back where it was first
            chosen = self._finder.chosen(spoken.changes[-1].ref, said)
        added = [
            replace(item, text=change.said.get(item.uid, item.text))
            for change in spoken.changes
            for item in change.added
        ]
        gone = [item for change in spoken.changes for item in change.gone]
        if said.text("put") and not gone:  # "put it back" is not for what is on the list
            return Outcome(key="core.lists.nothing_back", severity="warning")
        for change in reversed(spoken.changes):
            await take_back(self._lists, change)
        self._places.undone(said)
        self._places.spoke(said, chosen, "told", things=spoken.things)
        moved = ListFact(items=(chosen.called,))
        facts: dict[str, Fact] = {
            "list": moved if spoken.way == "moved" else self._called(said, spoken)
        }
        if spoken.way == "added" and added:
            left = open_items(await self._lists.items(chosen.ref))
            facts |= {"things": self._items(said, added), "left": CountFact(value=len(left))}
            return Outcome(key="core.lists.removed", facts=facts)
        items = gone or [item for change in spoken.changes for item in change.before.values()]
        if len(items) <= NAMED:
            facts["things"] = self._items(said, items)
        facts["count"] = CountFact(value=len(items), unit="thing")
        return Outcome(key="core.lists.back", facts=facts)

    # What is said of them.

    def _called(self, said: Said, spoken: Spoken) -> ListFact:
        """The lists that something was done to in one sentence."""
        first = spoken.chosen
        names = (
            first.called if ref.entity_id == first.ref.entity_id else self._finder.called(ref, said)
            for ref in (change.ref for change in spoken.changes)
        )
        return ListFact(items=tuple(dict.fromkeys(names)))

    def _names(self, said: Said, things: Iterable[Thing]) -> ListFact:
        return ListFact(items=said.words.named(things))

    @staticmethod
    def _missing(said: Said, meant: Meant) -> ListFact:
        return ListFact(items=said.words.named(meant.missing, said.context.text))

    def _items(self, said: Said, items: Iterable[Item]) -> ListFact:
        """Things as they stand on a list, so that a mishearing is obvious."""
        return ListFact(items=tuple(dict.fromkeys(said.words.as_said(i.text) for i in items)))


def _fits(said: Said, thing: Sequence[Thing], on: Thing) -> tuple[Fit, int] | None:
    """How well what stands on a list fits a thing, in whatever way that may be written, and then
    whether it is less or more of it than was said."""
    fits = [fit for one in thing if (fit := said.words.fit(one, on)) is not None]
    other = bool(thing[0].amount) and not thing[0].is_as_much(on)
    return (min(fits), int(other)) if fits else None


def _again(said: Said, thing: Sequence[Thing], deed: Spoken | None) -> list[tuple[Fit, int]]:
    """How well it fits what was just taken off a list."""
    if deed is None or deed.way != "removed":
        return []
    every = (_fits(said, thing, on) for on in deed.things)
    return [fits for fits in every if fits is not None and fits[0] <= Fit.KIND]


def _likeness(one: Thing, other: Thing) -> float:
    return SequenceMatcher(None, " ".join(one.words), " ".join(other.words)).ratio()


__all__ = ["Changing"]
