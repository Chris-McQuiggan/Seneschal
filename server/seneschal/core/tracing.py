"""Request traces (ADR-022 point 1, design 3.3 and 13).

Each request is an OpenTelemetry trace with a span for each step. A span processor of the core's
own keeps finished spans in the database, which the panel's **Traces** page reads, with the
retention of design 13: by default 7 days, and at most 1,000 requests, both set in the
`retention` settings. Only the attributes in `ATTRIBUTES`
are kept: never a transcript, a person's name or ID, a match score, a secret or a token.

The tracer provider belongs to the core, not to OpenTelemetry's global state, so that more than one
core can run in a process (as the tests do). The current span still travels in OpenTelemetry's
context, which is how a log line learns its trace (`log_context`).

A companion service's spans arrive over its connection (`ingest`) and reach the same processors
as the core's own, under the companion service's name. Only the span names it is known to send
are taken, so that it cannot widen what is kept or measured.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from collections.abc import Sequence
from typing import Literal

import seneschal_telemetry as telemetry
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor, TracerProvider
from opentelemetry.trace import SpanContext, StatusCode, TraceFlags, Tracer
from opentelemetry.trace.status import Status
from pydantic import BaseModel, ConfigDict
from whenever import Instant

import seneschal_wire as wire
from seneschal import __version__
from seneschal.core.settings import DAY_MS
from seneschal.core.storage import Database

log = logging.getLogger(__name__)

#: The span attributes kept, and exported once export exists (ADR-022 point 5).
ATTRIBUTES = frozenset(
    {
        "seneschal.character",
        "seneschal.module",
        "seneschal.tool",
        "seneschal.outcome",
        "seneschal.route",
        "seneschal.fallback",
        "error.type",
    }
)
#: The spans each kind of companion service may send.
COMPANION_SPANS: dict[wire.Kind, frozenset[str]] = {
    wire.SPEAKER_ID: frozenset({"speaker_id.embed", "speaker_id.model"})
}
#: The default retention: days, and the newest requests kept.
TRACES_DAYS = 7
TRACES_KEPT = 1000
#: How long steps are kept whose request never ended, as when the core stopped during it.
UNFINISHED_MS = DAY_MS
#: Spans waiting to be written; past this, the oldest are dropped.
BUFFER_MAX = 5000


class SpanOut(BaseModel):
    """A span as the panel sees it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    span_id: str
    parent_id: str | None
    name: str
    start_ms: int
    duration_us: int
    status: Literal["ok", "error", "unset"]
    attributes: dict[str, str | int | float | bool]


class TraceSummary(BaseModel):
    """A request's trace, by its root span."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    trace_id: str
    name: str
    start_ms: int
    duration_us: int
    status: Literal["ok", "error", "unset"]
    spans: int
    character: str | None
    outcome: str | None
    #: Whether debug capture kept this request's transcript or audio (design 13).
    captured: bool = False


_Row = tuple[str, str, str | None, str, int, int, str, str]


def _status(code: StatusCode) -> Literal["ok", "error", "unset"]:
    if code is StatusCode.ERROR:
        return "error"
    return "ok" if code is StatusCode.OK else "unset"


def _readable(span: wire.WireSpan, resource: Resource) -> ReadableSpan:
    flags = TraceFlags(TraceFlags.SAMPLED)
    trace_id = int(span.trace_id, 16)
    return ReadableSpan(
        name=span.name,
        context=SpanContext(trace_id, int(span.span_id, 16), is_remote=True, trace_flags=flags),
        parent=(
            None
            if span.parent_id is None
            else SpanContext(trace_id, int(span.parent_id, 16), is_remote=True, trace_flags=flags)
        ),
        resource=resource,
        attributes={k: v for k, v in span.attributes.items() if k in ATTRIBUTES},
        status=Status(StatusCode.ERROR if span.error else StatusCode.UNSET),
        start_time=span.start_ns,
        end_time=span.end_ns,
    )


class StoreProcessor(SpanProcessor):
    """Keeps finished spans until `Tracing.flush` writes them."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rows: list[_Row] = []
        self.dropped = 0

    def on_end(self, span: ReadableSpan) -> None:
        context = span.context
        if context is None or span.start_time is None or span.end_time is None:
            return
        attributes = {
            k: v
            for k, v in (span.attributes or {}).items()
            if k in ATTRIBUTES and isinstance(v, str | int | float | bool)
        }
        row: _Row = (
            f"{context.trace_id:032x}",
            f"{context.span_id:016x}",
            f"{span.parent.span_id:016x}" if span.parent is not None else None,
            span.name,
            span.start_time // 1_000_000,
            (span.end_time - span.start_time) // 1000,
            _status(span.status.status_code),
            json.dumps(attributes, sort_keys=True),
        )
        with self._lock:
            self._rows.append(row)
            if len(self._rows) > BUFFER_MAX:
                del self._rows[0]
                self.dropped += 1

    def take(self) -> list[_Row]:
        with self._lock:
            rows, self._rows = self._rows, []
        return rows


