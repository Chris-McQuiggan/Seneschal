"""The shipped cast (design 5.1): the default character, the others offered in the panel, and
portraits in folders and archives."""

from __future__ import annotations

import io
import zipfile

import pytest

from seneschal.api import (
    CountFact,
    DurationFact,
    Fact,
    ListFact,
    NumberFact,
    Outcome,
    RequestContext,
    TextFact,
)
from seneschal.core.characters import (
    PORTRAIT_FILE,
    PORTRAIT_MAX,
    CharacterError,
    portrait_problem,
    read_archive,
    shipped_cast,
)
from seneschal.modules.responder_templates import (
    ResponderTemplatesSettings,
    TemplateResponder,
)
from seneschal.modules.skill_homeassistant.understood import ACTIONS, QUESTIONS
from tests.fakes.host import FakeHost
from tests.test_admin_api import Api

WEBP = b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"\x00" * 8


def test_the_cast() -> None:
    cast = shipped_cast()
    assert sorted(cast) == ["bramblewick", "isabeau", "peregrine", "tumbletoe", "verity"]
    for shipped in cast.values():
        character = shipped.character
        assert character.lore.startswith(f"# {character.name}")
        assert "CC BY 4.0" in character.licence
        assert character.meta.author == "The Seneschal project"
        assert character.description
        assert character.accent
    assert cast["isabeau"].character.voice.name == "en_GB-cori-medium"
    # Each has a voice of its own.
    voices = {(s.character.voice.name, s.character.voice.speaker) for s in cast.values()}
    assert len(voices) == len(cast)


#: The least each action comes with when it is recognised: one of these sets of facts.
_NAMED = {"name": "reading lamp"}
_ROOM_LIGHTS = {"room": "kitchen", "domain": "light"}
_LEAST: dict[str, list[dict[str, str]]] = {
    "other": [{"result": "Brightness set"}],
    "turned_on": [_NAMED, _ROOM_LIGHTS, {"domain": "light"}, {"floor": "x", "domain": "light"}],
    "turned_off": [_NAMED, _ROOM_LIGHTS, {"domain": "light"}, {"floor": "x", "domain": "light"}],
    "opened": [_NAMED, {"device_class": "blinds"}],
    "closed": [_NAMED, {"device_class": "blinds"}],
    "locked": [_NAMED, {}],
    "unlocked": [_NAMED, {}],
    "activated": [_NAMED],
    "pressed": [_NAMED],
    "light_set": [{"brightness": "50"}, {"color": "red"}, {"name": "lamp"}],
    "position_set": [{"position": "50"}],
    "temperature_set": [{"temperature": "20"}],
    "fan_set": [{"speed": "50"}, {"fan_mode": "low"}],
    "list_added": [{"item": "milk"}],
    "list_completed": [{"item": "milk"}],
    "list_removed": [{"item": "milk"}],
    "playing": [{"media": "Clair de Lune"}, {"search": "clair de lune"}],
    "docked": [_NAMED, {}],
    "mowing": [_NAMED],
    "later": [{"duration": "600000"}],
    "timer_started": [{"duration": "600000"}, {"duration": "600000", "name": "pizza"}],
}
_NUMERIC = {"brightness", "position", "temperature", "speed", "volume"}


def _fact(name: str, value: str) -> Fact:
    if name == "duration":
        return DurationFact(ms=int(value))
    return NumberFact(value=value) if name in _NUMERIC else TextFact(value=value)


@pytest.mark.parametrize("character_id", sorted(shipped_cast()))
def test_each_character_words_what_home_assistant_did_and_found(character_id: str) -> None:
    responder = TemplateResponder(FakeHost(), ResponderTemplatesSettings())
    assert responder.load_packs(character_id, shipped_cast()[character_id].packs) == ()
    context = RequestContext(character_id=character_id, language="en", text="x")
    said = "Turned on the lights"
    for action in ACTIONS:
        for least in _LEAST.get(action, [{"volume": "30"} if action == "volume_set" else {}]):
            facts: dict[str, Fact] = {"ha_speech": TextFact(value=said)}
            facts |= {name: _fact(name, value) for name, value in least.items()}
            outcome = Outcome(key=f"core.ha.done.{action}", facts=facts)
            for _ in range(8):
                line = responder.respond(outcome, context)
                assert line, (action, least)
                assert said not in line, (action, least)
                spoken = line.split("] ")[-1]
                assert not spoken[0].islower(), line
    answers: dict[str, dict[str, Fact]] = {
        "temperature": {"temperature": NumberFact(value="21")},
        "yes": {"state": TextFact(value="open")},
        "count": {"count": CountFact(value=3)},
    }
    for question in QUESTIONS:
        said_facts: dict[str, Fact] = {"answer": TextFact(value="No, closed")}
        said_facts |= {"ha_speech": TextFact(value=said), **answers.get(question, {})}
        outcome = Outcome(key=f"core.ha.query_answer.{question}", facts=said_facts)
        for _ in range(4):
            line = responder.respond(outcome, context)
            assert line, question
            assert said not in line, question
    lost: dict[str, Fact] = {
        "ha_speech": TextFact(value=said),
        "unknown": TextFact(value="attic lamp"),
    }
    line = responder.respond(Outcome(key="core.ha.error.no_valid_targets", facts=lost), context)
    assert "ttic lamp" in (line or "")
    # What Home Assistant did without saying which action it was is told as it told it.
    outcome = Outcome(key="core.ha.done", facts={"ha_speech": TextFact(value=said)})
    assert responder.respond(outcome, context) == said


