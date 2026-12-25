"""Companion services: pairings, the core's WebSocket for them, and the speaker ID service
connected to a running core (design 4.3)."""

import asyncio
import json
import stat
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import aiohttp
import pytest

import seneschal_wire as wire
from seneschal import __version__
from seneschal.api import AudioFormat
from seneschal.core import app as core_app
from seneschal.core.app import Core
from seneschal.core.companions import LOCAL_NAME, PairingError, Pairings, in_use
from seneschal.core.schema import MIGRATIONS
from seneschal.core.storage import Database
from seneschal.transports.companion import CompanionUnavailable
from seneschal_speaker_id.config import Pairing as ServicePairing
from seneschal_speaker_id.config import ServiceConfig
from seneschal_speaker_id.service import SpeakerIdService
from tests.fakes.home_assistant import FakeHomeAssistant
from tests.test_admin_api import Api, make_config

# Pairings.


@pytest.fixture
async def pairings(tmp_path: Path) -> AsyncIterator[Pairings]:
    db = Database(tmp_path / "db.sqlite", MIGRATIONS)
    await db.open()
    yield Pairings(db)
    await db.close()


async def test_a_token_finds_its_pairing_and_is_stored_hashed(
    pairings: Pairings, tmp_path: Path
) -> None:
    pairing_id, token = await pairings.issue("speaker_id", "Upstairs")
    found = await pairings.find(token)
    assert found is not None
    assert (found.id, found.kind, found.name, found.local) == (
        pairing_id,
        "speaker_id",
        "Upstairs",
        False,
    )
    assert found.last_used_ms is not None
    assert await pairings.find("not-a-token") is None
    assert await pairings.find("") is None
    assert await pairings.find("x" * 300) is None
    assert token.encode() not in (tmp_path / "db.sqlite").read_bytes()


async def test_a_revoked_pairing_no_longer_admits(pairings: Pairings) -> None:
    pairing_id, token = await pairings.issue("speaker_id", "Upstairs")
    revoked = await pairings.revoke(pairing_id)
    assert revoked.id == pairing_id
    assert await pairings.find(token) is None
    assert await pairings.all() == []
    with pytest.raises(PairingError) as caught:
        await pairings.revoke(pairing_id)
    assert caught.value.code == "not_found"


async def test_pairing_locally_renews_the_token_and_keeps_the_pairing(
    pairings: Pairings, tmp_path: Path
) -> None:
    directory = tmp_path / "pairing"
    remote_id, _ = await pairings.issue("speaker_id", "Upstairs")
    path = await pairings.pair_locally(directory, "speaker_id", "AB:CD")
    first = json.loads(path.read_text())
    used = await pairings.find(first["token"])
    assert used is not None
    assert in_use(used)
    await pairings.pair_locally(directory, "speaker_id", "AB:CD")
    second = json.loads(path.read_text())
    assert path == directory / "speaker_id.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert second["fingerprint"] == "AB:CD"
    assert await pairings.find(first["token"]) is None
    listed = await pairings.all()
    assert [(p.id == remote_id, p.local, p.name) for p in listed] == [
        (True, False, "Upstairs"),
        (False, True, LOCAL_NAME),
    ]
    assert listed[1].id == used.id
    assert listed[1].last_used_ms is not None
    assert await pairings.find(second["token"]) is not None
    assert list(directory.iterdir()) == [path]


async def test_a_local_pairing_counts_once_a_service_has_used_it(
    pairings: Pairings, tmp_path: Path
) -> None:
    path = await pairings.pair_locally(tmp_path, "speaker_id", "AB:CD")
    [unused] = await pairings.all()
    assert not in_use(unused)
    await pairings.find(json.loads(path.read_text())["token"])
    [used] = await pairings.all()
    assert in_use(used)
    remote_id, _ = await pairings.issue("speaker_id", "Upstairs")
    assert in_use(next(p for p in await pairings.all() if p.id == remote_id))


# The core's side.


