"""What `core.skill.lists` declares: its tools and what comes of them."""

from __future__ import annotations

from typing import Final

from seneschal.api import (
    MODULE_API_VERSION,
    AgendaFact,
    AgendaItem,
    CountFact,
    DateFact,
    FactSpec,
    HaAccess,
    ListFact,
    Manifest,
    OutcomeSpec,
    TextFact,
    ToolSpec,
)

#: Which list, as the sentences say it.
_WHICH: Final = {
    "list": "string?",
    "name": "string?",
    "known": "string?",
    "list_id": "string?",
}
#: On which day, and in which part of it.
_WHEN: Final = {"day": "string?", "date": "integer?", "month": "integer?", "part": "string?"}
#: How it goes on from the last request, or puts that right, and what that took it for.
_AFTER: Final = {"again": "string?", "instead": "string?", "wrong": "string?"}

_LIST = FactSpec(
    type="text",
    description="What the list is called, such as shopping list",
    example=TextFact(value="shopping list"),
)
_FROM = FactSpec(
    type="list",
    description="What the list is called, or the lists where it is about several",
    example=ListFact(items=("shopping list",)),
)
_COUNT = FactSpec(
    type="count",
    description="How many things that is",
    example=CountFact(value=12, unit="thing"),
)
_LEFT = FactSpec(
    type="count",
    optional=True,
    description="How many things are still to be done on that list",
    example=CountFact(value=4),
)
_DAY = FactSpec(type="date", description="For which day", example=DateFact(iso="2027-01-08"))
_DAYS = FactSpec(
    type="text",
    description="Which days were asked about: this week, next week or the weekend",
    example=TextFact(value="this week"),
)
_TASK = AgendaItem(iso="2027-01-08", name="wash the car")
_LATE = AgendaItem(iso="2027-01-04", name="return the books", late=True)


def _things(description: str, *names: str, optional: bool = False) -> FactSpec:
    example = ListFact(items=names or ("milk", "eggs", "bread"))
    return FactSpec(type="list", description=description, example=example, optional=optional)


def _agenda(*items: AgendaItem) -> FactSpec:
    return FactSpec(
        type="agenda",
        description="What there is, with its day where it has one, in that order; what should have "
        "been done by now comes first",
        example=AgendaFact(items=items or tuple(AgendaItem(name=n) for n in ("milk", "eggs"))),
    )


def _text(description: str, example: str, *, optional: bool = False) -> FactSpec:
    fact = TextFact(value=example)
    return FactSpec(type="text", description=description, example=fact, optional=optional)


_MORE = FactSpec(
    type="count",
    description="How many more there are than were read out",
    example=CountFact(value=4),
)
_LISTS = _things("The lists that there are", "shopping", "to-do", "packing")

