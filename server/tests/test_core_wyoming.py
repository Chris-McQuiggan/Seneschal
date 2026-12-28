"""The core end to end over Wyoming, as Home Assistant drives a character endpoint (ADR-021 2)."""

import asyncio
import json
import socket
from collections.abc import AsyncIterator
from pathlib import Path

import aiohttp
import pytest
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncTcpClient
from wyoming.event import Event
from wyoming.handle import Handled
from wyoming.info import Describe, Info
from wyoming.tts import Synthesize

from seneschal.api import SpeechChunk, Voice
from seneschal.core import characters
from seneschal.core.app import Core
from seneschal.core.capture import CaptureSettings
from seneschal.core.characters import Character, CharacterStore
from seneschal.core.config import CoreConfig, CoreSettings, Seed
from seneschal.core.conversation import Reply
from seneschal.core.identity import Utterance
from seneschal.core.ledger import KEEP_S, MISSES
from seneschal.transports.character_endpoint import (
    CharacterEndpoint,
    _Connection,  # pyright: ignore[reportPrivateUsage]
    chime,
    parse_networks,
)
from tests.fakes.home_assistant import TOKEN, FakeHomeAssistant
from tests.fakes.wyoming_servers import FakeStt, FakeTts, tone
from tests.ports import free_port


class Env:
    def __init__(self, core: Core, ha: FakeHomeAssistant, stt: FakeStt, tts: FakeTts) -> None:
        self.core = core
        self.ha = ha
        self.stt = stt
        self.tts = tts

    @property
    def port(self) -> int:
        return self.core.endpoints[0].port


@pytest.fixture
async def env(tmp_path: Path) -> AsyncIterator[Env]:
    ha = FakeHomeAssistant()
    await ha.start()
    ha.handlers["conversation/process"] = lambda msg: {
        "response": {
            "response_type": "action_done",
            "speech": {"plain": {"speech": f"HA did: {msg['text']}"}},
            "data": {"success": [{"name": "Kitchen light"}], "failed": []},
        },
        "conversation_id": msg["conversation_id"],
    }
    ha.handlers["get_config"] = lambda _msg: {"time_zone": "Europe/London", "latitude": -33.9}
    ha.handlers["config/area_registry/list"] = lambda _msg: [
        {"area_id": "kitchen", "name": "Kitchen", "floor_id": "ground"}
    ]
    ha.handlers["config/floor_registry/list"] = lambda _msg: [
        {"floor_id": "ground", "name": "Ground floor"}
    ]
    ha.handlers["config/device_registry/list"] = lambda _msg: [
        {"id": "dev-kitchen", "area_id": "kitchen"}
    ]
    ha.handlers["config/entity_registry/list_for_display"] = lambda _msg: {"entities": []}
    ha.handlers["subscribe_events"] = lambda _msg: None
    stt = await FakeStt(transcript="turn on the kitchen light").start()
    tts = await FakeTts(voices=("en_GB-test-medium",)).start()
    CharacterStore(tmp_path / "characters").save(
        Character(
            id="alpha",
            name="Alpha",
            port=free_port(),
            voice=Voice(name="en_GB-test-medium"),
        )
    )
    packs = tmp_path / "characters" / "alpha" / "packs"
    packs.mkdir()
    (packs / "en.json").write_text(
        json.dumps(
            {
                "core.ha.no_match": [{"say": "[puzzled] Alpha did not follow, I'm afraid."}],
                "core.clock.day": [
                    {"when": "context.room == 'kitchen'", "say": "Kitchen {date:day}."}
                ],
            }
        ),
        encoding="utf-8",
    )
    config = CoreConfig(
        data_dir=tmp_path,
        http_host="127.0.0.1",
        http_port=free_port(),
        key_file=tmp_path / "keys" / "seneschal.key",
        seed=Seed(
            ha_url=ha.url,
            ha_token=TOKEN,
            stt_servers=(stt.uri,),
            tts_servers=(tts.uri,),
            announce=False,
        ),
    )
    core = Core(config)
    await core.start()
    assert await core.ha.wait_connected(5)
    yield Env(core, ha, stt, tts)
    await core.stop()
    await stt.close()
    await tts.close()
    await ha.close()


