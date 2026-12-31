"""`core.skill.lists`: the home's shopping list, to-do list and other lists, by voice
(docs/modules/skill-lists.md). They are Home Assistant's to-do lists; Seneschal keeps none, only
which list and which things were last spoken of in each place, in memory, for ten minutes."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field
from whenever import Instant

from seneschal.api import (
    DECLINED,
    Health,
    HomeAssistantError,
    HomeAssistantUnavailable,
    Manifest,
    Module,
    ModuleHost,
    Outcome,
    RequestContext,
    SettingChoice,
    TextFact,
)
from seneschal.modules.skill_lists.asking import Finder, Places, Reply, Said
from seneschal.modules.skill_lists.changing import Changing
from seneschal.modules.skill_lists.lists import Lists, ListsFixedError, ListsGoneError
from seneschal.modules.skill_lists.outcomes import MANIFEST
from seneschal.modules.skill_lists.reading import Reading
from seneschal.modules.skill_lists.things import load

#: How often the lists are looked at for the Health page, and how soon again when one is missing.
CHECK_S = 900.0
CHECK_AGAIN_S = 60.0
AWAY_S = 10.0

_LIST = r"^todo\.[a-z0-9_]+$"
#: What answers a question that came of a request for another list.
ANSWERS = ("answer", "sure", "chosen", "after")
#: After these, what was put on the wrong list is on the right one.
RIGHT = (
    "core.lists.added",
    "core.lists.added.day",
    "core.lists.added.some",
    "core.lists.no_dates",
    "core.lists.already",
)


class ListsSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    shopping_list: str | None = Field(
        default=None,
        pattern=_LIST,
        title="Shopping list",
        description="When not set, the list called “Shopping list”, else one whose name says "
        "shopping or groceries.",
        json_schema_extra={"format": "module-choice"},
    )
    to_do_list: str | None = Field(
        default=None,
        pattern=_LIST,
        title="To-do list",
        description="When not set, the list called “To-do”, else one whose name says tasks or "
        "to-do.",
        json_schema_extra={"format": "module-choice"},
    )
    #: By person ID.
    of_people: dict[str, Annotated[str, Field(pattern=_LIST)]] = Field(
        default_factory=dict[str, str],
        title="People's own to-do lists",
        description="What “my list” is for each person, when Seneschal knows who is asking. "
        "Nobody else hears what is on it.",
        json_schema_extra={"format": "module-choice-per-person"},
    )
    one_thing: tuple[str, ...] = Field(
        default=(),
        title="Things with an “and” in their name",
        description="One per line, such as “salt and pepper”. Others are two things.",
    )
    read_at_once: int = Field(
        default=8,
        ge=1,
        le=50,
        title="Things read out at once",
        description="With more than that on a list, the character asks whether to go on.",
    )


class ListsSkill(Module[ListsSettings]):
    settings_model = ListsSettings

    def __init__(
        self, host: ModuleHost, settings: ListsSettings, now: Callable[[], Instant] = Instant.now
    ) -> None:
        super().__init__(host, settings)
        self._now = now
        self._lists = Lists(host)
        self._places = Places()
        self._finder = Finder(
            self._lists,
            self._places,
            shopping=settings.shopping_list,
            to_do=settings.to_do_list,
            of_people=settings.of_people,
            rooms=lambda: [area.name for area in host.places.areas()],
        )
        self._reading = Reading(self._lists, self._finder, self._places, settings.read_at_once)
        self._changing = Changing(self._lists, self._finder, self._places, host.logger)
        self._watching: asyncio.Task[None] | None = None

    @classmethod
    def manifest(cls) -> Manifest:
        return MANIFEST

    async def start(self) -> None:
        self._watching = asyncio.create_task(self._watch())

    async def stop(self) -> None:
        if self._watching is not None:
            self._watching.cancel()
            await asyncio.gather(self._watching, return_exceptions=True)

    async def _watch(self) -> None:
        while True:
            wait = await self._check()
            await asyncio.sleep(wait)

    async def _check(self) -> float:
        """Look which lists there are; how long until the next look."""
        try:
            await self._lists.all(fresh=True)
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            if not self.host.home_assistant.connected:  # which the core has said already
                return AWAY_S
            self.host.logger.info("the to-do lists cannot be read: %s", err)
            return CHECK_AGAIN_S
        return CHECK_AGAIN_S if self._finder.missing() else CHECK_S

    def health(self) -> Health:
        missing = self._finder.missing()
        if not self._lists.known and not missing:  # nothing to say about a home without any
            return Health.ok()
        if not self.host.home_assistant.connected:
            return Health.down("Home Assistant unreachable")
        if missing:
            return Health.degraded(f"{', '.join(missing)}: not there, or denied")
        return Health.ok()

    async def setting_choices(self, field: str) -> Sequence[SettingChoice]:
        if field not in {"shopping_list", "to_do_list", "of_people"}:
            return []
        lists = await self._lists.all(fresh=True)
        return [SettingChoice(value=ref.entity_id, name=ref.name) for ref in lists]

    def _said(
        self, tool_id: str, arguments: Mapping[str, object], context: RequestContext
    ) -> Said | None:
        words = load(context.language, self.settings.one_thing)
        if words is None:
            return None
        said = Said.of(tool_id, arguments, context, known=words, now=self._now())
        return self._places.put_right(said)

    def not_for(
        self, tool_id: str, arguments: Mapping[str, object], context: RequestContext
    ) -> Outcome | None:
        """In a home without lists it is asked for nothing. "Add milk to the freezer" is for a list
        only when there is one called that, "and eggs" only after something was put on one, and "we
        need help" is about no list at all."""
        said = self._said(tool_id, arguments, context)
        if said is None or self._lists.known == ():
            return Outcome(key=DECLINED)
        known = said.text("known")
        fits = (
            (known is None or self._finder.is_called(known, said.words))
            and self._places.follows(said)
            and _may_be_for_a_list(said)
            and not _is_several(said)
            # "No, the packing list" is no thing.
            and not (
                said.text("instead")
                and self._finder.names_only_a_list(said.text("things") or "", said.words)
            )
        )
        return None if fits else Outcome(key=DECLINED)

    async def run(
        self, tool_id: str, arguments: Mapping[str, object], context: RequestContext
    ) -> Outcome:
        said = self._said(tool_id, arguments, context)
        if said is None:
            return Outcome(key=DECLINED)
        before = self._places.request(said)
        outcome = await self._outcome(said)
        if outcome.key == DECLINED:
            self._places.ask_again(said, before)
        return outcome

    async def _outcome(self, said: Said) -> Outcome:
        try:
            return await self._answer(said)
        except Reply as reply:
            return reply.outcome
        except ListsFixedError as err:
            called = TextFact(value=self._finder.called(err.ref, said))
            return Outcome(key="core.lists.fixed", severity="warning", facts={"list": called})
        except HomeAssistantUnavailable:
            if not self.host.home_assistant.connected:
                return Outcome(key="core.ha.unavailable", severity="error")
        except (HomeAssistantError, ListsGoneError) as err:
            self.host.logger.warning("a to-do list does not answer: %s", err)
        return Outcome(key="core.lists.failed", severity="error")

    async def _on_another(self, said: Said) -> Outcome:
        """The last request once more, for the list that was meant: "no, on the packing list". What
        it did to the wrong one is taken back, once the right one has it."""
        last = self._places.request(said)
        adding = last is not None and last.said.tool_id == "core.lists.add"
        if last is None or (last.said.text("it") and not adding):
            return Outcome(key=DECLINED)
        if answers := {name: value for name in ANSWERS if (value := said.text(name))}:
            arguments = {**last.said.arguments, **answers}
            return await self._answer(replace(said, tool_id=last.said.tool_id, arguments=arguments))
        if said.names_a_list:
            chosen = await self._finder.which(said)
        else:
            chosen = await self._finder.another(said, last)
            said = said.saying(list_id=chosen.ref.entity_id)
        others = [one for one in last.changes if one.ref.entity_id != chosen.ref.entity_id]
        wrong = [] if said.goes_on else others
        try:
            outcome = await self._answer(last.on(said))
        except Reply as reply:
            outcome = reply.outcome
        is_there = outcome.key in RIGHT or not adding
        if not wrong or outcome.severity == "error" or not is_there:
            return outcome
        return await self._changing.moved(said, wrong, outcome)

    async def _answer(self, said: Said) -> Outcome:
        again = said.tool_id == "core.lists.add" and said.text("it") and said.corrects
        if said.tool_id == "core.lists.other" or (again and self._places.request(said) is not None):
            return await self._on_another(said)
        if said.tool_id not in {"core.lists.which", "core.lists.undo"}:
            self._places.asked(said)
        match said.tool_id:
            case "core.lists.add":
                return await self._changing.add(said)
            case "core.lists.read":
                return await self._reading.read(said)
            case "core.lists.mine":
                return await self._reading.read(said, own=True)
            case "core.lists.has":
                return await self._reading.has(said)
            case "core.lists.done":
                return await self._changing.done(said)
            case "core.lists.remove":
                return await self._changing.remove(said)
            case "core.lists.clear":
                return await self._changing.clear(said)
            case "core.lists.which":
                return await self._reading.which(said)
            case "core.lists.undo":
                return await self._changing.undo(said)
            case _:
                raise ValueError(f"unknown tool {said.tool_id}")


