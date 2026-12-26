"""The speaker ID service: its settings, its model, its audio handling and its protocol."""

import asyncio
import hashlib
import json
import os
import signal
import tomllib
import wave
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import aiohttp
import numpy as np
import pytest

import seneschal_wire as wire
from seneschal import __version__ as core_version
from seneschal_speaker_id import __main__ as entry
from seneschal_speaker_id import __version__, models, service
from seneschal_speaker_id.config import ConfigError, ServiceConfig, load_config
from seneschal_speaker_id.embedder import RATE, SherpaEmbedder, to_samples
from seneschal_speaker_id.models import DEFAULT_MODEL, ModelError, ensure_model
from seneschal_speaker_id.service import SpeakerIdService

FINGERPRINT = ":".join(["ab"] * 32)
URL = "wss://core.example:8765"

# Settings.


def test_settings_come_from_the_environment(tmp_path: Path) -> None:
    token_file = tmp_path / "token"
    token_file.write_text("t" * 40 + "\n")
    config = load_config(
        {
            "SENESCHAL_CORE_URL": URL + "/",
            "SENESCHAL_PAIRING_TOKEN_FILE": str(token_file),
            "SENESCHAL_CORE_FINGERPRINT": FINGERPRINT,
            "SENESCHAL_THREADS": "4",
            "SENESCHAL_LOG_LEVEL": "debug",
        }
    )
    assert config.core_url == URL
    assert config.read_pairing().token == "t" * 40
    assert config.read_pairing().fingerprint == FINGERPRINT.upper()
    assert config.pairing_file is None
    assert (config.threads, config.log_level, config.model) == (4, "DEBUG", DEFAULT_MODEL)
    assert "t" * 40 not in repr(config)


def test_without_a_token_the_shared_pairing_file_is_read(tmp_path: Path) -> None:
    path = tmp_path / "speaker_id.json"
    config = load_config({"SENESCHAL_CORE_URL": URL, "SENESCHAL_PAIRING_FILE": str(path)})
    with pytest.raises(ConfigError, match="does not exist yet"):
        config.read_pairing()
    path.write_text("{")
    with pytest.raises(ConfigError, match="cannot be used"):
        config.read_pairing()
    path.write_text(json.dumps({"token": "t" * 40, "fingerprint": FINGERPRINT}))
    assert config.read_pairing().token == "t" * 40
    with pytest.raises(ConfigError, match="no pairing"):
        ServiceConfig(core_url=URL).read_pairing()


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"SENESCHAL_CORE_URL": "https://core.example"}, "core_url"),
        ({"SENESCHAL_CORE_URL": URL, "SENESCHAL_PAIRING_TOKEN": "t" * 40}, "go together"),
        ({"SENESCHAL_CORE_URL": URL, "SENESCHAL_THREADS": "many"}, "invalid literal"),
        (
            {"SENESCHAL_CORE_URL": URL, "SENESCHAL_PAIRING_TOKEN_FILE": "/nonexistent/t"},
            "cannot read",
        ),
        (
            {
                "SENESCHAL_CORE_URL": URL,
                "SENESCHAL_PAIRING_TOKEN": "t" * 40,
                "SENESCHAL_CORE_FINGERPRINT": "AB:CD",
            },
            "fingerprint",
        ),
    ],
)
def test_settings_that_cannot_work_are_refused(env: dict[str, str], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        load_config(env)


def test_main_exits_with_a_message_on_bad_settings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("SENESCHAL_CORE_URL", raising=False)
    with pytest.raises(SystemExit) as caught:
        entry.main()
    assert caught.value.code == 2
    assert "core_url" in capsys.readouterr().err


# The model.


def fetcher(*chunks: bytes) -> models.Fetch:
    async def fetch(url: str) -> AsyncIterator[bytes]:
        assert url.startswith(models.RELEASE)
        for chunk in chunks:
            yield chunk

    return fetch


async def test_a_release_model_is_downloaded_and_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(models.KNOWN, "test.onnx", hashlib.sha256(b"model").hexdigest())
    path = await ensure_model("test.onnx", tmp_path / "models", fetcher(b"mo", b"del"))
    assert path.read_bytes() == b"model"
    # Present: used as it is, without fetching.
    assert await ensure_model("test.onnx", tmp_path / "models", fetcher()) == path
    assert sorted(p.name for p in path.parent.iterdir()) == ["test.onnx"]


async def test_a_model_that_fails_its_checksum_is_not_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(models.KNOWN, "test.onnx", hashlib.sha256(b"model").hexdigest())
    with pytest.raises(ModelError, match="checksum"):
        await ensure_model("test.onnx", tmp_path, fetcher(b"tampered"))
    assert list(tmp_path.iterdir()) == []


async def test_an_oversized_or_failed_download_is_not_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(models.KNOWN, "test.onnx", "0" * 64)
    monkeypatch.setattr(models, "MAX_BYTES", 4)
    with pytest.raises(ModelError, match="larger"):
        await ensure_model("test.onnx", tmp_path, fetcher(b"12345"))

    async def broken(_url: str) -> AsyncIterator[bytes]:
        yield b"1"
        raise aiohttp.ClientPayloadError("cut off")

    with pytest.raises(ModelError, match="could not be downloaded"):
        await ensure_model("test.onnx", tmp_path, broken)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("name", "message"), [("../x.onnx", "not a model file name"), ("other.onnx", "checksum of")]
)
async def test_only_known_or_present_models_are_used(
    tmp_path: Path, name: str, message: str
) -> None:
    with pytest.raises(ModelError, match=message):
        await ensure_model(name, tmp_path, fetcher())