OUTCOMES: Final = (
    OutcomeSpec(
        key="core.lists.added",
        description="Things are on the list now",
        facts={"things": _things("What was added"), "list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.added.day",
        description="Things are on the list now, for a day",
        facts={"things": _things("What was added", "ring the plumber"), "list": _LIST, "day": _DAY},
    ),
    OutcomeSpec(
        key="core.lists.added.some",
        description="Some things are on the list now, and others were there already",
        facts={
            "things": _things("What was added", "eggs"),
            "already": _things("What was there already", "milk"),
            "list": _LIST,
        },
    ),
    OutcomeSpec(
        key="core.lists.added.partly",
        description="Some things are on the list now, but not all could be added",
        facts={
            "things": _things("What was added", "milk", "eggs"),
            "failed": _things("What could not be added", "bread"),
            "list": _LIST,
        },
    ),
    OutcomeSpec(
        key="core.lists.added.instead",
        description="What was misheard is off the list again, and what was meant is on it",
        facts={
            "things": _things("What is on it now", "oat milk"),
            "instead": _things("What is off it again", "goat milk"),
            "list": _LIST,
        },
    ),
    OutcomeSpec(
        key="core.lists.added.moved",
        description="What was put on the wrong list is on the right one now, and off the other",
        facts={"things": _things("What was moved", "candles"), "list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.no_dates",
        description="Things are on the list now, but it has no days, so not for the day asked for",
        facts={"things": _things("What was added", "candles"), "list": _LIST, "day": _DAY},
    ),
    OutcomeSpec(
        key="core.lists.already",
        description="All of it was on the list already",
        facts={"things": _things("What was there already", "milk"), "list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.on_it",
        description="What is on the list",
        facts={"things": _agenda(), "count": _COUNT, "list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.on_it.more",
        description="The first things on the list, with the question whether to go on",
        facts={"things": _agenda(), "count": _COUNT, "more": _MORE, "list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.on_it.rest",
        description="The next things on the list; with more after them, the question whether to go "
        "on",
        facts={
            "things": _agenda(),
            "more": _MORE.model_copy(update={"optional": True}),
            "list": _LIST,
        },
    ),
    OutcomeSpec(
        key="core.lists.on_it.day",
        description="What is on the list for a day, with what is late when that is today",
        facts={"things": _agenda(_LATE, _TASK), "count": _COUNT, "list": _LIST, "day": _DAY},
    ),
    OutcomeSpec(
        key="core.lists.on_it.late",
        description="What on the list should have been done by now",
        facts={
            "things": _agenda(AgendaItem(name="return the books")),
            "count": _COUNT,
            "list": _LIST,
        },
    ),
    OutcomeSpec(
        key="core.lists.empty",
        description="Nothing is on the list",
        facts={"list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.empty.day",
        description="Nothing on the list is for a day, though there may be things without one",
        facts={"list": _LIST, "day": _DAY, "others": _LEFT},
    ),
    OutcomeSpec(
        key="core.lists.empty.days",
        description="Nothing on the list is for some days, though there may be things without one",
        facts={"list": _LIST, "days": _DAYS, "others": _LEFT},
    ),
    OutcomeSpec(
        key="core.lists.empty.late",
        description="Nothing on the list should have been done by now",
        facts={"list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.empty.done",
        description="Nothing on the list is ticked off, so there is nothing to clear",
        facts={"list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.count",
        description="How many things are on the list",
        facts={"count": _COUNT, "list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.count.day",
        description="How many things on the list are for a day",
        facts={"count": _COUNT, "list": _LIST, "day": _DAY},
    ),
    OutcomeSpec(
        key="core.lists.count.days",
        description="How many things on the list are for some days",
        facts={"count": _COUNT, "list": _LIST, "days": _DAYS},
    ),
    OutcomeSpec(
        key="core.lists.amount",
        description="How much of something is on the list, as far as that says it",
        facts={"things": _things("What there is of it", "3 lemons"), "list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.yes",
        description="It is on the list",
        facts={"things": _things("What there is of it", "free-range eggs"), "list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.yes.amount",
        description="It is on the list, with how much of it",
        facts={
            "thing": _text("What it is", "milk"),
            "amount": _text("How much of it", "two pints"),
            "list": _LIST,
        },
    ),
    OutcomeSpec(
        key="core.lists.yes.some",
        description="Some of what was asked about is on the list",
        facts={
            "things": _things("What is there", "milk"),
            "missing": _things("What is not", "bananas"),
            "list": _LIST,
        },
    ),
    OutcomeSpec(
        key="core.lists.no",
        description="It is not on the list",
        facts={"missing": _things("What was asked about", "bananas"), "list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.no.done",
        description="It is ticked off already",
        facts={"things": _things("What was asked about", "milk"), "list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.no.near",
        description="It is not on the list, but something like it is",
        facts={
            "missing": _things("What was asked about", "milk"),
            "things": _things("What there is like it", "milk chocolate"),
            "list": _LIST,
        },
    ),
    OutcomeSpec(
        key="core.lists.done",
        description="Things are ticked off",
        facts={"things": _things("Which", "milk", "eggs"), "list": _LIST, "left": _LEFT},
    ),
    OutcomeSpec(
        key="core.lists.done.some",
        description="Some things are ticked off, and others are not on the list",
        facts={
            "things": _things("Which", "milk"),
            "missing": _things("What is not on the list", "eggs"),
            "list": _LIST,
            "left": _LEFT,
        },
    ),
    OutcomeSpec(
        key="core.lists.done.instead",
        description="What was misheard is not ticked off any more, and what was meant is",
        facts={
            "things": _things("What is ticked off now", "oat milk"),
            "instead": _things("What is not ticked off any more", "goat milk"),
            "list": _LIST,
            "left": _LEFT,
        },
    ),
    OutcomeSpec(
        key="core.lists.done.all",
        description="Everything on the list is ticked off",
        facts={"count": _COUNT, "list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.done.already",
        description="It was ticked off already",
        facts={"things": _things("Which", "milk"), "list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.removed",
        description="Things are off the list, also when they were put on it just before",
        facts={"things": _things("Which", "milk"), "list": _FROM, "left": _LEFT},
    ),
    OutcomeSpec(
        key="core.lists.removed.some",
        description="Some things are off the list, and others were not on it",
        facts={
            "things": _things("Which", "milk"),
            "missing": _things("What was not on the list", "eggs"),
            "list": _FROM,
            "left": _LEFT,
        },
    ),
    OutcomeSpec(
        key="core.lists.removed.instead",
        description="What was misheard is back on the list, and what was meant is off it",
        facts={
            "things": _things("What is off the list now", "oat milk"),
            "instead": _things("What is back on it", "goat milk"),
            "list": _FROM,
            "left": _LEFT,
        },
    ),
    OutcomeSpec(
        key="core.lists.cleared",
        description="Nothing is on the list any more",
        facts={"count": _COUNT, "list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.cleared.done",
        description="What was ticked off is off the list",
        facts={"count": _COUNT, "list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.clear_all",
        description="The question whether to take everything off the list",
        facts={"count": _COUNT, "list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.back",
        description="What was just ticked off, removed or cleared is on the list again",
        facts={
            "things": _things("Which, unless they are many", "milk", "eggs", optional=True),
            "count": _COUNT,
            "list": _FROM,
        },
    ),
    OutcomeSpec(
        key="core.lists.nothing_back",
        description="Nothing was done to a list lately that could be taken back",
    ),
    OutcomeSpec(
        key="core.lists.which_thing",
        description="Several things may be meant: which one?",
        facts={
            "thing": _text("What was said", "milk"),
            "things": _things("What there is", "oat milk", "whole milk"),
            "list": _LIST,
        },
    ),
    OutcomeSpec(
        key="core.lists.which_thing.one",
        description="One thing may be meant: is it?",
        facts={
            "thing": _text("What was said", "milk"),
            "things": _things("What there is", "milk chocolate"),
            "list": _LIST,
        },
    ),
    OutcomeSpec(
        key="core.lists.which_list",
        description="Several lists may be meant: which one?",
        facts={"lists": _things("The lists", "groceries", "corner shop")},
    ),
    OutcomeSpec(
        key="core.lists.what",
        description="The question what to put on the list",
        facts={"list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.add_it",
        description="The question whether something that somebody needs is for the list",
        facts={"things": _things("What was said", "a plumber"), "list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.not_on_it",
        description="It is not on the list",
        facts={"things": _things("What was said", "milk"), "list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.no_list",
        description="There is no such list",
        facts={
            "list": _text("The list that was asked for", "packing list"),
            "lists": _LISTS.model_copy(update={"optional": True}),
        },
    ),
    OutcomeSpec(
        key="core.lists.no_list.new",
        description="A new list was asked for, which is made in Home Assistant",
        facts={"list": _text("The list that was asked for", "packing list", optional=True)},
    ),
    OutcomeSpec(
        key="core.lists.lists",
        description="Which lists there are",
        facts={
            "lists": _LISTS,
            "count": _COUNT.model_copy(
                update={"description": "How many", "example": CountFact(value=3, unit="list")}
            ),
        },
    ),
    OutcomeSpec(
        key="core.lists.private",
        description="The list is somebody's own, and nobody else's to hear or to change",
        facts={"list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.fixed",
        description="The list cannot be changed in that way, whoever asks",
        facts={"list": _LIST},
    ),
    OutcomeSpec(
        key="core.lists.failed",
        description="The list does not answer, or did not take a change",
        facts={
            "list": _LIST.model_copy(update={"optional": True}),
            "things": _things("What could not be added", "milk", optional=True),
        },
    ),
)

_GONE = (
    "core.lists.no_list",
    "core.lists.which_list",
    "core.lists.private",
    "core.lists.fixed",
    "core.lists.failed",
    "core.ha.unavailable",
)
_READ = (
    "core.lists.on_it",
    "core.lists.on_it.more",
    "core.lists.on_it.rest",
    "core.lists.on_it.day",
    "core.lists.on_it.late",
    "core.lists.empty",
    "core.lists.empty.day",
    "core.lists.empty.days",
    "core.lists.empty.late",
    "core.lists.count",
    "core.lists.count.day",
    "core.lists.count.days",
    *_GONE,
)
_IS_THERE = (
    "core.lists.amount",
    "core.lists.yes",
    "core.lists.yes.amount",
    "core.lists.yes.some",
    "core.lists.no",
    "core.lists.no.done",
    "core.lists.no.near",
)
_EMPTIED = ("core.lists.clear_all", "core.lists.cleared", "core.lists.empty")
_FOUND = (
    "core.lists.which_thing",
    "core.lists.which_thing.one",
    "core.lists.not_on_it",
    "core.ask.person",
)

_TOOLS: Final = (
    ToolSpec(
        id="core.lists.add",
        description="Put things on a list",
        arguments={
            "things": "string?",
            **_WHICH,
            **_WHEN,
            "at": "string?",
            "purpose": "string?",
            "also": "string?",
            "either": "string?",
            "answer": "string?",
            **_AFTER,
            "it": "string?",
            "maybe": "string?",
            "sure": "string?",
            "new": "string?",
        },
        outcomes=(
            "core.lists.added",
            "core.lists.added.day",
            "core.lists.added.some",
            "core.lists.added.partly",
            "core.lists.added.instead",
            "core.lists.no_dates",
            "core.lists.already",
            "core.lists.what",
            "core.lists.add_it",
            "core.lists.no_list.new",
            "core.ask.person",
            *_GONE,
        ),
    ),
    ToolSpec(
        id="core.lists.read",
        description="Say what is on a list",
        arguments={**_WHICH, **_WHEN, "after": "string?", "count": "string?"},
        outcomes=_READ,
        read_only=True,
    ),
    ToolSpec(
        id="core.lists.mine",
        description="Say what is on somebody's own to-do list, or whether something is",
        arguments={
            **_WHICH,
            **_WHEN,
            "after": "string?",
            "count": "string?",
            "thing": "string?",
            "how": "string?",
        },
        outcomes=(*_READ, *_IS_THERE, "core.ask.person"),
        read_only=True,
    ),
    ToolSpec(
        id="core.lists.has",
        description="Say whether something is on a list",
        arguments={
            "thing": "string",
            **_WHICH,
            "again": "string?",
            "how": "string?",
            "maybe": "string?",
        },
        outcomes=(*_IS_THERE, *_GONE),
        read_only=True,
    ),
    ToolSpec(
        id="core.lists.done",
        description="Tick things off a list",
        arguments={
            "things": "string?",
            "did": "string?",
            **_WHICH,
            **_AFTER,
            "it": "string?",
            "chosen": "string?",
            "maybe": "string?",
        },
        outcomes=(
            "core.lists.done",
            "core.lists.done.some",
            "core.lists.done.instead",
            "core.lists.done.all",
            "core.lists.done.already",
            "core.lists.back",
            "core.lists.empty",
            *_FOUND,
            *_GONE,
        ),
    ),
    ToolSpec(
        id="core.lists.remove",
        description="Take things off a list",
        arguments={
            "things": "string?",
            "did": "string?",
            **_WHICH,
            **_AFTER,
            "it": "string?",
            "chosen": "string?",
            "maybe": "string?",
            "sure": "string?",
        },
        outcomes=(
            "core.lists.removed",
            "core.lists.removed.some",
            "core.lists.removed.instead",
            "core.lists.back",
            *_EMPTIED,
            *_FOUND,
            *_GONE,
        ),
    ),
    ToolSpec(
        id="core.lists.clear",
        description="Clear a list, or only what is ticked off on it",
        arguments={**_WHICH, "what": "string", "sure": "string?"},
        outcomes=(
            *_EMPTIED,
            "core.lists.cleared.done",
            "core.lists.empty.done",
            "core.ask.person",
            *_GONE,
        ),
    ),
    ToolSpec(
        id="core.lists.which",
        description="Say which lists there are",
        outcomes=("core.lists.lists", "core.lists.no_list", "core.ha.unavailable"),
        read_only=True,
    ),
    ToolSpec(
        id="core.lists.undo",
        description="Take back what was just done to a list",
        arguments={"it": "string?", "put": "string?"},
        outcomes=(
            "core.lists.removed",
            "core.lists.back",
            "core.lists.nothing_back",
            "core.lists.fixed",
            "core.lists.failed",
            "core.ha.unavailable",
        ),
    ),
)

TOOLS: Final = (
    *_TOOLS,
    ToolSpec(
        id="core.lists.other",
        description="Do what was last asked for with another list instead",
        arguments={
            **_WHICH,
            "again": "string?",
            "wrong": "string?",
            "it": "string?",
            "answer": "string?",
            "sure": "string?",
            "chosen": "string?",
            "after": "string?",
        },
        outcomes=(
            "core.lists.added.moved",
            *dict.fromkeys(key for tool in _TOOLS for key in tool.outcomes),
        ),
    ),
)

MANIFEST: Final = Manifest(
    id="core.skill.lists",
    version="0.1.0",
    api=MODULE_API_VERSION,
    kinds=("skill",),
    tools=TOOLS,
    outcomes=OUTCOMES,
    ha=HaAccess(
        domains=("todo",),
        actions=(
            "todo.add_item",
            "todo.update_item",
            "todo.remove_item",
            "todo.remove_completed_items",
        ),
        commands=("get_states", "config/entity_registry/get_entries", "todo/item/list"),
    ),
)
