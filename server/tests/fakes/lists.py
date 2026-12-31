"""A home with to-do lists, which Home Assistant's actions change as the real ones do, and the
lists skill talked to about them in words."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from functools import cache
from importlib import resources
from itertools import count
from typing import Any, Self

from whenever import Instant, ZonedDateTime, patch_current_time

from seneschal.api import DECLINED, Ask, HomeAssistantError, Outcome, RequestContext
from seneschal.core.ending import agrees, refuses
from seneschal.core.responder import plain_reply
from seneschal.modules.intent_templates import IntentTemplatesSettings, TemplateIntents
from seneschal.modules.skill_lists import ListsSettings, ListsSkill
from tests.fakes.host import FakeHa, FakeHost
from tests.fakes.house import HALL, Places, settle

ZONE = "Europe/London"
#: Twenty past ten on a Wednesday.
NOW = ZonedDateTime(2027, 1, 6, 10, 20, tz=ZONE)
SHOP, JOBS = "todo.shopping_list", "todo.to_do"
PACKING, SAMS = "todo.packing", "todo.sam"
#: What each kind of list can do: Home Assistant's own shopping list and Mealie's have no days.
LOCAL, PLAIN = 127, 15

#: Any answer at all.
ANY = "(any answer)"

type Row = dict[str, Any]


@cache
def sentences() -> TemplateIntents:
    text = resources.files("seneschal.modules.skill_lists") / "sentences/en.json"
    matcher = TemplateIntents(FakeHost(), IntentTemplatesSettings())
    tools = {tool.id: tool for tool in ListsSkill.manifest().tools}
    assert matcher.load_sentences({"lists": {"en": text.read_text()}}, tools) == ()
    return matcher


def done(text: str) -> Row:
    """Something that is ticked off."""
    return {"summary": text, "status": "completed"}


def due(text: str, when: str) -> Row:
    """Something for a day, or for a time of one."""
    return {"summary": text, "due": when}


@dataclass
class TodoList:
    name: str
    features: int = LOCAL
    aliases: list[str | None] = field(default_factory=lambda: [None])
    away: bool = False
    #: Mealie's adds up what is there already, instead of taking it twice.
    adds_up: bool = False
    #: Things that it does not take.
    refuses: set[str] = field(default_factory=set[str])
    #: What it writes in words of its own.
    writes: Mapping[str, str] = field(default_factory=dict[str, str])
    items: list[Row] = field(default_factory=list[Row])


class ListsHa(FakeHa):
    """Home Assistant with to-do lists."""

    def __init__(self) -> None:
        super().__init__()
        self.lists: dict[str, TodoList] = {}
        self._ids = count(1)
        #: What fails, by command or action.
        self.fail: dict[str, Exception] = {}

    def list(
        self, entity: str, name: str, *things: str | Row, features: int = LOCAL, **more: Any
    ) -> TodoList:
        """Add a list with things on it."""
        made = self.lists[entity] = TodoList(name, features, **more)
        made.items = [self._item(t if isinstance(t, dict) else {"summary": t}) for t in things]
        return made

    def _item(self, given: Row) -> Row:
        plain = {"status": "needs_action", "due": None, "description": None}
        return {"uid": f"u{next(self._ids)}", **plain, **given}

    def on(self, entity: str = SHOP) -> list[str]:
        """What is to be bought or done, with its day where it has one."""
        return [self._text(i) for i in self.lists[entity].items if i["status"] == "needs_action"]

    def off(self, entity: str = SHOP) -> list[str]:
        """What is ticked off."""
        return [self._text(i) for i in self.lists[entity].items if i["status"] == "completed"]

    @staticmethod
    def _text(item: Row) -> str:
        return " @ ".join(filter(None, (item["summary"], item["due"])))

    @property
    def handlers(self) -> dict[str, Callable[[Row], object]]:
        """What it answers to each command, for a `FakeHomeAssistant`."""
        return {
            "get_states": lambda _msg: self.states(),
            "config/entity_registry/get_entries": lambda msg: {
                entity: {"aliases": self.lists[entity].aliases}
                for entity in msg["entity_ids"]
                if entity in self.lists
            },
            "todo/item/list": lambda msg: {"items": self._list(msg["entity_id"]).items},
            "call_service": self._service,
        }

    def states(self) -> list[Row]:
        return [
            {
                "entity_id": entity,
                "state": "unavailable" if one.away else str(len(self.on(entity))),
                "attributes": {
                    "friendly_name": one.name,
                    "supported_features": one.features,
                },
            }
            for entity, one in self.lists.items()
        ]

    def _list(self, entity: str) -> TodoList:
        if entity not in self.lists:
            raise HomeAssistantError("not_found", "Entity not found")
        return self.lists[entity]

    async def command(self, type_: str, **payload: object) -> object:
        await super().command(type_, **payload)
        if type_ in self.fail:
            raise self.fail[type_]
        answer = self.handlers[type_](dict(payload))
        # What is read is not changed by what happens to the list afterwards.
        return deepcopy(answer)

    # What its actions do.

    def _service(self, msg: Mapping[str, Any]) -> object:
        action, data = msg["service"], dict(msg["service_data"])
        assert msg["domain"] == "todo"
        if action in self.fail:
            raise self.fail[action]
        one = self._list(msg["target"]["entity_id"])
        needed = {"add_item": 1, "update_item": 4}.get(action, 2)
        assert one.features & needed, f"{one.name} does not support {action}"
        for name, feature in (("due_date", 16), ("due_datetime", 32), ("description", 64)):
            if name in data and not one.features & feature:
                raise HomeAssistantError("service_validation_error", "update_field_not_supported")
        dates = [data.pop(name) for name in ("due_date", "due_datetime") if name in data]
        when = {"due": dates[0]} if dates else {}
        note = {"description": data.pop("description")} if "description" in data else {}
        match action:
            case "add_item":
                self._add(one, data["item"], when | note)
            case "update_item":
                item = self._find(one, data["item"])
                renamed = {"summary": data["rename"]} if "rename" in data else {}
                status = {"status": data["status"]} if "status" in data else {}
                item.update(renamed | status | when | note)
            case "remove_item":
                gone = [self._find(one, uid) for uid in data["item"]]
                one.items = [item for item in one.items if item not in gone]
            case "remove_completed_items":
                one.items = [item for item in one.items if item["status"] != "completed"]
            case _:
                raise AssertionError(action)
        return None

    def _add(self, one: TodoList, text: str, more: Row) -> None:
        if text.casefold() in {refused.casefold() for refused in one.refuses}:
            raise HomeAssistantError("home_assistant_error", "It does not take that")
        there = {str(i["summary"]).casefold() for i in one.items if i["status"] == "needs_action"}
        if not (one.adds_up and text.casefold() in there):
            one.items.append(self._item({"summary": one.writes.get(text, text), **more}))

    @staticmethod
    def _find(one: TodoList, name: str) -> Row:
        for item in one.items:
            if name in {item["uid"], item["summary"]}:
                return item
        raise HomeAssistantError("service_validation_error", "item_not_found")


def home() -> ListsHa:
    """A home with a shopping list, a to-do list, one for packing and one that is Sam's own."""
    ha = ListsHa()
    ha.list(
        SHOP,
        "Shopping list",
        "Milk",
        "Free-range eggs",
        "2 pints of cream",
        done("Bread"),
        features=PLAIN,
    )
    ha.list(
        JOBS,
        "To-do",
        "Paint the fence",
        due("Return the books", "2027-01-04"),
        due("Ring the plumber", "2027-01-06"),
        due("Wash the car", "2027-01-08"),
        "Pay the rent",
    )
    ha.list(PACKING, "Packing", "Tent", "Sleeping bag", "Phone charger")
    ha.list(SAMS, "Sam's jobs", "Buy a present for Alex", due("Book the dentist", "2027-01-07"))
    return ha


