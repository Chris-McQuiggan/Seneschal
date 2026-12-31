"""`core.skill.lists` in homes of every kind: which list is meant by its name, what is said when one
does not answer, and that nothing is changed that nobody meant."""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable

import pytest

from seneschal.api import (
    Health,
    HomeAssistantError,
    HomeAssistantUnavailable,
    ListFact,
    Outcome,
    TextFact,
)
from tests.fakes.lists import (
    JOBS,
    PACKING,
    PLAIN,
    SAMS,
    SHOP,
    ListsHa,
    Talk,
    done,
    due,
    home,
)

#: A list and something on it: what it is, its status and its day.
type Row = tuple[str, str, str, str | None]


def lists(*names: str) -> ListsHa:
    """A home with these lists and nothing on them; other names of one follow after a slash."""
    ha = ListsHa()
    for n, name in enumerate(names):
        own, *others = (part.strip() for part in name.split("/"))
        ha.list(f"todo.list_{n}", own, aliases=[None, *others])
    return ha


# Which list is meant.


@pytest.mark.parametrize(
    ("names", "said", "on"),
    [
        # The only one there is, whatever it is called.
        (["Fridge door"], "add milk to the list", 0),
        # What says that it is for shopping.
        (["Holiday", "Groceries"], "add milk to the shopping list", 1),
        (["Weekly shop", "Jobs"], "add milk to the list", 0),
        (["Holiday", "Corner shop / Shopping list"], "we need milk", 1),
        (["Mealie Weekly shop", "To-do"], "put milk on the shopping list", 0),
        # One that is called just so comes before those that only say it.
        (["Garden shopping", "Shopping"], "add milk to the shopping list", 1),
        # What says that it is for tasks.
        (["Shopping list", "Jobs"], "add wash the car to the to-do list", 1),
        (["Shopping list", "Weekend tasks"], "add wash the car to my to-do list", 1),
        (["Shopping list", "Family chores"], "create a task to wash the car", 1),
        # By its own name, however that is said.
        (["Shopping list", "Packing"], "add a torch to the packing list", 1),
        (["Shopping list", "Christmas presents"], "add a scarf to the christmas presents list", 1),
        (["Shopping list", "Christmas presents"], "add a scarf to the presents list", 1),
        (["Shopping list", "DIY store"], "put screws on the DIY store list", 1),
        (["Shopping list", "Campervan"], "add a kettle to the camper van list", 1),
        (["Shopping list", "Book club / Reading"], "add Emma to the reading list", 1),
        # A room may have one, though what is put on in it is for the room.
        (["Shopping list", "Kitchen"], "add a shelf to the kitchen list", 1),
    ],
)
async def test_the_list_by_its_name(names: list[str], said: str, on: int) -> None:
    ha = lists(*names)
    talk = await Talk(ha).looked()
    assert await talk.key(said) == "added", said
    assert [bool(one.items) for one in ha.lists.values()] == [n == on for n in range(len(names))]


@pytest.mark.parametrize(
    ("names", "said"),
    [
        (["Shopping list", "Kitchen"], "put the heating on in the kitchen"),
        (["Shopping list"], "add milk to the fridge"),
        (["Shopping list"], "put the kettle on"),
        (["Shopping list"], "add five minutes to the timer"),
    ],
)
async def test_what_is_put_somewhere_else(names: list[str], said: str) -> None:
    ha = lists(*names)
    talk = await Talk(ha).looked()
    assert await talk.say(said) is None
    assert not any(one.items for one in ha.lists.values())


async def test_two_lists_for_shopping() -> None:
    ha = lists("Groceries", "Corner shop")
    talk = await Talk(ha).looked()
    await talk.hold(
        ("add milk to the shopping list", "Which list: corner shop or groceries?"),
        ("Groceries", "Added milk to the groceries list."),
        # From then on it is that one, until another is named.
        ("and eggs", "Added eggs to the groceries list."),
        ("what's on the shopping list", "The shopping list has 2 things: milk and eggs."),
        ("add bread to the corner shop list", "Added bread to the corner shop list."),
        ("what's on the shopping list", "The shopping list has 1 thing: bread."),
    )