_SAID = "Sorry, something"
_KIND = {"kind": "lights"}
#: What was not done, by its outcome's key after `core.ha.`: the facts it comes with, and what its
#: line has to say.
_NOT_DONE: list[tuple[str, dict[str, str], str]] = [
    ("left_alone", {}, ""),
    ("no_match", {}, ""),
    ("no_match.later", {}, "now"),
    ("no_match.rule", {}, "automation"),
    ("no_match.except", {}, "the ones you do want"),
    ("no_match.amount", {}, "30 percent"),
    ("no_match.several", {}, "at a time"),
    ("no_match.reminder", {}, "timer"),
    ("no_match.question", {}, ""),
    ("no_match.now_only", {}, ""),
    ("error.no_valid_targets", {"unknown": "attic lamp"}, "ttic lamp"),
    ("error.no_valid_targets", {"unknown": "attic lamp", "room": "attic"}, "ttic lamp"),
    ("error.no_valid_targets", {**_KIND, "room": "attic", "ha_speech": _SAID}, "lights"),
    ("error.no_valid_targets", {**_KIND, "floor": "upstairs", "ha_speech": _SAID}, "lights"),
    ("error.no_valid_targets", {"ha_speech": _SAID}, _SAID),
    ("error.not_exposed", {"name": "siren", "ha_speech": _SAID}, "siren"),
    ("error.several", {"name": "lamp", "ha_speech": _SAID}, "lamp"),
    ("error.nothing_found", {"search": "clair de lune", "ha_speech": _SAID}, "clair de lune"),
    ("error.nothing_found", {"ha_speech": _SAID}, ""),
    ("error.no_list", {}, "shopping list"),
    ("error.no_list", {"lists": "Jobs"}, "Jobs"),
    ("error.failed_to_handle", {"ha_speech": ""}, ""),
]


@pytest.mark.parametrize("character_id", sorted(shipped_cast()))
def test_each_character_says_why_nothing_was_done(character_id: str) -> None:
    responder = TemplateResponder(FakeHost(), ResponderTemplatesSettings())
    responder.load_packs(character_id, shipped_cast()[character_id].packs)
    context = RequestContext(character_id=character_id, language="en", text="x")
    for key, facts, has in _NOT_DONE:
        given = {name: _fact(name, value) for name, value in facts.items()}
        if "lists" in facts:
            given["lists"] = ListFact(items=(facts["lists"],))
        outcome = Outcome(key=f"core.ha.{key}", facts=given, severity="warning")
        for _ in range(6):
            line = responder.respond(outcome, context) or ""
            assert has.casefold() in line.casefold(), (key, facts)
            assert line.strip(" .!") != "Done", (key, facts)
            assert has == _SAID or _SAID not in line, (key, facts)
    # "Not any" is Home Assistant's word for it.
    for domain in ("person", "light"):
        facts = {"answer": "Not any", "domain": domain}
        given = {name: _fact(name, value) for name, value in facts.items()}
        line = responder.respond(Outcome(key="core.ha.query_answer.check", facts=given), context)
        assert line
        assert "any" not in line


def test_portraits_are_checked() -> None:
    assert portrait_problem(WEBP) is None
    assert (
        portrait_problem(b"\x89PNG\r\n\x1a\n" + b"\x00" * 8)
        == f"{PORTRAIT_FILE} is not a WebP image."
    )
    assert portrait_problem(b"RIFF") == f"{PORTRAIT_FILE} is not a WebP image."
    assert "larger" in (portrait_problem(WEBP + b"\x00" * PORTRAIT_MAX) or "")


async def test_the_default_character_has_its_portrait(api: Api) -> None:
    status, listed = await api.call("GET", "/api/admin/characters")
    assert status == 200
    [isabeau] = listed
    assert (isabeau["character"]["id"], isabeau["portrait"]) == ("isabeau", True)
    async with api.http.get(f"{api.base}/api/admin/characters/isabeau/portrait", ssl=False) as r:
        assert r.status == 200
        assert r.content_type == "image/webp"
        assert await r.read() == shipped_cast()["isabeau"].portrait
    status, err = await api.call("GET", "/api/admin/characters/nobody/portrait")
    assert (status, err["error"]["code"]) == (404, "not_found")