class Talk:
    """The lists skill at a time, talked to in words as the core does it. What is said follows what
    was said there before, and may answer a question."""

    def __init__(self, ha: ListsHa, now: ZonedDateTime = NOW, **settings: object) -> None:
        self.ha, self.now = ha, now
        self.host = FakeHost()
        self.host.ha, self.host.where = ha, Places()
        given = ListsSettings.model_validate(settings)
        self.skill = ListsSkill(self.host, given, now=self._instant)
        self._after: dict[str | None, str] = {}
        self._asked: dict[str | None, tuple[str, Mapping[str, Any], Ask]] = {}
        self._turns = count(1)

    def _instant(self) -> Instant:
        return self.now.to_instant()

    async def looked(self) -> Self:
        """Once it has looked which lists there are, as it does when it starts."""
        await self.skill.start()
        await settle()
        await self.skill.stop()
        return self

    async def outcome(self, text: str, context: RequestContext = HALL) -> Outcome | None:
        """What comes of a sentence; None when it is about no list."""
        place = context.device_id or context.conversation_id
        about = {
            "text": text,
            "timezone": self.now.tz_id,
            "after": self._after.get(place),
            "turn": next(self._turns),
        }
        context = context.model_copy(update=about)
        if (asked := self._asked.pop(place, None)) is not None:
            tool, arguments, ask = asked
            if refuses(text, ""):
                self._after[place] = ask.cancelled
                return Outcome(key=ask.cancelled)
            value = text if ask.words else ask.choices.get(text)
            value = ask.yes if ask.yes and agrees(text, "") else value
            if value is not None:
                arguments = {**arguments, ask.argument: value}
                outcome = await self.skill.run(tool, arguments, context)
                if outcome.key != DECLINED:
                    return self._keep(place, tool, arguments, outcome)
        for recognize in (sentences().recognize, sentences().recognize_last):
            for found in recognize(text, context):
                if self.skill.not_for(found.tool_id, found.arguments, context) is not None:
                    continue
                outcome = await self.skill.run(found.tool_id, found.arguments, context)
                if outcome.key != DECLINED:
                    return self._keep(place, found.tool_id, found.arguments, outcome)
        self._after.pop(place, None)
        return None

    def _keep(
        self, place: str | None, tool: str, arguments: Mapping[str, Any], outcome: Outcome
    ) -> Outcome:
        self._after[place] = outcome.key
        if outcome.ask is not None:
            self._asked[place] = tool, arguments, outcome.ask
        return outcome

    async def key(self, text: str, context: RequestContext = HALL) -> str | None:
        """The name of what comes of it."""
        outcome = await self.outcome(text, context)
        return None if outcome is None else outcome.key.removeprefix("core.lists.")

    async def say(self, text: str, context: RequestContext = HALL) -> str | None:
        """What is answered, without a character; None when it is about no list."""
        outcome = await self.outcome(text, context)
        if outcome is None:
            return None
        with patch_current_time(self._instant(), keep_ticking=False):
            return plain_reply(outcome, self.now.tz_id or "UTC")

    async def hold(self, *said: tuple[str, str | None], context: RequestContext = HALL) -> None:
        """Say each of these, and hear what is to come after it; `ANY` where another test says
        what that is."""
        for text, reply in said:
            heard = await self.say(text, context)
            assert (heard is not None) if reply is ANY else heard == reply, f"{text!r}: {heard!r}"