async def test_the_administrator_says_which() -> None:
    ha = lists("Groceries", "Corner shop", "Sunday")
    talk = await Talk(ha, shopping_list="todo.list_0", to_do_list="todo.list_2").looked()
    await talk.hold(
        ("add milk to the shopping list", "Added milk to the shopping list."),
        ("add wash the car to the to-do list", "Added wash the car to the to-do list."),
    )
    assert (ha.on("todo.list_0"), ha.on("todo.list_2")) == (["Milk"], ["Wash the car"])
    choices = await talk.skill.setting_choices("shopping_list")
    assert [(c.value, c.name) for c in choices] == [
        ("todo.list_1", "Corner shop"),
        ("todo.list_0", "Groceries"),
        ("todo.list_2", "Sunday"),
    ]
    assert await talk.skill.setting_choices("read_at_once") == []


async def test_lists_that_would_be_called_the_same_go_by_their_names() -> None:
    """A new Home Assistant has a "Shopping list" of its own, whichever the home uses."""
    ha = lists("Mealie Weekly shop", "Shopping list", "To-do")
    talk = await Talk(ha, shopping_list="todo.list_0").looked()
    names = "Mealie Weekly shop, shopping list and to-do"
    await talk.hold(
        ("add milk to the shopping list", "Added milk to the shopping list."),
        ("which lists do we have", f"I know of 3 lists: {names}."),
        ("add a tent to the packing list", f"There's no packing list. I know these: {names}."),
    )
    assert (ha.on("todo.list_0"), ha.on("todo.list_1")) == (["Milk"], [])


async def test_a_list_that_there_is_not() -> None:
    talk = await Talk(home()).looked()
    await talk.hold(
        (
            "add nails to the hardware list",
            "There's no hardware list. I know these: packing, Sam's jobs, shopping and to-do.",
        ),
        ("make a hardware list", "I can't make a new list. You can make one in Home Assistant."),
        ("which lists are there", "I know of 4 lists: packing, Sam's jobs, shopping and to-do."),
        # It has been made since.
    )
    talk.ha.list("todo.hardware", "Hardware")
    await talk.hold(("add nails to the hardware list", "Added nails to the hardware list."))


async def test_a_home_without_lists() -> None:
    talk = await Talk(ListsHa()).looked()
    for said in ("add milk to the shopping list", "what's on the shopping list", "we need milk"):
        assert await talk.say(said) is None
    assert talk.skill.health() == Health.ok()


async def test_what_the_administrator_denies_is_not_there() -> None:
    talk = Talk(home())
    talk.host.denied = {SHOP, SAMS}
    await talk.looked()
    await talk.hold(("which lists are there", "I know of 2 lists: packing and to-do."))
    assert await talk.key("what's on Sam's jobs") is None
    assert await talk.key("add milk to the shopping list") == "no_list"


# When one does not answer.


async def test_a_list_that_does_not_answer() -> None:
    ha = home()
    talk = await Talk(ha).looked()
    ha.lists[SHOP].away = True
    ha.fail["todo/item/list"] = HomeAssistantError("home_assistant_error", "no")
    sorry = "Sorry, that list isn't answering."
    await talk.hold(
        ("what's on the shopping list", sorry),
        ("tick off the milk", sorry),
        ("add rice to the shopping list", sorry),
        ("clear the shopping list", sorry),
    )
    ha.fail.clear()
    ha.lists[SHOP].away = False
    assert await talk.key("what's on the shopping list") == "on_it"


async def test_a_list_that_takes_only_some() -> None:
    ha = home()
    ha.lists[SHOP].refuses = {"Rice"}
    talk = await Talk(ha).looked()
    await talk.hold(
        (
            "add butter, rice and jam to the shopping list",
            "Added butter and jam to the shopping list, but not rice.",
        ),
        ("undo that", "Took butter and jam off the shopping list."),
        ("add rice to the shopping list", "Sorry, the shopping list isn't answering."),
    )