async def test_a_model_the_administrator_supplies_is_used_as_it_is(tmp_path: Path) -> None:
    (tmp_path / "own.onnx").write_bytes(b"anything")
    assert await ensure_model("own.onnx", tmp_path, fetcher()) == tmp_path / "own.onnx"


async def test_a_model_that_cannot_load_leaves_the_service_down(tmp_path: Path) -> None:
    config = ServiceConfig(core_url=URL, model="missing.onnx", model_dir=tmp_path)
    svc = SpeakerIdService(config)
    assert await entry.load_model(svc, config) is None
    assert svc.status.state == "down"
    assert "missing.onnx" in svc.status.reason


async def test_a_model_that_cannot_be_used_yet_is_tried_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(entry, "RETRY_MIN_S", 0.01)

    def load(*_: object) -> str:
        return "embedder"

    monkeypatch.setattr(entry, "SherpaEmbedder", load)
    config = ServiceConfig(core_url=URL, model="late.onnx", model_dir=tmp_path)
    svc = SpeakerIdService(config)
    holder: list[Any] = []
    async with asyncio.timeout(5):
        trying = asyncio.create_task(entry.keep_trying(svc, config, holder))
        while "late.onnx is not in" not in svc.status.reason:  # noqa: ASYNC110 - no event for it
            await asyncio.sleep(0.01)
        assert not holder
        (tmp_path / "late.onnx").write_bytes(b"put there later")
        await trying
    assert holder == ["embedder"]
    assert svc.status.state == "ok"


async def test_it_stops_when_asked_while_the_model_is_fetched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fetching = asyncio.Event()

    async def never(*_: object) -> Path:
        fetching.set()
        await asyncio.Event().wait()
        return tmp_path

    monkeypatch.setattr(entry, "ensure_model", never)
    handlers: dict[int, Callable[[], None]] = {}

    def add(sig: int, call: Callable[[], None]) -> None:
        handlers[sig] = call

    monkeypatch.setattr(asyncio.get_running_loop(), "add_signal_handler", add)
    config = ServiceConfig(core_url=URL, model_dir=tmp_path)  # not paired, so it never connects
    async with asyncio.timeout(5):
        serving = asyncio.create_task(entry.serve(config))
        await fetching.wait()
        handlers[signal.SIGTERM]()
        await serving


# Audio.


def pcm(*samples: int) -> bytes:
    return np.array(samples, dtype="<i2").tobytes()


def test_audio_becomes_mono_float_samples_at_16_khz() -> None:
    assert to_samples(pcm(16384, -16384), RATE, 1).tolist() == [0.5, -0.5]
    assert to_samples(pcm(16384, 0, -16384, 0), RATE, 2).tolist() == [0.25, -0.25]
    assert len(to_samples(pcm(*[100] * 480), 48000, 1)) == 160
    assert len(to_samples(pcm(*[100] * 80), 8000, 1)) == 160
    assert len(to_samples(pcm(1) + b"\x00", RATE, 1)) == 1  # a stray byte is dropped
    assert len(to_samples(b"", 48000, 1)) == 0