class Tracing:
    def __init__(self, db: Database) -> None:
        self._db = db
        self.processor = StoreProcessor()
        self.provider = TracerProvider(
            resource=Resource.create(
                {
                    "service.namespace": telemetry.SERVICE_NAMESPACE,
                    "service.name": "seneschal-core",
                    "service.version": __version__,
                }
            )
        )
        self._processors: list[SpanProcessor] = []
        self.add_processor(self.processor)
        self.tracer: Tracer = self.provider.get_tracer("seneschal", __version__)
        self._resources: dict[wire.Kind, Resource] = {}

    def add_processor(self, processor: SpanProcessor) -> None:
        """A processor for the core's spans and the companion services' alike."""
        self.provider.add_span_processor(processor)
        self._processors.append(processor)

    def ingest(self, kind: wire.Kind, spans: Sequence[wire.WireSpan]) -> int:
        """Hand a companion service's finished spans to the processors; returns how many."""
        names = COMPANION_SPANS.get(kind, frozenset[str]())
        resource = self._resources.get(kind)
        if resource is None:
            resource = Resource.create(
                {
                    "service.namespace": telemetry.SERVICE_NAMESPACE,
                    "service.name": f"seneschal-{kind.replace('_', '-')}",
                    "service.version": __version__,
                }
            )
            self._resources[kind] = resource
        taken = 0
        for span in spans:
            if span.name not in names:
                continue
            readable = _readable(span, resource)
            for processor in self._processors:
                try:
                    processor.on_end(readable)
                except Exception:
                    log.exception("a span processor failed")
            taken += 1
        return taken

    async def flush(self) -> int:
        """Write the finished spans; returns how many."""
        rows = self.processor.take()
        if not rows or self._db.read_only:
            return 0

        def work(conn: sqlite3.Connection) -> None:
            conn.executemany(
                "INSERT OR IGNORE INTO trace_spans (trace_id, span_id, parent_id, name, "
                "start_ms, duration_us, status, attributes) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )

        await self._db.transaction(work)
        return len(rows)

    async def prune(self, days: int | None = TRACES_DAYS, kept: int | None = TRACES_KEPT) -> None:
        """Delete traces older than `days`, and all but the newest `kept`; None for either
        never deletes for that reason."""
        now = Instant.now().timestamp(unit="millisecond")

        def work(conn: sqlite3.Connection) -> None:
            if days is not None:
                conn.execute(
                    "DELETE FROM trace_spans WHERE trace_id IN (SELECT trace_id FROM "
                    "trace_spans WHERE parent_id IS NULL AND start_ms < ?)",
                    (now - days * DAY_MS,),
                )
            if kept is not None:
                conn.execute(
                    "DELETE FROM trace_spans WHERE trace_id IN (SELECT trace_id FROM "
                    "trace_spans WHERE parent_id IS NULL ORDER BY start_ms DESC LIMIT -1 OFFSET ?)",
                    (kept,),
                )
            # Not at once: a request still under way has no root span yet.
            conn.execute(
                "DELETE FROM trace_spans WHERE start_ms < ? AND trace_id NOT IN "
                "(SELECT trace_id FROM trace_spans WHERE parent_id IS NULL)",
                (now - UNFINISHED_MS,),
            )

        await self._db.transaction(work)

    async def recent(self, limit: int = 100) -> list[TraceSummary]:
        rows = await self._db.query(
            "SELECT r.trace_id, r.name, r.start_ms, r.duration_us, r.status, r.attributes, "
            "(SELECT count(*) FROM trace_spans s WHERE s.trace_id = r.trace_id) "
            "FROM trace_spans r WHERE r.parent_id IS NULL ORDER BY r.start_ms DESC LIMIT ?",
            (limit,),
        )
        out: list[TraceSummary] = []
        for row in rows:
            attributes = _attributes(row[5])
            character = attributes.get("seneschal.character")
            outcome = attributes.get("seneschal.outcome")
            out.append(
                TraceSummary(
                    trace_id=str(row[0]),
                    name=str(row[1]),
                    start_ms=int(str(row[2])),
                    duration_us=int(str(row[3])),
                    status=_checked_status(str(row[4])),
                    spans=int(str(row[6])),
                    character=character if isinstance(character, str) else None,
                    outcome=outcome if isinstance(outcome, str) else None,
                )
            )
        return out

    async def spans(self, trace_id: str) -> list[SpanOut]:
        """A trace's spans, each parent before its children: siblings by when they started,
        then in the order they ended (sequential steps end in the order they start)."""
        rows = await self._db.query(
            "SELECT span_id, parent_id, name, start_ms, duration_us, status, attributes "
            "FROM trace_spans WHERE trace_id = ? ORDER BY start_ms, rowid",
            (trace_id,),
        )
        spans = [
            SpanOut(
                span_id=str(r[0]),
                parent_id=None if r[1] is None else str(r[1]),
                name=str(r[2]),
                start_ms=int(str(r[3])),
                duration_us=int(str(r[4])),
                status=_checked_status(str(r[5])),
                attributes=_attributes(r[6]),
            )
            for r in rows
        ]
        ids = {s.span_id for s in spans}
        children: dict[str | None, list[SpanOut]] = {}
        for span in spans:
            parent = span.parent_id if span.parent_id in ids else None
            children.setdefault(parent, []).append(span)
        ordered: list[SpanOut] = []
        stack = list(reversed(children.get(None, [])))
        while stack:
            span = stack.pop()
            ordered.append(span)
            stack.extend(reversed(children.get(span.span_id, [])))
        return ordered

    def shutdown(self) -> None:
        self.provider.shutdown()


def _checked_status(value: str) -> Literal["ok", "error", "unset"]:
    return "ok" if value == "ok" else "error" if value == "error" else "unset"


def _attributes(raw: object) -> dict[str, str | int | float | bool]:
    try:
        data: object = json.loads(str(raw))
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, str | int | float | bool] = {}
    for key, value in data.items():  # pyright: ignore[reportUnknownVariableType]
        if isinstance(value, str | int | float | bool):
            out[str(key)] = value  # pyright: ignore[reportUnknownArgumentType]
    return out


def trace_id_of(span: trace.Span) -> str | None:
    """The ID the trace store gives a span's trace, or None if the span is not recorded."""
    context = span.get_span_context()
    return f"{context.trace_id:032x}" if context.is_valid else None


def log_context() -> tuple[str, str] | None:
    """The current trace and span, for a log line (ADR-022 point 3)."""
    context = trace.get_current_span().get_span_context()
    if not context.is_valid:
        return None
    return f"{context.trace_id:032x}", f"{context.span_id:016x}"
