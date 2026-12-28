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
from tests.test_timers import house

__all__ = ["house"]

SCHEMA = Path(__file__).resolve().parents[2] / "protocol" / "surface" / "schema.json"


async def pair(api: Api, name: str = "Kitchen display", **place: str | None) -> tuple[int, str]:
    """A new pairing's ID and its code. The place is `satellite_device_id` or `area_id`."""
    status, made = await api.call("POST", "/api/admin/displays", {"name": name, **place})
    assert status == 201, made
    return made["pairing"]["id"], made["code"]


def connection(api: Api, token: str) -> surface.Pairing:
    cert = api.core.certificate
    assert cert is not None
    url = f"wss://127.0.0.1:{api.core.config.http_port}"
    return surface.Pairing(url=url, token=token, fingerprint=cert.fingerprint)


def client(api: Api, code: str, **hello: object) -> SurfaceClient:
    fields: dict[str, object] = {
        "protocols": surface.PROTOCOLS,
        "instance": "kitchen",
        "name": "Kitchen display",
        "capabilities": ["display", "avatar"],
        "software": "reference",
        "namespace": "testhub",
    }
    fields.update(hello)
    pairing = surface.Pairing.read(code)
    # The code holds what a client needs, and nothing the core did not say.
    assert pairing == connection(api, pairing.token)
    return SurfaceClient(pairing, surface.Hello.model_validate(fields))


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
    assert welcome.place == surface.Place()
    _, listed = await api.call("GET", "/api/admin/displays")
    assert listed["protocols"] == list(surface.PROTOCOLS)
    [entry] = listed["displays"]
    assert entry["connected"]
    assert entry["instance"] == "kitchen"
    assert entry["capabilities"] == ["display", "avatar"]
    assert entry["pairing"]["last_used_ms"] is not None
    assert "token" not in json.dumps(listed)
    assert surface.Pairing.read(token).token not in json.dumps(listed)

    # A second connection on the pairing is refused, and so is a second client by that name.
    with pytest.raises(Refused) as again:
        await client(api, token).connect()
    assert again.value.code == surface.ALREADY_CONNECTED
    _, other = await pair(api, "Hall display")
    with pytest.raises(Refused) as same_name:
        await client(api, other).connect()
    assert "already called kitchen" in str(same_name.value)
    # Its tools and settings would be the same ones.
    with pytest.raises(Refused) as like_it:
        await client(api, other, instance="Kitchen").connect()
    assert like_it.value.code == surface.ALREADY_CONNECTED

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
        await client(api, connection(api, "not-a-token").code()).connect()
    assert unpaired.value.code == 401
    pairing_id, token = await pair(api)
    with pytest.raises(Refused) as old:
        await client(api, token, protocols=["0.0", "7.1"]).connect()
    assert old.value.code == surface.VERSION_MISMATCH
    assert old.value.data == {"protocols": list(surface.PROTOCOLS)}
    _, listed = await api.call("GET", "/api/admin/displays")
    assert "cannot be used with this core" in listed["displays"][0]["refusal"]
    # A client that speaks several is told which one to use.
    display = client(api, token, protocols=["0.0", surface.PROTOCOL, "7.1"])
    assert (await display.connect()).protocol == surface.PROTOCOL
    await wait_for(lambda: pairing_id in api.core.displays.connected)
    _, listed = await api.call("GET", "/api/admin/displays")
    assert listed["displays"][0]["refusal"] is None
    # A request the core does not know is answered as such.
    with pytest.raises(Refused) as unknown:
        await display.call("nothing.here", surface.Welcome(protocol="0.2", core="x"))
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
    headers = {"Authorization": f"Bearer {surface.Pairing.read(token).token}"}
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
    headers = {"Authorization": f"Bearer {surface.Pairing.read(token).token}"}
    async with aiohttp.ClientSession() as http:
        async with http.ws_connect(url, ssl=pin, headers=headers) as ws:
            await ws.send_str(surface.request(1, "status", None))
            answer = surface.parse(await ws.receive_str())
            assert answer.error is not None
            assert answer.error.code == surface.INVALID_REQUEST
        # A later version's hello is refused for its version, whatever else it holds or lacks.
        async with http.ws_connect(url, ssl=pin, headers=headers) as ws:
            later = {"jsonrpc": "2.0", "id": 1, "method": "hello", "params": {"protocols": ["9.0"]}}
            await ws.send_str(json.dumps(later))
            answer = surface.parse(await ws.receive_str())
            assert answer.error is not None
            assert answer.error.code == surface.VERSION_MISMATCH
        async with http.ws_connect(url, ssl=pin, headers=headers) as ws:
            await ws.send_bytes(b"not text")
            await ws.receive()
            assert ws.closed or ws.close_code is not None
    assert api.core.displays.connected == {}


