import asyncio
import struct
from collections.abc import Callable

import pytest
from wyoming.error import Error

from seneschal.api import AudioFormat, ReadyVoice, SpeechUnavailable, Voice
from seneschal.modules import tts_wyoming
from seneschal.modules.stt_wyoming import (
    TranscriptionUnavailable,
    WyomingStt,
    WyomingSttSettings,
    parse_server,
)
from seneschal.modules.tts_wyoming import WyomingTts, WyomingTtsSettings, scale_volume
from tests.fakes.host import FakeHost
from tests.fakes.wyoming_servers import FakeStt, FakeTts, tone

FMT = AudioFormat(rate=16000, width=2, channels=1)


async def transcribe(stt: WyomingStt, audio: bytes) -> str:
    session = await stt.open_session("en")
    for i in range(0, len(audio), 640):
        await session.feed(audio[i : i + 640], FMT)
    return await session.finish()


def test_parse_server() -> None:
    assert parse_server("tcp://stt.example:10300") == ("stt.example", 10300)
    with pytest.raises(ValueError, match="tcp"):
        parse_server("http://stt.example")


async def test_stt_first_server_transcribes() -> None:
    a = await FakeStt(transcript="hello there").start()
    stt = WyomingStt(FakeHost(), WyomingSttSettings(servers=(a.uri,)))
    await stt.start()
    audio = tone(300)
    assert await transcribe(stt, audio) == "hello there"
    assert a.audio_bytes == len(audio)
    assert stt.health().state == "ok"
    await a.close()


async def test_stt_fails_over_with_the_whole_utterance() -> None:
    bad = await FakeStt(fail=True).start()
    good = await FakeStt(transcript="from the second").start()
    stt = WyomingStt(FakeHost(), WyomingSttSettings(servers=(bad.uri, good.uri)))
    audio = tone(200)
    assert await transcribe(stt, audio) == "from the second"
    assert good.audio_bytes == len(audio)
    assert stt.health().state == "degraded"
    await bad.close()
    await good.close()


async def test_stt_skips_unreachable_and_times_out() -> None:
    stall = await FakeStt(stall=True).start()
    stt = WyomingStt(
        FakeHost(),
        WyomingSttSettings(servers=("tcp://127.0.0.1:1", stall.uri), transcribe_timeout_ms=200),
    )
    with pytest.raises(TranscriptionUnavailable):
        await transcribe(stt, tone(100))
    assert stt.health().state == "down"
    await stall.close()