def _is_several(said: Said) -> bool:
    """Whether something else is asked for among the things: "tick off the eggs and add milk"."""
    off = said.tool_id in {"core.lists.done", "core.lists.remove"}
    if not (off or said.tool_id == "core.lists.add"):
        return False
    some = (said.text(name) for name in ("things", "did", "also"))
    return said.words.holds_another(", ".join(filter(None, some)), off=off)


def _may_be_for_a_list(said: Said) -> bool:
    """Whether what somebody needs, has or has done can be on a list, where they did not say that
    it is about one."""
    if (also := said.text("also")) is not None:  # "add milk to the list and eggs"
        return all(map(said.words.is_goods, said.words.each(also)))
    if (did := said.text("did")) is not None:
        return said.words.is_past(did)
    text = said.text("things") or said.text("thing")
    maybe = said.text("maybe")
    if text is None or maybe == "ended" or (maybe is None and said.text("again") != "yes"):
        return True
    if said.words.is_question(text):  # "and what about jam"
        return False
    either = said.text("thing") or said.text("either")
    things = said.words.either(text) if either else said.words.each(text)
    if maybe == "said":  # "ring the dentist, add it to my list", but not "turn on the lights"
        return said.words.is_said_alone(things, tasks=True)
    if maybe == "goods":  # "the milk is finished", but not "the film" nor "the fridge is empty"
        return bool(things) and all(map(said.words.is_used_up, things))
    if maybe != "yes" and things and said.words.is_task(things[0]):
        return True
    if maybe == "add" and not {*said.words.data["onto"]}.isdisjoint(text.casefold().split()):
        return False  # "add five minutes to the oven" says what it is for
    return text.casefold() in said.words.data["all"] or said.words.may_be_bought(things)


__all__ = ["ListsSettings", "ListsSkill"]
