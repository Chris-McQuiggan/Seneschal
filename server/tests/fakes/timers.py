"""Home Assistant's timers: satellites with a timer list each, and its voice intents for them, with
its real English sentences and its own ways to find the timer that is meant.

Time stands still for the timers that run: each has what is left when a test starts it."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from itertools import count
from typing import Any

from whenever import Instant

from seneschal.api import HomeAssistantError, without_politeness
from tests.fakes.assist import answered, recognised

#: The room and the floor that Home Assistant has each satellite in. The office has a second one.
PLACES = {
    "study": ("study", "ground"),
    "desk": ("study", "ground"),
    "kitchen": ("kitchen", "ground"),
    "bedroom": ("bedroom", "up"),
    "hall": ("hall", None),
}
_UNITS = {"hours": 3600, "minutes": 60, "seconds": 1}


@dataclass
class HaTimer:
    timer_id: str
    place: str
    length: int
    name: str | None = None
    left: float = 0.0
    status: str = "active"
    ended: Instant | None = None
    created: Instant = field(default_factory=Instant.now)

    @property
    def running(self) -> bool:
        return self.status in {"active", "paused"}

    def __str__(self) -> str:
        """Such as `pasta 10:00 at study`, with what is left when that is less."""
        hours, rest = divmod(round(self.left), 3600)
        left = (
            f"{hours}:{rest // 60:02}:{rest % 60:02}" if hours else f"{rest // 60}:{rest % 60:02}"
        )
        paused = " paused" if self.status == "paused" else ""
        return f"{self.name or 'timer'} {left}{paused} at {self.place}"


class Unclear(Exception):
    """No timer fits what was said, or several do."""


class TimersHa:
    """Home Assistant with timers. `handlers` answer for it."""

    def __init__(self) -> None:
        self.timers: list[HaTimer] = []
        self._ids = count(1)
        #: What its own agent was asked to do.
        self.asked: list[str] = []
        #: Satellites that keep their timers themselves, on no list.
        self.unlisted: set[str] = set()
        #: What was done to timers by their ID, and the lists that cannot do that.
        self.by_id: list[tuple[str, str]] = []
        self.fixed: set[str] = set()
        #: What it says of a sentence instead of what its own sentences do, such as one that an
        #: administrator wrote.
        self.theirs: dict[str, dict[str, Any]] = {}

    def start(
        self, place: str, length: int, name: str | None = None, *, left: float | None = None
    ) -> HaTimer:
        timer_id = f"t{next(self._ids)}"
        timer = HaTimer(timer_id, place, length, name, length if left is None else left)
        self.timers.append(timer)
        return timer

    def rang(self, timer: HaTimer, ago: float = 0) -> None:
        timer.status, timer.left = "finished", 0.0
        timer.ended = Instant.now().subtract(seconds=ago)

    @property
    def running(self) -> list[str]:
        return sorted(str(t) for t in self.timers if t.running)

    # What it is asked.

    @property
    def handlers(self) -> dict[str, Callable[[dict[str, Any]], object]]:
        return {
            "assist_satellite/get_configuration": self._configuration,
            "timer_list/item/list": self._list,
            "timer_list/item/subscribe": lambda _msg: None,
            "call_service": self._service,
            "conversation/agent/homeassistant/debug": lambda msg: {
                "results": [self._theirs(s) or recognised(s) for s in msg["sentences"]]
            },
            "conversation/process": lambda msg: self.process(msg["text"], msg.get("device_id")),
        }

    def _configuration(self, msg: dict[str, Any]) -> object:
        place = msg["entity_id"].removeprefix("assist_satellite.")
        listed = place in PLACES and place not in self.unlisted
        return {"timer_list_entity_id": f"timer_list.{place}" if listed else None}

    def _list(self, msg: dict[str, Any]) -> object:
        place = msg["entity_id"].removeprefix("timer_list.")
        return {"timers": [self._row(t) for t in self.timers if t.place == place]}

    def _row(self, timer: HaTimer) -> dict[str, Any]:
        ends = Instant.now().add(seconds=timer.left) if timer.status == "active" else None
        return {
            "timer_id": timer.timer_id,
            "name": timer.name,
            "status": timer.status,
            "created_duration": timer.length,
            "created_at": timer.created.format_iso(),
            "remaining": timer.left,
            "finishes_at": ends and ends.format_iso(),
            "ended_at": timer.ended and timer.ended.format_iso(),
        }

    def _service(self, msg: dict[str, Any]) -> object:
        if msg["domain"] != "timer_list":
            return None
        entity, data = msg["target"]["entity_id"], msg["service_data"]
        hours, minutes, seconds = (int(part) for part in data.get("duration", "0:0:0").split(":"))
        length = hours * 3600 + minutes * 60 + seconds
        if msg["service"] != "create_timer":
            return self._by_id(msg["service"], entity, data["timer_id"], length)
        timer = self.start(entity.removeprefix("timer_list."), length, data.get("name"))
        return {"response": {entity: {"timer_id": timer.timer_id}}}

    def _by_id(self, action: str, entity: str, timer_id: str, length: int) -> None:
        if entity in self.fixed:
            raise HomeAssistantError("not_supported", "Not supported.")
        [timer] = [t for t in self.timers if t.timer_id == timer_id]
        assert timer.place == entity.removeprefix("timer_list.")
        self.by_id.append((action, timer_id))
        match action:
            case "cancel_timer":
                timer.status = "cancelled"
            case "pause_timer":
                timer.status = "paused"
            case "unpause_timer":
                timer.status = "active"
            case _:
                assert length
                timer.left += length if action == "add_time" else -length

    # Its own agent.

    def _theirs(self, text: str) -> dict[str, Any] | None:
        return self.theirs.get(without_politeness(text, "en"))

    def process(self, text: str, device: str | None) -> dict[str, Any]:
        """Do what a sentence says, on behalf of a satellite."""
        self.asked.append(text)
        if self._theirs(text):
            return answered(speech="As you wished.")
        found = recognised(text)
        if found is None or not found["match"]:
            return answered("error", "Sorry, I couldn't understand that", code="no_intent_match")
        slots = {name: said["value"] for name, said in found["details"].items()}
        try:
            return self._do(found["intent"]["name"], slots, (device or "").removeprefix("dev-"))
        except Unclear as err:
            return answered("error", str(err), code="failed_to_handle")

    def _do(self, intent: str, slots: dict[str, Any], place: str) -> dict[str, Any]:
        match intent:
            case "HassStartTimer":
                self.start(place, _seconds(slots), slots.get("name"))
                return answered(speech="Timer set")
            case "HassCancelTimer":
                self.find(slots, place).status = "cancelled"
                return answered(speech="Timer cancelled")
            case "HassCancelAllTimers":
                some = self._fitting(slots)
                for timer in some:
                    timer.status = "cancelled"
                n = len(some)
                return answered(speech=f"Canceled {n} timers." if n else "No timers were canceled.")
            case "HassPauseTimer":
                self.find(slots, place, "active").status = "paused"
                return answered(speech="Timer paused")
            case "HassUnpauseTimer":
                self.find(slots, place, "paused").status = "active"
                return answered(speech="Timer resumed")
            case "HassIncreaseTimer":
                self.find(slots, place).left += _seconds(slots)
                return answered(speech="Timer updated")
            case "HassDecreaseTimer":
                timer = self.find(slots, place)
                timer.left -= _seconds(slots)
                if timer.left <= 0:  # taking off more than is left rings it
                    self.rang(timer)
                return answered(speech="Timer updated")
            case "HassTimerStatus":
                some = self._fitting(slots)
                left = " ".join(f"{t.left / 60:.0f} minutes left." for t in some[:1])
                several = f"{len(some)} running timers. " if len(some) > 1 else ""
                return answered(speech=f"{several}{left}" if some else "No timers.")
            case _:
                return answered()

    def _fitting(self, slots: dict[str, Any]) -> list[HaTimer]:
        some: Iterable[HaTimer] = (t for t in self.timers if t.running)
        if "name" in slots:
            name = slots["name"].strip().casefold()
            some = [t for t in some if (t.name or "").strip().casefold() == name]
        if "area" in slots:
            area = slots["area"].strip().casefold()
            some = [t for t in some if PLACES[t.place][0] == area]
        if any(slot.startswith("start_") for slot in slots):
            some = [t for t in some if t.length == _seconds(slots, "start_")]
        return list(some)

    def find(self, slots: dict[str, Any], place: str, status: str | None = None) -> HaTimer:
        """The timer that is meant, as `_async_find_timer` of Home Assistant's `intent`
        integration finds it."""
        fitting = self._fitting(slots)
        tells = any(name in {"name", "area"} or name.startswith("start_") for name in slots)
        if status is not None:
            so = [t for t in fitting if t.status == status]
            if so or not tells:
                fitting = so
        if len(fitting) == 1:
            return fitting[0]
        if fitting and place in PLACES:
            area, floor = PLACES[place]
            for near in (
                [t for t in fitting if t.place == place],
                [t for t in fitting if PLACES[t.place][0] == area],
                [t for t in fitting if PLACES[t.place][1] == floor],
            ):
                if len(near) == 1:
                    return near[0]
        if fitting:
            raise Unclear("Sorry, I am unable to target multiple timers")
        raise Unclear("Sorry, I couldn't find that timer")


def _seconds(slots: dict[str, Any], prefix: str = "") -> int:
    return sum(int(slots[prefix + u]) * s for u, s in _UNITS.items() if prefix + u in slots)


def registries() -> dict[str, Callable[[dict[str, Any]], object]]:
    """The home of `PLACES` in Home Assistant's registries."""
    rooms = {room: floor for room, floor in PLACES.values()}
    return {
        "config/area_registry/list": lambda _msg: [
            {"area_id": r, "name": r.capitalize(), "floor_id": f} for r, f in rooms.items()
        ],
        "config/floor_registry/list": lambda _msg: [
            {"floor_id": "ground", "name": "Downstairs"},
            {"floor_id": "up", "name": "Upstairs"},
        ],
        "config/device_registry/list": lambda _msg: [
            {"id": f"dev-{place}", "name": place.capitalize(), "area_id": room}
            for place, (room, _) in PLACES.items()
        ],
        "config/entity_registry/list_for_display": lambda _msg: {
            "entities": [
                {"ei": f"{domain}.{place}", "di": f"dev-{place}"}
                for place in PLACES
                for domain in ("assist_satellite", "timer_list")
            ]
        },
        "get_states": lambda _msg: [
            {
                "entity_id": f"assist_satellite.{place}",
                "state": "idle",
                "attributes": {"supported_features": 1},
            }
            for place in PLACES
        ],
    }


__all__ = ["PLACES", "HaTimer", "TimersHa", "Unclear", "registries"]
