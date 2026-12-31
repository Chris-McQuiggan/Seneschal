"""What an administrator can choose about the calendars."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from seneschal.modules.skill_calendar.settings import CalendarSettings, Use


def test_no_calendar_is_used_until_it_is_chosen() -> None:
    assert CalendarSettings().calendars == {}


def test_only_a_persons_calendar_is_private() -> None:
    assert Use(person="p1", private=True).private
    with pytest.raises(ValidationError, match="only a calendar that is one person's"):
        Use(private=True)


def test_new_things_go_on_a_calendar_that_is_used() -> None:
    used = {"calendar.family": Use()}
    assert CalendarSettings(calendars=used, add_to="calendar.family").add_to == "calendar.family"
    with pytest.raises(ValidationError, match="one of those that are used"):
        CalendarSettings(calendars=used, add_to="calendar.other")
    with pytest.raises(ValidationError):
        CalendarSettings(calendars={"light.hall": Use()})