async def exchange(port: int, *events: Event) -> list[Event]:
    client = AsyncTcpClient("127.0.0.1", port)
    await client.connect()
    for e in events:
        await client.write_event(e)
    out: list[Event] = []
    while True:
        e = await client.read_event()
        if e is None:
            break
        out.append(e)
        if AudioStop.is_type(e.type) or Transcript.is_type(e.type) or Handled.is_type(e.type):
            break
        if Info.is_type(e.type):
            break
    await client.disconnect()
    return out


def last_sent(env: Env, type_: str) -> dict[str, object]:
    """The last message of a type sent to Home Assistant; background work sends others."""
    return [m for m in env.ha.received if m["type"] == type_][-1]


async def test_describe_names_the_character(env: Env) -> None:
    [info_event] = await exchange(env.port, Describe().event())
    info = Info.from_event(info_event)
    assert info.asr[0].name == "Seneschal - Alpha"
    assert info.handle[0].models[0].name == "alpha"
    assert info.tts[0].voices[0].name == "alpha"


async def test_pipeline_sequence(env: Env) -> None:
    audio = tone(300)
    chunks = [
        AudioChunk(rate=16000, width=2, channels=1, audio=audio[i : i + 1024]).event()
        for i in range(0, len(audio), 1024)
    ]
    out = await exchange(
        env.port,
        Transcribe(language="en").event(),
        AudioStart(rate=16000, width=2, channels=1).event(),
        *chunks,
        AudioStop().event(),
    )
    transcript = Transcript.from_event(out[-1]).text
    assert transcript == "turn on the kitchen light"
    assert env.stt.audio_bytes == len(audio)
    # The audio is one trace: listening, with speech-to-text inside it (ADR-022).
    await env.core.tracing.flush()
    listen = next(t for t in await env.core.tracing.recent() if t.name == "listen")
    assert listen.character == "alpha"
    assert not listen.captured  # off unless the administrator turns it on
    assert await env.core.captures.traces() == set()
    names = [(s.name, s.parent_id) for s in await env.core.tracing.spans(listen.trace_id)]
    root = (await env.core.tracing.spans(listen.trace_id))[0].span_id
    assert names == [("listen", None), ("stt", root)]

    conv = Transcript(text=transcript, language="en").event()
    assert conv.data is not None
    conv.data["context"] = {
        "conversation_id": "01KXYZULID",
        "device_id": "dev-kitchen",
        "satellite_id": "assist_satellite.kitchen",
    }
    [handled_event] = await exchange(env.port, conv)
    handled = Handled.from_event(handled_event)
    assert handled.text == "HA did: turn on the kitchen light"
    assert handled.continue_conversation is False
    sent = last_sent(env, "conversation/process")
    assert sent["device_id"] == "dev-kitchen"
    assert str(sent["conversation_id"]).startswith("seneschal-alpha-")

    speech = await exchange(env.port, Synthesize(text=handled.text).event())
    assert AudioStart.is_type(speech[0].type)
    assert AudioStop.is_type(speech[-1].type)
    assert env.tts.texts[-1] == handled.text


async def test_transcripts_home_assistant_keeps_are_noticed_without_speaker_id(env: Env) -> None:
    now = [0.0]
    env.core.identity.ledger._clock = lambda: now[0]  # pyright: ignore[reportPrivateUsage]
    component = f"character.{env.core.endpoints[0].character.id}"
    listen = (
        Transcribe(language="en").event(),
        AudioStart(rate=16000, width=2, channels=1).event(),
        AudioChunk(rate=16000, width=2, channels=1, audio=tone(100)).event(),
        AudioStop().event(),
    )

    def missed() -> bool:
        return "never reached" in (env.core.health().components[component].reason or "")

    for _ in range(MISSES):
        assert not missed()
        [heard] = await exchange(env.port, *listen)
        now[0] += KEEP_S + 1  # no conversation request came for it
    assert missed()
    [heard] = await exchange(env.port, *listen)
    await exchange(env.port, Transcript(text=Transcript.from_event(heard).text).event())
    assert not missed()