async def test_the_administrator_says_where_a_display_is(house: Api) -> None:
    pairing_id, code = await pair(house, satellite_device_id="dev-ka")
    display = client(house, code)
    welcome = await display.connect()
    kitchen = surface.Named(id="kitchen", name="Kitchen")
    satellite = surface.Named(id="dev-ka", name="Kitchen A")
    assert welcome.place == surface.Place(satellite=satellite, area=kitchen)

    def told() -> list[surface.Place]:
        return [
            surface.params(surface.Place, n)
            for n in display.notifications
            if n.method == "display.place"
        ]

    # Its satellite moves to another room.
    status, _ = await house.call("PUT", "/api/admin/satellites/dev-ka/room", {"area_id": "attic"})
    await wait_for(lambda: len(told()) == 1)
    attic = surface.Named(id="attic", name="Attic")
    assert told()[-1] == surface.Place(satellite=satellite, area=attic)

    # The administrator says it is in an area, and then nowhere.
    path = f"/api/admin/displays/{pairing_id}/place"
    status, _ = await house.call("PUT", path, {"area_id": "hall"})
    assert status == 204
    await wait_for(lambda: len(told()) == 2)
    assert told()[-1] == surface.Place(area=surface.Named(id="hall", name="Hall"))
    assert house.core.displays.connected[pairing_id].area_id == "hall"
    _, listed = await house.call("GET", "/api/admin/displays")
    placed = listed["displays"][0]["pairing"]
    assert (placed["satellite_device_id"], placed["area_id"]) == (None, "hall")
    assert (await house.call("PUT", path, {}))[0] == 204
    await wait_for(lambda: told()[-1] == surface.Place())
    # Read again with nothing changed, Home Assistant's rooms say nothing new.
    assert await house.core.rooms.refresh()
    await asyncio.sleep(0.05)
    assert len(told()) == 3
    await display.close()

    for body, reason in (
        ({"satellite_device_id": "dev-nowhere"}, "unknown_satellite"),
        ({"area_id": "nowhere"}, "unknown_area"),
    ):
        status, problem = await house.call("PUT", path, body)
        assert (status, problem["error"]["code"]) == (422, reason)
        status, problem = await house.call("POST", "/api/admin/displays", {"name": "x", **body})
        assert (status, problem["error"]["code"]) == (422, reason)
    both = {"satellite_device_id": "dev-ka", "area_id": "hall"}
    assert (await house.call("PUT", path, both))[0] == 422
    assert (await house.call("PUT", "/api/admin/displays/99/place", {}))[0] == 404
    _, audit = await house.call("GET", "/api/admin/audit")
    assert {"pairing": pairing_id, "satellite_device_id": None, "area_id": "hall"} in [
        e["detail"] for e in audit if e["action"] == "display.place"
    ]


async def test_what_home_assistant_does_not_know_is_named_by_its_id(house: Api) -> None:
    code = (await pair(house, satellite_device_id="dev-ka"))[1]
    other = (await pair(house, "Hall display", area_id="hall"))[1]
    house.core.rooms.satellites = {}
    house.core.rooms.device_names = {}
    house.core.rooms.areas = {}
    display = client(house, code)
    welcome = await display.connect()
    assert welcome.place == surface.Place(satellite=surface.Named(id="dev-ka", name="dev-ka"))
    hall = client(house, other, instance="hall")
    welcome = await hall.connect()
    assert welcome.place == surface.Place(area=surface.Named(id="hall", name="hall"))
    # Told the names once Home Assistant has given them.
    assert await house.core.rooms.refresh()
    await wait_for(lambda: "display.place" in [n.method for n in hall.notifications])
    await display.close()
    await hall.close()


