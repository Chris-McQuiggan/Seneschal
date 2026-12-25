"""The Modules page's API: installed modules, and switching them on and off (ADR-014,
acceptance criterion 9)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from seneschal.api import Outcome, ReadyVoice, RequestContext
from seneschal.core.modules import MODULES_SETTINGS, ModuleHost, ModulesSettings
from seneschal.core.responder import plain_reply
from seneschal.core.schema import MIGRATIONS
from seneschal.core.settings import SettingsStore
from seneschal.core.storage import Database
from seneschal.modules.tts_wyoming import WyomingTts
from tests.fakes.host import FakeHa
from tests.test_admin_api import Api
from tests.test_core_parts import Crashes, Good


async def test_modules_are_listed_from_their_manifests(api: Api) -> None:
    status, modules = await api.call("GET", "/api/admin/modules")
    assert status == 200
    by_id = {m["id"]: m for m in modules}
    assert list(by_id) == sorted(by_id)
    maths = by_id["skill.maths"]
    assert maths["enabled"] is True
    assert maths["running"] is True
    assert maths["health"]["state"] == "ok"
    assert maths["kinds"] == ["skill"]
    assert maths["tools"]
    assert by_id["skill.timers"]["ha_actions"] == ["timer_list.create_timer"]
    assert by_id["stt.wyoming"]["network"] == ["{setting: servers}"]
    assert by_id["skill.display"]["runtime_tools"] is True


async def test_a_module_switched_off_stops_and_has_no_health(api: Api) -> None:
    core = api.core
    assert any(mid == "skill.maths" for mid, _ in core.modules.tools().values())
    status, maths = await api.call(
        "PUT", "/api/admin/modules/skill.maths/enabled", {"enabled": False}
    )
    assert status == 200, maths
    assert maths["enabled"] is False
    assert maths["running"] is False
    assert maths["health"] is None
    assert not any(mid == "skill.maths" for mid, _ in core.modules.tools().values())
    _, health = await api.call("GET", "/api/admin/health")
    assert "skill.maths" not in health["components"]
    stored = await core.settings.get(MODULES_SETTINGS, ModulesSettings)
    assert stored.disabled == ("skill.maths",)
    actions = [r[2] for r in await core.audit.recent()]
    assert "module.disable" in actions

    # Saying it again changes nothing and records nothing more.
    await api.call("PUT", "/api/admin/modules/skill.maths/enabled", {"enabled": False})
    actions = [r[2] for r in await core.audit.recent()]
    assert actions.count("module.disable") == 1

    status, maths = await api.call(
        "PUT", "/api/admin/modules/skill.maths/enabled", {"enabled": True}
    )
    assert status == 200
    assert maths["running"] is True
    assert maths["health"]["state"] == "ok"
    assert any(mid == "skill.maths" for mid, _ in core.modules.tools().values())
    assert (await core.settings.get(MODULES_SETTINGS, ModulesSettings)).disabled == ()


async def test_a_responder_switched_on_again_has_the_characters_packs(api: Api) -> None:
    character = api.core.endpoints[0].character
    denied = Outcome(key="ha.denied")
    text = json.dumps({"_default": [{"say": "In my own words."}]})
    status, _ = await api.call(
        "PUT", f"/api/admin/characters/{character.id}/packs/en", {"text": text}
    )
    assert status == 200
    path = "/api/admin/modules/responder.templates/enabled"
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
    path = "/api/admin/modules/tts.wyoming/enabled"
    await api.call("PUT", path, {"enabled": False})
    assert kept == []
    await api.call("PUT", path, {"enabled": True})
    assert kept == [[c.name for c in api.core.known.values()]]


async def test_requests_for_a_skill_switched_off_go_to_home_assistant(api: Api) -> None:
    context = RequestContext(
        character_id="isabeau", language="en", text="what is two plus two", timezone="UTC"
    )
    match = api.core.conversation._match  # pyright: ignore[reportPrivateUsage]
    assert match(context) is not None
    await api.call("PUT", "/api/admin/modules/skill.maths/enabled", {"enabled": False})
    assert match(context) is None


async def test_switching_needs_a_known_module_and_a_boolean(api: Api) -> None:
    status, _ = await api.call(
        "PUT", "/api/admin/modules/skill.nothing/enabled", {"enabled": False}
    )
    assert status == 404
    status, _ = await api.call("PUT", "/api/admin/modules/skill.maths/enabled", {"on": False})
    assert status == 422


async def test_an_imported_modules_section_is_put_to_use(api: Api) -> None:
    core = api.core
    section = core.settings_sections()[MODULES_SETTINGS]
    await section.use(ModulesSettings(disabled=("skill.maths", "skill.not_installed")))
    assert core.modules.instance("skill.maths") is None
    assert core.modules.disabled == {"skill.maths", "skill.not_installed"}
    await section.use(ModulesSettings())
    assert core.modules.instance("skill.maths") is not None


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
