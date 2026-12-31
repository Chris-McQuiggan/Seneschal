"""core.skill.chat: small talk, after Home Assistant (module document)."""

from __future__ import annotations

import io
import json
import zipfile
from importlib import resources
from typing import Any

import pytest
from pydantic import ValidationError

from seneschal.api import DECLINED, PersonRef, RequestContext
from seneschal.core.characters import shipped_cast
from seneschal.core.conversation import Reply
from seneschal.core.ending import without_name
from seneschal.modules.intent_templates import IntentTemplatesSettings, TemplateIntents
from seneschal.modules.responder_templates import ResponderTemplatesSettings, TemplateResponder
from seneschal.modules.skill_chat import KINDS, ChatSettings, ChatSkill
from tests.fakes.host import FakeHost
from tests.test_admin_api import Api

SETTINGS = "/api/admin/modules/core.skill.chat/settings"
FAIREST = {
    "id": "fairest",
    "language": "en",
    "says": ["Who's the fairest of them all?"],
    "replies": ["You are, {person}. I checked.", "You are. I checked."],
}
CTX = RequestContext(character_id="isabeau", language="en", text="")

SAID: list[tuple[str, list[str]]] = [
    ("hello", ["hello", "hi", "hey there", "I'm home"]),
    ("good_morning", ["good morning", "morning"]),
    ("good_afternoon", ["good afternoon", "afternoon"]),
    ("good_evening", ["good evening", "evening"]),
    (
        "how_are_you",
        [
            "How are you?",
            "how's it going?",
            "are you all right?",
            "how was your day?",
            "How are you today?",
        ],
    ),
    ("thanks", ["thank you", "thanks", "cheers", "much appreciated", "oh, thank you so much"]),
    ("goodbye", ["goodbye", "bye", "see you later", "I'm off out", "have a good day"]),
    ("good_night", ["good night", "sleep well", "I'm going to bed", "goodnight everyone"]),
    (
        "who",
        [
            "who are you?",
            "what's your name?",
            "tell me about yourself",
            "what do you do?",
            "what are you called",
        ],
    ),
    ("who_am_i", ["who am I?", "what's my name?", "do you know who I am?", "do you recognise me?"]),
    ("help", ["what can you do?", "help", "what can I ask you?", "how can you help?"]),
    ("real", ["are you real?", "are you human?", "are you a robot?", "are you an AI?"]),
    ("joke", ["tell me a joke", "make me laugh", "say something funny", "tell me another joke"]),
    ("praise", ["well done", "good job", "you're the best", "nice one", "that's perfect"]),
    ("sorry", ["sorry", "my mistake", "I didn't mean that"]),
    ("fond", ["I love you", "I like you", "I missed you"]),
    ("wishes", ["merry christmas", "happy new year", "happy birthday"]),
    ("age", ["how old are you?", "when is your birthday?"]),
    ("maker", ["who made you?", "who do you work for?"]),
    ("home", ["where do you live?", "where are you from?"]),
    (
        "favourite",
        ["What's your favourite colour?", "what do you like?", "what's your favourite food?"],
    ),
    ("doing", ["what are you doing?", "are you busy?", "what are you up to?"]),
    ("sleep", ["do you sleep?", "are you awake?", "did you sleep well?"]),
    ("there", ["are you there?", "can you hear me?", "testing"]),
    ("bored", ["I'm bored", "entertain me", "what should I do?"]),
    ("tired", ["I'm tired", "I'm exhausted", "it's been a long day"]),
    ("sad", ["I'm sad", "I've had a bad day", "I'm lonely"]),
    ("song", ["sing me a song", "can you sing?", "tell me a poem"]),
    ("grumble", ["you're useless", "you're annoying", "I don't like you"]),
]


def chat(*own: dict[str, Any]) -> ChatSkill:
    return ChatSkill(FakeHost(), ChatSettings.model_validate({"own": own}))


# The sentences.


@pytest.fixture(scope="module")
def recognizer() -> TemplateIntents:
    file = resources.files("seneschal.modules.skill_chat") / "sentences" / "en.json"
    r = TemplateIntents(FakeHost(), IntentTemplatesSettings())
    tools = {t.id: t for t in ChatSkill.manifest().tools}
    assert r.load_sentences({"chat": {"en": file.read_text(encoding="utf-8")}}, tools) == ()
    return r