# The protocol, without a core.


class Socket:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send_str(self, text: str) -> None:
        self.sent.append(text)


class CountingEmbedder:
    def __init__(self, fail: bool = False) -> None:
        self.seen: list[bytes] = []
        self.fail = fail

    def embed(self, pcm: bytes, rate: int, channels: int) -> tuple[list[float] | None, int]:
        if self.fail:
            raise RuntimeError("model crashed")
        self.seen.append(pcm)
        return [1.0], 1000


def make_service(embedder: Any = None) -> SpeakerIdService:
    return SpeakerIdService(ServiceConfig(core_url=URL), lambda: embedder)


async def ask(svc: SpeakerIdService, text: str) -> wire.Envelope | None:
    socket = Socket()
    await svc._on_text(socket, text)  # type: ignore[arg-type]  # pyright: ignore[reportPrivateUsage, reportArgumentType]
    return wire.parse(socket.sent[0]) if socket.sent else None


def open_(stream: int, id_: int = 1) -> str:
    return wire.request(id_, "embed.open", wire.OpenStream(stream=stream, rate=16000))


def close(stream: int, id_: int = 2) -> str:
    return wire.request(id_, "embed.close", wire.StreamRef(stream=stream))


async def test_a_stream_is_embedded_once_and_then_forgotten() -> None:
    embedder = CountingEmbedder()
    svc = make_service(embedder)
    assert (await ask(svc, open_(7))) == wire.Envelope(jsonrpc="2.0", id=1, result={})
    svc._on_audio(wire.audio_frame(7, b"ab"))  # pyright: ignore[reportPrivateUsage]
    svc._on_audio(wire.audio_frame(7, b"cd"))  # pyright: ignore[reportPrivateUsage]
    svc._on_audio(wire.audio_frame(8, b"ignored"))  # pyright: ignore[reportPrivateUsage]
    svc._on_audio(b"\x00")  # pyright: ignore[reportPrivateUsage]
    answer = await ask(svc, close(7))
    assert answer is not None
    assert wire.result_of(wire.Embedding, answer).vector == (1.0,)
    assert embedder.seen == [b"abcd"]
    again = await ask(svc, close(7))
    assert again is not None
    assert again.error is not None
    assert again.error.code == wire.UNKNOWN_STREAM


async def test_a_stream_keeps_no_more_than_its_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "MAX_STREAM_BYTES", 3)
    embedder = CountingEmbedder()
    svc = make_service(embedder)
    await ask(svc, open_(1))
    svc._on_audio(wire.audio_frame(1, b"abcdef"))  # pyright: ignore[reportPrivateUsage]
    svc._on_audio(wire.audio_frame(1, b"gh"))  # pyright: ignore[reportPrivateUsage]
    await ask(svc, close(1))
    assert embedder.seen == [b"abc"]


TRACE = "0af7651916cd43dd8448eb211c80319c"
PARENT = "b7ad6b7169203331"


async def traced(svc: SpeakerIdService) -> list[str]:
    socket = Socket()
    spec = wire.OpenStream(stream=3, rate=16000, traceparent=f"00-{TRACE}-{PARENT}-01")
    await svc._on_text(socket, wire.request(1, "embed.open", spec))  # type: ignore[arg-type]  # pyright: ignore[reportPrivateUsage, reportArgumentType]
    svc._on_audio(wire.audio_frame(3, b"abcd"))  # pyright: ignore[reportPrivateUsage]
    await svc._on_text(socket, close(3))  # type: ignore[arg-type]  # pyright: ignore[reportPrivateUsage, reportArgumentType]
    return socket.sent


async def test_a_traced_stream_sends_its_spans_after_its_answer() -> None:
    sent = await traced(make_service(CountingEmbedder()))
    assert len(sent) == 3
    assert wire.result_of(wire.Embedding, wire.parse(sent[1])).vector == (1.0,)
    note = wire.parse(sent[2])
    assert note.method == "spans"
    assert note.id is None
    spans = {span.name: span for span in wire.params(wire.Spans, note).spans}
    embed, model = spans["speaker_id.embed"], spans["speaker_id.model"]
    assert embed.trace_id == model.trace_id == TRACE
    assert embed.parent_id == PARENT
    assert model.parent_id == embed.span_id
    assert embed.start_ns <= model.start_ns <= model.end_ns <= embed.end_ns
    assert embed.attributes == {"seneschal.outcome": "speaker_id.embedded"}
    assert model.attributes == {}
    assert not embed.error


