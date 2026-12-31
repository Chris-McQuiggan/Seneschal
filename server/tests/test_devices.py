"""core.skill.devices: lights, heating and fans by how they are now, "it", everything off, and
undoing (docs/modules/skill-devices.md)."""

from __future__ import annotations

import math
from importlib import resources
from typing import Any

import pytest

from seneschal.api import (
    DECLINED,
    CountFact,
    HomeAssistantError,
    HomeAssistantUnavailable,
    ListFact,
    NumberFact,
    Outcome,
    RequestContext,
    SlotList,
    TextFact,
)
from seneschal.modules.intent_templates import IntentTemplatesSettings, TemplateIntents
from seneschal.modules.skill_devices import DevicesSettings, DevicesSkill
from seneschal.modules.skill_homeassistant.outcomes import outcome_from_response, together
from tests.fakes.assist import DEVICES, answered, recognised
from tests.fakes.host import FakeHa, FakeHost
from tests.fakes.house import CHAT, HALL, Places, at
from tests.test_several import DEBUG, Home, home, house

__all__ = ["home", "house"]

KITCHEN = at("kitchen")
WHITE = {"supported_color_modes": ["color_temp"], "color_mode": "color_temp"}


def bright(percent: int) -> int:
    return round(percent * 2.55)


class DevicesHa(FakeHa):
    """Home Assistant with some lights, heating, fans and players, which do as they are told."""

    def __init__(self) -> None:
        super().__init__()
        self.states: dict[str, tuple[str, dict[str, Any]]] = {}
        self.entries: dict[str, dict[str, Any]] = {}
        self.rooms: dict[str, str] = {}
        #: The services that fail.
        self.fails: set[str] = set()

    def add(self, entity: str, room: str | None, state: str, name: str, **more: object) -> None:
        self.states[entity] = state, {"friendly_name": name, **more}
        self.entries[entity] = {"options": {"conversation": {"should_expose": True}}}
        if room is not None:
            self.rooms[entity] = room

    @property
    def called(self) -> list[tuple[str, str, dict[str, object]]]:
        """What was done, by service, with the entities and the data."""
        return [
            (
                f"{p['domain']}.{p['service']}",
                " ".join(p["target"]["entity_id"]),  # pyright: ignore
                p["service_data"],  # pyright: ignore
            )
            for kind, p in self.sent
            if kind == "call_service"
        ]

    async def command(self, type_: str, **payload: object) -> object:
        await super().command(type_, **payload)
        if type_ == "get_states":
            return [
                {"entity_id": e, "state": s, "attributes": a} for e, (s, a) in self.states.items()
            ]
        if type_ == "config/entity_registry/get_entries":
            ids = payload["entity_ids"]
            assert isinstance(ids, list)
            return {e: self.entries.get(e) for e in ids}  # pyright: ignore
        assert type_ == "call_service", type_
        self._act(payload)
        return None

    def _act(self, payload: Any) -> None:
        service, data = payload["service"], dict(payload["service_data"])
        if f"{payload['domain']}.{service}" in self.fails:
            raise HomeAssistantError("home_assistant_error", "no")
        if "brightness_pct" in data:
            data["brightness"] = math.ceil(data.pop("brightness_pct") * 2.55)
        after = {"turn_on": "on", "turn_off": "off", "media_pause": "paused"}
        for entity in payload["target"]["entity_id"]:
            state, attributes = self.states[entity]
            self.states[entity] = after.get(service, state), {**attributes, **data}


