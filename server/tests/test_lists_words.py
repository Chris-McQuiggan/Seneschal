"""What people put on lists: how it is taken apart, written down, found again and said."""

from __future__ import annotations

import pytest

from seneschal.modules.skill_lists.things import Fit, Thing, Words, load

WORDS = load("en")
assert WORDS is not None
KNOWN: Words = WORDS

EACH: list[tuple[str, list[str]]] = [
    # Commas, "and", and what is said between two things.
    ("milk", ["milk"]),
    ("milk and eggs", ["milk", "eggs"]),
    ("milk, eggs and bread", ["milk", "eggs", "bread"]),
    ("milk, eggs, and bread", ["milk", "eggs", "bread"]),
    ("milk and eggs and bread", ["milk", "eggs", "bread"]),
    ("milk, some eggs, and also a loaf of bread", ["milk", "eggs", "a loaf of bread"]),
    ("milk plus eggs as well as bread", ["milk", "eggs", "bread"]),
    ("milk and then eggs", ["milk", "eggs"]),
    ("milk. Eggs. And bread.", ["milk", "Eggs", "bread"]),
    ("milk, milk and eggs", ["milk", "eggs"]),
    ("the milk, my tea and our bread", ["milk", "tea", "bread"]),
    # What is one thing with an "and" in it.
    ("salt and pepper", ["salt and pepper"]),
    ("Salt and Pepper", ["Salt and Pepper"]),
    ("fish and chips and peas", ["fish and chips", "peas"]),
    ("bread, salt and pepper and milk", ["bread", "salt and pepper", "milk"]),
    ("salt and vinegar crisps", ["salt and vinegar crisps"]),
    ("macaroni and cheese and milk", ["macaroni and cheese", "milk"]),
    ("black and white paint", ["black and white paint"]),
    ("a dustpan and brush", ["dustpan and brush"]),
    ("salt and pepper-mill", ["salt", "pepper-mill"]),
    # Amounts stay with what they are of, and an "and" within one is no other thing.
    ("two pints of milk", ["two pints of milk"]),
    ("a pint of milk and a dozen eggs", ["a pint of milk", "a dozen eggs"]),
    ("two and a half litres of milk", ["two and a half litres of milk"]),
    ("a hundred and five napkins and milk", ["a hundred and five napkins", "milk"]),
    ("1.5 kg of flour, 200g butter", ["1.5 kg of flour", "200g butter"]),
    ("a couple of onions and a few lemons", ["a couple of onions", "a few lemons"]),
    ("another loaf of bread", ["a loaf of bread"]),
    ("another cake", ["cake"]),
    ("six 400g tins of tomatoes", ["six 400g tins of tomatoes"]),
    # Small words around a thing.
    ("some milk please", ["milk"]),
    ("a cake", ["cake"]),
    ("an umbrella", ["umbrella"]),
    ("maybe some biscuits too", ["biscuits"]),
    ("milk as well", ["milk"]),
    # What describes the thing after it.
    ("red and white onions", ["red onions", "white onions"]),
    ("large and small envelopes", ["large envelopes", "small envelopes"]),
    ("fresh, frozen and tinned peas", ["fresh peas", "frozen peas", "tinned peas"]),
    ("red wine and white bread", ["red wine", "white bread"]),
    # That it is to be bought goes without saying.
    ("buy milk and get some eggs", ["milk", "eggs"]),
    ("pick up a prescription", ["prescription"]),
    # What it is for.
    ("batteries for the smoke alarm", ["batteries for the smoke alarm"]),
    ("milk for the cat and bread", ["milk for the cat", "bread"]),
    # Nothing at all.
    ("", []),
    ("some", []),
    (" , and ", []),
    ("the", []),
]


@pytest.mark.parametrize(("text", "things"), EACH)
def test_each_thing_is_one(text: str, things: list[str]) -> None:
    assert [thing.text for thing in KNOWN.each(text)] == things


def test_the_administrator_has_more_that_are_one() -> None:
    more = load("en", ("bubble and beets", "  Sam and Alex's  "))
    assert more is not None
    assert [t.text for t in more.each("bubble and beets and milk")] == ["bubble and beets", "milk"]
    assert [t.text for t in KNOWN.each("bubble and beets")] == ["bubble", "beets"]


