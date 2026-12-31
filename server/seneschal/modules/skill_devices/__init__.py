"""`core.skill.devices`: lights, heating and fans changed by how they are now, what "it" is just
after one was spoken of, and everything in a room turned off (docs/modules/skill-devices.md). What
was last changed in each place is kept in memory for a minute, to be taken back."""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from seneschal.api import (
    DECLINED,
    AreaRef,
    Ask,
    CountFact,
    Fact,
    Health,
    HomeAssistantError,
    HomeAssistantUnavailable,
    ListFact,
    Manifest,
    Module,
    ModuleHost,
    NumberFact,
    Outcome,
    RequestContext,
    RoomFact,
    TextFact,
)
from seneschal.modules.skill_devices import outcomes
from seneschal.modules.skill_devices.home import DeniedError, Home, Words, without_groups, words
from seneschal.modules.skill_devices.outcomes import MANIFEST, NONE_THERE, SEVERAL
from seneschal.modules.skill_devices.things import (
    KELVIN_STEP,
    Call,
    CannotError,
    Kind,
    Step,
    Thing,
)

#: How long a change can be taken back, or be gone on with.
KEPT_S = 60.0

_ADJUSTED: Final[tuple[Kind, ...]] = ("light", "climate", "fan")
#: What `up` and `down` are for each kind.
_WAYS: Final[dict[tuple[Kind, str], str]] = {
    ("light", "up"): "brighter",
    ("light", "down"): "dimmer",
    ("climate", "up"): "warmer",
    ("climate", "down"): "cooler",
    ("fan", "up"): "faster",
    ("fan", "down"): "slower",
}
#: The ways that each kind can go, and the kinds that each is for, the likeliest last.
_FITS: Final[dict[str, tuple[Kind, ...]]] = {
    "brighter": ("light",),
    "dimmer": ("light",),
    "warmer": ("light", "climate"),
    "cooler": ("light", "climate"),
    "faster": ("fan",),
    "slower": ("fan",),
    "up": _ADJUSTED,
    "down": _ADJUSTED,
}
_MORE: Final = {"brighter", "warmer", "faster"}
#: Things that Home Assistant's own agent turns off and on again.
_LEFT_TO_AGENT: Final = {"climate", "humidifier", "input_boolean", "media_player", "switch"}


class DevicesSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    brightness_step: int = Field(
        default=20,
        ge=2,
        le=50,
        title="Brighter and dimmer",
        description="How much brightness changes at a time, in points of a hundred. “A bit” is "
        "half of it, and “a lot” is twice as much.",
    )
    temperature_step: float = Field(
        default=1.0,
        ge=0.5,
        le=5,
        title="Warmer and cooler",
        description="How many degrees heating changes at a time. “A lot” is twice as much.",
    )
    all_lights: bool = Field(default=True, title="“Everything” turns off lights")
    all_fans: bool = Field(default=True, title="“Everything” turns off fans")
    all_playing: bool = Field(
        default=True,
        title="“Everything” pauses what plays",
        description="Heating, sockets and switches always stay as they are.",
    )

    @property
    def everything(self) -> set[Kind]:
        """The kinds of things that "everything" is."""
        chosen: dict[Kind, bool] = {
            "light": self.all_lights,
            "fan": self.all_fans,
            "media_player": self.all_playing,
        }
        return {kind for kind, is_part in chosen.items() if is_part}


@dataclass(frozen=True)
class _Change:
    """What was last changed in a place, as it was before."""

    before: tuple[Thing, ...]
    at: float
    facts: Mapping[str, Fact]
    #: Which way it went, for "a bit more".
    way: str | None = None


class _AnswerError(Exception):
    """What to say instead of going on."""

    def __init__(self, outcome: Outcome) -> None:
        super().__init__(outcome.key)
        self.outcome = outcome


@dataclass(frozen=True)
class _Where:
    """The rooms that a request is for, and what they are called when they were named."""

    areas: frozenset[str]
    facts: Mapping[str, Fact]
    name: str = ""


@dataclass(frozen=True)
class _Asked:
    """A request, with the arguments that sentences and answers give it."""

    arguments: Mapping[str, object]
    context: RequestContext
    words: Words

    def text(self, name: str) -> str | None:
        value = self.arguments.get(name)
        return value.strip() or None if isinstance(value, str) else None

    def number(self, name: str) -> int | None:
        value = self.arguments.get(name)
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    @property
    def place(self) -> str | None:
        """Where it was said: what was changed there can be taken back there."""
        return self.context.device_id or self.context.conversation_id

    def about(self, kinds: Collection[str]) -> tuple[str, ...]:
        """What was just spoken of there, of these kinds."""
        return tuple(e for e in self.context.about if e.partition(".")[0] in kinds)


