"""When rooms are not spoken in unasked (design 8)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from whenever import Instant, ZonedDateTime

from seneschal.core.quiet import QuietTime, QuietTimes
from seneschal.modules.skill_timers import TimersSkill
from tests.test_admin_api import Api


def on(hour: int, day: int = 10) -> ZonedDateTime:
    return ZonedDateTime(2026, 7, day, hour, tz="Europe/London")


def test_when_a_quiet_time_ends() -> None:
    night = QuietTime(start="22:00", end="07:00")
    assert night.until(on(23)) == on(7, 11).to_instant()
    assert night.until(on(3)) == on(7).to_instant()
    assert night.until(on(12)) is None
    nap = QuietTime(start="13:00", end="15:00")
    assert nap.until(on(14)) == on(15).to_instant()
    assert nap.until(on(15)) is None


def test_each_room_has_its_own_in_the_households_time_zone() -> None:
    times = QuietTimes(rooms={"nursery": QuietTime(start="22:00", end="07:00")})
    late = on(22).to_instant()  # 21:00 in UTC
    assert times.until("nursery", late, "Europe/London") == on(7, 11).to_instant()
    assert times.until("nursery", late, "Nowhere/None") is None
    assert times.until("study", late, "Europe/London") is None
    assert times.until(None, late, "Europe/London") is None


def test_a_time_that_is_none_is_refused() -> None:
    with pytest.raises(ValidationError):
        QuietTime(start="25:00", end="07:00")


async def test_the_panel_sets_them_and_modules_ask_for_them(api: Api) -> None:
    path = "/api/admin/settings/quiet-times"
    assert await api.call("GET", path) == (200, {"rooms": {}})
    always = {"start": "00:00", "end": "23:59"}
    status, _ = await api.call("PUT", path, {"rooms": {"nursery": always}})
    assert status == 200
    module = api.core.modules.instance("core.skill.timers")
    assert isinstance(module, TimersSkill)
    places = module.host.places
    noon = Instant.from_utc(2026, 7, 10, 12)
    assert places.quiet_until("nursery", noon) == Instant.from_utc(2026, 7, 10, 23, 59)
    assert places.quiet_until("study") is None
    status, _ = await api.call("PUT", path, {"rooms": {"nursery": {"start": "9", "end": "10"}}})
    assert status == 422
    doc = await api.http.get(f"{api.base}/api/admin/settings/export", ssl=False)
    assert (await doc.json())["settings"]["quiet_times"] == {"rooms": {"nursery": always}}
