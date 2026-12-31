"""`core.skill.lists` in conversations: putting things on a list, hearing what is on it, ticking
off and taking off, and putting right what was misheard."""

from __future__ import annotations

import pytest

from seneschal.api import HomeAssistantError, PersonRef
from tests.fakes.house import CHAT, HALL, SAM, at
from tests.fakes.lists import ANY, JOBS, PACKING, SAMS, SHOP, ListsHa, Talk, home

type Said = tuple[str, str | None]

ALEX = PersonRef(id="p2", name="Alex", source="voice")


@pytest.fixture
async def talk() -> Talk:
    return await Talk(home(), of_people={"p1": SAMS}).looked()


async def test_a_day_with_the_shopping_list(talk: Talk) -> None:
    await talk.hold(
        ("Add milk to the shopping list", "The shopping list has that already: milk."),
        ("put some eggs on the list", "The shopping list has that already: free-range eggs."),
        # It was ticked off before, and is wanted again.
        ("we need bread", "Added bread to the shopping list."),
        (
            "Add milk, eggs, butter and bread to the shopping list",
            "Added butter to the shopping list. It has milk, free-range eggs and bread already.",
        ),
        (
            "What's on the shopping list?",
            "The shopping list has 5 things: "
            "milk, free-range eggs, 2 pints of cream, bread and butter.",
        ),
        ("Is milk on the list?", "Yes, the shopping list says milk."),
        ("do we need milk?", "Yes, the shopping list says milk."),
        ("do we need cream?", "Yes, 2 pints."),
        ("do we need rice?", "The shopping list doesn't have rice."),
        ("How many things are on the list?", "The shopping list has 5 things."),
        ("Tick off the milk", "Ticked off milk."),
        ("we've got the eggs", "Ticked off free-range eggs."),
        ("I've bought the bread and the butter", "Ticked off bread and butter."),
        ("do we need milk?", "No, you've ticked off milk already."),
        ("Take the cream off the list", "Took 2 pints of cream off the shopping list."),
        ("What's on the shopping list?", "The shopping list is empty."),
        ("undo that", "Put 2 pints of cream back on the shopping list."),
        ("Clear what we've got", "Cleared 4 things from the shopping list."),
        ("remove the ticked ones", "Nothing on the shopping list is ticked off."),
        ("Clear the shopping list", "That's 1 thing. Shall I clear the shopping list?"),
        ("yes", "The shopping list is empty now."),
        ("undo that", "Put 2 pints of cream back on the shopping list."),
    )
    assert (talk.ha.on(), talk.ha.off()) == (["2 pints of cream"], [])


async def test_a_day_with_the_to_do_list(talk: Talk) -> None:
    await talk.hold(
        (
            "What do we have to do today?",
            "The to-do list has 2 things for today: "
            "overdue, return the books; and today, ring the plumber.",
        ),
        (
            "what's on the to-do list this week?",
            "The to-do list has 3 things: overdue, return the books; today, ring the plumber; "
            "and on Friday, wash the car.",
        ),
        (
            "what's on the to-do list?",
            "The to-do list has 5 things: overdue, return the books; today, ring the plumber; "
            "on Friday, wash the car; and with no day set, paint the fence and pay the rent.",
        ),
        (
            "Add ring the dentist to the to-do list for Monday",
            "Added ring the dentist to the to-do list for Monday.",
        ),
        ("is ring the plumber on the to-do list", "Yes, the to-do list says ring the plumber."),
        # As it was done, it is written on no list.
        ("I've rung the plumber", "Ticked off ring the plumber."),
        ("I've paid the rent and washed the car", "Ticked off pay the rent and wash the car."),
        ("the fence is done", "Ticked off paint the fence."),
        ("what's overdue", "Overdue on the to-do list: return the books."),
        ("what do I have to do tomorrow", "The to-do list has nothing for tomorrow."),
        ("how many jobs are there to do this week", "The to-do list has 1 thing for this week."),
        ("I've fed the cat", None),
    )
    assert talk.ha.on(JOBS) == ["Return the books @ 2027-01-04", "Ring the dentist @ 2027-01-11"]


# Putting things on a list.


async def test_adding_goes_on_where_it_was(talk: Talk) -> None:
    await talk.hold(
        ("we're out of coffee", "Added coffee to the shopping list."),
        ("and tea", "Added tea to the shopping list."),
        ("sugar", "Added sugar to the shopping list."),
        ("flour and rice", "Added flour and rice to the shopping list."),
        ("add tent pegs to the packing list", "Added tent pegs to the packing list."),
        (
            "what's on it",
            "The packing list has 4 things: tent, sleeping bag, phone charger and tent pegs.",
        ),
        # What was read out can be gone on with as well.
        ("and a torch", "Added a torch to the packing list."),
        ("take that off again", "Took torch off the packing list."),
        ("add matches too", "Added matches to the packing list."),
        # Another request ends it.
        ("turn off the lights", None),
        ("sugar", None),
        ("and sugar", None),
    )