@pytest.mark.parametrize(
    ("features", "said"),
    [
        (PLAIN & ~1, "add rice to the shopping list"),
        (PLAIN & ~4, "tick off the milk"),
        (PLAIN & ~4, "tick off everything on the shopping list"),
        (PLAIN & ~2, "take the milk off the shopping list"),
        (PLAIN & ~2, "clear what we've got off the shopping list"),
    ],
)
async def test_a_list_that_cannot_be_changed_so(features: int, said: str) -> None:
    ha = home()
    ha.lists[SHOP].features = features
    before = rows(ha)
    talk = await Talk(ha).looked()
    assert await talk.say(said) == "I can't do that with the shopping list."
    assert rows(ha) == before


async def test_home_assistant_goes_away() -> None:
    ha = home()
    talk = await Talk(ha).looked()
    ha.connected = False
    ha.error = HomeAssistantUnavailable("no")
    for said in ("add rice to the shopping list", "what's on the shopping list"):
        outcome = await talk.outcome(said)
        assert outcome is not None
        assert (outcome.key, outcome.severity) == ("core.ha.unavailable", "error")
    assert talk.skill.health().state == "down"


async def test_a_list_that_is_gone() -> None:
    ha = home()
    talk = await Talk(ha, shopping_list=SHOP).looked()
    assert talk.skill.health() == Health.ok()
    del ha.lists[SHOP]
    assert await talk.key("what's on the shopping list") == "failed"
    # It is looked for again, and then said to be gone.
    assert await talk.key("what's on the shopping list") == "no_list"
    health = talk.skill.health()
    assert (health.state, SHOP in (health.reason or "")) == ("degraded", True)
    # The others can be used.
    assert await talk.key("what's on the packing list") == "on_it"


async def test_what_it_logs_names_nothing_on_a_list(caplog: pytest.LogCaptureFixture) -> None:
    ha = home()
    ha.lists[SHOP].refuses = {"Rice"}
    talk = await Talk(ha).looked()
    with caplog.at_level("DEBUG"):
        await talk.say("add rice to the shopping list")
        ha.fail["todo/item/list"] = HomeAssistantError("home_assistant_error", "no")
        await talk.say("take the free-range eggs off the shopping list")
    assert caplog.records
    assert not any(word in caplog.text.casefold() for word in ("rice", "eggs", "milk"))


# Long ones.


async def test_a_long_list_is_read_in_turns() -> None:
    ha = lists("Shopping list")
    things = [f"Thing {chr(65 + n)}" for n in range(21)]
    ha.list("todo.list_0", "Shopping list", *things)
    talk = await Talk(ha, read_at_once=8).looked()

    async def heard(text: str) -> tuple[str, list[str]]:
        outcome = await talk.outcome(text)
        assert outcome is not None
        agenda = outcome.facts["things"]
        assert agenda.type == "agenda"
        return outcome.key, [item.name.casefold() for item in agenda.items]

    said = [thing.casefold() for thing in things]
    assert await heard("what's on the shopping list") == ("core.lists.on_it.more", said[:8])
    assert await heard("yes") == ("core.lists.on_it.rest", said[8:16])
    assert await heard("go on") == ("core.lists.on_it.rest", said[16:])
    # A question for the last two would take as long as they do.
    ha.list("todo.list_0", "Shopping list", *things[:10])
    assert await heard("what's on the shopping list") == ("core.lists.on_it", said[:10])


# What somebody else does to it meanwhile.


async def test_what_was_added_since_is_not_cleared() -> None:
    ha = home()
    talk = await Talk(ha).looked()
    assert await talk.key("clear the shopping list") == "clear_all"
    ha.lists[SHOP].items.append({**ha.lists[SHOP].items[0], "uid": "new", "summary": "Candles"})
    assert await talk.key("yes") == "cleared"
    assert ha.on() == ["Candles"]


async def test_what_somebody_did_since_is_not_taken_back() -> None:
    ha = home()
    talk = await Talk(ha).looked()
    await talk.hold(
        ("add rice and jam to the shopping list", "Added rice and jam to the shopping list."),
    )
    ha.lists[SHOP].items = [i for i in ha.lists[SHOP].items if i["summary"] != "Rice"]
    assert await talk.key("undo that") == "removed"
    assert ha.on() == ["Milk", "Free-range eggs", "2 pints of cream"]

    await talk.key("tick off the milk")
    for item in ha.lists[SHOP].items:
        if item["summary"] == "Milk":
            item["summary"] = "Milk for the cat"
    assert await talk.key("undo that") == "back"
    assert ha.off() == ["Milk for the cat", "Bread"]


