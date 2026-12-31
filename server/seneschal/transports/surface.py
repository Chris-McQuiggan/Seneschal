"""Display clients' connections to the core: the Surface API (design 12; ADR-009, ADR-019).

A display client connects to `surface.PATH` on the core's HTTPS port with its pairing token. The
core checks the token before the WebSocket opens, then expects `hello`: a client that speaks no
version the core does, or a second connection on one pairing, is refused with the reason. Any
number of clients may be connected, one per pairing. Where each one is comes from its pairing.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import logging
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Literal

import seneschal_surface as surface
from aiohttp import WSMsgType, web
from whenever import Instant

from seneschal import __version__
from seneschal.api import DisplayClient, DisplayRefused, DisplayUnavailable
from seneschal.core.displays import DisplayPairing, DisplayPairings

log = logging.getLogger(__name__)

HELLO_TIMEOUT_S = 10.0
HEARTBEAT_S = 15.0
#: How long a client may take to answer the core.
CALL_TIMEOUT_S = 5.0
#: How long a client that has gone keeps its commands, answering that it is unavailable, so
#: that a reconnect does not send its sentences to Home Assistant meanwhile.
GRACE_S = 60.0

#: What changed: commands (and so tools and sentences), what the sentences' lists hold (lists,
#: offers), anything else read at call time (availability, context), or a client connecting or
#: going.
type Change = Literal["commands", "lists", "state", "connection"]


class Refusal(Exception):
    """A display client's answer was an error: its reason, in its own words."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


class Unwelcome(Exception):
    """Why the core refuses a client's hello, and what a program needs of the reason."""

    def __init__(self, code: int, message: str, data: dict[str, object] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.data = data


class Display:
    """One connected display client."""

    def __init__(
        self,
        ws: web.WebSocketResponse,
        pairing: DisplayPairing,
        hello: surface.Hello,
        address: str,
        place: surface.Place,
    ) -> None:
        self.ws = ws
        self.pairing = pairing
        self.hello = hello
        self.address = address
        #: Where it was last told it is.
        self.place = place
        self.connected_ms = Instant.now().timestamp(unit="millisecond")
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future[surface.Envelope]] = {}
        self.gone_at: float | None = None
        self.revision = 0
        self.commands: dict[str, surface.Command] = {}
        self.unavailable: Mapping[str, Mapping[str, str]] = {}
        self.unavailable_outcomes: Mapping[str, surface.Said] = {}
        self.lists: dict[str, surface.ClientList] = {}
        self.context: Mapping[str, surface.Value] = {}
        self.offers: Sequence[surface.Offer] = ()
        #: The last sequence number applied, by method.
        self.seqs: dict[str, int] = {}
        self._tokens = float(surface.UPDATE_BURST)
        self._refilled = time.monotonic()

    def carry_over(self, earlier: Display) -> None:
        """Keep what a client declared before it reconnected, until it declares again. Its
        sequence numbers start again."""
        self.revision = earlier.revision + 1
        self.commands = dict(earlier.commands)
        self.unavailable = earlier.unavailable
        self.unavailable_outcomes = earlier.unavailable_outcomes
        self.lists = dict(earlier.lists)

    # The DisplayClient protocol (seneschal.api).

    @property
    def instance(self) -> str:
        return self.hello.key

    @property
    def name(self) -> str:
        return self.pairing.name

    @property
    def namespace(self) -> str | None:
        return self.hello.namespace

    @property
    def satellite_device_id(self) -> str | None:
        return self.pairing.satellite_device_id

    @property
    def area_id(self) -> str | None:
        return self.pairing.area_id

    @property
    def connected(self) -> bool:
        return self.gone_at is None

    @property
    def capabilities(self) -> tuple[surface.Capability, ...]:
        return self.hello.capabilities

    async def invoke(
        self,
        command: str,
        arguments: Mapping[str, surface.Value],
        person: surface.Named | None = None,
    ) -> surface.CommandResult:
        message = surface.Invoke(command=command, arguments=dict(arguments), person=person)
        return await self._act("command.invoke", message)

    async def accept_offer(self, offer_id: str) -> surface.CommandResult:
        return await self._act("offer.accept", surface.AcceptOffer(id=offer_id))

    async def _act(self, method: str, message: surface.Message) -> surface.CommandResult:
        if not self.connected:
            raise DisplayUnavailable(f"{self.instance} is not connected")
        try:
            answer = await self.call(method, message)
            return surface.result_of(surface.CommandResult, answer)
        except (Refusal, surface.SurfaceError) as err:
            raise DisplayUnavailable(f"{self.instance}: {method} failed: {err}") from err

    def allow_update(self) -> bool:
        """Whether an update is within the rate limit (a token bucket)."""
        now = time.monotonic()
        self._tokens = min(
            float(surface.UPDATE_BURST),
            self._tokens + (now - self._refilled) * surface.UPDATE_RATE,
        )
        self._refilled = now
        if self._tokens < 1:
            return False
        self._tokens -= 1
        return True

    def fresh(self, method: str, seq: int) -> bool:
        """Whether an update is newer than the last of its kind applied."""
        return seq > self.seqs.get(method, -1)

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


