"""The administrator's side of a real Home Assistant, for the end-to-end tests: onboarding, the
non-admin user Seneschal gets, the sign-in its setup asks for, and running pipelines."""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import parse_qs, urlparse

import aiohttp

from seneschal.transports.home_assistant import HomeAssistantClient, HomeAssistantConfig

OWNER = {"username": "owner", "password": "end-to-end-owner"}
SENESCHAL = {"username": "seneschal", "password": "end-to-end-seneschal"}
#: 16 kHz, 16-bit mono, in chunks of 32 ms.
CHUNK = 1024


class Owner:
    def __init__(self, http: aiohttp.ClientSession, url: str) -> None:
        self.http = http
        self.url = url
        self._client_id = f"{url}/"
        self.token = ""
        self.ha = HomeAssistantClient(None)

    async def open(self) -> None:
        """Sign in as the owner, made by onboarding on a new Home Assistant."""
        async with self.http.get(f"{self.url}/api/onboarding") as r:
            steps = {s["step"]: s["done"] for s in await r.json()} if r.status == 200 else {}
        if steps.get("user") is False:
            body = {"client_id": self._client_id, "name": "Owner", "language": "en", **OWNER}
            async with self.http.post(f"{self.url}/api/onboarding/users", json=body) as r:
                code = (await r.json())["auth_code"]
        else:
            code = await self.sign_in(OWNER, self._client_id, self._client_id)
        self.token = await self._exchange(code)
        for _ in range(120):  # it answers before everything it runs has started
            if (await self._rest("GET", "/api/config"))["state"] == "RUNNING":
                break
            await asyncio.sleep(0.5)
        await self.ha.configure(HomeAssistantConfig(url=self.url, token=self.token))
        await self.ha.start()
        assert await self.ha.wait_connected(30), self.ha.last_error

    async def close(self) -> None:
        await self.ha.stop()

    async def command(self, type_: str, **fields: Any) -> Any:
        return await self.ha.command(type_, **fields)

    async def sign_in(self, user: dict[str, str], client_id: str, redirect_uri: str) -> str:
        """Home Assistant's own sign-in page, without the browser: the code it returns."""
        flow = f"{self.url}/auth/login_flow"
        start = {
            "client_id": client_id,
            "handler": ["homeassistant", None],
            "redirect_uri": redirect_uri,
        }
        async with self.http.post(flow, json=start) as r:
            flow_id = (await r.json())["flow_id"]
        async with self.http.post(f"{flow}/{flow_id}", json={"client_id": client_id, **user}) as r:
            return str((await r.json())["result"])

    async def _exchange(self, code: str) -> str:
        form = {"grant_type": "authorization_code", "code": code, "client_id": self._client_id}
        async with self.http.post(f"{self.url}/auth/token", data=form) as r:
            return str((await r.json())["access_token"])

    async def approve(self, authorize_url: str) -> tuple[str, str]:
        """Sign in for Seneschal's setup, as its panel sends the browser to: state and code."""
        query = {k: v[0] for k, v in parse_qs(urlparse(authorize_url).query).items()}
        code = await self.sign_in(OWNER, query["client_id"], query["redirect_uri"])
        return query["state"], code

    async def seneschal_token(self) -> str:
        """A token for Seneschal's own user, which is no administrator."""
        users = await self.command("config/auth/list")
        if not any(u["name"] == "Seneschal" for u in users):
            made = await self.command(
                "config/auth/create", name="Seneschal", group_ids=["system-users"]
            )
            await self.command(
                "config/auth_provider/homeassistant/create",
                user_id=made["user"]["id"],
                **SENESCHAL,
            )
        return await self._exchange(await self.sign_in(SENESCHAL, self._client_id, self._client_id))

    async def clear(self) -> None:
        """Remove what an earlier run left: speech, Wyoming entries and other pipelines."""
        await self._rest("POST", "/api/services/tts/clear_cache", {})
        for entry in await self.command("config_entries/get", domain="wyoming"):
            await self._rest("DELETE", f"/api/config/config_entries/entry/{entry['entry_id']}")
        listed = await self.command("assist_pipeline/pipeline/list")
        for pipeline in listed["pipelines"]:
            if pipeline["id"] != listed["preferred_pipeline"]:
                await self.command("assist_pipeline/pipeline/delete", pipeline_id=pipeline["id"])

    async def remove(self, entry: str) -> None:
        """Remove a config entry, so that Home Assistant closes its connections."""
        await self._rest("DELETE", f"/api/config/config_entries/entry/{entry}")

    async def add_wyoming(self, port: int) -> str:
        """Add a Wyoming service at a local port; its config entry's ID."""
        flows = "/api/config/config_entries/flow"
        flow = await self._rest("POST", flows, {"handler": "wyoming"})
        where = {"host": "127.0.0.1", "port": port}
        done = await self._rest("POST", f"{flows}/{flow['flow_id']}", where)
        assert done["type"] == "create_entry", done
        return str(done["result"]["entry_id"])

    async def _rest(self, method: str, path: str, body: object = None) -> Any:
        headers = {"Authorization": f"Bearer {self.token}"}
        async with self.http.request(method, self.url + path, json=body, headers=headers) as r:
            assert r.status == 200, (method, path, r.status, await r.text())
            return await r.json()

    async def area(self, name: str) -> str:
        for area in await self.command("config/area_registry/list"):
            if area["name"] == name:
                return str(area["area_id"])
        return str((await self.command("config/area_registry/create", name=name))["area_id"])

    async def state(self, entity_id: str) -> dict[str, Any]:
        return await self._rest("GET", f"/api/states/{entity_id}")

    async def act(self, domain: str, action: str, entity_id: str) -> None:
        await self._rest("POST", f"/api/services/{domain}/{action}", {"entity_id": entity_id})

    async def run(
        self,
        pipeline: str,
        given: str | bytes,
        device: str | None = None,
        conversation: str | None = None,
    ) -> Run:
        """Run an Assist pipeline as Home Assistant's apps do, from text or from audio."""
        spoken = isinstance(given, bytes)
        message: dict[str, Any] = {
            "id": 1,
            "type": "assist_pipeline/run",
            "pipeline": pipeline,
            "start_stage": "stt" if spoken else "intent",
            "end_stage": "tts",
            "input": {"sample_rate": 16000} if spoken else {"text": given},
            "timeout": 30,
            "conversation_id": conversation,
        }
        if device is not None:
            message["device_id"] = device
        events: dict[str, Any] = {}
        async with self.http.ws_connect(f"{self.url}/api/websocket") as ws:
            await ws.receive_json(timeout=10)
            await ws.send_json({"type": "auth", "access_token": self.token})
            assert (await ws.receive_json(timeout=10))["type"] == "auth_ok"
            await ws.send_json(message)
            while "run-end" not in events:
                got = await ws.receive_json(timeout=30)
                if got["type"] != "event":
                    assert got.get("success"), got
                    continue
                event = got["event"]
                events[event["type"]] = event["data"]
                assert event["type"] != "error", event
                if event["type"] == "stt-start" and isinstance(given, bytes):
                    handler = bytes([events["run-start"]["runner_data"]["stt_binary_handler_id"]])
                    for i in range(0, len(given), CHUNK):
                        await ws.send_bytes(handler + given[i : i + CHUNK])
                    await ws.send_bytes(handler)
        return Run(events)

    async def speech(self, run: Run) -> bytes:
        async with self.http.get(self.url + run.events["tts-end"]["tts_output"]["url"]) as r:
            assert r.status == 200, await r.text()
            return await r.read()


class Run:
    """One pipeline run's events, by type."""

    def __init__(self, events: dict[str, Any]) -> None:
        self.events = events

    @property
    def heard(self) -> str:
        return str(self.events["stt-end"]["stt_output"]["text"])

    @property
    def said(self) -> str:
        return str(
            self.events["intent-end"]["intent_output"]["response"]["speech"]["plain"]["speech"]
        )

    @property
    def conversation(self) -> str:
        return str(self.events["intent-end"]["intent_output"]["conversation_id"])

    @property
    def listening(self) -> bool:
        return bool(self.events["intent-end"]["intent_output"]["continue_conversation"])
