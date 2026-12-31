"""The lights, heating, fans and players of the home as they are, and what changes each. Each
change is worked out from how the thing is now, so nothing here talks to Home Assistant."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Final, Literal, cast

Kind = Literal["light", "climate", "fan", "media_player"]
Row = Mapping[str, object]

#: The only kinds that this skill ever changes, whatever the administrator's list allows.
KINDS: Final[tuple[Kind, ...]] = ("light", "climate", "fan", "media_player")
#: How far a white moves at a time, in kelvin, and what warm and cool are for a light in a colour.
KELVIN_STEP: Final = 500
WARM, COOL = 2700, 5000
#: The least that heating is changed by, when it does not say.
DEGREES_STEP: Final = Decimal("0.5")
_NO_BRIGHTNESS: Final = {"onoff", "unknown"}
_COLOURED: Final = {"hs", "xy", "rgb", "rgbw", "rgbww"}
#: Bits of Home Assistant's `supported_features`.
_FAN_SPEED = 1
_PAUSE, _TURN_OFF = 1, 256


@dataclass(frozen=True)
class Call:
    """An action of Home Assistant's, for one entity or several."""

    domain: str
    service: str
    data: Mapping[str, object] = field(default_factory=dict[str, object])


@dataclass(frozen=True)
class Step:
    """What a change comes to: the action, and the value the thing has then. Without an action it
    is at its limit already."""

    value: int | Decimal | None = None
    call: Call | None = None


class CannotError(Exception):
    """A thing that cannot be changed so; `why` is the rest of the outcome's key."""

    def __init__(self, why: str = "") -> None:
        super().__init__(why)
        self.why = why


