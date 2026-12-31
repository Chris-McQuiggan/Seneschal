"""The Admin API over HTTPS against a running core (ADR-014, ADR-023)."""

import asyncio
import base64
import re
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import aiohttp
import pytest

from seneschal.core import app as core_app
from seneschal.core import totp
from seneschal.core.accounts import SETUP_CODE_FILE
from seneschal.core.app import Core
from seneschal.core.characters import default_character
from seneschal.core.config import CoreConfig, Seed
from seneschal.core.rooms import Area
from seneschal.core.satellites import Satellites
from seneschal.transports.admin_api import COOKIE
from tests.fakes.home_assistant import TOKEN, FakeHomeAssistant
from tests.fakes.passkey_device import PasskeyDevice
from tests.ports import free_port
from tests.test_ha_setup import Home, entities
from tests.test_satellites import FakeHa

PASSWORD = "correct horse battery"

#: What the panel asks for with POST or DELETE that changes nothing, so the audit log has no entry
#: for it: checks, previews, an authenticator app or passkey not yet confirmed, and enrolment
#: recordings, which are kept only when enrolment ends.
CHANGES_NOTHING = re.compile(
    r"/api/admin/(account/authenticator|(account/passkeys|session/passkey)/begin|character-imports/inspect|characters/[^/]+/(packs/[^/]+/(preview|sample)|"
    r"voice-check)|ha-setup/start|sentences/try|phrases/check|people/[^/]+/(samples|enrolment)|"
    r"settings/import/check|speech/(describe|discover|profile|test)|updates/check|voices/preview)"
)


class Api:
    def __init__(self, core: Core, ha: FakeHomeAssistant, http: aiohttp.ClientSession) -> None:
        self.core = core
        self.ha = ha
        self.http = http
        self.base = f"https://127.0.0.1:{core.config.http_port}"
        self.csrf = ""

    async def call(
        self, method: str, path: str, json: object = None, **headers: str
    ) -> tuple[int, Any]:
        if self.csrf and method not in {"GET", "HEAD"}:
            headers.setdefault("X-CSRF-Token", self.csrf)
        before = await self._audited()
        async with self.http.request(
            method, self.base + path, json=json, headers=headers, ssl=False
        ) as r:
            text = await r.text()
            data: Any = None
            if r.content_type == "application/json" and text:
                data = await r.json()
            elif text:
                data = text
        # A PUT may store what was already there; test_audit.py checks those that matter.
        if r.ok and method in {"POST", "DELETE"} and not CHANGES_NOTHING.fullmatch(path):
            assert await self._audited() > before, f"{method} {path} is not in the audit log"
        return r.status, data

    async def _audited(self) -> int:
        """The newest audit entry's ID."""
        rows = await self.core.db.query("SELECT COALESCE(MAX(id), 0) FROM audit")
        return int(str(rows[0][0]))

    def code(self) -> str:
        return (self.core.config.data_dir / SETUP_CODE_FILE).read_text().strip()

    async def set_up(self) -> None:
        status, data = await self.call(
            "POST", "/api/admin/setup", {"code": self.code(), "name": "admin", "password": PASSWORD}
        )
        assert status == 200, data
        self.csrf = data["csrf"]


def make_config(tmp_path: Path, ha: FakeHomeAssistant, **seed: Any) -> CoreConfig:
    return CoreConfig(
        data_dir=tmp_path / "data",
        http_host="127.0.0.1",
        http_port=free_port(),
        key_file=tmp_path / "keys" / "seneschal.key",
        seed=Seed(ha_url=ha.url, ha_token=TOKEN, announce=False, **seed),
    )


@pytest.fixture
async def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Api]:
    panel = tmp_path / "panel"
    (panel / "assets").mkdir(parents=True)
    (panel / "index.html").write_text("<!doctype html><title>panel</title>")
    (panel / "assets" / "app-1234.js").write_text("console.log(1)")
    monkeypatch.setattr(core_app, "PANEL_DIR", panel)
    ha = FakeHomeAssistant()
    await ha.start()
    ha.handlers["subscribe_events"] = lambda _msg: None
    core = Core(make_config(tmp_path, ha))
    await core.start()
    jar = aiohttp.CookieJar(unsafe=True)
    async with aiohttp.ClientSession(cookie_jar=jar) as http:
        yield Api(core, ha, http)
    await core.stop()
    await ha.close()