class Trial:
    """The skill in a home, by the sentences that people say."""

    def __init__(self, **settings: Any) -> None:
        self.host, self.ha = FakeHost(), DevicesHa()
        self.host.ha = self.ha
        self.places = Places()
        self.places.room_of = self.ha.rooms.get  # pyright: ignore[reportAttributeAccessIssue]
        self.host.where = self.places
        self.now = 0.0
        self.skill = DevicesSkill(self.host, DevicesSettings(**settings), clock=lambda: self.now)
        manifest = DevicesSkill.manifest()
        self.tools = {tool.id: tool for tool in manifest.tools}
        self.declared = {tool.id: {*tool.outcomes} for tool in manifest.tools}
        self.sentences = sentences()
        self.last: Outcome | None = None

    async def say(self, text: str, context: RequestContext = HALL, **more: object) -> Outcome:
        """What comes of a request, after the last one there. `more` answers a question of its."""
        update: dict[str, object] = {"text": text}
        if self.last is not None:
            update |= {"after": self.last.key, "about": self.last.about}
        context = context.model_copy(update=update)
        for match in self.sentences.recognize(text, context):
            if self.skill.not_for(match.tool_id, match.arguments, context) is not None:
                continue
            arguments = {**match.arguments, **more}
            outcome = await self.skill.run(match.tool_id, arguments, context)
            if outcome.key != DECLINED:
                if not self.host.delegated:
                    assert outcome.key in self.declared[match.tool_id], outcome.key
                self.last = outcome
                return outcome
        return Outcome(key=DECLINED)

    async def comes(self, text: str, context: RequestContext = HALL, **more: object) -> str:
        return (await self.say(text, context, **more)).key.removeprefix("core.devices.")

    def heard(self, *about: str, key: str = "core.ha.done.turned_on") -> None:
        """What the last reply was about."""
        self.last = Outcome(key=key, about=about)

    def percent(self, entity: str) -> int:
        return round(self.ha.states[entity][1]["brightness"] / 2.55)


def sentences() -> TemplateIntents:
    m = TemplateIntents(FakeHost(), IntentTemplatesSettings())
    text = (resources.files("seneschal.modules.skill_devices") / "sentences/en.json").read_text()
    tools = {tool.id: tool for tool in DevicesSkill.manifest().tools}
    assert m.load_sentences({"core.skill.devices": {"en": text}}, tools) == ()
    rooms = ("hall", "kitchen", "study", "attic")
    m.set_slot_lists(
        {
            "area": SlotList(values=tuple((r, r) for r in rooms)),
            "floor": SlotList(values=(("upstairs", "first"), ("downstairs", "ground"))),
        }
    )
    return m


@pytest.fixture
def t() -> Trial:
    t = Trial()
    dims = {"supported_color_modes": ["brightness"], "color_mode": "brightness"}
    t.ha.add("light.hall", "hall", "on", "Hall light", brightness=bright(60), **dims)
    t.ha.add("light.stairs", "hall", "on", "Stair light", brightness=bright(40), **dims)
    t.ha.add("light.porch", "hall", "off", "Porch light", **dims)
    t.ha.add("light.reading", "study", "on", "Reading lamp", brightness=bright(50), **dims)
    t.ha.add("climate.hall", "hall", "heat", "Hall thermostat", temperature=20, **LIMITS)
    t.ha.add("fan.hall", "hall", "on", "Hall fan", **{**FAN, "percentage": 50})
    return t


LIMITS: dict[str, Any] = {"min_temp": 7, "max_temp": 30, "target_temp_step": 0.5}
FAN: dict[str, Any] = {"supported_features": 1, "percentage_step": 25.0}


def text(outcome: Outcome, fact: str = "what") -> str:
    found = outcome.facts[fact]
    assert isinstance(found, TextFact)
    return found.value


# Lights.


@pytest.mark.parametrize(
    ("said", "hall", "stairs"),
    [
        ("dim the lights", 40, 20),
        ("turn the lights down", 40, 20),
        ("make it darker in here", 40, 20),
        ("it's too bright", 40, 20),
        ("brighter", 80, 60),
        ("turn the lights up a bit", 70, 50),
        ("much brighter", 100, 80),
        ("it's too dark in here", 80, 60),
        ("full brightness", 100, 100),
        ("turn the lights all the way down", 1, 1),
    ],
)
async def test_lights_that_are_on_change_by_as_much_as_each_other(
    t: Trial, said: str, hall: int, stairs: int
) -> None:
    outcome = await t.say(said)
    assert (t.percent("light.hall"), t.percent("light.stairs")) == (hall, stairs)
    assert t.ha.states["light.porch"][0] == "off"
    assert t.percent("light.reading") == 50
    assert text(outcome) == "lights"
    assert outcome.about == ("light.hall", "light.stairs")
    assert ("percent" in outcome.facts) == (hall == stairs)


