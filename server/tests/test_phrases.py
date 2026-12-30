"""The administrator's phrases, and what Home Assistant understands (the Phrases page)."""

from __future__ import annotations

from typing import Any

import pytest
from hassil import Intents, recognize_all
from hassil.intents import SlotList, TextSlotList
from home_assistant_intents import get_intents

from seneschal.core import ha_sentences
from seneschal.core.phrases import (
    MAX_REQUEST,
    PHRASE_SETTINGS,
    Phrase,
    Phrases,
    PhraseSettings,
    problem,
)
from tests.test_admin_api import Api
from tests.test_people import World, world
from tests.test_settings_export import apply, dry_run, export

__all__ = ["world"]

PHRASES = "/api/admin/phrases"
COSY = {"says": ["make it cosy", "time to relax"], "means": "activate the cosy scene"}


def phrases(*given: tuple[str, str]) -> Phrases:
    return Phrases(PhraseSettings(phrases=tuple(Phrase(says=(s,), means=m) for s, m in given)))


@pytest.mark.parametrize(
    ("says", "means", "heard", "meaning"),
    [
        ("make it cosy", "activate cosy", "Make it cosy.", "activate cosy"),
        ("make it cosy", "activate cosy", "please, make it  cosy please", "activate cosy"),
        ("make it cosy", "activate cosy", "make it cosy in here", None),
        ("make it cosy", "activate cosy", "do make it cosy", None),
        ("let's go", "start", "Let\u2019s go!", "start"),
        ("let's go", "start", "lets go", "start"),
        ("engage {name}", "turn on {name}", "Engage Alex's Lamp, please", "turn on Alex's Lamp"),
        ("engage {name}", "turn on {name}", "engage", None),
        ("{a} for {b}", "play {b} by {a}", "one two for three", "play three by one two"),
        ("{who}'s light", "turn on the {who} light", "Sam's light", "turn on the Sam light"),
        ("good night", "x", "good-night", "x"),
    ],
)
def test_a_phrase_becomes_its_meaning(
    says: str, means: str, heard: str, meaning: str | None
) -> None:
    assert phrases((says, means)).meaning(heard) == meaning


def test_the_most_exact_phrase_wins_and_meanings_are_not_phrases() -> None:
    found = phrases(("start {x}", "turn on {x}"), ("start the day", "good morning"))
    assert found.meaning("start the day") == "good morning"
    assert found.meaning("start the fan") == "turn on the fan"
    assert phrases(("a", "b"), ("b", "a")).meaning("a") == "b"
    assert phrases(("start {x}", "{x}")).meaning("start " + "a" * MAX_REQUEST) is None


@pytest.mark.parametrize(
    ("says", "means", "why"),
    [
        ("{anything}", "stop", "word of its own"),
        ("...", "stop", "word of its own"),
        ("engage it", "turn on {name}", "needs {name}"),
        ("play {a} {b}", "stop", "word between"),
        ("play {a} or {a}", "stop", "twice"),
        ("play {the name}", "stop", "one word in braces"),
        ("play it", "play {", "one word in braces"),
        ("{a} b {c} d {e} f {g}", "stop", "more than 3"),
        ("Say Hello", "stop", "is there twice"),
        ("engage [the] fan", "stop", "brackets"),
    ],
)
def test_a_phrase_that_cannot_work_is_refused(says: str, means: str, why: str) -> None:
    given = [Phrase(says=("say hello",), means="hi"), Phrase(says=(says,), means=means)]
    assert why in (problem(given) or "")


async def ask(api: Api, text: str) -> str:
    """The text of a request handed to Home Assistant."""
    api.ha.received.clear()
    character = next(iter(api.core.known.values()))
    await api.core.conversation.handle(
        character, text, language="en", conversation_id=None, device_id=None, satellite_id=None
    )
    sent = [m for m in api.ha.received if m["type"] == "conversation/process"]
    return str(sent[0]["text"]) if sent else ""


def debug(result: dict[str, Any] | None) -> Any:
    """Home Assistant making the same of every sentence."""

    def answer(message: dict[str, Any]) -> object:
        return {"results": [result] * len(message["sentences"])}

    return answer


