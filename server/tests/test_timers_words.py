"""`core.skill.timers`: what people may say to it."""

from __future__ import annotations

import json
from importlib import resources

import pytest

from seneschal.modules.intent_templates import IntentTemplatesSettings, TemplateIntents
from seneschal.modules.skill_timers import TimersSkill
from tests.fakes.host import FakeHost
from tests.fakes.house import HALL

type Arguments = dict[str, object]

AREAS = ("kitchen", "study", "living room", "sam's bedroom")


@pytest.fixture(scope="module")
def recognizer() -> TemplateIntents:
    file = resources.files("seneschal.modules.skill_timers") / "sentences" / "en.json"
    r = TemplateIntents(FakeHost(), IntentTemplatesSettings())
    lists = {
        "area": {"values": [{"in": n, "out": n} for n in AREAS]},
        "floor": {"values": [{"in": n, "out": n} for n in ("upstairs", "first floor")]},
    }
    sources = {
        "timers": {"en": file.read_text(encoding="utf-8")},
        "core": {"en": json.dumps({"lists": lists})},
    }
    assert r.load_sentences(sources, {t.id: t for t in TimersSkill.manifest().tools}) == ()
    return r


def understood(recognizer: TemplateIntents, said: str) -> list[tuple[str, Arguments]]:
    return [
        (m.tool_id.removeprefix("core.timers."), dict(m.arguments))
        for m in recognizer.recognize(said, HALL.model_copy(update={"text": said}))
    ]


@pytest.mark.parametrize(
    ("said", "where"),
    [
        ("set a ten minute timer", {}),
        ("Set a timer for ten minutes in the kitchen.", {"room": "kitchen"}),
        ("set a timer in the kitchen for ten minutes", {"room": "kitchen"}),
        ("could you set a ten minute timer for the kitchen please", {"room": "kitchen"}),
        ("set a ten minute timer for the pasta", {"name": "pasta"}),
        ("set a ten minute timer called pasta", {"name": "pasta"}),
        (
            "set a ten minute timer in the kitchen for the pasta",
            {"room": "kitchen", "name": "pasta"},
        ),
        # Where else it rings.
        ("set a ten minute timer and ring it in the study too", {"ring": "study"}),
        ("set a ten minute timer and make it go off in the study", {"ring": "study"}),
        ("set a ten minute timer that rings in the study", {"ring": "study"}),
        ("set a ten minute timer and ring everywhere", {"ring": "*"}),
        ("set a ten minute timer and let everyone know when it's done", {"ring": "*"}),
        ("set a ten minute timer and tell me when it's done", {"ring": "here"}),
        ("set a ten minute timer and tell me in the study when it's done", {"ring": "study"}),
        ("set a ten minute timer and tell the study when it's ready", {"ring": "study"}),
        ("set a ten minute timer and ring it upstairs too", {"floor": "upstairs"}),
        ("set a ten minute timer and ring it on the first floor", {"floor": "first floor"}),
        ("set a ten minute timer and ring it downstairs", {"storey": "downstairs"}),
        (
            "set a ten minute timer in the kitchen and let me know here when it is ready",
            {"room": "kitchen", "ring": "here"},
        ),
        (
            "set a ten minute timer and ring it in the kitchen and sam's bedroom",
            {"ring": "kitchen", "also": "sam's bedroom"},
        ),
        (
            "set a ten minute timer for the pasta in the kitchen and ring it in the study as well",
            {"name": "pasta", "room": "kitchen", "ring": "study"},
        ),
        # Instead of one room.
        (
            "set a ten minute timer in the kitchen and the study",
            {"room": "kitchen", "ring": "study"},
        ),
        ("set a ten minute timer here and in the study", {"ring": "study"}),
        ("set a ten minute timer everywhere", {"ring": "*"}),
        ("set a timer in every room for ten minutes", {"ring": "*"}),
        ("set a ten minute timer upstairs", {"floor": "upstairs"}),
        # A room nobody has.
        ("set a ten minute timer in the garden", {"nowhere": "garden"}),
        (
            "set a timer for ten minutes in the kitchen and ring it in the garden",
            {"room": "kitchen", "nowhere": "garden"},
        ),
    ],
)
def test_a_timer_and_where_it_rings(
    recognizer: TemplateIntents, said: str, where: Arguments
) -> None:
    assert understood(recognizer, said) == [("start", {"minutes": 10, **where})]