async def test_a_run_home_assistant_hangs_up_on_is_not_a_missed_transcript(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    heard = asyncio.Event()
    hung_up = asyncio.Event()

    async def finish(_connection: _Connection) -> str:
        heard.set()
        await hung_up.wait()
        return "turn on the kitchen light"

    monkeypatch.setattr(_Connection, "_finish_stt", finish)
    aborted = asyncio.Event()
    abort = Utterance.abort

    async def noted(utterance: Utterance) -> None:
        await abort(utterance)
        aborted.set()

    monkeypatch.setattr(Utterance, "abort", noted)
    client = AsyncTcpClient("127.0.0.1", env.port)
    await client.connect()
    await client.write_event(AudioStart(rate=16000, width=2, channels=1).event())
    await client.write_event(AudioChunk(rate=16000, width=2, channels=1, audio=tone(50)).event())
    await client.write_event(AudioStop().event())
    await asyncio.wait_for(heard.wait(), 5)
    await client.disconnect()
    await asyncio.sleep(0.1)  # for the endpoint to see it
    hung_up.set()
    await asyncio.wait_for(aborted.wait(), 5)
    assert len(env.core.identity.ledger) == 0


async def test_tts_down_plays_the_fallback_line(env: Env) -> None:
    character = env.core.endpoints[0].character
    for _ in range(100):
        if env.core.fallback.audio(character) is not None:
            break
        await asyncio.sleep(0.02)
    rendered = env.core.fallback.audio(character)
    assert rendered is not None
    assert "Sorry, I've lost my voice for a moment." in env.tts.texts
    assert (env.core.config.data_dir / "characters" / "alpha" / "fallback.wav").exists()
    await env.tts.close()
    speech = await exchange(env.port, Synthesize(text="Anything.").event())
    audio = b"".join(AudioChunk.from_event(e).audio for e in speech if AudioChunk.is_type(e.type))
    assert audio == rendered[1]
    assert audio != chime()


async def test_a_character_whose_voice_no_server_has_is_still_heard(env: Env) -> None:
    character = env.core.endpoints[0].character
    draft = characters.CharacterDraft.model_validate(
        {**character.model_dump(exclude={"id", "port"}), "voice": Voice(name="en_GB-gone-low")}
    )
    await env.core.update_character("alpha", draft, "test")
    speech = await exchange(env.port, Synthesize(text="The door is open.").event())
    audio = b"".join(AudioChunk.from_event(e).audio for e in speech if AudioChunk.is_type(e.type))
    assert audio != chime()
    said = list(zip(env.tts.texts, env.tts.asked, strict=True))
    assert ("The door is open.", "en_GB-test-medium") in said
    # The panel's preview tests the voice it was given, so nothing stands in for it.
    with pytest.raises(characters.CharacterError):
        await env.core.preview("Hello.", Voice(name="en_GB-gone-low"), "en")


async def test_tts_down_before_a_line_plays_the_chime(env: Env) -> None:
    character = env.core.endpoints[0].character
    # The line is rendered in the background at start; let that finish, or it could land after
    # the pop below and be played instead of the chime.
    for _ in range(100):
        if env.core.fallback.audio(character) is not None:
            break
        await asyncio.sleep(0.02)
    assert env.core.fallback.audio(character) is not None
    env.core.fallback._audio.pop(character.id, None)  # pyright: ignore[reportPrivateUsage]
    await env.tts.close()
    speech = await exchange(env.port, Synthesize(text="Anything.").event())
    audio = b"".join(AudioChunk.from_event(e).audio for e in speech if AudioChunk.is_type(e.type))
    assert audio == chime()


async def test_stt_down_returns_empty_transcript(env: Env) -> None:
    stt = env.stt.uri.removeprefix("tcp://")
    await env.stt.close()
    out = await exchange(
        env.port,
        Transcribe(language="en").event(),
        AudioStart(rate=16000, width=2, channels=1).event(),
        AudioChunk(rate=16000, width=2, channels=1, audio=tone(50)).event(),
        AudioStop().event(),
    )
    assert Transcript.from_event(out[-1]).text == ""
    # Each upstream server's availability is a metric (ADR-022 point 2).
    text = env.core.metrics.exposition().decode()
    tts = env.tts.uri.removeprefix("tcp://")
    assert f'seneschal_upstream_up{{module="core.stt.wyoming",server="tcp://{stt}"}} 0.0' in text
    assert f'seneschal_upstream_up{{module="core.tts.wyoming",server="tcp://{tts}"}} 1.0' in text


async def test_ha_down_reply_says_so(env: Env) -> None:
    await env.core.ha.stop()
    conv = Transcript(text="turn on the light", language="en").event()
    [handled_event] = await exchange(env.port, conv)
    assert Handled.from_event(handled_event).text == "Sorry, I can't reach the house right now."


async def test_health_summary_and_healthz(env: Env) -> None:
    summary = env.core.health()
    assert summary.status == "ok", summary
    assert summary.components["character.alpha"].state == "ok"
    async with aiohttp.ClientSession() as s:
        r = await s.get(f"https://127.0.0.1:{env.core.config.http_port}/healthz", ssl=False)
        assert r.status == 200


async def no_conversation(
    character: Character,
    text: str,
    *,
    language: str | None,
    conversation_id: str | None,
    device_id: str | None,
    satellite_id: str | None,
) -> Reply:
    raise AssertionError("not called")


def no_speech(_text: str, _character: Character) -> AsyncIterator[SpeechChunk]:
    raise AssertionError("not called")


def test_endpoint_allow_list() -> None:
    ep = CharacterEndpoint(
        Character(id="a", name="A", port=10700),
        allowed=parse_networks(["192.0.2.10", "198.51.100.0/24"]),
        stt=lambda: None,
        conversation=no_conversation,
        speech=no_speech,
    )
    assert ep.allowed(("192.0.2.10", 1234))
    assert ep.allowed(("::ffff:198.51.100.7", 1234, 0, 0))
    assert not ep.allowed(("192.0.2.11", 1234))
    assert not ep.allowed(None)
    closed = CharacterEndpoint(
        Character(id="b", name="B", port=10701),
        allowed=(),
        stt=lambda: None,
        conversation=no_conversation,
        speech=no_speech,
    )
    assert not closed.allowed(("127.0.0.1", 1))


async def test_home_assistant_keeps_listening_only_after_a_question(env: Env) -> None:
    async def listens(text: str) -> bool | None:
        said = Transcript(text=text, language="en").event()
        assert said.data is not None
        said.data["context"] = {"conversation_id": "typed"}
        [handled] = await exchange(env.port, said)
        return Handled.from_event(handled).continue_conversation

    assert await listens("set a timer for five minutes") is True  # which room?
    assert await listens("what time is it") is False


async def test_pack_line_without_cues(env: Env) -> None:
    env.ha.handlers["conversation/process"] = lambda msg: {
        "response": {
            "response_type": "error",
            "speech": {"plain": {"speech": "Sorry, I couldn't understand that"}},
            "data": {"code": "no_intent_match"},
        },
        "conversation_id": msg["conversation_id"],
    }
    [handled_event] = await exchange(env.port, Transcript(text="flibble", language="en").event())
    assert Handled.from_event(handled_event).text == "Alpha did not follow, I'm afraid."


async def test_learns_home_assistants_time_zone(env: Env) -> None:
    for _ in range(50):
        if env.core.conversation.timezone != "UTC":
            break
        await asyncio.sleep(0.02)
    assert env.core.conversation.timezone == "Europe/London"
    # The home's latitude gives the hemisphere for the seasons.
    assert env.core.latitude == -33.9
    # Both are read again on the next connection.
    env.ha.handlers["get_config"] = lambda _msg: {"time_zone": "Asia/Tokyo", "latitude": 35.7}
    await env.ha.drop_connections()
    for _ in range(250):
        if env.core.latitude == 35.7:
            break
        await asyncio.sleep(0.02)
    assert env.core.conversation.timezone == "Asia/Tokyo"


async def test_home_assistants_address_is_looked_up_again(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its name may not resolve when the core starts, such as after a power cut."""
    core, [endpoint] = env.core, env.core.endpoints
    core.core_settings = CoreSettings(ha_url="http://ha.example:8123")
    found: list[str] = []

    def look_up(host: str, _port: object) -> list[tuple[object, ...]]:
        assert host == "ha.example"
        if not found:
            raise OSError
        return [(None, None, None, "", (address, 0)) for address in found]

    monkeypatch.setattr(socket, "getaddrinfo", look_up)
    await core._refresh_allowed()  # pyright: ignore[reportPrivateUsage]
    assert not endpoint.allowed(("192.0.2.7", 1))
    found.append("192.0.2.7")
    await core._refresh_allowed()  # pyright: ignore[reportPrivateUsage]
    assert endpoint.allowed(("192.0.2.7", 1))
    found.clear()  # a failed look-up later does not shut it out
    await core._refresh_allowed()  # pyright: ignore[reportPrivateUsage]
    assert endpoint.allowed(("192.0.2.7", 1))


async def test_template_sentence_runs_the_tool_not_home_assistant(env: Env) -> None:
    before = len([m for m in env.ha.received if m["type"] == "conversation/process"])
    [handled_event] = await exchange(
        env.port, Transcript(text="What day is it today?", language="en").event()
    )
    text = Handled.from_event(handled_event).text or ""
    assert text.startswith("It's ")
    assert text.endswith("day.")
    after = len([m for m in env.ha.received if m["type"] == "conversation/process"])
    assert after == before


async def test_declined_wildcard_match_goes_to_home_assistant(env: Env) -> None:
    text = "What's the temperature in the kitchen?"
    [handled_event] = await exchange(env.port, Transcript(text=text, language="en").event())
    assert Handled.from_event(handled_event).text == f"HA did: {text}"
    assert last_sent(env, "conversation/process")["text"] == text


async def test_sum_is_answered_by_seneschal(env: Env) -> None:
    before = len(env.ha.received)
    [handled_event] = await exchange(
        env.port, Transcript(text="What's 12 times 7?", language="en").event()
    )
    assert Handled.from_event(handled_event).text == "That's 84."
    assert not [m for m in env.ha.received[before:] if m["type"] == "conversation/process"]


async def test_room_comes_from_the_requesting_device(env: Env) -> None:
    for _ in range(100):
        if env.core.rooms.health().state == "ok":
            break
        await asyncio.sleep(0.02)
    assert env.core.rooms.health().state == "ok"
    conv = Transcript(text="what day is it", language="en").event()
    assert conv.data is not None
    conv.data["context"] = {"device_id": "dev-kitchen"}
    [handled_event] = await exchange(env.port, conv)
    text = Handled.from_event(handled_event).text or ""
    assert text.startswith("Kitchen ")
    elsewhere = Transcript(text="what day is it", language="en").event()
    [other] = await exchange(env.port, elsewhere)
    assert (Handled.from_event(other).text or "").startswith("It's ")


async def test_debug_capture_keeps_a_spoken_request_beside_its_trace(env: Env) -> None:
    env.core.captures.settings = CaptureSettings(enabled=True)
    audio = tone(200)
    await exchange(
        env.port,
        Transcribe(language="en").event(),
        AudioStart(rate=16000, width=2, channels=1).event(),
        AudioChunk(rate=16000, width=2, channels=1, audio=audio).event(),
        AudioStop().event(),
    )
    captured: set[str] = set()
    for _ in range(200):  # kept in the background
        captured = await env.core.captures.traces()
        if captured:
            break
        await asyncio.sleep(0.02)
    await env.core.tracing.flush()
    listen = next(t for t in await env.core.tracing.recent() if t.name == "listen")
    assert captured == {listen.trace_id}
    found = await env.core.captures.get(listen.trace_id)
    assert found is not None
    assert found.text == "turn on the kitchen light"
    assert found.audio_ms == len(audio) * 1000 // 32000
    wav = await env.core.captures.audio(listen.trace_id)
    assert wav is not None
    assert wav.endswith(audio)