async def test_adding_the_rest_of_the_cast(api: Api) -> None:
    status, offered = await api.call("GET", "/api/admin/shipped-characters")
    assert status == 200
    assert [o["character"]["id"] for o in offered] == [
        "bramblewick",
        "peregrine",
        "tumbletoe",
        "verity",
    ]
    assert all(o["portrait"] and o["packs"] == ["en"] for o in offered)
    async with api.http.get(
        f"{api.base}/api/admin/shipped-characters/bramblewick/portrait", ssl=False
    ) as r:
        assert r.status == 200
        assert await r.read() == shipped_cast()["bramblewick"].portrait

    status, out = await api.call("POST", "/api/admin/shipped-characters/bramblewick")
    assert status == 201, out
    assert out["character"]["id"] == "bramblewick"
    assert out["character"]["name"] == "Bramblewick"
    assert out["portrait"]
    assert out["character"]["port"] != api.core.known["isabeau"].port
    assert set(api.core.characters.packs("bramblewick")) == {"en"}
    assert api.core.characters.portrait("bramblewick") == shipped_cast()["bramblewick"].portrait
    assert api.core.endpoint("bramblewick") is not None

    status, err = await api.call("POST", "/api/admin/shipped-characters/bramblewick")
    assert (status, err["error"]["code"]) == (409, "exists")
    status, err = await api.call("POST", "/api/admin/shipped-characters/nobody")
    assert (status, err["error"]["code"]) == (404, "not_found")
    status, offered = await api.call("GET", "/api/admin/shipped-characters")
    assert [o["character"]["id"] for o in offered] == ["peregrine", "tumbletoe", "verity"]
    status, err = await api.call("GET", "/api/admin/shipped-characters/nobody/portrait")
    assert status == 404

    # Bramblewick answers in his own words.
    reply = await api.core.conversation.handle(
        api.core.known["bramblewick"],
        "what is two plus two",
        language="en",
        conversation_id=None,
        device_id=None,
        satellite_id=None,
    )
    assert "4" in reply.text or "four" in reply.text


async def test_a_home_command_is_answered_in_the_character_s_words(api: Api) -> None:
    """The first acceptance criterion (design 18), through the core."""
    api.ha.handlers["conversation/process"] = lambda _m: {
        "response": {
            "response_type": "action_done",
            "speech": {"plain": {"speech": "Turned on the lights"}},
            "data": {"success": [{"type": "entity", "name": "Ceiling", "id": "light.k"}]},
        }
    }
    api.ha.handlers["conversation/agent/homeassistant/debug"] = lambda _m: {
        "results": [
            {
                "intent": {"name": "HassTurnOn"},
                "slots": {"area": "kitchen", "domain": "light"},
                "details": {},
                "targets": {"light.k": {"matched": True}},
                "match": True,
                "source": "builtin",
            }
        ]
    }
    reply = await api.core.conversation.handle(
        api.core.known["isabeau"],
        "turn on the kitchen lights",
        language="en",
        conversation_id=None,
        device_id=None,
        satellite_id=None,
    )
    assert reply.outcome_key == "core.ha.done.turned_on"
    assert "itchen" in reply.text
    assert "Turned on" not in reply.text
    assert "[" not in reply.text


async def test_setting_and_removing_a_portrait(api: Api) -> None:
    url = f"{api.base}/api/admin/characters/isabeau/portrait"
    headers = {"Content-Type": "image/webp", "X-CSRF-Token": api.csrf}
    async with api.http.put(url, data=WEBP, headers=headers, ssl=False) as r:
        assert r.status == 204
    assert api.core.characters.portrait("isabeau") == WEBP
    async with api.http.put(url, data=b"GIF89a", headers=headers, ssl=False) as r:
        assert r.status == 422
    async with api.http.put(
        url, data=WEBP, headers={"Content-Type": "image/png", "X-CSRF-Token": api.csrf}, ssl=False
    ) as r:
        assert r.status == 415
    async with api.http.delete(url, headers={"X-CSRF-Token": api.csrf}, ssl=False) as r:
        assert r.status == 204
    assert api.core.characters.portrait("isabeau") is None
    _status, out = await api.call("GET", "/api/admin/characters")
    assert out[0]["portrait"] is False
    audit = [e["action"] for e in (await api.call("GET", "/api/admin/audit"))[1]]
    assert {"character.portrait", "character.portrait_remove"} <= set(audit)


async def test_archives_carry_the_portrait(api: Api) -> None:
    async with api.http.get(f"{api.base}/api/admin/characters/isabeau/export", ssl=False) as r:
        data = await r.read()
    archive = read_archive(data)
    assert archive.portrait == shipped_cast()["isabeau"].portrait

    # Imported as a new character, the portrait comes too.
    async with api.http.post(
        f"{api.base}/api/admin/character-imports?mode=new",
        data=data,
        headers={"Content-Type": "application/zip", "X-CSRF-Token": api.csrf},
        ssl=False,
    ) as r:
        assert r.status == 201
        copy = (await r.json())["character"]
    assert api.core.characters.portrait(copy["id"]) == archive.portrait

    # A portrait that is not WebP stops the import.
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w") as dst:
        for name in src.namelist():
            body = b"not an image" if name == PORTRAIT_FILE else src.read(name)
            dst.writestr(name, body)
    with pytest.raises(CharacterError, match="not a WebP image"):
        read_archive(out.getvalue())