@pytest.mark.parametrize(
    "said",
    [
        "eggs",
        "and eggs",
        "the eggs too",
        "no, oat milk",
        "take it off the list",
        "undo that",
        "boil the eggs",
        "where is the milk",
        "add milk to the fridge",
        "add five minutes to the oven",
        "add a meeting for tomorrow at 3",
        "add some",
        "we need help",
        "we need you",
        "we need more light",
        "do we need a hug",
        "we've got visitors",
        "I've got to go",
        "remove the cover from the pool",
        "we've got everything",
    ],
)
async def test_what_is_about_no_list_by_itself(talk: Talk, said: str) -> None:
    assert await talk.say(said) is None
    assert [kind for kind, _ in talk.ha.sent if kind == "call_service"] == []


async def test_only_what_people_buy_goes_on_with_a_shopping_list(talk: Talk) -> None:
    for said in ("boil the eggs", "where is the milk", "what about Sam", "open the window"):
        await talk.hold(("add salt to the shopping list", "Added salt to the shopping list."))
        assert await talk.say(said) is None, said
        await talk.say("take the salt off the shopping list")


async def test_what_is_not_known_to_be_bought_is_asked_about(talk: Talk) -> None:
    await talk.hold(
        ("we need a plumber", "Shall I put a plumber on the shopping list?"),
        ("no", "All right."),
        ("we need a plumber", "Shall I put a plumber on the shopping list?"),
        ("yes please", "Added a plumber to the shopping list."),
        # Now it is known to be something for it.
        ("we need a plumber", "The shopping list has that already: plumber."),
        # A list that is named needs no question.
        ("add a gizmo to the shopping list", "Added a gizmo to the shopping list."),
    )


async def test_what_to_put_there_is_asked(talk: Talk) -> None:
    what = "What shall I put on the shopping list?"
    await talk.hold(
        ("add something to the shopping list", what),
        ("butter and jam please", "Added butter and jam to the shopping list."),
        ("create a shopping list", what),
        # Another question, or another request, is no answer.
        ("what lists are there", "I know of 4 lists: packing, Sam's jobs, shopping and to-do."),
        ("add something to the shopping list", what),
        ("turn off the lights", None),
        ("add a task", "What shall I put on the to-do list?"),
        (
            "I need to ring the vet and book the car in",
            "Added ring the vet and book the car in to the to-do list.",
        ),
        ("add a task", "What shall I put on the to-do list?"),
        ("what time is it", None),
        ("add a task", "What shall I put on the to-do list?"),
        ("do the washing", "Added do the washing to the to-do list."),
        ("add a task", "What shall I put on the to-do list?"),
        ("do we need milk", "Yes, the shopping list says milk."),
        ("add something to the shopping list", what),
        ("can of beans", "Added can of beans to the shopping list."),
        ("add something to the to-do list", "What shall I put on the to-do list?"),
        # It is no order when it is said as an answer.
        ("turn off the boiler", "Added turn off the boiler to the to-do list."),
    )
    assert talk.ha.on(JOBS)[-4:] == [
        "Ring the vet",
        "Book the car in",
        "Do the washing",
        "Turn off the boiler",
    ]


#: What is said just after the to-do list was read out, with what is answered. What people buy is
#: not for that one, whatever was last spoken of.
AFTER_TASKS = {
    "we need bread": "Added bread to the shopping list.",
    "add rice": "Added rice to the shopping list.",
    "add rice to the list": "Added rice to the shopping list.",
    "we're out of rice": "Added rice to the shopping list.",
    "the rice is finished": "Added rice to the shopping list.",
    "do we need milk": "Yes, the shopping list says milk.",
    "is there any milk on the list": "Yes, the shopping list says milk.",
    "is the jam on the list": "The shopping list doesn't have the jam.",
    "tick off the milk": "Ticked off milk.",
    "take the milk off the list": "Took milk off the shopping list.",
    "take the jam off the list": "I can't find the jam on the shopping list.",
    "we need a babysitter": "Shall I put a babysitter on the shopping list?",
    # Tasks are, and so is what may be one.
    "add water the plants": "Added water the plants to the to-do list.",
    "add wrap the presents to the list": "Added wrap the presents to the to-do list.",
    "add a haircut": "Added a haircut to the to-do list.",
    "is paint the fence on the list": "Yes, the to-do list says paint the fence.",
    "tick off the fence": "Ticked off paint the fence.",
}


@pytest.mark.parametrize("said", AFTER_TASKS)
async def test_what_people_buy_is_not_put_among_the_tasks(talk: Talk, said: str) -> None:
    await talk.outcome("what's on the to-do list")
    await talk.hold((said, AFTER_TASKS[said]))


async def test_what_is_for_which_list(talk: Talk) -> None:
    await talk.hold(
        # Nobody said a word of the to-do list.
        ("add ring the school to the list", "Added ring the school to the to-do list."),
        ("what's on the shopping list", ANY),
        ("add order the cake to the list", "Added order the cake to the to-do list."),
        # Who puts milk among the tasks by name wants the eggs there too.
        ("add oat milk to the to-do list", "Added oat milk to the to-do list."),
        ("add bananas", "Added bananas to the to-do list."),
        ("and crisps", "Added crisps to the to-do list."),
        # Food may be packed, but what has run out is bought.
        ("what's on the packing list", ANY),
        ("we need bread", "Added bread to the packing list."),
        ("we're out of butter", "Added butter to the shopping list."),
    )


