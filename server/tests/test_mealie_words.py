"""`core.skill.mealie`: recipes' names, amounts as they are read out, days, and what people may
say to it."""

from __future__ import annotations

import json
from importlib import resources

import pytest
from whenever import ZonedDateTime

from seneschal.modules.intent_templates import IntentTemplatesSettings, TemplateIntents
from seneschal.modules.skill_mealie import MealieSkill
from seneschal.modules.skill_mealie.kitchen import MEALS, Recipe, pick, plain, spoken, ways, words
from seneschal.modules.skill_mealie.when import ANSWERS, When
from tests.fakes.host import FakeHost
from tests.fakes.house import HALL

type Arguments = dict[str, object]

BOOK = (
    "Vegetable Lasagne",
    "Beef Lasagne",
    "Pancakes",
    "Pancakes with Lemon",
    "Chicken Pie",
    "Chicken & Leek Pie",
    "Tomato Soup",
    "Macaroni Cheese",
    "Lemon Cheesecake",
    "Cherry Pie",
    "Crème Brûlée",
    "Shepherd's Pie",
    "Salsa Verde",
    "Brown Bread",
    "Fried Eggs",
)
RECIPES = tuple(Recipe(name, name) for name in BOOK)


# Names.


@pytest.mark.parametrize(
    ("said", "meant"),
    [
        ("lasagne", ["Vegetable Lasagne", "Beef Lasagne"]),
        ("beef lasagne", ["Beef Lasagne"]),
        # One that is called just that is meant, whatever else has the word.
        ("pancakes", ["Pancakes"]),
        ("pancake", ["Pancakes"]),
        ("lemon pancakes", ["Pancakes with Lemon"]),
        ("the pancakes with some lemon", ["Pancakes with Lemon"]),
        # Other spellings, accents, small words, and one word written as two.
        ("lasagna", ["Vegetable Lasagne", "Beef Lasagne"]),
        ("macaroni and cheese", ["Macaroni Cheese"]),
        ("creme brulee", ["Crème Brûlée"]),
        ("shepherds pie", ["Shepherd's Pie"]),
        ("lemon cheese cake", ["Lemon Cheesecake"]),
        ("cherries pie", ["Cherry Pie"]),
        ("chicken and leeks pie", ["Chicken & Leek Pie"]),
        ("tomatoes soup", ["Tomato Soup"]),
        # All of what was said has to be there, and alike is not the same.
        ("chicken curry", []),
        ("salad", []),
        ("chicken soup", []),
        ("brownies", []),
        ("egg", ["Fried Eggs"]),
        ("pies", ["Chicken Pie", "Chicken & Leek Pie", "Cherry Pie", "Shepherd's Pie"]),
        ("pie", ["Chicken Pie", "Chicken & Leek Pie", "Cherry Pie", "Shepherd's Pie"]),
        ("gruel", []),
    ],
)
def test_the_recipes_a_name_means(said: str, meant: list[str]) -> None:
    assert [r.name for r in pick(words(plain(said)), RECIPES)] == meant


def test_a_name_without_what_is_not_part_of_it() -> None:
    assert plain("the lasagne recipe") == "lasagne"
    assert plain("for my chilli") == "chilli"
    assert plain("some of the recipes") == "of the"
    assert plain("The") == "The"
    assert words("The Best of the Best") == ("best", "best")
    assert words("the") == ("the",)  # rather than nothing
    assert words("…") == ()


def test_recipes_are_chosen_by_what_sets_them_apart() -> None:
    def said(*names: str, asked: str) -> dict[str, str]:
        return ways([Recipe(name, name) for name in names], asked)

    lasagnes = said("Vegetable Lasagne", "Beef Lasagne", asked="lasagna")
    assert lasagnes == {
        "vegetable": "Vegetable Lasagne",
        "beef": "Beef Lasagne",
        "Vegetable Lasagne": "Vegetable Lasagne",
        "Beef Lasagne": "Beef Lasagne",
    }
    # Not by what two of them share, nor by nothing.
    pancakes = said("Pancakes", "Lemon Pancakes", "Pancakes with Lemon", asked="pancakes")
    assert set(pancakes) == {"Pancakes", "Lemon Pancakes", "Pancakes with Lemon"}


# Amounts.


