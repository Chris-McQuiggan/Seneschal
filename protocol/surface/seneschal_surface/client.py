"""A reference display client for the Surface API: what a client must do, in the fewest lines.

It connects with its pairing code, pinning the core's certificate by its SHA-256 fingerprint,
says hello, then answers the core's requests with the handlers it was given. Seneschal's own
tests drive the core through it; at Surface API 1.0 it becomes the conformance kit (ADR-009).
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

import aiohttp

from seneschal_surface import (
    INTERNAL_ERROR,
    METHOD_NOT_FOUND,
    PATH,
    Availability,
    ClientList,
    Command,
    CommandsUpdate,
    ContextUpdate,
    Envelope,
    Hello,
    ListsUpdate,
    Message,
    Named,
    Offer,
    OffersUpdate,
    Pairing,
    People,
    Said,
    SurfaceError,
    Value,
    Welcome,
    error,
    parse,
    request,
    result,
    result_of,
)

#: Answers one request from the core: a message for its result, or None for an empty one.
type Handler = Callable[[Envelope], Awaitable[Message | None]]


class Refused(Exception):
    """The core refused the client, or one of its requests."""

    def __init__(self, code: int, message: str, data: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.data = data or {}


class SurfaceClient:
    def __init__(self, pairing: Pairing, hello: Hello) -> None:
        """A client with the pairing the administrator's code gives (`Pairing.read`)."""
        self._url = pairing.url + PATH
        self._token = pairing.token
        self._pin = aiohttp.Fingerprint(bytes.fromhex(pairing.fingerprint.replace(":", "")))
        self.hello = hello
        #: The core's requests this client answers, by method.
        self.handlers: dict[str, Handler] = {}
        #: Notifications from the core, newest last.
        self.notifications: list[Envelope] = []
        self._session: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._reader: asyncio.Task[None] | None = None
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future[Envelope]] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._seq = itertools.count(1)
        self.closed = asyncio.Event()

    async def connect(self) -> Welcome:
        """Connect and say hello; raises Refused with the core's reason."""
        self._session = aiohttp.ClientSession()
        try:
            self._ws = await self._session.ws_connect(
                self._url,
                ssl=self._pin,
                headers={"Authorization": f"Bearer {self._token}"},
                heartbeat=15.0,
            )
        except aiohttp.WSServerHandshakeError as err:
            await self._session.close()
            raise Refused(err.status, err.message) from err
        self._reader = asyncio.create_task(self._read())
        try:
            answer = await self.call("hello", self.hello)
        except Refused:
            await self.close()
            raise
        return result_of(Welcome, answer)

    async def portrait(self, path: str) -> bytes | None:
        """Fetch a portrait an `assistant.character` names; None when there is none."""
        if self._session is None:
            raise RuntimeError("connect first")
        url = self._url.removesuffix(PATH) + path
        async with self._session.get(
            url, ssl=self._pin, headers={"Authorization": f"Bearer {self._token}"}
        ) as response:
            if response.status == 404:
                return None
            response.raise_for_status()
            return await response.read()

    async def people(self) -> tuple[Named, ...]:
        """`people.list`: the people the core knows; raises Refused where the administrator does
        not let this client be told who asked."""
        return result_of(People, await self.call("people.list", Message())).people

    async def call(self, method: str, message: Message, timeout_s: float = 5.0) -> Envelope:
        """Send a request and wait for its answer; raises Refused on an error."""
        if self._ws is None:
            raise Refused(INTERNAL_ERROR, "not connected")
        id_ = next(self._ids)
        future: asyncio.Future[Envelope] = asyncio.get_running_loop().create_future()
        self._pending[id_] = future
        try:
            await self._ws.send_str(request(id_, method, message))
            answer = await asyncio.wait_for(future, timeout_s)
        finally:
            self._pending.pop(id_, None)
        if answer.error is not None:
            raise Refused(answer.error.code, answer.error.message, answer.error.data)
        return answer

    # Updates, each with the next sequence number (design 12, dynamic content).

    async def declare(
        self,
        commands: Sequence[Command],
        removed: Sequence[str] = (),
        *,
        replace: bool = False,
    ) -> None:
        """`commands.update`: add or change commands, remove some, or replace them all."""
        update = CommandsUpdate(
            seq=next(self._seq), commands=tuple(commands), removed=tuple(removed), replace=replace
        )
        await self.call("commands.update", update)

    async def set_availability(
        self,
        unavailable: Mapping[str, Mapping[str, str]],
        outcomes: Mapping[str, Said] | None = None,
    ) -> None:
        """`commands.availability`: the commands not available now, with reasons by locale, and
        for any of them the outcome to answer with instead."""
        update = Availability(
            seq=next(self._seq),
            unavailable={k: dict(v) for k, v in unavailable.items()},
            outcomes=dict(outcomes or {}),
        )
        await self.call("commands.availability", update)

    async def set_lists(self, lists: Mapping[str, ClientList]) -> None:
        """`lists.update`: replace these lists' values, in the order shown."""
        await self.call("lists.update", ListsUpdate(seq=next(self._seq), lists=dict(lists)))

    async def set_context(self, values: Mapping[str, Value]) -> None:
        """`context.update`: what is on screen now, as argument values."""
        await self.call("context.update", ContextUpdate(seq=next(self._seq), values=dict(values)))

    async def set_offers(self, offers: Sequence[Offer]) -> None:
        """`offers.update`: the offers open now, oldest first."""
        await self.call("offers.update", OffersUpdate(seq=next(self._seq), offers=tuple(offers)))

    async def _read(self) -> None:
        assert self._ws is not None
        try:
            async for frame in self._ws:
                if frame.type is not aiohttp.WSMsgType.TEXT:
                    continue
                try:
                    message = parse(frame.data)
                except SurfaceError:
                    continue
                if message.method is None:
                    future = self._pending.get(message.id or 0)
                    if future is not None and not future.done():
                        future.set_result(message)
                elif message.id is None:
                    self.notifications.append(message)
                else:
                    task = asyncio.create_task(self._answer(message))
                    self._tasks.add(task)
                    task.add_done_callback(self._tasks.discard)
        finally:
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(ConnectionError("closed"))
            self.closed.set()

    async def _answer(self, message: Envelope) -> None:
        assert self._ws is not None
        assert message.id is not None
        assert message.method is not None
        handler = self.handlers.get(message.method)
        if handler is None:
            text = error(message.id, METHOD_NOT_FOUND, f"no method {message.method}")
        else:
            try:
                text = result(message.id, await handler(message))
            except Refused as err:
                text = error(message.id, err.code, str(err))
        with contextlib.suppress(ConnectionError, RuntimeError):
            await self._ws.send_str(text)

    async def close(self) -> None:
        if self._ws is not None:
            await self._ws.close()
        if self._reader is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await self._reader
        if self._session is not None:
            await self._session.close()
        self.closed.set()
