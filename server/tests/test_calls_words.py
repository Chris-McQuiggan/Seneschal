"""`core.skill.calls`: what people may say to it, how that is put to others, and what each
character says."""

from __future__ import annotations

import json
from importlib import resources

import pytest

from seneschal.core.characters import shipped_cast
from seneschal.modules.intent_templates import IntentTemplatesSettings, TemplateIntents
from seneschal.modules.skill_calls import CallsSkill
from seneschal.modules.skill_calls.numbers import digits, is_emergency
from seneschal.modules.skill_calls.wording import (
    as_said,
    is_about_them,
    message_for,
    question_for,
)
from tests.fakes.host import FakeHost
from tests.fakes.house import HALL

NONE: dict[str, str] = {}
AREAS = ("kitchen", "study", "living room", "sam's bedroom")


@pytest.fixture(scope="module")
def recognizer() -> TemplateIntents:
    file = resources.files("seneschal.modules.skill_calls") / "sentences" / "en.json"
    r = TemplateIntents(FakeHost(), IntentTemplatesSettings())
    lists = {
        "area": {"values": [{"in": n, "out": n} for n in AREAS]},
        "floor": {"values": [{"in": n, "out": n} for n in ("upstairs", "first floor")]},
        "person": {"values": [{"in": n.casefold(), "out": n} for n in ("Sam", "Anna Maria")]},
    }
    sources = {
        "calls": {"en": file.read_text(encoding="utf-8")},
        "core": {"en": json.dumps({"lists": lists})},
    }
    assert r.load_sentences(sources, {t.id: t for t in CallsSkill.manifest().tools}) == ()
    return r


def understood(recognizer: TemplateIntents, said: str) -> list[tuple[str, dict[str, object]]]:
    return [
        (m.tool_id.removeprefix("core.calls."), dict(m.arguments))
        for m in recognizer.recognize(said, HALL.model_copy(update={"text": said}))
    ]


@pytest.mark.parametrize(
    ("said", "where", "message"),
    [
        ("Tell the kitchen dinner's ready.", {"room": "kitchen"}, "dinner's ready"),
        ("tell the living room that I'm leaving", {"room": "living room"}, "I'm leaving"),
        ("tell everyone in the study to come down", {"room": "study"}, "to come down"),
        ("tell whoever's in the study to come down", {"room": "study"}, "to come down"),
        ("tell the people in the study we're off", {"room": "study"}, "we're off"),
        ("tell sam's bedroom dinner's ready", {"room": "sam's bedroom"}, "dinner's ready"),
        ("can you let the kitchen know I'm home", {"room": "kitchen"}, "I'm home"),
        ("can you please tell the kitchen hello", {"room": "kitchen"}, "hello"),
        ("say hello in the study", {"room": "study"}, "hello"),
        ("say hello to the study", {"room": "study"}, "hello"),
        ("send a message to the study saying hi", {"room": "study"}, "hi"),
        ("message the study I'm late", {"room": "study"}, "I'm late"),
        ("announce in the kitchen that it's time", {"room": "kitchen"}, "it's time"),
        ("tell the kitchen and the study hi", {"room": "kitchen", "also": "study"}, "hi"),
        ("tell everyone upstairs to come down", {"floor": "upstairs"}, "to come down"),
        ("tell upstairs dinner's ready", {"floor": "upstairs"}, "dinner's ready"),
        ("tell downstairs dinner's ready", {"storey": "downstairs"}, "dinner's ready"),
        ("say goodnight downstairs", {"storey": "downstairs"}, "goodnight"),
        ("say goodnight upstairs", {"floor": "upstairs"}, "goodnight"),
        ("make an announcement upstairs that we're off", {"floor": "upstairs"}, "we're off"),
        ("Tell everyone we're leaving", {"everyone": "yes"}, "we're leaving"),
        ("tell the rest of the house we're off", {"everyone": "yes"}, "we're off"),
        ("let everybody know dinner is ready", {"everyone": "yes"}, "dinner is ready"),
        ("announce that dinner is ready", {"everyone": "yes"}, "dinner is ready"),
        ("announce dinner", {"everyone": "yes"}, "dinner is ready"),
        ("broadcast the taxi is here", {"everyone": "yes"}, "the taxi is here"),
        ("say goodnight everywhere", {"everyone": "yes"}, "goodnight"),
        ("call everyone for dinner", {"everyone": "yes"}, "dinner is ready"),
        ("tell sam dinner's ready", {"person": "Sam"}, "dinner's ready"),
        ("let anna maria know I'm here", {"person": "Anna Maria"}, "I'm here"),
        ("tell mum I'm home", {"person": "Mum"}, "I'm home"),
        ("tell the kids to wash their hands", {"person": "the kids"}, "to wash their hands"),
        ("call the kids down for tea", {"person": "the kids"}, "tea is ready"),
        ("tell my wife I'm home", {"person": "my"}, "I'm home"),
        ("tell them I'm coming", {"back": "yes"}, "I'm coming"),
        ("reply that I'm coming", {"back": "yes"}, "I'm coming"),
        ("let him know I'm on my way", {"back": "yes"}, "I'm on my way"),
    ],
)
def test_messages(
    recognizer: TemplateIntents, said: str, where: dict[str, str], message: str
) -> None:
    assert understood(recognizer, said)[0] == ("tell", {**where, "message": message})


