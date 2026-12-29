from __future__ import annotations

import importlib.util
import io
import json
import logging
import sys
from pathlib import Path

import pytest
import seneschal_telemetry as telemetry
from pydantic import ValidationError

TRACE = ("0af7651916cd43dd8448eb211c80319c", "b7ad6b7169203331")


def record(
    message: str, level: int = logging.INFO, extra: dict[str, object] | None = None
) -> logging.LogRecord:
    rec = logging.LogRecord("seneschal.core.app", level, __file__, 1, message, (), None)
    rec.__dict__.update(extra or {})
    return rec


def test_a_line_has_the_otel_fields_and_seneschals() -> None:
    formatter = telemetry.JsonFormatter("seneschal-core", "1.2.3", lambda: TRACE)
    line = json.loads(
        formatter.format(
            record("module started", logging.WARNING, {"seneschal.module": "core.skill.clock"})
        )
    )
    assert line["severity_text"] == "WARN"
    assert line["body"] == "module started"
    assert line["service.namespace"] == "seneschal"
    assert line["service.name"] == "seneschal-core"
    assert line["service.version"] == "1.2.3"
    assert line["seneschal.logger"] == "seneschal.core.app"
    assert line["seneschal.module"] == "core.skill.clock"
    assert (line["trace_id"], line["span_id"]) == TRACE
    assert line["timestamp"].endswith("Z")
    telemetry.validate(json.dumps(line))


def test_an_exception_is_recorded() -> None:
    formatter = telemetry.JsonFormatter("seneschal-speaker-id", "0.0.0")
    try:
        raise RuntimeError("the model is missing")
    except RuntimeError:
        rec = logging.LogRecord("x", logging.ERROR, __file__, 1, "failed", (), sys.exc_info())
    line = telemetry.validate(formatter.format(rec))
    assert line.exception_type == "RuntimeError"
    assert line.exception_message == "the model is missing"
    assert "Traceback" in (line.exception_stacktrace or "")


def test_a_field_outside_the_schema_fails() -> None:
    formatter = telemetry.JsonFormatter("seneschal-core", "0.0.0")
    with pytest.raises(ValidationError):
        telemetry.validate(formatter.format(record("hi", extra={"seneschal.person": "Ada"})))
    with pytest.raises(ValidationError):
        telemetry.validate(formatter.format(record("hi", extra={"seneschal.health": "fine"})))


def test_the_recorder_keeps_lines_outside_the_schema() -> None:
    recorder = telemetry.Recorder("seneschal-core")
    recorder.handle(record("fine"))
    recorder.handle(record("not fine", extra={"seneschal.transcript": "set a timer"}))
    assert recorder.count == 2
    assert len(recorder.problems) == 1
    assert "seneschal.transcript" in recorder.problems[0]


def test_configure_writes_json_or_text(monkeypatch: pytest.MonkeyPatch) -> None:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    try:
        for json_lines in (True, False):
            out = io.StringIO()
            monkeypatch.setattr("sys.stdout", out)
            telemetry.configure("INFO", "seneschal-core", "0.0.0", json_lines=json_lines)
            logging.getLogger("seneschal.test").info("hello")
            text = out.getvalue().strip()
            if json_lines:
                assert telemetry.validate(text).body == "hello"
            else:
                assert text.endswith("INFO seneschal.test: hello")
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)


def test_committed_schema_is_current() -> None:
    script = Path(__file__).resolve().parents[2] / "scripts" / "telemetry_schema.py"
    spec = importlib.util.spec_from_file_location("telemetry_schema", script)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.TARGET.read_text(encoding="utf-8") == module.render(), (
        "protocol/telemetry/log-line.schema.json is out of date: "
        "run `uv run python scripts/telemetry_schema.py`"
    )
    schema = json.loads(module.render())
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"].endswith("/protocol/telemetry/log-line.schema.json")
    assert schema["title"] == f"Seneschal log line {telemetry.SCHEMA_VERSION}"


def test_the_log_format_is_json_or_text() -> None:
    assert telemetry.log_format(" JSON ") == "json"
    assert telemetry.log_format("text") == "text"
    with pytest.raises(ValueError, match="json or text"):
        telemetry.log_format("yaml")
