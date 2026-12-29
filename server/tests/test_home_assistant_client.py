import asyncio
from collections.abc import AsyncIterator

import pytest

from seneschal.transports import home_assistant as ha_mod
from seneschal.transports.home_assistant import (
    HomeAssistantClient,
    HomeAssistantConfig,
    HomeAssistantError,
    HomeAssistantUnavailable,
)
from tests.fakes.home_assistant import TOKEN, FakeHomeAssistant


@pytest.fixture
async def fake_ha() -> AsyncIterator[FakeHomeAssistant]:
    fake = FakeHomeAssistant()
    await fake.start()
    yield fake
    await fake.close()


async def test_command_round_trip(fake_ha: FakeHomeAssistant) -> None:
    fake_ha.handlers["ping_test"] = lambda msg: {"echo": msg["value"]}
    client = HomeAssistantClient(HomeAssistantConfig(url=fake_ha.url, token=TOKEN))
    await client.start()
    assert await client.wait_connected(5)
    assert client.ha_version == "2027.1.0"
    assert await client.command("ping_test", value=3) == {"echo": 3}
    assert client.health().state == "ok"
    await client.stop()


async def test_error_result_raises(fake_ha: FakeHomeAssistant) -> None:
    def deny(_msg: dict[str, object]) -> object:
        raise PermissionError

    fake_ha.handlers["admin_only"] = deny
    client = HomeAssistantClient(HomeAssistantConfig(url=fake_ha.url, token=TOKEN))
    await client.start()
    assert await client.wait_connected(5)
    with pytest.raises(HomeAssistantError) as err:
        await client.command("admin_only")
    assert err.value.code == "unauthorized"
    await client.stop()


async def test_bad_token_reports_down(fake_ha: FakeHomeAssistant) -> None:
    client = HomeAssistantClient(HomeAssistantConfig(url=fake_ha.url, token="wrong"))
    await client.start()
    assert not await client.wait_connected(0.5)
    assert client.health().state == "down"
    with pytest.raises(HomeAssistantUnavailable):
        await client.command("anything")
    await client.stop()


async def test_reconnects_after_drop(
    fake_ha: FakeHomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ha_mod, "BACKOFF_START_S", 0.05)
    fake_ha.handlers["ping_test"] = lambda _msg: "pong"
    client = HomeAssistantClient(HomeAssistantConfig(url=fake_ha.url, token=TOKEN))
    await client.start()
    assert await client.wait_connected(5)
    await fake_ha.drop_connections()
    assert await client.wait_connected(5)
    for _ in range(50):
        try:
            assert await client.command("ping_test") == "pong"
            break
        except HomeAssistantUnavailable:
            import asyncio

            await asyncio.sleep(0.05)
    else:
        pytest.fail("did not reconnect")
    await client.stop()


async def test_no_answer_in_time_is_unavailable(
    fake_ha: FakeHomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Callers fall back when Home Assistant is away; one that never answers is no different."""
    monkeypatch.setattr(ha_mod, "COMMAND_TIMEOUT_S", 0.05)
    client = HomeAssistantClient(HomeAssistantConfig(url=fake_ha.url, token=TOKEN))
    await client.start()
    assert await client.wait_connected(5)

    async def swallow(_text: str) -> None:
        """Sent, but Home Assistant never answers."""

    assert client._ws is not None  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(client._ws, "send_str", swallow)  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(HomeAssistantUnavailable, match="no answer to slow"):
        await client.command("slow")
    with pytest.raises(HomeAssistantUnavailable, match="no answer to slow_events"):
        await client.subscribe(lambda _event: None, "slow_events")
    assert client.connected
    await client.stop()


async def test_a_followed_subscription_is_made_again(
    fake_ha: FakeHomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ha_mod, "BACKOFF_FIRST_S", 0.01, raising=False)
    fake_ha.handlers["things"] = lambda _m: None
    fake_ha.handlers["unsubscribe_events"] = lambda _m: None
    fake_ha.first_events["things"] = lambda m: {"first": m["of"]}
    client = HomeAssistantClient(HomeAssistantConfig(url=fake_ha.url, token=TOKEN))
    with pytest.raises(HomeAssistantUnavailable):
        await client.follow(lambda _event: None, "things", of="a")
    await client.start()
    assert await client.wait_connected(5)
    events: list[dict[str, object]] = []
    stop = await client.follow(events.append, "things", of="a")

    async def reach(count: int) -> None:
        for _ in range(500):
            if len(events) == count:
                return
            await asyncio.sleep(0.01)
        raise AssertionError(events)

    await reach(1)
    await fake_ha.drop_connections()
    await reach(2)
    assert events == [{"first": "a"}] * 2
    stop()
    stop()
    for _ in range(100):
        if any(m["type"] == "unsubscribe_events" for m in fake_ha.received):
            break
        await asyncio.sleep(0.01)
    asked = [m["id"] for m in fake_ha.received if m["type"] == "things"]
    assert [m["subscription"] for m in fake_ha.received if m["type"] == "unsubscribe_events"] == [
        asked[-1]
    ]
    await fake_ha.push_to("things", {"late": True})
    await fake_ha.drop_connections()
    assert await client.wait_connected(5)
    await asyncio.sleep(0.05)
    assert len(events) == 2
    await client.stop()