async def test_a_home_with_one_kind_of_list() -> None:
    ha = ListsHa()
    ha.list(JOBS, "To-do", "Paint the fence")
    talk = await Talk(ha).looked()
    await talk.hold(
        ("add ring the school", "Added ring the school to the to-do list."),
        ("we need bread", "Added bread to the to-do list."),
        ("is there any bread on the list", "Yes, the to-do list says bread."),
    )


async def test_a_task_is_for_the_to_do_list(talk: Talk) -> None:
    await talk.hold(
        ("add ring the gas man", "Added ring the gas man to the to-do list."),
        ("add call mum for Friday", "Added call mum to the to-do list for Friday."),
        ("add bread", "Added bread to the shopping list."),
        ("we need crisps on the shopping list", "Added crisps to the shopping list."),
        ("add ring the school", "Added ring the school to the to-do list."),
        # "It" and "the list" are then this one.
        ("add tent pegs to the packing list", "Added tent pegs to the packing list."),
        ("add charge the torch", "Added charge the torch to the packing list."),
    )


@pytest.mark.parametrize(
    ("said", "added", "written"),
    [
        ("two pints of milk", "two pints of milk", ["Two pints of milk"]),
        (
            "3 lemons, a dozen onions and half a kilo of mince",
            "3 lemons, a dozen onions and half a kilo of mince",
            ["3 lemons", "A dozen onions", "Half a kilo of mince"],
        ),
        ("a couple of onions", "a couple of onions", ["A couple of onions"]),
        (
            "red and white onions and salt and pepper",
            "red onions, white onions and salt and pepper",
            ["Red onions", "White onions", "Salt and pepper"],
        ),
        ("macaroni and cheese", "macaroni and cheese", ["Macaroni and cheese"]),
        (
            "a bottle of red wine and some crisps",
            "a bottle of red wine and crisps",
            ["A bottle of red wine", "Crisps"],
        ),
        ("another loaf of bread", "a loaf of bread", ["A loaf of bread"]),
        ("an iPhone charger", "an iPhone charger", ["iPhone charger"]),
        ("Mum's birthday cake", "Mum's birthday cake", ["Mum's birthday cake"]),
        ("candles for the party", "candles for the party", ["Candles for the party"]),
    ],
)
async def test_how_things_are_written(
    talk: Talk, said: str, added: str, written: list[str]
) -> None:
    before = talk.ha.on()
    assert (
        await talk.say(f"add {said} to the shopping list") == f"Added {added} to the shopping list."
    )
    assert talk.ha.on()[len(before) :] == written


async def test_an_amount_is_a_thing_of_its_own(talk: Talk) -> None:
    await talk.hold(
        (
            "add two pints of milk to the shopping list",
            "Added two pints of milk to the shopping list.",
        ),
        (
            "add 2 pints of milk to the shopping list",
            "The shopping list has that already: two pints of milk.",
        ),
        (
            "add two pints of cream",
            "The shopping list has that already: 2 pints of cream.",
        ),
        ("how much milk do we need", "The shopping list says milk and two pints of milk."),
        ("how many eggs are on the list", "The shopping list says free-range eggs."),
        ("how many bananas are on the list", "The shopping list doesn't have bananas."),
        # "The milk" is both of them, and "a pint" only one.
        ("tick off the milk", "Ticked off milk and two pints of milk."),
        ("undo that", "Put milk and two pints of milk back on the shopping list."),
        (
            "take the two pints of milk off the list",
            "Took two pints of milk off the shopping list.",
        ),
    )
    assert talk.ha.on() == ["Milk", "Free-range eggs", "2 pints of cream"]


async def test_for_a_day(talk: Talk) -> None:
    thursday = "Thursday the 14th of January"
    await talk.hold(
        ("add bread for Saturday", "Added bread to the shopping list, but it has no days."),
        (
            "add ring the dentist to the to-do list for tomorrow at 3",
            "Added ring the dentist at 3 to the to-do list for tomorrow.",
        ),
        (
            "add book the ferry to the to-do list by the end of the week",
            "Added book the ferry to the to-do list for Sunday.",
        ),
        (
            "add pay the milkman to the to-do list on the 14th",
            f"Added pay the milkman to the to-do list for {thursday}.",
        ),
        (
            "add order the cake to the to-do list for the 3rd of March",
            "Added order the cake to the to-do list for Wednesday the 3rd of March.",
        ),
        (
            "add eat out over the weekend",
            "Added eat out to the to-do list for Saturday.",
        ),
        # The day of what is there already may be changed so, and not when it is not said.
        ("add wash the car to the to-do list", "The to-do list has that already: wash the car."),
        (
            "add wash the car to the to-do list for Sunday",
            "Added wash the car to the to-do list for Sunday.",
        ),
        # What part of the day it is for stays in its name, and it is due on that day.
        (
            "add a task called feed the cat for tonight",
            "Added feed the cat tonight to the to-do list.",
        ),
        (
            "what's on the to-do list next week",
            f"The to-do list has 1 thing: on {thursday}, pay the milkman.",
        ),
        (
            "what's on the to-do list on the 20th",
            "The to-do list has nothing for Wednesday the 20th of January.",
        ),
    )
    assert talk.ha.on(JOBS)[3:] == [
        "Wash the car @ 2027-01-10",
        "Pay the rent",
        "Ring the dentist at 3 @ 2027-01-07",
        "Book the ferry @ 2027-01-10",
        "Pay the milkman @ 2027-01-14",
        "Order the cake @ 2027-03-03",
        "Eat out @ 2027-01-09",
        "Feed the cat tonight @ 2027-01-06",
    ]
    assert talk.ha.on(SHOP)[-1] == "Bread"