async def test_first_account_through_the_setup_code(api: Api) -> None:
    status, before = await api.call("GET", "/api/admin/setup")
    assert (status, before["needs_account"]) == (200, True)
    assert (await api.call("GET", "/api/admin/health"))[0] == 401
    status, data = await api.call(
        "POST",
        "/api/admin/setup",
        {"code": "AAAA-AAAA-AAAA-AAAA", "name": "a", "password": PASSWORD},
    )
    assert (status, data["error"]["code"]) == (401, "setup_code_wrong")
    await api.set_up()
    assert not (api.core.config.data_dir / SETUP_CODE_FILE).exists()
    status, data = await api.call("GET", "/api/admin/session")
    assert status == 200
    assert data["account"]["name"] == "admin"
    assert data["csrf"] == api.csrf
    status, after = await api.call("GET", "/api/admin/setup")
    assert after == {"needs_account": False, "passkeys": False, "run": before["run"]}
    status, health = await api.call("GET", "/api/admin/health")
    assert status == 200
    assert health["components"]["home_assistant"]["state"] == "ok"
    status, data = await api.call(
        "POST", "/api/admin/setup", {"code": "x", "name": "b", "password": PASSWORD}
    )
    assert status == 401


async def test_cookie_and_headers(api: Api) -> None:
    async with api.http.post(
        api.base + "/api/admin/setup",
        json={"code": api.code(), "name": "admin", "password": PASSWORD},
        ssl=False,
    ) as r:
        cookie = r.cookies[COOKIE]
        assert cookie["httponly"]
        assert cookie["secure"]
        assert cookie["samesite"] == "Strict"
        assert r.headers["Cache-Control"] == "no-store"
        assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
        assert "media-src 'self' blob:;" in r.headers["Content-Security-Policy"]
        assert r.headers["X-Content-Type-Options"] == "nosniff"


async def test_changes_need_the_csrf_token_and_our_origin(api: Api) -> None:
    await api.set_up()
    body = {"value": {"ha_url": api.ha.url, "announce": False}}
    status, data = await api.call(
        "PUT", "/api/admin/settings/core", body, **{"X-CSRF-Token": "forged"}
    )
    assert (status, data["error"]["code"]) == (403, "csrf")
    status, data = await api.call(
        "PUT", "/api/admin/settings/core", body, Origin="https://evil.example"
    )
    assert (status, data["error"]["code"]) == (403, "origin")
    status, data = await api.call("PUT", "/api/admin/settings/core", body, Origin=api.base)
    assert status == 200, data
    async with api.http.put(
        api.base + "/api/admin/settings/core",
        data="{}",
        headers={"X-CSRF-Token": api.csrf},
        ssl=False,
    ) as r:
        assert r.status == 415
    status, data = await api.call("PUT", "/api/admin/settings/core", {"value": {"nope": 1}})
    assert (status, data["error"]["code"]) == (422, "invalid")


async def test_core_settings_and_the_token(api: Api) -> None:
    await api.set_up()
    status, data = await api.call("GET", "/api/admin/settings/core")
    assert status == 200
    assert data["value"]["ha_url"] == api.ha.url.rstrip("/")
    assert data["ha_token_set"]
    assert data["secrets_unlocked"]
    assert "ha_url" in data["json_schema"]["properties"]
    assert TOKEN not in str(data)

    value = {**data["value"], "allowed_hosts": ["192.0.2.0/24"]}
    status, data = await api.call(
        "PUT", "/api/admin/settings/core", {"value": value, "ha_token": "wrong-token"}
    )
    assert status == 200
    assert data["value"]["allowed_hosts"] == ["192.0.2.0/24"]
    for _ in range(100):
        if not api.core.ha.connected and "Invalid" in api.core.ha.last_error:
            break
        await asyncio.sleep(0.05)
    assert api.core.health().components["home_assistant"].state == "down"

    status, _ = await api.call(
        "PUT", "/api/admin/settings/core", {"value": value, "ha_token": TOKEN}
    )
    assert status == 200
    assert await api.core.ha.wait_connected(5)

    status, data = await api.call(
        "PUT", "/api/admin/settings/core", {"value": value, "ha_token": ""}
    )
    assert status == 200
    assert not data["ha_token_set"]
    assert not api.core.ha.configured
    health = api.core.health().components
    assert health["home_assistant"].reason == "Home Assistant is not set up yet"
    assert health["home_assistant"].needs_setup
    # What waits for it says so, rather than looking broken itself.
    assert health["core.skill.timers"].because == "home_assistant"
    assert health["core.stt.wyoming"].needs_setup
    status, audit = await api.call("GET", "/api/admin/audit?limit=50")
    actions = [(e["actor"], e["action"]) for e in audit]
    assert ("admin", "settings.set") in actions
    assert ("admin", "secret.delete") in actions
    assert all(TOKEN not in str(e) and "wrong-token" not in str(e) for e in audit)
    assert (await api.call("GET", "/api/admin/audit?limit=x"))[0] == 400


