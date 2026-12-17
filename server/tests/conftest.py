"""Fixtures shared by several test modules."""

from collections.abc import AsyncIterator
from pathlib import Path

import aiohttp
import pytest

from seneschal.core import app as core_app
from seneschal.core.app import Core
from tests.fakes.home_assistant import FakeHomeAssistant
from tests.fakes.wyoming_servers import FakeTts
from tests.test_admin_api import Api, make_config

VOICE = "en_GB-test-medium"


@pytest.fixture
async def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Api]:
    """A running core with a fake Home Assistant and a fake TTS server, signed in to the Admin
    API. A test module that defines its own `api` fixture uses that one instead."""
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