# Said and asked in one breath.


@pytest.mark.parametrize(
    "said",
    [
        "we're out of rice, add it to the shopping list",
        "we've run out of rice so can you add some to the shopping list",
        "we're running low on rice, could you put some more on the shopping list please",
        "the rice is finished, could you put some more on the list",
        "there's no rice left, put it on the list",
        "we don't have any rice, can you add it to the list",
        "we need rice, put it on the shopping list",
        "I forgot to buy rice, add it to the shopping list",
        "we're out of rice, add some",
    ],
)
async def test_what_there_is_none_of_goes_on_once(talk: Talk, said: str) -> None:
    await talk.hold((said, "Added rice to the shopping list."))
    assert talk.ha.on() == ["Milk", "Free-range eggs", "2 pints of cream", "Rice"]


#: What is answered when somebody says how things are, and what to do about that.
BREATH = {
    "we've got no rice or jam, add them to the list": "Added rice and jam to the shopping list.",
    "there's no rice, jam or tea left, put it all on the list": "Added rice, jam and tea to the "
    "shopping list.",
    "I need to ring the vet, add it to the to-do list": "Added ring the vet to the to-do list.",
    "I have to ring the vet tomorrow, add that to the to-do list": "Added ring the vet to the "
    "to-do list for tomorrow.",
    "don't let me forget to ring the vet, put that on the to-do list for Monday": "Added ring the "
    "vet to the to-do list for Monday.",
    "ring the vet on Monday, add it to the to-do list": "Added ring the vet to the to-do list for "
    "Monday.",
    "I've bought the milk, take it off the shopping list": "Took milk off the shopping list.",
    "we don't need the milk any more, take it off the list": "Took milk off the shopping list.",
    "we've got milk, cross it off": "Ticked off milk.",
    "milk is done, tick it off": "Ticked off milk.",
    "the milk is in the trolley, cross it off": "Ticked off milk.",
    "I've rung the plumber, tick it off": "Ticked off ring the plumber.",
    "I've paid the rent so you can take it off the to-do list": "Took pay the rent off the to-do "
    "list.",
    "I've bought the wine, take it off the shopping list": "I can't find the wine on the shopping "
    "list.",
    "I've rung the vet, tick it off": "I can't find ring the vet on the to-do list.",
    # What was in it is what they want, unless they say that they want another one.
    "the biscuit tin is empty, put some on the list": "What shall I put on the shopping list?",
    "the gas bottle is empty, add another one to the list": "Added gas bottle to the shopping "
    "list.",
}


@pytest.mark.parametrize("said", BREATH)
async def test_said_and_asked_in_one_breath(talk: Talk, said: str) -> None:
    await talk.hold((said, BREATH[said]))


async def test_several_things_that_somebody_needs(talk: Talk) -> None:
    await talk.hold(
        ("we need rice and we need jam", "Added rice and jam to the shopping list."),
        ("we're low on coffee and out of tea", "Added coffee and tea to the shopping list."),
        ("oh and salt", "Added salt to the shopping list."),
        (
            "do we need bananas or do we need milk",
            "The shopping list says milk, but not bananas.",
        ),
        ("add them", "Added bananas to the shopping list."),
    )


async def test_the_list_is_it_as_well(talk: Talk) -> None:
    await talk.hold(
        (
            "what's on the shopping list",
            "The shopping list has 3 things: milk, free-range eggs and 2 pints of cream.",
        ),
        ("add rice to it", "Added rice to the shopping list."),
        ("how many are on there", "The shopping list has 4 things."),
        ("clear it", "That's 4 things. Shall I clear the shopping list?"),
        ("no", "All right."),
        ("clear it", "That's 4 things. Shall I clear the shopping list?"),
        ("yes", "The shopping list is empty now."),
    )
    assert talk.ha.on(JOBS)


# Asking whether something is there.


async def test_whether_something_is_on_a_list(talk: Talk) -> None:
    await talk.hold(
        ("do we need milk and eggs", "Yes, the shopping list says milk and free-range eggs."),
        ("do we need milk and bananas", "The shopping list says milk, but not bananas."),
        # "Them" is what is not there.
        ("add them", "Added bananas to the shopping list."),
        ("do we need an umbrella or a map", "The shopping list doesn't have an umbrella or a map."),
        ("add milk chocolate to the shopping list", "Added milk chocolate to the shopping list."),
        ("do we need milk", "Yes, the shopping list says milk."),
        ("take the milk off the list", "Took milk off the shopping list."),
        # Milk chocolate is no milk.
        ("do we need milk", "No, the shopping list only has milk chocolate."),
        ("do we need bread", "No, you've ticked off bread already."),
        ("is there any honey on the list", "The shopping list doesn't have honey."),
        ("put it on", "Added honey to the shopping list."),
        ("and what about jam", "The shopping list doesn't have jam."),
        (
            "do we have a tent and a map on the packing list",
            "The packing list says tent, but not a map.",
        ),
        ("is there a tent on it", "Yes, the packing list says tent."),
        (
            "is wash the car on the to-do list",
            "Yes, the to-do list says wash the car.",
        ),
    )