async def test_dimming_never_turns_a_light_off_and_says_when_it_can_go_no_further(t: Trial) -> None:
    assert await t.comes("dim the lights a lot") == "dimmer"
    assert (t.percent("light.hall"), t.percent("light.stairs")) == (20, 1)
    assert await t.comes("dimmer") == "dimmer"
    outcome = await t.say("dimmer")
    assert outcome.key == "core.devices.limit"
    assert outcome.facts["percent"] == CountFact(value=1)
    assert {t.ha.states[e][0] for e in ("light.hall", "light.stairs")} == {"on"}


async def test_another_room_a_floor_and_a_name(t: Trial) -> None:
    outcome = await t.say("dim the study lights")
    assert t.percent("light.reading") == 30
    assert outcome.facts["room"].model_dump()["name"] == "Study"
    assert await t.comes("dim the lights upstairs") == "dimmer"
    assert t.percent("light.reading") == 10
    outcome = await t.say("make the reading light brighter")
    assert (text(outcome), outcome.facts["percent"]) == ("Reading lamp", CountFact(value=30))
    assert await t.comes("dim the lamp", at("study")) == "dimmer"
    assert t.percent("light.reading") == 10
    assert await t.comes("dim the disco ball") == DECLINED  # which Home Assistant may know
    assert t.percent("light.hall") == 60


async def test_a_name_that_several_have_is_asked_after(t: Trial) -> None:
    t.ha.add("light.other", "kitchen", "on", "Reading lamp")
    outcome = await t.say("dim the reading lamp")
    assert (outcome.key, text(outcome, "name")) == ("core.ha.error.several", "Reading lamp")
    assert not t.ha.called


async def test_nothing_is_turned_on_but_for_somebody_in_the_dark(t: Trial) -> None:
    for entity in ("light.hall", "light.stairs"):
        t.ha.states[entity] = "off", {**t.ha.states[entity][1], "brightness": None}
    assert await t.comes("dim the lights") == "nothing_on"
    assert await t.comes("turn the lights up") == "nothing_on"
    assert not t.ha.called
    assert await t.comes("it's too dark in here") == "on"
    assert t.ha.called == [("light.turn_on", "light.hall light.porch light.stairs", {})]
    assert await t.comes("undo that") == "undone"
    assert t.ha.states["light.porch"][0] == "off"


async def test_a_room_without_and_nobody_knows_which_room(t: Trial) -> None:
    outcome = await t.say("dim the lights", at("attic"))
    assert outcome.key == "core.ha.error.no_valid_targets"
    assert (text(outcome, "kind"), text(outcome, "room")) == ("lights", "Attic")
    assert (await t.say("dim the lights upstairs", CHAT)).key == "core.devices.dimmer"
    t.ha.rooms["light.reading"] = "attic"
    outcome = await t.say("dim the lights upstairs", CHAT)
    assert text(outcome, "floor") == "Upstairs"
    t.last = None
    outcome = await t.say("dim the lights", CHAT)
    assert (outcome.key, outcome.continue_conversation) == ("core.ask.room", True)
    assert (await t.say("dim the lights", CHAT, room="hall")).key == "core.devices.dimmer"