async def test_accounts_and_passwords(api: Api) -> None:
    await api.set_up()
    status, robin = await api.call(
        "POST", "/api/admin/accounts", {"name": "Robin", "password": PASSWORD}
    )
    assert status == 201
    status, data = await api.call(
        "POST", "/api/admin/accounts", {"name": "robin", "password": PASSWORD}
    )
    assert (status, data["error"]["code"]) == (409, "name_taken")
    status, listed = await api.call("GET", "/api/admin/accounts")
    assert [a["name"] for a in listed] == ["admin", "Robin"]
    me = listed[0]["id"]
    status, data = await api.call("DELETE", f"/api/admin/accounts/{me}")
    assert (status, data["error"]["code"]) == (409, "own_account")
    assert (await api.call("DELETE", f"/api/admin/accounts/{robin['id']}"))[0] == 204

    status, data = await api.call(
        "POST", "/api/admin/account/password", {"current": "wrong", "new": "another long one"}
    )
    assert (status, data["error"]["code"]) == (403, "password_wrong")
    status, _ = await api.call(
        "POST", "/api/admin/account/password", {"current": PASSWORD, "new": "another long one"}
    )
    assert status == 204
    assert (await api.call("GET", "/api/admin/session"))[0] == 401
    status, data = await api.call(
        "POST", "/api/admin/session", {"name": "admin", "password": "another long one"}
    )
    assert status == 200
    api.csrf = data["csrf"]
    assert (await api.call("DELETE", "/api/admin/session"))[0] == 204
    assert (await api.call("GET", "/api/admin/health"))[0] == 401


async def test_sign_in_is_limited(api: Api) -> None:
    await api.set_up()
    await api.call("DELETE", "/api/admin/session")
    for _ in range(5):
        status, _ = await api.call(
            "POST", "/api/admin/session", {"name": "admin", "password": "wrong password"}
        )
        assert status == 401
    status, data = await api.call(
        "POST", "/api/admin/session", {"name": "admin", "password": PASSWORD}
    )
    assert (status, data["error"]["code"]) == (429, "rate_limited")


async def test_tls_paths_and_panel(api: Api) -> None:
    await api.set_up()
    status, data = await api.call("GET", "/api/admin/tls")
    assert status == 200
    assert data["self_signed"]
    assert len(data["fingerprint"]) == 95
    assert (await api.call("GET", "/api/admin/nothing"))[0] == 404
    api.http.cookie_jar.clear()
    assert (await api.call("GET", "/api/admin/nothing"))[0] == 401
    assert await api.call("GET", "/") == (200, "<!doctype html><title>panel</title>")
    assert await api.call("GET", "/devices/kitchen") == (200, "<!doctype html><title>panel</title>")
    # One from before an update is gone, not the page itself, which is no script.
    assert (await api.call("GET", "/assets/app-old.js"))[0] == 404
    async with api.http.get(api.base + "/assets/app-1234.js", ssl=False) as r:
        assert r.status == 200
        assert "immutable" in r.headers["Cache-Control"]
    status, text = await api.call("GET", "/../../keys/seneschal.key")
    assert status == 200
    assert "panel" in text
    status, text = await api.call("GET", "/healthz")
    assert (status, text) == (200, "ok\n")
    async with api.http.get(
        api.base + "/.well-known/change-password", ssl=False, allow_redirects=False
    ) as r:
        assert (r.status, r.headers["Location"]) == (302, "/accounts?change-password=1")


async def test_unbuilt_panel_and_seed_used_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(core_app, "PANEL_DIR", tmp_path / "missing")
    ha = FakeHomeAssistant()
    await ha.start()
    ha.handlers["subscribe_events"] = lambda _msg: None
    config = make_config(tmp_path, ha)
    core = Core(config)
    await core.start()
    async with (
        aiohttp.ClientSession() as http,
        http.get(f"https://127.0.0.1:{config.http_port}/", ssl=False) as r,
    ):
        assert r.status == 503
        assert "not built" in await r.text()
    await core.stop()

    again = Core(config.model_copy(update={"http_port": free_port()}))
    await again.start()
    try:
        notices = again.health().notices
        assert any("SENESCHAL_HA_URL" in n and "no longer used" in n for n in notices)
        assert await again.ha.wait_connected(5)
    finally:
        await again.stop()
        await ha.close()


