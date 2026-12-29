"""`core.skill.calls`, stage 1: messages and questions between rooms."""

from __future__ import annotations

import asyncio

import pytest
from pydantic import ValidationError
from whenever import Instant

from seneschal.api import (
    DECLINED,
    Announced,
    Fact,
    InstantFact,
    ListFact,
    RoomFact,
    TextFact,
)
from seneschal.modules import skill_calls
from seneschal.modules.skill_calls import EVERYWHERE, CallsSettings
from tests.fakes.house import CHAT, HALL, SAM, House, at, settle

THE_HALL = RoomFact(area_id="hall", name="Hall")


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(skill_calls, "GRACE_S", 0.05)


# Messages.


async def test_a_message_reaches_one_room() -> None:
    house = House()
    context = HALL.model_copy(update={"person": SAM})
    reply = await house.run("tell", context, room="kitchen", message="dinner's ready")
    assert (reply.key, reply.facts) == (
        "core.calls.told",
        {"room": RoomFact(area_id="kitchen", name="Kitchen")},
    )
    ((where, said, urgent),) = house.speaking.said
    assert (where, said.key, urgent) == ("kitchen", "core.calls.message", False)
    assert said.facts == {
        "message": TextFact(value="dinner's ready"),
        "person": TextFact(value="Sam"),
        "room": THE_HALL,
    }


async def test_a_rooms_second_satellite_speaks_when_the_first_cannot() -> None:
    house = House()
    house.speaking.results["kitchen"] = Announced(result="failed")
    assert (await house.run("tell", room="kitchen", message="x")).key == "core.calls.told"
    assert [w for w, _ in house.speaking.heard()] == ["kitchen", "oven"]
    house.speaking.results["oven"] = Announced(result="busy")
    assert (await house.run("tell", room="kitchen", message="x")).key == "core.calls.error.busy"


@pytest.mark.parametrize(
    ("room", "key"),
    [
        ("attic", "core.calls.error.unavailable"),
        ("hall", "core.calls.error.here"),
        ("moat", "core.room.unknown"),
    ],
)
async def test_rooms_that_cannot_be_told(room: str, key: str) -> None:
    house = House()
    assert (await house.run("tell", room=room, message="x")).key == key
    assert (await house.run("ask", room=room, question="x")).key == key
    assert (await house.run("tell", room="study", also=room, message="x")).key == key
    assert house.speaking.said == []


async def test_a_message_reaches_every_other_room_once() -> None:
    house = House()
    reply = await house.run("tell", everyone="yes", message="we're leaving")
    assert (reply.key, reply.facts) == ("core.calls.told", {})
    assert house.speaking.where() == ["kitchen", "study"]
    house.speaking.results["study"] = Announced(result="failed")
    missed = await house.run("tell", everyone="yes", message="x")
    assert (missed.key, missed.facts) == (
        "core.calls.missed",
        {"rooms": ListFact(items=("Study",))},
    )
    house.speaking.results |= {
        "kitchen": Announced(result="busy"),
        "oven": Announced(result="busy"),
    }
    failed = await house.run("tell", everyone="yes", message="x")
    assert failed.key == "core.calls.error.unavailable"
    house.places.placed = [("hall", "hall")]
    alone = await house.run("tell", everyone="yes", message="x")
    assert alone.key == "core.calls.error.unavailable"


async def test_two_rooms_that_are_named() -> None:
    house = House()
    reply = await house.run("tell", room="kitchen", also="study", message="x")
    assert reply.facts == {"rooms": ListFact(items=("Kitchen", "Study"))}
    assert house.speaking.where() == ["kitchen", "study"]


async def test_a_floor() -> None:
    house = House()
    reply = await house.run("tell", floor="first", message="x")
    # A floor is no room: a line for a certain room is not said of it.
    assert (reply.key, reply.facts) == (
        "core.calls.told",
        {"room": RoomFact(area_id="", name="Upstairs")},
    )
    assert house.speaking.where() == ["study"]
    for floor, context, key in (
        ("loft", HALL, "core.calls.error.unavailable"),
        ("first", at("study"), "core.calls.error.here"),
        ("cellar", HALL, "core.room.unknown"),
    ):
        assert (await house.run("tell", context, floor=floor, message="x")).key == key


async def test_a_message_for_somebody_asks_which_room_they_are_in() -> None:
    house = House()
    asked = await house.run("tell", person="Sam", message="dinner's ready")
    assert (asked.key, house.speaking.said) == ("core.calls.where", [])
    assert asked.ask is not None
    assert (asked.ask.argument, asked.ask.yes) == ("to", EVERYWHERE)
    assert asked.ask.choices.items() >= {
        ("Kitchen", "room:kitchen"),
        ("Office", "room:study"),
        ("Upstairs", "floor:first"),
        ("i don't know", EVERYWHERE),
    }
    for to, where in (
        ("room:study", ["study"]),
        ("floor:first", ["study"]),
        (EVERYWHERE, ["kitchen", "study"]),
    ):
        house.speaking.said.clear()
        await house.run("tell", person="Sam", message="dinner's ready", to=to)
        assert house.speaking.where() == where
        assert house.speaking.said[0][1].facts["to"] == TextFact(value="Sam")
    # Whose wife she is only the one who asked knows.
    house.speaking.said.clear()
    await house.run("tell", person="my", message="I'm home", to="room:study")
    assert "to" not in house.speaking.said[0][1].facts