@pytest.mark.parametrize(
    ("error", "named"),
    [
        (Error(text="could not hear 'my secret'", code="asr-failed"), " (asr-failed)"),
        (Error(text="could not hear 'my secret'", code="heard my secret"), ""),
        (Error(text="could not hear 'my secret'"), ""),
    ],
)
async def test_a_server_that_reports_an_error_is_passed_over_at_once(
    error: Error, named: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Without waiting for its deadline, and without repeating its words, which may be the
    speaker's."""
    bad_stt, good_stt = await FakeStt(error=error).start(), await FakeStt().start()
    stt = WyomingStt(FakeHost(), WyomingSttSettings(servers=(bad_stt.uri, good_stt.uri)))
    bad_tts, good_tts = await FakeTts(error=error).start(), await FakeTts().start()
    tts = WyomingTts(FakeHost(), WyomingTtsSettings(servers=(bad_tts.uri, good_tts.uri)))
    async with asyncio.timeout(1.5):
        assert await transcribe(stt, tone(100)) == good_stt.transcript
        assert len(await collect(tts, Voice(name="en_GB-test-medium"))) == 3200
    for module in (stt, tts):
        health = module.health()
        assert health.state == "degraded"
        assert f"the server reported an error{named};" in str(health)
        assert "secret" not in str(health)
    assert "secret" not in caplog.text
    for server in (bad_stt, good_stt, bad_tts, good_tts):
        await server.close()


async def test_stt_without_servers_is_down() -> None:
    stt = WyomingStt(FakeHost(), WyomingSttSettings())
    assert stt.health().state == "down"
    with pytest.raises(TranscriptionUnavailable):
        await transcribe(stt, tone(50))


async def collect(tts: WyomingTts, voice: Voice) -> bytes:
    return b"".join([c.audio async for c in tts.synthesize("Hello.", voice, "en")])


async def test_tts_uses_first_server_with_the_voice() -> None:
    other = await FakeTts(voices=("someone-else",)).start()
    right = await FakeTts().start()
    tts = WyomingTts(FakeHost(), WyomingTtsSettings(servers=(other.uri, right.uri)))
    audio = await collect(tts, Voice(name="en_GB-test-medium"))
    assert len(audio) == 3200
    assert other.texts == []
    assert right.texts == ["Hello."]
    await other.close()
    await right.close()


async def test_tts_fails_over_before_first_audio_and_applies_volume() -> None:
    bad = await FakeTts(fail=True).start()
    good = await FakeTts(sample=1000).start()
    tts = WyomingTts(FakeHost(), WyomingTtsSettings(servers=(bad.uri, good.uri)))
    audio = await collect(tts, Voice(name="en_GB-test-medium", volume=0.5))
    assert struct.unpack("<h", audio[:2])[0] == 500
    assert tts.health().state == "degraded"
    await bad.close()
    await good.close()


async def test_tts_unavailable_when_no_server_has_the_voice() -> None:
    srv = await FakeTts(voices=("x",)).start()
    tts = WyomingTts(FakeHost(), WyomingTtsSettings(servers=(srv.uri, "tcp://127.0.0.1:1")))
    with pytest.raises(SpeechUnavailable):
        await collect(tts, Voice(name="missing"))
    assert tts.health().state == "down"
    await srv.close()


async def test_tts_caller_sets_its_own_wait_for_first_audio() -> None:
    slow = await FakeTts(speak_delay_s=0.3).start()
    tts = WyomingTts(
        FakeHost(), WyomingTtsSettings(servers=(slow.uri,), first_audio_timeout_ms=100)
    )
    voice = Voice(name="en_GB-test-medium")
    with pytest.raises(SpeechUnavailable):
        await collect(tts, voice)
    chunks = [
        c.audio async for c in tts.synthesize("Hello.", voice, "en", first_audio_timeout_s=2.0)
    ]
    assert len(b"".join(chunks)) == 3200
    await slow.close()


def test_scale_volume_clips() -> None:
    loud = struct.pack("<hh", 30000, -30000)
    assert struct.unpack("<hh", scale_volume(loud, 2, 2.0)) == (32767, -32768)
    assert scale_volume(loud, 2, 1.0) == loud
    assert scale_volume(b"\x01\x02\x03", 1, 0.5) == b"\x01\x02\x03"


async def test_tts_waits_longer_for_a_large_describe() -> None:
    slow = await FakeTts(describe_delay_s=0.3).start()
    tts = WyomingTts(FakeHost(), WyomingTtsSettings(servers=(slow.uri,), connect_timeout_ms=100))
    assert len(await collect(tts, Voice(name="en_GB-test-medium"))) == 3200
    await slow.close()


async def test_tts_clears_ha_cache_after_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tts_wyoming, "RECOVERY_PROBE_S", 0.05)
    srv = await FakeTts().start()
    uri = srv.uri
    await srv.close()
    host = FakeHost()
    tts = WyomingTts(host, WyomingTtsSettings(servers=(uri,), connect_timeout_ms=100))
    with pytest.raises(SpeechUnavailable):
        await collect(tts, Voice(name="en_GB-test-medium"))
    assert host.ha.sent == []
    port = int(uri.rsplit(":", 1)[1])
    back = FakeTts()
    back._server = await asyncio.start_server(back._serve, "127.0.0.1", port)  # pyright: ignore[reportPrivateUsage]
    for _ in range(100):
        if host.ha.sent:
            break
        await asyncio.sleep(0.02)
    assert host.ha.sent == [
        ("call_service", {"domain": "tts", "service": "clear_cache", "service_data": {}})
    ]
    await tts.stop()
    await back.close()


async def test_tts_clear_cache_retries_when_ha_refuses() -> None:
    srv = await FakeTts().start()
    host = FakeHost()
    from seneschal.api import HomeAssistantUnavailable

    host.ha.error = HomeAssistantUnavailable("down")
    tts = WyomingTts(host, WyomingTtsSettings(servers=(srv.uri,)))
    voice = Voice(name="en_GB-test-medium")
    tts._missed[voice.name] = (voice, "en")  # pyright: ignore[reportPrivateUsage]
    await collect(tts, Voice(name="en_GB-test-medium"))
    assert tts._missed  # pyright: ignore[reportPrivateUsage]
    host.ha.error = None
    await collect(tts, Voice(name="en_GB-test-medium"))
    assert not tts._missed  # pyright: ignore[reportPrivateUsage]
    await srv.close()