async def test_what_cannot_be_dimmed_is_said_and_the_others_are(t: Trial) -> None:
    t.ha.add("light.plain", "kitchen", "on", "Plain light", supported_color_modes=["onoff"])
    assert await t.comes("dim the lights", KITCHEN) == "cannot"
    t.ha.rooms["light.plain"] = "hall"
    assert await t.comes("dim the lights") == "dimmer"
    assert all("light.plain" not in entities for _, entities, _ in t.ha.called)
    t.ha.states["light.reading"] = "unavailable", t.ha.states["light.reading"][1]
    assert await t.comes("dim the reading lamp") == "cannot"


async def test_a_group_does_not_change_its_lights_twice(t: Trial) -> None:
    ids = ["light.hall", "light.stairs"]
    modes = ["brightness"]
    t.ha.add("light.all", "hall", "on", "All", entity_id=ids, supported_color_modes=modes)
    t.ha.add("light.hue", "hall", "on", "Hue", is_hue_group=True, supported_color_modes=modes)
    await t.say("dim the lights")
    assert {e for _, entities, _ in t.ha.called for e in entities.split()} == {*ids}


async def test_the_colour_of_white(t: Trial) -> None:
    more = {"color_temp_kelvin": 3000, "min_color_temp_kelvin": 2200, "max_color_temp_kelvin": 6500}
    t.ha.add("light.white", "kitchen", "on", "White", brightness=255, **WHITE, **more)
    outcome = await t.say("make the lights warmer", KITCHEN)
    assert outcome.key == "core.devices.warmer"
    assert text(outcome, "kind") == "light"
    assert t.ha.called[-1][2] == {"color_temp_kelvin": 2500}
    assert await t.comes("a bit warmer", KITCHEN) == "warmer"  # the lights, spoken of just now
    assert t.ha.called[-1][2] == {"color_temp_kelvin": 2250}
    assert await t.comes("warmer", KITCHEN) == "warmer"
    assert await t.comes("warmer", KITCHEN) == "limit"
    assert await t.comes("a much cooler light", KITCHEN) == "cooler"
    assert t.ha.called[-1][2] == {"color_temp_kelvin": 3200}
    assert await t.comes("make the lights warmer") == "cannot"  # those in the hall


# Heating.


@pytest.mark.parametrize(
    ("said", "degrees"),
    [
        ("turn the heating up", "21"),
        ("make it warmer in here", "21"),
        ("a bit warmer", "21"),
        ("it's too cold", "21"),
        ("turn the heating up a lot", "22"),
        ("turn the thermostat down", "19"),
        ("it's too hot in here", "19"),
    ],
)
async def test_heating_goes_a_degree_at_a_time(t: Trial, said: str, degrees: str) -> None:
    outcome = await t.say(said)
    assert outcome.facts["degrees"] == NumberFact(value=degrees)
    assert text(outcome) == "heating"
    assert t.ha.called == [
        ("climate.set_temperature", "climate.hall", {"temperature": int(degrees)})
    ]


async def test_the_only_thermostat_is_for_every_room(t: Trial) -> None:
    assert text(await t.say("it's too cold", at("study"))) == "Hall thermostat"
    assert (await t.say("turn the heating up in the study")).key.endswith("no_valid_targets")
    t.last = None
    assert (await t.say("it's too cold", CHAT)).key == "core.devices.warmer"
    t.ha.add("climate.attic", "attic", "heat", "Attic", temperature=18, **LIMITS)
    t.last = None
    assert (await t.say("it's too cold", at("study"))).key.endswith("no_valid_targets")


@pytest.mark.parametrize(
    ("state", "attributes", "said", "comes"),
    [
        ("off", {"temperature": 20}, "warmer", "cannot.off"),
        (
            "heat_cool",
            {"temperature": None, "target_temp_low": 18, "target_temp_high": 24},
            "warmer",
            "cannot.range",
        ),
        ("heat", {"temperature": None}, "warmer", "cannot"),
        ("heat", {"temperature": 30}, "warmer", "limit"),
        ("heat", {"temperature": 7}, "cooler", "limit"),
    ],
)
async def test_heating_that_cannot_be_changed(
    t: Trial, state: str, attributes: dict[str, Any], said: str, comes: str
) -> None:
    t.ha.add("climate.hall", "hall", state, "Hall thermostat", **{**LIMITS, **attributes})
    assert await t.comes(said) == comes
    assert not t.ha.called


