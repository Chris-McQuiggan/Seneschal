"""`core.skill.mealie`: meals and recipes from Mealie through Home Assistant. What people may say
to it is in `test_mealie_words.py`."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from whenever import Instant

from seneschal.api import (
    DECLINED,
    AgendaFact,
    AgendaItem,
    Ask,
    CountFact,
    DateFact,
    HomeAssistantError,
    HomeAssistantUnavailable,
    ListFact,
    Outcome,
    RequestContext,
    TextFact,
)
from seneschal.modules import skill_mealie as mealie
from seneschal.modules.intent_templates import TemplateIntents
from seneschal.modules.skill_mealie import MealieSettings, MealieSkill, kitchen
from tests.fakes.host import FakeHa, FakeHost
from tests.fakes.house import CHAT, HALL, Places, Speaking, at, settle
from tests.test_admin_api import Api

#: Seven on a Wednesday evening; already Thursday in Auckland.
NOW = Instant.from_utc(2026, 7, 1, 18, 0)
HERE = HALL.model_copy(update={"timezone": "Europe/London"})
SHOP, DIY = "todo.supermarket", "todo.hardware"


def t(value: str) -> TextFact:
    return TextFact(value=value)


def names(*items: str) -> ListFact:
    return ListFact(items=items)


def agenda(*items: tuple[int, str, str | None]) -> AgendaFact:
    """Meals of July: the day, what there is, and what it is for."""
    return AgendaFact(
        items=tuple(AgendaItem(iso=f"2026-07-{d:02}", name=n, slot=s) for d, n, s in items)
    )


def line(display: str, food: str | None = None, **more: object) -> dict[str, Any]:
    """An ingredient, as Home Assistant gives it."""
    return {
        "quantity": None,
        "note": "",
        "title": None,
        "display": display,
        "unit": None,
        "food": {"food_id": food, "name": food} if food else None,
        **more,
    }


class MealieHouse(FakeHa):
    """Home Assistant with Mealie, which searches as the real one does."""

    def __init__(self) -> None:
        super().__init__()
        #: Mealie's entities, to their config entries and names.
        self.entities = {
            "calendar.mealie_dinner": ("one", "Dinner"),
            SHOP: ("one", "Supermarket"),
        }
        self.meals: list[dict[str, Any]] = []
        self.recipes = {
            "r1": "Vegetable Lasagne",
            "r2": "Beef Lasagne",
            "r3": "Garlic Bread",
            "r4": "Pancakes",
            "r5": "Pancakes with Lemon",
            "r6": "Chicken Pie",
        }
        #: Descriptions, which its search looks at too.
        self.about = {"r3": "Goes with lasagne and leeks"}
        self.lines: dict[str, list[dict[str, Any]]] = {
            "r1": [
                line("12 lasagne sheets", "sheets", quantity=12, note="dried"),
                line("salt to taste"),
            ],
            "r3": [
                line("1 ¹/₂ cups milk", "milk", quantity=1.5, unit={"unit_id": "cup"}),
                line("a loaf", note="a loaf"),
                line("", title="For the top"),
            ],
            "r4": [line("2 eggs", "egg", quantity=2)],
            "r5": [line("3 eggs", "egg", quantity=3), line("1 lemon", "lemon", quantity=1)],
            "r6": [line("a chicken"), line("2 leeks")],
        }
        self.fail: dict[str, Exception] = {}
        #: Actions that do not answer until this is set, once so many ingredients are on the list.
        self.hold: asyncio.Event | None = None
        self.hold_after = 0
        #: Recipes that are never read.
        self.stuck: set[str] = set()

    def plan(self, day: int, kind: str, what: str) -> None:
        """Put a recipe, or else a note, on the plan of a day in July."""
        recipe = {"recipe_id": what, "name": self.recipes[what]} if what in self.recipes else None
        self.meals.append(
            {
                "mealplan_date": f"2026-07-{day:02}",
                "entry_type": kind,
                "title": None if recipe else what,
                "description": None,
                "recipe": recipe,
            }
        )

    def _search(self, terms: str | None, limit: int) -> list[dict[str, str]]:
        """Recipes with any of the words, or with longer ones that hold them, but not in the foods
        of their ingredients; those with all of it in their name first."""

        def told(recipe: str) -> str:
            lines = self.lines.get(recipe, [])
            written = (i["note"] if i["food"] else i["display"] for i in lines)
            return " ".join((self.recipes[recipe], self.about.get(recipe, ""), *written))

        wanted = (terms or "").casefold()
        found = [
            {"recipe_id": i, "name": name}
            for i, name in self.recipes.items()
            if terms is None or any(w in told(i).casefold() for w in wanted.split())
        ]
        return sorted(found, key=lambda r: wanted not in r["name"].casefold())[:limit]

    async def command(self, type_: str, **payload: object) -> object:
        await super().command(type_, **payload)
        p: dict[str, Any] = payload
        if type_ == "config/entity_registry/list_for_display":
            rows = [{"ei": e, "pl": "mealie"} for e in self.entities]
            return {"entities": [*rows, {"ei": "todo.other", "pl": "local_todo"}]}
        if type_ == "config/entity_registry/get_entries":
            return {
                e: {"config_entry_id": self.entities[e][0], "original_name": self.entities[e][1]}
                for e in p["entity_ids"]
            }
        assert (type_, p["domain"]) == ("call_service", "mealie")
        if (err := self.fail.get(p["service"])) is not None:
            raise err
        data = p["service_data"]
        match p["service"]:
            case "get_mealplan":
                assert p["return_response"]
                days = (data["start_date"], data["end_date"])
                meals = [m for m in self.meals if days[0] <= m["mealplan_date"] <= days[1]]
                return {"response": {"mealplan": meals}}
            case "get_recipes":
                found = self._search(data.get("search_terms"), data["result_limit"])
                return {"response": {"recipes": {"items": found}}}
            case "get_recipe":
                if data["recipe_id"] in self.stuck:
                    await asyncio.sleep(60)
                lines = self.lines.get(data["recipe_id"], [])
                return {"response": {"recipe": {"ingredients": lines}}}
            case "add_ingredient":
                if self.hold and len(self.asked("add_ingredient")) > self.hold_after:
                    await self.hold.wait()
                    if (err := self.fail.get("add_ingredient")) is not None:
                        raise err
                return None
            case _:
                return {"response": {}}

    def asked(self, service: str) -> list[dict[str, Any]]:
        """What was sent with one of Mealie's actions, and to which list."""
        found: list[dict[str, Any]] = []
        for type_, payload in self.sent:
            p: dict[str, Any] = payload
            if type_ == "call_service" and p["service"] == service:
                on = {"on": p["target"]["entity_id"]} if "target" in p else {}
                found.append({**on, **p["service_data"]})
        return found

    @property
    def services(self) -> list[object]:
        return [p["service"] for kind, p in self.sent if kind == "call_service"]