@pytest.mark.parametrize(
    ("written", "said"),
    [
        ("½ cup flour", "half a cup flour"),
        ("½ onion", "half an onion"),
        ("1/2 of the dough", "half of the dough"),
        ("1½ cups flour", "1 and a half cups flour"),
        ("1 ¹/₂ tbsp olive oil", "1 and a half tablespoons olive oil"),
        ("¹/₄ teaspoon salt", "a quarter of a teaspoon salt"),
        ("¾ cup sugar", "three quarters of a cup sugar"),
        ("2 ²/₃ cups oats", "2 and two thirds cups oats"),
        ("½ cups milk", "half cups milk"),
        ("3/8 inch dice", "3/8 inch dice"),
        ("¼ inch slices", "a quarter inch slices"),
        ("200g flour", "200 grams flour"),
        ("1 kg potatoes", "1 kilogram potatoes"),
        ("0.5 l milk", "0.5 litre milk"),
        ("1.5 L stock", "1.5 litres stock"),
        ("4 fl oz cream", "4 fluid ounces cream"),
        ("1 tbsp. sugar", "1 tablespoon sugar"),
        ("1/2 lb butter", "half a pound butter"),
        ("400g tin tomatoes", "400 gram tin tomatoes"),
        ("1 (400g) tin beans", "1 (400 gram) tin beans"),
        ("2 x 400g tins tomatoes", "two 400 gram tins tomatoes"),
        ("5cm piece ginger", "5 centimetre piece ginger"),
        ("1-2 tsp chilli", "1 to 2 teaspoons chilli"),
        ("3\u20134 cloves garlic", "3 to 4 cloves garlic"),
        ("400g/14oz chicken", "400 grams or 14 ounces chicken"),
        ("a 9in tin", "a 9in tin"),
        ("  salt   to taste ", "salt to taste"),
        ("12 lasagne sheets", "12 lasagne sheets"),
    ],
)
def test_ingredients_are_read_out_in_words(written: str, said: str) -> None:
    assert spoken(written) == said


# Days.


def july(day: int, hour: int = 12) -> ZonedDateTime:
    """The 1st of July 2026 is a Wednesday."""
    return ZonedDateTime(2026, 7, day, hour, tz="Europe/London")


@pytest.mark.parametrize(
    ("said", "now", "first", "last"),
    [
        (None, 1, "2026-07-01", None),
        ("today", 1, "2026-07-01", None),
        ("tomorrow", 1, "2026-07-02", None),
        ("day-after", 1, "2026-07-03", None),
        ("wednesday", 1, "2026-07-01", None),
        ("friday", 1, "2026-07-03", None),
        ("tuesday", 1, "2026-07-07", None),
        ("next-monday", 1, "2026-07-06", None),
        ("next-friday", 1, "2026-07-10", None),
        ("week", 1, "2026-07-01", "2026-07-07"),
        ("days", 1, "2026-07-01", "2026-07-04"),
        ("weekend", 1, "2026-07-04", "2026-07-05"),
        ("next-week", 1, "2026-07-06", "2026-07-12"),
        # On a Saturday and a Sunday.
        ("weekend", 4, "2026-07-04", "2026-07-05"),
        ("weekend", 5, "2026-07-05", "2026-07-05"),
        ("week", 5, "2026-07-05", "2026-07-11"),
        ("next-week", 5, "2026-07-06", "2026-07-12"),
        ("next-monday", 5, "2026-07-06", None),
        ("nonsense", 1, "2026-07-01", None),
    ],
)
def test_the_days_meant(said: str | None, now: int, first: str, last: str | None) -> None:
    when = When.said(said, None, july(now))
    assert (when.first.format_iso(), when.last.format_iso()) == (first, last or first)
    assert when.meal is None
    assert (when.span is not None) == (said in ("week", "days", "weekend", "next-week"))


def test_a_meal_whose_hour_is_over_is_tomorrows() -> None:
    def day(meal: str | None, hour: int, said: str | None = None) -> int:
        return When.said(said, meal, july(1, hour)).first.day

    assert (day("breakfast", 10), day("breakfast", 11)) == (1, 2)
    assert (day("lunch", 14), day("lunch", 15)) == (1, 2)
    assert (day("dinner", 21), day("dinner", 22)) == (1, 2)
    # Only when no day was said, and for a meal that has an hour.
    assert day("breakfast", 23, "today") == 1
    assert day("dessert", 23) == day(None, 23) == 1