async def test_mealie_adds_up_what_is_there() -> None:
    """It says that it took something, but nothing is new on the list."""
    ha = home()
    ha.lists[SHOP].adds_up = True
    talk = await Talk(ha).looked()
    before = rows(ha)
    assert await talk.key("add two pints of milk to the shopping list") == "added"
    assert await talk.key("undo that") == "removed"
    assert rows(ha) == before


# Lists made up at random.

THINGS = (
    "milk",
    "oat milk",
    "eggs",
    "free-range eggs",
    "bread",
    "butter",
    "peanut butter",
    "red onions",
    "onions",
    "spring onions",
    "apples",
    "apple juice",
    "cat food",
    "tomatoes",
    "tomato soup",
    "salt and pepper",
    "washing up liquid",
    "rice",
    "rice pudding",
    "tea",
    "tea towels",
    "candles for the cake",
)
AMOUNTS = ("", "", "", "two ", "6 ", "a bag of ", "two tins of ", "some ")
CALLED = {"shopping list": SHOP, "to-do list": JOBS, "packing list": PACKING}


def rows(ha: ListsHa) -> Counter[Row]:
    """All that is on the lists, in any order."""
    return Counter(
        (entity, i["summary"], i["status"], i["due"])
        for entity, one in ha.lists.items()
        for i in one.items
    )


def kind(text: str) -> str:
    """What something is, without its amount and what it is for: "onion" for "two red onions"."""
    return text.casefold().split(" for ")[0].split()[-1].removesuffix("s").removesuffix("e")


def kinds(some: Iterable[Row], *, on: str | None = None) -> set[str]:
    return {kind(text) for entity, text, _, _ in some if on in {None, entity}}


def where(some: Iterable[Row]) -> set[str]:
    return {entity for entity, *_ in some}


def together(things: list[str]) -> str:
    *some, last = things
    return f"{', '.join(some)} and {last}" if some else last