async def test_a_saved_phrase_is_used_at_once(world: World) -> None:
    api = world.api
    api.ha.handlers["conversation/process"] = lambda _m: {"response": {}}
    assert await ask(api, "make it cosy") == "make it cosy"
    tea = {"says": ["tea time"], "means": "set a timer in the kitchen for ten minutes"}
    status, out = await api.call("PUT", PHRASES, {"phrases": [COSY, tea]})
    assert (status, out["phrases"], out["languages"]) == (200, [COSY, tea], ["en"])
    assert await ask(api, "Time to relax!") == "activate the cosy scene"
    # After who is speaking is taken from the request.
    await api.call("POST", "/api/admin/people", {"name": "Sam"})
    assert await ask(api, "it's Sam, make it cosy") == "activate the cosy scene"
    # A meaning may be one of Seneschal's own tools.
    assert await ask(api, "what time is it") == ""
    clock = {"says": ["got the time"], "means": "what time is it"}
    await api.call("PUT", PHRASES, {"phrases": [clock]})
    assert await ask(api, "got the time") == ""
    assert await ask(api, "make it cosy") == "make it cosy"
    _, audit = await api.call("GET", "/api/admin/audit")
    assert [e["detail"] for e in audit if e["detail"].get("key") == PHRASE_SETTINGS] == [
        {"key": PHRASE_SETTINGS}
    ] * 2


async def test_a_phrase_that_cannot_work_is_not_saved(api: Api) -> None:
    await api.call("PUT", PHRASES, {"phrases": [COSY]})
    for bad, why in (
        ({"says": ["go {x} {y}"], "means": "stop"}, "word between"),
        ({"says": [" "], "means": "stop"}, "Phrase 2: "),
        ({"says": ["go"], "means": ""}, "Phrase 2: "),
    ):
        status, out = await api.call("PUT", PHRASES, {"phrases": [COSY, bad]})
        assert (status, out["error"]["code"]) == (422, "invalid_phrase")
        assert why in out["error"]["message"]
    _, out = await api.call("GET", PHRASES)
    assert out["phrases"] == [COSY]


async def test_a_phrase_is_kept_over_a_restart_and_in_a_settings_export(api: Api) -> None:
    await api.call("PUT", PHRASES, {"phrases": [COSY]})
    doc = await export(api)
    assert doc["settings"][PHRASE_SETTINGS] == {"phrases": [COSY]}
    doc["settings"][PHRASE_SETTINGS]["phrases"] = [{"says": ["go"], "means": "stop"}]
    checked = await dry_run(api, doc)
    status, _ = await apply(api, doc, checked["base"], [PHRASE_SETTINGS])
    assert (status, api.core.phrases.meaning("go")) == (200, "stop")
    kept = await api.core.settings.get(PHRASE_SETTINGS, PhraseSettings)
    assert kept == api.core.phrases.settings


async def check(api: Api, means: str) -> dict[str, Any]:
    status, out = await api.call("POST", f"{PHRASES}/check", {"means": means})
    assert status == 200, out
    return out


def alone(said: dict[str, Any]) -> dict[str, Any]:
    """What comes of the one thing that it wants of Home Assistant."""
    [one] = said["home_assistant"]
    return one