async def test_with_one_other_room_nobody_is_asked_which() -> None:
    house = House()
    house.places.placed = [("hall", "hall"), ("study", "study")]
    assert (await house.run("tell", person="Sam", message="x")).key == "core.calls.told"
    assert (await house.run("ask", everyone="yes", question="x")).key != "core.calls.which_room"
    assert house.speaking.where() == ["study", "study"]
    house.places.placed = [("hall", "hall")]
    alone = await house.run("tell", person="Sam", message="x")
    assert alone.key == "core.calls.error.unavailable"


async def test_an_answer_goes_to_the_room_the_message_came_from(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    house = House()
    await house.run("tell", everyone="yes", message="dinner's ready")
    house.speaking.said.clear()
    reply = await house.run("tell", at("study"), back="yes", message="I'm coming")
    assert (reply.key, reply.facts) == ("core.calls.told", {"room": THE_HALL})
    ((where, said, _),) = house.speaking.said
    assert (where, said.facts["message"]) == ("hall", TextFact(value="I'm coming"))
    # Now the hall can answer the study, and so on.
    assert (await house.run("tell", back="yes", message="good")).facts == {
        "room": RoomFact(area_id="study", name="Study")
    }
    # Long after, or where nothing was said, nobody knows who "them" is.
    assert (
        await house.run("tell", at("kitchen"), back="yes", message="x")
    ).key == "core.calls.told"
    monkeypatch.setattr(skill_calls, "REPLY_S", 0.0)
    late = await house.run("tell", at("study"), back="yes", message="x")
    assert late.key == "core.calls.where"
    assert (await house.run("tell", CHAT, back="yes", message="x")).key == "core.calls.where"


async def test_it_asks_for_a_missing_message() -> None:
    house = House()
    for tool, argument in (("tell", "message"), ("ask", "question")):
        asked = await house.run(tool, room="study")
        assert asked.key == "core.calls.what"
        assert asked.ask is not None
        assert (asked.ask.argument, asked.ask.words) == (argument, True)
    assert (await house.run("tell", everyone="yes")).key == "core.calls.what"
    # For somebody, what to say comes before where they are.
    assert (await house.run("tell", person="Sam")).key == "core.calls.what"
    assert (await house.run("ask", person="Sam")).key == "core.calls.what"


async def test_a_room_that_is_called_can_be_sent_a_message_instead() -> None:
    house = House()
    asked = await house.run("tell", room="study", call="yes")
    assert (asked.key, asked.facts) == (
        "core.calls.what.instead",
        {"room": RoomFact(area_id="study", name="Study")},
    )
    # Not where nothing can be said.
    assert (await house.run("tell", room="attic", call="yes")).key == "core.calls.error.unavailable"
    told = await house.run("tell", room="study", call="yes", message="come down")
    assert told.key == "core.calls.told"


async def test_nobody_is_called_by_phone() -> None:
    reply = await House().run("call", whom="Sam")
    # Home Assistant may have a sentence for it.
    assert (reply.key, reply.yields) == ("core.calls.error.no_phone", True)


async def test_what_is_not_a_message_is_left_to_home_assistant() -> None:
    house = House()
    assert (await house.run("tell", room="kitchen", message="lights to turn off")).key == DECLINED
    for later in ("when the pasta is done", "as soon as it's ready", "once the washing finishes"):
        assert (await house.run("tell", everyone="yes", message=later)).key == DECLINED
    said = "when they're done they can come up"
    assert (await house.run("tell", room="kitchen", message=said)).key == "core.calls.told"
    assert (await house.run("tell", message="hello")).key == DECLINED
    with pytest.raises(ValueError, match="unknown tool"):
        await house.run("other")


async def test_upstairs_in_a_home_whose_floors_nobody_set_up() -> None:
    house = House()
    assert (await house.run("tell", storey="upstairs", message="x")).key == "core.calls.told"
    assert house.speaking.where() == ["study"]
    house.places.floors = list  # none
    assert (await house.run("tell", storey="upstairs", message="x")).key == "core.calls.where"
    assert (await house.run("ask", storey="upstairs", question="x")).key == "core.calls.which_room"


async def test_a_message_is_said_with_its_commas() -> None:
    house = House()
    context = HALL.model_copy(update={"text": "Tell the study we're off, bring a coat, Isabeau!"})
    await house.run("tell", context, room="study", message="we're off bring a coat isabeau")
    assert house.speaking.said[0][1].facts["message"] == TextFact(value="we're off, bring a coat")


async def test_a_slow_satellite_does_not_hold_up_the_reply_and_failing_is_said_later() -> None:
    house = House()
    house.speaking.hold = asyncio.Event()
    house.speaking.results |= {"study": Announced(result="failed")}
    assert (await house.run("tell", room="study", message="x")).key == "core.calls.told"
    house.speaking.hold.set()
    await settle()
    assert house.speaking.heard()[-1] == ("hall", "core.calls.error.unavailable")


async def test_quiet_times() -> None:
    ends = Instant.from_utc(2026, 7, 10, 7)
    house = House()
    house.places.quiet = {"study": ends}
    reply = await house.run("tell", room="study", message="x")
    assert reply.key == "core.calls.quiet"
    assert reply.facts["until"] == InstantFact.of(ends)
    assert (await house.run("ask", room="study", question="x")).key == "core.calls.quiet"
    reply = await house.run("tell", everyone="yes", message="x")
    assert (reply.key, reply.facts) == ("core.calls.told", {"quiet": ListFact(items=("Study",))})
    assert [w for w, _ in house.speaking.heard()] == ["kitchen"]
    upstairs: dict[str, Fact] = {"room": RoomFact(area_id="", name="Upstairs")}
    reply = await house.run("tell", floor="first", message="x")
    assert (reply.key, reply.facts) == ("core.calls.quiet", upstairs)
    house.places.quiet["kitchen"] = ends
    assert (await house.run("tell", everyone="yes", message="x")).key == "core.calls.quiet"


def test_only_notify_actions_are_told_of_an_alert() -> None:
    with pytest.raises(ValidationError):
        CallsSettings(notify=("light.lamp",))


# Questions.


async def test_the_answer_comes_back_to_the_room_that_asked() -> None:
    house = House()
    house.speaking.hold = asyncio.Event()
    house.speaking.results["study"] = Announced(result="said", answer="yes please")
    asking = await house.run("ask", room="study", question="if they want tea")
    assert asking.key == "core.calls.asking"
    _, question, _ = house.speaking.said[0]
    assert question.key == "core.calls.question"
    assert question.facts["about"] == TextFact(value="if you want tea")
    house.speaking.hold.set()
    await settle()
    where, answer, _ = house.speaking.said[-1]
    assert (where, answer.key) == ("hall", "core.calls.asked")
    assert answer.facts["answer"] == TextFact(value="yes please")


async def test_a_question_goes_to_one_room() -> None:
    house = House()
    for given in ({"everyone": "yes"}, {"floor": "ground"}, {"person": "Sam"}, {"back": "yes"}):
        asked = await house.run("ask", at("study"), question="if they want tea", **given)
        assert asked.key == "core.calls.which_room"
        assert asked.ask is not None
        assert asked.ask.yes is None
        assert asked.ask.choices.items() >= {("Kitchen", "room:kitchen"), ("Office", "room:study")}
        assert "Upstairs" not in asked.ask.choices
    # A floor with one room is one room.
    assert (await house.run("ask", floor="first", question="x")).key != "core.calls.which_room"
    house.speaking.said.clear()
    await house.run("ask", person="Sam", question="if he wants tea", to="room:study")
    ((where, question, _),) = [s for s in house.speaking.said if s[1].key == "core.calls.question"]
    assert (where, question.facts["to"]) == ("study", TextFact(value="Sam"))
    assert question.facts["about"] == TextFact(value="if you want tea")


async def test_a_home_without_rooms_can_only_be_told(monkeypatch: pytest.MonkeyPatch) -> None:
    house = House()
    monkeypatch.setattr(house.places, "areas", list[object])
    house.places.placed = [("hall", None), ("kitchen", None), ("study", None)]
    asked = await house.run("ask", at("hall"), person="Sam", question="if he wants tea")
    assert asked.key == "core.calls.error.unavailable"
    asked = await house.run("tell", at("hall"), person="Sam", message="tea's ready")
    assert asked.key == "core.calls.where"
    told = await house.run("tell", at("hall"), person="Sam", message="tea's ready", to=EVERYWHERE)
    assert told.key == "core.calls.told"
    assert set(house.speaking.where()) == {"kitchen", "study"}


async def test_a_chat_waits_for_the_answer() -> None:
    house = House()
    house.speaking.results["study"] = Announced(result="said", answer="no")
    assert (await house.run("ask", CHAT, room="study", question="do you")).key == "core.calls.asked"
    _, question, _ = house.speaking.said[0]
    assert set(question.facts) == {"question"}
    house.speaking.results["study"] = Announced(result="no_answer")
    assert (await house.run("ask", CHAT, room="study", question="x")).key == "core.calls.no_answer"
    house.speaking.results["study"] = Announced(result="cannot_ask")
    reply = await house.run("ask", CHAT, room="study", question="x")
    assert reply.key == "core.calls.error.cannot_ask"


async def test_stopping_ends_what_is_going_on() -> None:
    house = House()
    house.speaking.hold = asyncio.Event()
    await house.run("ask", room="study", question="x")
    await house.skill.stop()
    house.speaking.hold.set()
    await settle()
    assert house.speaking.heard() == [("study", "core.calls.question")]