class ShortEmbedder:
    def embed(self, pcm: bytes, rate: int, channels: int) -> tuple[list[float] | None, int]:
        return None, 200


@pytest.mark.parametrize(
    ("embedder", "names", "attributes"),
    [
        (ShortEmbedder(), 2, {"seneschal.outcome": "speaker_id.too_short"}),
        (CountingEmbedder(fail=True), 2, {"error.type": "RuntimeError"}),
        (None, 1, {"error.type": "not_ready"}),
    ],
)
async def test_spans_say_how_a_stream_ended(
    embedder: Any, names: int, attributes: dict[str, str]
) -> None:
    sent = await traced(make_service(embedder))
    spans = wire.params(wire.Spans, wire.parse(sent[-1])).spans
    assert len(spans) == names
    embed = next(span for span in spans if span.name == "speaker_id.embed")
    assert embed.attributes == attributes
    assert embed.error == ("error.type" in attributes)


async def test_an_untraced_stream_sends_no_spans() -> None:
    svc = make_service(CountingEmbedder())
    socket = Socket()
    await svc._on_text(socket, open_(4))  # type: ignore[arg-type]  # pyright: ignore[reportPrivateUsage, reportArgumentType]
    await svc._on_text(socket, close(4))  # type: ignore[arg-type]  # pyright: ignore[reportPrivateUsage, reportArgumentType]
    assert len(socket.sent) == 2


async def test_a_cancelled_stream_is_dropped_without_an_answer() -> None:
    svc = make_service(CountingEmbedder())
    await ask(svc, open_(1))
    assert await ask(svc, wire.notification("embed.cancel", wire.StreamRef(stream=1))) is None
    answer = await ask(svc, close(1))
    assert answer is not None
    assert answer.error is not None


async def test_open_streams_are_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "MAX_STREAMS", 1)
    svc = make_service(CountingEmbedder())
    await ask(svc, open_(1))
    answer = await ask(svc, open_(2))
    assert answer is not None
    assert answer.error is not None
    assert answer.error.code == wire.INTERNAL_ERROR


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("nonsense", wire.INVALID_REQUEST),
        (wire.request(1, "embed.open"), wire.INVALID_PARAMS),
        (wire.request(1, "shutdown"), wire.METHOD_NOT_FOUND),
    ],
)
async def test_requests_it_cannot_serve_are_answered_with_errors(text: str, code: int) -> None:
    answer = await ask(make_service(), text)
    assert answer is not None
    assert answer.error is not None
    assert answer.error.code == code


async def test_without_a_model_or_with_a_failing_one_the_core_is_told(
    caplog: pytest.LogCaptureFixture,
) -> None:
    svc = make_service()
    await ask(svc, open_(1))
    answer = await ask(svc, close(1))
    assert answer is not None
    assert answer.error is not None
    assert answer.error.code == wire.NOT_READY
    failing = make_service(CountingEmbedder(fail=True))
    await ask(failing, open_(1))
    answer = await ask(failing, close(1))
    assert answer is not None
    assert answer.error is not None
    assert answer.error.code == wire.INTERNAL_ERROR
    assert "model crashed" not in caplog.text


async def test_a_response_from_the_core_needs_no_answer() -> None:
    assert await ask(make_service(), wire.result(5)) is None