# Ticking off, and taking off.


async def test_ticking_off_goes_on(talk: Talk) -> None:
    await talk.hold(
        ("we've got the milk", "Ticked off milk."),
        ("and the eggs", "Ticked off free-range eggs."),
        ("cream", "Ticked off 2 pints of cream."),
        ("bananas", None),
        ("tick off the milk", "You've ticked off milk already."),
    )
    assert talk.ha.on() == []


async def test_taking_off_goes_on(talk: Talk) -> None:
    await talk.hold(
        ("take the milk off the list", "Took milk off the shopping list."),
        ("and the eggs", "Took free-range eggs off the shopping list."),
        ("cream", "Took 2 pints of cream off the shopping list."),
        # Only the last is taken back, and only once.
        ("undo that", "Put 2 pints of cream back on the shopping list."),
        ("undo that", "There's nothing to take back."),
    )
    # What is put back is as good as new, and so it is last.
    assert (talk.ha.on(), talk.ha.off()) == (["2 pints of cream"], ["Bread"])


async def test_everything(talk: Talk) -> None:
    three = "milk, free-range eggs and 2 pints of cream"
    back = f"Put {three} back on the shopping list."
    await talk.hold(
        # Nobody has spoken of a list.
        ("we've got everything", None),
        ("what's on the shopping list", f"The shopping list has 3 things: {three}."),
        ("we've got everything", "Ticked off everything on the shopping list."),
        ("undo that", back),
        ("tick everything off the shopping list", "Ticked off everything on the shopping list."),
        ("tick everything off the shopping list", "The shopping list is empty."),
        ("undo that", back),
        ("take everything off the list", "That's 3 things. Shall I clear the shopping list?"),
        ("no", "All right."),
        ("take everything off the list", "That's 3 things. Shall I clear the shopping list?"),
        ("yes", "The shopping list is empty now."),
        ("undo that", back),
        ("tick off everything on the packing list", "Ticked off everything on the packing list."),
    )
    assert talk.ha.on(PACKING) == []
    assert (talk.ha.on(), talk.ha.off()) == (
        ["Milk", "Free-range eggs", "2 pints of cream"],
        ["Bread"],
    )


async def test_which_one_is_asked(talk: Talk) -> None:
    talk.ha.list("todo.party", "Party", "Red balloons", "Blue balloons", "Paper plates")
    await talk.hold(
        (
            "tick off the balloons on the party list",
            "Which one: red balloons or blue balloons?",
        ),
        ("blue", "Ticked off blue balloons."),
        ("undo that", "Put blue balloons back on the party list."),
        ("take the balloons off the party list", "Which one: red balloons or blue balloons?"),
        ("both", "Took red balloons and blue balloons off the party list."),
        ("what's on the party list", "The party list has 1 thing: paper plates."),
        # One of two that are due is meant by "it".
        (
            "what do we have to do today",
            "The to-do list has 2 things for today: "
            "overdue, return the books; and today, ring the plumber.",
        ),
        ("it's done", "Which one: return the books or ring the plumber?"),
        ("ring the plumber", "Ticked off ring the plumber."),
    )


async def test_what_is_only_like_it_is_asked_about(talk: Talk) -> None:
    talk.ha.list(SHOP, "Shopping list", "Milk chocolate", "Bread")
    await talk.hold(
        ("tick off the milk on the shopping list", "Do you mean milk chocolate?"),
        ("no", "All right."),
        ("take the milk off the shopping list", "Do you mean milk chocolate?"),
        ("yes", "Took milk chocolate off the shopping list."),
        # Nobody who has milk has to hear of it.
        ("we've got the milk", None),
    )


async def test_it_is_what_was_last_spoken_of(talk: Talk) -> None:
    await talk.hold(
        ("is milk on the shopping list", "Yes, the shopping list says milk."),
        ("tick it off", "Ticked off milk."),
        ("add an apple pie to the shopping list", "Added an apple pie to the shopping list."),
        ("take it off again", "Took apple pie off the shopping list."),
        (
            "add a torch and an umbrella to the packing list",
            "Added a torch and an umbrella to the packing list.",
        ),
        ("put them on the shopping list", "Added a torch and an umbrella to the shopping list."),
        ("take them off again", "Took torch and umbrella off the shopping list."),
        ("what's on it", "The shopping list has 2 things: free-range eggs and 2 pints of cream."),
        ("mark them as done", "Ticked off free-range eggs and 2 pints of cream."),
    )


async def test_things_are_found_on_every_list(talk: Talk) -> None:
    await talk.hold(
        ("tick off the tent", "Ticked off tent."),
        ("undo that", "Put tent back on the packing list."),
        ("I've got the sleeping bag", "Ticked off sleeping bag."),
        ("take the phone charger off", "Took phone charger off the packing list."),
        # But nobody else's own list is looked at.
        ("tick off the present for Alex", "I can't find the present for Alex on the packing list."),
        ("I've booked the dentist", None),
    )
    assert len(talk.ha.on(SAMS)) == 2