@pytest.mark.parametrize(("kind", "said"), SAID)
def test_each_kind_is_heard(recognizer: TemplateIntents, kind: str, said: list[str]) -> None:
    for text in said:
        match, *_ = recognizer.recognize_last(text, CTX)
        assert match.tool_id == f"core.chat.{kind}", text
        assert not recognizer.recognize(text, CTX)  # only ever a last resort


@pytest.mark.parametrize("said", ["tell me another one", "another", "one more please"])
async def test_another_one_is_for_what_was_just_told(
    recognizer: TemplateIntents, said: str
) -> None:
    async def after(key: str | None) -> str:
        context = CTX.model_copy(update={"text": said, "after": key})
        (match,) = recognizer.recognize(said, context)
        return (await chat().run(match.tool_id, match.arguments, context)).key

    assert await after("core.chat.joke") == "core.chat.joke"
    assert await after("core.chat.song") == "core.chat.song"
    assert await after("core.clock.time") == DECLINED
    assert await after(None) == DECLINED


def test_every_kind_has_an_example() -> None:
    assert [k for k, _ in SAID] == list(KINDS)


@pytest.mark.parametrize("said", ["turn on the lights", "play some music", "open the door"])
def test_requests_are_not_small_talk(recognizer: TemplateIntents, said: str) -> None:
    assert not recognizer.recognize_last(said, CTX)


@pytest.mark.parametrize(
    ("said", "rest"),
    [
        ("Good morning, Isabeau.", "Good morning"),
        ("Isabeau, thank you", "thank you"),
        ("hey isabeau good night", "good night"),
        ("Isabeau", "Isabeau"),
        ("Isabeau's lamp", "Isabeau's lamp"),
        ("thanks", "thanks"),
    ],
)
def test_the_characters_name_is_left_out(said: str, rest: str) -> None:
    assert without_name(said, "Isabeau") == rest
    assert without_name(said, "") == said


# The lines.


@pytest.mark.parametrize("character_id", sorted(shipped_cast()))
@pytest.mark.parametrize("event", [None, "christmas_feast"])
async def test_each_character_answers_every_kind(character_id: str, event: str | None) -> None:
    responder = TemplateResponder(FakeHost(), ResponderTemplatesSettings())
    pack = shipped_cast()[character_id].packs
    assert responder.load_packs(character_id, pack) == ()
    lines = json.loads(pack["en"])
    character = shipped_cast()[character_id].character
    context = CTX.model_copy(
        update={"character_id": character_id, "character_name": character.name}
    )
    for kind in KINDS:
        written = [v["say"] for v in lines[f"core.chat.{kind}"]]
        count = max(len(say) for say in written)
        assert count >= (10 if kind == "joke" else 3), kind
        outcome = await chat().run(f"core.chat.{kind}", {}, context)
        assert responder.respond(outcome, context), kind
    unknown = [v["say"] for v in lines["core.chat.who_am_i.unknown"]]
    assert max(len(say) for say in unknown) >= 3
    sam = context.model_copy(update={"person": PersonRef(id="p1", name="Sam", source="voice")})
    outcome = await chat().run("core.chat.who_am_i", {}, context)
    assert outcome.key == "core.chat.who_am_i.unknown"
    outcome = await chat().run("core.chat.who_am_i", {}, sam)
    assert "Sam" in (responder.respond(outcome, sam) or "")
    who = {
        responder.respond(await chat().run("core.chat.who", {}, context), context) for _ in range(9)
    }
    assert all(line and character.name in line for line in who)


def test_sadness_is_no_joke_and_nobody_claims_to_be_a_person() -> None:
    for shipped in shipped_cast().values():
        lines = json.loads(shipped.packs["en"])
        for line in (s for v in lines["core.chat.sad"] for s in v["say"]):
            assert "[smile]" not in line
            assert "sorry" in line or "glad you" in line, line
        for line in (s for v in lines["core.chat.real"] for s in v["say"]):
            assert any(w in line.lower() for w in ("construct", "not a", "no person", "no, i")) or (
                "not a human" in line
            ), line