async def test_core_without_home_assistant_or_key(tmp_path: Path) -> None:
    blocked = tmp_path / "blocked"
    blocked.write_text("a file, not a directory")
    config = CoreConfig(
        data_dir=tmp_path / "data",
        http_host="127.0.0.1",
        http_port=free_port(),
        key_file=blocked / "seneschal.key",
        seed=Seed(ha_url="http://ha.example:8123", ha_token=TOKEN, announce=False),
    )
    core = Core(config)
    await core.start()
    try:
        health = core.health()
        assert health.components["secrets"].state == "down"
        assert health.components["home_assistant"].reason == "Home Assistant is not set up yet"
    finally:
        await core.stop()


async def test_devices(api: Api) -> None:
    fake = FakeHa()
    for type_ in [
        *fake.registries,
        "get_states",
        "call_service",
        "assist_satellite/get_configuration",
    ]:
        api.ha.handlers[type_] = lambda msg, t=type_: fake.handle(t, msg)
    await api.set_up()
    assert await api.core.rooms.refresh()
    api.core.satellites = Satellites(api.core.ha, api.core.rooms, api.core.pipelines, settle_s=0)

    status, data = await api.call("GET", "/api/admin/satellites")
    assert status == 200, data
    assert [s["device_id"] for s in data["satellites"]] == ["dev-esp", "dev-wy"]
    assert [a["id"] for a in data["areas"]] == ["hall", "kitchen"]

    status, data = await api.call(
        "PUT", "/api/admin/satellites/dev-esp", {"wake_word_2": "Hey Jarvis"}
    )
    assert status == 200, data
    assert data["settled"]
    assert data["satellite"]["slots"][1]["wake_word"]["current"] == "Hey Jarvis"
    status, data = await api.call(
        "PUT", "/api/admin/satellites/dev-esp", {"wake_word_2": "Hey Nobody"}
    )
    assert (status, data["error"]["code"]) == (422, "unknown_option")
    status, data = await api.call("PUT", "/api/admin/satellites/dev-light", {})
    assert (status, data["error"]["code"]) == (404, "not_found")

    status, data = await api.call("PUT", "/api/admin/satellites/dev-esp/room", {"area_id": "hall"})
    assert status == 200, data
    assert (data["room_override"], data["room"]["name"]) == ("hall", "Hall")
    assert api.core.rooms.room_for("dev-esp", None) == Area("hall", "Hall")
    status, data = await api.call("PUT", "/api/admin/satellites/dev-esp/room", {"area_id": "attic"})
    assert (status, data["error"]["code"]) == (422, "unknown_area")
    status, data = await api.call("PUT", "/api/admin/satellites/dev-light/room", {"area_id": None})
    assert (status, data["error"]["code"]) == (404, "not_found")
    status, data = await api.call("PUT", "/api/admin/satellites/dev-esp/room", {"area_id": None})
    assert (status, data["room_override"]) == (200, None)

    status, audit = await api.call("GET", "/api/admin/audit")
    actions = [e["action"] for e in audit]
    assert "satellite.assign" in actions
    assign = next(e for e in audit if e["action"] == "satellite.assign")
    assert assign["detail"]["device"] == "dev-esp"

    del api.ha.handlers["get_states"]
    status, data = await api.call("GET", "/api/admin/satellites")
    assert (status, data["error"]["code"]) == (502, "ha_error")
    await api.core.ha.configure(None)
    status, data = await api.call("GET", "/api/admin/satellites")
    assert (status, data["error"]["code"]) == (503, "ha_unavailable")


async def test_set_up_in_home_assistant(api: Api) -> None:
    home = Home(api.ha)
    home.origin = api.base
    home.registry.extend(entities(default_character()))
    await api.set_up()

    status, info = await api.call("GET", "/api/admin/ha-setup")
    assert status == 200
    assert info["ha_url"] == api.ha.url.rstrip("/")
    assert info["announce_address"] is None
    assert info["calendar"]
    (character,) = info["characters"]
    assert character["pipeline_name"] == "Seneschal - Isabeau"
    assert character["voice"] == "isabeau"
    assert character["agent_name"] == "Seneschal - Isabeau agent"

    status, data = await api.call(
        "POST", "/api/admin/ha-setup/start", {"ha_url": "javascript:alert(1)"}
    )
    assert status == 422
    status, data = await api.call(
        "POST",
        "/api/admin/ha-setup/start",
        {
            "ha_url": "http://ha.example:8123",
            "wyoming_host": "seneschal.example",
            "calendar": True,
        },
    )
    assert status == 200, data
    query = parse_qs(urlparse(str(data["authorize_url"])).query)
    assert query["client_id"] == [f"{api.base}/"]
    assert query["redirect_uri"] == [f"{api.base}/setup"]

    status, report = await api.call(
        "POST", "/api/admin/ha-setup/finish", {"state": query["state"][0], "code": "good-code"}
    )
    assert status == 200, report
    assert report["revoked"]
    assert report["characters"][0]["pipeline"] == "created"
    assert report["calendar"]["calendar"] == "made"
    status, info = await api.call("GET", "/api/admin/ha-setup")
    assert not info["calendar"]  # it is the one for alarms and reminders now
    status, data = await api.call(
        "POST", "/api/admin/ha-setup/finish", {"state": query["state"][0], "code": "good-code"}
    )
    assert (status, data["error"]["code"]) == (409, "state_unknown")

    status, audit = await api.call("GET", "/api/admin/audit")
    run = next(e for e in audit if e["action"] == "ha_setup.run")
    assert run["detail"]["characters"] == {"isabeau": "entry existing, pipeline created"}
    assert "admin-access" not in str(audit)
    assert "admin-refresh" not in str(audit)


