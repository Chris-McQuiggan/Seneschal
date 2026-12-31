from importlib.metadata import EntryPoint
from pathlib import Path

import pytest
from pydantic import BaseModel, ValidationError

from seneschal.api import (
    MODULE_API_VERSION,
    Health,
    Manifest,
    Module,
    NoSettings,
    Outcome,
    TextFact,
)
from seneschal.core.characters import Character, CharacterStore, default_character
from seneschal.core.config import ConfigError, CoreSettings, load_config
from seneschal.core.modules import ModuleHost
from seneschal.core.responder import plain_reply
from seneschal.core.schema import MIGRATIONS
from seneschal.core.settings import SettingsStore
from seneschal.core.storage import Database
from tests.fakes.host import FakeHa


def test_config_reads_startup_options_and_seed(tmp_path: Path) -> None:
    cfg = load_config({})
    assert cfg.data_dir == Path("/data")
    assert cfg.seed.variables() == []
    secret = tmp_path / "token"
    secret.write_text("abc\n")
    cfg = load_config(
        {
            "SENESCHAL_HA_URL": "http://ha.example:8123",
            "SENESCHAL_HA_TOKEN_FILE": str(secret),
            "SENESCHAL_ALLOWED_HOSTS": "192.0.2.1, 198.51.100.0/24",
            "SENESCHAL_STT_SERVERS": "tcp://stt.example:10300",
            "SENESCHAL_ANNOUNCE": "off",
            "SENESCHAL_DATA_DIR": str(tmp_path),
            "SENESCHAL_KEY_FILE": str(tmp_path / "k"),
            "SENESCHAL_LOG_LEVEL": "debug",
        }
    )
    assert cfg.seed.ha_token == "abc"
    assert cfg.seed.allowed_hosts == ("192.0.2.1", "198.51.100.0/24")
    assert cfg.seed.stt_servers == ("tcp://stt.example:10300",)
    assert cfg.seed.announce is False
    assert cfg.key_file == tmp_path / "k"
    assert cfg.log_level == "DEBUG"
    assert "abc" not in repr(cfg)
    assert "SENESCHAL_HA_TOKEN" in cfg.seed.variables()
    with pytest.raises(ConfigError, match="cannot read"):
        load_config({"SENESCHAL_HA_TOKEN_FILE": str(tmp_path / "none")})
    with pytest.raises(ConfigError, match="go together"):
        load_config({"SENESCHAL_TLS_CERT": "/c.pem"})
    with pytest.raises(ConfigError, match="number"):
        load_config({"SENESCHAL_HTTP_PORT": "eighty"})
    with pytest.raises(ConfigError, match="log level"):
        load_config({"SENESCHAL_LOG_LEVEL": "loud"})


def test_core_settings_check_the_address() -> None:
    assert CoreSettings(ha_url=" http://ha.example:8123/ ").ha_url == "http://ha.example:8123"
    assert CoreSettings().ha_url == ""
    with pytest.raises(ValidationError):
        CoreSettings(ha_url="ha.example")


def test_characters_default_invalid_and_port_clash(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "characters")
    assert store.load() == [default_character()]
    store.save(Character(id="bravo", name="Bravo", port=default_character().port))
    bad = tmp_path / "characters" / "broken"
    bad.mkdir()
    (bad / "character.json").write_text('{"id": "Broken!"}')
    again = CharacterStore(tmp_path / "characters")
    loaded = again.load()
    assert [c.id for c in loaded] == ["bravo"] or [c.id for c in loaded] == ["isabeau"]
    assert len(loaded) == 1
    assert any("invalid" in n for n in again.notices)
    assert any("ports" in n for n in again.notices)


def test_plain_reply() -> None:
    assert (
        plain_reply(Outcome(key="core.ha.done", facts={"ha_speech": TextFact(value="On.")}))
        == "On."
    )
    assert plain_reply(Outcome(key="core.ha.done")) == "Done."
    assert plain_reply(Outcome(key="core.ha.unavailable", severity="error")).startswith("Sorry")
    assert plain_reply(Outcome(key="core.ha.error.weird", severity="error")) == (
        "Sorry, something went wrong."
    )
    assert plain_reply(Outcome(key="other.thing")) == "Done."
    state = Outcome(
        key="core.ha.state",
        facts={"entity": TextFact(value="Hall"), "state": TextFact(value="on")},
    )
    assert plain_reply(state) == "Hall is on."
    assert plain_reply(Outcome(key="core.ha.state")) == "Done."