@pytest.fixture
async def core(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Api]:
    """A running core that pairs local companion services through `tmp_path / "pairing"`."""
    monkeypatch.setattr(core_app, "PANEL_DIR", None)
    ha = FakeHomeAssistant()
    await ha.start()
    ha.handlers["subscribe_events"] = lambda _msg: None
    config = make_config(tmp_path, ha).model_copy(update={"pairing_dir": tmp_path / "pairing"})
    c = Core(config)
    await c.start()
    jar = aiohttp.CookieJar(unsafe=True)
    async with aiohttp.ClientSession(cookie_jar=jar) as http:
        a = Api(c, ha, http)
        await a.set_up()
        yield a
    await c.stop()
    await ha.close()


def local_pairing(api: Api) -> dict[str, str]:
    path = api.core.config.pairing_dir
    assert path is not None
    return json.loads((path / "speaker_id.json").read_text())


def hello(version: str = __version__, state: str = "ok") -> str:
    status = wire.Status(state=state, model="test-model")  # type: ignore[arg-type]
    return wire.request(1, "hello", wire.Hello(kind="speaker_id", version=version, status=status))


async def connect(api: Api, token: str) -> aiohttp.ClientWebSocketResponse:
    fingerprint = api.core.certificate.fingerprint if api.core.certificate else ""
    return await api.http.ws_connect(
        api.base.replace("https", "wss") + wire.PATH,
        headers={"Authorization": f"Bearer {token}"},
        ssl=aiohttp.Fingerprint(bytes.fromhex(fingerprint.replace(":", ""))),
    )


async def wait_for(check: Callable[[], bool]) -> None:
    for _ in range(200):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("timed out")


async def test_the_core_pairs_the_service_on_its_host_at_start(core: Api) -> None:
    pairing = local_pairing(core)
    assert core.core.certificate is not None
    assert pairing["fingerprint"] == core.core.certificate.fingerprint
    status, data = await core.call("GET", "/api/admin/companions")
    assert status == 200
    assert data["version"] == __version__
    assert [(p["name"], p["local"]) for p in data["pairings"]] == [(LOCAL_NAME, True)]
    assert data["companions"][0] | {"kind": "speaker_id"} == data["companions"][0]
    assert not data["companions"][0]["connected"]
    # No service has used this host's pairing: speaker ID is not set up.
    assert not data["companions"][0]["paired"]
    assert "speaker_id" not in core.core.health().components
    ws = await connect(core, pairing["token"])
    await ws.send_str(hello())
    await ws.receive()
    await ws.close()
    await wait_for(lambda: core.core.companions.link("speaker_id") is None)
    # Once one has, its absence is a fault.
    assert core.core.health().components["speaker_id"].state == "down"
    _, data = await core.call("GET", "/api/admin/companions")
    assert data["companions"][0]["paired"]


async def test_no_pairing_means_no_health_component(core: Api) -> None:
    for p in await core.core.pairings.all():
        assert (await core.call("DELETE", f"/api/admin/companions/pairings/{p.id}"))[0] == 204
    assert "speaker_id" not in core.core.health().components


async def test_a_connection_without_a_pairing_is_refused_before_the_socket_opens(
    core: Api,
) -> None:
    with pytest.raises(aiohttp.WSServerHandshakeError) as caught:
        await connect(core, "not-a-token")
    assert caught.value.status == 401
    async with core.http.get(core.base + wire.PATH, ssl=False) as r:
        assert r.status == 401
        assert (await r.json())["error"]["code"] == "not_paired"


async def test_a_companion_is_welcomed_and_reports_its_health(core: Api) -> None:
    ws = await connect(core, local_pairing(core)["token"])
    await ws.send_str(hello(state="degraded"))
    welcome = wire.parse((await ws.receive()).data)
    assert wire.result_of(wire.Welcome, welcome).version == __version__
    health = core.core.health().components["speaker_id"]
    assert (health.state, health.reason) == ("degraded", "degraded")
    await ws.send_str(wire.notification("status", wire.Status(state="ok")))
    await wait_for(lambda: core.core.health().components["speaker_id"].state == "ok")
    await ws.send_str(wire.notification("status", wire.Status(state="down", reason="no model")))
    await wait_for(lambda: core.core.health().components["speaker_id"].state == "down")
    assert core.core.health().components["speaker_id"].reason == "no model"
    await ws.send_str("not json")  # ignored
    await ws.send_str(wire.notification("status"))  # no params: ignored
    _, data = await core.call("GET", "/api/admin/companions")
    companion = data["companions"][0]
    assert (companion["connected"], companion["version"], companion["state"]) == (
        True,
        __version__,
        "down",
    )
    _, audit = await core.call("GET", "/api/admin/audit")
    assert "companion.connect" in json.dumps(audit)
    await ws.close()
    await wait_for(lambda: core.core.companions.link("speaker_id") is None)