async def test_two_step_sign_in_over_the_api(api: Api) -> None:
    await api.set_up()
    status, new = await api.call("POST", "/api/admin/account/authenticator", {"password": PASSWORD})
    assert status == 200
    assert new["uri"].startswith("otpauth://totp/Seneschal:admin?")
    secret = base64.b32decode(new["secret"])
    code = totp.code_at(secret, int(time.time()) // 30)
    status, data = await api.call("PUT", "/api/admin/account/authenticator", {"code": code})
    assert status == 200
    assert len(data["codes"]) == 10
    account = (await api.call("GET", "/api/admin/session"))[1]["account"]
    assert account["two_step"]
    assert account["recovery_codes"] == 10
    status, data = await api.call(
        "POST", "/api/admin/account/recovery-codes", {"password": PASSWORD}
    )
    assert status == 200
    recovery = data["codes"][0]

    await api.call("DELETE", "/api/admin/session")
    sign_in = {"name": "admin", "password": PASSWORD}
    status, data = await api.call("POST", "/api/admin/session", sign_in)
    assert (status, data["error"]["code"]) == (401, "code_needed")
    status, data = await api.call("POST", "/api/admin/session", sign_in | {"code": "nonsense"})
    assert (status, data["error"]["code"]) == (403, "code_wrong")
    status, data = await api.call("POST", "/api/admin/session", sign_in | {"code": recovery})
    assert status == 200
    api.csrf = data["csrf"]
    off = f"/api/admin/accounts/{account['id']}/two-step-off"
    assert (await api.call("POST", off, {"password": "not the password"}))[0] == 403
    assert (await api.call("POST", off, {"password": PASSWORD}))[0] == 204
    assert not (await api.call("GET", "/api/admin/session"))[1]["account"]["two_step"]


async def test_passkeys_over_the_api(api: Api) -> None:
    await api.set_up()
    status, data = await api.call("GET", "/api/admin/account/passkeys")
    assert (status, data) == (200, {"host": None, "passkeys": []})  # opened by an IP address
    status, data = await api.call("POST", "/api/admin/session/passkey/begin")
    assert (status, data["error"]["code"]) == (409, "passkeys_unavailable")

    # As a reverse proxy passes it on: the host name the browser used, on the core's own HTTPS.
    at = {"Host": "panel.example", "Origin": "https://panel.example"}
    device = PasskeyDevice("https://panel.example")
    status, data = await api.call("GET", "/api/admin/account/passkeys", **at)
    assert data["host"] == "panel.example"
    begin = "/api/admin/account/passkeys/begin"
    status, data = await api.call("POST", begin, {"password": PASSWORD}, **at)
    assert status == 200
    new = {"name": "Phone", "credential": device.make(data["options"])}
    assert (await api.call("POST", "/api/admin/account/passkeys", new, **at))[0] == 204
    status, data = await api.call("GET", "/api/admin/account/passkeys", **at)
    [passkey] = data["passkeys"]
    assert (passkey["name"], passkey["last_used_ms"]) == ("Phone", None)

    await api.call("DELETE", "/api/admin/session")
    assert (await api.call("GET", "/api/admin/setup", **at))[1]["passkeys"]
    assert not (await api.call("GET", "/api/admin/setup"))[1]["passkeys"]
    status, data = await api.call("POST", "/api/admin/session/passkey/begin", **at)
    answer = {"credential": device.sign(data["options"])}
    status, data = await api.call("POST", "/api/admin/session/passkey", answer, **at)
    assert (status, data["account"]["name"]) == (200, "admin")
    api.csrf = data["csrf"]
    remove = f"/api/admin/account/passkeys/{passkey['id']}/remove"
    assert (await api.call("POST", remove, {"password": PASSWORD}))[0] == 204
