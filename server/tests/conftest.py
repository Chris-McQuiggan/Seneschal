"""Fixtures shared by several test modules."""

import logging
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import aiohttp
import pytest
import seneschal_telemetry as telemetry

from seneschal.core import app as core_app
from seneschal.core.app import Core
from tests.fakes.home_assistant import FakeHomeAssistant
from tests.fakes.wyoming_servers import FakeTts
from tests.test_admin_api import Api, make_config

VOICE = "en_GB-test-medium"
SERVICE = "seneschal-core"


@pytest.fixture(autouse=True)
def log_lines_follow_the_schema() -> Iterator[None]:
    """Every line a test logs must follow the log schema (ADR-022 point 3)."""
    recorder = telemetry.Recorder(SERVICE)
    root = logging.getLogger()
    level = root.level
    root.addHandler(recorder)
    root.setLevel(logging.DEBUG)
    yield
    root.removeHandler(recorder)
    root.setLevel(level)
    assert not recorder.problems, "log lines outside the schema:\n" + "\n".join(recorder.problems)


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
