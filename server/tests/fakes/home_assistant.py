"""A fake Home Assistant WebSocket API for tests."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import cast

from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestServer

from seneschal.api import HomeAssistantError

TOKEN = "test-token"

type Handler = Callable[[dict[str, object]], object]
type RestHandler = Callable[[web.Request, dict[str, object]], tuple[int, object]]


class FakeHomeAssistant:
    """Answers `auth` and the commands a test registers; records every command."""

    def __init__(self) -> None:
        #: An event to send straight after a command's result, as Home Assistant sends the
        #: first event of `subscribe_entities`.
        self.first_events: dict[str, Callable[[dict[str, object]], dict[str, object]]] = {}
        self.handlers: dict[str, Handler] = {
            # As in a real Home Assistant; a test removes it to see a refusal.
            "subscribe_entities": lambda _m: None,
        }
        self.received: list[dict[str, object]] = []
        self.sockets: list[web.WebSocketResponse] = []
        self.tokens = {TOKEN}
        self.rest: dict[str, RestHandler] = {}
        self.rest_received: list[tuple[str, str, dict[str, object]]] = []
        app = web.Application()
        app.router.add_get("/api/websocket", self._ws)
        app.router.add_route("*", "/{tail:.*}", self._rest)
        self.server = TestServer(app)

    @property
    def url(self) -> str:
        return str(self.server.make_url("/"))

    async def start(self) -> None:
        await self.server.start_server()

    async def close(self) -> None:
        for ws in self.sockets:
            await ws.close()
        await self.server.close()

    async def push_event(self, event_type: str, data: dict[str, object] | None = None) -> int:
        """Send an event to every subscription to `event_type`; returns how many got it."""
        sent = 0
        for msg in self.received:
            if msg.get("type") != "subscribe_events" or msg.get("event_type") != event_type:
                continue
            for ws in self.sockets:
                if ws.closed:
                    continue
                await ws.send_json(
                    {
                        "id": msg["id"],
                        "type": "event",
                        "event": {"event_type": event_type, "data": data or {}},
                    }
                )
                sent += 1
        return sent

    async def push_to(self, subscription: str, event: dict[str, object]) -> int:
        """Send an event to every subscription made with the command `subscription`."""
        sent = 0
        for msg in self.received:
            if msg.get("type") != subscription:
                continue
            for ws in self.sockets:
                if not ws.closed:
                    await ws.send_json({"id": msg["id"], "type": "event", "event": event})
                    sent += 1
        return sent

    async def drop_connections(self) -> None:
        for ws in self.sockets:
            await ws.close()
        self.sockets.clear()

    async def _ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.sockets.append(ws)
        await ws.send_json({"type": "auth_required", "ha_version": "2027.1.0"})
        auth = cast(dict[str, object], await ws.receive_json())
        token = auth.get("access_token")
        if token not in self.tokens:
            await ws.send_json({"type": "auth_invalid", "message": "Invalid access token"})
            await ws.close()
            return ws
        await ws.send_json({"type": "auth_ok", "ha_version": "2027.1.0"})
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            data = cast(dict[str, object], json.loads(cast(str, msg.data)))
            data["_token"] = token
            self.received.append(data)
            handler = self.handlers.get(str(data["type"]))
            if handler is None:
                await ws.send_json(
                    {
                        "id": data["id"],
                        "type": "result",
                        "success": False,
                        "error": {"code": "unknown_command", "message": "Unknown command."},
                    }
                )
                continue
            try:
                result = handler(data)
            except (PermissionError, HomeAssistantError) as err:
                error = {"code": "unauthorized", "message": "Unauthorized"}
                if isinstance(err, HomeAssistantError):
                    error = {"code": err.code, "message": str(err)}
                await ws.send_json(
                    {"id": data["id"], "type": "result", "success": False, "error": error}
                )
                continue
            await ws.send_json(
                {"id": data["id"], "type": "result", "success": True, "result": result}
            )
            first = self.first_events.get(str(data["type"]))
            if first is not None:
                await ws.send_json({"id": data["id"], "type": "event", "event": first(data)})
        return ws

    async def _rest(self, request: web.Request) -> web.Response:
        """REST calls: `rest` handlers keyed "METHOD /path", given the request and its form or
        JSON body."""
        data: dict[str, object] = {}
        if request.content_type == "application/json":
            data = cast(dict[str, object], await request.json())
        elif request.can_read_body:
            data = {k: str(v) for k, v in (await request.post()).items()}
        key = f"{request.method} {request.path}"
        self.rest_received.append((key, request.headers.get("Authorization", ""), data))
        handler = self.rest.get(key)
        if handler is None:
            return web.json_response({"message": "not found"}, status=404)
        status, body = handler(request, data)
        return web.json_response(body, status=status)
