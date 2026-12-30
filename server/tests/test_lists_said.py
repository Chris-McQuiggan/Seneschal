"""What people say about lists, through all of the core: beside other requests, in answer to a
question, and by somebody whose name is asked for first (design 6.6)."""

from __future__ import annotations

import pytest

from tests.test_several import Home, home, house

__all__ = ["home", "house"]

SHOP, JOBS = "todo.shop", "todo.jobs"
MODULE = "/api/admin/modules/core.skill.lists"
JAZZ = "music.no_player"

#: What comes of a sentence, what Home Assistant is given of it, and what is on the shopping list
#: and the one with jobs then.
SAID: dict[str, tuple[str, list[str], list[str], list[str]]] = {
    # That there is none of something says the same as the request beside it.
    "we're running low on coffee, add coffee to the shopping list": (
        "lists.added",
        [],
        ["Free-range eggs", "Coffee"],
        ["Ring the plumber"],
    ),
    "add milk to the shopping list, we're out of milk": (
        "lists.added",
        [],
        ["Free-range eggs", "Milk"],
        ["Ring the plumber"],
    ),
    "add milk to the shopping list because we're out": (
        "lists.added",
        [],
        ["Free-range eggs", "Milk"],
        ["Ring the plumber"],
    ),
    "the fridge is empty, add some butter to the shopping list": (
        "lists.added",
        [],
        ["Free-range eggs", "Butter"],
        ["Ring the plumber"],
    ),
    # Alone it is a request.
    "we're out of milk and turn on the lights": (
        "lists.added | ha.done.turned_on",
        ["turn on the lights"],
        ["Free-range eggs", "Milk"],
        ["Ring the plumber"],
    ),
    "turn on the lights and we're out of milk": (
        "ha.done.turned_on | lists.added",
        ["turn on the lights"],
        ["Free-range eggs", "Milk"],
        ["Ring the plumber"],
    ),
    # A remark is for nobody, and nothing is said of it.
    "I just opened the garage door and play some jazz": (
        JAZZ,
        [],
        ["Free-range eggs"],
        ["Ring the plumber"],
    ),
    # Several for lists.
    "add milk to the shopping list and wash the car to the jobs list": (
        "lists.added | lists.added",
        [],
        ["Free-range eggs", "Milk"],
        ["Ring the plumber", "Wash the car"],
    ),
    "add milk to the shopping list and tent pegs to the packing list": (
        "lists.added | lists.no_list",
        [],
        ["Free-range eggs", "Milk"],
        ["Ring the plumber"],
    ),
    # What stands before the second list is for that one.
    "add milk and tea to the shopping list and bread and jam to the jobs list": (
        "lists.added | lists.added",
        [],
        ["Free-range eggs", "Milk", "Tea"],
        ["Ring the plumber", "Bread", "Jam"],
    ),
    "put milk on the shopping list and candles and matches on the jobs list, turn on the lights": (
        "lists.added | lists.added | ha.done.turned_on",
        ["turn on the lights"],
        ["Free-range eggs", "Milk"],
        ["Ring the plumber", "Candles", "Matches"],
    ),
    "add milk to the shopping list and bread and turn on the lights": (
        "lists.added | ha.done.turned_on",
        ["turn on the lights"],
        ["Free-range eggs", "Milk", "Bread"],
        ["Ring the plumber"],
    ),
    "add milk to the shopping list and ring the bank to the jobs list": (
        "lists.added | lists.added",
        [],
        ["Free-range eggs", "Milk"],
        ["Ring the plumber", "Ring the bank"],
    ),
    "tick off the eggs and add milk": (
        "lists.done | lists.added",
        [],
        ["Milk"],
        ["Ring the plumber"],
    ),
    "I've bought the eggs and we need milk": (
        "lists.done | lists.added",
        [],
        ["Milk"],
        ["Ring the plumber"],
    ),
    "add milk to the shopping list and remove eggs": (
        "lists.added | lists.removed",
        [],
        ["Milk"],
        ["Ring the plumber"],
    ),
    # And for others.
    "add milk and eggs to the shopping list and play some jazz": (
        f"lists.added.some | {JAZZ}",
        [],
        ["Free-range eggs", "Milk"],
        ["Ring the plumber"],
    ),
    "what's on the shopping list and what time is it": (
        "lists.on_it | clock.time",
        [],
        ["Free-range eggs"],
        ["Ring the plumber"],
    ),
    # Nobody is rung up.
    "I need to ring the dentist, can you put that on the jobs list": (
        "lists.added",
        [],
        ["Free-range eggs"],
        ["Ring the plumber", "Ring the dentist"],
    ),
}


@pytest.mark.parametrize("text", SAID)
async def test_beside_other_requests(home: Home, text: str) -> None:
    replies, given, shop, jobs = SAID[text]
    assert await home.comes(text) == replies.split(" | ")
    assert home.given == given
    assert (home.lists.on(SHOP), home.lists.on(JOBS)) == (shop, jobs)


async def test_a_question_is_answered_in_a_word_or_two(home: Home) -> None:
    home.lists.list(SHOP, "Weekly shop", "Red onions", "White onions", "Milk")
    assert await home.comes("tick off the onions") == ["lists.which_thing"]
    assert await home.comes("the red ones") == ["lists.done"]
    assert home.lists.off(SHOP) == ["Red onions"]

    assert await home.comes("add something to the shopping list") == ["lists.what"]
    assert await home.comes("bread and butter") == ["lists.added"]
    assert home.lists.on(SHOP) == ["White onions", "Milk", "Bread", "Butter"]
    # Another request is no answer.
    assert await home.comes("add something to the shopping list") == ["lists.what"]
    assert await home.comes("turn on the lights") == ["ha.done.turned_on"]
    assert home.lists.on(SHOP) == ["White onions", "Milk", "Bread", "Butter"]