def test_an_evenings_meal_is_dinner() -> None:
    assert When.said("friday/night", None, july(1)).meal == "dinner"
    assert When.said("friday/night", "dessert", july(1)).meal == "dessert"
    assert When.said("friday/lunch", None, july(1)).meal == "lunch"
    assert When.said("friday", "elevenses", july(1)).meal is None


def test_answers_to_for_which_day() -> None:
    assert len(ANSWERS) <= 5000  # the most an answer may choose from
    for said, value in (
        ("friday", "friday"),
        ("for tomorrow", "tomorrow"),
        ("tonight", "today/night"),
        ("the day after tomorrow", "day-after"),
        ("next monday", "next-monday"),
        ("lunch on friday", "friday/lunch"),
        ("friday for lunch", "friday/lunch"),
        ("tea tomorrow", "tomorrow/dinner"),
    ):
        assert ANSWERS[said] == value
    for value in set(ANSWERS.values()):
        when = When.said(value, None, july(1))
        assert when.first == when.last
        assert when.meal in (None, *MEALS)
        assert value.startswith(("today", "wednesday")) or when.first.day > 1


# Sentences.


@pytest.fixture(scope="module")
def recognizer() -> TemplateIntents:
    file = resources.files("seneschal.modules.skill_mealie") / "sentences" / "en.json"
    r = TemplateIntents(FakeHost(), IntentTemplatesSettings())
    sources = {
        "mealie": {"en": file.read_text(encoding="utf-8")},
        "core": {"en": json.dumps({"lists": {"area": {"values": [{"in": "hall", "out": "h"}]}}})},
    }
    assert r.load_sentences(sources, {t.id: t for t in MealieSkill.manifest().tools}) == ()
    return r


def understood(recognizer: TemplateIntents, said: str) -> list[tuple[str, Arguments]]:
    return [
        (m.tool_id.removeprefix("core."), dict(m.arguments))
        for m in recognizer.recognize(said, HALL.model_copy(update={"text": said}))
    ]


@pytest.mark.parametrize(
    ("said", "arguments"),
    [
        ("What's for dinner?", {"meal": "dinner"}),
        ("what's for tea tonight", {"meal": "dinner", "day": "today/night"}),
        ("what's for lunch tomorrow?", {"meal": "lunch", "day": "tomorrow"}),
        ("what is for pudding on Friday", {"meal": "dessert", "day": "friday"}),
        ("what's for dinner next friday", {"meal": "dinner", "day": "next-friday"}),
        ("what's tomorrow's dinner", {"meal": "dinner", "day": "tomorrow"}),
        ("what are we having for dinner", {"meal": "dinner"}),
        ("what are we having on friday for dinner", {"meal": "dinner", "day": "friday"}),
        ("What are we eating on Friday?", {"day": "friday"}),
        ("what am I cooking tomorrow night", {"day": "tomorrow/night"}),
        ("what's cooking", {}),
        ("what's on the menu this evening", {"day": "today/night"}),
        ("what's the meal plan for next week", {"day": "next-week"}),
        ("read me the meal plan", {}),
        ("what are we eating this week", {"day": "week"}),
        ("what's on the menu at the weekend", {"day": "weekend"}),
        ("what are we eating over the next few days", {"day": "days"}),
        ("is there anything planned for lunch tomorrow", {"meal": "lunch", "day": "tomorrow"}),
    ],
)
def test_what_is_planned(recognizer: TemplateIntents, said: str, arguments: Arguments) -> None:
    assert understood(recognizer, said) == [("meals.planned", arguments)]