class Shopping:
    """Somebody who does something to the shopping list, and looks what became of all lists."""

    def __init__(self, talk: Talk, dice: random.Random) -> None:
        self.talk, self.dice, self.ha = talk, dice, talk.ha
        self.said: list[str] = []
        self.before = self.after = rows(talk.ha)
        #: Whether what was added was put on another list since, and the one last spoken of.
        self.moved, self.last = False, SHOP

    async def say(self, text: str) -> Outcome:
        self.said.append(text)
        self.before = rows(self.ha)
        outcome = await self.talk.outcome(text)
        self.after = rows(self.ha)
        assert outcome is not None, self.said
        named = outcome.facts.get("list")
        if isinstance(named, ListFact):
            [name] = named.items
            self.last = CALLED[name]
        elif isinstance(named, TextFact):
            self.last = CALLED[named.value]
        return outcome

    def some(self) -> str:
        """Something that is on the list, or may be."""
        on = [str(item["summary"]) for item in self.ha.lists[SHOP].items]
        return self.dice.choice([*THINGS, *on, *on])

    async def add(self) -> None:
        things = self.dice.sample(THINGS, self.dice.randint(1, 3))
        things = [f"{self.dice.choice(AMOUNTS)}{thing}" for thing in things]
        await self.say(f"add {together(things)} to the shopping list")
        gone, new = self.before - self.after, self.after - self.before
        wanted = {thing.casefold().removeprefix("some ") for thing in things}
        assert where((*gone, *new)) <= {SHOP}, self.said
        for entity, text, status, day in gone:  # only as what is wanted again
            again = new[entity, text, "needs_action", day]
            assert (status, again) == ("completed", 1), self.said
        for _, text, status, _ in new:
            assert status == "needs_action", self.said
            assert text.casefold() in wanted or kind(text) in map(kind, wanted), self.said
        there = kinds((row for row in self.after if row[2] == "needs_action"), on=SHOP)
        assert {kind(thing) for thing in wanted} <= there, self.said
        assert max(self.after.values()) == 1, self.said
        if self.dice.random() < 0.3:
            await self.put_right({kind(thing) for thing in wanted})

    async def put_right(self, wanted: set[str]) -> None:
        """Say that it was the wrong list, and perhaps that it was not."""
        was, added = self.before, self.after
        right, name = self.dice.choice([(PACKING, "packing"), (JOBS, "to-do")])
        self.moved = True
        no = self.dice.choice(["no, on the {} list", "I meant the {} list", "no, the {} list"])
        await self.say(no.format(name))
        assert {row for row in self.after if row[0] == SHOP} == {
            row for row in was if row[0] == SHOP
        }, self.said
        assert wanted <= kinds(self.after, on=right), self.said
        gone, new = was - self.after, self.after - was
        assert all(new[(*row[:2], "needs_action", row[3])] for row in gone), self.said
        assert where((*gone, *new)) <= {right}, self.said
        if self.dice.random() < 0.5:
            await self.say("undo that")
            assert self.after == added, self.said

    async def change(self) -> None:
        """Tick something off, or take it off the shopping list; and say which, where that is
        asked."""
        off, thing = self.dice.random() < 0.5, self.some()
        first = SHOP if off else self.last
        words = "take the {} off the shopping list" if off else "tick off the {}"
        outcome = await self.say(words.format(thing.removeprefix("a ")))
        meant = {kind(thing)}
        if outcome.ask is not None:
            assert self.before == self.after, self.said
            things = outcome.facts["things"]
            assert things.type == "list"
            one = self.dice.choice(things.items)
            meant = {kind(one)}
            await self.say("yes" if outcome.ask.yes else one)
        gone, new = self.before - self.after, self.after - self.before
        assert kinds(gone) <= meant, self.said
        if where(gone) - {first}:  # it may be on another list, where nobody said on which
            assert not off, self.said
            still = kinds((row for row in self.before if row[2] == "needs_action"), on=first)
            is_just_that = any(text.casefold().endswith(thing.casefold()) for _, text, *_ in gone)
            assert is_just_that or still.isdisjoint(meant), self.said
        for entity, text, status, day in new:
            assert not off, self.said
            assert (status, gone[entity, text, "needs_action", day]) == ("completed", 1), self.said
        assert off or gone.total() == new.total(), self.said
        if gone and outcome.ask is None and self.dice.random() < 0.3:
            await self.say(self.said[-1])  # somebody did not hear that it was done
            assert self.before == self.after, self.said

    async def clear(self) -> None:
        outcome = await self.say("clear the shopping list")
        if outcome.ask is not None:
            assert self.before == self.after, self.said
            await self.say(self.dice.choice(["yes", "yes", "no"]))
        assert where(self.before - self.after) <= {SHOP}, self.said
        assert not self.after - self.before, self.said


@pytest.mark.parametrize("seed", range(40))
async def test_nothing_happens_to_a_list_that_nobody_meant(seed: int) -> None:
    dice, ha = random.Random(seed), ListsHa()
    on = [t if dice.random() < 0.7 else done(t) for t in dice.sample(THINGS, dice.randint(0, 9))]
    ha.list(SHOP, "Shopping list", *on, features=PLAIN)
    ha.list(JOBS, "To-do", "Buy milk for the neighbours", due("Eat the rice", "2027-01-05"))
    ha.list(PACKING, "Packing", "Tea", "Towels")
    one = Shopping(await Talk(ha).looked(), dice)
    does: list[Callable[[], Awaitable[None]]] = [*[one.add] * 4, *[one.change] * 6, one.clear]
    for _ in range(12):
        was, one.moved = rows(ha), False
        await dice.choice(does)()
        if rows(ha) != was and not one.moved and dice.random() < 0.4:
            await one.say("undo that")
            assert rows(ha) == was, one.said
        if dice.random() < 0.2:
            await one.say("what's on the shopping list")
            assert one.before == one.after, one.said