async def test_tts_a_server_that_stops_before_any_audio_is_passed_over() -> None:
    """It says audio is coming, then sends none: the next server speaks."""
    stuck = await FakeTts(stall_after=0).start()
    good = await FakeTts().start()
    tts = WyomingTts(
        FakeHost(),
        WyomingTtsSettings(servers=(stuck.uri, good.uri), first_audio_timeout_ms=150),
    )
    async with asyncio.timeout(0.5):
        assert len(await collect(tts, Voice(name="en_GB-test-medium"))) == 3200
    assert tts.server_states() == {stuck.uri: False, good.uri: True}
    await stuck.close()
    await good.close()


async def test_tts_a_server_that_stops_partway_ends_the_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tts_wyoming, "STALL_S", 0.1)
    stuck = await FakeTts(stall_after=1).start()
    tts = WyomingTts(FakeHost(), WyomingTtsSettings(servers=(stuck.uri,)))
    async with asyncio.timeout(0.5):
        with pytest.raises(ConnectionError, match="partway"):
            await collect(tts, Voice(name="en_GB-test-medium"))
    assert tts.server_states() == {stuck.uri: False}
    await stuck.close()


async def test_tts_a_voice_no_server_has_does_not_disturb_the_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tts_wyoming, "RECOVERY_PROBE_S", 0.01)
    srv = await FakeTts().start()
    host = FakeHost()
    tts = WyomingTts(host, WyomingTtsSettings(servers=(srv.uri,), watch_interval_ms=0))
    missing = Voice(name="en_GB-gone-low")
    tts.keep_ready([ReadyVoice(voice=missing, language="en", text="Alpha")])
    with pytest.raises(SpeechUnavailable):
        await collect(tts, missing)
    assert tts.health().state == "degraded"
    assert tts.health().reason == "no server has the voice en_GB-gone-low"
    await collect(tts, Voice(name="en_GB-test-medium"))
    await asyncio.sleep(0.1)
    assert host.ha.sent == [], "Home Assistant's cache was cleared for nothing"
    # Once a server has the voice, what was cached in its place is cleared.
    srv.voices = (*srv.voices, missing.name)
    await until(lambda: len(host.ha.sent) == 1)
    await collect(tts, missing)
    assert tts.health().state == "ok"
    await tts.stop()
    await srv.close()


async def reply(tts: WyomingTts, voice: Voice, language: str = "en") -> set[str | None]:
    """A character's reply; the substitutes that spoke it, or None for its own voice."""
    chunks = [c async for c in tts.synthesize_or_substitute("Hello.", voice, language)]
    assert sum(len(c.audio) for c in chunks) == 3200
    return {c.substitute for c in chunks}


def character(name: str) -> ReadyVoice:
    return ReadyVoice(voice=Voice(name=name), language="en", text="Alpha")


async def test_tts_another_voice_speaks_for_one_no_server_has() -> None:
    """Of the installed voices for the language, always the same one, and one that no other
    character speaks with if there is one."""
    srv = await FakeTts(
        voices=("de-a", "en-absent", "en-b", "en-c", "en-d"),
        languages={"de-a": ["de_DE"], "en-c": ["en_GB"], "en-d": ["en_US"]},
        not_installed=("en-absent",),
    ).start()
    tts = WyomingTts(FakeHost(), WyomingTtsSettings(servers=(srv.uri,), watch_interval_ms=0))
    tts.keep_ready([character("en-gone"), character("en-b")])
    gone = Voice(name="en-gone", speaker="someone", volume=0.5)
    # The region the character speaks comes first, then the name.
    assert await reply(tts, gone, "en-US") == {"en-d"}
    assert await reply(tts, gone, "en-US") == {"en-d"}
    assert tts.health().state == "degraded"
    assert tts.health().reason == "no server has the voice en-gone, so en-d is used"
    # A second voice that is missing gets another substitute.
    assert await reply(tts, Voice(name="en-gone-too"), "en") == {"en-c"}
    # One already used is better than none.
    srv.voices = ("de-a", "en-b")
    tts._voices.clear()  # pyright: ignore[reportPrivateUsage]
    assert await reply(tts, gone, "en-US") == {"en-b"}
    await tts.stop()
    await srv.close()


