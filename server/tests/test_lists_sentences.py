"""What people may say for `core.skill.lists`: the sentences that it knows, those that it only
takes when nothing else understands them, and those that are for others."""

from __future__ import annotations

import json
from importlib import resources
from typing import Any

import pytest

from seneschal.api import ArgumentValue
from seneschal.modules.skill_lists import ListsSkill
from tests.fakes.house import HALL
from tests.fakes.lists import sentences

type Arguments = dict[str, ArgumentValue]

#: What is about a list by its words.
AT_ONCE: list[tuple[str, Arguments, tuple[str, ...]]] = [
    # add
    (
        "add",
        {"things": "milk", "list": "shopping"},
        (
            "add milk to the shopping list",
            "add milk to our shopping list please",
            "could you put milk on my shopping list",
            "put milk on the shopping list",
            "get milk on the shopping list",
            "add milk to the shopping",
        ),
    ),
    (
        "add",
        {"things": "bread", "list": "the"},
        (
            "stick bread on the list",
            "pop bread on the list",
            "write down bread on the list",
        ),
    ),
    (
        "add",
        {"things": "milk, eggs and bread", "list": "shopping"},
        ("add milk, eggs and bread to the shopping list",),
    ),
    (
        "add",
        {"things": "milk, eggs, and bread", "list": "shopping"},
        ("Add milk, eggs, and bread to the shopping list.",),
    ),
    (
        "add",
        {"things": "milk and eggs", "list": "shopping"},
        (
            "add to the shopping list milk and eggs",
            "we need milk and eggs, could you add them to the shopping list",
        ),
    ),
    (
        "add",
        {"things": "milk", "list": "shopping", "also": "eggs"},
        ("add milk to the shopping list and eggs",),
    ),
    (
        "add",
        {"things": "tent pegs", "name": "packing"},
        (
            "add tent pegs to the packing list",
            "put tent pegs on our packing list",
        ),
    ),
    ("add", {"things": "a torch", "known": "packing"}, ("add a torch to packing",)),
    (
        "add",
        {"things": "glue", "name": "arts and crafts"},
        ("add glue to the arts and crafts list",),
    ),
    (
        "add",
        {"things": "milk", "list": "shopping", "day": "friday"},
        (
            "add milk to the shopping list for friday",
            "add milk for friday to the shopping list",
        ),
    ),
    (
        "add",
        {"things": "ring the plumber", "list": "mine", "day": "monday"},
        (
            "add ring the plumber to my to-do list for monday",
            "put ring the plumber on my tasks for monday",
        ),
    ),
    (
        "add",
        {"things": "ring the plumber", "list": "to_do", "date": 5},
        ("add ring the plumber to the to do list on the 5th",),
    ),
    (
        "add",
        {"things": "ring the plumber", "list": "to_do", "date": 5, "month": 3},
        (
            "add ring the plumber to the to-do list by the 5th of march",
            "add ring the plumber to the to-do list for march 5th",
            "add ring the plumber to the to-do list for the 5th march",
        ),
    ),
    (
        "add",
        {"things": "a present for alex", "name": "christmas"},
        ("put a present for alex on the christmas list",),
    ),
    ("add", {"things": "milk and eggs", "list": "the"}, ("put on the list milk and eggs",)),
    (
        "add",
        {
            "things": "ring the plumber",
            "list": "to_do",
            "day": "tomorrow",
            "part": "in the morning",
        },
        ("add ring the plumber to the to-do list tomorrow morning",),
    ),
    (
        "add",
        {"things": "ring the plumber", "list": "to_do", "part": "this evening"},
        ("add ring the plumber to the to-do list this evening",),
    ),
    (
        "add",
        {"things": "ring the plumber", "list": "to_do", "day": "tomorrow", "at": "3"},
        ("add ring the plumber to the to-do list for tomorrow at 3",),
    ),
    (
        "add",
        {"things": "ring the plumber", "list": "my", "day": "week"},
        ("add ring the plumber to my list by the end of the week",),
    ),
    (
        "add",
        {"things": "wash the car", "list": "to_do", "day": "weekend"},
        ("add wash the car to the jobs for the weekend",),
    ),
    (
        "add",
        {"things": "ring the plumber", "list": "me", "day": "tomorrow"},
        (
            "add a task to ring the plumber tomorrow",
            "add a new task ring the plumber for tomorrow",
        ),
    ),
    (
        "add",
        {"things": "ring the plumber", "list": "me"},
        (
            "create a to-do called ring the plumber",
            "new task ring the plumber",
        ),
    ),
    (
        "add",
        {"things": "candles", "list": "shopping", "purpose": "the party"},
        ("add candles to the shopping list for the party",),
    ),
    (
        "add",
        {"list": "shopping", "it": "it"},
        (
            "add it to the shopping list",
            "put that on the shopping list",
        ),
    ),
    ("add", {"list": "the", "it": "them"}, ("put them on the list",)),
    ("add", {"things": "milk", "list": "it"}, ("put milk on it",)),
    (
        "add",
        {"list": "shopping"},
        (
            "add something to the shopping list",
            "put an item on the shopping list",
            "i want to add something to the shopping list",
        ),
    ),
    ("add", {"list": "shopping", "new": "yes"}, ("create a shopping list",)),
    (
        "add",
        {"list": "me"},
        (
            "add a task",
            "add a new to-do",
        ),
    ),
    (
        "add",
        {"name": "christmas", "new": "yes"},
        (
            "make a christmas list",
            "add a christmas list",
            "create a new list called christmas",
        ),
    ),
    (
        "add",
        {"new": "yes"},
        (
            "add a new list",
            "make me another to-do list",
        ),
    ),
    (
        "add",
        {"it": "it"},
        (
            "add it",
            "put that on",
        ),
    ),
    # read
    (
        "read",
        {"list": "shopping"},
        (
            "what's on the shopping list",
            "what is on my shopping list",
            "what else is on the shopping list",
            "what's still on the shopping list",
            "tell me what's on the shopping list",
            "read me the shopping list",
            "read out the shopping list please",
            "is there anything on the shopping list",
            "is the shopping list empty",
            "shopping list",
            "what do we need",
            "what do we need from the shop",
            "what do i need to buy",
            "what else do we need",
            "what have we got to get",
            "do we need anything from the shop",
        ),
    ),
    (
        "read",
        {"list": "the"},
        (
            "what's on the list",
            "read the list",
        ),
    ),
    (
        "read",
        {"list": "it"},
        (
            "what's on it",
            "what's on there",
            "is there anything else on it",
        ),
    ),
    (
        "read",
        {"name": "packing"},
        (
            "what does the packing list say",
            "go through the packing list",
        ),
    ),
    ("read", {"known": "packing"}, ("what's in the packing",)),
    (
        "read",
        {"list": "shopping", "count": "yes"},
        (
            "how many things are on the shopping list",
            "how many items are there on the shopping list",
            "how long is the shopping list",
            "how many things do we need to buy",
        ),
    ),
    (
        "read",
        {"list": "to_do", "day": "today"},
        (
            "what do we have to do today",
            "what jobs are there to do today",
            "what's on the to-do list today",
            "what are the jobs for today",
        ),
    ),
    (
        "read",
        {"list": "to_do", "day": "week"},
        (
            "what's on the to-do list this week",
            "what needs doing this week",
        ),
    ),
    (
        "read",
        {"list": "to_do"},
        (
            "what needs doing",
            "what's left to do",
            "what jobs are there to do",
        ),
    ),
    ("read", {"list": "to_do", "day": "tomorrow"}, ("what are the jobs for tomorrow",)),
    ("read", {"list": "to_do", "date": 5}, ("what's on the to-do list on the 5th",)),
    (
        "read",
        {"list": "to_do", "date": 5, "month": 3},
        ("what's on the to-do list for the 5th of march",),
    ),
    (
        "read",
        {"list": "to_do", "day": "tomorrow", "count": "yes"},
        ("how many jobs are there to do tomorrow",),
    ),
    # mine
    (
        "mine",
        {"list": "mine"},
        (
            "what's on my to-do list",
            "my to-do list",
            "what are my tasks",
        ),
    ),
    ("mine", {"list": "mine", "day": "today"}, ("what are my tasks for today",)),
    (
        "mine",
        {"list": "my"},
        (
            "what's on my list",
            "read my list",
        ),
    ),
    (
        "mine",
        {"list": "me", "day": "today"},
        (
            "what do i have to do today",
            "what do i need to do today",
            "what have i got to do today",
            "do i have anything to do today",
            "is anything due today",
            "what should i do today",
        ),
    ),
    ("mine", {"list": "me", "day": "tomorrow"}, ("what's due tomorrow",)),
    ("mine", {"list": "me", "day": "weekend"}, ("what do i have to do this weekend",)),
    (
        "mine",
        {"list": "me", "day": "late"},
        (
            "what's overdue",
            "is anything overdue",
            "do i have any tasks overdue",
            "what have i forgotten",
        ),
    ),
    ("mine", {"list": "me", "day": "today", "count": "yes"}, ("how many tasks do i have today",)),
    ("mine", {"list": "mine", "count": "yes"}, ("how many things are on my to-do list",)),
    (
        "mine",
        {"list": "mine", "thing": "ring the plumber"},
        ("is ring the plumber on my to-do list",),
    ),
    ("mine", {"list": "my", "thing": "eggs", "how": "yes"}, ("how many eggs are on my list",)),
    # has
    (
        "has",
        {"thing": "milk", "list": "shopping"},
        (
            "is milk on the shopping list",
            "is there any milk on the shopping list",
            "do we have milk on the shopping list",
            "did we put milk on the shopping list",
            "does the shopping list have milk",
        ),
    ),
    (
        "has",
        {"thing": "eggs", "list": "the"},
        (
            "are eggs on the list",
            "have we got eggs on the list",
        ),
    ),
    ("has", {"thing": "milk", "list": "it"}, ("is there milk on there",)),
    ("has", {"thing": "milk", "list": "the", "how": "yes"}, ("how much milk is on the list",)),
    (
        "has",
        {"thing": "eggs", "list": "shopping", "how": "yes"},
        ("how many eggs are there on the shopping list",),
    ),
    ("has", {"thing": "tent", "name": "packing"}, ("is the tent on the packing list",)),
    # done
    (
        "done",
        {"things": "the milk"},
        (
            "tick off the milk",
            "tick the milk off",
            "mark the milk as done",
            "mark the milk as bought",
            "i've bought the milk, tick it off",
        ),
    ),
    ("done", {"things": "the milk", "list": "the"}, ("tick the milk off the list",)),
    ("done", {"things": "milk and eggs"}, ("check off milk and eggs",)),
    (
        "done",
        {"things": "milk", "list": "shopping"},
        (
            "cross milk off the shopping list",
            "mark milk as bought on the shopping list",
        ),
    ),
    (
        "done",
        {"things": "everything", "list": "shopping"},
        ("tick everything off the shopping list",),
    ),
    ("done", {"things": "everything"}, ("tick off everything",)),
    ("done", {"things": "the tent", "name": "packing"}, ("tick off the tent on the packing list",)),
    (
        "done",
        {"it": "it"},
        (
            "that's done",
            "it's done",
            "i've done that",
            "we got that",
            "tick it off",
            "mark it as done",
        ),
    ),
    ("done", {"it": "them"}, ("mark them as done",)),
    # remove
    (
        "remove",
        {"things": "the milk", "list": "the"},
        (
            "take the milk off the list",
            "i've bought the milk, take it off the list",
        ),
    ),
    (
        "remove",
        {"things": "milk", "list": "shopping"},
        (
            "remove milk from the shopping list",
            "delete milk from the shopping list",
        ),
    ),
    (
        "remove",
        {"things": "milk and eggs", "name": "packing"},
        ("take milk and eggs off the packing list",),
    ),
    ("remove", {"things": "milk", "list": "it"}, ("take milk off it",)),
    ("remove", {"list": "the", "it": "it"}, ("take it off the list",)),
    (
        "remove",
        {"it": "it"},
        (
            "take that off",
            "take that off again",
            "remove it",
            "delete that",
        ),
    ),
    # clear
    (
        "clear",
        {"list": "shopping", "what": "all"},
        (
            "clear the shopping list",
            "wipe the shopping list",
            "delete everything on the shopping list",
            "start the shopping list again",
            "start a new shopping list",
        ),
    ),
    (
        "clear",
        {"list": "the", "what": "all"},
        (
            "empty the list",
            "take everything off the list",
        ),
    ),
    ("clear", {"name": "packing", "what": "all"}, ("clear the packing list",)),
    (
        "clear",
        {"what": "done"},
        (
            "clear what we've got",
            "remove the ticked ones",
            "clear out what's done",
            "delete the completed tasks",
        ),
    ),
    (
        "clear",
        {"list": "shopping", "what": "done"},
        (
            "clear the ticked items from the shopping list",
            "tidy up the shopping list",
        ),
    ),
    # which
    (
        "which",
        {},
        (
            "which lists do we have",
            "what lists are there",
            "list my lists",
            "how many lists do we have",
        ),
    ),
    # undo
    (
        "undo",
        {"it": "it"},
        (
            "undo that",
            "take that back",
            "cancel that",
        ),
    ),
    (
        "undo",
        {},
        (
            "undo",
            "undo the last one",
        ),
    ),
    (
        "undo",
        {"it": "it", "put": "yes"},
        (
            "put it back",
            "put that back on the list",
        ),
    ),
    ("undo", {"it": "them", "put": "yes"}, ("put them back",)),
    # add
    (
        "add",
        {"things": "milk", "list": "shopping", "either": "yes"},
        ("we're out of milk, add it to the shopping list",),
    ),
    (
        "add",
        {"things": "milk", "list": "the", "either": "yes"},
        (
            "we've run out of milk so can you put some on the list please",
            "there's no milk left, put it on the list",
        ),
    ),
    (
        "add",
        {"things": "milk", "list": "the", "maybe": "ended"},
        ("the milk is finished, could you put some more on the list",),
    ),
    (
        "add",
        {"things": "biscuit tin", "list": "shopping", "maybe": "ended"},
        ("the biscuit tin is empty, add some to the shopping list",),
    ),
    (
        "add",
        {"things": "milk or eggs", "list": "the", "either": "yes"},
        ("we've got no milk or eggs, add them to the list",),
    ),
    (
        "add",
        {"things": "ring the dentist", "list": "to_do", "maybe": "said"},
        ("i need to ring the dentist, add it to the to-do list",),
    ),
    (
        "add",
        {"things": "ring the dentist", "list": "mine", "day": "monday"},
        ("don't let me forget to ring the dentist, put that on my to-do list for monday",),
    ),
    (
        "add",
        {"things": "ring the dentist", "list": "my", "maybe": "said"},
        ("ring the dentist, put it on my list",),
    ),
    # remove
    (
        "remove",
        {"things": "the milk", "list": "shopping"},
        ("we don't need the milk any more, take it off the shopping list",),
    ),
    (
        "remove",
        {"did": "paid the rent", "list": "to_do"},
        ("i've paid the rent so you can take it off the to-do list",),
    ),
    # done
    (
        "done",
        {"things": "milk", "list": "the"},
        ("the milk is in the trolley, cross it off the list",),
    ),
    ("done", {"did": "rung the plumber"}, ("i've rung the plumber, tick that off",)),
    # read
    ("read", {"list": "it", "count": "yes"}, ("how many are on there",)),
    # clear
    ("clear", {"list": "it", "what": "all"}, ("clear it",)),
]