async def test_a_pairing_code_holds_the_address_given(api: Api) -> None:
    body = {"name": "Kitchen display", "address": "seneschal.example:8765"}
    status, made = await api.call("POST", "/api/admin/displays", body)
    assert status == 201
    assert surface.Pairing.read(made["code"]).url == "wss://seneschal.example:8765"
    for address in ("https://seneschal.example", "a b", ""):
        body = {"name": "x", "address": address}
        assert (await api.call("POST", "/api/admin/displays", body))[0] == 422
    # Pasted from a message that wrapped it, and with some of it missing.
    code = made["code"]
    assert surface.Pairing.read(f" {code[:50]}\r\n  {code[50:]}\n").code() == code
    for wrong in ("", "hello", code[:-8], code.removeprefix("seneschal:"), "seneschal:e30"):
        with pytest.raises(surface.SurfaceError):
            surface.Pairing.read(wrong)


def test_versions_and_messages() -> None:
    assert surface.agree(["0.1"], ["0.1"]) == "0.1"
    assert surface.agree(["0.2", "0.1"], ["0.1"]) == "0.1"
    assert surface.agree(["0.2"], ["0.1"]) is None
    assert surface.agree(["1.4"], ["1.0"]) == "1.0"
    assert surface.agree(["1.4", "2.1"], ["2.3", "1.9"]) == "2.1"
    assert surface.agree(["2.0"], ["1.3"]) is None
    keys = {
        i: surface.Hello(protocols=surface.PROTOCOLS, instance=i, name="x").key
        for i in ("kitchen", "Hub-2", "9f3c", "_x")
    }
    assert keys == {"kitchen": "kitchen", "Hub-2": "hub_2", "9f3c": "d9f3c", "_x": "d_x"}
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
        return surface.Welcome(protocol="0.2", core="client")

    async def refuse(_message: surface.Envelope) -> None:
        raise Refused(-32010, "not on this screen")

    display.handlers = {"ping": ping, "refuse": refuse}
    await display.connect()
    await wait_for(lambda: pairing_id in api.core.displays.connected)
    connected = api.core.displays.connected[pairing_id]

    answer = await connected.call("ping", surface.Welcome(protocol="0.2", core="core"))
    assert surface.result_of(surface.Welcome, answer).core == "client"
    with pytest.raises(Refusal) as refused:
        await connected.call("refuse", surface.Welcome(protocol="0.2", core="core"))
    assert (refused.value.code, str(refused.value)) == (-32010, "not on this screen")
    with pytest.raises(Refusal):
        await connected.call("unknown", surface.Welcome(protocol="0.2", core="core"))
    await connected.notify("hint", surface.Welcome(protocol="0.2", core="core"))
    # The core sends others of its own, before or after this one.
    await wait_for(lambda: "hint" in [n.method for n in display.notifications])

    # The core's handlers answer the client; bad params are said to be so.
    seen: list[str] = []

    async def echo(_display: Display, message: surface.Envelope) -> surface.Message:
        hello = surface.params(surface.Hello, message)
        seen.append(hello.instance)
        return surface.Welcome(protocol="0.2", core=hello.name)

    async def broken(_display: Display, _message: surface.Envelope) -> None:
        raise RuntimeError("boom")

    api.core.displays.handlers.update({"echo": echo, "broken": broken})
    answer = await display.call("echo", display.hello)
    assert surface.result_of(surface.Welcome, answer).core == "Kitchen display"
    with pytest.raises(Refused) as bad:
        await display.call("echo", surface.Welcome(protocol="0.2", core="x"))
    assert bad.value.code == surface.INVALID_PARAMS
    with pytest.raises(Refused) as failed:
        await display.call("broken", display.hello)
    assert failed.value.code == surface.INTERNAL_ERROR
    assert seen == ["kitchen"]

    await display.close()
    with pytest.raises(DisplayUnavailable):
        await connected.call("ping", surface.Welcome(protocol="0.2", core="core"))