@pytest.mark.parametrize(
    ("said", "arguments"),
    [
        ("tell the study", {"room": "study"}),
        ("send the study a message", {"room": "study"}),
        ("send a message to sam", {"person": "Sam"}),
        ("tell everyone", {"everyone": "yes"}),
        ("make an announcement", {"everyone": "yes"}),
        ("make an announcement in the kitchen", {"room": "kitchen"}),
        ("send a reply", {"back": "yes"}),
        ("call the kitchen", {"room": "kitchen", "call": "yes"}),
        ("drop in on the living room", {"room": "living room", "call": "yes"}),
        ("I want to speak to the kitchen", {"room": "kitchen", "call": "yes"}),
        ("put me through to the study", {"room": "study", "call": "yes"}),
        ("call upstairs", {"floor": "upstairs", "call": "yes"}),
        ("call the kids", {"person": "the kids", "call": "yes"}),
    ],
)
def test_messages_whose_words_are_missing(
    recognizer: TemplateIntents, said: str, arguments: dict[str, str]
) -> None:
    assert understood(recognizer, said)[0] == ("tell", arguments)


@pytest.mark.parametrize(
    ("said", "tool", "arguments"),
    [
        (
            "Ask the study if they want tea.",
            "ask",
            {"room": "study", "question": "if they want tea"},
        ),
        ("ask sam if he wants tea", "ask", {"person": "Sam", "question": "if he wants tea"}),
        ("ask everyone who wants tea", "ask", {"everyone": "yes", "question": "who wants tea"}),
        ("ask upstairs who wants tea", "ask", {"floor": "upstairs", "question": "who wants tea"}),
        ("ask them when dinner is", "ask", {"back": "yes", "question": "when dinner is"}),
        ("ask the study a question", "ask", {"room": "study"}),
        ("call sam", "call", {"whom": "sam"}),
        ("phone my mum", "call", {"whom": "my mum"}),
        ("text mum", "call", {"whom": "mum"}),
        ("make a phone call", "call", NONE),
        ("Help, call my emergency contacts!", "alert", NONE),
        ("call for help", "alert", NONE),
        ("please call for help", "alert", NONE),
        ("get help", "alert", NONE),
        ("get someone", "alert", NONE),
        ("this is an emergency", "alert", NONE),
        ("emergency", "alert", NONE),
        ("I've fallen and I can't get up", "alert", NONE),
        ("sam's fallen over", "alert", {"who": "Sam"}),
        ("my husband has collapsed", "alert", {"who": "my"}),
        ("she's not breathing", "alert", NONE),
        ("he's having a heart attack", "alert", NONE),
        ("somebody help me", "alert", NONE),
        ("alert the household", "alert", NONE),
        ("help me", "alert", {"unsure": "help"}),
        ("I need some help", "alert", {"unsure": "help"}),
        ("I've hurt myself", "alert", {"unsure": "hurt"}),
        ("I'm bleeding", "alert", {"unsure": "hurt"}),
        ("fire fire", "alert", {"fire": "yes"}),
        ("there's a fire in the kitchen", "alert", {"fire": "yes", "where": "the kitchen"}),
        ("the kitchen's on fire", "alert", {"fire": "yes", "room": "kitchen"}),
        ("there's a fire upstairs", "alert", {"fire": "yes", "where": "upstairs"}),
        ("there's a fire in the shed", "alert", {"fire": "yes", "where": "the shed"}),
        ("sam's fallen in the garden", "alert", {"who": "Sam", "where": "the garden"}),
        ("I need help in the kitchen", "alert", {"unsure": "help", "room": "kitchen"}),
        ("the oven is on fire", "alert", {"fire": "yes"}),
        ("yes", "alert", {"go": "yes"}),
        ("please hurry", "alert", {"go": "yes"}),
        ("cancel", "cancel_alert", {"short": "yes"}),
        ("no, stop", "cancel_alert", {"short": "yes"}),
        ("no it's ok", "cancel_alert", {"short": "yes"}),
        ("I'm fine", "cancel_alert", {"short": "yes"}),
        ("don't worry", "cancel_alert", {"short": "yes"}),
        ("false alarm", "cancel_alert", NONE),
        ("sorry, false alarm", "cancel_alert", NONE),
        ("cancel the alert", "cancel_alert", NONE),
        ("call an ambulance", "emergency", NONE),
        ("get me the police now", "emergency", NONE),
        ("I need an ambulance", "emergency", NONE),
        ("someone's breaking in", "emergency", NONE),
    ],
)
def test_what_else_is_understood(
    recognizer: TemplateIntents, said: str, tool: str, arguments: dict[str, str]
) -> None:
    assert understood(recognizer, said)[0] == (tool, arguments)