@pytest.mark.parametrize(
    ("first", "code", "refusal"),
    [
        (hello(version="0.0.0-other"), wire.VERSION_MISMATCH, "run the same version"),
        (wire.request(1, "status", wire.Status(state="ok")), wire.INVALID_REQUEST, None),
        ("[]", wire.INVALID_REQUEST, None),
    ],
)
async def test_a_companion_that_cannot_be_used_is_refused(
    core: Api, first: str, code: int, refusal: str | None
) -> None:
    ws = await connect(core, local_pairing(core)["token"])
    await ws.send_str(first)
    answer = wire.parse((await ws.receive()).data)
    assert answer.error is not None
    assert answer.error.code == code
    assert (await ws.receive()).type is aiohttp.WSMsgType.CLOSE
    reason = core.core.companions.refusals.get("speaker_id")
    if refusal is None:
        assert reason is None
    else:
        assert reason is not None
        assert refusal in reason
        assert refusal in (core.core.health().components["speaker_id"].reason or "")
        _, data = await core.call("GET", "/api/admin/companions")
        assert refusal in data["companions"][0]["refusal"]


async def test_a_companion_that_sends_no_text_first_is_dropped(core: Api) -> None:
    ws = await connect(core, local_pairing(core)["token"])
    await ws.send_bytes(b"\x00")
    assert (await ws.receive()).type is aiohttp.WSMsgType.CLOSE