async def test_checking_what_a_meaning_would_do(api: Api) -> None:
    # The fake Home Assistant refuses a command it has no handler for.
    assert alone(await check(api, "activate cosy"))["status"] == "silent"
    assert await check(api, "what time is it") == {
        "tool": "core.clock.time",
        "home_assistant": [],
        "ends": None,
        "again": False,
        "last_resort": None,
        "requests": [],
    }
    api.ha.handlers["get_states"] = lambda _m: [
        {"entity_id": "light.hall", "attributes": {"friendly_name": "Hall lamp"}}
    ]

    def answer(message: dict[str, Any]) -> object:
        return {
            "results": [
                None
                if "10" in s
                else {
                    "intent": {"name": "HassTurnOn"},
                    "slots": {},
                    "match": False,
                    "source": "builtin",
                    "unmatched_slots": {"name": s.rsplit("the ", 1)[-1]},
                }
                for s in message["sentences"]
            ]
        }

    api.ha.handlers[ha_sentences.DEBUG] = answer
    # What a placeholder stands for is no unknown name, on its own or in a longer one.
    for means in ("turn on the {name}", "turn on the {name} lamp"):
        says = alone(await check(api, means))
        assert (says["status"], says["intent"]) == ("understood", "HassTurnOn"), means
        assert (says["unknown"], says["asks"]) == ({}, "")
    says = alone(await check(api, "switch the {name} on for me"))
    assert (says["status"], says["asks"]) == ("understood", "switch the name on")
    # A word much like a name is taken for it; any other is not asked for.
    says = alone(await check(api, "turn on the hall lampp"))
    assert (says["status"], says["unknown"]) == ("unknown", {"name": "hall lampp"})
    says = alone(await check(api, "turn on the disco ball"))
    assert (says["status"], says["unknown"]) == ("kept", {"name": "disco ball"})
    assert says["instead"] == "core.ha.error.no_valid_targets"

    api.ha.handlers[ha_sentences.DEBUG] = debug(None)
    assert alone(await check(api, "turn it all up"))["status"] == "no_match"
    says = alone(await check(api, "turn on the hall lamp at ten"))
    assert (says["status"], says["instead"]) == ("kept", "core.ha.no_match.later")
    # Small talk answers what Home Assistant is not asked about.
    out = await check(api, "sing me a song")
    assert (out["home_assistant"], out["last_resort"]) == ([], "core.chat.song")
    api.ha.handlers[ha_sentences.DEBUG] = lambda _m: {"results": []}
    assert alone(await check(api, "turn on the hall lamp"))["status"] == "silent"
    assert "conversation/process" not in {m["type"] for m in api.ha.received}


async def test_checking_a_request_for_several_things_and_one_nobody_can_take(api: Api) -> None:
    """In the words that Home Assistant is asked in."""
    names = {"kitchen lights": "light.kitchen", "hall lamp": "light.hall"}
    api.ha.handlers["get_states"] = lambda _m: [
        {"entity_id": entity, "attributes": {"friendly_name": name}}
        for name, entity in names.items()
    ]

    def recognised(sentence: str) -> dict[str, Any] | None:
        name = sentence.removeprefix("turn off the ")
        if name == sentence or name not in {*names, "disco ball"}:
            return None
        return {
            "intent": {"name": "HassTurnOff"},
            "slots": {"name": name} if name in names else {},
            "match": name in names,
            "source": "builtin",
            "unmatched_slots": {} if name in names else {"name": name},
        }

    def answer(message: dict[str, Any]) -> object:
        return {"results": [recognised(s) for s in message["sentences"]]}

    api.ha.handlers[ha_sentences.DEBUG] = answer
    out = await check(api, "kill the kitchen lights, the hall lamp and the disco ball")
    assert [(says["status"], says["asks"], says["instead"]) for says in out["home_assistant"]] == [
        ("understood", "turn off the kitchen lights", ""),
        ("understood", "turn off the hall lamp", ""),
        ("kept", "", "core.ha.error.no_valid_targets"),
    ]
    # Without the module that asks it, nothing is.
    module = "/api/admin/modules/core.skill.homeassistant/enabled"
    await api.call("PUT", module, {"enabled": False})
    says = alone(await check(api, "turn off the hall lamp"))
    assert (says["status"], says["instead"]) == ("kept", "core.ha.unavailable")


async def test_trying_a_request_follows_a_phrase_and_asks_home_assistant(api: Api) -> None:
    await api.call("PUT", PHRASES, {"phrases": [COSY]})

    async def tried(text: str) -> dict[str, Any]:
        status, out = await api.call(
            "POST", "/api/admin/sentences/try", {"text": text, "locale": "en"}
        )
        assert status == 200, out
        return out

    result = {
        "intent": {"name": "HassTurnOn"},
        "slots": {"name": "Cosy"},
        "match": True,
        "source": "custom",
    }
    api.ha.handlers[ha_sentences.DEBUG] = debug(result)
    out = await tried("make it cosy")
    assert (out["meaning"], out["matches"]) == ("activate the cosy scene", [])
    assert alone(out) == {
        "status": "understood",
        "asks": "",
        "instead": "",
        "source": "custom",
        "intent": "HassTurnOn",
        "values": {"name": "Cosy"},
        "unknown": {},
    }
    api.ha.handlers[ha_sentences.DEBUG] = debug({"match": True, "source": "trigger"})
    assert alone(await tried("film time"))["source"] == "trigger"
    out = await tried("what time is it")
    assert (out["meaning"], out["home_assistant"]) == (None, [])
    # Phrases do not need the module that matches Seneschal's own sentences.
    await api.call("PUT", "/api/admin/modules/core.intent.templates/enabled", {"enabled": False})
    assert (await tried("make it cosy"))["meaning"] == "activate the cosy scene"
    assert (await check(api, "what time is it"))["tool"] is None


