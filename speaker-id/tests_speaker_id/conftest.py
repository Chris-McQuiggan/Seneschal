"""Fixtures shared by the speaker ID service's tests."""

import logging
from collections.abc import Iterator

import pytest
import seneschal_telemetry as telemetry

SERVICE = "seneschal-speaker-id"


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
