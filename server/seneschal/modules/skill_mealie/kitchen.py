"""What Mealie holds, read through Home Assistant's Mealie integration: its shopping lists,
recipes, their ingredients and the meal plan."""

from __future__ import annotations

import asyncio
import re
import time
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import cast

from whenever import Date

from seneschal.api import HomeAssistantError, HomeAssistantUnavailable, ModuleHost, formatting

PLATFORM = "mealie"
#: How long the shopping lists are used before they are read again.
FRESH_S = 60.0
#: The most recipes a question can offer, and that one search returns: Mealie puts those with the
#: words in their name first.
CHOICES = 50
SEARCH_LIMIT = 100
#: The most recipes that are read beside those a search found, to see what is in them; how many
#: at once, and for how long.
READ_LIMIT = 60
READ_AT_ONCE = 6
READ_WITHIN_S = 3.0
#: Mealie's kinds of planned meal, in the order of a day.
MEALS = ("breakfast", "lunch", "dinner", "side", "snack", "drink", "dessert")
#: Those that come with a meal, and have no time of their own.
COURSES = frozenset({"side", "drink", "dessert"})
#: What Home Assistant answers when Mealie has no such recipe.
NOT_THERE = frozenset({"recipe_not_found", "no_recipes_found"})
#: How alike two words are that may be one, misheard or written another way: "lasagna" and
#: "lasagne", but not "salad" and "salsa".
ALIKE = 0.82
#: The fewest letters of a word that may stand for a longer one, or for one written otherwise.
PART = 4
#: The fewest letters that are looked for.
SHORTEST = 3
#: The most words of a name that are each looked for.
MOST_WORDS = 6

_ARTICLE = re.compile(r"^(?:(?:for|the|a|an|some|my|our)\s+)+", re.IGNORECASE)
_TAIL = re.compile(r"\s+recipes?$", re.IGNORECASE)
_WORD = re.compile(r"[^\W_]+")
#: Words that say nothing about a recipe: "macaroni and cheese" is "Macaroni cheese".
_SMALL = frozenset(
    ("a", "an", "and", "for", "in", "my", "of", "on", "or", "our", "some", "the", "to", "with")
)
#: A whole number directly before a small fraction: "1½", "2 ¹/₂".
_JOINED = re.compile(r"(\d)\s*(?=[¼-¾⅐-⅞⁰¹²³⁴-⁹])")
_FRACTION = re.compile(r"(?<![\d/])(?:(\d+) )?([1-9]\d*)/([1-9]\d*)(?![\d/])( \w+)?")
_SPOKEN = {
    ("1", "2"): "half",
    ("1", "4"): "a quarter",
    ("3", "4"): "three quarters",
    ("1", "3"): "a third",
    ("2", "3"): "two thirds",
}
#: Units as recipes shorten them.
_UNITS = {
    "g": "gram",
    "kg": "kilogram",
    "mg": "milligram",
    "ml": "millilitre",
    "cl": "centilitre",
    "dl": "decilitre",
    "l": "litre",
    "oz": "ounce",
    "fl oz": "fluid ounce",
    "lb": "pound",
    "lbs": "pound",
    "pt": "pint",
    "tsp": "teaspoon",
    "tbs": "tablespoon",
    "tbsp": "tablespoon",
    "mm": "millimetre",
    "cm": "centimetre",
}
#: What an amount describes, and is not counted before: a "400 gram tin".
_HOLDERS = (
    *("bag", "bar", "block", "bottle", "can", "carton", "jar", "pack", "packet", "pot", "tin"),
    *("tub", "cube", "knob", "piece", "slice", "stick"),
)
#: An amount and its unit, and what holds it: "1 1/2 tbsp", "400g tin".
_AMOUNT = re.compile(
    r"(?<![\w./])((?:\d+ )?\d+/\d+|\d+(?:[.,]\d+)?)\s?"
    rf"({'|'.join(sorted(_UNITS, key=len, reverse=True))})\b\.?"
    rf"(?=(\)?\s+(?:{'|'.join(_HOLDERS)})s?\b)?)",
    re.IGNORECASE,
)
#: "2 x 400g tins", "1-2", "400 grams/14 ounces".
_TIMES = re.compile(r"\b(\d+)\s?[x\u00d7]\s?(?=\d)")
_RANGE = re.compile(r"(?<=\d)\s?[-\u2013]\s?(?=\d)")
_OTHERWISE = re.compile(r"(?<=[a-z])\s?/\s?(?=\d)")


