"""The Modules page's API: installed modules, and switching them on and off (ADR-014,
acceptance criterion 9)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from seneschal.api import Outcome, ReadyVoice, RequestContext
from seneschal.core.app import Core
from seneschal.core.modules import MODULES_SETTINGS, ModuleHost, ModulesSettings
from seneschal.core.responder import plain_reply
from seneschal.core.schema import MIGRATIONS
from seneschal.core.settings import SettingsStore
from seneschal.core.storage import Database
from seneschal.modules.stt_wyoming import WyomingSttSettings
from seneschal.modules.tts_wyoming import WyomingTts, WyomingTtsSettings
from tests.fakes.home_assistant import FakeHomeAssistant
from tests.fakes.host import FakeHa
from tests.test_admin_api import Api, make_config
from tests.test_core_parts import Crashes, Good


async def test_modules_are_listed_from_their_manifests(api: Api) -> None:
    status, modules = await api.call("GET", "/api/admin/modules")
    assert status == 200
    by_id = {m["id"]: m for m in modules}
    assert list(by_id) == sorted(by_id)
    maths = by_id["core.skill.maths"]
    assert maths["enabled"] is True
    assert maths["running"] is True
    assert maths["health"]["state"] == "ok"
    assert maths["kinds"] == ["skill"]
    assert maths["tools"]
    assert by_id["core.skill.timers"]["ha_actions"] == [
        "timer_list.create_timer",
        "timer_list.cancel_timer",
        "timer_list.pause_timer",
        "timer_list.unpause_timer",
        "timer_list.add_time",
        "timer_list.subtract_time",
        "assist_satellite.announce",
        "switch.turn_on",
        "switch.turn_off",
    ]
    assert by_id["core.stt.wyoming"]["network"] == ["{setting: servers}"]
    assert by_id["core.skill.display"]["runtime_tools"] is True


async def test_a_module_switched_off_stops_and_has_no_health(api: Api) -> None:
    core = api.core
    assert any(mid == "core.skill.maths" for mid, _ in core.modules.tools().values())
    status, maths = await api.call(
        "PUT", "/api/admin/modules/core.skill.maths/enabled", {"enabled": False}
    )
    assert status == 200, maths
    assert maths["enabled"] is False
    assert maths["running"] is False
    assert maths["health"] is None
    assert not any(mid == "core.skill.maths" for mid, _ in core.modules.tools().values())
    _, health = await api.call("GET", "/api/admin/health")
    assert "core.skill.maths" not in health["components"]
    stored = await core.settings.get(MODULES_SETTINGS, ModulesSettings)
    assert stored.disabled == ("core.skill.maths",)
    actions = [r[2] for r in await core.audit.recent()]
    assert "module.disable" in actions

    # Saying it again changes nothing and records nothing more.
    await api.call("PUT", "/api/admin/modules/core.skill.maths/enabled", {"enabled": False})
    actions = [r[2] for r in await core.audit.recent()]
    assert actions.count("module.disable") == 1

    status, maths = await api.call(
        "PUT", "/api/admin/modules/core.skill.maths/enabled", {"enabled": True}
    )
    assert status == 200
    assert maths["running"] is True
    assert maths["health"]["state"] == "ok"
    assert any(mid == "core.skill.maths" for mid, _ in core.modules.tools().values())
    assert (await core.settings.get(MODULES_SETTINGS, ModulesSettings)).disabled == ()


async def test_a_responder_switched_on_again_has_the_characters_packs(api: Api) -> None:
    character = api.core.endpoints[0].character
    denied = Outcome(key="core.ha.denied")
    text = json.dumps({denied.key: [{"say": "In my own words."}]})
    status, _ = await api.call(
        "PUT", f"/api/admin/characters/{character.id}/packs/en", {"text": text}
    )
    assert status == 200
    path = "/api/admin/modules/core.responder.templates/enabled"
    await api.call("PUT", path, {"enabled": False})
    assert api.core.conversation.line(character, denied) == plain_reply(denied)
    await api.call("PUT", path, {"enabled": True})
    assert api.core.conversation.line(character, denied) == "In my own words."


async def test_a_tts_module_switched_on_again_keeps_the_voices_ready(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    kept: list[list[str]] = []

    def keep_ready(_self: WyomingTts, voices: Sequence[ReadyVoice]) -> None:
        kept.append([v.text for v in voices])

    monkeypatch.setattr(WyomingTts, "keep_ready", keep_ready)
    path = "/api/admin/modules/core.tts.wyoming/enabled"
    await api.call("PUT", path, {"enabled": False})
    assert kept == []
    await api.call("PUT", path, {"enabled": True})
    assert kept == [[c.name for c in api.core.known.values()]]


async def test_requests_for_a_skill_switched_off_go_to_home_assistant(api: Api) -> None:
    context = RequestContext(
        character_id="isabeau", language="en", text="what is two plus two", timezone="UTC"
    )
    matches = api.core.conversation._matches  # pyright: ignore[reportPrivateUsage]
    assert matches(context)
    await api.call("PUT", "/api/admin/modules/core.skill.maths/enabled", {"enabled": False})
    assert not matches(context)


async def test_switching_needs_a_known_module_and_a_boolean(api: Api) -> None:
    status, _ = await api.call(
        "PUT", "/api/admin/modules/skill.nothing/enabled", {"enabled": False}
    )
    assert status == 404
    status, _ = await api.call("PUT", "/api/admin/modules/core.skill.maths/enabled", {"on": False})
    assert status == 422


async def test_an_imported_modules_section_is_put_to_use(api: Api) -> None:
    core = api.core
    section = core.settings_sections()[MODULES_SETTINGS]
    await section.use(ModulesSettings(disabled=("core.skill.maths", "skill.not_installed")))
    assert core.modules.instance("core.skill.maths") is None
    # With those off by default, which nobody has switched on.
    off = {
        "core.skill.maths",
        "skill.not_installed",
        "core.skill.mealie",
        "core.skill.music_assistant",
    }
    assert core.modules.disabled == off
    await section.use(ModulesSettings())
    assert core.modules.instance("core.skill.maths") is not None


@pytest.fixture
async def store(tmp_path: Path) -> SettingsStore:
    db = Database(tmp_path / "s.db", MIGRATIONS)
    await db.open()
    return SettingsStore(db)


async def test_a_module_switched_off_is_not_started(store: SettingsStore) -> None:
    await store.set(MODULES_SETTINGS, ModulesSettings(disabled=("skill.good",)), "test")
    host = ModuleHost(store, FakeHa())
    host.add(Good)
    await host.start_all()
    assert host.instance("skill.good") is None
    assert host.health() == {}
    await host.restart("skill.good")
    assert host.instance("skill.good") is None
    with pytest.raises(KeyError):
        await host.set_enabled("skill.nothing", True, "test")
    await host.set_enabled("skill.good", True, "test")
    assert host.instance("skill.good") is not None


async def test_switching_on_a_module_that_failed_tries_it_again(store: SettingsStore) -> None:
    host = ModuleHost(store, FakeHa())
    host.add(Crashes)
    restarted: list[str] = []
    host.restarted.append(restarted.append)
    await host.start_all()
    assert host.restartable("skill.crashes")
    await host.set_enabled("skill.crashes", False, "test")
    assert not host.restartable("skill.crashes")
    Crashes.crash = False
    try:
        await host.set_enabled("skill.crashes", True, "test")
    finally:
        Crashes.crash = True
    assert host.instance("skill.crashes") is not None
    assert restarted == ["skill.crashes", "skill.crashes"]
    await host.stop_all()


async def test_a_module_s_settings_are_read_and_stored_with_their_schema(api: Api) -> None:
    core = api.core
    status, out = await api.call("GET", "/api/admin/modules/core.stt.wyoming/settings")
    assert status == 200
    assert out["value"]["connect_timeout_ms"] == 1000
    assert "servers" in out["json_schema"]["properties"]
    assert out["module"]["id"] == "core.stt.wyoming"
    before = core.modules.instance("core.stt.wyoming")
    value = {**out["value"], "servers": ["tcp://stt.example:10300"], "language": "en"}
    status, out = await api.call(
        "PUT", "/api/admin/modules/core.stt.wyoming/settings", {"value": value}
    )
    assert status == 200, out
    assert out["value"]["servers"] == ["tcp://stt.example:10300"]
    assert core.modules.instance("core.stt.wyoming") is not before
    audit = [(r[2], r[3]) for r in await core.audit.recent()]
    assert ("settings.set", '{"key": "module.core.stt.wyoming"}') in audit

    # The same settings again do not restart the module.
    after = core.modules.instance("core.stt.wyoming")
    await api.call("PUT", "/api/admin/modules/core.stt.wyoming/settings", {"value": value})
    assert core.modules.instance("core.stt.wyoming") is after


async def test_settings_with_problems_change_nothing(api: Api) -> None:
    status, out = await api.call(
        "PUT",
        "/api/admin/modules/core.stt.wyoming/settings",
        {"value": {"connect_timeout_ms": 1, "volume": 3}},
    )
    assert status == 422
    assert out["error"]["code"] == "invalid_settings"
    paths = {p["path"] for p in out["error"]["problems"]}
    assert paths == {"connect_timeout_ms", "volume"}
    _, out = await api.call("GET", "/api/admin/modules/core.stt.wyoming/settings")
    assert out["value"]["connect_timeout_ms"] == 1000


async def test_a_server_address_that_cannot_work_is_refused(api: Api) -> None:
    for module_id in ("core.stt.wyoming", "core.tts.wyoming"):
        path = f"/api/admin/modules/{module_id}/settings"
        servers = ["tcp://speech.example:10300", "whisper"]
        status, out = await api.call("PUT", path, {"value": {"servers": servers}})
        assert status == 422
        assert out["error"]["problems"] == [
            {"path": "servers.1", "message": "not a tcp://host:port URI: whisper"}
        ]
        assert api.core.modules.instance(module_id) is not None


async def test_a_seeded_server_address_that_cannot_work_is_left_out(tmp_path: Path) -> None:
    ha = FakeHomeAssistant()
    await ha.start()
    core = Core(
        make_config(tmp_path, ha, stt_servers=("whisper",), tts_servers=("tcp://tts.example:1",))
    )
    await core.start()
    try:
        assert await core.settings.get("module.core.stt.wyoming", WyomingSttSettings) == (
            WyomingSttSettings()
        )
        tts = await core.settings.get("module.core.tts.wyoming", WyomingTtsSettings)
        assert tts.servers == ("tcp://tts.example:1",)
        notices = core.health().notices
        assert any(n.startswith("SENESCHAL_STT_SERVERS is not used") for n in notices)
    finally:
        await core.stop()
        await ha.close()


async def test_settings_of_a_module_off_are_kept_for_when_it_is_on(api: Api) -> None:
    await api.call("PUT", "/api/admin/modules/core.skill.maths/enabled", {"enabled": False})
    status, out = await api.call(
        "PUT", "/api/admin/modules/core.skill.maths/settings", {"value": {"system": "us"}}
    )
    assert status == 200, out
    assert out["module"]["running"] is False
    assert out["value"]["system"] == "us"


async def test_settings_need_a_loaded_module(api: Api) -> None:
    status, _ = await api.call("GET", "/api/admin/modules/skill.nothing/settings")
    assert status == 404
    api.core.modules.modules["core.skill.maths"].cls = None
    status, _ = await api.call("GET", "/api/admin/modules/core.skill.maths/settings")
    assert status == 409
