"""`core.skill.calls`, stage 1: the household alert, and what is said instead of calling the
emergency services."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from seneschal.api import (
    DECLINED,
    Announced,
    HomeAssistantError,
    HomeAssistantUnavailable,
    ListFact,
    Outcome,
    RequestContext,
    RoomFact,
    TextFact,
)
from seneschal.modules.skill_calls import alert
from tests.fakes.house import CHAT, HALL, SAM, House, at, settle

PHONE = "notify.mobile_app_sams_phone"
THE_HALL = RoomFact(area_id="hall", name="Hall")


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(alert, "CANCEL_S", 0.05)
    monkeypatch.setattr(alert, "LONGEST_S", 0.2)


def told(house: House, key: str = "core.calls.help") -> dict[str, Outcome]:
    """What every satellite that was alerted said."""
    return {w: o for w, o, urgent in house.speaking.said if o.key == key and urgent}


def messages(house: House) -> list[Any]:
    return [p["service_data"] for type_, p in house.host.ha.sent if type_ == "call_service"]


async def test_the_alert_tells_every_satellite_and_device() -> None:
    house = House(notify=[PHONE, "notify.chat"])
    context = HALL.model_copy(update={"person": SAM})
    reply = await house.run("alert", context)
    assert (reply.key, reply.continue_conversation) == ("core.calls.alerting", True)
    await asyncio.sleep(0)
    assert house.speaking.said == []  # it can still be cancelled
    await asyncio.sleep(0.1)
    assert set(told(house)) == {"kitchen", "oven", "study"}
    assert told(house)["study"].facts == {"person": TextFact(value="Sam"), "room": THE_HALL}
    assert house.speaking.heard()[-1] == ("hall", "core.calls.alerted")
    phone, chat = [payload for type_, payload in house.host.ha.sent if type_ == "call_service"]
    assert (phone["domain"], phone["service"]) == ("notify", "mobile_app_sams_phone")
    data: Any = phone["service_data"]
    assert data["message"] == "Help is needed in the Hall. Someone asked Isabeau for help."
    assert data["data"]["push"]["sound"]["critical"] == 1
    assert (data["data"]["channel"], data["data"]["priority"]) == ("alarm_stream", "high")
    assert (chat["service"], chat["target"]) == ("send_message", {"entity_id": "notify.chat"})


async def test_it_says_who_needs_help_when_that_was_said() -> None:
    house = House()
    context = HALL.model_copy(update={"person": SAM})
    for who, person in (("Alex", TextFact(value="Alex")), ("my", None)):
        house.speaking.said.clear()
        await house.run("alert", context, who=who)
        await asyncio.sleep(0.1)
        assert told(house)["study"].facts.get("person") == person


async def test_it_says_where_help_is_needed_when_that_was_said() -> None:
    house = House()
    await house.run("alert", where="my office")
    await asyncio.sleep(0.1)
    study = RoomFact(area_id="study", name="Study")
    assert told(house)["study"].facts == {"room": study}
    house.speaking.said.clear()
    await house.run("alert", where="the shed and I can't get up")
    await asyncio.sleep(0.1)
    assert told(house)["study"].facts == {"room": RoomFact(area_id="", name="shed")}
    # Asked again from the same place, and now it is a fire.
    house.speaking.said.clear()
    await house.run("alert")
    await house.run("alert", fire="yes", room="kitchen")
    await asyncio.sleep(0.1)
    kitchen = RoomFact(area_id="kitchen", name="Kitchen")
    assert told(house, "core.calls.fire")["study"].facts == {"room": kitchen}


async def test_it_says_whom_it_could_not_reach() -> None:
    house = House(notify=[PHONE])
    house.speaking.results["study"] = Announced(result="failed")
    house.host.ha.error = HomeAssistantError("home_assistant_error", "no push")
    await house.run("alert")
    await asyncio.sleep(0.1)
    _, outcome, _ = house.speaking.said[-1]
    assert outcome.facts["failed"] == ListFact(items=("Study", PHONE))
    assert house.skill.health().state == "degraded"
    house.speaking.results |= {
        "kitchen": Announced(result="failed"),
        "oven": Announced(result="failed"),
    }
    await house.run("alert")
    await asyncio.sleep(0.1)
    assert house.speaking.heard()[-1] == ("hall", "core.calls.alert_failed")


async def test_nobody_to_tell_gets_the_advice_at_once() -> None:
    house = House()
    house.places.placed = [("hall", "hall")]
    assert (await house.run("alert")).key == "core.calls.alert_failed"
    assert (await house.run("alert", unsure="hurt")).key == "core.calls.alert_failed"
    # Without anyone to fetch, "help me" asks what it can do.
    assert (await house.run("alert", unsure="help")).key == DECLINED
    house = House()
    house.host.ha.connected = False
    assert (await house.run("alert")).key == "core.calls.alert_failed"
    assert house.skill.health().state == "down"


async def test_words_that_may_ask_for_something_else_are_asked_about_first() -> None:
    house = House()
    asked = await house.run("alert", unsure="help")
    assert asked.key == "core.calls.need"
    assert asked.ask is not None
    assert (asked.ask.argument, asked.ask.yes) == ("sure", "yes")
    assert asked.ask.choices["help me"] == "yes"
    await asyncio.sleep(0.1)
    assert house.speaking.said == []
    # "Yes" is meant: it does not wait.
    assert (await house.run("alert", unsure="help", sure="yes")).key == "core.calls.alerting"
    await asyncio.sleep(0.02)
    assert set(told(house)) == {"kitchen", "oven", "study"}


async def test_help_me_twice_means_it_but_can_be_cancelled() -> None:
    house = House()
    await house.run("alert", unsure="hurt")
    assert (await house.run("alert", at("study"), unsure="help")).key == "core.calls.need"
    assert (await house.run("alert", unsure="help")).key == "core.calls.alerting"
    await asyncio.sleep(0.02)
    assert house.speaking.said == []
    assert (await house.run("cancel_alert", short="yes")).key == "core.calls.alert_cancelled"


async def test_can_you_help_me_is_a_question_and_help_me_now_is_not() -> None:
    house = House()
    polite = HALL.model_copy(update={"text": "Can you help me?"})
    assert (await house.run("alert", polite, unsure="help")).key == DECLINED
    now = HALL.model_copy(update={"text": "help me now"})
    assert (await house.run("alert", now, unsure="help")).key == "core.calls.alerting"


async def test_a_fire_says_to_get_out() -> None:
    house = House(notify=[PHONE])
    context = HALL.model_copy(update={"person": SAM})
    reply = await house.run("alert", context, fire="yes", where="the kitchen")
    assert reply.key == "core.calls.alerting_fire"
    await asyncio.sleep(0.1)
    fire = told(house, "core.calls.fire")
    assert set(fire) == {"kitchen", "oven", "study"}
    assert fire["study"].facts == {"room": RoomFact(area_id="kitchen", name="Kitchen")}
    message = "There is a fire in the Kitchen. Someone told Isabeau."
    assert [m["message"] for m in messages(house)] == [message]
    for given, room in (
        ({"where": "upstairs"}, "Upstairs"),
        ({"where": "the shed"}, "shed"),
        ({}, None),
    ):
        house.speaking.said.clear()
        await house.run("alert", CHAT, fire="yes", **given)
        await asyncio.sleep(0.1)
        facts = told(house, "core.calls.fire")["study"].facts
        assert facts == ({"room": RoomFact(area_id="", name=room)} if room else {})
    assert messages(house)[-1]["message"] == "There is a fire at home. Someone told Seneschal."


async def test_cancel_in_time_tells_nobody() -> None:
    house = House(notify=[PHONE])
    await house.run("alert")
    # "Stop" in another room is about something else; "false alarm" is not.
    assert (await house.run("cancel_alert", at("study"), short="yes")).key == DECLINED
    assert (await house.run("cancel_alert", short="yes")).key == "core.calls.alert_cancelled"
    await asyncio.sleep(0.1)
    assert (house.speaking.said, house.host.ha.sent) == ([], [])
    assert (await house.run("cancel_alert", short="yes")).key == DECLINED


async def test_a_false_alarm_tells_everyone_who_was_alerted() -> None:
    house = House(notify=[PHONE])
    await house.run("alert")
    await asyncio.sleep(0.1)
    house.speaking.said.clear()
    house.host.ha.sent.clear()
    assert (await house.run("cancel_alert")).key == "core.calls.stood_down"
    await settle()
    assert set(house.speaking.heard()) == {
        (w, "core.calls.false_alarm") for w in ("kitchen", "oven", "study")
    }
    (data,) = messages(house)
    assert "false alarm" in data["message"]
    assert "data" not in data


async def test_yes_sends_what_waits_at_once_and_is_nothing_by_itself(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(alert, "CANCEL_S", 30.0)
    monkeypatch.setattr(alert, "LONGEST_S", 40.0)
    for again in ("yes", None):
        house = House()
        assert (await house.run("alert", go="yes")).key == DECLINED
        await house.run("alert")
        await settle()
        assert house.speaking.said == []
        assert (await house.run("alert", at("study"), go="yes")).key == DECLINED
        assert (await house.run("alert", go=again)).key == "core.calls.alerting"
        await asyncio.sleep(0.02)
        assert [k for _, k in house.speaking.heard()].count("core.calls.help") == 3
        await house.skill.stop()


async def test_whether_there_is_an_alert_for_it_is_told_before_it_is_run() -> None:
    """ "Hurry up", "ok" and "no" are said of other things as well."""
    house = House()

    def fits(tool: str, where: RequestContext = HALL, **arguments: str) -> bool:
        return house.skill.not_for(f"core.calls.{tool}", arguments, where) is None

    def hurry_no_false_alarm(where: RequestContext = HALL) -> tuple[bool, bool, bool]:
        no = fits("cancel_alert", where, short="yes")
        return fits("alert", where, go="yes"), no, fits("cancel_alert", where)

    assert fits("alert", unsure="help")
    assert hurry_no_false_alarm() == (False, False, False)
    await house.run("alert")
    assert hurry_no_false_alarm() == (True, True, True)
    # Only what says that it is about an alarm is so in another room.
    assert hurry_no_false_alarm(at("study")) == (False, False, True)
    await house.run("cancel_alert", short="yes")
    assert not fits("alert", go="yes")
    # Whom a call is for tells whether it is for the emergency services.
    assert fits("emergency", number="nine nine nine")
    assert fits("emergency")
    assert not fits("emergency", number="Sam")


async def test_the_time_to_cancel_starts_when_the_character_has_spoken(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(alert, "LONGEST_S", 5.0)
    house = House()
    own = "assist_satellite.hall"
    house.places.states[own] = "processing"
    await house.run("alert")
    await settle()
    house.places.become(own, "responding")
    await asyncio.sleep(0.1)
    assert house.speaking.said == []
    house.places.become(own, "listening")
    await asyncio.sleep(0.1)
    assert ("study", "core.calls.help") in house.speaking.heard()
    assert house.places.followers == []


async def test_an_alert_from_a_chat() -> None:
    house = House()
    assert (await house.run("alert", CHAT)).key == "core.calls.alerting"
    await asyncio.sleep(0.1)
    assert {w for w, _ in house.speaking.heard()} == {"hall", "kitchen", "oven", "study"}
    _, outcome, _ = house.speaking.said[0]
    assert outcome.facts == {}


async def test_the_emergency_services_are_never_called() -> None:
    house = House()
    for number in (None, "nine nine nine", "112"):
        assert (await house.run("emergency", number=number)).key == "core.calls.emergency_number"
    assert (await house.run("emergency", number="Sam")).key == DECLINED
    assert (house.host.ha.sent, house.speaking.said) == ([], [])


# Devices.


async def test_phones_are_listed_and_a_test_is_sent() -> None:
    house = House()
    house.host.ha.result = {
        "notify": {"send_message": {}, "mobile_app_sams_phone": {}, "mobile_app_alex": {}}
    }
    found = await house.skill.alert_devices()
    assert [(d.id, d.name) for d in found] == [
        ("notify.mobile_app_alex", "Alex"),
        (PHONE, "Sams phone"),
    ]
    await house.skill.test_alert(PHONE)
    data = messages(house)[-1]
    assert "test" in data["message"]
    assert data["data"]["push"]["sound"]["critical"] == 1
    house.host.ha.result = None
    assert await house.skill.alert_devices() == []


async def test_a_chosen_phone_that_is_gone_shows_on_health(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(alert, "CHECK_AGAIN_S", 0.01)
    house = House(notify=[PHONE])
    house.host.ha.error = HomeAssistantUnavailable("away")
    await house.skill.start()
    await settle()
    assert house.skill.health().state == "ok"
    house.host.ha.error = None
    house.host.ha.result = {"notify": {}}
    await asyncio.sleep(0.05)
    assert PHONE in str(house.skill.health().reason)
    await house.skill.stop()
