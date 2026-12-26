"""Companion services' connections to the core (design 4.3; ADR-003, ADR-012).

A companion service connects to `wire.PATH` on the core's HTTPS port with its pairing token. The
core checks the token before the WebSocket opens, then expects `hello`: a companion service of
another kind than its pairing, of another version than the core, or of a kind already connected
is refused with the reason, which the panel shows. One companion service of each kind is
connected at a time; while none is, its kind's health is `down` and its fallback applies.

A stream opened inside a span carries that span's trace context, and the spans the companion
service sends back are handed to `on_spans` (ADR-022 1).
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import logging
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from aiohttp import WSMsgType, web
from opentelemetry import trace
from whenever import Instant

import seneschal_wire as wire
from seneschal import __version__
from seneschal.api import Health
from seneschal.core.companions import Pairing, Pairings

log = logging.getLogger(__name__)

HELLO_TIMEOUT_S = 10.0
HEARTBEAT_S = 15.0
#: How long an embedding may take once its stream is closed.
EMBED_TIMEOUT_S = 5.0
#: How long a request waits for its stream to open: its transcription waits too.
REQUEST_OPEN_S = 1.0
#: Traces whose spans a companion service may still send: those of its latest streams.
TRACES_OPEN = 64


class CompanionUnavailable(Exception):
    """No companion service of the kind is connected, or it could not answer."""


@dataclass(frozen=True)
class CompanionInfo:
    """A connected companion service, as the panel sees it."""

    kind: wire.Kind
    pairing_id: int
    version: str
    address: str
    connected_ms: int
    status: wire.Status


class Link:
    """One connected companion service."""

    def __init__(
        self, ws: web.WebSocketResponse, pairing: Pairing, hello: wire.Hello, address: str
    ) -> None:
        self.ws = ws
        self.pairing = pairing
        self.version = hello.version
        self.status = hello.status
        self.address = address
        self.connected_ms = Instant.now().timestamp(unit="millisecond")
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future[wire.Envelope]] = {}

    def info(self) -> CompanionInfo:
        return CompanionInfo(
            kind=self.pairing.kind,
            pairing_id=self.pairing.id,
            version=self.version,
            address=self.address,
            connected_ms=self.connected_ms,
            status=self.status,
        )

    async def call(self, method: str, message: wire.Message, timeout_s: float) -> wire.Envelope:
        id_ = next(self._ids)
        future: asyncio.Future[wire.Envelope] = asyncio.get_running_loop().create_future()
        self._pending[id_] = future
        try:
            await self.ws.send_str(wire.request(id_, method, message))
            answer = await asyncio.wait_for(future, timeout_s)
        except (ConnectionError, RuntimeError, TimeoutError) as err:
            raise CompanionUnavailable(f"{method} got no answer: {type(err).__name__}") from err
        finally:
            self._pending.pop(id_, None)
        if answer.error is not None:
            raise CompanionUnavailable(f"{method} failed: {answer.error.message}")
        return answer

    async def notify(self, method: str, message: wire.Message) -> None:
        with contextlib.suppress(ConnectionError, RuntimeError):
            await self.ws.send_str(wire.notification(method, message))

    async def send_audio(self, stream: int, pcm: bytes) -> None:
        try:
            await self.ws.send_bytes(wire.audio_frame(stream, pcm))
        except (ConnectionError, RuntimeError) as err:
            raise CompanionUnavailable("the connection closed") from err

    def answered(self, message: wire.Envelope) -> None:
        future = self._pending.get(message.id) if message.id is not None else None
        if future is not None and not future.done():
            future.set_result(message)

    def closed(self) -> None:
        for future in self._pending.values():
            if not future.done():
                future.set_exception(ConnectionError("closed"))


class EmbeddingStream:
    """One utterance's audio on its way to the speaker ID service."""

    def __init__(self, link: Link, number: int) -> None:
        self._link = link
        self.number = number
        self._done = False

    async def feed(self, pcm: bytes) -> None:
        if not self._done:
            await self._link.send_audio(self.number, pcm)

    async def close(self) -> wire.Embedding:
        """The embedding, or one marked `too_short`; raises CompanionUnavailable."""
        self._done = True
        answer = await self._link.call(
            "embed.close", wire.StreamRef(stream=self.number), EMBED_TIMEOUT_S
        )
        try:
            return wire.result_of(wire.Embedding, answer)
        except wire.WireError as err:
            raise CompanionUnavailable(str(err)) from err

    async def cancel(self) -> None:
        if not self._done:
            self._done = True
            await self._link.notify("embed.cancel", wire.StreamRef(stream=self.number))