class OverLimit(surface.SurfaceError):
    """An update over the core's limits; the client keeps what it had."""


class NotAllowed(surface.SurfaceError):
    """A request for what the administrator has not allowed the client."""


async def _nobody(_instance: str | None) -> surface.People:
    raise NotAllowed("this core lists nobody")


#: Answers one request from a client: a message for its result, or None for an empty one.
#: Raises `surface.SurfaceError` for params that do not fit, and `NotAllowed`.
type Handler = Callable[[Display, surface.Envelope], Awaitable[surface.Message | None]]


class Displays:
    """The connected display clients, and the route they connect to."""

    def __init__(
        self,
        pairings: DisplayPairings,
        audit: Callable[[str, str, dict[str, object]], Awaitable[None]],
        portraits: Callable[[str, str | None], bytes | None] = lambda _c, _n: None,
        places: Callable[[DisplayPairing], surface.Place] = lambda _p: surface.Place(),
        people: Callable[[str | None], Awaitable[surface.People]] = _nobody,
    ) -> None:
        self._pairings = pairings
        self._audit = audit
        #: A character's portrait by its ID, or its picture of a state or a mood by that name.
        self.portraits = portraits
        #: Where a pairing's client is, with Home Assistant's names.
        self.places = places
        #: The people a client may know of, by its instance name; raises `NotAllowed`.
        self.people = people
        self.connected: dict[int, Display] = {}
        #: Requests clients may send after hello, by method; modules add theirs.
        self.handlers: dict[str, Handler] = {}
        #: Called with each client as it connects and as it goes.
        self.on_connect: list[Callable[[Display], Awaitable[None]]] = []
        self.on_disconnect: list[Callable[[Display], Awaitable[None]]] = []
        #: Why a pairing's last client was refused, until one is welcomed.
        self.refusals: dict[int, str] = {}
        #: Clients gone for less than GRACE_S, by pairing.
        self.gone: dict[int, Display] = {}
        #: Called after a client's declarations change.
        self.on_change: list[Callable[[Change], None]] = []
        self.handlers.update(
            {
                "commands.update": self._commands,
                "commands.availability": self._availability,
                "lists.update": self._lists,
                "context.update": self._context,
                "offers.update": self._offers,
                "people.list": self._people,
            }
        )

    def clients(self) -> list[Display]:
        """The connected clients, then those gone for less than GRACE_S (DisplayClients)."""
        return [*self.connected.values(), *self.gone.values()]

    def answer[M: surface.Message](
        self,
        method: str,
        model: type[M],
        handler: Callable[[DisplayClient, M], Awaitable[surface.Message]],
    ) -> Callable[[], None]:
        """Have a module answer a request, until what is returned is called (DisplayClients)."""

        async def answered(display: Display, message: surface.Envelope) -> surface.Message:
            if not display.allow_update():
                raise OverLimit(f"more than {surface.UPDATE_RATE:g} requests a second")
            try:
                return await handler(display, surface.params(model, message))
            except DisplayRefused as err:
                raise NotAllowed(str(err)) from err

        def stop() -> None:
            if self.handlers.get(method) is answered:
                del self.handlers[method]

        self.handlers[method] = answered
        return stop

    def _changed(self, change: Change) -> None:
        for callback in self.on_change:
            try:
                callback(change)
            except Exception:
                log.exception("following a display client's change failed")

    def forget(self, pairing_id: int, display: Display) -> None:
        """Drop a gone client's commands, once its grace period is over."""
        if self.gone.get(pairing_id) is display:
            del self.gone[pairing_id]
            self._changed("commands")

    def add_to(self, app: web.Application) -> None:
        app.router.add_get(surface.PATH, self.handle)
        for path in (surface.PORTRAIT_PATH, surface.PORTRAITS_PATH):
            app.router.add_get(path, self.portrait)
        app.router.add_get(surface.PEOPLE_PATH, self.people_known)

    async def _paired(self, request: web.Request) -> DisplayPairing | None:
        auth = request.headers.get("Authorization", "")
        token = auth.removeprefix("Bearer ").strip() if auth.startswith("Bearer ") else ""
        return await self._pairings.find(token)

    @staticmethod
    def _problem(status: int, code: str, message: str) -> web.Response:
        return web.json_response({"error": {"code": code, "message": message}}, status=status)

    def _not_paired(self) -> web.Response:
        return self._problem(401, "not_paired", "Not paired with this core.")

    async def portrait(self, request: web.Request) -> web.Response:
        """A character's portrait, or its picture of a state or a mood, for a paired client
        (design 11: files over HTTPS with the client's token)."""
        if await self._paired(request) is None:
            return self._not_paired()
        which = request.match_info
        data = await asyncio.to_thread(self.portraits, which["id"], which.get("name"))
        if data is None:
            return self._problem(404, "not_found", "There is no portrait.")
        return web.Response(
            body=data,
            content_type="image/webp",
            headers={"Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff"},
        )

    async def people_known(self, request: web.Request) -> web.Response:
        """What `people.list` answers, for a paired client's settings page. That is often another
        program, which cannot connect while the client is."""
        pairing = await self._paired(request)
        if pairing is None:
            return self._not_paired()
        client = self.connected.get(pairing.id) or self.gone.get(pairing.id)
        seen = None if client else (await self._pairings.remembered()).get(pairing.id)
        instance = client.instance if client else seen.hello.key if seen else None
        try:
            known = await self.people(instance)
        except NotAllowed as err:
            return self._problem(403, "not_allowed", str(err))
        return web.json_response(
            known.model_dump(mode="json"), headers={"Cache-Control": "no-store"}
        )

    async def _people(self, display: Display, _message: surface.Envelope) -> surface.Message:
        return await self.people(display.instance)

    def _follow(self, pairing: DisplayPairing) -> None:
        for display in (self.connected.get(pairing.id), self.gone.get(pairing.id)):
            if display is not None:
                display.pairing = pairing

    async def move(self, pairing: DisplayPairing) -> None:
        """Follow a pairing whose place the administrator changed."""
        self._follow(pairing)
        await self.tell_places()

    def rename(self, pairing: DisplayPairing) -> None:
        """Follow a pairing whose name the administrator changed: people say the new one from the
        next request on, and it describes the client's own commands."""
        self._follow(pairing)
        self._changed("commands")

    async def tell_places(self) -> None:
        """Tell each client that is now somewhere else, or somewhere with another name. The
        names people call a client by follow its room, so they are read again."""
        moved = [
            (display, place)
            for display in self.connected.values()
            if (place := self.places(display.pairing)) != display.place
        ]
        for display, place in moved:
            display.place = place
        self._changed("lists")
        for display, place in moved:
            await display.notify("display.place", place)

    async def disconnect(self, pairing_id: int) -> None:
        """Close the connection that uses a pairing, once the pairing is revoked."""
        display = self.connected.get(pairing_id)
        if display is not None:
            await display.ws.close()

    async def close(self) -> None:
        for display in list(self.connected.values()):
            await display.ws.close()

    async def handle(self, request: web.Request) -> web.StreamResponse:
        pairing = await self._paired(request)
        if pairing is None:
            log.warning("a display client with no valid pairing was refused")
            return self._not_paired()
        ws = web.WebSocketResponse(heartbeat=HEARTBEAT_S, max_msg_size=1024**2)
        await ws.prepare(request)
        display = await self._welcome(ws, pairing, request.remote or "unknown")
        if display is None:
            await ws.close()
            return ws
        try:
            for callback in self.on_connect:
                await self._safely(callback, display)
            async for message in ws:
                if message.type is WSMsgType.TEXT:
                    await self._on_text(display, message.data)
                elif message.type is WSMsgType.ERROR:
                    break
        finally:
            self._left(display)
            for callback in self.on_disconnect:
                await self._safely(callback, display)
        return ws

    def _left(self, display: Display) -> None:
        """Note that a client has gone, so that its pairing can connect again."""
        pairing_id = display.pairing.id
        display.closed()
        if self.connected.get(pairing_id) is display:
            del self.connected[pairing_id]
            display.gone_at = time.monotonic()
            if display.commands:
                self.gone[pairing_id] = display
                asyncio.get_running_loop().call_later(GRACE_S, self.forget, pairing_id, display)
            self._changed("connection")
        log.info("display client %s disconnected", display.hello.instance)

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
        request_id: int | None = None
        try:
            message = surface.parse(first.data)
            request_id = message.id
            if message.method != "hello" or request_id is None:
                raise surface.SurfaceError("the first message must be the hello request")
            protocol, hello = self._hello(pairing, message)
        except surface.SurfaceError as err:
            await ws.send_str(surface.error(request_id, surface.INVALID_REQUEST, str(err)))
            return None
        except Unwelcome as err:
            self.refusals[pairing.id] = str(err)
            log.warning("the display client paired as %s was refused: %s", pairing.name, err)
            await ws.send_str(surface.error(request_id, err.code, str(err), err.data))
            return None
        display = Display(ws, pairing, hello, address, self.places(pairing))
        earlier = self.gone.pop(pairing.id, None)
        if earlier is not None:
            display.carry_over(earlier)
        self.connected[pairing.id] = display
        self.refusals.pop(pairing.id, None)
        self._changed("connection")
        try:
            # The pairing was read before the hello: it may have changed since.
            current = next((p for p in await self._pairings.all() if p.id == pairing.id), None)
            if current is None:
                raise ConnectionError("the pairing was revoked while it connected")
            display.pairing, display.place = current, self.places(current)
            welcome = surface.Welcome(protocol=protocol, core=__version__, place=display.place)
            await ws.send_str(surface.result(request_id, welcome))
            log.info("display client %s connected", hello.instance)
            await self._audit(
                "display",
                "display.connect",
                {"pairing": pairing.id, "instance": hello.instance, "protocol": protocol},
            )
        except ConnectionError as err:
            log.info("display client %s went before it was welcomed: %s", hello.instance, err)
            self._left(display)
            return None
        except BaseException:
            self._left(display)
            raise
        return display

    def _hello(
        self, pairing: DisplayPairing, message: surface.Envelope
    ) -> tuple[str, surface.Hello]:
        """The version to use with a client and its hello; raises Unwelcome for one the core
        refuses. Its versions are read first: only then is it known how to read the rest."""
        spoken = surface.params(surface.Versions, message).protocols
        protocol = surface.agree(spoken)
        if protocol is None:
            raise Unwelcome(
                surface.VERSION_MISMATCH,
                f"Surface API {', '.join(spoken)} cannot be used with this core, which speaks "
                f"{', '.join(surface.PROTOCOLS)}",
                {"protocols": list(surface.PROTOCOLS)},
            )
        hello = surface.params(surface.Hello, message)
        if pairing.id in self.connected:
            raise Unwelcome(surface.ALREADY_CONNECTED, "this pairing is already connected")
        if any(d.hello.key == hello.key for d in self.connected.values()):
            raise Unwelcome(
                surface.ALREADY_CONNECTED,
                f"another display client is already called {hello.instance}",
            )
        return protocol, hello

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
        except OverLimit as err:
            answer = surface.error(message.id, surface.OVER_LIMIT, str(err))
        except NotAllowed as err:
            answer = surface.error(message.id, surface.NOT_ALLOWED, str(err))
        except surface.SurfaceError as err:
            answer = surface.error(message.id, surface.INVALID_PARAMS, str(err))
        except Exception:
            log.exception("display client %s: %s failed", display.hello.instance, message.method)
            answer = surface.error(message.id, surface.INTERNAL_ERROR, "internal error")
        if message.id is not None:
            with contextlib.suppress(ConnectionError, RuntimeError):
                await display.ws.send_str(answer)

    # Updates from a client (design 12, dynamic content). Each is checked whole before any of
    # it applies, so that a client over a limit keeps what it had.

    @staticmethod
    def _admit[M: surface.Message](
        display: Display, model: type[M], message: surface.Envelope
    ) -> M | None:
        """An update's params, or None for a stale one; raises OverLimit past the rate."""
        if not display.allow_update():
            raise OverLimit(f"more than {surface.UPDATE_RATE:g} updates a second")
        update = surface.params(model, message)
        seq = getattr(update, "seq", 0)
        method = message.method or ""
        return update if display.fresh(method, seq) else None

    async def _commands(self, display: Display, message: surface.Envelope) -> None:
        update = self._admit(display, surface.CommandsUpdate, message)
        if update is None:
            return
        commands = {} if update.replace else dict(display.commands)
        for gone in update.removed:
            commands.pop(gone, None)
        commands.update({c.id: c for c in update.commands})
        if len(commands) > surface.MAX_COMMANDS:
            raise OverLimit(f"more than {surface.MAX_COMMANDS} commands")
        display.seqs["commands.update"] = update.seq
        if commands == display.commands:
            return  # the same commands again, such as on a page change: nothing to recompile
        display.commands = commands
        display.revision += 1
        self._changed("commands")

    async def _availability(self, display: Display, message: surface.Envelope) -> None:
        update = self._admit(display, surface.Availability, message)
        if update is not None:
            display.unavailable = {**{c: {} for c in update.outcomes}, **update.unavailable}
            display.unavailable_outcomes = update.outcomes
            display.seqs["commands.availability"] = update.seq
            self._changed("state")

    async def _lists(self, display: Display, message: surface.Envelope) -> None:
        update = self._admit(display, surface.ListsUpdate, message)
        if update is None:
            return
        lists = {**display.lists, **update.lists}
        if len(lists) > surface.MAX_LISTS:
            raise OverLimit(f"more than {surface.MAX_LISTS} lists")
        display.lists = lists
        display.seqs["lists.update"] = update.seq
        self._changed("lists")

    async def _context(self, display: Display, message: surface.Envelope) -> None:
        update = self._admit(display, surface.ContextUpdate, message)
        if update is not None:
            display.context = update.values
            display.seqs["context.update"] = update.seq
            self._changed("state")

    async def _offers(self, display: Display, message: surface.Envelope) -> None:
        update = self._admit(display, surface.OffersUpdate, message)
        if update is not None:
            display.offers = update.offers
            display.seqs["offers.update"] = update.seq
            self._changed("lists")