# The administrator's own.


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({"says": ["who [is] it"]}, "brackets"),
        ({"says": ["?!"]}, "no words"),
        ({"says": ["hello you", "Hello, you!"]}, "already there"),
        ({"replies": ["You, {persn}.", "You."]}, "{persn} is not known"),
        ({"replies": ["You, {person"]}, "not closed"),
        ({"replies": ["You, {person:loud}.", "You."]}, "no format"),
        ({"replies": [" "]}, "empty"),
        ({"replies": ["You, {person}."]}, "without a name"),
        ({"id": "Not An ID"}, "pattern"),
    ],
)
def test_own_small_talk_that_cannot_be_used(change: dict[str, Any], says: str) -> None:
    with pytest.raises(ValidationError, match=says.replace("{", r"\{")):
        ChatSettings.model_validate({"own": [{**FAIREST, **change}]})


def test_two_entries_cannot_share_a_sentence_or_an_id() -> None:
    other = {**FAIREST, "id": "other", "says": ["whos the fairest of them all"]}
    with pytest.raises(ValidationError, match="already there, in “Who's the fairest"):
        ChatSettings.model_validate({"own": [FAIREST, other]})
    ChatSettings.model_validate({"own": [FAIREST, {**other, "language": "de"}]})
    with pytest.raises(ValidationError, match="have the ID"):
        ChatSettings.model_validate({"own": [FAIREST, {**FAIREST, "says": ["x"]}]})


async def test_own_small_talk_replaces_a_kind() -> None:
    skill = chat(FAIREST, {**FAIREST, "id": "hi", "says": ["hello"], "language": "en-GB"})
    heard = CTX.model_copy(update={"text": "Hello!", "language": "en-GB"})
    assert (await skill.run("core.chat.hello", {}, heard)).key == "core.chat.own.hi"
    assert (await skill.run("core.chat.hello", {}, CTX)).key == "core.chat.hello"
    assert (
        await skill.run("core.chat.own", {"entry": "fairest"}, CTX)
    ).key == "core.chat.own.fairest"
    assert (await skill.run("core.chat.own", {"entry": "gone"}, CTX)).key == DECLINED
    assert (await skill.run("core.chat.nothing", {}, CTX)).key == DECLINED
    assert skill.health().state == "ok"
    assert "name" not in (await skill.run("core.chat.who", {}, CTX)).facts
    assert chat().runtime_sentences() == {}


# Through the core.


@pytest.fixture
async def home(api: Api) -> Api:
    """Home Assistant understands only "good night", which starts an automation of its own."""

    def answer(msg: dict[str, Any]) -> dict[str, Any]:
        if msg["text"] == "good night":
            response: dict[str, Any] = {
                "response_type": "action_done",
                "speech": {"plain": {"speech": "Locked up."}},
            }
        else:
            response = {
                "response_type": "error",
                "data": {"code": "no_intent_match"},
                "speech": {"plain": {"speech": "Sorry"}},
            }
        return {"response": response, "conversation_id": msg["conversation_id"]}

    api.ha.handlers["conversation/process"] = answer
    return api


async def say(api: Api, text: str, character: str = "isabeau") -> Reply:
    return await api.core.conversation.handle(
        api.core.known[character],
        text,
        language="en",
        conversation_id="c1",
        device_id=None,
        satellite_id=None,
    )


async def test_small_talk_comes_after_home_assistant(home: Api) -> None:
    reply = await say(home, "Thank you, Isabeau!")
    assert reply.outcome_key == "core.chat.thanks"
    assert reply.text
    asked = [m["text"] for m in home.ha.received if m["type"] == "conversation/process"]
    assert asked == ["Thank you"]
    assert (await say(home, "good night")).text == "Locked up."
    assert (await say(home, "gibberish")).outcome_key == "core.ha.no_match"
    # A sentence of the administrator's, and a phrase that means one.
    status, _ = await home.call(
        "PUT",
        "/api/admin/sentences/core.chat.thanks/en",
        {"sentences": ["ta very much"]},
    )
    assert status == 200
    assert (await say(home, "ta very much")).outcome_key == "core.chat.thanks"
    phrases = {"phrases": [{"says": ["nice one mate"], "means": "thank you"}]}
    await home.call("PUT", "/api/admin/phrases", phrases)
    assert (await say(home, "nice one mate")).outcome_key == "core.chat.thanks"


