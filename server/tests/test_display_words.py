"""What people may ask of any display, in Seneschal's words: the Surface API's common actions and
replies (design 12, ADR-032)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from importlib import import_module, resources
from pathlib import Path
from typing import Any, cast

import pytest
import seneschal_surface as surface
from pydantic import ValidationError
from seneschal_surface import ACTIONS, REPLIES

from seneschal.api import (
    AreaRef,
    DisplayClients,
    IntentMatch,
    Module,
    RequestContext,
    TextFact,
    ToolSpec,
    Value,
)
from seneschal.core.characters import Permissions
from seneschal.core.conversation import Reply
from seneschal.core.feedback import Exchange
from seneschal.core.ha_sentences import DEBUG
from seneschal.core.modules import NoDisplays, NoPlaces
from seneschal.modules.intent_templates import IntentTemplatesSettings, TemplateIntents
from seneschal.modules.skill_display import COMMON, DisplaySettings, DisplaySkill
from seneschal.modules.skill_homeassistant import WORDS
from tests.fakes.host import FakeHost
from tests.test_admin_api import Api
from tests.test_display import Screen, nobody_else_understands, screen
from tests.test_surface import wait_for
from tests.test_timers import house, say

__all__ = ["house"]

CTX = RequestContext(character_id="alpha", language="en-GB", text="", timezone="Europe/London")
SKILLS = (
    "calendar",
    "chat",
    "clock",
    "display",
    "feedback",
    "lists",
    "maths",
    "random",
    "reminders",
    "timers",
    "weather",
)


def named(*names: str) -> surface.ClientList:
    return surface.ClientList(
        values=tuple(
            surface.ListValue(value=f"{n}:{name}", names=(name,)) for n, name in enumerate(names)
        )
    )


LISTS = {
    "app": named("Calendar", "Recipes", "Music", "YouTube", "Lights", "Weather", "Photos"),
    "search_app": named("YouTube", "Music", "Audiobooks", "Recipes"),
    "list": named("Shopping", "To-do", "Christmas"),
    "camera": named("Front door", "Garden", "Garage"),
    "recipe": named("Lasagne", "Pancakes", "Beef stew (slow cooker)"),
    "item": named(
        "Bike repair for beginners", "Mend a puncture | Halfords UK", "Bike gears - Park Tool"
    ),
}


@dataclass
class Client:
    """A display that offers every action."""

    instance: str
    name: str
    area_id: str | None = None
    lists: Mapping[str, surface.ClientList] = field(default_factory=lambda: LISTS)
    namespace: str | None = None
    satellite_device_id: str | None = None
    connected: bool = True
    revision: int = 0
    offers: Sequence[surface.Offer] = (
        surface.Offer(id="o", kind="timer", names=("pasta",), duration=720),
    )
    commands: Mapping[str, surface.Command] = field(
        default_factory=lambda: {a: surface.Command(id=a) for a in ACTIONS}
    )


class House(FakeHost):
    """A kitchen and a hall, each with a display."""

    class Rooms(NoPlaces):
        def areas(self) -> list[AreaRef]:
            return [AreaRef(id="kitchen", name="Kitchen"), AreaRef(id="hall", name="Hall")]

    @property
    def places(self) -> NoPlaces:
        return self.Rooms()

    def show(self, *clients: Client) -> None:
        class Shown(NoDisplays):
            def clients(self) -> list[Any]:
                return list(clients)

        screens: DisplayClients = Shown()
        self.screens = screens


def skills() -> dict[str, type[Module[Any]]]:
    found: dict[str, type[Module[Any]]] = {}
    for name in SKILLS:
        module = import_module(f"seneschal.modules.skill_{name}")
        for made in vars(module).values():
            if isinstance(made, type) and issubclass(made, Module):
                kind = cast(type[Module[Any]], made)
                if kind.__module__ == module.__name__:
                    found[name] = kind
    assert found.keys() == set(SKILLS)
    return found


def understands(*clients: Client) -> TemplateIntents:
    """Everything Seneschal understands with these displays: every skill's sentences together."""
    host = House()
    host.show(*clients)
    display = DisplaySkill(host, DisplaySettings())
    tools: dict[str, ToolSpec] = {spec.id: spec for spec in display.runtime_tools()}
    sources: dict[str, dict[str, str]] = {}
    for name, skill in skills().items():
        tools |= {spec.id: spec for spec in skill.manifest().tools}
        folder = resources.files(skill.__module__) / "sentences"
        sources[f"module {name}"] = {"en": (folder / "en.json").read_text("utf-8")}
    recognizer = TemplateIntents(host, IntentTemplatesSettings())
    assert recognizer.load_sentences(sources, tools) == ()
    recognizer.set_slot_lists(display.runtime_lists())
    return recognizer


HOUSE = understands(Client("kitchen", "Kitchen display", "kitchen"), Client("hall", "Hall", "hall"))


def matches(text: str) -> list[IntentMatch]:
    """The tools a request is for, when no timer was just spoken of: "it" would be that."""
    return [
        match
        for match in HOUSE.recognize(text, CTX)
        if not (match.tool_id.startswith("core.timers.") and "it" in match.arguments)
    ]


def meant(text: str) -> tuple[str, dict[str, Value]] | None:
    """The first tool a request is for, and its arguments."""
    found = matches(text)
    return (found[0].tool_id, found[0].arguments) if found else None


# The words.


@pytest.mark.parametrize(
    ("said", "action"), [(said, a.id) for a in ACTIONS.values() for said in a.examples]
)
def test_what_the_catalogue_says_people_may_say(said: str, action: str) -> None:
    found = [match.tool_id for match in matches(said)]
    # These two may be for a sound first.
    assert found[:1] == [action] or (said in ("stop", "mute") and action in found)