@pytest.mark.parametrize(
    ("said", "asked"),
    [
        ("ring it in the study too", {"ring": "study"}),
        ("also ring my timer here", {"ring": "here"}),
        ("ring it here and in the study", {"ring": "here", "also": "study"}),
        ("ring the timer upstairs", {"floor": "upstairs"}),
        ("ring the pasta timer everywhere", {"name": "pasta", "ring": "*"}),
        ("ring the ten minute timer in the study", {"name": "ten minute", "ring": "study"}),
        ("make the kitchen timer go off in the study", {"name": "kitchen", "ring": "study"}),
        ("let it ring in the kitchen as well", {"ring": "kitchen"}),
        ("ring it in the garden", {"nowhere": "garden"}),
        # Who is told.
        ("tell me when the timer is done", {"ring": "here"}),
        ("tell me when the pasta timer's done", {"name": "pasta", "ring": "here"}),
        ("let me know in the study when the timer goes off", {"ring": "study"}),
        (
            "let the kitchen and the study know when the timer's up",
            {"ring": "kitchen", "also": "study"},
        ),
        ("tell upstairs when the timer finishes", {"floor": "upstairs"}),
        ("when the timer is done tell everyone", {"ring": "*"}),
        ("when the pasta timer ends let me know here", {"name": "pasta", "ring": "here"}),
        # Which may be about something else.
        ("tell me when it's done", {"ring": "here", "it": "yes"}),
        ("tell everyone when it is ready", {"ring": "*", "it": "yes"}),
        (
            "tell the kitchen when the pasta's ready",
            {"name": "pasta", "ring": "kitchen", "it": "yes"},
        ),
        ("let me know when the washing is done", {"name": "washing", "ring": "here", "it": "yes"}),
        # No longer.
        ("don't ring it in the study anymore", {"change": "remove", "ring": "study"}),
        (
            "don't ring the pasta timer upstairs",
            {"change": "remove", "name": "pasta", "floor": "upstairs"},
        ),
        ("do not ring it anywhere else", {"change": "remove"}),
        ("only ring it here", {"change": "only", "ring": "here"}),
        ("ring the timer only here", {"change": "only", "ring": "here"}),
    ],
)
def test_where_a_running_timer_rings(
    recognizer: TemplateIntents, said: str, asked: Arguments
) -> None:
    assert understood(recognizer, said) == [("ring", asked)]


@pytest.mark.parametrize(
    ("said", "name"),
    [
        ("stop", None),
        ("Stop!", None),
        ("stop it", None),
        ("be quiet", None),
        ("that's enough", None),
        ("stop ringing", None),
        ("turn that off", None),
        ("stop the timer", None),
        ("turn the timers off", None),
        ("stop the alarm", None),
        ("stop the pasta timer", "pasta"),
        ("turn off the pasta timer", "pasta"),
    ],
)
def test_ending_it(recognizer: TemplateIntents, said: str, name: str | None) -> None:
    named = {} if name is None else {"name": name}
    assert understood(recognizer, said) == [("silence", named)]


@pytest.mark.parametrize(
    "said",
    [
        "how long is left on the timer",
        "pause the timer",
        "add five minutes to the timer",
        "tell the kitchen the timer is done",
        "tell everyone dinner is ready",
        "tell me a joke",
        "tell me when it rains",
        "ring the kitchen",
        "ring mum",
        "ring the doorbell",
        "stop the music",
        "stop the kitchen lights",
        "set a timer",
        "set the pasta timer to ring louder",
    ],
)
def test_what_is_for_something_else(recognizer: TemplateIntents, said: str) -> None:
    assert understood(recognizer, said) == []
