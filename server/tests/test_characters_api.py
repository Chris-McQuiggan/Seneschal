"""Characters changed from the panel while the core runs (design 5, ADR-014)."""

import asyncio
from collections.abc import AsyncIterator, Sequence
from pathlib import Path

import aiohttp
import pytest

from seneschal.api import ReadyVoice, SpeechUnavailable, Voice
from seneschal.core import app as core_app
from seneschal.core.app import Core
from seneschal.core.characters import DEFAULT_VOICE
from seneschal.modules.tts_wyoming import WyomingTts
from tests.fakes.home_assistant import FakeHomeAssistant
from tests.fakes.wyoming_servers import FakeTts
from tests.test_admin_api import Api, make_config

VOICE = "en_GB-test-medium"


@pytest.fixture
async def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Api]:
    monkeypatch.setattr(core_app, "PANEL_DIR", None)
    tts = await FakeTts(voices=(VOICE, "de_DE-other-low")).start()
    ha = FakeHomeAssistant()
    await ha.start()
    ha.handlers["subscribe_events"] = lambda _msg: None
    ha.handlers["call_service"] = lambda _msg: None
    core = Core(make_config(tmp_path, ha, tts_servers=(tts.uri,)))
    await core.start()
    jar = aiohttp.CookieJar(unsafe=True)
    async with aiohttp.ClientSession(cookie_jar=jar) as http:
        a = Api(core, ha, http)
        await a.set_up()
        yield a
    await core.stop()
    await ha.close()
    await tts.close()


async def reachable(port: int) -> bool:
    try:
        _, writer = await asyncio.open_connection("127.0.0.1", port)
    except OSError:
        return False
    writer.close()
    return True


async def test_create(api: Api) -> None:
    status, listed = await api.call("GET", "/api/admin/characters")
    assert status == 200
    assert [c["character"]["id"] for c in listed] == ["seneschal"]
    assert listed[0]["running"]

    draft = {
        "name": "Alpha",
        "pronouns": "she/her",
        "description": "A helpful test character.",
        "accent": "#aa3355",
        "voice": {"name": VOICE},
        "lore": "Likes *tea*.",
    }
    status, made = await api.call("POST", "/api/admin/characters", draft)
    assert status == 201, made
    alpha = made["character"]
    assert (alpha["id"], alpha["port"], made["running"]) == ("alpha", 10701, True)
    assert await reachable(10701)
    saved = api.core.config.data_dir / "characters" / "alpha" / "character.json"
    assert '"pronouns": "she/her"' in saved.read_text()

    status, made = await api.call("POST", "/api/admin/characters", {"name": "Alpha"})
    assert made["character"]["id"] == "alpha-2"
    status, _ = await api.call("DELETE", "/api/admin/characters/alpha-2")
    assert status == 204

    status, _ = await api.call("POST", "/api/admin/characters", {"name": "x", "accent": "red"})
    assert status == 422


async def test_rename_and_revoice(api: Api) -> None:
    draft = {"name": "Alpha", "voice": {"name": VOICE}}
    await api.call("POST", "/api/admin/characters", draft)
    saved = api.core.config.data_dir / "characters" / "alpha" / "character.json"
    renamed = {**draft, "name": "Alpha Prime"}
    status, out = await api.call("PUT", "/api/admin/characters/alpha", renamed)
    assert status == 200, out
    assert out["renamed"]
    assert out["character"]["port"] == 10701
    assert api.core.ha_setup.former("alpha") == ["Alpha"]
    assert api.core.endpoint("alpha").character.name == "Alpha Prime"  # type: ignore[union-attr]
    assert not [m for m in api.ha.received if m.get("service") == "clear_cache"]

    before = len(api.ha.received)
    revoiced = {**renamed, "voice": {"name": "de_DE-other-low", "volume": 0.5}}
    status, out = await api.call("PUT", "/api/admin/characters/alpha", revoiced)
    assert status == 200
    await asyncio.sleep(0.05)
    assert [m["service"] for m in api.ha.received[before:] if m["type"] == "call_service"] == [
        "clear_cache"
    ]

    status, audit = await api.call("GET", "/api/admin/audit")
    actions = [e["action"] for e in audit]
    assert actions.count("character.update") == 2
    status, out = await api.call("PUT", "/api/admin/characters/alpha", revoiced)
    status, audit = await api.call("GET", "/api/admin/audit")
    assert [e["action"] for e in audit].count("character.update") == 2  # nothing changed

    status, _ = await api.call("DELETE", "/api/admin/characters/alpha")
    assert status == 204
    assert not await reachable(10701)
    assert not saved.parent.exists()
    assert "alpha" in api.core.ha_setup.state.deleted
    assert api.core.ha_setup.state.deleted["alpha"].names == ["Alpha Prime", "Alpha"]
    status, info = await api.call("GET", "/api/admin/ha-setup")
    assert [d["id"] for d in info["deleted"]] == ["alpha"]

    # A new character takes neither a deleted one's ID nor its port while HA may know them.
    status, made = await api.call("POST", "/api/admin/characters", {"name": "Alpha"})
    assert (made["character"]["id"], made["character"]["port"]) == ("alpha-2", 10702)

    status, data = await api.call("DELETE", "/api/admin/characters/nobody")
    assert (status, data["error"]["code"]) == (404, "not_found")
    status, data = await api.call("PUT", "/api/admin/characters/nobody", {"name": "N"})
    assert (status, data["error"]["code"]) == (404, "not_found")
    await api.call("DELETE", "/api/admin/characters/alpha-2")
    status, data = await api.call("DELETE", "/api/admin/characters/seneschal")
    assert (status, data["error"]["code"]) == (409, "last_character")


