"""The Speech page's API: the upstream servers in order, and what a server offers (ADR-014)."""

from __future__ import annotations

import asyncio
import socket
from array import array
from collections.abc import AsyncIterator, Awaitable, Callable

import pytest
from wyoming.info import AsrProgram, Attribution, Info, TtsProgram, TtsVoice

from seneschal.api import AudioFormat
from seneschal.core import speech
from seneschal.core.modules import settings_key
from seneschal.modules.stt_wyoming import WyomingSttSettings
from tests.conftest import VOICE
from tests.fakes.wyoming_servers import FakeServer, FakeStt, FakeTts
from tests.test_admin_api import Api


@pytest.fixture
async def servers() -> AsyncIterator[tuple[FakeStt, FakeTts]]:
    stt, tts = await FakeStt().start(), await FakeTts(voices=("a", "b")).start()
    yield stt, tts
    await stt.close()
    await tts.close()


async def test_the_servers_are_listed_in_order_with_their_health(api: Api) -> None:
    core = api.core
    settings = WyomingSttSettings(servers=("tcp://stt-a.example:10300", "tcp://stt-b.example:1"))
    await core.modules.configure("core.stt.wyoming", settings, "test")
    status, out = await api.call("GET", "/api/admin/speech")
    assert status == 200
    assert out["stt"]["module"] == "core.stt.wyoming"
    assert [s["uri"] for s in out["stt"]["servers"]] == list(settings.servers)
    assert all(s["answered"] for s in out["stt"]["servers"])
    assert out["stt"]["health"]["state"] == "ok"
    assert out["tts"]["installed"] is True
    assert out["speaker_id"] is None

    await core.settings.set(settings_key("core.stt.wyoming"), settings, "test")
    await api.call("PUT", "/api/admin/modules/core.stt.wyoming/enabled", {"enabled": False})
    _, out = await api.call("GET", "/api/admin/speech")
    assert out["stt"]["enabled"] is False
    assert out["stt"]["health"] is None
    assert len(out["stt"]["servers"]) == 2


async def test_a_server_says_what_it_offers(api: Api, servers: tuple[FakeStt, FakeTts]) -> None:
    stt, tts = servers
    status, out = await api.call("POST", "/api/admin/speech/describe", {"uri": tts.uri})
    assert status == 200, out
    assert out["reachable"] is True
    [program] = out["tts"]
    assert program["name"] == "fake-tts"
    assert (program["count"], program["installed"], program["names"]) == (2, 2, ["a", "b"])
    assert program["languages"] == ["en"]
    assert out["stt"] == []
    _, out = await api.call("POST", "/api/admin/speech/describe", {"uri": f" {stt.uri} "})
    [program] = out["stt"]
    assert program["languages"] == ["de", "en"]
    assert program["names"] == ["small-int8"]