async def test_heating_is_set_to_what_it_can_be() -> None:
    t = Trial(temperature_step=0.5)
    t.ha.add("climate.x", "hall", "heat", "X", temperature=20.5, target_temp_step=1, max_temp=22)
    await t.say("turn the heating up")
    await t.say("turn the heating up")
    assert [data["temperature"] for *_, data in t.ha.called] == [21.5, 22]


# Fans.


async def test_a_fan_goes_by_its_own_steps(t: Trial) -> None:
    outcome = await t.say("turn the fan down")
    assert (outcome.key, outcome.facts["percent"]) == ("core.devices.slower", CountFact(value=25))
    assert text(outcome) == "fan"
    assert await t.comes("slower") == "limit"
    assert await t.comes("turn it up a lot") == "faster"
    assert t.ha.states["fan.hall"][1]["percentage"] == 75
    assert await t.comes("faster", at("study")) == "faster"  # the one that was just spoken of
    t.last = None
    assert await t.comes("faster", at("study")) == DECLINED
    t.ha.states["fan.hall"] = "off", {**FAN, "friendly_name": "Hall fan", "percentage": 0}
    assert await t.comes("turn the fan up") == "nothing_on"


# What was just spoken of.


async def test_it_is_what_home_assistant_acted_on(t: Trial) -> None:
    t.heard("light.reading")
    assert await t.comes("a bit dimmer") == "dimmer"
    assert t.percent("light.reading") == 40
    assert await t.comes("set it to 70 percent") == "set"
    assert t.percent("light.reading") == 70
    assert await t.comes("turn it off again") == "off"
    assert t.ha.states["light.reading"][0] == "off"
    assert await t.comes("turn it back on") == "on"
    assert await t.comes("set it to 0 percent") == "off"
    assert t.percent("light.hall") == 60


async def test_a_colour(t: Trial) -> None:
    modes = ["color_temp", "hs"]
    t.ha.add("light.party", "hall", "on", "Party", brightness=255, supported_color_modes=modes)
    t.heard("light.party")
    outcome = await t.say("make it red")
    assert text(outcome, "colour") == "red"
    assert t.ha.called[-1] == ("light.turn_on", "light.party", {"color_name": "red"})
    assert text(await t.say("make it warm white"), "colour") == "warm white"
    assert t.ha.called[-1][2] == {"color_temp_kelvin": 2700}
    t.heard("light.hall")
    assert await t.comes("make it red") == "cannot"
    assert await t.comes("make it white") == "cannot"


async def test_it_is_heating_or_a_fan_too(t: Trial) -> None:
    t.heard("climate.hall")
    outcome = await t.say("set it to 22 degrees")
    assert (outcome.key, outcome.facts["degrees"]) == ("core.devices.set", NumberFact(value="22"))
    assert await t.comes("turn it down") == "cooler"
    assert await t.comes("set it to 50 percent") == DECLINED
    t.heard("fan.hall")
    assert await t.comes("set it to 75 percent") == "set"
    assert t.ha.states["fan.hall"][1]["percentage"] == 75
    assert await t.comes("turn it off") == "off"


@pytest.mark.parametrize(
    "said",
    ["turn it off", "turn it up", "turn it down", "make it red", "50 percent", "more", "undo that"],
)
async def test_with_nothing_to_be_it_these_are_for_others(t: Trial, said: str) -> None:
    assert await t.comes(said) == DECLINED
    t.heard(key="core.ha.done.timer_started")
    assert await t.comes(said) == DECLINED
    t.heard("lock.front", "cover.garage", key="core.ha.query_answer.state")
    assert await t.comes(said) == DECLINED
    assert not t.ha.called


