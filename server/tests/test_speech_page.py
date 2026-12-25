"""The Speech page's API: the upstream servers in order, and what a server offers (ADR-014)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest

from seneschal.core import speech
from seneschal.core.modules import settings_key
from seneschal.modules.stt_wyoming import WyomingSttSettings
from tests.fakes.wyoming_servers import FakeServer, FakeStt, FakeTts
from tests.test_admin_api import Api


@pytest.fixture
async def servers() -> AsyncIterator[tuple[FakeStt, FakeTts]]:
    stt, tts = await FakeStt().start(), await FakeTts(voices=("a", "b")).start()
    yield stt, tts
    await stt.close()
    await tts.close()


async def test_the_servers_are_listed_in_order_with_their_health(api: Api) -> None:
    core = api.core
    settings = WyomingSttSettings(servers=("tcp://stt-a.example:10300", "tcp://stt-b.example:1"))
    await core.modules.configure("stt.wyoming", settings, "test")
    status, out = await api.call("GET", "/api/admin/speech")
    assert status == 200
    assert out["stt"]["module"] == "stt.wyoming"
    assert [s["uri"] for s in out["stt"]["servers"]] == list(settings.servers)
    assert all(s["answered"] for s in out["stt"]["servers"])
    assert out["stt"]["health"]["state"] == "ok"
    assert out["tts"]["installed"] is True
    assert out["speaker_id"] is None

    await core.settings.set(settings_key("stt.wyoming"), settings, "test")
    await api.call("PUT", "/api/admin/modules/stt.wyoming/enabled", {"enabled": False})
    _, out = await api.call("GET", "/api/admin/speech")
    assert out["stt"]["enabled"] is False
    assert out["stt"]["health"] is None
    assert len(out["stt"]["servers"]) == 2


async def test_a_server_says_what_it_offers(api: Api, servers: tuple[FakeStt, FakeTts]) -> None:
    stt, tts = servers
    status, out = await api.call("POST", "/api/admin/speech/describe", {"uri": tts.uri})
    assert status == 200, out
    assert out["reachable"] is True
    [program] = out["tts"]
    assert program["name"] == "fake-tts"
    assert (program["count"], program["installed"], program["names"]) == (2, 2, ["a", "b"])
    assert program["languages"] == ["en"]
    assert out["stt"] == []
    _, out = await api.call("POST", "/api/admin/speech/describe", {"uri": f" {stt.uri} "})
    [program] = out["stt"]
    assert program["languages"] == ["de", "en"]
    assert program["names"] == ["small-int8"]


async def test_a_server_that_cannot_answer(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    status, out = await api.call(
        "POST", "/api/admin/speech/describe", {"uri": "http://stt.example"}
    )
    assert status == 422
    assert out["error"]["code"] == "invalid_uri"
    closed = await FakeTts().start()
    uri = closed.uri
    await closed.close()
    _, out = await api.call("POST", "/api/admin/speech/describe", {"uri": uri})
    assert out["reachable"] is False
    assert out["problem"]

    class Silent(FakeServer):
        async def handle(self, event: object, writer: asyncio.StreamWriter) -> bool:
            await asyncio.sleep(1)
            return True

    class Rude(FakeServer):
        async def handle(self, event: object, writer: asyncio.StreamWriter) -> bool:
            return False

    class Web(FakeServer):
        async def handle(self, event: object, writer: asyncio.StreamWriter) -> bool:
            writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            await writer.drain()
            return False

    class Odd(FakeServer):
        async def handle(self, event: object, writer: asyncio.StreamWriter) -> bool:
            writer.write(b'["not", "an", "event"]\n')
            await writer.drain()
            return True

    monkeypatch.setattr(speech, "DESCRIBE_TIMEOUT_S", 0.1)
    for server, problem in (
        (Silent(), "did not answer in time"),
        (Rude(), speech.NOT_WYOMING),
        (Web(), speech.NOT_WYOMING),
        (Odd(), speech.NOT_WYOMING),
    ):
        await server.start()
        try:
            _, out = await api.call("POST", "/api/admin/speech/describe", {"uri": server.uri})
        finally:
            await server.close()
        assert out["reachable"] is False
        assert problem in out["problem"]