@dataclass(frozen=True)
class Thing:
    """A light, some heating, a fan or a player, as Home Assistant last said it is."""

    entity_id: str
    kind: Kind
    #: Its name, then its other ones.
    names: tuple[str, ...]
    area_id: str | None
    state: str
    attributes: Row = field(default_factory=dict[str, object])

    @property
    def name(self) -> str:
        return self.names[0]

    @property
    def here(self) -> bool:
        return self.state not in {"unavailable", "unknown"}

    @property
    def on(self) -> bool:
        if self.kind == "media_player":
            return self.state in {"playing", "buffering"}
        return self.here and self.state != "off"

    @property
    def members(self) -> frozenset[str]:
        """The entities that this one is a group of."""
        return frozenset(_texts(self.attributes.get("entity_id")))

    @property
    def is_hue_group(self) -> bool:
        return self.attributes.get("is_hue_group") is True

    def _number(self, name: str) -> Decimal | None:
        value = self.attributes.get(name)
        if isinstance(value, bool) or not isinstance(value, int | float):
            return None
        return Decimal(str(value))

    def _can(self, feature: int) -> bool:
        features = self.attributes.get("supported_features")
        return isinstance(features, int) and bool(features & feature)

    # Lights.

    @property
    def modes(self) -> frozenset[str]:
        return frozenset(_texts(self.attributes.get("supported_color_modes")))

    @property
    def dims(self) -> bool:
        return bool(self.modes - _NO_BRIGHTNESS)

    @property
    def percent(self) -> int:
        """How bright a light is, or how fast a fan, from 0 to 100."""
        if self.kind == "fan":
            return round(self._number("percentage") or 0)
        bright = self._number("brightness")
        if bright is None:
            return 100 if self.on else 0
        return max(1, round(bright * 100 / 255)) if bright else 0

    def brightened(self, points: int) -> Step:
        """A light that is on, brighter or dimmer by so many points. It is never quite off."""
        if not self.dims:
            raise CannotError
        new = min(100, max(1, self.percent + points))
        return Step(new) if new == self.percent else self.lit(new)

    def lit(self, percent: int) -> Step:
        """A light at a brightness; 0 is off."""
        if percent <= 0:
            return Step(0, Call("light", "turn_off"))
        if not self.dims:
            raise CannotError
        return Step(percent, Call("light", "turn_on", {"brightness_pct": percent}))

    def whitened(self, step: int) -> Step:
        """A light in a cooler white, by so many kelvin; or in a warmer one, for fewer."""
        if "color_temp" not in self.modes:
            raise CannotError
        least = self._number("min_color_temp_kelvin") or Decimal(2000)
        most = self._number("max_color_temp_kelvin") or Decimal(6500)
        now = self._number("color_temp_kelvin")
        wanted = (WARM if step < 0 else COOL) if now is None else round(now) + step
        new = round(min(most, max(least, Decimal(wanted))))
        if now is not None and new == round(now):
            return Step()
        return Step(None, Call("light", "turn_on", {"color_temp_kelvin": new}))

    def coloured(self, colour: str) -> Step:
        """A light in a colour by its CSS name, or in a white by its kelvin."""
        if colour.isdecimal():
            least = self._number("min_color_temp_kelvin") or Decimal(2000)
            most = self._number("max_color_temp_kelvin") or Decimal(6500)
            kelvin = round(min(most, max(least, Decimal(colour))))
            if "color_temp" in self.modes:
                return Step(None, Call("light", "turn_on", {"color_temp_kelvin": kelvin}))
            colour = "white"
        if self.modes.isdisjoint(_COLOURED):
            raise CannotError
        return Step(None, Call("light", "turn_on", {"color_name": colour}))

    # Heating.

    @property
    def degrees(self) -> Decimal:
        """The one temperature that heating is set to."""
        if self.state == "off":
            raise CannotError(".off")
        now = self._number("temperature")
        if now is None:
            ranged = self._number("target_temp_low") is not None
            raise CannotError(".range" if ranged else "")
        return now

    def warmed(self, by: Decimal) -> Step:
        """Heating set higher, or lower, by so many degrees, as far as it can be."""
        step = self._number("target_temp_step") or DEGREES_STEP
        steps = max(Decimal(1), (abs(by) / step).quantize(Decimal(1), ROUND_HALF_UP)) * step
        now = self.degrees
        return self.heated(now + (steps if by > 0 else -steps))

    def heated(self, degrees: Decimal) -> Step:
        """Heating set to a temperature, or as near as it can be."""
        now, least, most = self.degrees, self._number("min_temp"), self._number("max_temp")
        # Its limits count only between them: some heating has none that make sense.
        new = degrees if least is None else max(least, degrees)
        new = new if most is None else min(most, new)
        if new == now:
            return Step(now)
        return Step(new, Call("climate", "set_temperature", {"temperature": float(new)}))

    # Fans.

    def _fan_step(self) -> Decimal:
        step = self._number("percentage_step")
        return step if step and step > 0 else Decimal(10)

    def quickened(self, steps: int) -> Step:
        """A fan that is on, faster or slower by so many of its steps. It never quite stops."""
        if not self._can(_FAN_SPEED):
            raise CannotError
        step = self._fan_step()
        at = max(1, round(self.percent / step)) + steps
        return self.turned(min(100, round(step * max(1, at))))

    def turned(self, percent: int) -> Step:
        """A fan at a speed; 0 is off."""
        if percent <= 0:
            return Step(0, Call("fan", "turn_off"))
        if not self._can(_FAN_SPEED):
            raise CannotError
        if percent == self.percent and self.on:
            return Step(percent)
        return Step(percent, Call("fan", "set_percentage", {"percentage": percent}))

    # On, off, and back.

    def switched(self, power: str) -> Call:
        return Call(self.kind, f"turn_{power}")

    def quietened(self) -> Call | None:
        """What ends what a player plays; None when it cannot."""
        if self._can(_PAUSE):
            return Call(self.kind, "media_pause")
        return Call(self.kind, "turn_off") if self._can(_TURN_OFF) else None

    def restored(self) -> Call | None:
        """What makes it as it is here again. None for a player, which Home Assistant's own agent
        lets go on."""
        match self.kind:
            case "light":
                if not self.on:
                    return Call("light", "turn_off")
                return Call("light", "turn_on", self._light())
            case "climate":
                degrees = self._number("temperature")
                if degrees is None:
                    return None
                return Call("climate", "set_temperature", {"temperature": float(degrees)})
            case "fan":
                if not self.on:
                    return Call("fan", "turn_off")
                speed = self.percent if self._can(_FAN_SPEED) else 0
                return Call("fan", "turn_on", {"percentage": speed} if speed else {})
            case "media_player":
                return None

    def _light(self) -> dict[str, object]:
        data: dict[str, object] = {}
        if self.dims and (bright := self._number("brightness")) is not None:
            data["brightness"] = round(bright)
        mode = self.attributes.get("color_mode")
        if mode == "color_temp" and (kelvin := self._number("color_temp_kelvin")) is not None:
            data["color_temp_kelvin"] = round(kelvin)
        elif mode in _COLOURED:
            named = f"{mode}_color" if mode in {"rgbw", "rgbww"} else "hs_color"
            if (colour := self.attributes.get(named)) is not None:
                data[named] = colour
        return data


def _texts(value: object) -> list[str]:
    if not isinstance(value, list | tuple):
        return []
    return [one for one in cast("list[object]", value) if isinstance(one, str)]


__all__ = ["KELVIN_STEP", "KINDS", "Call", "CannotError", "Kind", "Row", "Step", "Thing"]
