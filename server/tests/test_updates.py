"""Whether a newer release is out (ADR-020 point 6)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest
from aiohttp import web

from seneschal.core import updates
from seneschal.core.updates import (
    UpdateCheck,
    UpdateSettings,
    is_newer,
    parse_release,
    version_key,
)
from tests.ports import free_port
from tests.test_admin_api import Api

RELEASE = {
    "tag_name": "v1.2.0",
    "html_url": "https://example.com/releases/v1.2.0",
    "published_at": "2027-03-01T10:00:00Z",
}


def test_versions_compare_with_pre_releases_first() -> None:
    assert version_key("v1.2.3") == (1, 2, 3, 1, ())
    assert version_key("nightly") is None
    assert is_newer("1.0.0", "0.0.0")
    assert is_newer("v1.0.0", "1.0.0-rc1")
    assert is_newer("1.0.0-rc2", "1.0.0~rc1")
    assert is_newer("1.0.0rc10", "1.0.0rc2")
    assert not is_newer("1.0.0rc2", "1.0.0rc10")
    assert is_newer("1.0.0rc1", "1.0.0b3")
    assert not is_newer("1.0.0", "1.0.0")
    assert not is_newer("0.9.9", "1.0.0")
    assert not is_newer("latest", "1.0.0")


def test_a_release_is_read_from_the_api_s_answer() -> None:
    release = parse_release(RELEASE)
    assert (release.version, release.published) == ("1.2.0", "2027-03-01T10:00:00Z")
    bad_answers: list[object] = [
        [],
        {"tag_name": "next"},
        {"tag_name": "v1.0.0", "html_url": "http://x"},
    ]
    for bad in bad_answers:
        with pytest.raises(ValueError, match=r"release|version|page"):
            parse_release(bad)


async def test_a_newer_release_is_a_notice_while_checks_are_on() -> None:
    settings = [UpdateSettings()]
    answers: list[object] = [RELEASE]
    urls: list[str] = []

    async def fetch(url: str) -> object:
        urls.append(url)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    check = UpdateCheck(lambda: settings[0], fetch, current="1.1.0")
    assert check.state().checked_ms is None
    assert check.notice() is None
    state = await check.check()
    assert urls == [updates.DEFAULT_URL]
    assert state.newer
    assert state.checked_ms is not None
    assert check.notice() == "Seneschal 1.2.0 is available: https://example.com/releases/v1.2.0"
    settings[0] = UpdateSettings(check=False)
    assert check.notice() is None

    # A failed check keeps what was found, and says why.
    answers.append(TimeoutError("slow"))
    state = await check.check()
    assert state.latest is not None
    assert "TimeoutError" in state.problem
    answers.append(LookupError("no release has been published yet"))
    state = await check.check()
    assert state.latest is None
    assert state.problem == "no release has been published yet"


async def test_checks_run_daily_while_on() -> None:
    settings = [UpdateSettings(check=False)]
    calls: list[str] = []

    async def fetch(url: str) -> object:
        calls.append(url)
        return RELEASE

    check = UpdateCheck(lambda: settings[0], fetch, current="1.2.0")
    task = asyncio.create_task(check.run(first_s=0, interval_s=0.01))
    await asyncio.sleep(0.05)
    assert calls == []
    settings[0] = UpdateSettings()
    await asyncio.sleep(0.05)
    task.cancel()
    assert calls
    assert not check.state().newer


@pytest.fixture
async def releases() -> AsyncIterator[str]:
    async def latest(_r: web.Request) -> web.Response:
        return web.json_response(RELEASE)

    async def missing(_r: web.Request) -> web.Response:
        return web.json_response({"message": "Not Found"}, status=404)

    async def huge(_r: web.Request) -> web.Response:
        return web.Response(body=b"[" + b"0," * updates.MAX_BYTES + b"0]")

    async def agent(r: web.Request) -> web.Response:
        return web.json_response({"agent": r.headers.get("User-Agent")})

    app = web.Application()
    app.router.add_get("/latest", latest)
    app.router.add_get("/missing", missing)
    app.router.add_get("/huge", huge)
    app.router.add_get("/agent", agent)
    runner = web.AppRunner(app)
    await runner.setup()
    port = free_port()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    yield f"http://127.0.0.1:{port}"
    await runner.cleanup()


async def test_the_releases_api_is_asked_with_only_the_version(releases: str) -> None:
    assert await updates.fetch_json(f"{releases}/latest") == RELEASE
    assert await updates.fetch_json(f"{releases}/agent") == {"agent": "Seneschal/0.0.0"}
    with pytest.raises(LookupError):
        await updates.fetch_json(f"{releases}/missing")
    with pytest.raises(ValueError, match="too large"):
        await updates.fetch_json(f"{releases}/huge")


async def test_the_updates_card_s_api(api: Api, releases: str) -> None:
    core = api.core
    status, out = await api.call("GET", "/api/admin/updates")
    assert status == 200
    assert out["value"] == {"check": True, "url": updates.DEFAULT_URL}
    assert out["state"]["current"] == "0.0.0"
    assert out["state"]["checked_ms"] is None

    value = {"check": True, "url": f"{releases}/latest"}
    status, out = await api.call("PUT", "/api/admin/updates/settings", {"value": value})
    assert status == 200, out
    assert core.update_settings.url == value["url"]
    status, out = await api.call("POST", "/api/admin/updates/check")
    assert status == 200
    assert out["state"]["latest"]["version"] == "1.2.0"
    assert out["state"]["newer"] is True
    _, health = await api.call("GET", "/api/admin/health")
    assert any(n.startswith("Seneschal 1.2.0 is available") for n in health["notices"])

    off = {"check": False, "url": value["url"]}
    _, out = await api.call("PUT", "/api/admin/updates/settings", {"value": off})
    assert out["state"]["check"] is False
    _, health = await api.call("GET", "/api/admin/health")
    assert not any("is available" in n for n in health["notices"])
    audit = [(r[2], r[3]) for r in await core.audit.recent()]
    assert ("settings.set", '{"key": "updates"}') in audit
    assert "updates" in core.settings_sections()
    status, _ = await api.call(
        "PUT", "/api/admin/updates/settings", {"value": {"check": True, "url": "ftp://x"}}
    )
    assert status == 422
