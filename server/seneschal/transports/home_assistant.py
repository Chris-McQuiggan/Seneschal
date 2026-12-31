"""The core's connection to Home Assistant's WebSocket API, as a non-admin user (design 9.1).

One connection, kept open and reconnected with backoff (1 s to 60 s). Commands sent while it is
down fail at once with `HomeAssistantUnavailable`, so callers fall back instead of waiting.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import cast

import aiohttp
from pydantic import BaseModel, ConfigDict

from seneschal.api import Health, HomeAssistantError, HomeAssistantUnavailable

__all__ = [
    "HomeAssistantClient",
    "HomeAssistantConfig",
    "HomeAssistantError",
    "HomeAssistantUnavailable",
]

log = logging.getLogger(__name__)

BACKOFF_START_S = 1.0
BACKOFF_MAX_S = 60.0
COMMAND_TIMEOUT_S = 10.0


class HomeAssistantConfig(BaseModel):
    """Where Home Assistant is and the non-admin user's token."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    url: str
    token: str


NOT_SET_UP = "Home Assistant is not set up yet"


class HomeAssistantClient:
    """A reconnecting Home Assistant WebSocket client."""

    def __init__(self, config: HomeAssistantConfig | None) -> None:
        self._config = config
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future[object]] = {}
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._session: aiohttp.ClientSession | None = None
        self._runner: asyncio.Task[None] | None = None
        self._connected = asyncio.Event()
        self._stopping = False
        self._events: dict[int, Callable[[dict[str, object]], None]] = {}
        #: Subscriptions to make again on every connection, by a number of their own; with the
        #: ID each has on this one.
        self._followed: dict[int, _Followed] = {}
        self._on_connect: list[Callable[[], Awaitable[None]]] = []
        self._connect_tasks: set[asyncio.Task[None]] = set()
        self.ha_version: str | None = None
        self.last_error = "not connected yet" if config else NOT_SET_UP

    @property
    def connected(self) -> bool:
        return self._connected.is_set()

    def health(self) -> Health:
        if self.connected:
            return Health.ok()
        if self._config is None:
            return Health.not_set_up(NOT_SET_UP)
        return Health.down(f"Home Assistant unreachable: {self.last_error}")

    @property
    def configured(self) -> bool:
        return self._config is not None

    async def start(self) -> None:
        self._session = aiohttp.ClientSession()
        if self._config is not None:
            self._runner = asyncio.create_task(self._run(), name="home-assistant")

    async def configure(self, config: HomeAssistantConfig | None) -> None:
        """Use another address or token from now on, reconnecting if already started."""
        if config == self._config:
            return
        await self._halt()
        self._config = config
        self.last_error = "not connected yet" if config else NOT_SET_UP
        if self._session is not None and config is not None and not self._stopping:
            self._runner = asyncio.create_task(self._run(), name="home-assistant")

    async def _halt(self) -> None:
        runner, self._runner = self._runner, None
        if runner is not None:
            runner.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await runner
        if self._ws is not None:
            await self._ws.close()
        self._lost()

    async def wait_connected(self, within_s: float) -> bool:
        try:
            await asyncio.wait_for(self._connected.wait(), within_s)
        except TimeoutError:
            return False
        return True

    async def stop(self) -> None:
        self._stopping = True
        await self._halt()
        if self._session is not None:
            await self._session.close()

    def on_connect(self, callback: Callable[[], Awaitable[None]]) -> None:
        """Run `callback` after every (re)connection, for example to subscribe again: a
        subscription lasts only as long as its connection."""
        self._on_connect.append(callback)

    async def follow(
        self, handler: Callable[[dict[str, object]], None], type_: str, **payload: object
    ) -> Callable[[], None]:
        """`subscribe`, again on every connection, until the function returned is called."""
        followed = _Followed(handler, type_, payload)
        followed.subscription = await self._subscribe(handler, type_, **payload)
        key = next(self._ids)
        self._followed[key] = followed

        def stop() -> None:
            if self._followed.pop(key, None) is None:
                return
            if followed.subscription is not None and self.connected:
                self._events.pop(followed.subscription, None)
                task = asyncio.create_task(self._unsubscribe(followed.subscription))
                self._connect_tasks.add(task)
                task.add_done_callback(self._connect_tasks.discard)

        return stop

    async def _unsubscribe(self, subscription: int) -> None:
        with contextlib.suppress(HomeAssistantError, HomeAssistantUnavailable):
            await self.command("unsubscribe_events", subscription=subscription)

    async def _follow_again(self) -> None:
        for key, followed in list(self._followed.items()):
            try:
                followed.subscription = await self._subscribe(
                    followed.handler, followed.type_, **followed.payload
                )
            except (HomeAssistantError, HomeAssistantUnavailable) as err:
                log.warning("cannot follow %s again: %s", followed.type_, err)
                continue
            if key not in self._followed:  # stopped meanwhile
                self._events.pop(followed.subscription, None)
                await self._unsubscribe(followed.subscription)

    async def subscribe(
        self, handler: Callable[[dict[str, object]], None], type_: str, **payload: object
    ) -> None:
        """Send a subscription command; `handler` receives each event until the connection
        drops."""
        await self._subscribe(handler, type_, **payload)

    async def _subscribe(
        self, handler: Callable[[dict[str, object]], None], type_: str, **payload: object
    ) -> int:
        ws = self._ws
        if ws is None or not self.connected:
            raise HomeAssistantUnavailable(self.last_error)
        mid = next(self._ids)
        fut: asyncio.Future[object] = asyncio.get_running_loop().create_future()
        self._pending[mid] = fut
        self._events[mid] = handler
        try:
            await self._answer(ws, fut, {"id": mid, "type": type_, **payload})
        except BaseException:
            self._events.pop(mid, None)
            raise
        finally:
            self._pending.pop(mid, None)
        return mid

    async def command(self, type_: str, **payload: object) -> object:
        """Send one command and return its `result`."""
        return await self.command_within(COMMAND_TIMEOUT_S, type_, **payload)

    async def command_within(self, within_s: float, type_: str, **payload: object) -> object:
        """`command`, with its own limit: an action that speaks answers when it has spoken."""
        ws = self._ws
        if ws is None or not self.connected:
            raise HomeAssistantUnavailable(self.last_error)
        mid = next(self._ids)
        fut: asyncio.Future[object] = asyncio.get_running_loop().create_future()
        self._pending[mid] = fut
        try:
            return await self._answer(ws, fut, {"id": mid, "type": type_, **payload}, within_s)
        finally:
            self._pending.pop(mid, None)

    @staticmethod
    async def _answer(
        ws: aiohttp.ClientWebSocketResponse,
        fut: asyncio.Future[object],
        message: dict[str, object],
        within_s: float = COMMAND_TIMEOUT_S,
    ) -> object:
        """Send a message and wait for its result. Home Assistant not answering in time is the
        same to a caller as its being away."""
        try:
            await ws.send_str(json.dumps(message))
            return await asyncio.wait_for(fut, within_s)
        except TimeoutError as err:
            raise HomeAssistantUnavailable(
                f"no answer to {message['type']} within {within_s:g} s"
            ) from err
        except (ConnectionError, aiohttp.ClientError) as err:
            raise HomeAssistantUnavailable(str(err)) from err

    async def _run(self) -> None:
        delay = BACKOFF_START_S
        while not self._stopping:
            try:
                await self._connect_and_read()
                delay = BACKOFF_START_S
            except asyncio.CancelledError:
                raise
            except HomeAssistantError as err:
                self.last_error = err.message
                log.error("Home Assistant refused the connection: %s", err.message)
            except (aiohttp.ClientError, OSError, TimeoutError, ValueError) as err:
                self.last_error = str(err) or type(err).__name__
                log.warning("Home Assistant connection failed: %s", self.last_error)
            finally:
                self._lost()
            if self._stopping:
                break
            await asyncio.sleep(delay)
            delay = min(delay * 2, BACKOFF_MAX_S)

    async def _connect_and_read(self) -> None:
        assert self._session is not None
        assert self._config is not None
        url = self._config.url.rstrip("/") + "/api/websocket"
        async with self._session.ws_connect(url, heartbeat=30, max_msg_size=0) as ws:
            hello = await ws.receive_json(timeout=COMMAND_TIMEOUT_S)
            if _str(hello, "type") != "auth_required":
                raise ValueError("unexpected greeting from Home Assistant")
            await ws.send_str(json.dumps({"type": "auth", "access_token": self._config.token}))
            reply = await ws.receive_json(timeout=COMMAND_TIMEOUT_S)
            if _str(reply, "type") != "auth_ok":
                raise HomeAssistantError("auth_invalid", _str(reply, "message") or "auth failed")
            self.ha_version = _str(reply, "ha_version")
            self._ws = ws
            self._connected.set()
            self.last_error = ""
            log.info("connected to Home Assistant %s", self.ha_version)
            for callback in [*self._on_connect, self._follow_again]:
                task = asyncio.create_task(self._run_callback(callback))
                self._connect_tasks.add(task)
                task.add_done_callback(self._connect_tasks.discard)
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    self._dispatch(json.loads(cast(str, msg.data)))
                elif msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSE):
                    break
            self.last_error = "connection closed"

    @staticmethod
    async def _run_callback(callback: Callable[[], Awaitable[None]]) -> None:
        try:
            await callback()
        except Exception:
            log.exception("a Home Assistant connection callback failed")

    def _dispatch(self, data: object) -> None:
        messages = cast(list[object], data) if isinstance(data, list) else [data]
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            m = cast(dict[str, object], msg)
            mid = m.get("id")
            if m.get("type") == "event" and isinstance(mid, int) and mid in self._events:
                event = m.get("event")
                if isinstance(event, dict):
                    try:
                        self._events[mid](cast(dict[str, object], event))
                    except Exception:
                        log.exception("a Home Assistant event handler failed")
                continue
            if m.get("type") != "result" or not isinstance(mid, int):
                continue
            fut = self._pending.get(mid)
            if fut is None or fut.done():
                continue
            if m.get("success"):
                fut.set_result(m.get("result"))
            else:
                err = m.get("error")
                e = cast(dict[str, object], err) if isinstance(err, dict) else {}
                fut.set_exception(
                    HomeAssistantError(
                        str(e.get("code", "unknown")),
                        str(e.get("message", "")),
                        _str(e, "translation_key"),
                    )
                )

    def _lost(self) -> None:
        self._connected.clear()
        for followed in self._followed.values():
            followed.subscription = None
        self._ws = None
        self._events.clear()
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(HomeAssistantUnavailable("connection lost"))
        self._pending.clear()


@dataclass
class _Followed:
    handler: Callable[[dict[str, object]], None]
    type_: str
    payload: dict[str, object]
    subscription: int | None = None


def _str(obj: object, key: str) -> str | None:
    if isinstance(obj, dict):
        value = cast(dict[str, object], obj).get(key)
        return value if isinstance(value, str) else None
    return None