async def test_it_backs_off_while_it_cannot_reach_the_core(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    delays: list[float] = []

    async def sleep(delay: float) -> None:
        delays.append(delay)
        if len(delays) == 8:
            raise asyncio.CancelledError

    monkeypatch.setattr(asyncio, "sleep", sleep)
    svc = SpeakerIdService(ServiceConfig(core_url="wss://127.0.0.1:9"))
    with pytest.raises(asyncio.CancelledError):
        await svc.run()  # no pairing: retries
    assert delays == [2.0, 4.0, 8.0, 16.0, 32.0, 60.0, 60.0, 60.0]


async def test_it_serves_nothing_until_the_core_welcomes_it() -> None:
    class Ws:
        def __init__(self, *replies: Any) -> None:
            self.replies = list(replies)
            self.sent: list[str] = []

        async def send_str(self, text: str) -> None:
            self.sent.append(text)

        async def receive(self, **_: float) -> Any:
            return self.replies.pop(0)

    refused = aiohttp.WSMessage(
        aiohttp.WSMsgType.TEXT, wire.error(1, wire.VERSION_MISMATCH, "wrong version"), None
    )
    closed = aiohttp.WSMessage(aiohttp.WSMsgType.CLOSE, None, None)
    svc = make_service()
    for reply in (refused, closed):
        ws = Ws(reply)
        assert not await svc._serve(ws)  # type: ignore[arg-type]  # pyright: ignore[reportPrivateUsage, reportArgumentType]
        hello = wire.params(wire.Hello, wire.parse(ws.sent[0]))
        assert (hello.kind, hello.status.state) == ("speaker_id", "down")
    assert not svc.connected.is_set()


# The wire format.


def test_audio_frames_carry_their_stream() -> None:
    assert wire.parse_audio_frame(wire.audio_frame(2**32 - 1, b"pcm")) == (2**32 - 1, b"pcm")
    with pytest.raises(wire.WireError):
        wire.parse_audio_frame(b"\x00\x01")


def test_wire_messages_are_checked() -> None:
    with pytest.raises(wire.WireError, match="JSON-RPC"):
        wire.parse(json.dumps({"jsonrpc": "1.0", "id": 1}))
    with pytest.raises(wire.WireError, match="invalid result"):
        wire.result_of(wire.Welcome, wire.parse(wire.result(1)))
    with pytest.raises(wire.WireError, match="invalid params"):
        wire.params(wire.OpenStream, wire.parse(wire.request(1, "embed.open")))
    with pytest.raises(ValueError, match="not both or neither"):
        wire.Embedding(vector=(1.0,), too_short=True)
    long = wire.parse(wire.error(1, wire.INTERNAL_ERROR, "x" * 2000))
    assert long.error is not None
    assert len(long.error.message) == 1000
    with pytest.raises(ValueError, match="pattern"):
        wire.OpenStream(stream=1, rate=16000, traceparent="not-a-trace")
    with pytest.raises(ValueError, match="ends before it starts"):
        wire.WireSpan(trace_id="0" * 32, span_id="0" * 16, name="x", start_ns=2, end_ns=1)
    # Fields a reader does not know are ignored (ADR-019 3).
    hello = wire.parse(
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "hello",
                "params": {
                    "kind": "speaker_id",
                    "version": "1",
                    "status": {"state": "ok", "new": 1},
                    "new": True,
                },
            }
        )
    )
    assert wire.params(wire.Hello, hello).status.state == "ok"


# The real model, when one is given.

MODELS = os.environ.get("SENESCHAL_TEST_MODEL_DIR")


@pytest.mark.skipif(not MODELS, reason="set SENESCHAL_TEST_MODEL_DIR to a folder with the models")
def test_the_real_model_embeds_speech_and_refuses_silence() -> None:
    folder = Path(MODELS or "")
    embedder = SherpaEmbedder(folder / DEFAULT_MODEL, folder / "silero_vad.onnx", 1, 1000)
    with pytest.raises(ValueError, match="voice activity model"):
        SherpaEmbedder(folder / DEFAULT_MODEL, folder / "missing.onnx", 1, 1000)
    silence = bytes(2 * RATE * 2)
    vector, speech_ms = embedder.embed(silence, RATE, 1)
    assert (vector, speech_ms) == (None, 0)
    speech = folder / "speech.wav"  # 16-bit, several seconds of one voice
    if speech.is_file():
        with wave.open(str(speech)) as w:
            audio, rate, channels = w.readframes(w.getnframes()), w.getframerate(), w.getnchannels()
        vector, speech_ms = embedder.embed(audio, rate, channels)
        assert vector is not None
        assert speech_ms >= 1000
        assert len(vector) > 100
        again, _ = embedder.embed(audio, rate, channels)
        assert again == vector


def test_it_is_released_with_the_core() -> None:
    """The core refuses a companion service of another version (ADR-019 7)."""
    root = Path(__file__).parents[2]
    projects = [
        tomllib.loads((root / folder / "pyproject.toml").read_text())["project"]["version"]
        for folder in ("server", "speaker-id", "wire")
    ]
    assert {__version__, core_version, *projects} == {core_version}