async def test_trying_what_ends_a_conversation(api: Api) -> None:
    await api.call("PUT", PHRASES, {"phrases": [{"says": ["as you were"], "means": "forget it"}]})
    api.ha.handlers[ha_sentences.DEBUG] = debug(None)

    async def tried(text: str) -> tuple[Any, Any]:
        given = {"text": text, "locale": "en"}
        status, out = await api.call("POST", "/api/admin/sentences/try", given)
        assert status == 200, out
        return out["ends"], out["home_assistant"]

    api.ha.handlers["get_states"] = lambda _m: []
    assert await tried("never mind") == ("always", [])
    assert await tried("as you were") == ("always", [])
    assert await tried("stop") == ("listening", [])  # which may be for the music
    ends, [says] = await tried("no thanks")
    assert (ends, says["status"]) == ("listening", "kept")
    assert (await tried("make it cosy"))[0] is None
    found = await check(api, "forget it")
    assert (found["ends"], found["home_assistant"]) == ("always", [])
    assert (await check(api, "stop"))["ends"] == "listening"


async def test_trying_what_asks_for_the_last_reply(api: Api) -> None:
    await api.call("PUT", PHRASES, {"phrases": [{"says": ["wot"], "means": "say that again"}]})
    asked: list[Any] = []
    api.ha.handlers[ha_sentences.DEBUG] = asked.append
    for text, meaning in (
        ("Isabeau, say that again", None),
        ("wot?", "say that again"),
        ("read that again", None),  # with no display to read a recipe's step
    ):
        given = {"text": text, "locale": "en"}
        status, out = await api.call("POST", "/api/admin/sentences/try", given)
        assert (status, out["again"], out["meaning"]) == (200, True, meaning)
        assert (out["matches"], out["home_assistant"], out["ends"]) == ([], [], None)
    found = await check(api, "what did you say")
    assert (found["again"], found["tool"], found["home_assistant"]) == (True, None, [])
    assert asked == []


async def test_the_sentences_built_into_home_assistant(api: Api) -> None:
    status, out = await api.call("GET", "/api/admin/sentences/home-assistant/en-GB")
    assert status == 200
    assert ha_sentences.version().startswith(out["release"] + ".")
    assert out["ha_version"]
    assert out["topics"][0]["topic"] == "lights"
    lights = next(i for i in out["intents"] if i["intent"] == "HassLightSet")
    assert any("{brightness}" in s for s in lights["sentences"])
    _, out = await api.call("GET", "/api/admin/sentences/home-assistant/de")
    assert out["topics"] == []
    assert out["intents"]
    _, out = await api.call("GET", "/api/admin/sentences/home-assistant/xx")
    assert out["intents"] == []


def test_home_assistants_own_sentences_match_every_example() -> None:
    data = get_intents("en")
    assert data is not None
    intents = Intents.from_dict(data)
    named = {
        "coffee machine": "switch",
        "front door": "lock",
        "garage door": "cover",
        "film night": "scene",
        "goodnight": "script",
        "vacuum": "vacuum",
        "jobs": "todo",
        "shopping": "todo",
    }
    lists: dict[str, SlotList] = {
        "area": TextSlotList.from_strings(["kitchen", "bedroom"], name="area"),
        "floor": TextSlotList.from_strings(["upstairs"], name="floor"),
        "name": TextSlotList.from_tuples(
            [(n, n, {"domain": domain}) for n, domain in named.items()], name="name"
        ),
    }
    examples = [e for topic in ha_sentences.topics("en") for e in topic.examples]
    assert len(examples) > 30
    for example in examples:
        found = recognize_all(
            example.say, intents, slot_lists=lists, intent_context={"area": "kitchen"}
        )
        assert example.intent in {r.intent.name for r in found}, example.say