TASKS: list[tuple[str, list[str]]] = [
    ("ring the plumber", ["ring the plumber"]),
    ("ring the plumber and book the dentist", ["ring the plumber", "book the dentist"]),
    (
        "ring the plumber, book the dentist and wash the car",
        ["ring the plumber", "book the dentist", "wash the car"],
    ),
    # One task, whatever stands on both sides of the "and".
    ("buy milk and eggs", ["buy milk and eggs"]),
    ("wash and iron the shirts", ["wash and iron the shirts"]),
    ("ring Sam and Alex", ["ring Sam and Alex"]),
    ("take the bins and the recycling out", ["take the bins and the recycling out"]),
    # What goes without saying.
    ("I need to ring the vet", ["ring the vet"]),
    ("we have to pay the rent and I must post it", ["pay the rent", "post it"]),
    ("to feed the cat", ["feed the cat"]),
    ("add feed the cat", ["feed the cat"]),
    ("please", []),
]


@pytest.mark.parametrize(("text", "tasks"), TASKS)
def test_a_task_goes_on_until_another_begins(text: str, tasks: list[str]) -> None:
    assert [task.text for task in KNOWN.tasks(text)] == tasks


FITS: list[tuple[str, str, Fit | None]] = [
    ("milk", "Milk", Fit.SAME),
    ("milk", "4 ½ cups milk", Fit.SAME),
    ("milk", "2 pints of milk", Fit.SAME),
    ("eggs", "Egg", Fit.SAME),
    ("tomato", "Tomatoes", Fit.SAME),
    ("cherry", "Cherries", Fit.SAME),
    ("washing-up liquid", "Washing up liquid", Fit.SAME),
    ("cheese cake", "Cheesecake", Fit.SAME),
    ("eggs", "Free-range eggs", Fit.KIND),
    ("milk", "Oat milk", Fit.KIND),
    ("milk", "Milk for the cat", Fit.KIND),
    ("apple", "Pineapple", None),
    ("loo roll", "Toilet paper", Fit.KIND),
    ("courgettes", "Zucchini", Fit.KIND),
    ("milk", "Milk chocolate", Fit.PART),
    ("plumber", "Ring the plumber", Fit.KIND),
    ("the car", "Wash the car on Friday", Fit.KIND),
    ("lasagna", "Lasagne", Fit.MISHEARD),
    ("milk", "Silk scarf", None),
    ("oat milk", "Milk", None),
    ("bread", "Butter", None),
    # A number at the start of a task is no amount.
    ("two letters to post", "Two letters to post", Fit.SAME),
]


@pytest.mark.parametrize(("said", "on", "fit"), FITS)
def test_how_well_a_thing_fits_what_was_said(said: str, on: str, fit: Fit | None) -> None:
    assert KNOWN.fit(KNOWN.thing(KNOWN.bare(said)), KNOWN.thing(on)) is fit


ENOUGH: list[tuple[str, str, bool]] = [
    ("milk", "Milk", True),
    ("eggs", "Free-range eggs", True),
    ("milk", "Semi-skimmed milk", True),
    ("bread", "Large sliced bread", True),
    ("loo roll", "Toilet paper", True),
    # Another thing, though of the same kind.
    ("milk", "Oat milk", False),
    ("onions", "Red onions", False),
    ("milk", "Milk for the cat", False),
    ("milk", "Milk chocolate", False),
    ("free-range eggs", "Eggs", False),
]


@pytest.mark.parametrize(("said", "on", "enough"), ENOUGH)
def test_what_is_there_already(said: str, on: str, enough: bool) -> None:
    assert KNOWN.is_enough(KNOWN.thing(said), KNOWN.thing(on)) is enough


@pytest.mark.parametrize(
    ("one", "other", "as_much"),
    [
        ("two pints of milk", "2 pints milk", True),
        ("a pint of milk", "1 pint of milk", True),
        ("a dozen eggs", "12 eggs", True),
        ("half a litre of milk", "½ litre milk", True),
        ("a hundred and five napkins", "105 napkins", True),
        ("two pints of milk", "3 pints of milk", False),
        ("two pints of milk", "milk", False),
        ("milk", "milk", True),
    ],
)
def test_the_same_amount_in_other_words(one: str, other: str, as_much: bool) -> None:
    assert KNOWN.thing(one).is_as_much(KNOWN.thing(other)) is as_much


@pytest.mark.parametrize(
    ("said", "written"),
    [
        ("milk", "Milk"),
        ("two pints of milk", "Two pints of milk"),
        ("iPhone charger", "iPhone charger"),
        ("e-reader", "E-reader"),
        ("élan", "Élan"),
        ("4 lemons", "4 lemons"),
        ("", ""),
    ],
)
def test_as_it_is_written_on_a_list(said: str, written: str) -> None:
    assert KNOWN.as_written(said) == written


