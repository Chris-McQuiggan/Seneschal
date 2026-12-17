import asyncio
import struct
from collections.abc import Callable

import pytest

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
    tts._needs_clear = True  # pyright: ignore[reportPrivateUsage]
    await collect(tts, Voice(name="en_GB-test-medium"))
    assert tts._needs_clear  # pyright: ignore[reportPrivateUsage]
    host.ha.error = None
    await collect(tts, Voice(name="en_GB-test-medium"))
    assert not tts._needs_clear  # pyright: ignore[reportPrivateUsage]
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