class House:
    def __init__(self, ha: MealieHouse | None = None, **settings: Any) -> None:
        self.ha = ha or MealieHouse()
        self.host = FakeHost()
        self.speaking = Speaking()
        self.host.ha = self.ha
        self.host.where = Places()
        self.host.speaking = self.speaking
        self.skill = MealieSkill(self.host, MealieSettings(**settings))

    async def run(self, tool: str, context: RequestContext = HERE, /, **arguments: str) -> Outcome:
        return await self.skill.run(f"core.{tool}", arguments, context)

    async def answer(self, tool: str, said: str, /, **arguments: str) -> Outcome:
        """Ask for something, and answer the question that comes back, as the core does."""
        asked = question(await self.run(tool, **arguments))
        value = asked.yes if said == "yes" else said if asked.words else asked.choices[said]
        assert value is not None
        return await self.run(tool, **{**arguments, asked.argument: value})


def question(outcome: Outcome) -> Ask:
    assert outcome.ask is not None, outcome.key
    return outcome.ask


@pytest.fixture
async def house(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[House]:
    monkeypatch.setattr(MealieSkill, "_now", lambda _self: NOW)  # pyright: ignore[reportUnknownLambdaType, reportUnknownArgumentType]
    house = House()
    await house.skill.start()
    await asyncio.sleep(0)
    house.ha.sent.clear()
    yield house
    await house.skill.stop()


async def until(done: Callable[[], object]) -> None:
    async with asyncio.timeout(5):
        while not done():  # noqa: ASYNC110
            await asyncio.sleep(0)


# The meal plan.


async def test_what_is_planned_for_a_meal(house: House) -> None:
    outcome = await house.run("meals.planned", meal="dinner")
    assert (outcome.key, outcome.facts) == ("core.meals.nothing_planned", {"meal": t("dinner")})
    house.ha.plan(1, "dessert", "r4")
    house.ha.plan(1, "side", "r3")
    house.ha.plan(1, "dinner", "r1")
    house.ha.plan(1, "lunch", "Leftovers")
    house.ha.plan(1, "breakfast", "")  # nothing to say
    house.ha.plan(2, "dinner", "r6")
    outcome = await house.run("meals.planned", meal="dinner")
    # A side and a dessert come with it, and only what is not dinner says what it is for.
    assert (outcome.key, outcome.facts) == (
        "core.meals.planned",
        {
            "meals": agenda(
                (1, "Vegetable Lasagne", None),
                (1, "Garlic Bread", None),
                (1, "Pancakes", "dessert"),
            ),
            "meal": t("dinner"),
        },
    )
    assert house.ha.asked("get_mealplan")[-1] == {
        "config_entry_id": "one",
        "start_date": "2026-07-01",
        "end_date": "2026-07-01",
    }
    outcome = await house.run("meals.planned", meal="dessert")
    assert outcome.facts["meals"] == agenda((1, "Pancakes", None))
    outcome = await house.run("meals.planned")
    assert outcome.facts == {
        "meals": agenda(
            (1, "Leftovers", "lunch"),
            (1, "Vegetable Lasagne", "dinner"),
            (1, "Garlic Bread", "dinner"),
            (1, "Pancakes", "dessert"),
        )
    }


async def test_a_side_without_a_dinner_is_the_lunchs(house: House) -> None:
    house.ha.plan(3, "side", "r3")
    house.ha.plan(3, "lunch", "r6")
    outcome = await house.run("meals.planned", meal="lunch", day="friday")
    assert outcome.facts == {
        "meals": agenda((3, "Chicken Pie", None), (3, "Garlic Bread", None)),
        "meal": t("lunch"),
        "date": DateFact(iso="2026-07-03"),
    }
    outcome = await house.run("meals.planned", meal="dinner", day="friday")
    assert outcome.key == "core.meals.nothing_planned"


async def test_what_is_planned_for_several_days(house: House) -> None:
    house.ha.plan(4, "dinner", "r4")
    house.ha.plan(1, "dinner", "r1")
    house.ha.plan(4, "lunch", "Leftovers")
    house.ha.plan(9, "dinner", "r6")
    outcome = await house.run("meals.planned", day="week")
    # A dinner is a day's meal unless there is another.
    assert (outcome.key, outcome.facts) == (
        "core.meals.ahead",
        {
            "meals": agenda(
                (1, "Vegetable Lasagne", None),
                (4, "Leftovers", "lunch"),
                (4, "Pancakes", "dinner"),
            ),
            "span": t("week"),
        },
    )
    outcome = await house.run("meals.planned", day="week", meal="dinner")
    assert outcome.facts == {
        "meals": agenda((1, "Vegetable Lasagne", None), (4, "Pancakes", None)),
        "span": t("week"),
        "meal": t("dinner"),
    }
    outcome = await house.run("meals.planned", day="next-week")
    assert outcome.facts["meals"] == agenda((9, "Chicken Pie", None))
    outcome = await house.run("meals.planned", day="next-week", meal="lunch")
    assert (outcome.key, outcome.facts) == (
        "core.meals.nothing_ahead",
        {"span": t("next week"), "meal": t("lunch")},
    )


@pytest.mark.parametrize(
    ("day", "zone", "date"),
    [
        ("today", "Europe/London", "2026-07-01"),
        ("today", "Pacific/Auckland", "2026-07-02"),
        ("today", "Not/AZone", "2026-07-01"),
        ("monday/night", "Pacific/Auckland", "2026-07-06"),
    ],
)
async def test_days_are_the_households(house: House, day: str, zone: str, date: str) -> None:
    context = HERE.model_copy(update={"timezone": zone})
    await house.run("meals.planned", context, day=day)
    assert house.ha.asked("get_mealplan")[-1]["start_date"] == date


async def test_a_meal_that_is_over_is_tomorrows(house: House) -> None:
    outcome = await house.run("meals.planned", meal="lunch")
    assert outcome.facts == {"meal": t("lunch"), "date": DateFact(iso="2026-07-02")}
    outcome = await house.run("meals.planned", meal="lunch", day="today")
    assert outcome.facts == {"meal": t("lunch")}


async def test_planning_a_meal(house: House) -> None:
    house.ha.plan(3, "lunch", "Leftovers")
    outcome = await house.run("meals.plan", recipe="the garlic bread recipe", day="friday")
    assert (outcome.key, outcome.facts) == (
        "core.meals.added",
        {"recipe": t("Garlic Bread"), "meal": t("dinner"), "date": DateFact(iso="2026-07-03")},
    )
    assert house.ha.services == ["get_recipes", "get_mealplan", "set_mealplan"]
    assert house.ha.asked("set_mealplan") == [
        {
            "config_entry_id": "one",
            "date": "2026-07-03",
            "entry_type": "dinner",
            "recipe_id": "r3",
        }
    ]
    # It goes beside what is there, which is said; and never twice.
    outcome = await house.run("meals.plan", recipe="garlic bread", day="friday", meal="lunch")
    assert outcome.facts["beside"] == names("Leftovers")
    house.ha.plan(1, "dinner", "r3")
    outcome = await house.run("meals.plan", recipe="garlic bread", meal="dinner")
    assert (outcome.key, outcome.facts) == (
        "core.meals.already",
        {"recipe": t("Garlic Bread"), "meal": t("dinner")},
    )
    assert len(house.ha.asked("set_mealplan")) == 2


async def test_without_a_day_or_a_meal_the_day_is_asked_for(house: House) -> None:
    outcome = await house.run("meals.plan", recipe="garlic bread")
    assert (outcome.key, outcome.facts) == (
        "core.meals.which_day",
        {"recipe": t("Garlic Bread")},
    )
    assert house.ha.asked("set_mealplan") == []
    outcome = await house.answer("meals.plan", "for friday", recipe="garlic bread")
    assert outcome.facts["date"] == DateFact(iso="2026-07-03")
    outcome = await house.answer("meals.plan", "lunch on friday", recipe="garlic bread")
    assert outcome.facts["meal"] == t("lunch")
    assert house.ha.asked("set_mealplan")[-1]["entry_type"] == "lunch"


async def test_a_meal_without_a_recipe_is_written_down_when_that_is_meant(house: House) -> None:
    said = {"recipe": "fish and chips", "day": "friday"}
    outcome = await house.run("meals.plan", **said)
    assert (outcome.key, outcome.facts) == (
        "core.meals.no_recipe",
        {"recipe": t("fish and chips")},
    )
    assert house.ha.asked("set_mealplan") == []
    outcome = await house.answer("meals.plan", "yes", **said)
    assert (outcome.key, outcome.facts["recipe"]) == ("core.meals.added", t("Fish and chips"))
    [planned] = house.ha.asked("set_mealplan")
    assert planned["note_title"] == "Fish and chips"
    assert "recipe_id" not in planned
    # Another that is like it may be the answer.
    said["recipe"] = "chicken curry"
    outcome = await house.run("meals.plan", **said)
    assert outcome.facts == {"recipe": t("chicken curry"), "like": names("Chicken Pie")}
    outcome = await house.answer("meals.plan", "Chicken Pie", **said)
    assert outcome.facts["recipe"] == t("Chicken Pie")
    assert house.ha.asked("set_mealplan")[-1]["recipe_id"] == "r6"
    # What several share is no help.
    house.ha.recipes |= {str(n): f"Chicken Number {n}" for n in range(3)}
    outcome = await house.run("meals.plan", **said)
    assert outcome.facts == {"recipe": t("chicken curry")}


# Which recipe.


async def test_which_of_several_recipes(house: House) -> None:
    outcome = await house.run("meals.plan", recipe="the lasagne", day="friday")
    # Garlic bread only mentions it.
    assert (outcome.key, outcome.facts) == (
        "core.recipes.which",
        {"recipes": names("Vegetable Lasagne", "Beef Lasagne")},
    )
    assert question(outcome).choices == {
        "vegetable": "r1",
        "beef": "r2",
        "Vegetable Lasagne": "r1",
        "Beef Lasagne": "r2",
    }
    assert house.ha.asked("set_mealplan") == []
    outcome = await house.answer("meals.plan", "beef", recipe="the lasagne", day="friday")
    assert outcome.facts["recipe"] == t("Beef Lasagne")
    # The one that is called just that needs no question.
    outcome = await house.run("meals.plan", recipe="pancakes", day="friday")
    assert outcome.facts["recipe"] == t("Pancakes")
    # Two of one name cannot be told apart by asking.
    house.ha.recipes = {"a": "Soup of the Day", "b": "Soup of the Day"}
    assert (await house.run("meals.plan", recipe="soup", day="friday")).key == "core.meals.added"


async def test_a_name_that_no_recipe_has(house: House) -> None:
    outcome = await house.run("recipes.ingredients", recipe="chicken curry")
    assert (outcome.key, outcome.facts) == (
        "core.recipes.similar",
        {"recipe": t("chicken curry"), "recipes": names("Chicken Pie")},
    )
    outcome = await house.answer("recipes.ingredients", "yes", recipe="chicken curry")
    assert outcome.facts["ingredients"] == names("a chicken", "2 leeks")
    # Of several there is no "yes".
    house.ha.recipes["r7"] = "Chicken Soup"
    asked = question(await house.run("recipes.ingredients", recipe="chicken curry"))
    assert (asked.yes, asked.choices["soup"]) == (None, "r7")
    # Nothing like it; and what only answers lets others answer.
    for tool, passed_on in (
        ("recipes.find", True),
        ("recipes.ingredients", True),
        ("recipes.add_to_list", False),
    ):
        outcome = await house.run(tool, recipe="the gruel")
        assert (outcome.key, outcome.facts) == ("core.recipes.not_found", {"recipe": t("gruel")})
        assert outcome.yields is passed_on
    # Deleted since the question.
    outcome = await house.run("recipes.ingredients", recipe="chicken curry", chosen="gone")
    assert outcome.key == "core.recipes.not_found"
    house.ha.fail["get_recipe"] = HomeAssistantError("validation", "", "recipe_not_found")
    outcome = await house.run("recipes.ingredients", recipe="garlic bread")
    assert (outcome.key, outcome.facts) == (
        "core.recipes.not_found",
        {"recipe": t("garlic bread")},
    )
    assert house.skill.health().state == "ok"


async def test_finding_recipes_by_name(house: House) -> None:
    outcome = await house.run("recipes.find", recipe="lasagna")  # not Mealie's spelling
    assert (outcome.key, outcome.facts) == (
        "core.recipes.found",
        {"recipes": names("Vegetable Lasagne", "Beef Lasagne")},
    )
    house.ha.recipes = {str(n): f"Soup {n}" for n in range(60)}
    outcome = await house.run("recipes.find", recipe="soup")
    assert outcome.facts == {
        "recipes": names("Soup 0", "Soup 1", "Soup 2"),
        "more": CountFact(value=47),
    }
    asked = question(await house.run("recipes.ingredients", recipe="soup"))
    assert len(set(asked.choices.values())) == 50
    outcome = await house.run("recipes.find", recipe="onion soup")
    assert (outcome.key, outcome.facts) == ("core.recipes.not_found", {"recipe": t("onion soup")})
    assert (await house.run("recipes.find", recipe="…")).key == "core.recipes.not_found"
    house.ha.fail["get_recipes"] = HomeAssistantError("validation", "", "no_recipes_found")
    assert (await house.run("recipes.find", recipe="soup")).key == "core.recipes.not_found"
    assert house.skill.health().state == "ok"


async def test_finding_recipes_by_what_is_in_them(
    house: House, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def using(things: str) -> list[str]:
        outcome = await house.run("recipes.find", ingredient=things)
        if outcome.key == "core.recipes.not_found":
            return []
        found = outcome.facts["recipes"]
        assert isinstance(found, ListFact)
        return list(found.items)

    # The garlic bread only goes with leeks, and lasagne.
    assert await using("chicken and leeks") == await using("a leek") == ["Chicken Pie"]
    assert await using("lasagne") == ["Vegetable Lasagne", "Beef Lasagne"]
    # The search looks at no foods, and finds words in others; what was heard may be misspelt.
    assert await using("eggs and lemons") == ["Pancakes with Lemon"]
    assert await using("eggs") == ["Pancakes", "Pancakes with Lemon"]
    house.ha.recipes["r7"] = "Licorice"
    house.ha.lines["r7"] = [line("some yogurt")]
    assert await using("rice") == []
    assert await using("yoghurt") == ["Licorice"]
    assert await using("…") == []
    # What cannot be read, or not in time, is taken at the search's word.
    monkeypatch.setattr(kitchen, "READ_WITHIN_S", 0.05)
    house.ha.stuck = {"r4", "r6"}
    assert await using("eggs") == ["Pancakes with Lemon"]
    assert await using("leeks") == ["Chicken Pie"]
    # Of a large cookbook only what the search finds is read.
    monkeypatch.setattr(kitchen, "READ_LIMIT", 6)
    house.ha.stuck.clear()
    house.ha.sent.clear()
    assert await using("eggs") == []
    assert house.ha.asked("get_recipe") == []
    assert await using("leeks") == ["Chicken Pie"]
    assert [r["recipe_id"] for r in house.ha.asked("get_recipe")] == ["r3", "r6"]
    house.ha.fail["get_recipe"] = HomeAssistantUnavailable()
    assert await using("leeks") == ["Garlic Bread", "Chicken Pie"]


# Ingredients.


async def test_a_recipes_ingredients(house: House) -> None:
    outcome = await house.run("recipes.ingredients", recipe="garlic bread")
    assert (outcome.key, outcome.facts) == (
        "core.recipes.ingredients",
        {
            "recipes": names("Garlic Bread"),
            "ingredients": names("1 and a half cups milk", "a loaf"),
        },
    )
    house.ha.lines["r3"] = []
    for tool in ("recipes.ingredients", "recipes.add_to_list"):
        outcome = await house.run(tool, recipe="garlic bread")
        assert (outcome.key, outcome.facts) == (
            "core.recipes.no_ingredients",
            {"recipes": names("Garlic Bread")},
        )


async def test_the_ingredients_of_what_is_planned(house: House) -> None:
    house.ha.plan(1, "dinner", "r1")
    house.ha.plan(1, "side", "r3")
    outcome = await house.run("recipes.ingredients", meal="dinner", day="today/night")
    assert outcome.facts == {
        "recipes": names("Vegetable Lasagne", "Garlic Bread"),
        "ingredients": names(
            "12 lasagne sheets", "salt to taste", "1 and a half cups milk", "a loaf"
        ),
    }
    outcome = await house.run("recipes.ingredients", meal="dinner", day="tomorrow")
    assert outcome.key == "core.meals.nothing_planned"
    house.ha.plan(2, "dinner", "Leftovers")
    outcome = await house.run("recipes.ingredients", meal="dinner", day="tomorrow")
    assert (outcome.key, outcome.facts) == ("core.recipes.not_found", {"recipe": t("Leftovers")})


async def test_a_question_that_may_be_about_something_else(house: House) -> None:
    async def about(name: str) -> str:
        return (await house.run("recipes.ingredients", recipe=name, maybe="yes")).key

    # Rooms, their other names and floors; and what no recipe is like.
    house.ha.recipes["r8"] = "Kitchen Sink Cookies"
    house.ha.lines["r8"] = [line("everything")]
    for name in ("the kitchen", "the office", "upstairs", "the box"):
        assert await about(name) == DECLINED
    assert await about("the garlic bread") == "core.recipes.ingredients"
    assert await about("the chicken curry") == "core.recipes.similar"
    # "What do I need for" one is about a recipe.
    outcome = await house.run("recipes.ingredients", recipe="the kitchen")
    assert outcome.facts["recipes"] == names("Kitchen Sink Cookies")


# "It".


async def test_it_is_what_was_last_spoken_of_there(house: House) -> None:
    async def on_list(context: RequestContext = HERE) -> str:
        return (await house.run("recipes.add_to_list", context, recipe="It")).key

    assert await on_list() == DECLINED  # something else's
    assert (await house.run("meals.plan", recipe="that", day="friday")).key == DECLINED
    await house.run("recipes.ingredients", recipe="garlic bread")
    assert await on_list() == "core.recipes.on_list"
    outcome = await house.run("meals.plan", recipe="it", day="friday")
    assert outcome.facts["recipe"] == t("Garlic Bread")
    # Without a name the same is meant, and otherwise asked for.
    outcome = await house.run("recipes.ingredients")
    assert outcome.facts["recipes"] == names("Garlic Bread")
    assert await on_list(at("kitchen")) == DECLINED
    outcome = await house.run("recipes.ingredients", at("kitchen"))
    assert outcome.key == "core.recipes.for_which"
    asked = question(outcome)
    assert (asked.argument, asked.words) == ("recipe", True)
    # In a chat it belongs to the conversation, and without one there is no "it".
    await house.run("recipes.find", CHAT, recipe="pancakes")
    assert await on_list(CHAT) == "core.recipes.on_list"
    assert await on_list(CHAT.model_copy(update={"conversation_id": "other"})) == DECLINED
    nowhere = CHAT.model_copy(update={"conversation_id": None})
    await house.run("recipes.find", nowhere, recipe="pancakes")
    assert await on_list(nowhere) == DECLINED


async def test_what_we_need_is_on_a_list_that_was_spoken_of_since(house: House) -> None:
    await house.run("recipes.ingredients", recipe="garlic bread")
    since = HERE.model_copy(update={"after": "core.lists.added"})
    asked = {"recipe": "it", "maybe": "yes"}  # "what do we need?"
    assert (await house.run("recipes.ingredients", **asked)).key == "core.recipes.ingredients"
    assert (await house.run("recipes.ingredients", since, **asked)).key == DECLINED
    # "What are the ingredients?" is about the recipe all the same.
    assert (await house.run("recipes.ingredients", since)).key == "core.recipes.ingredients"


async def test_all_of_a_meal_or_one_of_what_was_found(house: House) -> None:
    house.ha.plan(1, "dinner", "r1")
    house.ha.plan(1, "side", "r3")
    await house.run("meals.planned", meal="dinner")
    outcome = await house.run("recipes.add_to_list", recipe="them")
    assert outcome.facts["recipes"] == names("Vegetable Lasagne", "Garlic Bread")
    # A meal is planned one recipe at a time.
    outcome = await house.answer("meals.plan", "Garlic Bread", recipe="that", day="friday")
    assert outcome.facts["recipe"] == t("Garlic Bread")
    await house.run("recipes.find", recipe="lasagne")
    outcome = await house.run("recipes.add_to_list", recipe="it")
    assert outcome.key == "core.recipes.which"
    outcome = await house.answer("recipes.add_to_list", "Beef Lasagne", recipe="it")
    assert (outcome.key, outcome.facts["recipes"]) == (
        "core.recipes.no_ingredients",
        names("Beef Lasagne"),
    )


async def test_it_is_forgotten_after_a_while(house: House, monkeypatch: pytest.MonkeyPatch) -> None:
    await house.run("recipes.ingredients", recipe="garlic bread")
    monkeypatch.setattr(mealie, "REMEMBER_S", 0.0)
    assert (await house.run("recipes.ingredients", recipe="it")).key == DECLINED
    assert (await house.run("recipes.ingredients")).key == "core.recipes.for_which"
    # Neither is it kept.
    await house.run("recipes.ingredients", at("kitchen"), recipe="garlic bread")
    assert len(house.skill._spoken) == 1  # pyright: ignore[reportPrivateUsage]


async def test_too_much_to_read_out(house: House) -> None:
    for day, recipe in enumerate(("r1", "r3", "r4", "r5"), start=1):
        house.ha.plan(day, "dinner", recipe)
    await house.run("meals.planned", day="week")
    outcome = await house.run("recipes.ingredients", recipe="it")
    assert (outcome.key, outcome.facts["more"]) == ("core.recipes.which", CountFact(value=1))
    outcome = await house.answer("recipes.ingredients", "Pancakes", recipe="it")
    assert outcome.facts["ingredients"] == names("2 eggs")


# The shopping list.


async def test_ingredients_on_the_shopping_list(house: House) -> None:
    outcome = await house.run("recipes.add_to_list", recipe="garlic bread")
    assert (outcome.key, outcome.facts) == (
        "core.recipes.on_list",
        {"recipes": names("Garlic Bread"), "count": CountFact(value=2)},
    )
    # The food where Mealie knows it, so that it adds up the same ones; else the line as it is.
    assert house.ha.asked("add_ingredient") == [
        {"on": SHOP, "food_id": "milk", "unit_id": "cup", "quantity": 1.5},
        {"on": SHOP, "note": "a loaf"},
    ]


async def test_the_weeks_ingredients(house: House) -> None:
    for day, recipe in enumerate(("r1", "r4", "r4", "r5", "Leftovers", "r3"), start=1):
        house.ha.plan(day, "dinner", recipe)
    outcome = await house.run("recipes.add_to_list", day="week")
    assert (outcome.key, outcome.facts) == (
        "core.recipes.on_list",
        {
            "recipes": names("Vegetable Lasagne", "Pancakes", "Pancakes with Lemon"),
            "more": CountFact(value=1),
            "count": CountFact(value=8),
        },
    )
    # Each recipe is read once, and bought for as often as it is planned.
    assert len(house.ha.asked("get_recipe")) == 4
    eggs = [i["quantity"] for i in house.ha.asked("add_ingredient") if i.get("food_id") == "egg"]
    assert eggs == [2, 2, 3]
    outcome = await house.run("recipes.add_to_list", day="next-week", meal="lunch")
    assert outcome.key == "core.meals.nothing_ahead"


async def test_a_question_about_the_shopping_asks_first(house: House) -> None:
    house.ha.plan(1, "dinner", "r1")
    said = {"day": "week", "first": "ask"}
    outcome = await house.run("recipes.add_to_list", **said)
    assert (outcome.key, outcome.facts) == (
        "core.recipes.put_on_list",
        {"recipes": names("Vegetable Lasagne"), "count": CountFact(value=2)},
    )
    assert house.ha.asked("add_ingredient") == []
    assert (await house.answer("recipes.add_to_list", "yes", **said)).key == "core.recipes.on_list"
    assert len(house.ha.asked("add_ingredient")) == 2


async def test_a_long_list_is_finished_after_the_reply(
    house: House, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mealie, "ADD_WITHIN_S", 0.02)
    house.ha.hold, house.ha.hold_after = asyncio.Event(), 1
    outcome = await house.run("recipes.add_to_list", recipe="garlic bread")
    assert (outcome.key, outcome.facts) == (
        "core.recipes.adding",
        {"recipes": names("Garlic Bread"), "count": CountFact(value=2)},
    )
    # Another waits for its turn.
    outcome = await house.run("recipes.add_to_list", recipe="pancakes")
    assert outcome.key == "core.recipes.adding"
    assert len(house.ha.asked("add_ingredient")) == 2
    house.ha.hold.set()
    await until(lambda: len(house.ha.asked("add_ingredient")) == 3)
    await until(lambda: not house.skill._going_on)  # pyright: ignore[reportPrivateUsage]
    # That it all went well was said already.
    assert house.speaking.said == []


@pytest.mark.parametrize("err", [HomeAssistantError("x", "", "add"), HomeAssistantUnavailable()])
async def test_a_list_that_fails(
    house: House, monkeypatch: pytest.MonkeyPatch, err: Exception
) -> None:
    async def fails(context: RequestContext = HERE) -> Outcome:
        house.ha.sent.clear()
        return await house.run("recipes.add_to_list", context, recipe="garlic bread")

    house.ha.fail["add_ingredient"] = err
    assert (await fails()).key == "core.recipes.failed"
    # Part of it is there.
    del house.ha.fail["add_ingredient"]
    house.ha.hold, house.ha.hold_after = asyncio.Event(), 1
    adding = asyncio.create_task(fails())
    await until(lambda: len(house.ha.asked("add_ingredient")) == 2)
    house.ha.fail["add_ingredient"] = err
    house.ha.hold.set()
    outcome = await adding
    assert (outcome.key, outcome.severity, outcome.facts) == (
        "core.recipes.partly_on_list",
        "warning",
        {
            "recipes": names("Garlic Bread"),
            "count": CountFact(value=1),
            "total": CountFact(value=2),
        },
    )
    # After the reply it is said where it was asked for.
    monkeypatch.setattr(mealie, "ADD_WITHIN_S", 0.02)
    for context, told in ((HERE, [("hall", "core.recipes.partly_on_list")]), (CHAT, [])):
        house.speaking.said.clear()
        del house.ha.fail["add_ingredient"]
        house.ha.hold = asyncio.Event()
        assert (await fails(context)).key == "core.recipes.adding"
        house.ha.fail["add_ingredient"] = err
        house.ha.hold.set()
        await until(lambda: not house.skill._going_on)  # pyright: ignore[reportPrivateUsage]
        assert house.speaking.heard() == told


async def test_stopping_while_a_list_is_written(
    house: House, monkeypatch: pytest.MonkeyPatch
) -> None:
    house.ha.hold = asyncio.Event()
    adding = asyncio.create_task(house.run("recipes.add_to_list", recipe="garlic bread"))
    await until(lambda: house.ha.asked("add_ingredient"))
    await house.skill.stop()
    assert (await adding).key == "core.recipes.failed"
    monkeypatch.setattr(mealie, "ADD_WITHIN_S", 0.02)
    outcome = await house.run("recipes.add_to_list", recipe="garlic bread")
    assert outcome.key == "core.recipes.adding"
    await house.skill.stop()
    assert house.speaking.said == []


async def test_which_shopping_list() -> None:
    ha = MealieHouse()
    ha.entities[DIY] = ("two", "Hardware")

    async def add(house: House) -> Outcome:
        return await house.run("recipes.add_to_list", recipe="garlic bread")

    several = House(ha)
    outcome = await add(several)
    assert (outcome.key, set(outcome.facts)) == ("core.recipes.no_list", {"several"})
    assert ha.asked("add_ingredient") == []
    offered = await several.skill.setting_choices("shopping_list")
    assert [c.name for c in offered] == ["Hardware", "Supermarket"]
    assert await several.skill.setting_choices("other") == ()
    # A denied list is neither used nor offered, so the other is the only one.
    several.host.denied = {SHOP}
    assert [c.value for c in await several.skill.setting_choices("shopping_list")] == [DIY]
    assert (await add(several)).key == "core.recipes.on_list"
    assert ha.asked("add_ingredient")[-1]["on"] == DIY
    assert ha.asked("get_recipes")[-1]["config_entry_id"] == "two"  # that list's Mealie
    several.host.denied = {SHOP, DIY}
    outcome = await add(several)
    assert (outcome.key, outcome.facts) == ("core.recipes.no_list", {})

    chosen = House(ha, shopping_list=DIY)
    assert (await add(chosen)).key == "core.recipes.on_list"
    assert ha.asked("add_ingredient")[-1]["on"] == DIY
    gone = House(ha, shopping_list="todo.gone")
    assert (await add(gone)).key == "core.recipes.no_list"


# Health.


async def started(house: House) -> House:
    """Once Mealie was looked at."""
    await house.skill.start()
    await settle()
    return house


async def test_the_health_of_the_list_chosen() -> None:
    chosen, gone = House(shopping_list=SHOP), House(shopping_list="todo.gone")
    assert (await started(chosen)).skill.health().state == "ok"
    health = (await started(gone)).skill.health()
    assert (health.state, "todo.gone" in health.reason) == ("degraded", True)
    await chosen.skill.stop()
    await gone.skill.stop()


async def test_mealie_failing_or_away(house: House) -> None:
    async def ask() -> str:
        return (await house.run("meals.planned", meal="dinner")).key

    house.ha.fail["get_mealplan"] = HomeAssistantError("home_assistant_error", "", "connection")
    assert await ask() == "core.recipes.failed"
    assert house.skill.health().reason == "Mealie does not answer"
    house.ha.fail["get_mealplan"] = HomeAssistantUnavailable("no answer within 10 s")
    assert await ask() == "core.recipes.failed"
    house.ha.connected = False
    assert await ask() == "core.ha.unavailable"
    assert house.skill.health().state == "down"
    house.ha.connected = True
    del house.ha.fail["get_mealplan"]
    await ask()
    assert house.skill.health().state == "ok"


async def test_home_assistant_without_mealie() -> None:
    ha = MealieHouse()
    ha.entities = {}
    house = await started(House(ha))
    assert (await house.run("meals.planned")).key == "core.recipes.failed"
    outcome = await house.run("recipes.add_to_list", recipe="soup")
    assert outcome.key == "core.recipes.no_list"
    assert house.skill.health().reason == "Home Assistant has no Mealie"
    await house.skill.stop()


async def test_beside_every_other_skill(api: Api) -> None:
    """Off until switched on; its lists are offered to the panel, and its sentences are not taken
    for another skill's."""
    path = "/api/admin/modules/core.skill.mealie"
    choices = f"{path}/settings/shopping_list/choices"
    assert "core.meals.plan" not in api.core.modules.tools()
    status, error = await api.call("GET", choices)
    assert (status, error["error"]["code"]) == (409, "no_choices")
    api.ha.handlers["config/entity_registry/list_for_display"] = lambda _m: {
        "entities": [{"ei": SHOP, "pl": "mealie"}]
    }
    api.ha.handlers["config/entity_registry/get_entries"] = lambda _m: {
        SHOP: {"original_name": "Supermarket", "config_entry_id": "one"}
    }
    await api.core.modules.set_enabled("core.skill.music_assistant", True, "test")
    assert (await api.call("PUT", f"{path}/enabled", {"enabled": True}))[0] == 200
    # A list is only offered while it may be controlled, and to-do lists may be.
    assert await api.call("GET", choices) == (200, [{"value": SHOP, "name": "Supermarket"}])
    recognizer = api.core.modules.instance("core.intent.templates")
    assert isinstance(recognizer, TemplateIntents)
    for said, tool in (
        ("what's for dinner", "core.meals.planned"),
        ("what are we eating this week", "core.meals.planned"),
        ("let's have pizza for dinner on Friday", "core.meals.plan"),
        ("what do we need for tonight's dinner", "core.recipes.ingredients"),
        ("add the ingredients for lasagne to the shopping list", "core.recipes.add_to_list"),
        ("play dinner jazz", "core.music.play"),
    ):
        found = recognizer.recognize(said, HERE.model_copy(update={"text": said}))
        assert found, said
        assert found[0].tool_id == tool
    api.ha.handlers.pop("config/entity_registry/list_for_display")
    await api.core.modules.set_enabled("core.skill.mealie", False, "test")
    await api.core.modules.set_enabled("core.skill.mealie", True, "test")
    assert (await api.call("GET", choices))[0] == 502
