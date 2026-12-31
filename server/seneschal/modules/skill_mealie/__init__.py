"""`core.skill.mealie`: meals and recipes from Mealie (design 9.3, docs/modules/skill-mealie.md).

Everything goes through Home Assistant's Mealie integration. "Add milk to the shopping list" is not
here: `core.skill.lists` does it, for any list. Nothing said or found is logged, and the recipes
last spoken of are kept in memory only.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field
from whenever import Instant, TimeZoneNotFoundError, ZonedDateTime

from seneschal.api import (
    DECLINED,
    MODULE_API_VERSION,
    AgendaFact,
    AgendaItem,
    Ask,
    CountFact,
    Fact,
    FactSpec,
    HaAccess,
    Health,
    HomeAssistantError,
    HomeAssistantUnavailable,
    ListFact,
    Manifest,
    Module,
    ModuleHost,
    Outcome,
    OutcomeSpec,
    RequestContext,
    SettingChoice,
    TextFact,
    ToolSpec,
)
from seneschal.api.names import ways, words
from seneschal.modules.skill_mealie.kitchen import (
    COURSES,
    NOT_THERE,
    Ingredient,
    Kitchen,
    Meal,
    NoMealie,
    Recipe,
    ShoppingList,
    plain,
    text,
)
from seneschal.modules.skill_mealie.when import ANSWERS, When

#: How often Mealie is asked for today's plan, for the Health page, and how soon again when it
#: or Home Assistant did not answer.
CHECK_S = 900.0
CHECK_AGAIN_S = 60.0
AWAY_S = 10.0
#: How long putting ingredients on the list may take before the reply, which then says that it is
#: still going on.
ADD_WITHIN_S = 5.0
#: How many recipes a reply names.
NAMED = 3
#: How long "it" means the recipes last spoken of in a place.
REMEMBER_S = 600.0
#: What people call recipes that were just spoken of.
THIS = frozenset(
    (
        "it",
        "that",
        "this",
        "them",
        "these",
        "those",
        "all of it",
        "all of that",
        "all of them",
        "the recipe",
        "this recipe",
        "that recipe",
        "this one",
        "that one",
        "the meal",
        "this meal",
        "that meal",
    )
)
#: The `chosen` that means "write it down as it was said".
AS_SAID = "-"
#: The tools that only answer. When there is no such recipe, what was asked may have been about
#: something else: "what do I need for school?". For the others Home Assistant is no help: it
#: would write "the ingredients for school" on the list.
ANSWERING = frozenset({"core.recipes.find", "core.recipes.ingredients"})
YES = TextFact(value="yes")
#: After a reply about a list, "what do we need?" is about that, whatever recipe came before it.
LISTS = "core.lists."

type Said = Mapping[str, object]


class MealieSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    shopping_list: str | None = Field(
        default=None,
        pattern=r"^todo\.[a-z0-9_]+$",
        title="Shopping list",
        description="The Mealie list that ingredients go on; the only one when not set.",
        json_schema_extra={"format": "module-choice"},
    )


class _Reply(Exception):
    """A request that ends early, with its reply."""

    def __init__(self, outcome: Outcome) -> None:
        super().__init__(outcome.key)
        self.outcome = outcome


@dataclass(frozen=True)
class _Spoken:
    """The recipes last spoken of in a place, which "it" means for a while."""

    recipes: tuple[Recipe, ...]
    #: Whether all of them are meant, as after "what's for dinner?", and not one of them.
    together: bool
    at: float


class MealieSkill(Module[MealieSettings]):
    settings_model = MealieSettings

    def __init__(self, host: ModuleHost, settings: MealieSettings) -> None:
        super().__init__(host, settings)
        self._kitchen = Kitchen(host)
        self._watching: asyncio.Task[None] | None = None
        self._problem = ""
        self._spoken: dict[str, _Spoken] = {}
        #: One recipe's ingredients go on the list before the next one's.
        self._writing = asyncio.Lock()
        self._going_on: set[asyncio.Task[object]] = set()

    @classmethod
    def manifest(cls) -> Manifest:
        recipe = FactSpec(
            type="text", example=TextFact(value="Vegetable lasagne"), description="The recipe used"
        )
        asked = recipe.model_copy(update={"description": "What was asked for"})
        meal = FactSpec(
            type="text",
            optional=True,
            example=TextFact(value="dinner"),
            description="breakfast, lunch, dinner, side, snack, drink or dessert; missing when "
            "all of a day's meals are meant",
        )
        date = FactSpec(type="date", optional=True, description="The day; missing when it is today")
        span = FactSpec(
            type="text",
            example=TextFact(value="week"),
            description="week, next week, weekend or next few days",
        )
        planned = FactSpec(
            type="agenda",
            example=AgendaFact(
                items=(
                    AgendaItem(iso="2026-01-05", name="Leftovers", slot="lunch"),
                    AgendaItem(iso="2026-01-05", name="Vegetable lasagne", slot="dinner"),
                )
            ),
            description="What is planned. A meal is named unless it was asked about",
        )
        named = FactSpec(
            type="list",
            example=ListFact(items=("Vegetable lasagne", "Beef lasagne")),
            description="Up to three names",
        )
        like = named.model_copy(
            update={"optional": True, "description": "Up to three with a name like it"}
        )
        used = FactSpec(
            type="list",
            example=ListFact(items=("Vegetable lasagne", "Garlic bread")),
            description="The recipe, or up to three when it is a meal or several days",
        )
        more = FactSpec(
            type="count",
            optional=True,
            example=CountFact(value=2),
            description="How many others there are",
        )
        count = FactSpec(
            type="count", example=CountFact(value=8), description="How many ingredients"
        )
        choosing = (
            "core.recipes.which",
            "core.recipes.similar",
            "core.recipes.not_found",
            "core.recipes.failed",
        )
        about = {
            "recipe": "string?",
            "meal": "string?",
            "day": "string?",
            "chosen": "string?",
        }
        nothing = ("core.meals.nothing_planned", "core.meals.nothing_ahead")
        return Manifest(
            id="core.skill.mealie",
            version="0.1.0",
            api=MODULE_API_VERSION,
            kinds=("skill",),
            off_by_default=True,
            tools=(
                ToolSpec(
                    id="core.meals.planned",
                    arguments={"meal": "string?", "day": "string?"},
                    outcomes=(
                        "core.meals.planned",
                        "core.meals.ahead",
                        *nothing,
                        "core.recipes.failed",
                    ),
                    description="Say what is planned to eat",
                    read_only=True,
                ),
                ToolSpec(
                    id="core.meals.plan",
                    arguments={**about, "recipe": "string"},
                    outcomes=(
                        "core.meals.added",
                        "core.meals.already",
                        "core.meals.no_recipe",
                        "core.meals.which_day",
                        "core.recipes.which",
                        "core.recipes.failed",
                    ),
                    description="Add a recipe to the meal plan",
                ),
                ToolSpec(
                    id="core.recipes.find",
                    arguments={"recipe": "string?", "ingredient": "string?"},
                    outcomes=(
                        "core.recipes.found",
                        "core.recipes.not_found",
                        "core.recipes.failed",
                    ),
                    description="Say which recipes there are for something, or with something",
                    read_only=True,
                ),
                ToolSpec(
                    id="core.recipes.ingredients",
                    #: `maybe`: the words may be about something else, such as "what's in the hall".
                    arguments={**about, "maybe": "string?"},
                    outcomes=(
                        "core.recipes.ingredients",
                        "core.recipes.no_ingredients",
                        "core.recipes.for_which",
                        *nothing,
                        *choosing,
                    ),
                    description="Read out the ingredients of a recipe or a planned meal",
                    read_only=True,
                ),
                ToolSpec(
                    id="core.recipes.add_to_list",
                    #: `first`: ask before adding them. `sure`: the answer.
                    arguments={**about, "first": "string?", "sure": "string?"},
                    outcomes=(
                        "core.recipes.on_list",
                        "core.recipes.adding",
                        "core.recipes.partly_on_list",
                        "core.recipes.put_on_list",
                        "core.recipes.no_ingredients",
                        "core.recipes.no_list",
                        "core.recipes.for_which",
                        *nothing,
                        *choosing,
                    ),
                    description="Put the ingredients of a recipe or of planned meals on the "
                    "shopping list",
                ),
            ),
            outcomes=(
                OutcomeSpec(
                    key="core.meals.planned",
                    description="What is planned for a meal, or a day",
                    facts={"meals": planned, "meal": meal, "date": date},
                ),
                OutcomeSpec(
                    key="core.meals.ahead",
                    description="What is planned for the week, or some other days",
                    facts={
                        "meals": planned.model_copy(
                            update={
                                "example": AgendaFact(
                                    items=(
                                        AgendaItem(iso="2026-01-05", name="Vegetable lasagne"),
                                        AgendaItem(iso="2026-01-07", name="Tomato soup"),
                                    )
                                )
                            }
                        ),
                        "meal": meal,
                        "span": span,
                    },
                ),
                OutcomeSpec(
                    key="core.meals.nothing_planned",
                    description="Nothing is planned for that meal, or that day",
                    facts={"meal": meal, "date": date},
                ),
                OutcomeSpec(
                    key="core.meals.nothing_ahead",
                    description="Nothing is planned for the week, or some other days",
                    facts={"meal": meal, "span": span},
                ),
                OutcomeSpec(
                    key="core.meals.added",
                    description="A recipe, or a meal without one, was added to the meal plan",
                    facts={
                        "recipe": recipe,
                        "meal": meal.model_copy(update={"optional": False}),
                        "date": date,
                        "beside": FactSpec(
                            type="list",
                            optional=True,
                            example=ListFact(items=("Tomato soup",)),
                            description="What was planned for that meal already",
                        ),
                    },
                ),
                OutcomeSpec(
                    key="core.meals.already",
                    description="It was planned for that meal already, and is not added again",
                    facts={
                        "recipe": recipe,
                        "meal": meal.model_copy(update={"optional": False}),
                        "date": date,
                    },
                ),
                OutcomeSpec(
                    key="core.meals.no_recipe",
                    description="There is no recipe by that name; asks whether to write it on the "
                    "meal plan all the same",
                    facts={"recipe": asked, "like": like},
                ),
                OutcomeSpec(
                    key="core.meals.which_day",
                    description="Asks which day to plan it for",
                    facts={"recipe": recipe},
                ),
                OutcomeSpec(
                    key="core.recipes.found",
                    description="The recipes there are",
                    facts={"recipes": named, "more": more},
                ),
                OutcomeSpec(
                    key="core.recipes.not_found",
                    description="There is no recipe by that name",
                    facts={"recipe": asked, "like": like},
                ),
                OutcomeSpec(
                    key="core.recipes.which",
                    description="Asks which of several recipes is meant",
                    facts={"recipes": named, "more": more},
                ),
                OutcomeSpec(
                    key="core.recipes.similar",
                    description="There is no recipe by that name; asks whether one like it is "
                    "meant",
                    facts={"recipe": asked, "recipes": named},
                ),
                OutcomeSpec(
                    key="core.recipes.for_which",
                    description="Asks which recipe the ingredients are of",
                ),
                OutcomeSpec(
                    key="core.recipes.ingredients",
                    description="The ingredients of a recipe, or of a meal's recipes",
                    facts={
                        "recipes": used,
                        "ingredients": FactSpec(
                            type="list",
                            example=ListFact(items=("12 lasagne sheets", "half a cup milk")),
                            description="Each as the recipe has it",
                        ),
                    },
                ),
                OutcomeSpec(
                    key="core.recipes.no_ingredients",
                    description="The recipe lists no ingredients",
                    facts={"recipes": used, "more": more},
                ),
                OutcomeSpec(
                    key="core.recipes.put_on_list",
                    description="Says how many ingredients planned meals need, and asks whether "
                    "to put them on the shopping list",
                    facts={"recipes": used, "more": more, "count": count},
                ),
                OutcomeSpec(
                    key="core.recipes.on_list",
                    description="The ingredients are on the shopping list",
                    facts={"recipes": used, "more": more, "count": count},
                ),
                OutcomeSpec(
                    key="core.recipes.adding",
                    description="The ingredients are being put on the shopping list, which takes "
                    "a while",
                    facts={"recipes": used, "more": more, "count": count},
                ),
                OutcomeSpec(
                    key="core.recipes.partly_on_list",
                    description="Only some of the ingredients are on the shopping list",
                    facts={
                        "recipes": used,
                        "more": more,
                        "count": count.model_copy(update={"description": "How many are on it"}),
                        "total": count.model_copy(update={"description": "How many there are"}),
                    },
                ),
                OutcomeSpec(
                    key="core.recipes.no_list",
                    description="There is no shopping list to use",
                    facts={
                        "several": FactSpec(
                            type="text",
                            optional=True,
                            example=YES,
                            description="There when there are several and none is chosen",
                        )
                    },
                ),
                OutcomeSpec(
                    key="core.recipes.failed", description="Mealie is not there, or could not do it"
                ),
            ),
            ha=HaAccess(
                domains=("todo",),
                actions=(
                    "mealie.get_mealplan",
                    "mealie.set_mealplan",
                    "mealie.get_recipes",
                    "mealie.get_recipe",
                    "mealie.add_ingredient",
                ),
                commands=(
                    "config/entity_registry/list_for_display",
                    "config/entity_registry/get_entries",
                ),
            ),
        )

    # Running.

    async def start(self) -> None:
        self._watching = asyncio.create_task(self._watch())

    async def stop(self) -> None:
        running = [*self._going_on, *([self._watching] if self._watching else [])]
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)

    async def _watch(self) -> None:
        while True:
            wait = await self._check()
            await asyncio.sleep(wait)

    async def _check(self) -> float:
        """Look at Mealie for the Health page; how long until the next look."""
        try:
            if not await self._kitchen.installed():
                self._problem = "Home Assistant has no Mealie"
                return CHECK_AGAIN_S
            chosen = self.settings.shopping_list
            gone = chosen and all(e.entity_id != chosen for e in await self._kitchen.lists())
            self._problem = f"the shopping list {chosen} is not there, or is denied" if gone else ""
            today = self._local("UTC").date()
            await self._kitchen.plan(await self._entry(), today, today)
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            self.host.logger.info("Mealie cannot be read: %s", err)
            return CHECK_AGAIN_S if self.host.home_assistant.connected else AWAY_S
        return CHECK_S

    def health(self) -> Health:
        if not self.host.home_assistant.connected:
            return Health.down("Home Assistant unreachable")
        if self._problem:
            return Health.degraded(self._problem)
        if not self._kitchen.answers:
            return Health.degraded("Mealie does not answer")
        return Health.ok()

    async def setting_choices(self, field: str) -> Sequence[SettingChoice]:
        if field != "shopping_list":
            return ()
        return [SettingChoice(value=e.entity_id, name=e.name) for e in await self._kitchen.lists()]

    async def run(self, tool_id: str, arguments: Said, context: RequestContext) -> Outcome:
        try:
            match tool_id:
                case "core.meals.planned":
                    return await self._planned(arguments, context)
                case "core.meals.plan":
                    return await self._plan(arguments, context)
                case "core.recipes.find":
                    return await self._find(arguments, context)
                case "core.recipes.ingredients":
                    return await self._ingredients(arguments, context)
                case "core.recipes.add_to_list":
                    return await self._add_to_list(arguments, context)
                case _:
                    raise ValueError(f"unknown tool {tool_id}")
        except _Reply as err:
            passes_on = err.outcome.key == "core.recipes.not_found" and tool_id in ANSWERING
            return err.outcome.model_copy(update={"yields": passes_on})
        except NoMealie:
            self._problem = "Home Assistant has no Mealie"
        except HomeAssistantUnavailable:
            # Home Assistant that is there but does not answer waits for Mealie.
            if not self.host.home_assistant.connected:
                return Outcome(key="core.ha.unavailable", severity="error")
        except HomeAssistantError as err:
            if err.key in NOT_THERE:  # deleted since it was found
                return _not_found(plain(text(arguments, "recipe") or ""))
            self.host.logger.warning("Mealie refused: %s", err.key or err.code)
        return Outcome(key="core.recipes.failed", severity="error")

    # When.

    def _now(self) -> Instant:
        return Instant.now()

    def _local(self, zone: str) -> ZonedDateTime:
        try:
            return self._now().to_tz(zone)  # pyright: ignore[reportUnknownMemberType]
        except TimeZoneNotFoundError:
            return self._now().to_tz("UTC")  # pyright: ignore[reportUnknownMemberType]

    def _when(self, arguments: Said, context: RequestContext) -> When:
        local = self._local(context.timezone)
        return When.said(text(arguments, "day"), text(arguments, "meal"), local)

    # What was last spoken of.

    def _remember(
        self, context: RequestContext, recipes: Sequence[Recipe], *, together: bool = False
    ) -> None:
        """Keep the recipes a reply is about, for "it" in what is said there next."""
        now = time.monotonic()
        if (where := _where(context)) is None or not recipes:
            return
        self._spoken = {k: s for k, s in self._spoken.items() if now - s.at < REMEMBER_S}
        self._spoken[where] = _Spoken(tuple(recipes), together, now)

    def _last(self, context: RequestContext) -> _Spoken | None:
        spoken = self._spoken.get(_where(context) or "")
        return spoken if spoken and time.monotonic() - spoken.at < REMEMBER_S else None

    # Which list, and which recipes.

    async def _entry(self) -> str:
        """Which Mealie: the one whose list is used."""
        chosen = self.settings.shopping_list
        lists = await self._kitchen.lists()
        if chosen is None and len(lists) == 1:
            chosen = lists[0].entity_id
        return await self._kitchen.entry(chosen)

    async def _list(self) -> ShoppingList:
        lists = await self._kitchen.lists()
        chosen = self.settings.shopping_list
        if chosen is not None:
            lists = [e for e in lists if e.entity_id == chosen]
        if len(lists) == 1:
            return lists[0]
        several: dict[str, Fact] = {"several": YES} if lists else {}
        raise _Reply(Outcome(key="core.recipes.no_list", severity="warning", facts=several))

    async def _one(
        self,
        entry: str,
        arguments: Said,
        missing: Callable[[str, tuple[Recipe, ...]], Outcome],
    ) -> Recipe:
        """The recipe of the name asked for. Raises `_Reply` with what `missing` makes of a name
        that no recipe has and the few that are like it, or to ask which."""
        name = plain(text(arguments, "recipe") or "")
        found = await self._kitchen.search(entry, name)
        near = found.near if len(found.near) <= NAMED else ()
        if (chosen := text(arguments, "chosen")) is not None:
            known = (r for r in (*found.named, *near) if r.id == chosen)
            if (recipe := next(known, None)) is None:
                raise _Reply(_not_found(name))
            return recipe
        if not found.named:
            raise _Reply(missing(name, near))
        return _pick(found.named, name)

    async def _meant(
        self, entry: str, arguments: Said, context: RequestContext
    ) -> tuple[Recipe, ...]:
        """The recipes whose ingredients are asked for: the one named, those planned for a meal or
        some days, or those last spoken of here. Raises `_Reply` when there are none, or to ask
        which."""
        name = text(arguments, "recipe")
        this = name is not None and name.casefold() in THIS
        if name is not None and not this:
            sure = text(arguments, "maybe") is None
            if not sure and self._is_place(name):
                raise _Reply(Outcome(key=DECLINED))
            return (await self._one(entry, arguments, _similar if sure else _perhaps),)
        if not this and (text(arguments, "meal") or text(arguments, "day")):
            when = self._when(arguments, context)
            meals = await self._meals(entry, when)
            if not meals:
                raise _Reply(_nothing(when))
            recipes = tuple(m.recipe for m in meals if m.recipe is not None)
            if not recipes:  # "Leftovers"
                raise _Reply(_not_found(meals[0].title))
            return recipes
        if (last := self._last(context)) is None:
            if this:  # something else's "it"
                raise _Reply(Outcome(key=DECLINED))
            ask = Ask(argument="recipe", words=True)
            raise _Reply(Outcome(key="core.recipes.for_which", ask=ask))
        return last.recipes if last.together else (_choose(last.recipes, arguments),)

    def _is_place(self, name: str) -> bool:
        """Whether it is a room or a floor: "what's in the garden?" is not about a garden salad."""
        places = (*self.host.places.areas(), *self.host.places.floors())
        asked = words(plain(name))
        return any(words(n) == asked for p in places for n in (p.name, *p.aliases))

    # The meal plan.

    async def _meals(self, entry: str, when: When) -> list[Meal]:
        """What is planned: for one meal, with what comes with it."""
        meals = await self._kitchen.plan(entry, when.first, when.last)
        return [m for m in meals if when.meal in (None, m.kind, m.at)]

    async def _planned(self, arguments: Said, context: RequestContext) -> Outcome:
        when = self._when(arguments, context)
        meals = await self._meals(await self._entry(), when)
        if not meals:
            return _nothing(when)
        self._remember(context, [m.recipe for m in meals if m.recipe is not None], together=True)
        return Outcome(
            key="core.meals.ahead" if when.span else "core.meals.planned",
            facts={"meals": _agenda(meals, when), **when.facts()},
        )

    async def _plan(self, arguments: Said, context: RequestContext) -> Outcome:
        entry = await self._entry()
        name = text(arguments, "recipe") or ""
        what: Recipe | str
        if name.casefold() in THIS:
            if (last := self._last(context)) is None:
                return Outcome(key=DECLINED)
            what = _choose(last.recipes, arguments)
        elif text(arguments, "chosen") == AS_SAID:
            what = _title(name)
        else:
            what = await self._one(entry, arguments, _no_recipe)
        title = what.name if isinstance(what, Recipe) else what
        recipe: dict[str, Fact] = {"recipe": TextFact(value=title)}
        if text(arguments, "day") is None and text(arguments, "meal") is None:
            ask = Ask(argument="day", choices=dict(ANSWERS))
            return Outcome(key="core.meals.which_day", facts=recipe, ask=ask)
        when = self._when(arguments, context)
        meal = when.meal or "dinner"
        there = await self._kitchen.plan(entry, when.first, when.first)
        beside = [m.title for m in there if m.kind == meal]
        facts = {**recipe, **when.facts(), "meal": TextFact(value=meal)}
        if isinstance(what, Recipe):
            self._remember(context, (what,))
        if any(words(title) == words(planned) for planned in beside):
            return Outcome(key="core.meals.already", facts=facts)
        await self._kitchen.add_to_plan(entry, what, when.first, meal)
        if beside:
            facts["beside"] = ListFact(items=tuple(beside[:NAMED]))
        return Outcome(key="core.meals.added", facts=facts)

    # Recipes.

    async def _find(self, arguments: Said, context: RequestContext) -> Outcome:
        entry = await self._entry()
        things = text(arguments, "ingredient")
        name = plain(things or text(arguments, "recipe") or "")
        near: tuple[Recipe, ...] = ()
        found: tuple[Recipe, ...] = ()
        if things is None:
            by_name = await self._kitchen.search(entry, name)
            found, near = by_name.named, by_name.near
        found = found or await self._kitchen.using(entry, name)
        self._remember(context, found)
        if not found:
            raise _Reply(_not_found(name, near if len(near) <= NAMED else ()))
        return Outcome(key="core.recipes.found", facts=_some(found))

    async def _ingredients(self, arguments: Said, context: RequestContext) -> Outcome:
        it = (text(arguments, "recipe") or "").casefold() in THIS
        if it and text(arguments, "maybe") and (context.after or "").startswith(LISTS):
            return Outcome(key=DECLINED)
        entry = await self._entry()
        recipes = tuple(dict.fromkeys(await self._meant(entry, arguments, context)))
        if len(recipes) > NAMED:  # a week's: too many to read out
            recipes = (_choose(recipes, arguments),)
        self._remember(context, recipes, together=True)
        lines = [i.line for i in await self._of_all(entry, recipes)]
        if not lines:
            return _no_ingredients(recipes)
        facts: dict[str, Fact] = {
            "recipes": ListFact(items=tuple(r.name for r in recipes)),
            "ingredients": ListFact(items=tuple(lines)),
        }
        return Outcome(key="core.recipes.ingredients", facts=facts)

    async def _of_all(self, entry: str, recipes: Sequence[Recipe]) -> list[Ingredient]:
        """The ingredients of some recipes, once for each time one is there."""
        each = {r: await self._kitchen.ingredients(entry, r) for r in dict.fromkeys(recipes)}
        return [i for r in recipes for i in each[r]]

    async def _add_to_list(self, arguments: Said, context: RequestContext) -> Outcome:
        shopping = await self._list()
        entry = await self._entry()
        recipes = await self._meant(entry, arguments, context)
        self._remember(context, recipes, together=True)
        wanted = await self._of_all(entry, recipes)
        if not wanted:
            return _no_ingredients(recipes)
        facts = {**_some(recipes), "count": CountFact(value=len(wanted))}
        if text(arguments, "first") is not None and text(arguments, "sure") is None:
            ask = Ask(argument="sure", yes="yes")
            return Outcome(key="core.recipes.put_on_list", facts=facts, ask=ask)
        writing = asyncio.create_task(self._write(shopping, wanted, facts))
        self._keep(writing)
        await asyncio.wait({writing}, timeout=ADD_WITHIN_S)
        if not writing.done():
            self._keep(asyncio.create_task(self._tell(writing, context)))
            return Outcome(key="core.recipes.adding", facts=facts)
        if writing.cancelled():
            return Outcome(key="core.recipes.failed", severity="error")
        return writing.result()

    def _keep(self, task: asyncio.Task[object]) -> None:
        self._going_on.add(task)
        task.add_done_callback(self._going_on.discard)

    async def _write(
        self, shopping: ShoppingList, wanted: Sequence[Ingredient], facts: Mapping[str, Fact]
    ) -> Outcome:
        """Put ingredients on a list, one after the other: Mealie adds each to what is there."""
        added = 0
        try:
            async with self._writing:
                for ingredient in wanted:
                    await self._kitchen.add(shopping.entity_id, ingredient)
                    added += 1
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            self.host.logger.warning(
                "the shopping list took only %d of %d: %s", added, len(wanted), type(err).__name__
            )
            if not added:
                return Outcome(key="core.recipes.failed", severity="error")
            counts = {"count": CountFact(value=added), "total": CountFact(value=len(wanted))}
            return Outcome(
                key="core.recipes.partly_on_list", severity="warning", facts={**facts, **counts}
            )
        return Outcome(key="core.recipes.on_list", facts=dict(facts))

    async def _tell(self, writing: asyncio.Task[Outcome], context: RequestContext) -> None:
        """Say what went wrong after the reply, where it was asked for. That all went well was
        said already."""
        outcome = await writing
        if outcome.severity != "info" and context.satellite_id is not None:
            await self.host.announcements.say(context.satellite_id, outcome)


def _where(context: RequestContext) -> str | None:
    """What was last said there is known by: the satellite, else the conversation."""
    return context.device_id or context.satellite_id or context.conversation_id


def _title(name: str) -> str:
    """A meal without a recipe as it is written down."""
    said = plain(name)
    return said[:1].upper() + said[1:]


def _agenda(meals: Sequence[Meal], when: When) -> AgendaFact:
    """Planned meals, each with what it is for: not for the meal asked about, nor on one of
    several days with nothing but dinner."""
    more = {m.day for m in meals if m.at != "dinner"}
    items: list[AgendaItem] = []
    for m in meals:
        slot = m.kind if m.kind in COURSES - {"side"} else m.at
        only_dinner = when.span is not None and slot == "dinner" and m.day not in more
        said = None if when.meal in (m.kind, slot) or only_dinner else slot
        items.append(AgendaItem(iso=m.day.format_iso(), name=m.title, slot=said))
    return AgendaFact(items=tuple(items))


def _nothing(when: When) -> Outcome:
    key = "core.meals.nothing_ahead" if when.span else "core.meals.nothing_planned"
    return Outcome(key=key, facts=when.facts())


def _ways(recipes: Sequence[Recipe], asked: str = "") -> dict[str, str]:
    """How each of several recipes may be chosen."""
    return ways(((r.name, r.id) for r in recipes), asked)


def _pick(recipes: Sequence[Recipe], asked: str = "") -> Recipe:
    """The only one, or one of several of the same name. Raises `_Reply` to ask which."""
    choices = _ways(recipes, asked)
    if len(set(choices.values())) <= 1:
        return recipes[0]
    ask = Ask(argument="chosen", choices=choices)
    raise _Reply(Outcome(key="core.recipes.which", facts=_some(recipes), ask=ask))


def _choose(recipes: Sequence[Recipe], arguments: Said) -> Recipe:
    """The one meant of recipes that were spoken of. Raises `_Reply` to ask which."""
    chosen = text(arguments, "chosen")
    return next((r for r in recipes if r.id == chosen), None) or _pick(recipes)


def _not_found(name: str, near: Sequence[Recipe] = ()) -> Outcome:
    facts: dict[str, Fact] = {"recipe": TextFact(value=name)}
    if near:
        facts["like"] = ListFact(items=tuple(r.name for r in near))
    return Outcome(key="core.recipes.not_found", severity="warning", facts=facts)


def _similar(name: str, near: Sequence[Recipe]) -> Outcome:
    """Asks whether one of the few recipes like it is meant."""
    if not near:
        return _not_found(name)
    return Outcome(
        key="core.recipes.similar",
        facts={"recipe": TextFact(value=name), **_some(near)},
        ask=Ask(
            argument="chosen",
            choices=_ways(near, name),
            yes=near[0].id if len(near) == 1 else None,
        ),
    )


def _perhaps(name: str, near: Sequence[Recipe]) -> Outcome:
    """The same for words that may not be about a recipe at all."""
    return _similar(name, near) if near else Outcome(key=DECLINED)


def _no_recipe(name: str, near: Sequence[Recipe]) -> Outcome:
    """Asks whether to plan a meal that has no recipe; one of the few like it can be the answer."""
    ask = Ask(argument="chosen", choices=_ways(near, name), yes=AS_SAID)
    return Outcome(key="core.meals.no_recipe", facts=_not_found(name, near).facts, ask=ask)


def _no_ingredients(recipes: Sequence[Recipe]) -> Outcome:
    return Outcome(key="core.recipes.no_ingredients", severity="warning", facts=_some(recipes))


def _some(found: Sequence[Recipe]) -> dict[str, Fact]:
    """The first few names, and how many more there are."""
    names = list(dict.fromkeys(r.name for r in found))
    facts: dict[str, Fact] = {"recipes": ListFact(items=tuple(names[:NAMED]))}
    if len(names) > NAMED:
        facts["more"] = CountFact(value=len(names) - NAMED)
    return facts


__all__ = ["MealieSettings", "MealieSkill"]