class DevicesSkill(Module[DevicesSettings]):
    settings_model = DevicesSettings

    def __init__(
        self,
        host: ModuleHost,
        settings: DevicesSettings,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(host, settings)
        self._clock = clock
        self._home = Home(host)
        self._changes: dict[str, _Change] = {}

    @classmethod
    def manifest(cls) -> Manifest:
        return MANIFEST

    def health(self) -> Health:
        if self.host.home_assistant.connected:
            return Health.ok()
        return Health.without_home_assistant()

    def not_for(
        self, tool_id: str, arguments: Mapping[str, object], context: RequestContext
    ) -> Outcome | None:
        """ "Turn it down" is for the music, unless a lamp was just spoken of; and nothing is undone
        here after something else."""
        known = words(context.language)
        if known is None:
            return Outcome(key=DECLINED)
        asked = _Asked(arguments, context, known)
        match tool_id:
            case outcomes.UNDO:
                fits = self._last(asked) is not None
            case outcomes.IT:
                fits = bool(asked.about(_it_may_be(asked)))
            case outcomes.ADJUST if asked.text("more"):
                last = self._last(asked)
                fits = last is not None and last.way is not None
            case outcomes.ADJUST if asked.text("it") and asked.text("way") in {"up", "down"}:
                fits = bool(asked.about(_ADJUSTED))
            case _:
                fits = True
        return None if fits else Outcome(key=DECLINED)

    async def run(
        self, tool_id: str, arguments: Mapping[str, object], context: RequestContext
    ) -> Outcome:
        known = words(context.language)
        if known is None:
            return Outcome(key=DECLINED)
        # Home Assistant's agent would do some of this too: who may not ask it may not here.
        if (refused := self.host.refusal(context)) is not None:
            return refused
        asked = _Asked(arguments, context, known)
        try:
            match tool_id:
                case outcomes.ADJUST:
                    return await self._adjust(asked)
                case outcomes.IT:
                    return await self._it(asked)
                case outcomes.ALL_OFF:
                    return await self._all_off(asked)
                case outcomes.UNDO:
                    return await self._undo(asked)
                case _:
                    raise ValueError(f"unknown tool {tool_id}")
        except _AnswerError as answer:
            return answer.outcome
        except DeniedError:
            return Outcome(key="core.ha.denied", severity="warning")
        except HomeAssistantUnavailable:
            return Outcome(key="core.ha.unavailable", severity="error")
        except HomeAssistantError as err:
            self.host.logger.warning("Home Assistant could not do a change: %s", err)
            return Outcome(key="core.devices.cannot", severity="error")

    # What was last changed.

    def _last(self, asked: _Asked) -> _Change | None:
        """The last change there, while nothing else was spoken of since."""
        change = self._changes.get(asked.place or "")
        if change is None or self._clock() - change.at >= KEPT_S:
            return None
        after = asked.context.after or ""
        return change if after.startswith("core.devices.") else None

    def _keep(
        self,
        asked: _Asked,
        before: Sequence[Thing],
        facts: Mapping[str, Fact],
        way: str | None = None,
    ) -> None:
        now = self._clock()
        self._changes = {k: c for k, c in self._changes.items() if now - c.at < KEPT_S}
        if asked.place is not None and before:
            self._changes[asked.place] = _Change((*before,), now, facts, way)

    # Which things.

    def _areas(self) -> dict[str, AreaRef]:
        return {area.id: area for area in self.host.places.areas()}

    def _where(self, asked: _Asked) -> _Where | None:
        """The rooms that were named, or the one that it was asked in; None when that is not
        known."""
        if (room := asked.text("room")) is not None:
            name = area.name if (area := self._areas().get(room)) else room
            return _Where(frozenset({room}), {"room": RoomFact(area_id=room, name=name)}, name)
        if (floor := asked.text("floor")) is not None:
            on_it = frozenset(a.id for a in self._areas().values() if a.floor_id == floor)
            name = next((f.name for f in self.host.places.floors() if f.id == floor), floor)
            return _Where(on_it, {"floor": TextFact(value=name)}, name)
        here = asked.context.area_id
        return None if here is None else _Where(frozenset({here}), {})

    async def _in_rooms(self, asked: _Asked, kind: Kind) -> tuple[list[Thing], dict[str, Fact]]:
        """The things of a kind in the rooms that are meant, and what those are called. Where one
        thermostat is all that there is, it is for every room, so nobody has to go to its own."""
        every, where = await self._home.things({kind}), self._where(asked)
        there = [t for t in every if where is not None and t.area_id in where.areas]
        if there:
            what = asked.words.kind(kind, len(there))
            facts = {"what": TextFact(value=what), **(where.facts if where else {})}
            return without_groups(self._home.allowed(there)), facts
        named = where is not None and bool(where.facts)
        if kind == "climate" and len(every) == 1 and not named:
            return self._home.allowed(every), {"what": TextFact(value=every[0].name)}
        if where is None:
            raise _AnswerError(Outcome(key="core.ask.room", continue_conversation=True))
        if kind == "fan" and asked.text("it"):  # "faster" may be for something else altogether
            raise _AnswerError(Outcome(key=DECLINED))
        raise _AnswerError(self._none_there(asked, kind, where))

    def _none_there(self, asked: _Asked, kind: Kind, where: _Where) -> Outcome:
        facts: dict[str, Fact] = {
            "ha_speech": TextFact(value=""),
            "kind": TextFact(value=asked.words.kind(kind, 2)),
        }
        if "floor" in where.facts:
            facts["floor"] = TextFact(value=where.name)
        else:
            (area_id,) = where.areas
            area = self._areas().get(area_id)
            facts["room"] = TextFact(value=area.name if area is not None else area_id)
        return Outcome(key=NONE_THERE, facts=facts, severity="error")

    async def _named(self, asked: _Asked, name: str) -> list[Thing]:
        """The things of a name, those in the room first. A name that nothing has may be of
        something that is not for this skill."""
        every, where = await self._home.things(_ADJUSTED), self._where(asked)
        there = [t for t in every if where is not None and t.area_id in where.areas]
        named_room = where is not None and bool(where.facts)
        for among in (there,) if named_room else (there, every):
            found = asked.words.named(name, among)
            if not found and among is there:
                found = asked.words.is_kind(name, among)
            if found:
                break
        else:
            raise _AnswerError(Outcome(key=DECLINED))
        may = self._home.allowed(found)
        if len(may) > 1 and among is every:
            facts: dict[str, Fact] = {
                "ha_speech": TextFact(value=""),
                "name": TextFact(value=may[0].name),
            }
            raise _AnswerError(Outcome(key=SEVERAL, facts=facts, severity="error"))
        return may

    async def _these(self, entities: Collection[str]) -> list[Thing]:
        """The things that were spoken of, as they are now."""
        kinds: set[Kind] = {k for k in _ADJUSTED if any(e.startswith(f"{k}.") for e in entities)}
        found = [t for t in await self._home.things(kinds, entities) if t.entity_id in entities]
        if not found:
            raise _AnswerError(Outcome(key=DECLINED))
        return without_groups(self._home.allowed(found))

    def _called(self, asked: _Asked, things: Sequence[Thing]) -> dict[str, Fact]:
        what = things[0].name if len(things) == 1 else asked.words.kind(things[0].kind, len(things))
        return {"what": TextFact(value=what)}

    # Brighter, dimmer, warmer, cooler, faster and slower.

    async def _adjust(self, asked: _Asked) -> Outcome:
        way, things, facts = await self._meant(asked)
        kinds: list[Kind] = [k for k in _FITS[way] if any(t.kind == k for t in things)]
        if not kinds:
            return Outcome(key=DECLINED)
        kind = kinds[0]
        way = _WAYS.get((kind, way), way)
        amount = asked.text("amount") or ""
        if kind == "climate" and amount == "most":  # nobody means the most that a boiler can
            return Outcome(key=DECLINED)
        things = [t for t in things if t.kind == kind]
        ids = tuple(t.entity_id for t in things)
        cannot = Outcome(key="core.devices.cannot", facts=facts, severity="warning", about=ids)
        things = [t for t in things if t.here]
        if not things:
            return cannot
        # Heating that is off cannot be changed, and says so itself.
        on = things if kind == "climate" else [t for t in things if t.on]
        if not on and way == "brighter" and asked.text("complaint"):
            return await self._turn_on(asked, things, facts)
        if not on:
            return Outcome(key="core.devices.nothing_on", facts=facts, about=ids)
        steps: list[tuple[Thing, Step]] = []
        for thing in on:
            try:
                steps.append((thing, self._step(thing, way, amount)))
            except CannotError as err:
                cannot = cannot.model_copy(update={"key": f"core.devices.cannot{err.why}"})
        if not steps:
            return cannot
        about = tuple(thing.entity_id for thing, _ in steps)
        changing = [(thing, step.call) for thing, step in steps if step.call is not None]
        if not changing:
            value = _values(kind, [step for _, step in steps])
            return Outcome(key="core.devices.limit", facts={**facts, **value}, about=about)
        if way in {"warmer", "cooler"}:
            facts["kind"] = TextFact(value=kind)
        done = await self._home.act(changing)
        self._keep(asked, done, facts, way)
        value = _values(kind, [step for thing, step in steps if step.call is None or thing in done])
        return Outcome(key=f"core.devices.{way}", facts={**facts, **value}, about=about)

    async def _meant(self, asked: _Asked) -> tuple[str, list[Thing], dict[str, Fact]]:
        """Which way, which things, and what those are called."""
        if asked.text("more"):
            last = self._last(asked)
            if last is None or last.way is None:
                raise _AnswerError(Outcome(key=DECLINED))
            return last.way, await self._these({t.entity_id for t in last.before}), {**last.facts}
        way = asked.text("way") or ""
        if (name := asked.text("name")) is not None:
            things = await self._named(asked, name)
            return way, things, self._called(asked, things)
        if (kind := asked.text("kind")) is None:
            placed = asked.text("room") or asked.text("floor")
            fits = _FITS[way]
            about = () if placed else asked.about(fits)
            for one in fits:
                if of_kind := [e for e in about if e.startswith(f"{one}.")]:
                    things = await self._these(of_kind)
                    return way, things, self._called(asked, things)
            kind = fits[-1]
        for one in _ADJUSTED:
            if one == kind and one in _FITS[way]:
                things, facts = await self._in_rooms(asked, one)
                return way, things, facts
        raise _AnswerError(Outcome(key=DECLINED))

    def _step(self, thing: Thing, way: str, amount: str) -> Step:
        """What one thing comes to, by how it is now."""
        up = 1 if way in _MORE else -1
        times = {"bit": 0.5, "lot": 2.0}.get(amount, 1.0)
        if thing.kind == "climate":
            by = Decimal(str(self.settings.temperature_step)) * (2 if amount == "lot" else 1)
            return thing.warmed(up * by)
        if thing.kind == "fan":
            return thing.quickened(up * (100 if amount == "most" else 2 if amount == "lot" else 1))
        if way in {"warmer", "cooler"}:
            step = 10_000 if amount == "most" else round(KELVIN_STEP * times)
            return thing.whitened(-up * step)
        points = 100 if amount == "most" else round(self.settings.brightness_step * times)
        return thing.brightened(up * points)

    async def _turn_on(
        self, asked: _Asked, things: Sequence[Thing], facts: Mapping[str, Fact]
    ) -> Outcome:
        done = await self._home.act([(thing, thing.switched("on")) for thing in things])
        self._keep(asked, done, facts)
        about = tuple(thing.entity_id for thing in done)
        return Outcome(key="core.devices.on", facts={**facts}, about=about)

    # What was just spoken of.

    async def _it(self, asked: _Asked) -> Outcome:
        power = asked.text("power")
        about = asked.about({"light", "fan"} if power else _it_may_be(asked))
        if power and not about:
            return await self._have_switched(asked, power)
        if not about:
            return Outcome(key=DECLINED)
        things = await self._these(about)
        facts = self._called(asked, things)
        cannot = Outcome(key="core.devices.cannot", facts=facts, severity="warning", about=about)
        things = [thing for thing in things if thing.here]
        steps: list[tuple[Thing, Step]] = []
        for thing in things:
            try:
                steps.append((thing, self._given(asked, thing)))
            except CannotError as err:
                cannot = cannot.model_copy(update={"key": f"core.devices.cannot{err.why}"})
        if not steps:
            return cannot
        done = await self._home.act([(t, step.call) for t, step in steps if step.call is not None])
        self._keep(asked, done, facts)
        ids = tuple(thing.entity_id for thing, _ in steps)
        if power:
            return Outcome(key=f"core.devices.{power}", facts=facts, about=ids)
        if asked.number("percent") == 0:
            return Outcome(key="core.devices.off", facts=facts, about=ids)
        value = _values(things[0].kind, [step for _, step in steps])
        if (colour := asked.text("colour")) is not None:
            value = {"colour": TextFact(value=asked.words.colour(colour))}
        return Outcome(key="core.devices.set", facts={**facts, **value}, about=ids)

    def _given(self, asked: _Asked, thing: Thing) -> Step:
        """What one thing comes to that is turned off or on, or given a value."""
        if (power := asked.text("power")) is not None:
            return Step(None, thing.switched(power))
        if (colour := asked.text("colour")) is not None:
            return thing.coloured(colour)
        if (degrees := asked.number("degrees")) is not None:
            return thing.heated(Decimal(degrees))
        percent = asked.number("percent") or 0
        return thing.turned(percent) if thing.kind == "fan" else thing.lit(percent)

    async def _have_switched(self, asked: _Asked, power: str) -> Outcome:
        """Have Home Assistant's own agent turn the one thing that was spoken of off or on, for
        what this skill does not change itself."""
        about = asked.about(_LEFT_TO_AGENT)
        if len(about) != 1 or len(asked.context.about) != 1:
            return Outcome(key=DECLINED)
        if not self.host.may_control(about[0]):
            raise DeniedError
        name = await self._home.name_of(about[0])
        if name is None:
            return Outcome(key=DECLINED)
        said = asked.words.request(power, name)
        outcome = await self.host.delegate(said, asked.context)
        return Outcome(key=DECLINED) if outcome.key.startswith("core.ha.no_match") else outcome

    # Everything.

    async def _all_off(self, asked: _Asked) -> Outcome:
        home = asked.text("home") is not None
        where = None if home else self._where(asked)
        if where is None and not home:
            return Outcome(key="core.ask.room", continue_conversation=True)
        every = await self._home.things(self.settings.everything)
        there = [t for t in every if t.on and (where is None or t.area_id in where.areas)]
        facts = dict(where.facts) if where is not None else {}
        calls = [
            (thing, call)
            for thing in without_groups(self._home.allowed(there))
            if (call := _ended(thing)) is not None
        ]
        if not calls:
            return Outcome(key="core.devices.nothing_on", facts=facts)
        if home and asked.text("sure") is None:
            things = asked.words.counted((thing for thing, _ in calls), now=True)
            ask = Ask(argument="sure", yes="yes")
            facts["things"] = ListFact(items=things)
            return Outcome(key="core.devices.which_all", facts=facts, ask=ask)
        done = await self._home.act(calls)
        self._keep(asked, done, {})
        facts["things"] = ListFact(items=asked.words.counted(done))
        about = tuple(thing.entity_id for thing in done)
        return Outcome(key="core.devices.all_off", facts=facts, about=about)

    # Undoing.

    async def _undo(self, asked: _Asked) -> Outcome:
        last = self._last(asked)
        if last is None or asked.place is None:
            return Outcome(key=DECLINED)
        before = self._home.allowed(last.before)
        done = await self._home.act(
            [(thing, call) for thing in before if (call := thing.restored()) is not None]
        )
        for player in (thing for thing in before if thing.kind == "media_player"):
            paused = (call := player.quietened()) is not None and call.service == "media_pause"
            said = asked.words.request("resume" if paused else "on", player.name)
            outcome = await self.host.delegate(said, asked.context)
            if outcome.key.startswith("core.ha.done"):
                done.append(player)
        if not done:
            return Outcome(key="core.devices.cannot", facts={**last.facts}, severity="warning")
        self._changes.pop(asked.place, None)
        about = tuple(thing.entity_id for thing in done)
        return Outcome(key="core.devices.undone", facts={**last.facts}, about=about)


def _it_may_be(asked: _Asked) -> Collection[str]:
    """The kinds of things that can be given what is asked for."""
    if asked.text("power") is not None:
        return {"light", "fan", *_LEFT_TO_AGENT}
    if asked.text("colour") is not None:
        return {"light"}
    return {"climate"} if asked.number("degrees") is not None else {"light", "fan"}


def _ended(thing: Thing) -> Call | None:
    return thing.quietened() if thing.kind == "media_player" else thing.switched("off")


def _values(kind: Kind, steps: Sequence[Step]) -> dict[str, Fact]:
    """The value that they all have now; none when they differ, or have none to say."""
    values = {step.value for step in steps}
    value = values.pop() if len(values) == 1 else None
    if value is None:
        return {}
    if kind == "climate":
        return {"degrees": NumberFact(value=f"{Decimal(value).normalize():f}")}
    return {"percent": CountFact(value=int(value))}


__all__ = ["DevicesSettings", "DevicesSkill"]