async def test_what_is_said_again_is_done_once(talk: Talk) -> None:
    """Somebody who did not hear the reply says it again, and means nothing else by it."""
    things = ("Onions", "Red onions", "Two tomatoes", "Tomatoes", "Rice", "Duck eggs", "Eggs")
    talk.ha.list(SHOP, "Shopping list", *things)
    talk.ha.list(JOBS, "To-do", "Eat the rice", "Paint the fence")
    await talk.hold(
        ("tick off the onions", "Ticked off onions."),
        ("tick off the onions", "You've ticked off onions already."),
        ("tick off the red onions", "Ticked off red onions."),
        ("take the two tomatoes off the list", "Took two tomatoes off the shopping list."),
        (
            "take the two tomatoes off the list",
            "I can't find the two tomatoes on the shopping list.",
        ),
        ("take the tomatoes off the list", "Took tomatoes off the shopping list."),
        ("remove the rice", "Took rice off the shopping list."),
        ("remove the rice", "I can't find the rice on the shopping list."),
        ("undo that", "Put rice back on the shopping list."),
        ("I've bought the rice", "Ticked off rice."),
        ("tick off the rice", "You've ticked off rice already."),
        ("remove the fence", "Took paint the fence off the to-do list."),
        ("remove the fence", "I can't find the fence on the to-do list."),
        # What there was of that kind besides is still there for whoever wants it.
        ("tick off the eggs", "Ticked off eggs."),
        ("and the duck eggs", "Ticked off duck eggs."),
    )
    assert talk.ha.on(JOBS) == ["Eat the rice"]


# Putting right what was misheard.


async def test_what_was_added_is_put_right(talk: Talk) -> None:
    before = talk.ha.on()
    await talk.hold(
        ("add goat milk to the shopping list", "Added goat milk to the shopping list."),
        ("no, I said oat milk", "Added oat milk to the shopping list instead of goat milk."),
        ("no, I said turn on the lights", None),
        (
            "add eggs and flour to the list",
            "Added flour to the shopping list. It has free-range eggs already.",
        ),
        ("not flour I said flowers", "Added flowers to the shopping list instead of flour."),
        ("undo that", "Took flowers off the shopping list."),
        ("add flour to the list", "Added flour to the shopping list."),
        ("not flour, flowers", "Added flowers to the shopping list instead of flour."),
        ("not flowers flour", "Added flour to the shopping list instead of flowers."),
        # What was there before it was said stays there.
        ("add milk to the list", "The shopping list has that already: milk."),
        ("no, malt", "Added malt to the shopping list."),
    )
    assert talk.ha.on() == [*before, "Oat milk", "Flour", "Malt"]


#: How somebody says that it was the wrong list.
WRONG_LIST = (
    "no, the shopping list",
    "no, on the shopping list",
    "sorry, the shopping list",
    "I meant the shopping list",
    "no, I said the shopping list",
    "on the shopping list instead",
    "not the to-do list, the shopping list",
    "no, put it on the shopping list",
    "put it on the shopping list instead",
    "move it to the shopping list",
    "that belongs on the shopping list",
    "that should be on the shopping list",
    "that's the wrong list, I meant the shopping list",
)


@pytest.mark.parametrize("said", WRONG_LIST)
async def test_the_list_is_put_right(talk: Talk, said: str) -> None:
    await talk.hold(
        ("add candles to the to-do list", "Added candles to the to-do list."),
        (said, "Moved candles to the shopping list."),
        ("and matches", "Added matches to the shopping list."),
    )
    assert "Candles" not in talk.ha.on(JOBS)
    assert talk.ha.on()[-2:] == ["Candles", "Matches"]


async def test_the_list_is_put_right_once_more(talk: Talk) -> None:
    before = {entity: talk.ha.on(entity) for entity in talk.ha.lists}
    await talk.hold(
        (
            "add candles and matches to the to-do list",
            "Added candles and matches to the to-do list.",
        ),
        ("wrong list", "Which list: packing or shopping?"),
        ("shopping", "Moved candles and matches to the shopping list."),
        ("no, the packing list", "Moved candles and matches to the packing list."),
        ("undo that", "Put candles and matches back on the shopping list."),
        ("take them off", "Took candles and matches off the shopping list."),
        # With a day, and what one of them has already.
        ("add wash the car to the packing list for Friday", ANY),
        ("no, the to-do list", "The to-do list has that already: wash the car."),
        ("no, the packing list", "Added wash the car to the packing list for Friday."),
        ("undo that", "Took wash the car off the packing list."),
    )
    assert {entity: talk.ha.on(entity) for entity in talk.ha.lists} == before


async def test_a_list_is_put_right_in_what_is_asked(talk: Talk) -> None:
    await talk.hold(
        # What to put there, and whether.
        ("we need a plumber", "Shall I put a plumber on the shopping list?"),
        ("no, on the to-do list", "Added a plumber to the to-do list."),
        ("add something to the list", "What shall I put on the to-do list?"),
        ("the packing list", "What shall I put on the packing list?"),
        ("a torch", "Added a torch to the packing list."),
        ("add something to the list", "What shall I put on the packing list?"),
        ("candles on the shopping list", "Added candles to the shopping list."),
        # Whether to clear it, and what is there.
        ("clear the packing list", "That's 4 things. Shall I clear the packing list?"),
        ("no, the shopping list", "That's 4 things. Shall I clear the shopping list?"),
        ("no", "All right."),
        ("is the tent on the shopping list", "The shopping list doesn't have the tent."),
        ("and on the packing list", "Yes, the packing list says tent."),
        ("what about the to-do list", "The to-do list doesn't have the tent."),
        ("how many things are on the packing list", "The packing list has 4 things."),
        ("and the shopping list", "The shopping list has 4 things."),
    )