@pytest.mark.parametrize("said", ["call 999", "please ring nine one one", "dial 112 now"])
def test_an_emergency_number_is_heard_whoever_else_would_be_called(
    recognizer: TemplateIntents, said: str
) -> None:
    (number,) = [a["number"] for tool, a in understood(recognizer, said) if tool == "emergency"]
    assert is_emergency(str(number))


@pytest.mark.parametrize(
    "said",
    [
        "tell me a joke",
        "ask me later",
        "ask for the weather",
        "say hello to sam",
        "what's an emergency",
        "turn on the kitchen light",
        "help",
        "help me with my homework",
        "what can you do",
        "fire",
        "light the fire",
        "is there a fire",
        "stop the music",
        # Neither "pardon?" nor how somebody is may stop a call for help.
        "sorry?",
        "all right",
        "fine",
    ],
)
def test_what_is_for_something_else(recognizer: TemplateIntents, said: str) -> None:
    assert understood(recognizer, said) == []


@pytest.mark.parametrize("said", ["call me sam", "call it a day", "ring the doorbell"])
def test_nobody_is_called_by_those_words(recognizer: TemplateIntents, said: str) -> None:
    assert "call" not in {tool for tool, _ in understood(recognizer, said)}


@pytest.mark.parametrize(
    ("said", "number"),
    [
        ("999", "999"),
        ("9-9-9", "999"),
        ("nine nine nine", "999"),
        ("triple nine", "999"),
        ("one double two", "122"),
        ("nine eleven", "911"),
        ("triple oh", "000"),
        ("double", None),
        ("mum", None),
        ("Sam 2", None),
    ],
)
def test_numbers_as_they_are_heard(said: str, number: str | None) -> None:
    assert digits(said) == number