def as_dict(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


def as_list(value: object) -> list[object]:
    return cast("list[object]", value) if isinstance(value, list) else []


def text(row: Mapping[str, object], key: str) -> str | None:
    value = row.get(key)
    return value.strip() or None if isinstance(value, str) else None


# Names.


def plain(name: str) -> str:
    """A recipe's name as it was asked for, without what is not part of it."""
    return _ARTICLE.sub("", _TAIL.sub("", name.strip())) or name.strip()


def words(name: str) -> tuple[str, ...]:
    """A name's words, without accents, apostrophes and the small words between them."""
    apart = unicodedata.normalize("NFKD", name.casefold())
    kept = "".join(c for c in apart if c not in "'\u2019" and not unicodedata.combining(c))
    found = _WORD.findall(kept)
    return tuple(w for w in found if w not in _SMALL) or tuple(found)


def _forms(word: str) -> set[str]:
    """A word, and what it may be the plural of: "cherries" of "cherry", or of "cherrie"."""
    forms = {word}
    if len(word) >= PART and word.endswith("s") and not word.endswith(("ss", "us")):
        forms.add(word[:-1])
        if word.endswith("ies"):
            forms.add(f"{word[:-3]}y")
        elif word.endswith(("oes", "shes", "ches", "xes")):
            forms.add(word[:-2])
    return forms


def _stem(word: str) -> str:
    """What to look for, which its singular and its plural share: "leek", "tomato", "cherr"."""
    if len(word) > PART and word.endswith("y"):
        return word[:-1]
    if len(forms := _forms(word)) == 1:
        return word
    shared = word[:-3] if word.endswith("ies") else min(forms, key=len)
    return shared if len(shared) >= SHORTEST else word[:-1]


def _same(said: str, word: str) -> bool:
    """Whether two words are one, or its singular and its plural."""
    return not _forms(said).isdisjoint(_forms(word))


def _alike(said: str, word: str) -> bool:
    """Whether a word said may be this one, misheard or written another way."""
    return _same(said, word) or (
        min(len(said), len(word)) >= PART
        and said[0] == word[0]
        and SequenceMatcher(None, said, word).ratio() >= ALIKE
    )


def _joined(asked: Sequence[str], have: Sequence[str]) -> bool:
    """Whether what was asked for stands there in another number of words: "cheese cake"."""
    whole = "".join(asked)
    ends = range(1, len(have) + 1)
    return any(
        _same(whole, "".join(have[start:end]))
        for start in range(len(have))
        for end in ends
        if end > start and end - start != len(asked)
    )


def pick(asked: Sequence[str], recipes: Sequence[Recipe]) -> tuple[Recipe, ...]:
    """Those a name means: the one that is called just that, else those with all of its words in
    their names, else those with words much like them."""
    names = [(r, words(r.name)) for r in recipes]
    for r, have in names:
        if len(have) == len(asked) and all(map(_same, asked, have)):
            return (r,)
    for same in (_same, _alike):
        if those := tuple(
            r
            for r, have in names
            if all(any(same(a, h) for h in have) for a in asked) or _joined(asked, have)
        ):
            return those
    return ()


def _having(asked: Sequence[str], contents: Mapping[Recipe, frozenset[str]]) -> set[Recipe]:
    """The recipes whose words have all of those asked for, else words much like them."""
    known = frozenset[str]().union(*contents.values())
    for same in (_same, _alike):
        meant = [{w for w in known if same(a, w)} for a in asked]
        if having := {r for r, have in contents.items() if all(m & have for m in meant)}:
            return having
    return set()


def _shared(asked: Sequence[str], name: str) -> int:
    """How many of the words asked for a name has, perhaps cut short: "spag bol"."""
    have = words(name)
    return sum(
        any(_alike(a, h) or (len(a) >= PART and h.startswith(a)) for h in have) for a in asked
    )


# Quantities.


def _in_full(match: re.Match[str]) -> str:
    """An amount with its unit in full: "2 tablespoons", "400 gram" of a tin."""
    amount, unit, holder = match.groups()
    whole, _, rest = amount.replace(",", ".").rpartition(" ")
    one = not whole and ("/" in rest or float(rest) <= 1)
    return f"{amount} {_UNITS[unit.casefold()]}{'' if one or holder else 's'}"


def _fraction(match: re.Match[str]) -> str:
    whole, top, bottom, word = match.groups()
    part, after = _SPOKEN.get((top, bottom)), word or ""
    if part is None:
        return match.group(0)
    if whole is not None:
        return f"{whole} and {'a half' if part == 'half' else part}{after}"
    many = after.endswith("s") and not after.endswith(("ss", "us"))
    if not word or many or after in (" a", " an", " inch", " of", " the"):
        return f"{part}{after}"
    article = "an" if after[1] in "aeiou" else "a"
    return f"{part}{'' if part == 'half' else ' of'} {article}{after}"


def spoken(line: str) -> str:
    """An ingredient's line as it is read out: "1 ¹/₂ tbsp" is "1 and a half tablespoons"."""
    line = unicodedata.normalize("NFKC", _JOINED.sub(r"\1 ", line)).replace("\u2044", "/")
    line = _RANGE.sub(" to ", " ".join(line.split()))
    line = _TIMES.sub(lambda n: f"{formatting.number_words(int(n.group(1)))} ", line)
    line = _AMOUNT.sub(_in_full, _OTHERWISE.sub(" or ", line))
    return _FRACTION.sub(_fraction, line)


@dataclass(frozen=True)
class ShoppingList:
    entity_id: str
    name: str


@dataclass(frozen=True)
class Recipe:
    id: str
    name: str


@dataclass(frozen=True)
class Found:
    """The recipes a name may mean."""

    #: The one of exactly that name, else those with all of its words in theirs.
    named: tuple[Recipe, ...] = ()
    #: Failing those, others that share words with it, most first.
    near: tuple[Recipe, ...] = ()


@dataclass(frozen=True)
class Meal:
    """An entry of the meal plan."""

    day: Date
    kind: str
    title: str
    #: None for a note.
    recipe: Recipe | None = None
    #: The meal it is eaten at: a side, a drink or a dessert comes with that day's dinner, or with
    #: its lunch on a day without a dinner.
    at: str = "dinner"


@dataclass(frozen=True)
class Ingredient:
    #: The whole line, as it is read out.
    line: str
    #: What goes on the list: the food where Mealie knows it, else the line as a note.
    item: Mapping[str, object]


class NoMealie(Exception):
    """Home Assistant has no Mealie."""


class Kitchen:
    def __init__(self, host: ModuleHost) -> None:
        self._host = host
        self._entries: dict[str, str] = {}
        self._lists: list[ShoppingList] = []
        self._read_at: float | None = None
        #: Whether the last thing asked of Mealie was answered.
        self.answers = True

    async def lists(self) -> list[ShoppingList]:
        """The shopping lists the administrator lets Seneschal use, by name."""
        await self._read()
        return [e for e in self._lists if self._host.may_control(e.entity_id)]

    async def installed(self) -> bool:
        await self._read()
        return bool(self._entries)

    async def entry(self, shopping_list: str | None) -> str:
        """The integration's entry ID: that of the list in use, else the first."""
        await self._read()
        if not self._entries:
            raise NoMealie
        return self._entries.get(shopping_list or "") or next(iter(self._entries.values()))

    async def _read(self) -> None:
        now = time.monotonic()
        if self._read_at is not None and self._entries and now - self._read_at < FRESH_S:
            return
        ha = self._host.home_assistant
        listed = as_dict(await ha.command("config/entity_registry/list_for_display"))
        ids = sorted(
            entity
            for row in map(as_dict, as_list(listed.get("entities")))
            if row.get("pl") == PLATFORM and (entity := text(row, "ei"))
        )
        rows = (
            as_dict(await ha.command("config/entity_registry/get_entries", entity_ids=ids))
            if ids
            else {}
        )
        self._entries = {}
        self._lists = []
        for entity in ids:
            row = as_dict(rows.get(entity))
            if (entry := text(row, "config_entry_id")) is None:
                continue
            self._entries[entity] = entry
            if entity.startswith("todo."):
                name = text(row, "name") or text(row, "original_name")
                name = name or entity.removeprefix("todo.").replace("_", " ")
                self._lists.append(ShoppingList(entity, name))
        self._lists.sort(key=lambda e: (e.name.casefold(), e.entity_id))
        self._read_at = now

    async def _call(
        self, service: str, data: Mapping[str, object], entity: str | None = None
    ) -> dict[str, object]:
        """One of the integration's actions, and what it answers."""
        payload: dict[str, object] = {"service_data": data}
        if entity is None:
            payload["return_response"] = True
        else:
            payload["target"] = {"entity_id": entity}
        try:
            answer = await self._host.home_assistant.command(
                "call_service", domain=PLATFORM, service=service, **payload
            )
        except HomeAssistantError as err:
            self.answers = err.key in NOT_THERE
            raise
        except HomeAssistantUnavailable:
            self.answers = not self._host.home_assistant.connected
            raise
        self.answers = True
        return as_dict(as_dict(answer).get("response"))

    # The meal plan.

    async def plan(self, entry: str, first: Date, last: Date) -> list[Meal]:
        """What is planned from one day to another, in order."""
        answer = await self._call(
            "get_mealplan",
            {
                "config_entry_id": entry,
                "start_date": first.format_iso(),
                "end_date": last.format_iso(),
            },
        )
        rows: list[tuple[Date, str, str, Recipe | None]] = []
        for row in map(as_dict, as_list(answer.get("mealplan"))):
            day, kind = text(row, "mealplan_date"), text(row, "entry_type")
            recipe = _recipe(as_dict(row.get("recipe")))
            title = recipe.name if recipe else text(row, "title") or text(row, "description")
            if day and kind and title:
                rows.append((Date.parse_iso(day), kind, title, recipe))
        kinds = {(day, kind) for day, kind, *_ in rows}
        meals: list[Meal] = []
        for day, kind, title, recipe in rows:
            at = kind
            if kind in COURSES:
                lunch = (day, "lunch") in kinds and (day, "dinner") not in kinds
                at = "lunch" if lunch else "dinner"
            meals.append(Meal(day, kind, title, recipe, at))
        order = {kind: i for i, kind in enumerate(MEALS)}
        last_of_all = len(order)
        return sorted(
            meals,
            key=lambda m: (
                m.day,
                order.get(m.at, last_of_all),
                order.get(m.kind, last_of_all),
            ),
        )

    async def add_to_plan(self, entry: str, what: Recipe | str, day: Date, meal: str) -> None:
        """Plan a recipe, or write down a meal that has none."""
        item = {"recipe_id": what.id} if isinstance(what, Recipe) else {"note_title": what}
        await self._call(
            "set_mealplan",
            {"config_entry_id": entry, "date": day.format_iso(), "entry_type": meal, **item},
        )

    # Recipes.

    async def _recipes(self, entry: str, terms: str | None) -> list[Recipe]:
        """Those with any of these words, or with words that hold them, in their name, their
        description or an ingredient; first those with all of it in their name. Without any words,
        all recipes."""
        wanted = {} if terms is None else {"search_terms": terms}
        try:
            answer = await self._call(
                "get_recipes", {"config_entry_id": entry, **wanted, "result_limit": SEARCH_LIMIT}
            )
        except HomeAssistantError as err:
            if err.key in NOT_THERE:
                return []
            raise
        rows = as_list(as_dict(answer.get("recipes")).get("items"))
        return [r for r in map(_recipe, map(as_dict, rows)) if r is not None]

    async def search(self, entry: str, name: str) -> Found:
        """The recipes a name may mean. A recipe of that name has its longest word, so that one
        is looked for; when none has the name, so are the starts of all its words, because Mealie
        knows no other spelling."""
        asked = words(name)[:MOST_WORDS]
        if not asked:
            return Found()
        recipes = await self._recipes(entry, _stem(max(asked, key=len)))
        if not (those := pick(asked, recipes)):
            starts = dict.fromkeys(w[: max(3, len(w) // 2)] for w in asked)
            recipes = list(dict.fromkeys((*recipes, *await self._recipes(entry, " ".join(starts)))))
            those = pick(asked, recipes)
        if those:
            return Found(named=those[:CHOICES])
        shared = {r: _shared(asked, r.name) for r in recipes}
        near = sorted((r for r in recipes if shared[r]), key=lambda r: -shared[r])
        return Found(near=tuple(near))

    async def using(self, entry: str, things: str) -> tuple[Recipe, ...]:
        """The recipes with every one of some things in them: "chicken and leeks".

        Mealie's search is no answer to that. It finds "licorice" for "rice", and whatever only
        mentions it; and it does not find the foods of ingredients that were typed in by hand. So
        what it finds is read, then the rest of a cookbook that is not too large."""
        asked = words(things)[:MOST_WORDS]
        if not asked:
            return ()
        looks = (*(self._recipes(entry, _stem(word)) for word in asked), self._recipes(entry, None))
        *each, every = await asyncio.gather(*looks)
        found = [r for r in each[0] if all(r in others for others in each[1:])]
        rest = (*(r for some in each for r in some), *(every if len(every) <= READ_LIMIT else ()))
        others = [r for r in dict.fromkeys(rest) if r not in found][:READ_LIMIT]
        recipes = (*found, *others)
        contents = await self._read_all(entry, recipes)
        having = _having(asked, contents)
        # What there was no time to read is taken at the search's word.
        having |= {r for r in found if r not in contents}
        return tuple(r for r in recipes if r in having)[:CHOICES]

    async def _read_all(
        self, entry: str, recipes: Sequence[Recipe]
    ) -> dict[Recipe, frozenset[str]]:
        """The words of recipes' names and ingredients, of as many as can be read in time."""
        contents: dict[Recipe, frozenset[str]] = {}
        waiting = list(recipes)

        async def read() -> None:
            while waiting:
                recipe = waiting.pop(0)
                try:
                    lines = [i.line for i in await self.ingredients(entry, recipe)]
                except (HomeAssistantError, HomeAssistantUnavailable):
                    continue
                contents[recipe] = frozenset(w for n in (recipe.name, *lines) for w in words(n))

        try:
            async with asyncio.timeout(READ_WITHIN_S), asyncio.TaskGroup() as group:
                for _ in range(READ_AT_ONCE):
                    group.create_task(read())
        except TimeoutError:
            self._host.logger.info("read %d of %d recipes in time", len(contents), len(recipes))
        return contents

    async def ingredients(self, entry: str, recipe: Recipe) -> list[Ingredient]:
        answer = await self._call("get_recipe", {"config_entry_id": entry, "recipe_id": recipe.id})
        rows = as_list(as_dict(answer.get("recipe")).get("ingredients"))
        return [i for i in map(_ingredient, map(as_dict, rows)) if i is not None]

    async def add(self, shopping_list: str, ingredient: Ingredient) -> None:
        await self._call("add_ingredient", ingredient.item, shopping_list)


def _recipe(row: Mapping[str, object]) -> Recipe | None:
    id, name = text(row, "recipe_id"), text(row, "name")
    return Recipe(id, name) if id and name else None


def _ingredient(row: Mapping[str, object]) -> Ingredient | None:
    """None for a line that holds only the heading of those below it."""
    food, unit = as_dict(row.get("food")), as_dict(row.get("unit"))
    note = text(row, "note")
    line = text(row, "display") or text(row, "original_text")
    line = line or " ".join(filter(None, (text(food, "name"), note)))
    if not line:
        return None
    food_id = text(food, "food_id")
    if food_id is None:
        return Ingredient(spoken(line), {"note": line})
    item: dict[str, object] = {"food_id": food_id}
    if (unit_id := text(unit, "unit_id")) is not None:
        item["unit_id"] = unit_id
    quantity = row.get("quantity")
    if isinstance(quantity, int | float) and quantity > 0:
        item["quantity"] = quantity
    if note is not None:
        item["note"] = note
    return Ingredient(spoken(line), item)


def ways(recipes: Sequence[Recipe], asked: str = "") -> dict[str, str]:
    """How each of several recipes may be chosen: by its name, or by what sets it apart from
    what was asked for, such as "the vegetable one" for "Vegetable lasagne"."""
    names: dict[str, str] = {}
    parts: dict[str, list[str]] = {}
    known = words(asked)
    for recipe in recipes:
        names.setdefault(recipe.name, recipe.id)
        rest = " ".join(w for w in words(recipe.name) if not any(_alike(k, w) for k in known))
        if rest:
            parts.setdefault(rest, []).append(recipe.id)
    short = {rest: ids[0] for rest, ids in parts.items() if len(ids) == 1}
    return short | names