async def test_a_socket_is_left_to_home_assistants_agent(t: Trial) -> None:
    t.ha.add("switch.coffee", "kitchen", "on", "Coffee machine")
    t.heard("switch.coffee")
    assert (await t.say("turn it off again")).key == "core.ha.done"
    assert t.host.delegated == ["turn off Coffee machine"]
    t.host.agent = lambda _text: Outcome(key="core.ha.no_match")
    assert (await t.say("turn it on")).key == DECLINED
    t.host.denied.add("switch.coffee")
    t.heard("switch.coffee")
    assert (await t.say("turn it off")).key == "core.ha.denied"
    t.heard("switch.gone")
    assert (await t.say("turn it off")).key == DECLINED
    t.heard("switch.coffee", "switch.gone")
    assert (await t.say("turn it off")).key == DECLINED
    assert not t.ha.called


async def test_more_of_the_same(t: Trial) -> None:
    await t.say("dim the lights")
    assert await t.comes("a bit more") == "dimmer"
    assert t.percent("light.hall") == 30
    t.now = 61
    assert await t.comes("more") == DECLINED


# Everything.


@pytest.fixture
def busy(t: Trial) -> Trial:
    t.ha.add("media_player.hall", "hall", "playing", "Hall speaker", supported_features=1)
    t.ha.add("media_player.tv", "hall", "playing", "Old TV", supported_features=256)
    t.ha.add("media_player.odd", "hall", "playing", "Odd", supported_features=0)
    t.ha.add("switch.freezer", "hall", "on", "Freezer")
    return t


async def test_everything_in_a_room_is_what_is_on_there(busy: Trial) -> None:
    outcome = await busy.say("turn everything off")
    assert outcome.facts["things"] == ListFact(items=("2 lights", "one fan", "what was playing"))
    assert busy.ha.called == [
        ("fan.turn_off", "fan.hall", {}),
        ("light.turn_off", "light.hall light.stairs", {}),
        ("media_player.media_pause", "media_player.hall", {}),
        ("media_player.turn_off", "media_player.tv", {}),
    ]
    assert busy.ha.states["climate.hall"][0] == "heat"
    outcome = await busy.say("turn off everything in the study")
    assert outcome.facts["room"].model_dump()["name"] == "Study"
    assert busy.ha.states["light.reading"][0] == "off"
    assert await busy.comes("everything off") == "nothing_on"
    assert (await busy.say("turn everything off", CHAT)).key == "core.ask.room"


async def test_the_whole_house_is_asked_about_first(busy: Trial) -> None:
    outcome = await busy.say("turn off everything in the house")
    assert outcome.key == "core.devices.which_all"
    assert outcome.facts["things"] == ListFact(items=("3 lights", "one fan", "what's playing"))
    assert outcome.ask is not None
    assert (outcome.ask.argument, outcome.ask.yes) == ("sure", "yes")
    assert not busy.ha.called
    outcome = await busy.say("turn off everything in the house", HALL, sure="yes")
    assert outcome.key == "core.devices.all_off"
    assert busy.ha.states["light.reading"][0] == "off"


async def test_everything_is_what_the_administrator_chose() -> None:
    t = Trial(all_fans=False, all_playing=False)
    t.ha.add("fan.hall", "hall", "on", "Fan")
    t.ha.add("media_player.hall", "hall", "playing", "Speaker", supported_features=1)
    assert await t.comes("turn everything off") == "nothing_on"


# Undoing.


async def test_undoing_puts_each_thing_back(busy: Trial) -> None:
    before = {**busy.ha.states}
    await busy.say("turn everything off")
    assert await busy.comes("undo that") == "undone"
    assert busy.host.delegated == ["resume Hall speaker", "turn on Old TV"]
    assert ("fan.turn_on", "fan.hall", {"percentage": 50}) in busy.ha.called
    for entity in ("light.hall", "light.stairs", "fan.hall"):
        assert busy.ha.states[entity] == before[entity]
    assert await busy.comes("undo that") == DECLINED