#: What is about a list only where nothing else understands it; whether it is, the skill tells.
AT_LAST: list[tuple[str, Arguments, tuple[str, ...]]] = [
    # add
    (
        "add",
        {"things": "milk", "maybe": "add"},
        (
            "add milk",
            "write down milk",
            "add milk too",
        ),
    ),
    (
        "add",
        {"things": "ring the plumber", "day": "friday", "maybe": "add"},
        ("add ring the plumber for friday",),
    ),
    (
        "add",
        {"things": "milk", "maybe": "yes"},
        (
            "we need milk",
            "we need to buy milk",
            "we really need milk",
            "we have to get milk from the shop",
            "remember to buy milk",
            "buy milk",
            "we'd better get milk",
        ),
    ),
    (
        "add",
        {"things": "some milk", "maybe": "yes"},
        (
            "i need some milk",
            "we could do with some milk",
        ),
    ),
    ("add", {"things": "the milk", "maybe": "yes"}, ("don't forget the milk",)),
    (
        "add",
        {"things": "milk", "either": "yes", "maybe": "yes"},
        (
            "we're out of milk",
            "we are nearly out of milk",
            "we've run out of milk",
            "we're running low on milk",
            "there's no milk left",
            "there isn't any milk",
            "no more milk left",
            "no milk left",
            "i'm low on milk",
        ),
    ),
    (
        "add",
        {"things": "milk or eggs", "either": "yes", "maybe": "yes"},
        ("we've got no milk or eggs",),
    ),
    ("add", {"things": "milk", "either": "yes", "maybe": "add"}, ("we're out of milk, add some",)),
    (
        "add",
        {"things": "milk", "maybe": "goods"},
        (
            "the milk is finished",
            "the milk has run out",
        ),
    ),
    (
        "add",
        {"things": "eggs", "again": "yes"},
        (
            "and eggs",
            "and also eggs",
            "eggs too",
        ),
    ),
    (
        "add",
        {"things": "ring the plumber", "day": "friday", "again": "yes"},
        ("and ring the plumber on friday",),
    ),
    ("add", {"things": "eggs", "again": "bare"}, ("eggs",)),
    (
        "add",
        {"things": "two pints of milk and some eggs", "again": "bare"},
        ("two pints of milk and some eggs",),
    ),
    (
        "add",
        {"things": "oat milk", "instead": "yes"},
        (
            "no i said oat milk",
            "no, I said oat milk",
            "i meant oat milk",
            "no oat milk",
            "it's oat milk",
            "no, not that, oat milk",
        ),
    ),
    (
        "add",
        {"things": "flowers", "instead": "yes", "wrong": "flour"},
        (
            "i said flowers not flour",
            "no, I said flowers instead of flour",
            "not flour i said flowers",
            "i didn't say flour i said flowers",
        ),
    ),
    ("add", {"things": "not flour flowers", "again": "bare"}, ("not flour flowers",)),
    # has
    (
        "has",
        {"thing": "milk", "maybe": "yes"},
        (
            "do we need milk",
            "do we need any milk",
            "do we need more milk",
            "do we need to buy milk",
        ),
    ),
    ("has", {"thing": "milk", "how": "yes", "maybe": "yes"}, ("how much milk do we need",)),
    (
        "has",
        {"thing": "eggs", "again": "yes"},
        (
            "and eggs",
            "what about eggs",
        ),
    ),
    # done
    (
        "done",
        {"things": "the milk", "maybe": "yes"},
        (
            "we've got the milk",
            "we've got the milk now",
            "i've bought the milk",
            "i got the milk",
            "got the milk",
            "i've picked up the milk",
        ),
    ),
    (
        "done",
        {"things": "milk", "maybe": "yes"},
        (
            "the milk is in the trolley",
            "the milk is done",
            "the milk is in the fridge",
        ),
    ),
    ("done", {"things": "everything", "maybe": "yes"}, ("we've got everything",)),
    ("done", {"did": "rung the plumber", "maybe": "yes"}, ("i've rung the plumber",)),
    ("done", {"things": "laundry", "maybe": "yes"}, ("the laundry is done",)),
    ("done", {"things": "the washing", "maybe": "yes"}, ("i've done the washing",)),
    ("done", {"things": "the ironing", "maybe": "yes"}, ("i've finished the ironing",)),
    (
        "done",
        {"did": "rang the plumber this morning", "maybe": "yes"},
        ("i rang the plumber this morning",),
    ),
    ("done", {"did": "washed the car", "maybe": "yes"}, ("i've already washed the car",)),
    ("done", {"things": "paid the rent", "maybe": "yes"}, ("i have paid the rent",)),
    ("done", {"things": "the eggs", "again": "yes"}, ("and the eggs",)),
    ("done", {"things": "eggs", "again": "bare"}, ("eggs",)),
    ("done", {"things": "the eggs", "instead": "yes"}, ("no, I meant the eggs",)),
    # remove
    (
        "remove",
        {"things": "milk", "maybe": "yes"},
        (
            "take milk off",
            "remove milk",
            "we don't need milk",
            "we don't need milk any more",
            "i don't need milk after all",
        ),
    ),
    ("remove", {"things": "the milk", "maybe": "yes"}, ("forget the milk",)),
    ("remove", {"things": "the eggs", "again": "yes"}, ("and the eggs",)),
    ("remove", {"things": "eggs", "again": "bare"}, ("eggs",)),
    ("remove", {"things": "the eggs", "instead": "yes"}, ("no, the eggs",)),
    (
        "remove",
        {"things": "the milk", "instead": "not"},
        (
            "actually not the milk",
            "no, not the milk",
        ),
    ),
]