async def test_a_list_is_put_right_when_it_was_not_there(talk: Talk) -> None:
    await talk.hold(
        ("tick off the tent on the shopping list", "I can't find the tent on the shopping list."),
        ("I meant the packing list", "Ticked off tent."),
        ("undo that", "Put tent back on the packing list."),
        ("take the milk off the shopping list", "Took milk off the shopping list."),
        ("no, off the packing list", "I can't find the milk on the packing list."),
        ("undo that", "There's nothing to take back."),
        ("add rice to the camping list", ANY),
        ("the packing list", "Added rice to the packing list."),
        # "It" was taken off already, and is not on the other list.
        ("take it off again", "Took rice off the packing list."),
        ("no, off the shopping list", None),
    )
    assert (talk.ha.on(PACKING)[0], sorted(talk.ha.on())) == (
        "Tent",
        ["2 pints of cream", "Free-range eggs", "Milk"],
    )


async def test_a_list_beside_another(talk: Talk) -> None:
    """What is wanted there too is not moved."""
    await talk.hold(
        ("add candles to the shopping list", "Added candles to the shopping list."),
        ("and on the packing list", "Added candles to the packing list."),
        ("add matches to the shopping list", "Added matches to the shopping list."),
        ("on the packing list too", "Added matches to the packing list."),
        ("add plasters to the shopping list", "Added plasters to the shopping list."),
        ("put them on the packing list as well", "Added plasters to the packing list."),
        # Alone it asks what there is.
        ("the to-do list", ANY),
    )
    assert talk.ha.on()[-3:] == talk.ha.on(PACKING)[-3:] == ["Candles", "Matches", "Plasters"]


async def test_the_wrong_list_keeps_what_the_right_one_does_not_take(talk: Talk) -> None:
    await talk.hold(("add candles to the to-do list", "Added candles to the to-do list."))
    talk.ha.fail["add_item"] = HomeAssistantError("home_assistant_error", "It is broken")
    await talk.hold(("no, the shopping list", "Sorry, the shopping list isn't answering."))
    assert talk.ha.on(JOBS)[-1] == "Candles"
    # Nor is anything moved to a list that there is not.
    await talk.hold(("no, the camping list", ANY))
    assert talk.ha.on(JOBS)[-1] == "Candles"


async def test_what_was_ticked_off_is_put_right(talk: Talk) -> None:
    await talk.hold(
        ("tick off the milk", "Ticked off milk."),
        ("no, I meant the cream", "Ticked off 2 pints of cream instead of milk."),
        ("undo that", "Put 2 pints of cream back on the shopping list."),
        ("take the milk off the list", "Took milk off the shopping list."),
        (
            "not the milk, the eggs",
            "Took free-range eggs off the shopping list, and put milk back.",
        ),
        ("no the beetroot", None),
        # It was ticked off before, so there is nothing to put back.
        ("tick off the bread", "You've ticked off bread already."),
        ("no, the cream", "Ticked off 2 pints of cream."),
    )
    assert (talk.ha.on(), talk.ha.off()) == (["Milk"], ["2 pints of cream", "Bread"])


async def test_some_of_it_was_wrong(talk: Talk) -> None:
    await talk.hold(
        (
            "add rice, butter and jam to the shopping list",
            "Added rice, butter and jam to the shopping list.",
        ),
        ("actually not the butter", "Took butter off the shopping list."),
        ("margarine", "Added margarine to the shopping list."),
        ("I've bought the milk and the eggs", "Ticked off milk and free-range eggs."),
        ("not the eggs", "Put free-range eggs back on the shopping list."),
        ("no, the cream", "Ticked off 2 pints of cream."),
        ("take the rice and the jam off the list", "Took rice and jam off the shopping list."),
        ("no, not the jam", "Put jam back on the shopping list."),
    )
    assert talk.ha.on() == ["Free-range eggs", "Margarine", "Jam"]
    assert talk.ha.off() == ["Milk", "2 pints of cream", "Bread"]


async def test_what_was_not_found_is_said_again(talk: Talk) -> None:
    await talk.hold(
        ("take crisps off the shopping list", "I can't find crisps on the shopping list."),
        ("no, the cream", "Took 2 pints of cream off the shopping list."),
        ("take crisps off the shopping list", "I can't find crisps on the shopping list."),
        ("no, the chips", "I can't find the chips on the shopping list."),
        ("no, I said turn on the lights", None),
        ("take crisps off the list", "I can't find crisps on the shopping list."),
        ("add them then", "Added crisps to the shopping list."),
        (
            "tick off the crisps and the rice",
            "Ticked off crisps. I can't find the rice on the shopping list.",
        ),
    )