class Companions:
    """The connected companion services, and the route they connect to."""

    def __init__(
        self,
        pairings: Pairings,
        audit: Callable[[str, str, dict[str, object]], Awaitable[None]],
        on_paired: Callable[[], Awaitable[None]] | None = None,
        *,
        on_spans: Callable[[wire.Kind, Sequence[wire.WireSpan]], object] | None = None,
        on_connect: Callable[[wire.Kind], None] | None = None,
    ) -> None:
        self._pairings = pairings
        self._audit = audit
        #: Called when a companion service shows a valid pairing, welcomed or not.
        self._on_paired = on_paired
        self._links: dict[wire.Kind, Link] = {}
        #: Why the last companion service of a kind was refused, until one is welcomed.
        self.refusals: dict[wire.Kind, str] = {}
        self._streams = itertools.count(1)
        #: Given the spans a companion service sends, with its kind.
        self._on_spans = on_spans
        #: Told each time a companion service is welcomed, with its kind.
        self._on_connect = on_connect
        self._traces: deque[str] = deque(maxlen=TRACES_OPEN)

    def add_to(self, app: web.Application) -> None:
        app.router.add_get(wire.PATH, self.handle)

    def link(self, kind: wire.Kind) -> Link | None:
        return self._links.get(kind)

    def info(self, kind: wire.Kind) -> CompanionInfo | None:
        link = self._links.get(kind)
        return None if link is None else link.info()

    def health(self, kind: wire.Kind, paired: bool) -> Health | None:
        """The kind's health: its service's own while connected, `down` while a pairing exists
        and none is, and None when it is not set up."""
        link = self._links.get(kind)
        if link is not None:
            status = link.status
            reason = status.reason or None
            if status.state == "ok":
                return Health.ok()
            if status.state == "degraded":
                return Health.degraded(reason or "degraded")
            return Health.down(reason or "down")
        if not paired:
            return None
        return Health.down(self.refusals.get(kind) or "not connected")

    async def open_stream(
        self, rate: int, width: int, channels: int, timeout_s: float = EMBED_TIMEOUT_S
    ) -> EmbeddingStream:
        """A new embedding stream on the speaker ID service; raises CompanionUnavailable."""
        link = self._links.get(wire.SPEAKER_ID)
        if link is None or link.status.state == "down":
            raise CompanionUnavailable("no speaker ID service is ready")
        if width != 2:
            raise CompanionUnavailable(f"{width * 8}-bit audio is not supported")
        number = next(self._streams) % wire.MAX_STREAM or 1
        traceparent = _traceparent()
        if traceparent is not None:
            self._traces.append(traceparent.split("-")[1])
        spec = wire.OpenStream(
            stream=number, rate=rate, width=2, channels=channels, traceparent=traceparent
        )
        stream = EmbeddingStream(link, number)
        try:
            await link.call("embed.open", spec, timeout_s)
        except CompanionUnavailable:
            await stream.cancel()  # the service may still open it, late
            raise
        return stream

    async def disconnect(self, pairing_id: int) -> None:
        """Close the connection that uses a pairing, once the pairing is revoked."""
        for link in list(self._links.values()):
            if link.pairing.id == pairing_id:
                await link.ws.close()

    async def close(self) -> None:
        for link in list(self._links.values()):
            await link.ws.close()

    async def handle(self, request: web.Request) -> web.StreamResponse:
        auth = request.headers.get("Authorization", "")
        token = auth.removeprefix("Bearer ").strip() if auth.startswith("Bearer ") else ""
        pairing = await self._pairings.find(token)
        if pairing is None:
            log.warning("a companion service with no valid pairing was refused")
            return web.json_response(
                {"error": {"code": "not_paired", "message": "Not paired with this core."}},
                status=401,
            )
        if self._on_paired is not None:
            await self._on_paired()
        ws = web.WebSocketResponse(heartbeat=HEARTBEAT_S, max_msg_size=4 * 1024**2)
        await ws.prepare(request)
        link = await self._welcome(ws, pairing, request.remote or "unknown")
        if link is None:
            await ws.close()
            return ws
        try:
            async for message in ws:
                if message.type is WSMsgType.TEXT:
                    self._on_text(link, message.data)
                elif message.type is WSMsgType.ERROR:
                    break
        finally:
            self._left(link)
        return ws

    def _left(self, link: Link) -> None:
        """Note that a service has gone, so that one of its kind can connect again."""
        kind = link.pairing.kind
        link.closed()
        if self._links.get(kind) is link:
            del self._links[kind]
        log.info("the %s service disconnected", kind)

    async def _welcome(
        self, ws: web.WebSocketResponse, pairing: Pairing, address: str
    ) -> Link | None:
        try:
            first = await ws.receive(timeout=HELLO_TIMEOUT_S)
        except TimeoutError:
            return None
        if first.type is not WSMsgType.TEXT:
            return None
        try:
            message = wire.parse(first.data)
            if message.method != "hello":
                raise wire.WireError("the first message must be hello")
            hello = wire.params(wire.Hello, message)
        except wire.WireError as err:
            await ws.send_str(wire.error(None, wire.INVALID_REQUEST, str(err)))
            return None
        refusal = self._refusal(pairing, hello)
        if refusal is not None:
            code, reason = refusal
            self.refusals[pairing.kind] = reason
            log.warning("a %s service was refused: %s", pairing.kind, reason)
            await ws.send_str(wire.error(message.id, code, reason))
            return None
        link = Link(ws, pairing, hello, address)
        self._links[pairing.kind] = link
        self.refusals.pop(pairing.kind, None)
        try:
            if all(p.id != pairing.id for p in await self._pairings.all()):
                raise ConnectionError("the pairing was revoked while it connected")
            await ws.send_str(wire.result(message.id or 0, wire.Welcome(version=__version__)))
            log.info("the %s service %s connected", pairing.kind, hello.version)
            await self._audit(
                "companion",
                "companion.connect",
                {"kind": pairing.kind, "pairing": pairing.id, "version": hello.version},
            )
        except ConnectionError as err:
            log.info("the %s service went before it was welcomed: %s", pairing.kind, err)
            self._left(link)
            return None
        except BaseException:
            self._left(link)
            raise
        if self._on_connect is not None:
            self._on_connect(pairing.kind)
        return link

    def _refusal(self, pairing: Pairing, hello: wire.Hello) -> tuple[int, str] | None:
        if hello.kind != pairing.kind:
            return wire.INVALID_PARAMS, f"paired as {pairing.kind}, but says it is {hello.kind}"
        if hello.version != __version__:
            return (
                wire.VERSION_MISMATCH,
                f"version {hello.version} cannot be used with this core, {__version__}: "
                "run the same version as the core",
            )
        if pairing.kind in self._links:
            return wire.KIND_CONNECTED, f"another {pairing.kind} service is already connected"
        return None

    def _on_text(self, link: Link, text: str) -> None:
        try:
            message = wire.parse(text)
        except wire.WireError:
            return
        if message.method == "status":
            try:
                link.status = wire.params(wire.Status, message)
            except wire.WireError:
                return
            return
        if message.method == "spans":
            try:
                spans = wire.params(wire.Spans, message).spans
            except wire.WireError:
                return
            # Only spans of a trace the core handed this service are taken.
            spans = [span for span in spans if span.trace_id in self._traces]
            if spans and self._on_spans is not None:
                self._on_spans(link.pairing.kind, spans)
            return
        if message.method is None:
            link.answered(message)


def _traceparent() -> str | None:
    """The current span's W3C trace context, if a span is current."""
    context = trace.get_current_span().get_span_context()
    if not context.is_valid:
        return None
    return f"00-{context.trace_id:032x}-{context.span_id:016x}-{int(context.trace_flags):02x}"
