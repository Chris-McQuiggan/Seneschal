"""Seneschal's structured logs (ADR-022 point 3).

One JSON object per line on standard output. Field names follow OpenTelemetry's log data model and
semantic conventions; Seneschal's own fields have a `seneschal.` prefix. `LogLine` is the schema,
with no other fields allowed, and `protocol/telemetry/log-line.schema.json` is generated from it.
The schema is 0.x, like the metric names: it may change between releases until 1.0 (ADR-019).

A log call adds Seneschal's fields as `extra`, by their full names:
`log.info("started", extra={"seneschal.module": "core.skill.clock"})`. A field not in the schema
fails the test suites, which validate every line they log; that is how the export rules of ADR-022
point 5 (no transcripts, names, scores, secrets) are kept: a field for any of them cannot be added
without changing this schema.
"""

from __future__ import annotations

import json
import logging
import sys
import traceback
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from whenever import Instant

SCHEMA_VERSION = "0.1"
#: OpenTelemetry's `service.namespace` for every Seneschal service: on log lines, and on the
#: resource of the spans and metrics the core sends.
SERVICE_NAMESPACE = "seneschal"

Severity = Literal["TRACE", "DEBUG", "INFO", "WARN", "ERROR", "FATAL"]

_SEVERITY: dict[int, Severity] = {
    logging.DEBUG: "DEBUG",
    logging.INFO: "INFO",
    logging.WARNING: "WARN",
    logging.ERROR: "ERROR",
    logging.CRITICAL: "FATAL",
}

LogFormat = Literal["json", "text"]


def log_format(value: str) -> LogFormat:
    """`SENESCHAL_LOG_FORMAT`, read: `json` (the default) or `text`."""
    value = value.strip().lower()
    if value == "json":
        return "json"
    if value == "text":
        return "text"
    raise ValueError("SENESCHAL_LOG_FORMAT must be json or text")


#: The trace and span of the current request, as lowercase hex, when there is one.
TraceContext = Callable[[], tuple[str, str] | None]


class LogLine(BaseModel):
    """One structured log line."""

    model_config = ConfigDict(frozen=True, extra="forbid", title="Seneschal log line")

    timestamp: str = Field(description="RFC 3339, UTC, with milliseconds.")
    severity_text: Severity
    body: str
    trace_id: str | None = Field(default=None, pattern="^[0-9a-f]{32}$")
    span_id: str | None = Field(default=None, pattern="^[0-9a-f]{16}$")
    service_namespace: Literal["seneschal"] = Field(alias="service.namespace")
    service_name: Literal["seneschal-core", "seneschal-speaker-id"] = Field(alias="service.name")
    service_version: str = Field(alias="service.version")
    exception_type: str | None = Field(default=None, alias="exception.type")
    exception_message: str | None = Field(default=None, alias="exception.message")
    exception_stacktrace: str | None = Field(default=None, alias="exception.stacktrace")
    #: The Python logger, such as `seneschal.core.app`.
    logger: str = Field(alias="seneschal.logger")
    #: The module a line is about, by its ID, such as `core.skill.clock`.
    module: str | None = Field(default=None, alias="seneschal.module")
    #: The character a line is about, by its ID.
    character: str | None = Field(default=None, alias="seneschal.character")
    #: An outcome key, such as `core.timer.started`.
    outcome: str | None = Field(default=None, alias="seneschal.outcome")
    health: Literal["ok", "degraded", "down"] | None = Field(default=None, alias="seneschal.health")


class JsonFormatter(logging.Formatter):
    """Formats a record as one `LogLine`, as JSON. Attributes a call adds with a `seneschal.`
    prefix become fields; one the schema does not know is written too, so that validation
    catches it."""

    def __init__(self, service: str, version: str, trace: TraceContext | None = None) -> None:
        super().__init__()
        self._service = service
        self._version = version
        self._trace = trace

    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, object] = {
            "timestamp": Instant.from_timestamp(record.created).format_iso(unit="millisecond"),
            "severity_text": _SEVERITY.get(record.levelno, "INFO"),
            "body": record.getMessage(),
            "service.namespace": SERVICE_NAMESPACE,
            "service.name": self._service,
            "service.version": self._version,
            "seneschal.logger": record.name,
        }
        context = self._trace() if self._trace is not None else None
        if context is not None:
            line["trace_id"], line["span_id"] = context
        if record.exc_info and record.exc_info[1] is not None:
            err = record.exc_info[1]
            line["exception.type"] = type(err).__qualname__
            line["exception.message"] = str(err)
            line["exception.stacktrace"] = "".join(traceback.format_exception(err)).rstrip()
        for key, value in record.__dict__.items():
            if key.startswith("seneschal."):
                line[key] = value
        return json.dumps(line, ensure_ascii=False, default=str)


def configure(
    level: str,
    service: str,
    version: str,
    *,
    json_lines: bool = True,
    trace: TraceContext | None = None,
) -> None:
    """Send the root logger's lines to standard output: JSON lines, or text for a developer."""
    handler = logging.StreamHandler(sys.stdout)
    if json_lines:
        handler.setFormatter(JsonFormatter(service, version, trace))
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)


class Recorder(logging.Handler):
    """Formats every record it receives and keeps the lines that do not follow the schema: for
    test suites, which must log only lines that do (ADR-022 point 3)."""

    def __init__(self, service: str) -> None:
        super().__init__(logging.DEBUG)
        self._formatter = JsonFormatter(service, "0.0.0")
        self.count = 0
        self.problems: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.count += 1
        line = self._formatter.format(record)
        try:
            validate(line)
        except ValidationError as err:
            self.problems.append(f"{line}\n  {err}")


def validate(text: str) -> LogLine:
    """Check one line against the schema; raises pydantic's ValidationError."""
    return LogLine.model_validate_json(text)


__all__ = [
    "SCHEMA_VERSION",
    "SERVICE_NAMESPACE",
    "JsonFormatter",
    "LogFormat",
    "LogLine",
    "Recorder",
    "TraceContext",
    "configure",
    "log_format",
    "validate",
]