async def test_a_companion_that_goes_as_it_is_welcomed_can_connect_again(
    core: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    companions = core.core.companions
    record = companions._audit  # pyright: ignore[reportPrivateUsage]

    async def lost(*_args: object) -> None:
        raise ConnectionResetError("Cannot write to closing transport")

    monkeypatch.setattr(companions, "_audit", lost)
    ws = await connect(core, local_pairing(core)["token"])
    await ws.send_str(hello())
    await ws.receive()
    assert (await ws.receive()).type is aiohttp.WSMsgType.CLOSE
    assert companions.link("speaker_id") is None
    monkeypatch.setattr(companions, "_audit", record)
    again = await connect(core, local_pairing(core)["token"])
    await again.send_str(hello())
    assert wire.parse((await again.receive()).data).error is None
    await again.close()


async def test_a_companion_pairing_revoked_as_it_connects_admits_no_one(core: Api) -> None:
    ws = await connect(core, local_pairing(core)["token"])
    [pairing] = await core.core.pairings.all()
    assert (await core.call("DELETE", f"/api/admin/companions/pairings/{pairing.id}"))[0] == 204
    await ws.send_str(hello())
    assert (await ws.receive()).type is aiohttp.WSMsgType.CLOSE
    assert core.core.companions.link("speaker_id") is None


async def test_only_one_companion_of_a_kind_is_connected(core: Api) -> None:
    _, created = await core.call(
        "POST", "/api/admin/companions/pairings", {"kind": "speaker_id", "name": "Spare"}
    )
    first = await connect(core, local_pairing(core)["token"])
    await first.send_str(hello())
    await first.receive()
    second = await connect(core, created["token"])
    await second.send_str(hello())
    answer = wire.parse((await second.receive()).data)
    assert answer.error is not None
    assert answer.error.code == wire.KIND_CONNECTED
    await first.close()


async def test_a_pairing_made_in_the_panel_connects_and_revoking_it_disconnects(
    core: Api,
) -> None:
    status, created = await core.call(
        "POST", "/api/admin/companions/pairings", {"kind": "speaker_id", "name": "Upstairs"}
    )
    assert status == 201
    assert created["fingerprint"] == local_pairing(core)["fingerprint"]
    assert created["pairing"]["name"] == "Upstairs"
    _, listed = await core.call("GET", "/api/admin/companions")
    assert "token" not in json.dumps(listed["pairings"])
    ws = await connect(core, created["token"])
    await ws.send_str(hello())
    await ws.receive()
    pairing_id = created["pairing"]["id"]
    assert (await core.call("DELETE", f"/api/admin/companions/pairings/{pairing_id}"))[0] == 204
    assert (await ws.receive()).type in {aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED}
    await wait_for(lambda: core.core.companions.link("speaker_id") is None)
    status, data = await core.call("DELETE", f"/api/admin/companions/pairings/{pairing_id}")
    assert (status, data["error"]["code"]) == (404, "not_found")
    _, audit = await core.call("GET", "/api/admin/audit")
    assert {"companion.pair", "companion.unpair"} <= set(json.dumps(audit).split('"'))


async def test_a_pairing_needs_a_known_kind_and_a_name(core: Api) -> None:
    for payload in ({"kind": "speaker_id", "name": ""}, {"kind": "other", "name": "x"}):
        status, _ = await core.call("POST", "/api/admin/companions/pairings", payload)
        assert status == 422


# Embedding through a connected companion.


class FakeCompanion:
    """A companion service that answers embed requests as a test tells it to."""

    def __init__(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        self.ws = ws
        self.audio: dict[int, bytes] = {}
        self.answers: dict[str, Callable[[wire.Envelope], str | None]] = {}
        self.task = asyncio.create_task(self.serve())

    async def serve(self) -> None:
        async for message in self.ws:
            if message.type is aiohttp.WSMsgType.BINARY:
                number, pcm = wire.parse_audio_frame(message.data)
                self.audio[number] = self.audio.get(number, b"") + pcm
            elif message.type is aiohttp.WSMsgType.TEXT:
                envelope = wire.parse(message.data)
                answer = self.answers.get(envelope.method or "", lambda m: wire.result(m.id or 0))
                text = answer(envelope)
                if text is not None and envelope.id is not None:
                    await self.ws.send_str(text)


@pytest.fixture
async def companion(core: Api) -> AsyncIterator[FakeCompanion]:
    ws = await connect(core, local_pairing(core)["token"])
    await ws.send_str(hello())
    await ws.receive()
    fake = FakeCompanion(ws)
    yield fake
    await ws.close()
    await fake.task


async def test_an_utterance_is_streamed_and_embedded(core: Api, companion: FakeCompanion) -> None:
    companion.answers["embed.close"] = lambda m: wire.result(
        m.id or 0, wire.Embedding(vector=(0.5, -0.5), speech_ms=1200)
    )
    stream = await core.core.companions.open_stream(16000, 2, 1)
    await stream.feed(b"\x01\x00" * 10)
    await stream.feed(b"\x02\x00" * 10)
    embedding = await stream.close()
    assert embedding == wire.Embedding(vector=(0.5, -0.5), speech_ms=1200)
    assert companion.audio[stream.number] == b"\x01\x00" * 10 + b"\x02\x00" * 10
    await stream.feed(b"late")  # after close: not sent
    await stream.cancel()  # after close: nothing to cancel
    assert len(companion.audio[stream.number]) == 40


async def test_a_cancelled_stream_is_dropped(core: Api, companion: FakeCompanion) -> None:
    cancelled: list[int] = []

    def cancel(message: wire.Envelope) -> None:
        cancelled.append(wire.params(wire.StreamRef, message).stream)

    companion.answers["embed.cancel"] = cancel
    stream = await core.core.companions.open_stream(16000, 2, 1)
    await stream.cancel()
    await wait_for(lambda: cancelled == [stream.number])


def refuse(m: wire.Envelope) -> str:
    return wire.error(m.id, wire.NOT_READY, "no model yet")


def not_an_embedding(m: wire.Envelope) -> str:
    return wire.result(m.id or 0, wire.Status(state="ok"))


def silent(_m: wire.Envelope) -> None:
    """No answer: the call times out."""


@pytest.mark.parametrize("answer", [refuse, not_an_embedding, silent])
async def test_a_failed_embedding_says_the_companion_is_unavailable(
    core: Api,
    companion: FakeCompanion,
    monkeypatch: pytest.MonkeyPatch,
    answer: Callable[[wire.Envelope], Any],
) -> None:
    companion.answers["embed.close"] = answer
    stream = await core.core.companions.open_stream(16000, 2, 1)
    # Only the close is meant to time out; opening keeps the full timeout, as a slow runner
    # may take longer than this short one to answer it.
    monkeypatch.setattr("seneschal.transports.companion.EMBED_TIMEOUT_S", 0.2)
    with pytest.raises(CompanionUnavailable):
        await stream.close()


async def test_no_stream_opens_without_a_ready_companion(core: Api) -> None:
    with pytest.raises(CompanionUnavailable, match="no speaker ID service"):
        await core.core.companions.open_stream(16000, 2, 1)


async def test_a_request_does_not_wait_long_for_a_slow_service(
    core: Api, companion: FakeCompanion, monkeypatch: pytest.MonkeyPatch
) -> None:
    await companion.ws.send_str(
        wire.notification("status", wire.Status(state="ok", model="test-model"))
    )
    await wait_for(lambda: core.core.identity._model() is not None)  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr("seneschal.core.identity.REQUEST_OPEN_S", 0.1)
    cancelled: list[wire.Envelope] = []
    companion.answers["embed.open"] = silent
    companion.answers["embed.cancel"] = cancelled.append
    async with asyncio.timeout(2):
        utterance = await core.core.identity.listen(
            "isabeau", AudioFormat(rate=16000, width=2, channels=1)
        )
        await utterance.feed(b"\0\0")
    await wait_for(lambda: len(cancelled) == 1)


async def test_a_stream_needs_16_bit_audio(core: Api, companion: FakeCompanion) -> None:
    with pytest.raises(CompanionUnavailable, match="8-bit"):
        await core.core.companions.open_stream(16000, 1, 1)
    await companion.ws.send_str(wire.notification("status", wire.Status(state="down")))
    await wait_for(lambda: core.core.health().components["speaker_id"].state == "down")
    with pytest.raises(CompanionUnavailable, match="no speaker ID service"):
        await core.core.companions.open_stream(16000, 2, 1)


async def test_a_dropped_connection_fails_the_waiting_call(
    core: Api, companion: FakeCompanion
) -> None:
    companion.answers["embed.close"] = lambda _m: None
    stream = await core.core.companions.open_stream(16000, 2, 1)
    closing = asyncio.create_task(stream.close())
    await asyncio.sleep(0.05)
    await companion.ws.close()
    with pytest.raises(CompanionUnavailable):
        await closing


async def test_spans_only_of_the_cores_own_traces_are_taken(
    core: Api, companion: FakeCompanion
) -> None:
    tracer = core.core.tracing.tracer
    with tracer.start_as_current_span("listen") as listen:
        stream = await core.core.companions.open_stream(16000, 2, 1)
    context = listen.get_span_context()
    await stream.cancel()

    def span(trace_id: str, name: str = "speaker_id.embed") -> wire.WireSpan:
        return wire.WireSpan(
            trace_id=trace_id,
            span_id="1" * 16,
            parent_id=f"{context.span_id:016x}",
            name=name,
            start_ns=1,
            end_ns=2,
            attributes={"seneschal.outcome": "speaker_id.embedded", "speaker": "nobody"},
        )

    ours = f"{context.trace_id:032x}"
    spans = (span("f" * 32), span(ours, "speaker_id.other"), span(ours))
    await companion.ws.send_str(wire.notification("spans", wire.Spans(spans=spans)))
    bad = {"jsonrpc": "2.0", "method": "spans", "params": {"spans": "not spans"}}
    await companion.ws.send_str(json.dumps(bad))
    tracing = core.core.tracing

    async def stored() -> list[str]:
        await tracing.flush()
        return [s.name for s in await tracing.spans(ours)]

    for _ in range(50):
        if "speaker_id.embed" in await stored():
            break
        await asyncio.sleep(0.02)
    assert sorted(await stored()) == ["listen", "speaker_id.embed"]
    (embed,) = [s for s in await tracing.spans(ours) if s.name == "speaker_id.embed"]
    assert embed.attributes == {"seneschal.outcome": "speaker_id.embedded"}
    assert embed.parent_id == f"{context.span_id:016x}"
    assert await tracing.spans("f" * 32) == []


# The speaker ID service against a running core.


class FixedEmbedder:
    def __init__(self) -> None:
        self.calls: list[tuple[int, int, int]] = []

    def embed(self, pcm: bytes, rate: int, channels: int) -> tuple[list[float] | None, int]:
        self.calls.append((len(pcm), rate, channels))
        if len(pcm) < 100:
            return None, 10
        return [0.25, 0.75], 1500


async def test_the_speaker_id_service_connects_and_embeds(core: Api) -> None:
    pairing = core.core.config.pairing_dir
    assert pairing is not None
    config = ServiceConfig(
        core_url=core.base.replace("https", "wss"), pairing_file=pairing / "speaker_id.json"
    )
    embedder = FixedEmbedder()
    service = SpeakerIdService(config, lambda: embedder)
    await service.set_status(wire.Status(state="ok", model="test-model"))
    task = asyncio.create_task(service.run())
    try:
        await asyncio.wait_for(service.connected.wait(), 5)
        assert core.core.health().components["speaker_id"].state == "ok"
        stream = await core.core.companions.open_stream(48000, 2, 2)
        await stream.feed(b"\x00" * 400)
        assert await stream.close() == wire.Embedding(vector=(0.25, 0.75), speech_ms=1500)
        short = await core.core.companions.open_stream(16000, 2, 1)
        await short.feed(b"\x00" * 10)
        assert await short.close() == wire.Embedding(too_short=True, speech_ms=10)
        assert embedder.calls == [(400, 48000, 2), (10, 16000, 1)]
        await service.set_status(wire.Status(state="degraded", reason="slow", model="m"))
        await wait_for(lambda: core.core.health().components["speaker_id"].state == "degraded")
        # A stream opened inside a span comes back with the service's own spans (ADR-022).
        with core.core.tracing.tracer.start_as_current_span("listen") as listen:
            traced = await core.core.companions.open_stream(16000, 2, 1)
            await traced.feed(b"\x00" * 400)
            await traced.close()
        trace_id = f"{listen.get_span_context().trace_id:032x}"

        async def names() -> list[str]:
            await core.core.tracing.flush()
            return [s.name for s in await core.core.tracing.spans(trace_id)]

        for _ in range(100):
            if len(await names()) == 3:
                break
            await asyncio.sleep(0.02)
        assert await names() == ["listen", "speaker_id.embed", "speaker_id.model"]
        text = core.core.metrics.exposition().decode()
        assert 'seneschal_companion_connections_total{kind="speaker_id"} 1.0' in text
        assert 'seneschal_step_duration_seconds_count{step="speaker_id.model"} 1.0' in text
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_the_speaker_id_service_is_refused_with_a_wrong_token(core: Api) -> None:
    fingerprint = local_pairing(core)["fingerprint"]
    config = ServiceConfig(
        core_url=core.base.replace("https", "wss"),
        pairing=ServicePairing(token="x" * 32, fingerprint=fingerprint),
    )
    service = SpeakerIdService(config)
    with pytest.raises(aiohttp.WSServerHandshakeError):
        await service._connect(config.read_pairing())  # pyright: ignore[reportPrivateUsage]


async def test_the_speaker_id_service_refuses_a_core_with_another_certificate(
    core: Api,
) -> None:
    config = ServiceConfig(
        core_url=core.base.replace("https", "wss"),
        pairing=ServicePairing(token=local_pairing(core)["token"], fingerprint="AB:" * 31 + "AB"),
    )
    service = SpeakerIdService(config)
    with pytest.raises(aiohttp.ServerFingerprintMismatch):
        await service._connect(config.read_pairing())  # pyright: ignore[reportPrivateUsage]
    assert core.core.companions.link("speaker_id") is None
