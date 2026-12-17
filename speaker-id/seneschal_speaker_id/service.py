"""The speaker ID service's connection to the core (design 4.3).

It connects out over WSS with the core's certificate pinned, says hello with its version and
health, then answers the core's embedding requests. It reconnects with backoff from 1 s to 60 s,
and keeps no audio or embedding once it has answered (design 13).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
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


@dataclass
class _Stream:
    spec: wire.OpenStream
    audio: bytearray = field(default_factory=bytearray)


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
        embedder = self._embedder()
        if embedder is None:
            return wire.error(id_, wire.NOT_READY, self.status.reason or "no model yet")
        audio, stream.audio = bytes(stream.audio), bytearray()
        try:
            async with self._lock:
                vector, speech_ms = await asyncio.to_thread(
                    embedder.embed, audio, stream.spec.rate, stream.spec.channels
                )
        except Exception as err:
            log.error("embedding failed: %s", type(err).__name__)
            return wire.error(id_, wire.INTERNAL_ERROR, "embedding failed")
        finally:
            del audio
        if vector is None:
            return wire.result(id_, wire.Embedding(too_short=True, speech_ms=speech_ms))
        return wire.result(id_, wire.Embedding(vector=tuple(vector), speech_ms=speech_ms))