@pytest.mark.parametrize(
    ("said", "arguments"),
    [
        ("Plan the lasagne for Friday", {"recipe": "the lasagne", "day": "friday"}),
        ("add pancakes to the meal plan", {"recipe": "pancakes"}),
        ("plan pancakes for lunch", {"recipe": "pancakes", "meal": "lunch"}),
        (
            "can you plan pancakes for tomorrow's breakfast",
            {"recipe": "pancakes", "meal": "breakfast", "day": "tomorrow"},
        ),
        (
            "put fish and chips on the menu for friday",
            {"recipe": "fish and chips", "day": "friday"},
        ),
        (
            "let's have pizza for dinner on Friday",
            {"recipe": "pizza", "meal": "dinner", "day": "friday"},
        ),
        ("we're having tomato soup for lunch", {"recipe": "tomato soup", "meal": "lunch"}),
        ("plan macaroni for next monday", {"recipe": "macaroni", "day": "next-monday"}),
        ("plan it for friday please", {"recipe": "it", "day": "friday"}),
    ],
)
def test_planning(recognizer: TemplateIntents, said: str, arguments: Arguments) -> None:
    assert understood(recognizer, said) == [("meals.plan", arguments)]


@pytest.mark.parametrize(
    ("said", "arguments"),
    [
        ("Do we have a recipe for lasagne?", {"recipe": "lasagne"}),
        ("find me a lasagne recipe", {"recipe": "lasagne"}),
        ("what soup recipes do we have", {"recipe": "soup"}),
        ("search the recipe book for curry", {"recipe": "curry"}),
        ("what can I make with chicken and leeks", {"ingredient": "chicken and leeks"}),
        ("do we have any recipes with basil", {"ingredient": "basil"}),
        ("find me something to cook with eggs", {"ingredient": "eggs"}),
        ("what recipes use mince", {"ingredient": "mince"}),
    ],
)
def test_finding(recognizer: TemplateIntents, said: str, arguments: Arguments) -> None:
    assert understood(recognizer, said) == [("recipes.find", arguments)]


@pytest.mark.parametrize(
    ("said", "arguments"),
    [
        ("What do I need for the lasagne?", {"recipe": "the lasagne"}),
        ("what do we need to buy to make pancakes", {"recipe": "pancakes"}),
        ("what are the ingredients for carrot cake", {"recipe": "carrot cake"}),
        ("what goes into the lasagne", {"recipe": "the lasagne"}),
        ("what's in the tomato soup", {"recipe": "the tomato soup", "maybe": "yes"}),
        ("what do I need for dinner tonight", {"meal": "dinner", "day": "today/night"}),
        ("what do we need for friday's lunch", {"meal": "lunch", "day": "friday"}),
        ("what are the ingredients", {}),
        ("what do we need", {"recipe": "it"}),
    ],
)
def test_ingredients(recognizer: TemplateIntents, said: str, arguments: Arguments) -> None:
    assert understood(recognizer, said)[0] == ("recipes.ingredients", arguments)


@pytest.mark.parametrize(
    ("said", "arguments"),
    [
        ("Add the ingredients for lasagne to the shopping list", {"recipe": "lasagne"}),
        ("add the lasagne ingredients to my shopping list", {"recipe": "lasagne"}),
        (
            "please put everything we need for pancakes on the shopping list",
            {"recipe": "pancakes"},
        ),
        ("make me a shopping list for the lasagne", {"recipe": "the lasagne"}),
        ("add the ingredients to the shopping list", {}),
        ("add them to the shopping list", {"recipe": "it"}),
        (
            "add everything I need for dinner tomorrow to the shopping list",
            {"meal": "dinner", "day": "tomorrow"},
        ),
        ("make a shopping list for this week", {"day": "week"}),
        ("put everything for next week's meals on the list", {"day": "next-week"}),
        # A question is not yet a request.
        ("what do we need to buy for this week", {"day": "week", "first": "ask"}),
        ("what food do we need for the weekend", {"day": "weekend", "first": "ask"}),
    ],
)
def test_the_shopping_list(recognizer: TemplateIntents, said: str, arguments: Arguments) -> None:
    assert understood(recognizer, said)[0] == ("recipes.add_to_list", arguments)


@pytest.mark.parametrize(
    "said",
    [
        "add milk to the shopping list",
        "add flour and eggs to my shopping list",
        "what's on the shopping list",
        "what time is it",
        "what do we have on tomorrow",
        "is there anything on tonight",
        "open the pancake recipe",
        "we're having guests for dinner on friday",
        "we are having some friends for lunch",
        "have a nice day",
        "play dinner jazz",
    ],
)
def test_what_is_left_to_others(recognizer: TemplateIntents, said: str) -> None:
    assert understood(recognizer, said) == []
