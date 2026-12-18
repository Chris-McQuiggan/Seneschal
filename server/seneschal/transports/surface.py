"""Display clients' connections to the core: the Surface API (design 12; ADR-009, ADR-019).

A display client connects to `surface.PATH` on the core's HTTPS port with its pairing token. The
core checks the token before the WebSocket opens, then expects `hello`: a client speaking another
0.x minor version, or a second connection on one pairing, is refused with the reason. Any number
of clients may be connected, one per pairing.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import logging
from collections.abc import Awaitable, Callable

import seneschal_surface as surface
from aiohttp import WSMsgType, web
from whenever import Instant

from seneschal import __version__
from seneschal.core.displays import DisplayPairing, DisplayPairings

log = logging.getLogger(__name__)

HELLO_TIMEOUT_S = 10.0
HEARTBEAT_S = 15.0
#: How long a client may take to answer the core.
CALL_TIMEOUT_S = 5.0


class DisplayUnavailable(Exception):
    """The display client is not connected, or did not answer."""


class Refusal(Exception):
    """A display client's answer was an error: its reason, in its own words."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


class Display:
    """One connected display client."""

    def __init__(
        self,
        ws: web.WebSocketResponse,
        pairing: DisplayPairing,
        hello: surface.Hello,
        address: str,
    ) -> None:
        self.ws = ws
        self.pairing = pairing
        self.hello = hello
        self.address = address
        self.connected_ms = Instant.now().timestamp(unit="millisecond")
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future[surface.Envelope]] = {}

    async def call(
        self, method: str, message: surface.Message, timeout_s: float = CALL_TIMEOUT_S
    ) -> surface.Envelope:
        """Ask the client; raises DisplayUnavailable, or Refusal with the client's reason."""
        id_ = next(self._ids)
        future: asyncio.Future[surface.Envelope] = asyncio.get_running_loop().create_future()
        self._pending[id_] = future
        try:
            await self.ws.send_str(surface.request(id_, method, message))
            answer = await asyncio.wait_for(future, timeout_s)
        except (ConnectionError, RuntimeError, TimeoutError) as err:
            raise DisplayUnavailable(f"{method} got no answer: {type(err).__name__}") from err
        finally:
            self._pending.pop(id_, None)
        if answer.error is not None:
            raise Refusal(answer.error.code, answer.error.message)
        return answer

    async def notify(self, method: str, message: surface.Message) -> None:
        with contextlib.suppress(ConnectionError, RuntimeError):
            await self.ws.send_str(surface.notification(method, message))

    def answered(self, message: surface.Envelope) -> None:
        future = self._pending.get(message.id) if message.id is not None else None
        if future is not None and not future.done():
            future.set_result(message)

    def closed(self) -> None:
        for future in self._pending.values():
            if not future.done():
                future.set_exception(ConnectionError("closed"))


#: Answers one request from a client: a message for its result, or None for an empty one.
#: Raises `surface.SurfaceError` for params that do not fit.
type Handler = Callable[[Display, surface.Envelope], Awaitable[surface.Message | None]]