async def test_tts_a_substitute_keeps_the_volume_and_not_the_speaker() -> None:
    srv = await FakeTts(voices=("en-b",), sample=1000).start()
    tts = WyomingTts(FakeHost(), WyomingTtsSettings(servers=(srv.uri,)))
    gone = Voice(name="en-gone", speaker="someone", volume=0.5)
    chunks = [c async for c in tts.synthesize_or_substitute("Hello.", gone, "en")]
    assert struct.unpack("<h", chunks[0].audio[:2])[0] == 500
    asked = [e for e in srv.received if e.type == "synthesize"]
    assert asked[0].data["voice"].get("speaker") is None
    await tts.stop()
    await srv.close()


async def test_tts_another_server_speaks_while_the_one_with_the_voice_is_down() -> None:
    first = await FakeTts().start()
    second = await FakeTts(voices=("en-b",)).start()
    port = parse_server(first.uri)[1]
    host = FakeHost()
    tts = WyomingTts(host, WyomingTtsSettings(servers=(first.uri, second.uri), watch_interval_ms=0))
    own = Voice(name="en_GB-test-medium")
    tts.keep_ready([character(own.name)])
    assert await reply(tts, own) == {None}
    await first.close()
    tts._voices.clear()  # pyright: ignore[reportPrivateUsage]
    assert await reply(tts, own) == {"en-b"}
    assert tts.health().state == "degraded"
    assert "no server can speak with the voice en_GB-test-medium, so en-b is used" in (
        tts.health().reason or ""
    )
    assert host.ha.sent == []
    await first.start(port)
    assert await reply(tts, own) == {None}
    assert len(host.ha.sent) == 1, "Home Assistant would replay the substitute"
    assert await reply(tts, own) == {None}
    assert len(host.ha.sent) == 1
    assert tts.health().state == "ok"
    await tts.stop()
    await first.close()
    await second.close()