#: What is about another list than was understood, just after something was asked about one.
OTHERS: list[tuple[Arguments, tuple[str, ...]]] = [
    (
        {"list": "shopping"},
        (
            "no, on the shopping list",
            "I meant the shopping list",
            "sorry, on the shopping list",
            "on the shopping list instead",
            "wrong list, the shopping list",
            "on the shopping list",
            "that's the wrong list, I meant the shopping list",
        ),
    ),
    (
        {"list": "shopping", "wrong": "to_do"},
        (
            "not the to-do list, the shopping list",
            "no, not the to-do list, the shopping list",
            "the shopping list, not the to-do list",
        ),
    ),
    ({"list": "shopping", "wrong": "christmas"}, ("not the christmas list, the shopping list",)),
    ({"name": "packing"}, ("no, on the packing list", "I meant the packing list")),
    ({"known": "sam's jobs"}, ("no, sam's jobs", "on sam's jobs", "I meant sam's jobs")),
    ({"list": "mine"}, ("no, on my to-do list",)),
    ({"list": "my"}, ("I meant my list", "on my list instead")),
    (
        {"list": "shopping", "it": "it"},
        (
            "put it on the shopping list instead",
            "move it to the shopping list",
            "no, move that to the shopping list please",
        ),
    ),
    ({"name": "packing", "it": "them"}, ("move them to the packing list",)),
    (
        {"list": "shopping"},
        (
            "that should be on the shopping list",
            "it was supposed to go on the shopping list",
            "that belongs on the shopping list",
            "it goes on the shopping list",
        ),
    ),
    ({}, ("wrong list", "that's the wrong list", "no, the other list")),
    ({"list": "to_do", "again": "bare"}, ("the to-do list", "to-do list")),
    ({"name": "packing", "again": "bare"}, ("the packing list",)),
    ({"list": "to_do", "again": "about"}, ("what about the to-do list",)),
    ({"name": "packing", "again": "about"}, ("how about on the packing list",)),
    ({"name": "packing"}, ("and on the packing list", "on the packing list too")),
]


