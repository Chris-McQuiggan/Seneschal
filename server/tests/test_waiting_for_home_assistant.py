"""What the skills that look at Home Assistant from time to time do while it is away: nothing in
the log, which would fill it before Home Assistant is set up."""

import logging

import pytest

from seneschal.api import HomeAssistantError
from seneschal.modules.skill_calendar import CalendarSettings, CalendarSkill
from seneschal.modules.skill_lists import ListsSettings, ListsSkill
from seneschal.modules.skill_weather import WeatherSettings, WeatherSkill
from tests.fakes.host import FakeHost


@pytest.mark.parametrize("connected", [False, True])
async def test_a_look_that_fails_is_logged_only_when_connected(
    connected: bool, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)

    host = FakeHost()
    host.ha.error = HomeAssistantError("unknown_error", "no")
    host.ha.connected = connected
    skills = (
        WeatherSkill(host, WeatherSettings()),
        ListsSkill(host, ListsSettings()),
        CalendarSkill(host, CalendarSettings.model_validate({"calendars": {"calendar.home": {}}})),
    )
    waits = [await skill._check() for skill in skills]  # pyright: ignore[reportPrivateUsage]
    said = [r for r in caplog.records if "cannot be read" in r.getMessage()]
    assert len(said) == (3 if connected else 0)
    assert waits == ([60.0] * 3 if connected else [10.0] * 3)
