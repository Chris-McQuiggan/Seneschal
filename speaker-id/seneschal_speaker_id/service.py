"""The speaker ID service's connection to the core (design 4.3).

It connects out over WSS with the core's certificate pinned, says hello with its version and
health, then answers the core's embedding requests. It reconnects with backoff from 1 s to 60 s,
and keeps no audio or embedding once it has answered (design 13).

When the core sends a stream with its trace context, the service times its own work and sends
the spans back once it has answered (ADR-022 1): `speaker_id.embed` from the stream's opening to
its answer, and `speaker_id.model` for the model's part. They carry the outcome and an error's
type, never audio, a vector or anything about the speaker.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import aiohttp

import seneschal_wire as wire
from seneschal_speaker_id import __version__
from seneschal_speaker_id.config import ConfigError, Pairing, ServiceConfig
from seneschal_speaker_id.embedder import Embedder

log = logging.getLogger(__name__)

HEARTBEAT_S = 15.0
BACKOFF_MIN_S = 1.0
BACKOFF_MAX_S = 60.0
#: The most audio one stream keeps: 30 s at 48 kHz in stereo. More is dropped.
MAX_STREAM_BYTES = 30 * 48000 * 2 * 2
MAX_STREAMS = 16


EMBEDDED = "speaker_id.embedded"
TOO_SHORT = "speaker_id.too_short"


@dataclass
class _Stream:
    spec: wire.OpenStream
    audio: bytearray = field(default_factory=bytearray)
    opened_ns: int = field(default_factory=time.time_ns)


@dataclass
class _Trace:
    """The spans one stream's answer makes, under the core's span."""

    trace_id: str
    parent_id: str
    #: The stream's own span, the parent of the spans inside it.
    root_id: str = field(default_factory=lambda: secrets.token_hex(8))
    spans: list[wire.WireSpan] = field(default_factory=list[wire.WireSpan])

    @classmethod
    def of(cls, traceparent: str | None) -> _Trace | None:
        if traceparent is None:
            return None
        _version, trace_id, parent_id, _flags = traceparent.split("-")
        return cls(trace_id, parent_id)

    def add(
        self, name: str, start_ns: int, outcome: str | None = None, error: str | None = None
    ) -> None:
        """A span inside the stream's, or the stream's own when it is `speaker_id.embed`."""
        root = name == "speaker_id.embed"
        attributes: dict[str, wire.AttributeValue] = {}
        if outcome is not None:
            attributes["seneschal.outcome"] = outcome
        if error is not None:
            attributes["error.type"] = error
        self.spans.append(
            wire.WireSpan(
                trace_id=self.trace_id,
                span_id=self.root_id if root else secrets.token_hex(8),
                parent_id=self.parent_id if root else self.root_id,
                name=name,
                start_ns=start_ns,
                end_ns=max(start_ns, time.time_ns()),
                error=error is not None,
                attributes=attributes,
            )
        )


class SpeakerIdService:
    def __init__(
        self, config: ServiceConfig, embedder: Callable[[], Embedder | None] = lambda: None
    ) -> None:
        self.config = config
        self._embedder = embedder
        self.status = wire.Status(state="down", reason="starting", model=config.model)
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._streams: dict[int, _Stream] = {}
        self._lock = asyncio.Lock()
        self._spans: list[wire.WireSpan] = []
        self.connected = asyncio.Event()

    async def set_status(self, status: wire.Status) -> None:
        if status == self.status:
            return
        self.status = status
        if self._ws is not None and not self._ws.closed:
            with contextlib.suppress(ConnectionError, RuntimeError):
                await self._ws.send_str(wire.notification("status", status))

    async def run(self) -> None:
        """Connect, serve and reconnect until cancelled."""
        delay = BACKOFF_MIN_S
        while True:
            try:
                pairing = self.config.read_pairing()
                welcomed = await self._connect(pairing)
            except ConfigError as err:
                log.warning("not paired with the core yet: %s", err)
                welcomed = False
            except (aiohttp.ClientError, OSError, TimeoutError) as err:
                log.warning("cannot reach the core: %s", type(err).__name__)
                welcomed = False
            except wire.WireError as err:
                log.warning("the core's answer was not understood: %s", err)
                welcomed = False
            delay = BACKOFF_MIN_S if welcomed else min(delay * 2, BACKOFF_MAX_S)
            await asyncio.sleep(delay)

    async def _connect(self, pairing: Pairing) -> bool:
        """One connection; True if the core welcomed this service."""
        digest = bytes.fromhex(pairing.fingerprint.replace(":", ""))
        async with (
            aiohttp.ClientSession() as session,
            session.ws_connect(
                self.config.core_url + wire.PATH,
                ssl=aiohttp.Fingerprint(digest),
                headers={"Authorization": f"Bearer {pairing.token}"},
                heartbeat=HEARTBEAT_S,
                max_msg_size=4 * 1024**2,
            ) as ws,
        ):
            self._ws = ws
            try:
                return await self._serve(ws)
            finally:
                self._ws = None
                self._streams.clear()
                self._spans.clear()
                self.connected.clear()

    async def _serve(self, ws: aiohttp.ClientWebSocketResponse) -> bool:
        hello = wire.Hello(kind=wire.SPEAKER_ID, version=__version__, status=self.status)
        await ws.send_str(wire.request(1, "hello", hello))
        reply = await ws.receive(timeout=10)
        if reply.type is not aiohttp.WSMsgType.TEXT:
            log.warning("the core closed the connection before welcoming this service")
            return False
        answer = wire.parse(reply.data)
        if answer.error is not None:
            log.error("the core refused this service: %s", answer.error.message)
            return False
        welcome = wire.result_of(wire.Welcome, answer)
        log.info("connected to the core (Seneschal %s)", welcome.version)
        self.connected.set()
        async for message in ws:
            if message.type is aiohttp.WSMsgType.TEXT:
                await self._on_text(ws, message.data)
            elif message.type is aiohttp.WSMsgType.BINARY:
                self._on_audio(message.data)
            elif message.type is aiohttp.WSMsgType.ERROR:
                break
        log.warning("the connection to the core closed")
        return True

    def _on_audio(self, frame: bytes) -> None:
        try:
            number, pcm = wire.parse_audio_frame(frame)
        except wire.WireError:
            return
        stream = self._streams.get(number)
        if stream is None:
            return
        room = MAX_STREAM_BYTES - len(stream.audio)
        if room > 0:
            stream.audio += pcm[:room]

    async def _on_text(self, ws: aiohttp.ClientWebSocketResponse, text: str) -> None:
        try:
            message = wire.parse(text)
        except wire.WireError as err:
            await ws.send_str(wire.error(None, wire.INVALID_REQUEST, str(err)))
            return
        if message.method is None:
            return  # a response: this service sends no requests after hello
        try:
            reply = await self._dispatch(message)
        except wire.WireError as err:
            reply = wire.error(message.id, wire.INVALID_PARAMS, str(err))
        if message.id is not None and reply is not None:
            await ws.send_str(reply)
        spans, self._spans = self._spans, []
        if spans:
            with contextlib.suppress(ConnectionError, RuntimeError):
                await ws.send_str(wire.notification("spans", wire.Spans(spans=tuple(spans))))

    async def _dispatch(self, message: wire.Envelope) -> str | None:
        if message.method == "embed.open":
            spec = wire.params(wire.OpenStream, message)
            if len(self._streams) >= MAX_STREAMS and spec.stream not in self._streams:
                return wire.error(message.id, wire.INTERNAL_ERROR, "too many open streams")
            self._streams[spec.stream] = _Stream(spec)
            return wire.result(message.id or 0)
        if message.method == "embed.cancel":
            self._streams.pop(wire.params(wire.StreamRef, message).stream, None)
            return None
        if message.method == "embed.close":
            ref = wire.params(wire.StreamRef, message)
            stream = self._streams.pop(ref.stream, None)
            if stream is None:
                return wire.error(message.id, wire.UNKNOWN_STREAM, "no such stream")
            return await self._embed(message.id or 0, stream)
        return wire.error(message.id, wire.METHOD_NOT_FOUND, f"no method {message.method}")

    async def _embed(self, id_: int, stream: _Stream) -> str:
        trace = _Trace.of(stream.spec.traceparent)
        reply, outcome, error = await self._answer(id_, stream, trace)
        if trace is not None:
            trace.add("speaker_id.embed", stream.opened_ns, outcome, error)
            self._spans.extend(trace.spans)
        return reply

    async def _answer(
        self, id_: int, stream: _Stream, trace: _Trace | None
    ) -> tuple[str, str | None, str | None]:
        """The reply, with the outcome or the error type for the stream's span."""
        embedder = self._embedder()
        if embedder is None:
            reply = wire.error(id_, wire.NOT_READY, self.status.reason or "no model yet")
            return reply, None, "not_ready"
        audio, stream.audio = bytes(stream.audio), bytearray()
        try:
            async with self._lock:
                started = time.time_ns()
                try:
                    vector, speech_ms = await asyncio.to_thread(
                        embedder.embed, audio, stream.spec.rate, stream.spec.channels
                    )
                except Exception as err:
                    if trace is not None:
                        trace.add("speaker_id.model", started, error=type(err).__name__)
                    raise
                if trace is not None:
                    trace.add("speaker_id.model", started)
        except Exception as err:
            log.error("embedding failed: %s", type(err).__name__)
            return (
                wire.error(id_, wire.INTERNAL_ERROR, "embedding failed"),
                None,
                type(err).__name__,
            )
        finally:
            del audio
        if vector is None:
            reply = wire.result(id_, wire.Embedding(too_short=True, speech_ms=speech_ms))
            return reply, TOO_SHORT, None
        reply = wire.result(id_, wire.Embedding(vector=tuple(vector), speech_ms=speech_ms))
        return reply, EMBEDDED, None