async def test_a_server_that_cannot_answer(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    status, out = await api.call(
        "POST", "/api/admin/speech/describe", {"uri": "http://stt.example"}
    )
    assert status == 422
    assert out["error"]["code"] == "invalid_uri"
    closed = await FakeTts().start()
    uri = closed.uri
    await closed.close()
    _, out = await api.call("POST", "/api/admin/speech/describe", {"uri": uri})
    assert out["reachable"] is False
    assert out["problem"]

    class Silent(FakeServer):
        async def handle(self, event: object, writer: asyncio.StreamWriter) -> bool:
            await asyncio.sleep(1)
            return True

    class Rude(FakeServer):
        async def handle(self, event: object, writer: asyncio.StreamWriter) -> bool:
            return False

    class Web(FakeServer):
        async def handle(self, event: object, writer: asyncio.StreamWriter) -> bool:
            writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            await writer.drain()
            return False

    class Odd(FakeServer):
        async def handle(self, event: object, writer: asyncio.StreamWriter) -> bool:
            writer.write(b'["not", "an", "event"]\n')
            await writer.drain()
            return True

    monkeypatch.setattr(speech, "DESCRIBE_TIMEOUT_S", 0.1)
    for server, problem in (
        (Silent(), "did not answer in time"),
        (Rude(), speech.NOT_WYOMING),
        (Web(), speech.NOT_WYOMING),
        (Odd(), speech.NOT_WYOMING),
    ):
        await server.start()
        try:
            _, out = await api.call("POST", "/api/admin/speech/describe", {"uri": server.uri})
        finally:
            await server.close()
        assert out["reachable"] is False
        assert problem in out["problem"]


async def test_servers_are_found_on_the_lan(
    api: Api, servers: tuple[FakeStt, FakeTts], monkeypatch: pytest.MonkeyPatch
) -> None:
    stt, tts = servers
    closed = await FakeTts().start()
    gone = closed.uri
    await closed.close()

    async def browse(seconds: float) -> list[tuple[str, str]]:
        assert seconds == speech.BROWSE_S
        return [("piper", tts.uri), ("gone", gone)]

    hosts: list[str | None] = []

    def usual(ha_host: str | None) -> list[tuple[speech.Source, str]]:
        hosts.append(ha_host)
        return [("compose", stt.uri), ("home_assistant", tts.uri)]

    monkeypatch.setattr(speech, "browse_zeroconf", browse)
    monkeypatch.setattr(speech, "usual_addresses", usual)
    status, found = await api.call("POST", "/api/admin/speech/discover")
    assert status == 200, found
    assert hosts == ["127.0.0.1"]
    by_uri = {f["info"]["uri"]: f for f in found}
    assert set(by_uri) == {stt.uri, tts.uri}
    assert (by_uri[tts.uri]["source"], by_uri[tts.uri]["name"]) == ("zeroconf", "piper")
    assert by_uri[stt.uri]["source"] == "compose"
    assert by_uri[stt.uri]["info"]["stt"][0]["name"] == "fake-stt"


async def test_discovery_leaves_out_what_offers_no_speech() -> None:
    async def browse(_s: float) -> list[tuple[str, str]]:
        return [("own", "tcp://192.0.2.1:10700")]

    async def nothing(uri: str, _t: float) -> speech.ServerInfo:
        return speech.ServerInfo(uri=uri, reachable=True)

    assert await speech.discover(None, (), browse, nothing) == []


async def test_a_server_found_twice_is_listed_once_by_its_name(
    api: Api, servers: tuple[FakeStt, FakeTts], monkeypatch: pytest.MonkeyPatch
) -> None:
    stt, tts = servers
    second = await FakeTts().start()
    other = second.uri
    named = tts.uri.replace("127.0.0.1", "localhost")

    async def browse(_s: float) -> list[tuple[str, str]]:
        return [("piper", tts.uri), ("second", other), ("whisper", stt.uri)]

    def usual(_host: str | None) -> list[tuple[speech.Source, str]]:
        return [("home_assistant", named)]

    monkeypatch.setattr(speech, "browse_zeroconf", browse)
    monkeypatch.setattr(speech, "usual_addresses", usual)
    in_use = stt.uri.replace("127.0.0.1", "localhost")
    await api.core.modules.configure(
        "core.stt.wyoming", WyomingSttSettings(servers=(in_use,)), "test"
    )
    try:
        _, found = await api.call("POST", "/api/admin/speech/discover")
    finally:
        await second.close()
    by_uri = {f["info"]["uri"]: f for f in found}
    # The same host on another port is another server.
    assert set(by_uri) == {named, other, stt.uri}
    assert (by_uri[named]["source"], by_uri[named]["name"]) == ("zeroconf", "piper")
    assert tts.uri in by_uri[named]["also"]
    # Found by its IP address, and in use by its name.
    assert in_use in by_uri[stt.uri]["also"]


async def test_a_name_that_is_not_found_has_no_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fail(*_a: object, **_k: object) -> None:
        raise socket.gaierror("not known")

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", fail)
    assert await speech.ip_uris("tcp://piper.example:10200") == frozenset()
    assert await speech.ip_uris("piper") == frozenset()


async def test_a_host_that_cannot_browse_finds_none(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_network(**_: object) -> None:
        raise OSError("no network")

    monkeypatch.setattr("zeroconf.asyncio.AsyncZeroconf", no_network)
    assert await speech.browse_zeroconf(0) == []


def test_usual_addresses_include_home_assistant_s_host() -> None:
    assert speech.usual_addresses(None) == [
        ("compose", "tcp://whisper:10300"),
        ("compose", "tcp://piper:10200"),
    ]
    assert speech.usual_addresses("2001:db8::1")[-1] == (
        "home_assistant",
        "tcp://[2001:db8::1]:10200",
    )


def test_seneschal_s_own_programs_are_not_upstream_servers() -> None:
    own = Attribution(name="Seneschal", url="https://example.com")
    other = Attribution(name="Piper", url="https://example.com")
    voice = TtsVoice(
        name="v", description="v", attribution=other, installed=True, languages=["en"], version="1"
    )
    info = Info(
        asr=[
            AsrProgram(
                name="isabeau-stt",
                description="",
                attribution=own,
                installed=True,
                version="1",
                models=[],
            )
        ],
        tts=[
            TtsProgram(
                name="piper",
                description=None,
                attribution=other,
                installed=True,
                version=None,
                voices=[voice],
            )
        ],
    )
    summary = speech.summarise("tcp://192.0.2.1:1", info)
    assert summary.stt == []
    [program] = summary.tts
    assert (program.name, program.description, program.version) == ("piper", "", None)


def offering(*answers: tuple[str, str]) -> Callable[[str, float], Awaitable[speech.ServerInfo]]:
    """A describe that finds `(uri, "stt" or "tts")` servers and nothing anywhere else."""
    program = speech.ProgramInfo(name="p", languages=["en"], count=1, installed=1, names=["m"])
    found = dict(answers)

    async def describe_one(uri: str, timeout_s: float) -> speech.ServerInfo:
        assert timeout_s == speech.DESCRIBE_TIMEOUT_S
        kind = found.get(uri)
        if kind is None:
            return speech.ServerInfo(uri=uri, reachable=False, problem="Connection refused")
        if kind == "stt":
            return speech.ServerInfo(uri=uri, reachable=True, stt=[program])
        return speech.ServerInfo(uri=uri, reachable=True, tts=[program])

    return describe_one


async def apart(uri: str) -> frozenset[str]:
    """Every address its own server."""
    return frozenset({uri})


async def test_a_profile_gives_a_server_with_two_addresses_once() -> None:
    describe_one = offering(("tcp://speech.example:10300", "stt"), ("tcp://whisper:10300", "stt"))

    async def one_host(uri: str) -> frozenset[str]:
        return frozenset({"tcp://192.0.2.1:" + uri.rsplit(":", 1)[1]})

    plan = await speech.plan_profile(
        "remote_speech", "speech.example", describe_one=describe_one, resolve=one_host
    )
    assert [i.uri for i in plan.stt] == ["tcp://speech.example:10300"]


async def test_all_local_uses_this_computer_s_speech_servers() -> None:
    describe_one = offering(("tcp://whisper:10300", "stt"), ("tcp://piper:10200", "tts"))
    plan = await speech.plan_profile("all_local", describe_one=describe_one, resolve=apart)
    assert [i.uri for i in plan.stt] == ["tcp://whisper:10300"]
    assert [i.uri for i in plan.tts] == ["tcp://piper:10200"]
    assert [i.uri for i in plan.missed] == ["tcp://127.0.0.1:10300", "tcp://127.0.0.1:10200"]
    assert (plan.host, plan.home_assistant) == ("", False)


async def test_remote_speech_puts_the_other_computer_first() -> None:
    describe_one = offering(
        ("tcp://speech.example:10300", "stt"),
        ("tcp://speech.example:10200", "tts"),
        ("tcp://whisper:10300", "stt"),
    )
    plan = await speech.plan_profile(
        "remote_speech", "http://Speech.example:8123/", describe_one=describe_one, resolve=apart
    )
    assert plan.host == "speech.example"
    assert [i.uri for i in plan.stt] == ["tcp://speech.example:10300", "tcp://whisper:10300"]
    assert [i.uri for i in plan.tts] == ["tcp://speech.example:10200"]

    alone = await speech.plan_profile(
        "remote_speech",
        "speech.example",
        keep_local=False,
        describe_one=describe_one,
        resolve=apart,
    )
    assert [i.uri for i in alone.stt] == ["tcp://speech.example:10300"]
    assert alone.missed == []


async def test_home_assistant_s_host_is_recognised() -> None:
    plan = await speech.plan_profile(
        "remote_speech",
        "192.0.2.10",
        keep_local=False,
        ha_host="192.0.2.10",
        describe_one=offering(),
        resolve=apart,
    )
    assert plan.home_assistant
    assert (plan.stt, plan.tts) == ([], [])
    assert len(plan.missed) == 2


def test_a_host_is_read_from_what_a_person_types() -> None:
    assert speech.host_of(" speech.example ") == "speech.example"
    assert speech.host_of("speech.example:10300") == "speech.example"
    assert speech.host_of("https://homeassistant.example:8123") == "homeassistant.example"
    assert speech.host_of("2001:db8::5") == "2001:db8::5"
    assert speech.host_of("[2001:db8::5]:10300") == "2001:db8::5"
    for bad in ("", "  ", "http://", "two words", "a/b"):
        with pytest.raises(ValueError, match="no host"):
            speech.host_of(bad)


async def test_the_setup_wizard_s_profile_api(
    api: Api, servers: tuple[FakeStt, FakeTts], monkeypatch: pytest.MonkeyPatch
) -> None:
    stt, tts = servers
    monkeypatch.setattr(speech, "local_addresses", lambda: [stt.uri, tts.uri])
    status, plan = await api.call("POST", "/api/admin/speech/profile", {"profile": "all_local"})
    assert status == 200, plan
    assert [i["uri"] for i in plan["stt"]] == [stt.uri]
    assert [i["uri"] for i in plan["tts"]] == [tts.uri]

    status, err = await api.call(
        "POST", "/api/admin/speech/profile", {"profile": "remote_speech", "host": " "}
    )
    assert (status, err["error"]["code"]) == (422, "invalid_host")


async def test_a_server_transcribes_a_sentence_a_character_says(
    api: Api, servers: tuple[FakeStt, FakeTts]
) -> None:
    stt, _ = servers
    # The default character's voice is not on the server; the next one's is.
    await api.call("POST", "/api/admin/characters", {"name": "Alpha", "voice": {"name": VOICE}})

    async def heard(uri: str = stt.uri) -> dict[str, object]:
        status, out = await api.call("POST", "/api/admin/speech/test", {"uri": uri})
        assert status == 200, out
        return out

    out = await heard()
    assert (out["heard"], out["correct"], out["problem"]) == (stt.transcript, True, "")
    # The sample is what Home Assistant would send, with 0.3 s of quiet before and after.
    assert stt.audio_bytes > 2 * 9600
    stt.transcript = "Turn on the kitten light."
    out = await heard()
    assert (out["heard"], out["correct"]) == ("Turn on the kitten light.", False)
    stt.fail = True
    out = await heard()
    assert (out["heard"], out["problem"]) == (None, "server closed the connection")
    # Testing a server says nothing of the module's health.
    assert api.core.modules.health()["core.stt.wyoming"].reason == (
        "no speech-to-text server is configured"
    )

    status, out = await api.call("POST", "/api/admin/speech/test", {"uri": "http://x.example"})
    assert (status, out["error"]["code"]) == (422, "invalid_uri")


async def test_testing_needs_both_kinds_of_speech(
    api: Api, servers: tuple[FakeStt, FakeTts], monkeypatch: pytest.MonkeyPatch
) -> None:
    uri = servers[0].uri
    draft = {"name": "Alpha", "voice": {"name": VOICE}}
    await api.call("POST", "/api/admin/characters", draft)

    async def refused() -> str:
        status, out = await api.call("POST", "/api/admin/speech/test", {"uri": uri})
        assert (status, out["error"]["code"]) == (503, "speech_unavailable")
        return out["error"]["message"]

    def eight_bit(_audio: bytes, _fmt: AudioFormat) -> bytes:
        raise ValueError("8-bit audio")

    with monkeypatch.context() as patched:
        patched.setattr(speech, "as_home_assistant_sends", eight_bit)
        assert "8-bit" in await refused()
    await api.call("PUT", "/api/admin/modules/core.tts.wyoming/enabled", {"enabled": False})
    assert "text-to-speech" in await refused()
    await api.call("PUT", "/api/admin/modules/core.stt.wyoming/enabled", {"enabled": False})
    assert "speech-to-text" in await refused()


async def test_a_server_that_gives_no_transcript(
    servers: tuple[FakeStt, FakeTts], monkeypatch: pytest.MonkeyPatch
) -> None:
    class Tester:
        def __init__(self, error: Exception) -> None:
            self.error = error

        async def test_server(
            self, uri: str, audio: bytes, fmt: AudioFormat, language: str | None, timeout_s: float
        ) -> str:
            raise self.error

    async def problem(error: Exception) -> str:
        found = await speech.test_transcription(Tester(error), servers[0].uri, b"", "en", 1)
        assert found.heard is None
        return found.problem

    assert await problem(TimeoutError()) == "did not answer in time"
    assert await problem(OSError(111, "Connection refused")) == "Connection refused"
    assert await problem(KeyError("text")) == speech.NOT_WYOMING


def test_the_sample_is_as_home_assistant_sends_it() -> None:
    quiet = 2 * 9600
    stereo = array("h", [100, 300] * 48000)  # a second of it at 48 kHz
    out = speech.as_home_assistant_sends(
        stereo.tobytes(), AudioFormat(rate=48000, width=2, channels=2)
    )
    assert len(out) == 32000 + quiet
    assert set(array("h", out[9600:-9600])) == {200}
    rising = array("h", [0, 100, 200, 300]).tobytes()
    out = speech.as_home_assistant_sends(rising, AudioFormat(rate=8000, width=2, channels=1))
    assert list(array("h", out[9600:-9600])) == [0, 50, 100, 150, 200, 250, 300, 300]
    with pytest.raises(ValueError, match="8-bit"):
        speech.as_home_assistant_sends(b"", AudioFormat(rate=8000, width=1, channels=1))