@pytest.mark.parametrize(
    ("said", "back"),
    [
        ("dim the lights", "put it back"),
        ("turn the heating up", "put it back how it was"),
        ("turn the fan up", "cancel that"),
    ],
)
async def test_undoing_a_change(t: Trial, said: str, back: str) -> None:
    before = {**t.ha.states}
    await t.say(said)
    assert t.ha.states != before
    assert await t.comes(back) == "undone"
    assert t.ha.states == before


@pytest.mark.parametrize(
    ("mode", "attributes"),
    [
        ("hs", {"hs_color": (10, 80)}),
        ("rgbw", {"rgbw_color": (1, 2, 3, 4)}),
        ("color_temp", {"color_temp_kelvin": 3000}),
    ],
)
async def test_a_colour_comes_back(t: Trial, mode: str, attributes: dict[str, Any]) -> None:
    modes = {"supported_color_modes": ["hs", "color_temp"], "color_mode": mode}
    t.ha.add("light.party", "hall", "on", "Party", brightness=100, **modes, **attributes)
    t.heard("light.party")
    await t.say("make it green")
    await t.say("undo that")
    assert t.ha.called[-1][2] == {"brightness": 100, **attributes}


async def test_nothing_is_undone_after_a_minute_or_something_else(t: Trial) -> None:
    await t.say("dim the lights")
    t.now = 61
    assert await t.comes("undo that") == DECLINED
    await t.say("dim the lights")
    t.heard(key="core.clock.time")
    assert await t.comes("undo that") == DECLINED


# What may be changed.


async def test_what_is_denied_or_not_exposed_stays_as_it_is(busy: Trial) -> None:
    busy.host.denied |= {"light.hall", "fan.hall", "media_player.hall"}
    busy.ha.entries["light.stairs"]["options"] = {"conversation": {"should_expose": False}}
    assert (await busy.say("dim the lights")).key == "core.devices.nothing_on"  # but the porch
    assert (await busy.say("turn the fan up")).key == "core.ha.denied"
    assert (await busy.say("dim the stair light")).key == DECLINED
    await busy.say("turn everything off")
    assert [entities for _, entities, _ in busy.ha.called] == ["media_player.tv"]


async def test_what_was_never_asked_about_is_as_home_assistant_has_it(t: Trial) -> None:
    t.ha.entries["light.hall"] = {"entity_category": "config", "hidden_by": None}
    t.ha.entries["light.stairs"] = {"entity_category": None, "hidden_by": None}
    t.ha.add("light.loose", None, "on", "Loose light", supported_color_modes=["brightness"])
    del t.ha.entries["light.loose"]
    assert await t.comes("dim the loose light") == DECLINED
    t.heard("light.loose")
    assert await t.comes("dim it") == "dimmer"
    t.last = None
    await t.say("dim the lights")
    assert [entities for _, entities, _ in t.ha.called] == ["light.loose", "light.stairs"]


async def test_a_character_that_may_not_ask_home_assistant_may_not_here(t: Trial) -> None:
    t.host.refused = Outcome(key="core.character.not_permitted")
    context = HALL.model_copy(update={"text": "dim the lights"})
    outcome = await t.skill.run("core.devices.adjust", {"way": "dimmer", "kind": "light"}, context)
    assert outcome == t.host.refused
    assert not t.ha.sent


# When Home Assistant does not do it.


async def test_some_of_it_fails(busy: Trial) -> None:
    busy.ha.fails = {"light.turn_off"}
    outcome = await busy.say("turn everything off")
    assert outcome.facts["things"] == ListFact(items=("one fan", "what was playing"))
    busy.ha.fails = {"light.turn_on"}
    assert (await busy.say("dim the lights")).key == "core.devices.cannot"


