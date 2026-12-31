"""The household alert (ADR-029): every satellite, and the devices the administrator chose, are told
that someone needs help, or that there is a fire.

It waits ten seconds after the character has said it is coming, so that it can be cancelled. Nothing
here calls the emergency services, or says that it has.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass, field
from typing import cast

from seneschal.api import (
    DECLINED,
    AlertDevice,
    Ask,
    Fact,
    HomeAssistantError,
    HomeAssistantUnavailable,
    ModuleHost,
    Outcome,
    RequestContext,
    RoomFact,
    SatellitePlace,
    SatelliteState,
    TextFact,
    formatting,
)
from seneschal.modules.skill_calls.where import (
    called,
    names,
    own_satellite,
    place,
    place_named,
    room_fact,
)
from seneschal.modules.skill_calls.wording import MINE

#: How long after the character has said that the alert is coming it can still be cancelled
#: before anyone hears it; and the longest wait in all, should the satellite never say it is done.
CANCEL_S = 10.0
LONGEST_S = 20.0
#: How long "cancel" alone, where help was asked for, calls off an alert already sent.
SHORT_CANCEL_S = 60.0
#: How long "false alarm" is understood after an alert.
FALSE_ALARM_S = 3600.0
#: How soon after "shall I tell everyone?" asking for help again means yes.
ASKED_S = 60.0
#: "Can you help me?" asks what it can do, where "help me" and "please help me" may not.
_CAN_YOU = re.compile(r"\W*(?:can|could|will|would) you\b", re.IGNORECASE)
#: Nobody says this of what can wait.
_NOW = re.compile(r"\bnow\b", re.IGNORECASE)
#: What means yes there, beside "yes".
_YES = ("help", "help me", "i need help", "everyone", "everybody", "somebody", "someone", "anyone")
#: How often the chosen devices are looked for, and how soon again while there is no connection.
CHECK_S = 900.0
CHECK_AGAIN_S = 10.0
#: The old notification action of a phone with Home Assistant's app. `notify.send_message` cannot
#: carry what makes a notification critical, so phones are told through this.
PHONE = "notify.mobile_app_"

# What the notifications say. Not in a character's words: they are read on a phone, away from any
# character, and pass through its maker's servers, so they hold no more than is needed.
HELP = "Help is needed in the {room}. Someone asked {character} for help."
HELP_ANYWHERE = "Help is needed at home. Someone asked {character} for help."
FIRE = "There is a fire in the {room}. Someone told {character}."
FIRE_ANYWHERE = "There is a fire at home. Someone told {character}."
FALSE_ALARM = "It was a false alarm. Nobody needs help."
TEST = "This is a test of the household alert. Nobody needs help."


@dataclass
class _Alert:
    """One request for help, from the moment it is made until "false alarm" makes no sense."""

    place: str | None
    at: float
    #: Where it is needed: where it was asked for, unless another place was named.
    room: RoomFact | None
    #: Who needs it: whoever asked, unless they named somebody.
    person: str | None
    #: Whether it is for a fire. Then `room` is only a place that was named: who sees a fire may be
    #: in another room.
    fire: bool = False
    #: Set to send it without waiting any longer.
    now: asyncio.Event = field(default_factory=asyncio.Event)
    sent: bool = False
    task: asyncio.Task[None] | None = None


class HouseholdAlert:
    def __init__(
        self,
        host: ModuleHost,
        devices: Sequence[str],
        spawn: Callable[[Coroutine[object, object, None]], asyncio.Task[None]],
    ) -> None:
        self._host = host
        self._devices = devices
        self._spawn = spawn
        self._alerts: list[_Alert] = []
        #: When someone was asked whether they need help, by place.
        self._asked: dict[str | None, float] = {}
        self._names: dict[str, str] = {}
        #: What is wrong with a chosen device, for the Overview page.
        self.problem = ""

    # Asking for help.

    def ask(self, arguments: Mapping[str, object], context: RequestContext) -> Outcome:
        """Alert the household; or, for words that may ask for something else ("help me"), ask
        whether to first. Saying them again means yes, but may also be about something else: there
        is still time to cancel."""
        own = own_satellite(self._host.places, context)
        others = [s for s in self._host.places.satellites() if s != own]
        nobody = not self._host.home_assistant.connected or not (others or self._devices)
        here, now = place(context), time.monotonic()
        self._alerts = [a for a in self._alerts if now - a.at < FALSE_ALARM_S]
        self._asked = {p: at for p, at in self._asked.items() if now - at < ASKED_S}
        waiting = self._waiting(context)
        if arguments.get("go") and waiting is None:  # "yes" is about something else
            return Outcome(key=DECLINED)
        sure = bool(arguments.get("sure"))
        asked = sure or here in self._asked
        unsure = arguments.get("unsure")
        if unsure and not asked and waiting is None and not _NOW.search(context.text):
            if unsure == "help" and (nobody or _CAN_YOU.match(context.text)):
                return Outcome(key=DECLINED)
            if nobody:
                return Outcome(key="core.calls.alert_failed", severity="error")
            self._asked[here] = now
            question = Ask(argument="sure", yes="yes", choices=dict.fromkeys(_YES, "yes"))
            return Outcome(key="core.calls.need", severity="warning", ask=question)
        if nobody:
            return Outcome(key="core.calls.alert_failed", severity="error")
        self._asked.pop(here, None)
        places, who = self._host.places, _given(arguments, "who")
        alert = waiting or _Alert(
            place=here,
            at=now,
            room=room_fact(places, context.area_id),
            person=context.person.name if context.person is not None else None,
        )
        where = _given(arguments, "where")
        named = (
            place_named(places, where) if where else room_fact(places, _given(arguments, "room"))
        )
        if arguments.get("fire") and not alert.fire:
            alert.fire, alert.room = True, None
        alert.room = named or alert.room
        if who is not None:  # "my wife" is not said to others, who may not know whose
            alert.person = None if who == MINE else who
        if waiting is not None or sure:  # asked again: it is meant
            alert.now.set()
        if waiting is None:
            self._alerts.append(alert)
            alert.task = self._spawn(self._send(alert, context, own))
        return Outcome(
            key="core.calls.alerting_fire" if alert.fire else "core.calls.alerting",
            severity="warning",
            # "Cancel" then needs no wake word.
            continue_conversation=here is not None,
        )

    def is_waiting(self, context: RequestContext) -> bool:
        """Whether an alert was asked for here that "hurry up" is for."""
        return self._waiting(context) is not None

    def _waiting(self, context: RequestContext) -> _Alert | None:
        now, here = time.monotonic(), place(context)
        mine = (a for a in self._alerts if now - a.at < FALSE_ALARM_S and a.place == here)
        return next((a for a in mine if not a.sent), None)

    async def _send(
        self, alert: _Alert, context: RequestContext, own: SatellitePlace | None
    ) -> None:
        await self._wait(alert, own)
        alert.sent = True
        outcome, text = self._news(alert, context)
        others = [s for s in self._host.places.satellites() if s != own]
        said, told = await asyncio.gather(
            asyncio.gather(*(self._say(s, outcome) for s in others)),
            asyncio.gather(*(self._notify(d, text, critical=True) for d in self._devices)),
        )
        failed = [
            called(self._host.places, s) for s, ok in zip(others, said, strict=True) if not ok
        ]
        failed += [
            self._names.get(d, d) for d, ok in zip(self._devices, told, strict=True) if not ok
        ]
        self._host.logger.info(
            "an alert was sent: %d told, %d not", len(others) + len(told) - len(failed), len(failed)
        )
        if own is None:
            return
        if len(failed) == len(others) + len(told):
            await self._say(own, Outcome(key="core.calls.alert_failed", severity="error"))
            return
        facts: dict[str, Fact] = {"failed": names(failed)} if failed else {}
        await self._say(own, Outcome(key="core.calls.alerted", facts=facts))

    def _news(self, alert: _Alert, context: RequestContext) -> tuple[Outcome, str]:
        """What the other satellites say, and what is sent to the devices."""
        facts: dict[str, Fact] = {}
        room = alert.room
        if room is not None:
            facts["room"] = room
        if alert.person is not None and not alert.fire:
            facts["person"] = TextFact(value=alert.person)
        if alert.fire:
            key, text = "core.calls.fire", FIRE if room else FIRE_ANYWHERE
        else:
            key, text = "core.calls.help", HELP if room else HELP_ANYWHERE
        character = TextFact(value=context.character_name or "Seneschal")
        words = formatting.render(text, {**facts, "character": character}, context.timezone)
        return Outcome(key=key, severity="warning", facts=facts), words

    async def _wait(self, alert: _Alert, own: SatellitePlace | None) -> None:
        """Leave the time to cancel, which starts when the character has said that the alert is
        coming, or at once where that cannot be known."""
        until = time.monotonic() + LONGEST_S
        if own is not None and not alert.now.is_set():
            spoken = asyncio.Event()

            def changed(now: SatelliteState) -> None:
                if now.entity_id == own.entity_id and now.state not in {"processing", "responding"}:
                    spoken.set()

            stop = self._host.places.follow_satellites(changed)
            try:
                state = self._host.places.satellite_state(own.entity_id)
                if state in {"processing", "responding"}:
                    await _either(spoken, alert.now, LONGEST_S - CANCEL_S)
            finally:
                stop()
        await _either(alert.now, alert.now, min(CANCEL_S, until - time.monotonic()))

    # Calling it off.

    def can_cancel(self, context: RequestContext, *, short: bool) -> bool:
        """Whether there is an alert that these words may be for, as `cancel` takes them."""
        return self._last(context, short=short) is not None

    def _last(self, context: RequestContext, *, short: bool) -> _Alert | None:
        now, here = time.monotonic(), place(context)
        return next(
            (
                a
                for a in reversed(self._alerts)
                if now - a.at < FALSE_ALARM_S
                and (not short or (a.place == here and (not a.sent or now - a.at < SHORT_CANCEL_S)))
            ),
            None,
        )

    def cancel(self, context: RequestContext, *, short: bool) -> Outcome:
        """Call off the last alert. What is `short`, such as "no", is only for one asked for here,
        and soon; anything else may be meant by it later."""
        if (alert := self._last(context, short=short)) is None:
            return Outcome(key=DECLINED)
        self._alerts.remove(alert)
        if alert.task is not None:
            alert.task.cancel()
        if not alert.sent:
            return Outcome(key="core.calls.alert_cancelled", ends=True)
        own = own_satellite(self._host.places, context)
        facts: dict[str, Fact] = {"room": alert.room} if alert.room else {}
        outcome = Outcome(key="core.calls.false_alarm", facts=facts)
        for satellite in self._host.places.satellites():
            if satellite != own:
                self._spawn(self._stand_down(satellite, outcome))
        for device in self._devices:
            self._spawn(self._tell_device(device))
        return Outcome(key="core.calls.stood_down", ends=True)

    async def _stand_down(self, satellite: SatellitePlace, outcome: Outcome) -> None:
        await self._say(satellite, outcome)

    async def _tell_device(self, device: str) -> None:
        await self._notify(device, FALSE_ALARM, critical=False)

    async def _say(self, satellite: SatellitePlace, outcome: Outcome) -> bool:
        said = await self._host.announcements.say(satellite.entity_id, outcome, urgent=True)
        return said.result == "said"

    # Devices.

    async def _notify(self, device: str, message: str, *, critical: bool) -> bool:
        try:
            await self._send_notification(device, message, critical=critical)
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            self.problem = f"{self._names.get(device, device)} could not be told of an alert"
            self._host.logger.warning("%s could not be told of an alert: %s", device, err)
            return False
        return True

    async def _send_notification(self, device: str, message: str, *, critical: bool) -> None:
        if not device.startswith(PHONE):
            await self._host.home_assistant.command(
                "call_service",
                domain="notify",
                service="send_message",
                target={"entity_id": device},
                service_data={"message": message, "title": "Seneschal"},
            )
            return
        data: dict[str, object] = {"message": message, "title": "Seneschal"}
        if critical:
            # Each phone ignores the other's: Android's first, then the iPhone's.
            data["data"] = {
                "ttl": 0,
                "priority": "high",
                "channel": "alarm_stream",
                "push": {
                    "interruption-level": "critical",
                    "sound": {"name": "default", "critical": 1, "volume": 1.0},
                },
            }
        await self._host.home_assistant.command(
            "call_service",
            domain="notify",
            service=device.removeprefix("notify."),
            service_data=data,
        )

    async def devices(self) -> list[AlertDevice]:
        """The phones with Home Assistant's app."""
        services = await self._host.home_assistant.command("get_services")
        notify = _dict(_dict(services).get("notify"))
        found = [
            AlertDevice(
                id=f"notify.{name}",
                name=f"notify.{name}".removeprefix(PHONE).replace("_", " ").capitalize(),
                critical=True,
            )
            for name in notify
            if f"notify.{name}".startswith(PHONE)
        ]
        self._names.update({d.id: d.name for d in found})
        return sorted(found, key=lambda d: d.name)

    async def test(self, device: str) -> None:
        await self._send_notification(device, TEST, critical=True)
        self.problem = ""

    async def watch(self) -> None:
        """Notice a chosen phone that Home Assistant no longer has, before it is needed."""
        while True:
            try:
                known = {d.id for d in await self.devices()}
            except (HomeAssistantError, HomeAssistantUnavailable):
                await asyncio.sleep(CHECK_AGAIN_S)
                continue
            gone = [d for d in self._devices if d.startswith(PHONE) and d not in known]
            self.problem = (
                f"Home Assistant no longer has {', '.join(gone)}, chosen for alerts" if gone else ""
            )
            await asyncio.sleep(CHECK_S)


def _given(arguments: Mapping[str, object], name: str) -> str | None:
    value = arguments.get(name)
    return None if value is None else str(value)


def _dict(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


async def _either(first: asyncio.Event, second: asyncio.Event, within_s: float) -> None:
    """Wait for one of two events, for so long at most."""
    waits = [asyncio.create_task(e.wait()) for e in dict.fromkeys((first, second))]
    try:
        await asyncio.wait(waits, timeout=max(0.0, within_s), return_when=asyncio.FIRST_COMPLETED)
    finally:
        for wait in waits:
            wait.cancel()