#: The action each request is for, with its arguments.
SAID: dict[str, dict[str, dict[str, Value]]] = {
    "core.app.close": {
        "close this": {},
        "could you close it please": {},
        "exit": {},
        "close youtube": {"app": "youtube"},
        "close that on the hall display": {"display": "hall display"},
    },
    "core.app.open": {
        "could you open the calendar for me, please": {"app": "calendar"},
        "bring up the calendar": {"app": "calendar"},
        "switch to the music app": {"app": "music"},
        "take me to the photos": {"app": "photos"},
        "show us the weather": {"app": "weather"},
        "launch youtube on the hall panel": {"app": "youtube", "display": "hall panel"},
        "on the kitchen display, open the calendar": {
            "app": "calendar",
            "display": "kitchen display",
        },
        "open the calendar in the hall": {"app": "calendar", "display": "hall"},
        "open the calendar on this screen": {"app": "calendar"},
        "open the calendar here": {"app": "calendar"},
        "go back to the recipes": {"app": "recipes"},
        "take me back to the calendar": {"app": "calendar"},
    },
    "core.camera.show": {
        "show me the garage camera": {"camera": "garage"},
        "is anyone at the front door": {"camera": "front door"},
        "what's happening in the garden": {"camera": "garden"},
    },
    "core.item.open": {
        "play the first video": {"item": "first"},
        "second one": {"item": "second"},
        "open number two": {"item": "number two"},
        "the top one": {"item": "top"},
        "put the last one on": {"item": "last"},
        "I'll have the second one": {"item": "second"},
        "play the one from halfords": {"item": "halfords"},
        "watch the park tool video": {"item": "park tool"},
        "play the video about gears": {"item": "gears"},
        "bike repair for beginners": {"item": "bike repair for beginners"},
    },
    "core.list.open": {
        "show me my to-do list": {"list": "to-do"},
        "open the christmas list": {"list": "christmas"},
    },
    "core.meal.open": {
        "open today's lunch": {"meal": "lunch"},
        "show me the recipe for tonight's tea": {"meal": "dinner"},
        "show me tonight's recipe": {"meal": "dinner"},
    },
    "core.media.next": {
        "next track": {},
        "play the next episode": {},
        "skip that": {},
        "skip this song": {},
        "skip a song": {},
        "play the next one": {},
        "move on to the next track": {},
        "change the song": {},
        "play another song": {},
        "put on a different track": {},
        "play another one": {},
        "next channel": {},
    },
    "core.media.pause": {
        "pause it": {},
        "please pause the music": {},
        "pause this video": {},
        "pause the kitchen display": {"display": "kitchen display"},
    },
    "core.media.previous": {
        "play the previous song": {},
        "go back a chapter": {},
        "go back one song": {},
        "skip back a track": {},
        "go back to the last song": {},
        "play the last song again": {},
    },
    "core.media.resume": {
        "play": {},
        "continue": {},
        "unpause the film": {"kind": "video"},
        "resume my book": {"kind": "book"},
        "resume the radio": {"kind": "radio"},
        "play the music again": {"kind": "music"},
        "continue the episode": {},
        "carry on watching": {},
        "resume the hall": {"display": "hall"},
    },
    "core.media.stop": {
        "stop playing": {},
        "turn off the music": {},
        "turn the radio off": {},
        "stop the music in the kitchen": {"display": "kitchen"},
    },
    "core.recipe.amount": {
        "how much flour do we need": {"ingredient": "flour"},
        "how much brown sugar goes in": {"ingredient": "brown sugar"},
        "how much butter do I need for this": {"ingredient": "butter"},
        "how many eggs go in this": {"ingredient": "eggs"},
        "how much sugar is in it": {"ingredient": "sugar"},
        "how much milk should I use in this recipe": {"ingredient": "milk"},
        "how much cheese goes in the lasagne": {"ingredient": "cheese", "recipe": "lasagne"},
        "how much butter for the tomato soup": {"ingredient": "butter", "recipe": "tomato soup"},
        "what quantity of flour do we need for fish and chips": {
            "ingredient": "flour",
            "recipe": "fish and chips",
        },
    },
    "core.recipe.back": {
        "go back one step": {},
        "read the previous step": {},
        "go back to the last step": {},
        "what was the last step again": {},
    },
    "core.recipe.go": {
        "skip ahead to step 5": {"step": 5},
        "go back to step number two": {"step": 2},
        "read me step four again": {"step": 4},
        "what's step twelve": {"step": 12},
        "step six": {"step": 6},
        "go to the third step": {"step": 3},
        "what was the 1st step": {"step": 1},
        "start the recipe from the beginning": {"step": 1},
        "start cooking over again": {"step": 1},
        "go back to the start of the recipe": {"step": 1},
        "jump to step three on the kitchen display": {"step": 3, "display": "kitchen display"},
    },
    "core.recipe.ingredients": {
        "what are the ingredients": {},
        "what ingredients do I need": {},
        "what's in it": {},
        "read me the ingredients for this step": {"step": True},
        "what do I need for this recipe": {},
        "what are the ingredients for beef stew": {"recipe": "beef stew"},
        "what do I need to make some pancakes": {"recipe": "pancakes"},
    },
    "core.recipe.next": {
        "go on to the next step": {},
        "what's the next step": {},
        "skip this step": {},
        "and then what": {},
    },
    "core.recipe.open": {
        "show me the recipe for lasagne": {"recipe": "lasagne"},
        "what's the recipe for beef stew": {"recipe": "beef stew"},
        "I want to make some pancakes": {"recipe": "pancakes"},
    },
    "core.recipe.read": {
        "read the step again": {},
        "say that again": {},
        "which step am I on": {},
        "start cooking": {},
        "let's get cooking": {},
        "I'm ready to cook": {},
        "start the recipe": {},
        "carry on with the recipe": {},
        "how many steps are left": {},
        "how many more steps are there": {},
        "how many steps does this recipe have": {},
    },
    "core.recipe.search": {
        "find me a chicken recipe": {"query": "chicken"},
        "show me some recipes with chicken": {"query": "chicken"},
        "search the recipes for fish pie": {"query": "fish pie"},
        "do we have any leek recipes": {"query": "leek"},
        "what can we cook with these leeks": {"query": "leeks"},
    },
    "core.screen.back": {
        "back": {},
        "previous": {},
        "go back a page": {},
        "previous photo": {},
        "go back to the last one": {},
        "go back to the last page": {},
    },
    "core.screen.home": {
        "take me back to the home screen": {},
        "home screen": {},
        "show me the main menu": {},
    },
    "core.screen.next": {
        "next one": {},
        "on to the next one": {},
        "the next page please": {},
        "more": {},
    },
    "core.screen.off": {
        "switch the display off": {},
        "screen off": {},
        "turn off the hall display": {"display": "hall display"},
        "turn off the screen in the kitchen": {"display": "kitchen"},
    },
    "core.screen.on": {
        "wake up the screen": {},
        "wake the kitchen display up": {"display": "kitchen display"},
        "turn on the kitchen screen": {"display": "kitchen screen"},
    },
    "core.screen.scroll": {
        "scroll": {"direction": "down"},
        "page up": {"direction": "up"},
        "scroll a bit further down": {"direction": "down"},
        "scroll to the bottom of the page": {"direction": "bottom"},
        "take me back to the top": {"direction": "top"},
        "go back to the start": {"direction": "top"},
    },
    "core.search": {
        "search youtube for bike repairs on the kitchen display": {
            "query": "bike repairs",
            "app": "youtube",
            "display": "kitchen display",
        },
        "find me bike repairs on youtube": {"query": "bike repairs", "app": "youtube"},
        "open youtube and search for cats": {"query": "cats", "app": "youtube"},
        "search the audiobooks for Emma": {"query": "Emma", "app": "audiobooks"},
        "search for bike repairs": {"query": "bike repairs"},
        "find some videos of cats": {"query": "cats", "kind": "video"},
        "search for videos about bike repairs": {"query": "bike repairs", "kind": "video"},
        "look for audiobooks by Jane Austen": {"query": "Jane Austen", "kind": "book"},
        "find me a book called Emma": {"query": "Emma", "kind": "book"},
        "show me the albums by Abba": {"query": "Abba", "kind": "music"},
        "look up podcasts about space": {"query": "space", "kind": "podcast"},
        "do we have any audiobooks by H. G. Wells?": {"query": "H. G. Wells", "kind": "book"},
        "are there any podcasts about space": {"query": "space", "kind": "podcast"},
        "what albums do we have by Abba": {"query": "Abba", "kind": "music"},
        "look for books by Jane Austen on youtube": {
            "query": "books by Jane Austen",
            "app": "youtube",
        },
    },
    "core.search.play": {
        "play abba on youtube": {"query": "abba", "app": "youtube"},
        "open youtube and play cats": {"query": "cats", "app": "youtube"},
        "play me a video about space": {"query": "space", "kind": "video"},
        "watch a film with trains": {"query": "trains", "kind": "video"},
    },
    "core.sound.silence": {
        "shut up": {},
        "stop the alarm": {},
        "stop the timer": {},
        "silence the doorbell": {},
        "turn that noise off": {},
    },
    "core.volume.down": {
        "make it a bit quieter": {},
        "volume down": {},
        "lower the volume": {},
        "turn the music back down": {},
        "turn it down by ten percent": {"percent": 10},
        "turn the hall down a bit": {"display": "hall"},
        "turn the display down": {},
        "turn down the kitchen display by two": {"display": "kitchen display", "percent": 20},
    },
    "core.volume.mute": {
        "turn the sound off": {},
        "turn off the volume": {},
        "sound off": {},
        "mute the music": {},
        "silence the music": {},
        "mute the hall": {"display": "hall"},
        "mute the display": {},
    },
    "core.volume.set": {
        "set the volume to 5": {"percent": 50},
        "volume to seven": {"percent": 70},
        "set the volume to 5 percent": {"percent": 5},
        "set volume to 30%": {"percent": 30},
        "volume 45": {"percent": 45},
        "turn it down to twenty percent": {"percent": 20},
        "turn it up to eight": {"percent": 80},
        "set it to 30 percent": {"percent": 30},
        "turn the volume up to eight": {"percent": 80},
        "full volume": {"percent": 100},
        "set the volume to half": {"percent": 50},
    },
    "core.volume.unmute": {
        "unmute it": {},
        "un-mute": {},
        "turn the sound on": {},
        "turn the volume back on": {},
        "sound on": {},
        "put the sound back on": {},
        "bring the sound back": {},
        "unmute the hall display": {"display": "hall display"},
    },
    "core.volume.up": {
        "louder": {},
        "make it louder": {},
        "turn it back up": {},
        "bring the volume back up a bit": {},
        "turn the music up in the hall": {"display": "hall"},
        "turn it up by two": {"percent": 20},
        "turn the kitchen display up": {"display": "kitchen display"},
        "turn the hall back up": {"display": "hall"},
    },
    "core.display.accept_offer": {
        "start the timer": {"kind": "timer"},
        "start the pasta timer": {"kind": "timer", "offer": "pasta"},
    },
}