async def test_home_assistant_is_away(t: Trial) -> None:
    assert t.skill.health().state == "ok"
    t.ha.connected, t.ha.error = False, HomeAssistantUnavailable()
    assert (await t.say("dim the lights")).key == "core.ha.unavailable"
    assert t.skill.health().state == "down"


async def test_another_language_is_left_to_home_assistant(t: Trial) -> None:
    german = HALL.model_copy(update={"language": "de"})
    for tool in t.tools:
        assert t.skill.not_for(tool, {}, german) == Outcome(key=DECLINED)
        assert await t.skill.run(tool, {}, german) == Outcome(key=DECLINED)


# What is no request of these.


@pytest.mark.parametrize(
    "said",
    [
        "i'm cold",
        "it's dark outside",
        "is it too cold for a walk",
        "set the kitchen lights to 50 percent",
        "dim the lights to 20 percent",
        "turn the heating up to 22",
        "turn off the lights",
        "turn the music up",
        "louder",
        "turn the volume down",
        "turn everything on",
    ],
)
async def test_left_to_the_others(t: Trial, said: str) -> None:
    assert await t.comes(said) == DECLINED
    assert not t.ha.called


# What the last reply was about, in the core.


def test_home_assistants_answer_says_what_it_was_about() -> None:
    lamp = {"type": "entity", "id": "light.reading", "name": "Reading lamp"}
    room = {"type": "area", "id": "study", "name": "Study"}
    one = outcome_from_response(answered(success=[room, lamp], failed=[]))
    two = outcome_from_response(answered("query_answer", success=[{**lamp, "id": "fan.x"}]))
    assert (one.about, two.about) == (("light.reading",), ("fan.x",))
    assert together([one, two, one]).about == ("light.reading", "fan.x")


async def test_it_is_heard_in_a_conversation(home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    lamp = {"type": "entity", "id": "light.reading", "name": "Reading lamp"}
    acted: list[dict[str, Any]] = []
    home.api.ha.handlers |= {
        "conversation/process": lambda m: answered(success=[lamp], failed=[]),
        "config/entity_registry/get_entries": lambda _m: {},
        "call_service": acted.append,
    }
    assert recognised("turn on the reading lamp") is not None
    assert "light.reading" in DEVICES
    await home.say("turn on the reading lamp")
    assert await home.comes("turn it off again") == ["devices.off"]
    assert acted[-1]["target"] == {"entity_id": ["light.reading"]}
    # In one sentence too, and elsewhere "it" is nothing.
    assert await home.comes("turn on the reading lamp and turn it off", "dev-kitchen") == [
        "ha.done.turned_on",
        "devices.off",
    ]
    clock = home.api.core.conversation._clock  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(home.api.core.conversation, "_clock", lambda: clock() + 61)
    count = len(acted)
    await home.say("turn it off again")
    assert len(acted) == count


@pytest.mark.parametrize(
    ("said", "parts"),
    [
        ("it's too dark in here, turn on the lights", ("turn on the lights",)),
        ("turn on the lights, it's too dark in here", ("turn on the lights",)),
        (
            "it's too dark in the kitchen, turn on the lights",
            ("turn on the lights in the kitchen",),
        ),
        (
            "it's too bright, turn off the lights and play some jazz",
            ("turn off the lights", "play some jazz"),
        ),
        ("dim the lights and play some jazz", ("dim the lights", "play some jazz")),
        ("it's too dark in here", ()),
    ],
)
async def test_a_complaint_beside_a_request_is_its_reason(
    home: Home, said: str, parts: tuple[str, ...]
) -> None:
    assert await home.parts(said) == parts


async def test_an_administrators_own_sentence_comes_first(home: Home) -> None:
    own = {**(recognised("turn off the lights") or {}), "source": "custom"}

    def debug(message: dict[str, Any]) -> dict[str, Any]:
        return {"results": [own for _ in message["sentences"]]}

    home.api.ha.handlers[DEBUG] = debug
    await home.say("dim the lights")
    assert home.given == ["dim the lights"]
