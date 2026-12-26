"""Display clients pair and connect over the Surface API (design 12, ADR-009), driven through
the reference client in protocol/surface."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import aiohttp
import pytest
import seneschal_surface as surface
from seneschal_surface.client import Refused, SurfaceClient

from seneschal.transports.surface import Display, DisplayUnavailable, Refusal
from tests.test_admin_api import Api

SCHEMA = Path(__file__).resolve().parents[2] / "protocol" / "surface" / "schema.json"


async def pair(api: Api, name: str = "Kitchen display") -> tuple[int, str]:
    status, made = await api.call("POST", "/api/admin/displays", {"name": name})
    assert status == 201, made
    cert = api.core.certificate
    assert cert is not None
    assert made["fingerprint"] == cert.fingerprint
    return made["pairing"]["id"], made["token"]


def client(api: Api, token: str, **hello: object) -> SurfaceClient:
    fields: dict[str, object] = {
        "protocol": surface.PROTOCOL,
        "instance": "kitchen",
        "name": "Kitchen display",
        "satellite_device_id": "dev-kitchen",
        "capabilities": ["display", "avatar"],
        "software": "reference",
    }
    fields.update(hello)
    cert = api.core.certificate
    assert cert is not None
    return SurfaceClient(
        f"wss://127.0.0.1:{api.core.config.http_port}",
        token,
        cert.fingerprint,
        surface.Hello.model_validate(fields),
    )


async def wait_for(check: object) -> None:
    for _ in range(200):
        if callable(check) and check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not met")


async def test_a_paired_client_connects_and_says_who_it_is(api: Api) -> None:
    pairing_id, token = await pair(api)
    display = client(api, token)
    welcome = await display.connect()
    assert welcome.protocol == surface.PROTOCOL
    _, listed = await api.call("GET", "/api/admin/displays")
    assert listed["protocol"] == surface.PROTOCOL
    [entry] = listed["displays"]
    assert entry["connected"]
    assert entry["instance"] == "kitchen"
    assert entry["satellite_device_id"] == "dev-kitchen"
    assert entry["capabilities"] == ["display", "avatar"]
    assert entry["pairing"]["last_used_ms"] is not None
    assert "token" not in json.dumps(listed)

    # A second connection on the pairing is refused, and so is a second client by that name.
    with pytest.raises(Refused) as again:
        await client(api, token).connect()
    assert again.value.code == surface.ALREADY_CONNECTED
    _, other = await pair(api, "Hall display")
    with pytest.raises(Refused) as same_name:
        await client(api, other).connect()
    assert "already called kitchen" in str(same_name.value)

    # Revoking the pairing disconnects the client.
    assert (await api.call("DELETE", f"/api/admin/displays/{pairing_id}"))[0] == 204
    await asyncio.wait_for(display.closed.wait(), 2)
    assert (await api.call("DELETE", f"/api/admin/displays/{pairing_id}"))[0] == 404
    _, listed = await api.call("GET", "/api/admin/displays")
    assert [d["pairing"]["name"] for d in listed["displays"]] == ["Hall display"]
    await display.close()
    _, audit = await api.call("GET", "/api/admin/audit")
    actions = json.dumps(audit)
    for action in ("display.pair", "display.connect", "display.unpair"):
        assert action in actions


async def test_a_client_must_be_paired_and_speak_this_version(api: Api) -> None:
    with pytest.raises(Refused) as unpaired:
        await client(api, "not-a-token").connect()
    assert unpaired.value.code == 401
    pairing_id, token = await pair(api)
    with pytest.raises(Refused) as old:
        await client(api, token, protocol="0.0").connect()
    assert old.value.code == surface.VERSION_MISMATCH
    _, listed = await api.call("GET", "/api/admin/displays")
    assert "cannot be used with this core" in listed["displays"][0]["refusal"]
    display = client(api, token)
    await display.connect()
    await wait_for(lambda: pairing_id in api.core.displays.connected)
    _, listed = await api.call("GET", "/api/admin/displays")
    assert listed["displays"][0]["refusal"] is None
    # A request the core does not know is answered as such.
    with pytest.raises(Refused) as unknown:
        await display.call("nothing.here", surface.Welcome(protocol="0.1", core="x"))
    assert unknown.value.code == surface.METHOD_NOT_FOUND
    await display.close()
    await wait_for(lambda: pairing_id not in api.core.displays.connected)


async def test_a_client_that_goes_as_it_is_welcomed_can_connect_again(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, token = await pair(api)
    displays = api.core.displays
    record = displays._audit  # pyright: ignore[reportPrivateUsage]

    async def lost(*_args: object) -> None:
        raise ConnectionResetError("Cannot write to closing transport")

    monkeypatch.setattr(displays, "_audit", lost)
    first = client(api, token)
    await first.connect()  # welcomed, then the connection fails
    await wait_for(lambda: displays.connected == {})
    await first.close()
    monkeypatch.setattr(displays, "_audit", record)
    again = client(api, token)
    await again.connect()
    assert len(displays.connected) == 1
    await again.close()


async def test_a_pairing_revoked_as_its_client_connects_admits_no_one(api: Api) -> None:
    pairing_id, token = await pair(api)
    cert = api.core.certificate
    assert cert is not None
    pin = aiohttp.Fingerprint(bytes.fromhex(cert.fingerprint.replace(":", "")))
    url = f"wss://127.0.0.1:{api.core.config.http_port}{surface.PATH}"
    hello = client(api, token).hello
    headers = {"Authorization": f"Bearer {token}"}
    async with (
        aiohttp.ClientSession() as http,
        http.ws_connect(url, ssl=pin, headers=headers) as ws,
    ):
        assert (await api.call("DELETE", f"/api/admin/displays/{pairing_id}"))[0] == 204
        await ws.send_str(surface.request(1, "hello", hello))
        assert (await ws.receive(timeout=2)).type is aiohttp.WSMsgType.CLOSE
    assert api.core.displays.connected == {}


async def test_the_first_message_must_be_hello(api: Api) -> None:
    _, token = await pair(api)
    cert = api.core.certificate
    assert cert is not None
    pin = aiohttp.Fingerprint(bytes.fromhex(cert.fingerprint.replace(":", "")))
    url = f"wss://127.0.0.1:{api.core.config.http_port}{surface.PATH}"
    headers = {"Authorization": f"Bearer {token}"}
    async with aiohttp.ClientSession() as http:
        async with http.ws_connect(url, ssl=pin, headers=headers) as ws:
            await ws.send_str(surface.request(1, "status", None))
            answer = surface.parse(await ws.receive_str())
            assert answer.error is not None
            assert answer.error.code == surface.INVALID_REQUEST
        async with http.ws_connect(url, ssl=pin, headers=headers) as ws:
            await ws.send_bytes(b"not text")
            await ws.receive()
            assert ws.closed or ws.close_code is not None
    assert api.core.displays.connected == {}


def test_versions_and_messages() -> None:
    assert surface.compatible("0.1", "0.1")
    assert not surface.compatible("0.2", "0.1")
    assert surface.compatible("1.4", "1.0")
    assert not surface.compatible("2.0", "1.3")
    with pytest.raises(surface.SurfaceError):
        surface.parse("{}")
    envelope = surface.parse(surface.request(1, "hello", None))
    with pytest.raises(surface.SurfaceError):
        surface.params(surface.Hello, envelope)
    with pytest.raises(surface.SurfaceError):
        surface.result_of(surface.Welcome, surface.parse(surface.result(1, None)))
    assert json.loads(surface.error(None, 1, "x" * 2000))["error"]["message"] == "x" * 1000


def test_the_published_schema_is_current() -> None:
    import importlib.util

    script = Path(__file__).resolve().parents[2] / "scripts" / "surface_schema.py"
    spec = importlib.util.spec_from_file_location("surface_schema", script)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert SCHEMA.read_text(encoding="utf-8") == module.render(), (
        "protocol/surface/schema.json is out of date: run `uv run python scripts/surface_schema.py`"
    )
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"].endswith("/master/protocol/surface/schema.json")
    assert schema["title"] == f"Seneschal Surface API {surface.PROTOCOL}"


async def test_requests_go_both_ways(api: Api) -> None:
    pairing_id, token = await pair(api)
    display = client(api, token)

    async def ping(_message: surface.Envelope) -> surface.Message:
        return surface.Welcome(protocol="0.1", core="client")

    async def refuse(_message: surface.Envelope) -> None:
        raise Refused(-32010, "not on this screen")

    display.handlers = {"ping": ping, "refuse": refuse}
    await display.connect()
    await wait_for(lambda: pairing_id in api.core.displays.connected)
    connected = api.core.displays.connected[pairing_id]

    answer = await connected.call("ping", surface.Welcome(protocol="0.1", core="core"))
    assert surface.result_of(surface.Welcome, answer).core == "client"
    with pytest.raises(Refusal) as refused:
        await connected.call("refuse", surface.Welcome(protocol="0.1", core="core"))
    assert (refused.value.code, str(refused.value)) == (-32010, "not on this screen")
    with pytest.raises(Refusal):
        await connected.call("unknown", surface.Welcome(protocol="0.1", core="core"))
    await connected.notify("hint", surface.Welcome(protocol="0.1", core="core"))
    # The core sends others of its own, before or after this one.
    await wait_for(lambda: "hint" in [n.method for n in display.notifications])

    # The core's handlers answer the client; bad params are said to be so.
    seen: list[str] = []

    async def echo(_display: Display, message: surface.Envelope) -> surface.Message:
        hello = surface.params(surface.Hello, message)
        seen.append(hello.instance)
        return surface.Welcome(protocol="0.1", core=hello.name)

    async def broken(_display: Display, _message: surface.Envelope) -> None:
        raise RuntimeError("boom")

    api.core.displays.handlers.update({"echo": echo, "broken": broken})
    answer = await display.call("echo", display.hello)
    assert surface.result_of(surface.Welcome, answer).core == "Kitchen display"
    with pytest.raises(Refused) as bad:
        await display.call("echo", surface.Welcome(protocol="0.1", core="x"))
    assert bad.value.code == surface.INVALID_PARAMS
    with pytest.raises(Refused) as failed:
        await display.call("broken", display.hello)
    assert failed.value.code == surface.INTERNAL_ERROR
    assert seen == ["kitchen"]

    await display.close()
    with pytest.raises(DisplayUnavailable):
        await connected.call("ping", surface.Welcome(protocol="0.1", core="core"))