@pytest.mark.parametrize(
    ("said", "action", "arguments"),
    [(said, a, arguments) for a, group in SAID.items() for said, arguments in group.items()],
)
def test_what_people_say(said: str, action: str, arguments: dict[str, Value]) -> None:
    assert meant(said) == (action, arguments)


@pytest.mark.parametrize(
    "said",
    [
        # The home's, though a display has a camera, a room or an app of that name.
        "open the front door",
        "open the garage",
        "close the garage door",
        "turn off the kitchen",
        "turn off the hall",
        "turn off the lights",
        "turn the lights back up",
        "turn on the kitchen light",
        "turn off the tv",
        "turn up the heating",
        "set the temperature to 20 degrees",
        "stop the washing machine",
        "start the dishwasher",
        # What someone may have made a routine of.
        "go to sleep",
        "wake up",
        "good night",
        # A speaker's, a list's or a timer's.
        "play abba",
        "play music",
        "play some music in the kitchen",
        "play the radio",
        "play my playlist",
        "add milk to the shopping list",
        "what's on the shopping list",
        "pause the timer",
        "cancel the pasta timer",
        "set a timer for ten minutes",
        "play this in the hall",
        "how much time is left on the timer",
        # Not an ingredient.
        "how many people live in France",
        "how much does it cost",
        "how many days until Christmas",
        "how many calories are in an apple",
        "how much longer",
        "how many steps did I take today",
        # By so much time, not to what comes next.
        "skip ahead",
        "skip back",
        "go back thirty seconds",
        # The music's, or nothing in particular.
        "start again",
        "start from the beginning",
        "I'm ready",
        "let's go",
        # Songs.
        "play last christmas",
        "play back to black",
        "play another one bites the dust",
        "play the next episode of the archers",
        # Nothing in particular.
        "turn the sound",
        "set it to nine",
        "change it to 8",
        "yes",
        "no",
        "show me",
        "what time is it",
        "what's five plus three",
        "make a note",
        "read me a story",
    ],
)
def test_what_is_not_for_a_display(said: str) -> None:
    assert not [m for m in HOUSE.recognize(said, CTX) if m.tool_id in ACTIONS]


#: A house with a display that knows any recipe by its name.
COOKS = understands(
    Client("hall", "Hall", "hall"),
    Client(
        "kitchen",
        "Kitchen display",
        "kitchen",
        lists={**LISTS, "recipe": surface.ClientList(wildcard=True)},
    ),
)


def test_any_recipe_can_be_named_where_a_display_takes_any() -> None:
    asked = "how do I make a fish pie"
    assert meant(asked) is None
    for said in (asked, "open the fish pie recipe", "show me the recipe for fish pie"):
        [found, *_] = COOKS.recognize(said, CTX)
        assert (found.tool_id, found.arguments) == ("core.recipe.open", {"recipe": "fish pie"})


#: What is for a display once Home Assistant has not understood it.
LAST: dict[str, dict[str, dict[str, Value]]] = {
    "core.list.open": {
        "what's on the shopping list": {"list": "shopping"},
        "what do we have on my to-do list": {"list": "to-do"},
        "read me the christmas list": {"list": "christmas"},
    },
    "core.meal.open": {
        "what's for dinner": {"meal": "dinner"},
        "what's for tea tonight": {"meal": "dinner"},
        "what's today's lunch": {"meal": "lunch"},
        "what are we having for pudding": {"meal": "dessert"},
        "what are we eating tonight": {"meal": "dinner"},
    },
    "core.recipe.amount": {
        "how much butter is in the fish pie": {"ingredient": "butter", "recipe": "fish pie"},
        "how many eggs are there in the pancakes": {"ingredient": "eggs", "recipe": "pancakes"},
    },
    "core.recipe.ingredients": {"what's in the fish pie": {"recipe": "fish pie"}},
    "core.recipe.open": {
        "open the fish pie": {"recipe": "fish pie"},
        "could you show me the tomato soup, please": {"recipe": "tomato soup"},
        "go back to the fish pie": {"recipe": "fish pie"},
        "bring up fish pie on the kitchen display": {
            "recipe": "fish pie",
            "display": "kitchen display",
        },
        "I'd like to make a fish pie": {"recipe": "fish pie"},
        "let's start making the fish pie": {"recipe": "fish pie"},
    },
}