@pytest.mark.parametrize("said", ["999", "112", "911", "000", "15", "10111", "1122"])
def test_every_countrys_emergency_number_gets_the_advice(said: str) -> None:
    assert is_emergency(said)


@pytest.mark.parametrize("said", ["5", "0", "1234", "020 7946 0000", "the plumber"])
def test_other_numbers_are_not_emergencies(said: str) -> None:
    assert not is_emergency(said)


# How messages and questions are put to others.


@pytest.mark.parametrize(
    ("message", "person", "said"),
    [
        ("dinner's ready", None, "dinner's ready"),
        ("dinner's ready, Isabeau", None, "dinner's ready"),
        ("to come down", None, "come down"),
        ("not to wait for us", None, "don't wait for us"),
        ("to the left a bit", None, "to the left a bit"),
        ("to brush their teeth", "the kids", "brush your teeth"),
        ("to help themselves.", None, "help yourselves."),
        ("to bring his coat", "Sam", "bring your coat"),
        ("to call him", "Sam", "call him"),
        ("to wait for his bus", "the kids", "wait for his bus"),
        ("their tea is ready", "the kids", "your tea is ready"),
        ("her phone is ringing", "Mum", "your phone is ringing"),
        ("their car is outside", "Mum", "their car is outside"),
        ("they can have their biscuits now", None, "you can have your biscuits now"),
        ("he has to tidy his room", "Sam", "you have to tidy your room"),
        ("they're here", None, "they're here"),
        ("she can come in", None, "she can come in"),
    ],
)
def test_a_message_is_put_to_those_it_is_for(message: str, person: str | None, said: str) -> None:
    assert message_for(message, "Isabeau", person) == said


def test_a_message_keeps_its_commas() -> None:
    text = "Tell the study we're off, bring your coat. Isabeau"
    assert as_said("we're off bring your coat", text) == "we're off, bring your coat."
    assert as_said("the study", "tell the study the study's cold") == "the study"
    assert as_said("to come down", "tell the study to come down now, please") == (
        "to come down now, please"
    )
    assert as_said("hello", "say hello in the study now") == "hello"
    # Not when it was the answer to a question.
    assert as_said("Dinner's ready", "send a message to the study") == "Dinner's ready"


@pytest.mark.parametrize(
    ("question", "person", "said"),
    [
        ("if they want their tea", None, "if you want your tea"),
        ("whether they\u2019re coming", None, "whether you're coming"),
        ("if the others are in", None, "if the others are in"),
        ("if he wants tea", "Sam", "if you want tea"),
        ("if Sam's coming down", "Sam", "if you're coming down"),
        ("when she finishes her work", "Anna Maria", "when you finish your work"),
        ("if he can hear me", "Sam", "if you can hear me"),
        ("what she tries, and who saw her", "my", "what you try, and who saw you"),
        ("if she has my coat", "my", "if you have my coat"),
        ("if he misses us", "Sam", "if you miss us"),
        ("if he is in", "the kids", "if he is in"),
    ],
)
def test_a_question_is_put_to_those_it_is_for(question: str, person: str | None, said: str) -> None:
    assert question_for(question, person) == said


def test_a_question_that_is_told_and_one_that_is_asked() -> None:
    assert is_about_them("if they want tea")
    assert not is_about_them("do you want tea")


# What each character says.


@pytest.mark.parametrize("character_id", sorted(shipped_cast()))
def test_each_character_has_lines_for_every_outcome(character_id: str) -> None:
    lines = json.loads(shipped_cast()[character_id].packs["en"])
    assert {o.key for o in CallsSkill.manifest().outcomes} <= set(lines)

    def says(key: str, words: str) -> bool:
        return all(words in variant["say"] for variant in lines[f"core.calls.{key}"])

    assert says("alerting", "phone")
    assert says("alert_failed", "phone")
    assert says("emergency_number", "phone")
    for key in ("alerting", "alerting_fire"):
        assert says(key, "Say cancel")
    for key in ("alerting_fire", "fire"):
        assert says(key, "out")
        assert says(key, "ring the fire service from")