class Displays:
    """The connected display clients, and the route they connect to."""

    def __init__(
        self,
        pairings: DisplayPairings,
        audit: Callable[[str, str, dict[str, object]], Awaitable[None]],
    ) -> None:
        self._pairings = pairings
        self._audit = audit
        self.connected: dict[int, Display] = {}
        #: Requests clients may send after hello, by method; modules add theirs.
        self.handlers: dict[str, Handler] = {}
        #: Called with each client as it connects and as it goes.
        self.on_connect: list[Callable[[Display], Awaitable[None]]] = []
        self.on_disconnect: list[Callable[[Display], Awaitable[None]]] = []
        #: Why a pairing's last client was refused, until one is welcomed.
        self.refusals: dict[int, str] = {}

    def add_to(self, app: web.Application) -> None:
        app.router.add_get(surface.PATH, self.handle)

    async def disconnect(self, pairing_id: int) -> None:
        """Close the connection that uses a pairing, once the pairing is revoked."""
        display = self.connected.get(pairing_id)
        if display is not None:
            await display.ws.close()

    async def close(self) -> None:
        for display in list(self.connected.values()):
            await display.ws.close()

    async def handle(self, request: web.Request) -> web.StreamResponse:
        auth = request.headers.get("Authorization", "")
        token = auth.removeprefix("Bearer ").strip() if auth.startswith("Bearer ") else ""
        pairing = await self._pairings.find(token)
        if pairing is None:
            log.warning("a display client with no valid pairing was refused")
            return web.json_response(
                {"error": {"code": "not_paired", "message": "Not paired with this core."}},
                status=401,
            )
        ws = web.WebSocketResponse(heartbeat=HEARTBEAT_S, max_msg_size=1024**2)
        await ws.prepare(request)
        display = await self._welcome(ws, pairing, request.remote or "unknown")
        if display is None:
            await ws.close()
            return ws
        for callback in self.on_connect:
            await self._safely(callback, display)
        try:
            async for message in ws:
                if message.type is WSMsgType.TEXT:
                    await self._on_text(display, message.data)
                elif message.type is WSMsgType.ERROR:
                    break
        finally:
            display.closed()
            if self.connected.get(pairing.id) is display:
                del self.connected[pairing.id]
            log.info("display client %s disconnected", display.hello.instance)
            for callback in self.on_disconnect:
                await self._safely(callback, display)
        return ws

    @staticmethod
    async def _safely(callback: Callable[[Display], Awaitable[None]], display: Display) -> None:
        try:
            await callback(display)
        except Exception:
            log.exception("following display client %s failed", display.hello.instance)

    async def _welcome(
        self, ws: web.WebSocketResponse, pairing: DisplayPairing, address: str
    ) -> Display | None:
        try:
            first = await ws.receive(timeout=HELLO_TIMEOUT_S)
        except TimeoutError:
            return None
        if first.type is not WSMsgType.TEXT:
            return None
        try:
            message = surface.parse(first.data)
            if message.method != "hello" or message.id is None:
                raise surface.SurfaceError("the first message must be the hello request")
            hello = surface.params(surface.Hello, message)
        except surface.SurfaceError as err:
            await ws.send_str(surface.error(None, surface.INVALID_REQUEST, str(err)))
            return None
        refusal = self._refusal(pairing, hello)
        if refusal is not None:
            code, reason = refusal
            self.refusals[pairing.id] = reason
            log.warning("display client %s was refused: %s", hello.instance, reason)
            await ws.send_str(surface.error(message.id, code, reason))
            return None
        display = Display(ws, pairing, hello, address)
        self.connected[pairing.id] = display
        self.refusals.pop(pairing.id, None)
        welcome = surface.Welcome(protocol=surface.PROTOCOL, core=__version__)
        await ws.send_str(surface.result(message.id, welcome))
        log.info("display client %s connected", hello.instance)
        await self._audit(
            "display",
            "display.connect",
            {"pairing": pairing.id, "instance": hello.instance, "protocol": hello.protocol},
        )
        return display

    def _refusal(self, pairing: DisplayPairing, hello: surface.Hello) -> tuple[int, str] | None:
        if not surface.compatible(hello.protocol):
            return (
                surface.VERSION_MISMATCH,
                f"Surface API {hello.protocol} cannot be used with this core, which speaks "
                f"{surface.PROTOCOL}",
            )
        if pairing.id in self.connected:
            return surface.ALREADY_CONNECTED, "this pairing is already connected"
        taken = next(
            (d for d in self.connected.values() if d.hello.instance == hello.instance), None
        )
        if taken is not None:
            return (
                surface.ALREADY_CONNECTED,
                f"another display client is already called {hello.instance}",
            )
        return None

    async def _on_text(self, display: Display, text: str) -> None:
        try:
            message = surface.parse(text)
        except surface.SurfaceError:
            return
        if message.method is None:
            display.answered(message)
            return
        handler = self.handlers.get(message.method)
        if handler is None:
            if message.id is not None:
                await display.ws.send_str(
                    surface.error(
                        message.id, surface.METHOD_NOT_FOUND, f"no method {message.method}"
                    )
                )
            return
        try:
            answer = surface.result(message.id or 0, await handler(display, message))
        except surface.SurfaceError as err:
            answer = surface.error(message.id, surface.INVALID_PARAMS, str(err))
        except Exception:
            log.exception("display client %s: %s failed", display.hello.instance, message.method)
            answer = surface.error(message.id, surface.INTERNAL_ERROR, "internal error")
        if message.id is not None:
            with contextlib.suppress(ConnectionError, RuntimeError):
                await display.ws.send_str(answer)