@pytest.mark.parametrize(
    ("said", "action", "arguments"),
    [(said, a, arguments) for a, group in LAST.items() for said, arguments in group.items()],
)
def test_what_is_tried_last(said: str, action: str, arguments: dict[str, Value]) -> None:
    [found, *_] = COOKS.recognize_last(said, CTX)
    assert (found.tool_id, found.arguments) == (action, arguments)
    # Before that it is nobody's, so that the home is asked.
    assert not [m for m in COOKS.recognize(said, CTX) if m.tool_id in ACTIONS]


@pytest.mark.parametrize(
    "said",
    [
        "open it",
        "show me that",
        "what's in it",
        "go to bed",
        "go to sleep",
        "start the dishwasher",
        "turn on the lasagne",
        "what's on tonight",
        "what's for sale",
        "good night",
    ],
)
def test_what_is_not_for_a_display_even_then(said: str) -> None:
    assert not [m for m in COOKS.recognize_last(said, CTX) if m.tool_id in ACTIONS]


# The catalogue.


def test_every_action_has_words_and_every_reply_a_line() -> None:
    folder = resources.files("seneschal.modules.skill_display") / "sentences"
    words = json.loads((folder / "en.json").read_text("utf-8"))
    assert words["intents"].keys() == {*ACTIONS, "core.display.accept_offer"}

    def give(*lists: str) -> set[str]:
        """What the sentences can give for an argument that has these lists."""
        values = [v for name in lists for v in words["lists"][name]["values"]]
        return {v if isinstance(v, str) else v["out"] for v in values}

    assert set(ACTIONS["core.meal.open"].values["meal"]) == give("display_meal")
    directions = give("display_direction", "display_edge")
    assert set(ACTIONS["core.screen.scroll"].values["direction"]) == directions
    kinds = give("display_kind", "display_radio")
    assert set(ACTIONS["core.media.resume"].values["kind"]) == kinds
    for action in ("core.search", "core.search.play"):
        assert set(ACTIONS[action].values["kind"]) == give("display_things")
    for action in ACTIONS.values():
        assert action.id.startswith("core.")
        assert set(action.lists.values()) <= action.arguments.keys(), action.id
        assert all(action.arguments[a].startswith("string") for a in action.lists.values())
        assert action.values.keys() <= action.arguments.keys() - set(action.lists.values())
        assert action.passes or not action.silences, action.id
    for reply in REPLIES.values():
        assert reply.key.startswith("core.")
        used = set(re.findall(r"\{(\w+)\}", reply.lines["en"]))
        assert used <= {n for n, f in reply.facts.items() if not f.optional}, reply.key
    # The pack editor shows an example of every fact.
    assert all(f.example is not None for spec in COMMON for f in spec.facts.values())


def test_the_guide_names_every_action_and_reply() -> None:
    guide = (Path(surface.__file__).parents[1] / "README.md").read_text("utf-8")
    named = set(re.findall(r"`(core\.[a-z_.]+)`", guide))
    assert named == {*ACTIONS, *REPLIES}


def test_an_action_is_declared_by_its_id_alone() -> None:
    own = surface.CommandOutcome(key="testhub.busy", lines={"en": "Busy."})
    command = surface.Command(id="core.app.open", outcomes=(own,), person=True)
    assert (command.arguments, command.passes) == ({"app": "string"}, False)
    assert surface.Command(id="core.media.pause").passes
    # What a client sends, and Seneschal remembers, holds none of what is Seneschal's.
    written = json.loads(command.model_dump_json())
    assert written.keys() == {"id", "outcomes", "person"}
    assert surface.Command.model_validate(written) == command
    # One written out in full, with nothing in it, is the same.
    blank: dict[str, Any] = {"arguments": {}, "sentences": {}, "description": ""}
    assert surface.Command.model_validate({**written, **blank, "passes": False}) == command