@pytest.mark.parametrize(
    ("written", "said"),
    [
        ("Milk", "milk"),
        ("Free-range eggs", "free-range eggs"),
        ("4 ½ cups milk", "4 and a half cups milk"),
        ("250 g flour", "250 grams flour"),
        # Names keep their capital.
        ("Heinz ketchup", "Heinz ketchup"),
        ("Sam's present", "Sam's present"),
        ("English mustard", "English mustard"),
        ("iPhone charger", "iPhone charger"),
        ("BBQ sauce", "BBQ sauce"),
        ("Rice Krispies", "Rice Krispies"),
        # But what is done to somebody has none.
        ("Ring Sam", "ring Sam"),
        ("Milk for Sam", "milk for Sam"),
        ("", ""),
    ],
)
def test_as_it_is_said(written: str, said: str) -> None:
    assert KNOWN.as_said(written) == said


def test_a_lists_name_as_it_is_said() -> None:
    assert KNOWN.as_said("Mealie Weekly shop", title=True) == "Mealie Weekly shop"
    assert KNOWN.as_said("Camping with Sam", title=True) == "Camping with Sam"
    assert KNOWN.as_said("Packing", title=True) == "packing"


@pytest.mark.parametrize(
    ("said", "task"),
    [
        ("paid the rent", "pay the rent"),
        ("rung the plumber", "ring the plumber"),
        ("washed the car", "wash the car"),
        ("baked a cake", "bake a cake"),
        ("tidied the shed", "tidy the shed"),
        ("mopped the floor", "mop the floor"),
        ("posted the letters yesterday", "post the letters"),
        ("fed the cat this morning", "feed the cat"),
        ("done the washing", "do the washing"),
    ],
)
def test_what_somebody_has_done_is_a_task(said: str, task: str) -> None:
    assert KNOWN.is_past(said)
    on = KNOWN.thing(task)
    fits = [KNOWN.fit(way, on) for thing in KNOWN.each(said) for way in KNOWN.did(thing.text)]
    assert Fit.SAME in fits


@pytest.mark.parametrize("said", ["a cold", "the milk", "two cats", "no idea", "need of help"])
def test_what_somebody_has_is_no_deed(said: str) -> None:
    assert not KNOWN.is_past(said)


BUYABLE = ("bread", "a plumber", "washing up liquid", "two tickets for the zoo", "more milk")
OTHERS = (
    "help",
    "a doctor",
    "more light",
    "it",
    "you",
    "a minute",
    "some peace and quiet",
    "to talk about the budget",
    "a way to get to the station by nine",
    "hot water",
    "a hand with the shopping",
    "the wifi",
    "5",
)


@pytest.mark.parametrize("said", BUYABLE)
def test_what_somebody_needs_may_be_bought(said: str) -> None:
    assert KNOWN.may_be_bought(KNOWN.each(said))


@pytest.mark.parametrize("said", OTHERS)
def test_what_nobody_buys(said: str) -> None:
    assert not KNOWN.may_be_bought(KNOWN.each(said))


@pytest.mark.parametrize(
    ("said", "goods", "task"),
    [
        ("eggs", True, False),
        ("free-range eggs", True, False),
        ("washing powder", True, False),
        ("milk for the cat", True, False),
        ("tent pegs", True, False),
        ("a plumber", False, False),
        ("ring the plumber", False, True),
        ("book the dentist", False, True),
        ("paint brushes", True, False),
        ("book", True, False),
        ("call", False, False),
    ],
)
def test_goods_and_tasks(said: str, goods: bool, task: bool) -> None:
    [thing] = KNOWN.each(said)
    assert (KNOWN.is_goods(thing), KNOWN.is_task(thing)) == (goods, task)


@pytest.mark.parametrize(
    ("said", "tasks", "alone"),
    [
        ("eggs", False, True),
        ("two pints of milk and some eggs", False, True),
        ("extra virgin olive oil", False, True),
        ("boil the eggs", False, False),
        ("where is the milk", False, False),
        ("a plumber", False, False),
        ("eggs and a plumber", False, False),
        ("ring the plumber", False, False),
        ("ring the plumber", True, True),
        ("open the window", True, False),
        ("eggs", True, True),
        ("", True, False),
    ],
)
def test_what_may_be_said_alone_after_another(said: str, tasks: bool, alone: bool) -> None:
    assert KNOWN.is_said_alone(KNOWN.each(said), tasks=tasks) is alone


def test_the_article_that_was_said_is_said_back() -> None:
    things = KNOWN.each("a torch, an umbrella, some rope, buy a map and another tent")
    assert [(thing.article, thing.text) for thing in things] == [
        ("a", "torch"),
        ("an", "umbrella"),
        ("", "rope"),
        ("a", "map"),
        ("", "tent"),
    ]
    assert Thing("milk", "milk").article == ""


@pytest.mark.parametrize("language", ["en", "en-GB", "en_US", "EN"])
def test_english_wherever_it_is_spoken(language: str) -> None:
    assert load(language) is not None


def test_no_other_language() -> None:
    assert load("de") is None