async def test_tts_a_listed_voice_that_cannot_speak_is_replaced_until_it_can(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Piper lists voices it has yet to download; one it cannot download never speaks."""
    monkeypatch.setattr(tts_wyoming, "RECOVERY_PROBE_S", 0.01)
    srv = await FakeTts(voices=("en-a", "en-b"), broken=("en-a",)).start()
    host = FakeHost()
    tts = WyomingTts(host, WyomingTtsSettings(servers=(srv.uri,), watch_interval_ms=0))
    tts.keep_ready([character("en-a")])
    assert await reply(tts, Voice(name="en-a")) == {"en-b"}
    assert tts.server_states() == {srv.uri: True}
    await asyncio.sleep(0.1)
    assert host.ha.sent == [], "Home Assistant's cache was cleared for nothing"
    srv.broken = ()
    await until(lambda: len(host.ha.sent) == 1)
    assert tts.health().state == "ok"
    assert await reply(tts, Voice(name="en-a")) == {None}
    await tts.stop()
    await srv.close()


async def test_tts_no_substitute_in_another_language_or_for_a_preview() -> None:
    srv = await FakeTts(voices=("de-a",), languages={"de-a": ["de_DE"]}).start()
    tts = WyomingTts(FakeHost(), WyomingTtsSettings(servers=(srv.uri,)))
    with pytest.raises(SpeechUnavailable):
        await reply(tts, Voice(name="en-gone"))
    srv.voices = ("de-a", "en-b")
    tts._voices.clear()  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(SpeechUnavailable):
        await collect(tts, Voice(name="en-gone"))
    assert srv.asked == []
    await tts.stop()
    await srv.close()


async def test_tts_down_when_the_substitutes_cannot_speak_either() -> None:
    srv = await FakeTts(voices=("en-b",), broken=("en-b",)).start()
    tts = WyomingTts(FakeHost(), WyomingTtsSettings(servers=(srv.uri,)))
    with pytest.raises(SpeechUnavailable):
        await reply(tts, Voice(name="en-gone"))
    assert srv.asked == ["en-b"]
    assert tts.health().state == "down"
    await tts.stop()
    await srv.close()


async def test_tts_lists_the_servers_voices_once_each() -> None:
    first = await FakeTts(voices=("en_GB-b-medium", "en_GB-a-low")).start()
    second = await FakeTts(voices=("en_GB-a-low", "de_DE-c-medium")).start()
    tts = WyomingTts(
        FakeHost(),
        WyomingTtsSettings(
            servers=("tcp://127.0.0.1:1", first.uri, second.uri), connect_timeout_ms=100
        ),
    )
    try:
        options = await tts.voice_options()
        assert [v.name for v in options] == ["de_DE-c-medium", "en_GB-a-low", "en_GB-b-medium"]
        assert options[1].languages == ("en",)
        assert options[1].installed
        assert await tts.voices(first.uri) == frozenset({"en_GB-b-medium", "en_GB-a-low"})
    finally:
        await first.close()
        await second.close()


async def test_tts_checks_the_voice_on_every_server() -> None:
    slow = await FakeTts(speak_delay_s=0.2).start()
    other = await FakeTts(voices=("someone-else",)).start()
    broken = await FakeTts(fail=True).start()
    tts = WyomingTts(
        FakeHost(),
        WyomingTtsSettings(
            servers=(slow.uri, other.uri, broken.uri, "tcp://127.0.0.1:1"),
            first_audio_timeout_ms=100,
        ),
    )
    checks = await tts.check_voice("Alpha", Voice(name="en_GB-test-medium"), "en", 2.0)
    assert [c.server for c in checks] == list(tts.settings.servers)
    ready, unlisted, failed, unreachable = checks
    assert ready.ready
    assert ready.first_audio_ms is not None
    assert ready.first_audio_ms >= 150
    assert slow.texts == ["Alpha"]
    assert (unlisted.listed, unlisted.ready, unlisted.problem) == (False, False, None)
    assert other.texts == []
    assert (failed.listed, failed.ready) == (True, False)
    assert failed.problem == "server closed the connection"
    assert not unreachable.listed
    assert unreachable.problem
    for server in (slow, other, broken):
        await server.close()


async def until(condition: Callable[[], bool], timeout_s: float = 3.0) -> None:
    async with asyncio.timeout(timeout_s):
        while not condition():  # noqa: ASYNC110 - polls fakes that have no events
            await asyncio.sleep(0.01)


async def test_tts_keeps_voices_ready_on_every_server() -> None:
    a = await FakeTts().start()
    b = await FakeTts(voices=("en_GB-test-medium", "en_GB-other-low")).start()
    tts = WyomingTts(FakeHost(), WyomingTtsSettings(servers=(a.uri, b.uri), watch_interval_ms=0))
    await tts.start()
    alpha = ReadyVoice(voice=Voice(name="en_GB-test-medium"), language="en", text="Alpha")
    bravo = ReadyVoice(voice=Voice(name="en_GB-other-low"), language="en", text="Bravo")
    tts.keep_ready([alpha, alpha.model_copy(update={"text": "Same voice"})])
    await until(lambda: a.texts == ["Alpha"] and b.texts == ["Alpha"])
    # A voice new to the list is readied; one already there is not, even with other words.
    tts.keep_ready([alpha.model_copy(update={"text": "Alpha Two"}), bravo])
    await until(lambda: b.texts == ["Alpha", "Bravo"])
    await asyncio.sleep(0.1)
    assert a.texts == ["Alpha"]
    await tts.stop()
    await a.close()
    await b.close()


async def test_tts_readies_voices_again_when_a_server_comes_back() -> None:
    srv = await FakeTts().start()
    port = parse_server(srv.uri)[1]
    tts = WyomingTts(FakeHost(), WyomingTtsSettings(servers=(srv.uri,), watch_interval_ms=20))
    await tts.start()
    tts.keep_ready([ReadyVoice(voice=Voice(name="en_GB-test-medium"), language="en", text="Alpha")])
    await until(lambda: srv.texts == ["Alpha"])
    await srv.close()
    await asyncio.sleep(0.1)  # the watch sees it gone
    await srv.start(port)
    await until(lambda: srv.texts == ["Alpha", "Alpha"])
    await tts.stop()
    await srv.close()


async def test_tts_logs_a_voice_it_cannot_ready(caplog: pytest.LogCaptureFixture) -> None:
    broken = await FakeTts(fail=True).start()
    tts = WyomingTts(FakeHost(), WyomingTtsSettings(servers=(broken.uri,), watch_interval_ms=0))
    tts.keep_ready([ReadyVoice(voice=Voice(name="en_GB-test-medium"), language="en", text="Alpha")])
    await until(lambda: "could not ready voice en_GB-test-medium" in caplog.text)
    await tts.stop()
    await broken.close()