class Good(Module[NoSettings]):
    started = False

    @classmethod
    def manifest(cls) -> Manifest:
        return Manifest(id="skill.good", version="1", api=MODULE_API_VERSION, kinds=("skill",))

    async def start(self) -> None:
        Good.started = True

    def health(self) -> Health:
        return Health.ok()


class Future(Good):
    @classmethod
    def manifest(cls) -> Manifest:
        return Manifest(
            id="skill.future", version="1", api=MODULE_API_VERSION + 1, kinds=("skill",)
        )


class Companion(Good):
    @classmethod
    def manifest(cls) -> Manifest:
        return Manifest(
            id="speaker_id.x", version="1", api=0, kinds=("speaker_id",), isolation="companion"
        )


class BadManifest(Good):
    @classmethod
    def manifest(cls) -> Manifest:
        return Manifest(id="Not Valid", version="1", api=0, kinds=("skill",))


class Crashes(Good):
    crash = True

    @classmethod
    def manifest(cls) -> Manifest:
        return Manifest(id="skill.crashes", version="1", api=0, kinds=("skill",))

    async def start(self) -> None:
        if Crashes.crash:
            raise RuntimeError("boom")


class SickSettings(BaseModel):
    level: int = 1


class Sick(Module[SickSettings]):
    settings_model = SickSettings

    @classmethod
    def manifest(cls) -> Manifest:
        return Manifest(id="skill.sick", version="1", api=0, kinds=("skill",))

    def health(self) -> Health:
        raise ValueError("oops")

    async def stop(self) -> None:
        raise RuntimeError("stuck")


async def test_module_host_isolates_failures(tmp_path: Path) -> None:
    db = Database(tmp_path / "s.db", MIGRATIONS)
    await db.open()
    host = ModuleHost(SettingsStore(db), FakeHa())
    for cls in (Good, Future, Companion, BadManifest, Crashes, Sick, object):
        host.add(cls)
    host.discover([EntryPoint(name="skill.missing", value="no_such_module:X", group="g")])
    await host.start_all()
    health = host.health()
    assert health["skill.good"].state == "ok"
    assert Good.started
    assert "needs module API" in health["skill.future"].reason
    assert "companion" in health["speaker_id.x"].reason
    assert "failed to start" in health["skill.crashes"].reason
    assert "health check failed" in health["skill.sick"].reason
    assert "could not be loaded" in health["skill.missing"].reason
    assert any("invalid manifest" in h.reason for h in health.values())
    assert host.instance("skill.good") is not None
    assert host.instance("skill.nothing") is None
    host.modules["skill.good"].reported = Health.degraded("slow")
    assert host.health()["skill.good"].state == "degraded"
    await host.restart("skill.crashes")
    assert host.instance("skill.crashes") is None
    assert "failed to start" in host.health()["skill.crashes"].reason
    Crashes.crash = False
    try:
        await host.restart("skill.crashes")
    finally:
        Crashes.crash = True
    assert host.instance("skill.crashes") is not None
    assert host.health()["skill.crashes"].state == "ok"
    await host.restart("skill.future")
    assert host.instance("skill.future") is None
    assert "needs module API" in host.health()["skill.future"].reason
    await host.stop_all()
    await db.close()


async def test_builtin_entry_points_load(tmp_path: Path) -> None:
    db = Database(tmp_path / "s.db", MIGRATIONS)
    await db.open()
    host = ModuleHost(SettingsStore(db), FakeHa())
    host.discover()
    assert {"core.stt.wyoming", "core.tts.wyoming", "core.skill.homeassistant"} <= set(host.modules)
    assert all(m.manifest is not None for m in host.modules.values())
    await db.close()


async def test_a_module_keeps_one_note(tmp_path: Path) -> None:
    db = Database(tmp_path / "s.db", MIGRATIONS)
    await db.open()
    try:
        store = SettingsStore(db)
        assert await store.note("one") == ""
        await store.keep_note("one", "a")
        await store.keep_note("one", "b")
        await store.keep_note("two", "c")
        assert (await store.note("one"), await store.note("two")) == ("b", "c")
        # It is no setting.
        assert await store.keys() == []
    finally:
        await db.close()