def understood(
    text: str, *, last: bool = False, other: bool = False
) -> list[tuple[str, Arguments]]:
    """The tools that a sentence calls, with `other` also the one for another list: that is only for
    what follows a request, and where no list is called what it takes for one."""
    known = sentences()
    found = known.recognize_last(text, HALL) if last else known.recognize(text, HALL)
    return [
        (match.tool_id.removeprefix("core.lists."), match.arguments)
        for match in found
        if other or match.tool_id != "core.lists.other"
    ]


@pytest.mark.parametrize(("arguments", "said"), OTHERS)
def test_what_is_about_another_list(arguments: Arguments, said: tuple[str, ...]) -> None:
    for text in said:
        assert understood(text, other=True)[:1] == [("other", arguments)], text


@pytest.mark.parametrize(("tool", "arguments", "said"), AT_ONCE)
def test_what_is_about_a_list(tool: str, arguments: Arguments, said: tuple[str, ...]) -> None:
    for text in said:
        assert understood(text)[:1] == [(tool, arguments)], text


@pytest.mark.parametrize(("tool", "arguments", "said"), AT_LAST)
def test_what_may_be_about_a_list(tool: str, arguments: Arguments, said: tuple[str, ...]) -> None:
    for text in said:
        assert understood(text) == [], text
        assert (tool, arguments) in understood(text, last=True), text