@pytest.mark.parametrize(
    "command",
    [
        {"id": "core.app.levitate"},
        {"id": "core.app.open", "sentences": {"en": ["open {app}"]}},
        {"id": "core.app.open", "arguments": {"name": "string"}},
        {"id": "core.app.open", "passes": True},
        {"id": "open", "outcomes": [{"key": "core.app.opened", "facts": {"app": "text"}}]},
    ],
)
def test_what_is_seneschals_is_not_declared(command: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        surface.Command.model_validate(command)


# On a display.


async def offering(api: Api, name: str, *actions: str, **where: Any) -> Screen:
    """A display that offers these actions, among others of its own."""
    found = await screen(api, f"{name.capitalize()} display", name, **where)
    await found.display.declare([surface.Command(id=a) for a in actions])
    await wait_for(lambda: set(actions) <= api.core.modules.tools().keys())
    return found


def asked(found: Screen) -> list[tuple[str, dict[str, Value]]]:
    """What a display was asked to do since last looked."""
    invoked = [(i.command, dict(i.arguments)) for i in found.invoked]
    found.invoked.clear()
    return invoked


#: What a speaker can do too, which may be asked with no display there.
SOUND = {a for a in ACTIONS if a.startswith(("core.media.", "core.volume."))}


async def test_displays_share_an_actions_tool(house: Api) -> None:
    tools = house.core.modules.tools
    assert ACTIONS.keys() & tools().keys() == SOUND
    kitchen = await offering(house, "kitchen", "core.app.open", device="dev-ka")
    hall = await offering(house, "hall", "core.app.open", device="dev-hall")
    calendar = surface.ListValue(value="agenda", names=("Calendar",))
    await kitchen.display.set_lists({"app": surface.ClientList(values=(calendar,))})
    await hall.display.set_lists({"app": named("Calendar", "Doorbell")})
    assert [t for t in tools() if t.endswith("app.open")] == ["core.app.open"]
    # Each knows its apps by its own values.
    kitchen.answer = surface.CommandResult(
        status="done", outcome="core.app.opened", facts={"app": "Calendar"}
    )
    reply = await say(house, "could you open the calendar please", "dev-ka")
    assert reply.outcome_key == "core.app.opened"
    assert "Calendar" in reply.text
    assert asked(kitchen) == [("core.app.open", {"app": "agenda"})]
    await say(house, "open the calendar", "dev-hall")
    await say(house, "open the doorbell on the hall screen", "dev-ka")
    assert asked(hall) == [
        ("core.app.open", {"app": "0:Calendar"}),
        ("core.app.open", {"app": "1:Doorbell"}),
    ]
    # One that only the other room's display has is not for this one, nor is one switched off.
    nobody_else_understands(house)
    assert (await say(house, "open the doorbell", "dev-ka")).outcome_key == "core.display.no_client"
    await house.core.set_display_voice("kitchen", ("core.app.open",), 0, "test")
    reply = await say(house, "open the calendar", "dev-ka")
    assert reply.outcome_key == "core.display.no_client"
    assert asked(kitchen) == []
    await say(house, "open the calendar", "dev-hall")
    assert len(asked(hall)) == 1
    # With no display left that offers it, nobody understands it.
    await hall.display.declare((), ["core.app.open"])
    await wait_for(lambda: "core.app.open" not in tools())
    assert (await say(house, "open the calendar", "dev-hall")).outcome_key == "core.ha.no_match"


async def test_a_display_decides_what_an_action_is_about(house: Api) -> None:
    kitchen = await offering(
        house, "kitchen", "core.app.close", "core.search", "core.volume.set", device="dev-ka"
    )
    await kitchen.display.set_lists({"app": named("Calendar"), "search_app": named("YouTube")})
    # What it says is on the screen is for commands of its own.
    await kitchen.display.set_context({"app": "0:Calendar", "widget": "w-1"})
    await say(house, "close that", "dev-ka")
    await say(house, "search for bike repairs", "dev-ka")
    await say(house, "search youtube for bike repairs", "dev-ka")
    await say(house, "volume five", "dev-ka")
    assert asked(kitchen) == [
        ("core.app.close", {}),
        ("core.search", {"query": "bike repairs"}),
        ("core.search", {"query": "bike repairs", "app": "0:YouTube"}),
        ("core.volume.set", {"percent": 50}),
    ]


async def test_what_sounds_like_a_recipe_is_the_homes_first(
    house: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    kitchen = await offering(house, "kitchen", "core.recipe.open", device="dev-ka")
    await kitchen.display.declare([surface.Command(id="core.recipe.open")], replace=True)
    await wait_for(lambda: "core.display.kitchen.close" not in house.core.modules.tools())
    await kitchen.display.set_lists({"recipe": surface.ClientList(wildcard=True)})
    kept: list[Exchange] = []

    def keep(_place: str | None, exchange: Exchange) -> None:
        kept.append(exchange)

    monkeypatch.setattr(house.core.conversation, "_remember", keep)

    async def opens(words: str = "open the lasagne", device: str = "dev-ka") -> tuple[str, str]:
        """The reply's outcome, and the tool that it is from."""
        reply = await say(house, words, device)
        tool = kept[-1].tool
        assert tool is not None
        return reply.outcome_key, tool

    def answers(status: str, outcome: str | None = None, **more: Any) -> None:
        kitchen.answer = surface.CommandResult.model_validate(
            {"status": status, "outcome": outcome, **more}
        )

    lasagne = {"recipe": "lasagne"}
    # Something at home may be called that, or someone may have a sentence for it.
    theirs = {"source": "custom", "match": True, "intent": {"name": "Theirs"}}
    house.ha.handlers[DEBUG] = lambda _msg: {"results": [theirs]}
    assert await opens() == ("core.ha.done", "core.ha.delegate")
    assert asked(kitchen) == []
    for code in ("no_intent_match", "no_valid_targets"):
        nobody_else_understands(house, code)
        answers("done", "core.recipe.opened", facts={"recipe": "Beef lasagne"})
        for words in ("Isabeau, open the lasagne", "I'm hungry, show me the lasagne"):
            assert await opens(words) == ("core.recipe.opened", "core.recipe.open")
            assert asked(kitchen) == [("core.recipe.open", lasagne)]
    # It may ask which, as at any other time.
    two = named("Beef lasagne", "Vegetable lasagne").values
    answers("ask", argument="recipe", choices=two)
    assert await opens() == ("core.display.which", "core.recipe.open")
    answers("done", "core.recipe.opened", facts={"recipe": "Vegetable lasagne"})
    assert (await opens("the vegetable one"))[0] == "core.recipe.opened"
    assert asked(kitchen) == [
        ("core.recipe.open", lasagne),
        ("core.recipe.open", {"recipe": "1:Vegetable lasagne"}),
    ]
    # What it does not know either was perhaps for the home, whose answer it then is.
    answers("passed", "core.recipe.unknown", facts=lasagne)
    assert await opens() == ("core.ha.error.no_valid_targets", "core.ha.delegate")
    assert asked(kitchen) == [("core.recipe.open", lasagne)]
    # One that has passed it on already is not asked again.
    assert await opens("open the lasagne recipe") == ("core.recipe.unknown", "core.recipe.open")
    assert asked(kitchen) == [("core.recipe.open", lasagne)]
    # In a room without the display it is only for the home.
    assert (await opens(device="dev-hall"))[1] == "core.ha.delegate"
    assert asked(kitchen) == []
    # And the panel says so of a sentence that is tried.
    for text, last in (("open the lasagne", "core.recipe.open"), ("open the lasagne recipe", None)):
        tried = {"text": text, "locale": "en"}
        _, out = await house.call("POST", "/api/admin/sentences/try", tried)
        assert out["last_resort"] == last, text


async def test_amounts_are_said_in_full(house: Api) -> None:
    kitchen = await offering(house, "kitchen", "core.recipe.go", device="dev-ka")

    async def reads(outcome: str, **facts: Any) -> str:
        kitchen.answer = surface.CommandResult.model_validate(
            {"status": "done", "outcome": outcome, "facts": {"recipe": "Pancakes", **facts}}
        )
        return (await say(house, "go to step three", "dev-ka")).text

    step = {"step": 3, "steps": 4, "text": "Fry in 1½ tbsp oil for 2-3 min."}
    said = "Step 3 of 4: Fry in 1 and a half tablespoons oil for 2 to 3 minutes."
    assert await reads("core.recipe.step", **step) == said
    assert asked(kitchen) == [("core.recipe.go", {"step": 3})]
    everything = await reads("core.recipe.ingredients", ingredients=["200g flour", "½ tsp salt"])
    assert everything == "For Pancakes, you'll want 200 grams flour and half a teaspoon salt."
    # What a name or a title holds is no amount.
    assert "7g Pancakes" in await reads("core.recipe.opened", recipe="7g Pancakes")
    # Nor are they English in another language.
    kitchen.answer = surface.CommandResult.model_validate(
        {"status": "done", "outcome": "core.recipe.step", "facts": {"recipe": "Pancakes", **step}}
    )
    skill = house.core.modules.instance("core.skill.display")
    assert isinstance(skill, DisplaySkill)
    context = CTX.model_copy(update={"language": "de-DE", "device_id": "dev-ka"})
    outcome = await skill.run("core.recipe.go", {"step": 3}, context)
    assert outcome.facts["text"] == TextFact(value="Fry in 1½ tbsp oil for 2-3 min.")


async def test_a_reply_any_display_may_give(house: Api) -> None:
    kitchen = await offering(house, "kitchen", "core.recipe.next", device="dev-ka")

    async def next_step(**answer: Any) -> Reply:
        kitchen.answer = surface.CommandResult.model_validate(answer)
        return await say(house, "next step", "dev-ka")

    nobody_else_understands(house)
    facts = {"recipe": "Lasagne", "step": 2, "steps": 8, "text": "Chop 2 onions."}
    reply = await next_step(status="done", outcome="core.recipe.step", facts=facts)
    assert reply.text == "Step 2 of 8: Chop 2 onions."
    # The display need not say it in its own words, even for a character that has none.
    pack = json.loads(house.core.packs("isabeau")["en"])
    del pack["core.recipe.last_step"]
    status, out = await house.call(
        "PUT", "/api/admin/characters/isabeau/packs/en", {"text": json.dumps(pack)}
    )
    assert status == 200, out
    last = {"outcome": "core.recipe.last_step", "facts": {"recipe": "Lasagne"}}
    reply = await next_step(status="refused", **last)
    assert reply.outcome_key == "core.recipe.last_step"
    assert reply.text.endswith("That was the last step of Lasagne.")
    # While it cannot be done, it says so without being asked.
    asked(kitchen)
    none_open = {"core.recipe.next": surface.Said(outcome="core.recipe.none_open")}
    await kitchen.display.set_availability({}, none_open)
    reply = await say(house, "next step", "dev-ka")
    assert reply.outcome_key == "core.recipe.none_open"
    assert asked(kitchen) == []
    _, listed = await house.call("GET", "/api/admin/displays")
    [shown] = [c for c in listed["displays"][0]["commands"] if c["id"] == "core.recipe.next"]
    assert shown["unavailable"] == ""


@pytest.mark.parametrize(
    ("said", "outcome", "line"),
    [
        ("pause the video", "core.ha.done.paused", "Paused."),
        ("carry on", "core.ha.done.resumed", "Where were we? Playing on."),
        ("skip this one", "core.ha.done.next", "Next one."),
        ("go back a track", "core.ha.done.previous", "Back one."),
        ("stop the music", "core.media.stopped", "Silence. How civilised."),
        ("turn it up", "core.ha.done.volume_up", "Louder."),
        ("turn it down", "core.ha.done.volume_down", "Quieter."),
        ("set the volume to 40 percent", "core.ha.done.volume_set", "Volume at 40 percent."),
        ("mute the video", "core.ha.done.muted", "Hushed."),
        ("turn the sound back on", "core.ha.done.unmuted", "Sound's back."),
        ("turn off the alarm", "core.sound.stopped", "There. Peace and quiet."),
        ("turn off the screen", "core.display.done", "There we are."),
    ],
)
async def test_what_a_display_did_is_said_as_of_a_speaker(
    house: Api, said: str, outcome: str, line: str
) -> None:
    kitchen = await offering(house, "kitchen", *ACTIONS, device="dev-ka")
    kitchen.answer = surface.CommandResult(status="done")
    reply = await say(house, said, "dev-ka")
    assert reply.outcome_key == outcome
    assert not reply.continue_conversation
    # One of the lines Isabeau has for it.
    lines = {(await say(house, said, "dev-ka")).text for _ in range(8)} | {reply.text}
    assert line in lines


async def test_an_actions_outcomes_can_all_be_worded(house: Api) -> None:
    await offering(house, "kitchen", *ACTIONS, device="dev-ka")
    known = {e.key for e in house.core.outcome_catalogue()}
    for tool_id, (_module, spec) in house.core.modules.tools().items():
        if tool_id in ACTIONS:
            assert set(spec.outcomes) <= known, tool_id


async def test_why_there_is_nothing_to_do_is_said_in_words_that_fit(house: Api) -> None:
    kitchen = await offering(house, "kitchen", *ACTIONS, device="dev-ka")
    await kitchen.display.set_lists({"app": named("Calendar")})
    nobody_else_understands(house)
    for said, outcome, line in (
        ("be quiet", "core.sound.nothing_sounding", "It's quiet already."),
        ("skip this one", "core.media.cannot_skip", "I'm afraid this one can't be skipped."),
        ("unmute", "core.volume.not_muted", "The sound is on already."),
        (
            "carry on",
            "core.media.nothing_paused",
            "There's nothing paused to carry on with, I'm afraid.",
        ),
    ):
        kitchen.answer = surface.CommandResult(status="passed", outcome=outcome)
        reply = await say(house, said, "dev-ka")
        assert (reply.outcome_key, reply.text) == (outcome, line)
    kitchen.answer = surface.CommandResult(
        status="passed", outcome="core.app.not_open", facts={"app": "Calendar"}
    )
    reply = await say(house, "close the calendar", "dev-ka")
    assert reply.text == "Calendar isn't open, so there's nothing to put away."


QUIET = surface.CommandResult(status="passed")
SOUNDS = ("core.sound.silence", "core.media.stop")


async def test_one_stop_ends_every_sound_before_any_music(house: Api) -> None:
    beside = await offering(house, "beside", *SOUNDS, device="dev-ka")
    across = await offering(house, "across", *SOUNDS, area_id="kitchen")
    hall = await offering(house, "hall", *SOUNDS, area_id="hall")
    everywhere = (beside, across, hall)
    # Alarms on both the kitchen's displays, whichever satellite heard it.
    reply = await say(house, "stop", "dev-ka")
    assert reply.outcome_key == "core.sound.stopped"
    assert not reply.continue_conversation
    silenced: list[tuple[str, dict[str, Value]]] = [("core.sound.silence", {})]
    assert [asked(each) for each in everywhere] == [silenced, silenced, []]
    # On one of them: the other's "nothing here" is not said, nor that it could not end its own.
    across.answer = surface.CommandResult(status="done", outcome="core.sound.silenced")
    for beside.answer in (QUIET, surface.CommandResult(status="refused")):
        reply = await say(house, "be quiet", "dev-ka")
        assert reply.outcome_key == "core.sound.silenced"
        assert [asked(each) for each in everywhere] == [silenced, silenced, []]
    # On the one it names.
    await say(house, "stop the alarm on the hall display", "dev-ka")
    assert [asked(each) for each in everywhere] == [[], [], silenced]
    # With nothing sounding, it is for what plays, and then for a speaker.
    nothing = surface.Said(outcome="core.media.nothing_playing")
    silent = {"core.sound.silence": surface.Said(outcome="core.media.nothing_playing")}
    for each in (beside, across):
        each.answer = surface.CommandResult(status="done")
        await each.display.set_availability({}, silent)
    assert (await say(house, "stop", "dev-ka")).outcome_key == "core.media.stopped"
    assert [asked(each) for each in everywhere] == [[("core.media.stop", {})], [], []]
    for each in (beside, across):
        await each.display.set_availability({}, {**silent, "core.media.stop": nothing})
    assert (await say(house, "stop", "dev-ka")).outcome_key == "core.ha.done"
    nobody_else_understands(house)
    reply = await say(house, "stop", "dev-ka")
    assert reply.outcome_key == "core.media.nothing_playing"
    assert [asked(each) for each in everywhere] == [[], [], []]


async def test_stop_ends_a_sound_before_a_conversation(house: Api) -> None:
    kitchen = await offering(house, "kitchen", *SOUNDS, device="dev-ka")
    question = surface.CommandResult(
        status="ask",
        argument="recipe",
        choices=tuple(surface.ListValue(value=n, names=(n,)) for n in ("beef", "fish")),
    )
    kitchen_lists = {"recipe": named("Pie")}
    await kitchen.display.set_lists(kitchen_lists)

    async def stopped() -> str:
        kitchen.answer = question
        assert (await say(house, "open pie", "dev-ka")).continue_conversation
        asked(kitchen)
        kitchen.answer = surface.CommandResult(status="done", outcome="core.sound.silenced")
        return (await say(house, "stop", "dev-ka")).outcome_key

    assert await stopped() == "core.sound.silenced"
    assert asked(kitchen) == [("core.sound.silence", {})]
    # The question is over all the same.
    assert (await say(house, "beef", "dev-ka")).outcome_key == "core.ha.done"
    # With nothing sounding, "stop" is for the conversation, and never for the music.
    quiet = surface.Said(outcome="core.media.nothing_playing")
    await kitchen.display.set_availability({}, {"core.sound.silence": quiet})
    assert await stopped() == "core.ask.cancelled"
    assert asked(kitchen) == []
    # Anyone may end a sound, whatever the character may do.
    await kitchen.display.set_availability({})
    denied = Permissions(denied_tools=("core.sound.silence",))
    character = house.core.known["isabeau"]
    house.core.known["isabeau"] = character.model_copy(update={"permissions": denied})
    assert await stopped() == "core.sound.silenced"
    assert asked(kitchen) == [("core.sound.silence", {})]


async def test_a_sound_can_be_ended_while_any_words_are_the_answer(house: Api) -> None:
    kitchen = await offering(house, "kitchen", *SOUNDS, device="dev-ka")

    async def called() -> str:
        reply = await say(house, "message the hall", "dev-ka")
        assert (reply.outcome_key, reply.continue_conversation) == ("core.calls.what", True)
        return (await say(house, "turn off the alarm", "dev-ka")).outcome_key

    kitchen.answer = surface.CommandResult(status="done", outcome="core.sound.silenced")
    assert await called() == "core.sound.silenced"
    assert asked(kitchen) == [("core.sound.silence", {})]
    # With nothing sounding, they are the message.
    quiet = surface.Said(outcome="core.media.nothing_playing")
    await kitchen.display.set_availability({}, {"core.sound.silence": quiet})
    assert (await called()).startswith("core.calls.")
    assert asked(kitchen) == []


async def test_of_two_displays_the_one_that_can_do_it_is_meant(house: Api) -> None:
    left = await offering(house, "left", "core.media.pause", area_id="hall")
    right = await offering(house, "right", "core.media.pause", area_id="hall")
    nothing = {"core.media.pause": surface.Said(outcome="core.media.nothing_playing")}
    await left.display.set_availability({}, nothing)
    assert (await say(house, "pause", "dev-hall")).outcome_key == "core.ha.done.paused"
    assert (len(asked(left)), len(asked(right))) == (0, 1)
    # Neither can: it is for something else, rather than a question which of them cannot.
    await right.display.set_availability({}, nothing)
    assert (await say(house, "pause", "dev-hall")).outcome_key == "core.ha.done"
    # Both can.
    for each in (left, right):
        await each.display.set_availability({})
    assert (await say(house, "pause", "dev-hall")).outcome_key == "core.display.ambiguous"


# For a speaker, which can do some of it too.


def hears(api: Api, *known: str, otherwise: str = "no_intent_match") -> list[str]:
    """Home Assistant, which understands only these; returns what it is asked."""
    heard: list[str] = []

    def process(msg: dict[str, Any]) -> dict[str, Any]:
        heard.append(msg["text"])
        done = msg["text"] in known
        return {
            "response": {
                "response_type": "action_done" if done else "error",
                "speech": {"plain": {"speech": "Done." if done else "Sorry?"}},
                "data": {"success": [], "failed": []} if done else {"code": otherwise},
            },
            "conversation_id": msg["conversation_id"],
        }

    api.ha.handlers["conversation/process"] = process
    return heard


@pytest.mark.parametrize(
    ("said", "words"),
    [
        ("turn it up", "volume up"),
        ("could you make it a bit louder please", "volume up"),
        ("turn the music down by 20 percent", "volume down by 20 percent"),
        # Not 5 percent, as Home Assistant would take it.
        ("set the volume to 5", "set the volume to 50 percent"),
        ("volume five in the hall", "set the volume to 50 percent in the hall"),
        ("carry on", "resume"),
        ("carry on with my book", "resume"),
        ("play the music again in the hall", "resume in the hall"),
        # Something else to play, not what was paused.
        ("play music", "play music"),
        ("play the radio", "play the radio"),
        ("skip this one", "next track"),
        ("change the song", "next track"),
        ("next", "next track"),
        ("go back", "previous track"),
        ("turn the sound off", "mute"),
        ("bring the sound back", "unmute"),
        ("turn it down in the cellar", "volume down in the cellar"),
    ],
)
async def test_a_speaker_is_asked_in_home_assistants_words(
    house: Api, said: str, words: str
) -> None:
    # In a home with no display at all.
    heard = hears(house, words)
    assert (await say(house, said, "dev-ka")).outcome_key == "core.ha.done"
    assert heard == [words]


def test_a_speaker_is_asked_in_every_language_there_are_words_for() -> None:
    for file in (resources.files("seneschal.modules.skill_display") / "sentences").iterdir():
        known = WORDS[file.name.removesuffix(".json")]
        assert {action for action in SOUND if not known.get(action)} == set()


async def test_turning_it_off_may_be_for_what_was_last_spoken_of(house: Api) -> None:
    heard = hears(house, "turn it off")  # the light just turned on
    assert (await say(house, "turn it off", "dev-ka")).outcome_key == "core.ha.done"
    assert heard == ["turn it off"]
    heard = hears(house, "pause")
    assert (await say(house, "turn it off", "dev-ka")).outcome_key == "core.ha.done"
    assert heard == ["turn it off", "pause"]


async def test_a_speaker_plays_beside_a_display(house: Api) -> None:
    kitchen = await offering(house, "kitchen", "core.volume.up", "core.app.open", device="dev-ka")
    heard = hears(house, "volume up")
    kitchen.answer = QUIET
    assert (await say(house, "turn it up", "dev-ka")).outcome_key == "core.ha.done"
    assert heard == ["volume up"]
    # What the display plays comes first.
    kitchen.answer = surface.CommandResult(status="done")
    assert (await say(house, "turn it up", "dev-ka")).outcome_key == "core.ha.done.volume_up"
    assert heard == ["volume up"]
    # One that has gone away does not hold up the speaker.
    await kitchen.display.close()
    await wait_for(lambda: house.core.displays.gone)
    assert (await say(house, "turn it up", "dev-ka")).outcome_key == "core.ha.done"
    assert heard == ["volume up"] * 2


async def test_next_is_for_the_screen_before_the_music(house: Api) -> None:
    kitchen = await offering(
        house, "kitchen", "core.screen.next", "core.media.next", device="dev-ka"
    )
    heard = hears(house, "next track", "the next page")
    await say(house, "next", "dev-ka")
    assert asked(kitchen) == [("core.screen.next", {})]
    # After the last step there is no more: the song that plays is not meant.
    last = {"outcome": "core.recipe.last_step", "facts": {"recipe": "Lasagne"}}
    kitchen.answer = surface.CommandResult.model_validate({"status": "refused", **last})
    assert (await say(house, "next", "dev-ka")).outcome_key == "core.recipe.last_step"
    assert (asked(kitchen), heard) == ([("core.screen.next", {})], [])
    kitchen.answer = surface.CommandResult(status="passed")
    assert (await say(house, "next", "dev-ka")).outcome_key == "core.ha.done"
    assert [action for action, _ in asked(kitchen)] == ["core.screen.next", "core.media.next"]
    assert heard == ["next track"]
    # A page is never the music, though Home Assistant would guess that it is.
    assert (await say(house, "the next page", "dev-ka")).outcome_key == "core.display.not_here"
    assert (asked(kitchen), heard) == ([("core.screen.next", {})], ["next track"])


async def test_next_at_the_end_of_what_plays_is_for_no_speaker(house: Api) -> None:
    kitchen = await offering(house, "kitchen", "core.media.next", device="dev-ka")
    heard = hears(house, "next track")
    kitchen.answer = surface.CommandResult(status="refused", outcome="core.screen.no_more")
    assert (await say(house, "next song", "dev-ka")).outcome_key == "core.screen.no_more"
    assert heard == []
    kitchen.answer = QUIET
    assert (await say(house, "next song", "dev-ka")).outcome_key == "core.ha.done"
    assert heard == ["next track"]


async def test_the_last_song_is_the_one_before_when_something_plays(house: Api) -> None:
    kitchen = await offering(
        house, "kitchen", "core.item.open", "core.media.previous", device="dev-ka"
    )
    await kitchen.display.set_lists({"item": named("Waterloo", "Fernando")})
    await say(house, "play the last song", "dev-ka")
    assert asked(kitchen) == [("core.media.previous", {})]
    # Nothing does: it is the last of those on the screen.
    nothing = surface.Said(outcome="core.media.nothing_playing")
    await kitchen.display.set_availability({}, {"core.media.previous": nothing})
    await say(house, "play the last song", "dev-ka")
    assert asked(kitchen) == [("core.item.open", {"item": "1:Fernando"})]
    # And the screen shows nothing either: it is for whatever else plays in the room.
    await kitchen.display.set_lists({"item": named()})
    heard = hears(house, "previous track")
    assert (await say(house, "play the last song", "dev-ka")).outcome_key == "core.ha.done"
    assert heard == ["previous track"]
    # What can only be on the screen is not there.
    reply = await say(house, "play the last one", "dev-ka")
    assert reply.outcome_key == "core.display.no_such_item"


async def test_mute_is_for_an_alarm_before_the_music(house: Api) -> None:
    kitchen = await offering(
        house, "kitchen", "core.volume.mute", "core.sound.silence", device="dev-ka"
    )
    kitchen.answer = surface.CommandResult(status="done", outcome="core.sound.silenced")
    assert (await say(house, "mute", "dev-ka")).outcome_key == "core.sound.silenced"
    assert asked(kitchen) == [("core.sound.silence", {})]
    # None sounds.
    kitchen.answer = surface.CommandResult(status="done")
    quiet = surface.Said(outcome="core.media.nothing_playing")
    await kitchen.display.set_availability({}, {"core.sound.silence": quiet})
    assert (await say(house, "mute", "dev-ka")).outcome_key == "core.ha.done.muted"
    assert asked(kitchen) == [("core.volume.mute", {})]


async def test_a_step_is_not_the_next_track(house: Api) -> None:
    kitchen = await offering(house, "kitchen", "core.recipe.next", device="dev-ka")
    kitchen.answer = surface.CommandResult(status="passed", outcome="core.recipe.none_open")
    heard = hears(house, "next step")
    assert (await say(house, "next step", "dev-ka")).outcome_key == "core.recipe.none_open"
    # Unless an administrator says so, in Home Assistant.
    for source in ("custom", "trigger"):
        recognised = {"source": source, "match": True, "intent": {"name": "Theirs"}}
        house.ha.handlers[DEBUG] = lambda _msg, found=recognised: {"results": [found]}
        assert (await say(house, "next step", "dev-ka")).outcome_key == "core.ha.done"
    assert heard == ["next step"] * 2


@pytest.mark.parametrize("code", ["no_intent_match", "no_valid_targets"])
async def test_when_nothing_plays_anywhere(house: Api, code: str) -> None:
    hears(house, otherwise=code)
    nothing = "core.media.nothing_playing"
    assert (await say(house, "turn it up", "dev-ka")).outcome_key == nothing
    assert (await say(house, "carry on in the cellar", "dev-ka")).outcome_key == nothing
    kitchen = await offering(house, "kitchen", "core.volume.up", device="dev-ka")
    kitchen.answer = QUIET
    assert (await say(house, "turn it up", "dev-ka")).outcome_key == nothing
    # The display's own reason is better.
    kitchen.answer = surface.CommandResult(status="passed", reason={"en": "It is muted."})
    reply = await say(house, "turn it up", "dev-ka")
    assert (reply.outcome_key, "It is muted." in reply.text) == ("core.display.not_here", True)
    # One named that cannot do it is not a speaker.
    reply = await say(house, "carry on on the kitchen display", "dev-ka")
    assert reply.outcome_key == "core.display.no_client"


async def test_a_character_that_may_not_ask_home_assistant(house: Api) -> None:
    heard = hears(house, "volume up")
    denied = Permissions(denied_tools=("core.ha.delegate",))
    character = house.core.known["isabeau"]
    house.core.known["isabeau"] = character.model_copy(update={"permissions": denied})
    reply = await say(house, "turn it up", "dev-ka")
    assert (reply.outcome_key, heard) == ("core.media.nothing_playing", [])


async def test_the_panel_lists_the_words_displays_can_use(house: Api) -> None:
    async def listed() -> dict[str, Any]:
        _, out = await house.call("GET", "/api/admin/sentences")
        return {tool["tool"]: tool for tool in out["tools"]}

    assert ACTIONS.keys() & (await listed()).keys() == SOUND
    kitchen = await offering(house, "kitchen", "core.app.open", device="dev-ka")
    await kitchen.display.set_lists({"app": named("Calendar")})
    found = await listed()
    assert ACTIONS.keys() & found.keys() == {"core.app.open", *SOUND}
    assert found["core.app.open"]["module"] == "core.skill.display"
    assert found["core.app.open"]["matched"]
    # An administrator adds words for every display at once, which stay when none is there.
    status, out = await house.call(
        "PUT", "/api/admin/sentences/core.app.open/en", {"sentences": ["gimme {display_app:app}"]}
    )
    assert status == 200, out
    await say(house, "gimme calendar", "dev-ka")
    assert asked(kitchen) == [("core.app.open", {"app": "0:Calendar"})]
    # The page of the display says what may be said, rather than how it is matched.
    _, displays = await house.call("GET", "/api/admin/displays")
    [shown] = [c for c in displays["displays"][0]["commands"] if c["id"] == "core.app.open"]
    assert shown["sentences"] == list(ACTIONS["core.app.open"].examples)
    assert shown["description"] == "Open an app"
    await kitchen.display.declare((), ["core.app.open"])
    await wait_for(lambda: "core.app.open" not in house.core.modules.tools())
    [left] = (await listed())["core.app.open"]["groups"]
    assert left["origin"] == "own"
