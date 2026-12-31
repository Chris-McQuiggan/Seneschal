"""A small home in Home Assistant, with its real English sentences: it says what it makes of a
request without running it, and keeps the requests that it was given to run."""

from __future__ import annotations

from functools import cache
from typing import Any

from hassil import Intents, recognize_all, recognize_best
from hassil.intents import SlotList, TextSlotList
from hassil.models import UnmatchedTextEntity
from hassil.recognize import MISSING_ENTITY, RecognizeResult
from home_assistant_intents import get_intents

from seneschal.api import AreaRef, FloorRef, HomeAssistantError
from seneschal.core.modules import NoPlaces
from tests.fakes.host import FakeHa, FakeHost

ROOMS = ("Kitchen", "Study", "Living room", "Bedroom", "Hall")
#: What there is, by entity, with the room it is in.
DEVICES = {
    "light.kitchen": ("Kitchen lights", "Kitchen"),
    "light.study": ("Study lights", "Study"),
    "light.reading": ("Reading lamp", "Living room"),
    "light.bedside": ("Bedside lamp", "Bedroom"),
    "fan.study": ("Ceiling fan", "Study"),
    "cover.living_room": ("Living room blinds", "Living room"),
    "cover.garage": ("Garage door", None),
    "climate.study": ("Study heating", "Study"),
    "lock.front": ("Front door", "Hall"),
    "vacuum.robot": ("Robovac", None),
    "media_player.kitchen": ("Kitchen", "Kitchen"),
    "media_player.tv": ("TV", "Living room"),
    "scene.movie": ("Movie night", None),
    "weather.home": ("Forecast", None),
    "sensor.study_humidity": ("Study humidity", "Study"),
    "sensor.robot_battery": ("Robovac battery", None),
    "person.alex": ("Alex", None),
    "todo.jobs": ("Jobs", None),
    "todo.shop": ("Weekly shop", None),
}
#: What a voice pipeline adds, by the character's name.
VOICE = {"conversation.isabeau": "Isabeau", "stt.isabeau": "Isabeau", "tts.isabeau": "Isabeau"}
#: The room of the device that hears every request.
HERE = "Study"


class HousePlaces(NoPlaces):
    def areas(self) -> list[AreaRef]:
        return [AreaRef(id=name.casefold(), name=name) for name in ROOMS]

    def floors(self) -> list[FloorRef]:
        return [FloorRef(id="up", name="Upstairs", aliases=("first floor",))]


@cache
def _sentences() -> tuple[Intents, dict[str, SlotList]]:
    data = get_intents("en")
    assert data is not None
    names = [
        (name, name, {"domain": entity.split(".")[0]}) for entity, (name, _) in DEVICES.items()
    ]
    return Intents.from_dict(data), {
        "area": TextSlotList.from_strings(list(ROOMS), name="area"),
        "floor": TextSlotList.from_strings(["Upstairs", "first floor"], name="floor"),
        "name": TextSlotList.from_tuples(names, name="name"),
    }


def _unmatched(result: RecognizeResult) -> dict[str, str]:
    return {
        e.name: e.text
        for e in result.unmatched_entities_list
        if isinstance(e, UnmatchedTextEntity) and e.text != MISSING_ENTITY
    }


@cache
def recognised(text: str) -> dict[str, Any] | None:
    """What Home Assistant's own agent says of a sentence, without running it."""
    intents, lists = _sentences()
    how: dict[str, Any] = {"slot_lists": lists, "intent_context": {"area": HERE}}
    result = recognize_best(text, intents, best_slot_name="name", **how)
    if result is None:
        partly = [
            r
            for r in recognize_all(text, intents, allow_unmatched_entities=True, **how)
            if r.text_chunks_matched and r.unmatched_entities_list
        ]
        if not partly:
            return None
        result = max(
            partly,
            key=lambda r: (r.text_chunks_matched, -len(_unmatched(r)), "name" in _unmatched(r)),
        )
    slots = {name: slot.text or slot.value for name, slot in result.entities.items()}
    name = str(slots.get("name", "")).strip().casefold()
    return {
        "intent": {"name": result.intent.name},
        "slots": slots,
        "details": {k: {"value": s.value, "text": s.text} for k, s in result.entities.items()},
        "targets": {e: {"matched": True} for e, d in DEVICES.items() if d[0].casefold() == name},
        "match": not result.unmatched_entities,
        "source": "builtin",
        "unmatched_slots": _unmatched(result),
    }


def answered(kind: str = "action_done", speech: str = "Done", **data: object) -> dict[str, Any]:
    """Home Assistant's answer to a request that it was given."""
    response = {
        "response_type": kind,
        "speech": {"plain": {"speech": speech}},
        "data": data or {"success": [], "failed": []},
    }
    return {"response": response}


class HouseHa(FakeHa):
    """Home Assistant in that home."""

    def __init__(self) -> None:
        super().__init__()
        self.asked: list[str] = []
        #: Its answers to the requests, by what each begins with.
        self.answers: dict[str, dict[str, Any]] = {}
        #: Whether it says what it makes of a request.
        self.tells = True

    async def command(self, type_: str, **payload: object) -> object:
        self.sent.append((type_, payload))
        if type_ == "conversation/agent/homeassistant/debug":
            if not self.tells:
                raise HomeAssistantError("unknown_command", "Unknown command.")
            sentences = payload["sentences"]
            assert isinstance(sentences, list)
            return {"results": [recognised(str(s)) for s in sentences]}  # pyright: ignore
        if type_ == "get_states":
            names = {entity: name for entity, (name, _) in DEVICES.items()} | VOICE
            return [
                {"entity_id": entity, "state": "on", "attributes": {"friendly_name": name}}
                for entity, name in names.items()
            ]
        assert type_ == "conversation/process", type_
        text = str(payload["text"])
        self.asked.append(text)
        return next((a for start, a in self.answers.items() if text.startswith(start)), answered())


def house() -> tuple[FakeHost, HouseHa]:
    """The host of a module in that home."""
    host, ha = FakeHost(), HouseHa()
    host.ha, host.where = ha, HousePlaces()
    return host, ha