async def test_voices_and_preview(api: Api) -> None:
    status, voices = await api.call("GET", "/api/admin/voices")
    assert status == 200
    assert voices["listed"]
    assert [v["name"] for v in voices["voices"]] == ["de_DE-other-low", VOICE]

    async with api.http.post(
        api.base + "/api/admin/voices/preview",
        json={"text": "Hello.", "voice": {"name": VOICE}},
        headers={"X-CSRF-Token": api.csrf},
        ssl=False,
    ) as r:
        assert r.status == 200
        assert r.content_type == "audio/wav"
        audio = await r.read()
    assert audio[:4] == b"RIFF"
    assert len(audio) > 44

    status, data = await api.call(
        "POST", "/api/admin/voices/preview", {"text": "Hello.", "voice": {"name": "nobody"}}
    )
    assert (status, data["error"]["code"]) == (503, "speech_unavailable")


async def test_no_speech_module(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    def nothing(_kind: str) -> None:
        return None

    monkeypatch.setattr(api.core.modules, "instance", nothing)
    status, voices = await api.call("GET", "/api/admin/voices")
    assert (status, voices["listed"]) == (200, False)
    status, data = await api.call(
        "POST", "/api/admin/voices/preview", {"text": "Hello.", "voice": {"name": VOICE}}
    )
    assert (status, data["error"]["code"]) == (503, "speech_unavailable")
    status, data = await api.call("POST", "/api/admin/characters/seneschal/voice-check")
    assert (status, data["error"]["code"]) == (503, "speech_unavailable")


async def test_preview_waits_longer_than_a_reply(api: Api) -> None:
    """A preview may be a voice's first use, which a server downloads or loads first."""
    slow = await FakeTts(voices=(VOICE,), speak_delay_s=0.3).start()
    module = api.core.modules.instance("tts.wyoming")
    assert isinstance(module, WyomingTts)
    module.settings = module.settings.model_copy(
        update={"servers": (slow.uri,), "first_audio_timeout_ms": 100}
    )
    with pytest.raises(SpeechUnavailable):
        async for _ in module.synthesize("Hi.", Voice(name=VOICE), "en"):
            pass
    async with api.http.post(
        api.base + "/api/admin/voices/preview",
        json={"text": "Hello.", "voice": {"name": VOICE}},
        headers={"X-CSRF-Token": api.csrf},
        ssl=False,
    ) as r:
        assert r.status == 200
        assert (await r.read())[:4] == b"RIFF"
    await slow.close()


async def test_voice_check(api: Api) -> None:
    status, data = await api.call("POST", "/api/admin/characters/seneschal/voice-check")
    assert status == 200
    [check] = data["checks"]
    assert (check["listed"], check["ready"]) == (False, False)

    status, _ = await api.call(
        "PUT",
        "/api/admin/characters/seneschal",
        {"name": "Seneschal", "voice": {"name": VOICE}},
    )
    assert status == 200
    status, data = await api.call("POST", "/api/admin/characters/seneschal/voice-check")
    [check] = data["checks"]
    assert check["ready"]
    assert check["first_audio_ms"] >= 0

    status, data = await api.call("POST", "/api/admin/characters/nobody/voice-check")
    assert (status, data["error"]["code"]) == (404, "not_found")


async def test_characters_voices_are_kept_ready(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    module = api.core.modules.instance("tts.wyoming")
    assert isinstance(module, WyomingTts)
    kept: list[list[tuple[str, str]]] = []

    def keep_ready(voices: Sequence[ReadyVoice]) -> None:
        kept.append([(v.voice.name, v.text) for v in voices])

    monkeypatch.setattr(module, "keep_ready", keep_ready)
    status, out = await api.call(
        "POST", "/api/admin/characters", {"name": "Alpha", "voice": {"name": VOICE}}
    )
    assert status == 201
    draft = {k: v for k, v in out["character"].items() if k not in {"id", "port"}}
    status, _ = await api.call("PUT", "/api/admin/characters/alpha", {**draft, "name": "Alpha Two"})
    assert status == 200
    status, _ = await api.call("DELETE", "/api/admin/characters/alpha")
    assert status == 204
    default = (DEFAULT_VOICE, "Seneschal")
    assert kept == [[default, (VOICE, "Alpha")], [default, (VOICE, "Alpha Two")], [default]]