def test_what_is_for_others() -> None:
    for text in (
        "what time is it",
        "add a timer for ten minutes",
        "add five minutes to the timer",
        "add this song to the playlist",
        "add queen to the queue",
        "what's in the oven",
        "turn off the lights",
        "is the milk warm",
        "what are the ingredients for pancakes",
        "how many people are in the kitchen",
        "clear the table",
        "remove the cover",
        "read me a story",
        "cancel the timer",
        "is the kettle on",
        "put the kettle on",
        "put the heating on in the kitchen",
        "what's on tonight",
        "what's on the radio",
    ):
        tools = {tool for tool, arguments in understood(text) if "known" not in arguments}
        assert not tools, text


def test_a_list_may_be_called_anything() -> None:
    for text, name in {
        "add milk to the weekly shop list": "weekly shop",
        "what's on the weekly shop list": "weekly shop",
        "put a map on the holiday packing list": "holiday packing",
        "put glue on Sam's arts and crafts list": "Sam's arts and crafts",
        "clear the arts and crafts list": "arts and crafts",
        "take the tent off the camping list": "camping",
        "is the tent on the list for the camping trip list": None,
    }.items():
        names = [arguments.get("name") for _, arguments in understood(text)]
        assert names[:1] == ([name] if name else []), text


def test_every_argument_is_one_that_its_tool_has() -> None:
    file = resources.files("seneschal.modules.skill_lists") / "sentences/en.json"
    data: dict[str, Any] = json.loads(file.read_text())
    tools = {tool.id: tool for tool in ListsSkill.manifest().tools}
    assert set(data["intents"]) == set(tools)
    for tool, intent in data["intents"].items():
        for group in intent["data"]:
            assert set(group.get("slots", {})) <= set(tools[tool].arguments), tool
    for tool, arguments, _ in (*AT_ONCE, *AT_LAST):
        assert set(arguments) <= set(tools[f"core.lists.{tool}"].arguments), arguments