async def test_small_talk_that_home_assistant_is_not_asked_about(home: Api) -> None:
    """Its looser matching could make something of a question or a statement."""
    for said, tool in (
        ("who are you", "core.chat.who"),
        ("do you ever sleep", "core.chat.sleep"),
    ):
        assert (await say(home, said)).outcome_key == tool, said
    assert "conversation/process" not in {m["type"] for m in home.ha.received}
    assert (await say(home, "do you know the king")).outcome_key == "core.ha.no_match.question"


async def test_small_talk_without_home_assistant(home: Api) -> None:
    await home.call(
        "PUT", "/api/admin/modules/core.skill.homeassistant/enabled", {"enabled": False}
    )
    assert (await say(home, "hello")).outcome_key == "core.chat.hello"
    assert (await say(home, "turn on the lamp")).outcome_key == "core.ha.unavailable"


async def test_a_character_that_may_not_chat_gives_the_usual_reply(home: Api) -> None:
    character = home.core.known["isabeau"]
    denied = character.permissions.model_copy(update={"denied_skills": ("core.skill.chat",)})
    home.core.known["isabeau"] = character.model_copy(update={"permissions": denied})
    assert (await say(home, "hello")).outcome_key == "core.ha.no_match"


async def test_own_small_talk_from_the_panel(home: Api) -> None:
    status, out = await home.call("PUT", SETTINGS, {"value": {"own": [FAIREST]}})
    assert status == 200, out
    for said in ("Who's the fairest of them all?", "whos the fairest of them all, Isabeau"):
        reply = await say(home, said)
        assert (reply.outcome_key, reply.text) == ("core.chat.own.fairest", "You are. I checked.")
    keys = {e.key: e for e in home.core.outcome_catalogue()}
    assert "fairest" in keys["core.chat.own.fairest"].description
    # A character's own reply comes first; its archive leaves the entry's out.
    text = json.dumps(
        {"core.chat.own.fairest": [{"say": "I am."}], "core.ha.done": [{"say": "Yes."}]}
    )
    status, out = await home.call("PUT", "/api/admin/characters/isabeau/packs/en", {"text": text})
    assert status == 200, out
    assert (await say(home, "who's the fairest of them all")).text == "I am."
    archive = await home.core.export_character("isabeau", "test")
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        assert list(json.loads(z.read("packs/en.json"))) == ["core.ha.done"]
    status, out = await home.call("PUT", SETTINGS, {"value": {"own": []}})
    assert status == 200, out
    reply = await say(home, "who's the fairest of them all")
    assert reply.outcome_key == "core.ha.no_match.question"


async def test_a_reply_uses_the_speakers_name() -> None:
    responder = TemplateResponder(FakeHost(), ResponderTemplatesSettings())
    skill = chat({**FAIREST, "replies": ["You are, {person}.", "You."]})
    assert responder.load_shared_packs(skill.shared_packs()) == ()
    outcome = await skill.run("core.chat.own", {"entry": "fairest"}, CTX)
    sam = CTX.model_copy(update={"person": PersonRef(id="p1", name="Sam", source="claimed")})
    assert {responder.respond(outcome, sam) for _ in range(20)} == {"You are, Sam.", "You."}
    assert responder.respond(outcome, CTX) == "You."
    assert responder.load_shared_packs({"en": "["}) != ()


async def test_trying_a_request_says_what_small_talk_answers(home: Api) -> None:
    status, out = await home.call(
        "POST", "/api/admin/sentences/try", {"text": "good night, Isabeau", "locale": "en"}
    )
    assert status == 200
    assert (out["last_resort"], out["matches"]) == ("core.chat.good_night", [])
    _, out = await home.call("POST", "/api/admin/phrases/check", {"means": "thank you"})
    assert (out["tool"], out["last_resort"]) == (None, "core.chat.thanks")
    _, out = await home.call("POST", "/api/admin/phrases/check", {"means": "turn on the lamp"})
    assert out["last_resort"] is None