async def test_taking_back_is_about_the_last_thing_done(talk: Talk) -> None:
    before = talk.ha.on()
    await talk.hold(
        ("add milk chocolate to the shopping list", "Added milk chocolate to the shopping list."),
        # Hearing what is there makes no difference to it.
        ("is milk chocolate on the list", "Yes, the shopping list says milk chocolate."),
        ("undo that", "Took milk chocolate off the shopping list."),
        ("undo that", "There's nothing to take back."),
        ("tick off the milk", "Ticked off milk."),
        ("put it back", "Put milk back on the shopping list."),
        # Nothing was taken off that could be put back.
        ("add rice to the list", "Added rice to the shopping list."),
        ("put it back", "There's nothing to take back."),
        ("undo that", "Took rice off the shopping list."),
        ("undo", "There's nothing to take back."),
    )
    assert talk.ha.on() == before


async def test_every_list_that_something_was_done_to_is_named(talk: Talk) -> None:
    lists = "the shopping list and the to-do list"
    before = talk.ha.on(), talk.ha.on(JOBS)
    await talk.hold(
        ("take the milk and the fence off", f"Took milk and paint the fence off {lists}."),
        ("undo that", f"Put milk and paint the fence back on {lists}."),
    )
    assert (sorted(talk.ha.on()), sorted(talk.ha.on(JOBS))) == tuple(map(sorted, before))


async def test_what_was_said_is_taken_back(talk: Talk) -> None:
    """Even where the list has it in words of its own."""
    talk.ha.lists[SHOP].writes = {"Two loaves of rye bread": "2 clove rye bread"}
    await talk.hold(
        (
            "add jam and two loaves of rye bread to the shopping list",
            "Added jam and two loaves of rye bread to the shopping list.",
        ),
        ("undo that", "Took jam and two loaves of rye bread off the shopping list."),
    )
    assert talk.ha.on() == ["Milk", "Free-range eggs", "2 pints of cream"]


# Whose list.


async def test_somebodys_own_list(talk: Talk) -> None:
    sam = HALL.model_copy(update={"person": SAM})
    said = HALL.model_copy(update={"person": SAM.model_copy(update={"source": "claimed"})})
    alex = HALL.model_copy(update={"person": ALEX})
    await talk.hold(
        (
            "what's on my list",
            "Your list has 2 things: "
            "tomorrow, book the dentist; and with no day set, buy a present for Alex.",
        ),
        ("add call the bank to my list", "Added call the bank to your list."),
        ("what's overdue", "Nothing on your list is overdue."),
        ("I've booked the dentist", "Ticked off book the dentist."),
        context=sam,
    )
    await talk.hold(
        (
            "what's on my to-do list",
            "Your list has 2 things: buy a present for Alex and call the bank.",
        ),
        context=said,
    )
    await talk.hold(
        ("what's on Sam's jobs", "That list is somebody's own."),
        ("tick off everything on Sam's jobs", "That list is somebody's own."),
        ("take call the bank off Sam's jobs", "That list is somebody's own."),
        ("clear Sam's jobs", "That list is somebody's own."),
        # But something may be put there for them.
        ("add buy flowers to Sam's jobs", "Added buy flowers to Sam's jobs."),
        # Without a list of their own, theirs is the home's.
        (
            "what do I have to do today",
            "The to-do list has 2 things for today: "
            "overdue, return the books; and today, ring the plumber.",
        ),
        context=alex,
    )
    assert talk.ha.on(SAMS) == ["Buy a present for Alex", "Call the bank", "Buy flowers"]


async def test_who_asks_is_asked(talk: Talk) -> None:
    outcome = await talk.outcome("what's on my list")
    assert outcome is not None
    assert (outcome.key, outcome.continue_conversation) == ("core.ask.person", True)
    # What everyone may hear needs no name.
    await talk.hold(
        (
            "what do we have to do today",
            "The to-do list has 2 things for today: "
            "overdue, return the books; and today, ring the plumber.",
        )
    )


async def test_each_room_has_its_own_conversation(talk: Talk) -> None:
    kitchen = at("kitchen")
    packed = "The packing list has 3 things: tent, sleeping bag and phone charger."
    await talk.hold(("what's on the packing list", packed))
    await talk.hold(
        ("add rice to the list", "Added rice to the shopping list."),
        context=kitchen,
    )
    await talk.hold(("add a map to the list", "Added a map to the packing list."))
    # What was done in another room is not taken back here.
    await talk.hold(("undo that", "Took rice off the shopping list."), context=kitchen)
    await talk.hold(("undo that", "Took map off the packing list."))
    # A chat is a place too.
    await talk.hold(("undo that", None), ("and jam", None), context=CHAT)


async def test_the_list_is_the_one_last_spoken_of(
    talk: Talk, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [1000.0]
    monkeypatch.setattr("seneschal.modules.skill_lists.asking.time.monotonic", lambda: clock[0])
    await talk.hold(
        ("add a map to the packing list", "Added a map to the packing list."),
        ("add a torch to the list", "Added a torch to the packing list."),
    )
    clock[0] += 61
    # What was done a minute ago stays.
    await talk.hold(("undo that", None), ("and a kettle", None), ("no, I said a kettle", None))
    clock[0] += 500
    await talk.hold(("add a kettle to the list", "Added a kettle to the packing list."))
    clock[0] += 601
    await talk.hold(("add bananas to the list", "Added bananas to the shopping list."))