async def test_only_what_was_there_is_cleared(home: Home) -> None:
    said = "clear the shopping list and add milk"
    assert await home.comes(said) == ["lists.added", "lists.clear_all"]
    assert home.lists.on(SHOP) == ["Free-range eggs", "Milk"]
    assert await home.comes("yes") == ["lists.cleared"]
    assert home.lists.on(SHOP) == ["Milk"]


async def test_what_was_said_in_one_sentence_is_taken_back_together(home: Home) -> None:
    await home.say("add milk to the shopping list and wash the car to the jobs list")
    assert await home.comes("undo that") == ["lists.removed"]
    assert (home.lists.on(SHOP), home.lists.on(JOBS)) == (["Free-range eggs"], ["Ring the plumber"])


async def test_the_wrong_list_is_put_right(home: Home) -> None:
    assert await home.comes("turn on the lights and add candles to the jobs list") == [
        "ha.done.turned_on",
        "lists.added",
    ]
    assert await home.comes("no, the shopping list") == ["lists.added.moved"]
    assert home.lists.on(SHOP) == ["Free-range eggs", "Candles"]
    assert home.lists.on(JOBS) == ["Ring the plumber"]
    assert await home.comes("undo that") == ["lists.back"]
    assert home.lists.on(SHOP) == ["Free-range eggs"]
    assert home.lists.on(JOBS) == ["Ring the plumber", "Candles"]
    # So is one that is only asked about.
    assert await home.comes("clear the jobs list") == ["lists.clear_all"]
    assert await home.comes("no, the shopping list") == ["lists.clear_all"]
    assert await home.comes("yes") == ["lists.cleared"]
    assert home.lists.on(SHOP) == []
    assert home.lists.on(JOBS) == ["Ring the plumber", "Candles"]


async def test_what_people_buy_goes_on_the_shopping_list(home: Home) -> None:
    """Even just after the other one was spoken of."""
    assert await home.comes("what's on the jobs list") == ["lists.on_it"]
    assert await home.comes("we need bread") == ["lists.added"]
    assert home.lists.on(SHOP) == ["Free-range eggs", "Bread"]
    assert await home.comes("no, on the jobs list") == ["lists.added.moved"]
    assert home.lists.on(SHOP) == ["Free-range eggs"]
    assert home.lists.on(JOBS) == ["Ring the plumber", "Bread"]


async def test_nothing_called_it_goes_on_a_list(home: Home) -> None:
    """Home Assistant would write "it" on the list."""
    assert await home.comes("add it to the jobs list") == ["lists.what"]
    assert home.given == []
    assert await home.comes("wash the car") == ["lists.added"]
    assert home.lists.on(JOBS) == ["Ring the plumber", "Wash the car"]
    # Now it is something.
    assert await home.comes("add it to the shopping list") == ["lists.added"]
    assert home.lists.on(SHOP) == ["Free-range eggs", "Wash the car"]


async def test_another_room_has_its_own_conversation(home: Home) -> None:
    assert await home.comes("add milk to the shopping list") == ["lists.added"]
    assert await home.comes("undo that", "dev-attic") == ["ha.no_match"]
    assert await home.comes("and bread", "dev-attic") == ["ha.no_match"]
    assert await home.comes("and bread") == ["lists.added"]
    assert await home.comes("undo that") == ["lists.removed"]
    assert home.lists.on(SHOP) == ["Free-range eggs", "Milk"]


async def test_who_asks_is_asked_first(home: Home) -> None:
    api = home.api
    status, sam = await api.call("POST", "/api/admin/people", {"name": "Sam"})
    assert status == 201, sam
    home.lists.list("todo.sam", "Sam's jobs", "Buy a present")
    own = {"value": {"of_people": {sam["id"]: "todo.sam"}}}
    status, out = await api.call("PUT", f"{MODULE}/settings", own)
    assert status == 200, out
    reply = await home.say("what's on my list")
    assert (reply.text, reply.continue_conversation) == ("ask.person", True)
    assert await home.comes("it's Sam") == ["lists.on_it"]
    # A name said along with it will do too.
    assert await home.comes("it's Sam, add ring the bank to my list") == ["lists.added"]
    assert home.lists.on("todo.sam") == ["Buy a present", "Ring the bank"]


async def test_without_it_home_assistant_is_asked(home: Home) -> None:
    status, out = await home.api.call("PUT", f"{MODULE}/enabled", {"enabled": False})
    assert status == 200, out
    assert await home.comes("add milk to the shopping list") == ["ha.done.list_added"]
    assert home.given == ["add milk to the shopping list"]
    assert await home.comes("add it to the jobs list") == ["ha.no_match.question"]
    assert home.given == []


async def test_the_panel_says_what_a_sentence_would_be_for(home: Home) -> None:
    async def tool(text: str) -> list[str]:
        return [match["tool"] for match in (await home.tries(text))["matches"]]

    assert (await tool("add milk to the shopping list"))[0] == "core.lists.add"
    # There is no list called that.
    assert await tool("add milk to the freezer") == []
    # Nothing was said that these could be about.
    assert await tool("take it off the shopping list") == []
    assert (await home.tries("we're out of milk"))["last_resort"] == "core.lists.add"
