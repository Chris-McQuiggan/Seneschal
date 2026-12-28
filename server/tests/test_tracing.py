"""Request traces: spans per step, kept locally with an attribute allowlist (ADR-022 point 1)."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import pytest
import seneschal_telemetry as telemetry
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor

import seneschal_wire as wire
from seneschal.core.schema import MIGRATIONS
from seneschal.core.storage import Database
from seneschal.core.tracing import ATTRIBUTES, TRACES_KEPT, Tracing, log_context
from tests.test_admin_api import Api
from tests.test_permissions import ask


async def test_a_request_is_a_trace_with_its_steps(api: Api) -> None:
    reply = await ask(api, "isabeau", "what is two plus two")
    status, traces = await api.call("GET", "/api/admin/traces")
    assert status == 200
    request = next(t for t in traces if t["name"] == "conversation")
    assert request["character"] == "isabeau"
    assert request["outcome"] == reply.outcome_key
    assert request["status"] in {"ok", "unset"}
    status, spans = await api.call("GET", f"/api/admin/traces/{request['trace_id']}")
    assert status == 200
    names = [s["name"] for s in spans]
    assert names[0] == "conversation"
    assert {"intent", "tool", "respond"} <= set(names)
    tool = next(s for s in spans if s["name"] == "tool")
    assert tool["attributes"]["seneschal.tool"].startswith("core.maths.")
    assert tool["parent_id"] == spans[0]["span_id"]
    for span in spans:
        assert set(span["attributes"]) <= ATTRIBUTES
    text = json.dumps(spans)
    assert "two plus two" not in text


async def test_unknown_traces_are_not_found(api: Api) -> None:
    status, _ = await api.call("GET", f"/api/admin/traces/{'0' * 32}")
    assert status == 404


async def test_attributes_outside_the_allowlist_are_dropped(tmp_path: Path) -> None:
    db = Database(tmp_path / "seneschal.db", MIGRATIONS)
    await db.open()
    tracing = Tracing(db)
    with tracing.tracer.start_as_current_span(
        "conversation",
        attributes={"seneschal.character": "alpha", "seneschal.transcript": "set a timer"},
    ):
        pass
    assert await tracing.flush() == 1
    (summary,) = await tracing.recent()
    (span,) = await tracing.spans(summary.trace_id)
    assert span.attributes == {"seneschal.character": "alpha"}
    tracing.shutdown()
    await db.close()


class Failing(SpanProcessor):
    def on_end(self, span: ReadableSpan) -> None:
        raise RuntimeError("broken")


async def test_a_companion_services_known_spans_are_taken(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    db = Database(tmp_path / "seneschal.db", MIGRATIONS)
    await db.open()
    tracing = Tracing(db)
    tracing.add_processor(Failing())
    trace_id = "a" * 32

    def span(name: str, parent: str | None, error: bool = False) -> wire.WireSpan:
        return wire.WireSpan(
            trace_id=trace_id,
            span_id=("b" if parent is None else "c") * 16,
            parent_id=parent,
            name=name,
            start_ns=1_000_000_000,
            end_ns=1_002_000_000,
            error=error,
            attributes={"seneschal.outcome": "speaker_id.embedded", "score": 0.9},
        )

    spans = (span("speaker_id.embed", None, error=True), span("made.up", "b" * 16))
    assert tracing.ingest(wire.SPEAKER_ID, spans) == 1
    assert "a span processor failed" in caplog.text
    await tracing.flush()
    (only,) = await tracing.spans(trace_id)
    assert only.name == "speaker_id.embed"
    assert only.attributes == {"seneschal.outcome": "speaker_id.embedded"}
    assert only.status == "error"
    assert only.duration_us == 2000
    tracing.shutdown()
    await db.close()


async def test_traces_are_kept_seven_days_and_at_most_a_thousand(tmp_path: Path) -> None:
    db = Database(tmp_path / "seneschal.db", MIGRATIONS)
    await db.open()
    tracing = Tracing(db)
    now = 1_900_000_000_000

    def row(n: int, start: int, parent: str | None = None) -> tuple[object, ...]:
        return (f"{n:032x}", f"{n:015x}{'c' if parent else 'r'}", parent, "x", start, 1, "ok", "{}")

    rows = [row(n, now - n) for n in range(TRACES_KEPT + 5)]
    rows.append(row(0, now, parent=f"{0:015x}r"))
    rows.append(row(999_999, 1))  # older than seven days
    for r in rows:
        await db.execute(
            "INSERT INTO trace_spans (trace_id, span_id, parent_id, name, start_ms, duration_us, "
            "status, attributes) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            r,
        )
    await tracing.prune()
    roots = await db.query("SELECT count(*) FROM trace_spans WHERE parent_id IS NULL")
    assert roots[0][0] == TRACES_KEPT
    children = await db.query("SELECT count(*) FROM trace_spans WHERE parent_id IS NOT NULL")
    assert children[0][0] == 1
    old = await db.query("SELECT count(*) FROM trace_spans WHERE start_ms = 1")
    assert old[0][0] == 0
    await tracing.prune(None, 10)
    roots = await db.query("SELECT count(*) FROM trace_spans WHERE parent_id IS NULL")
    assert roots[0][0] == 10
    await db.execute(
        "INSERT INTO trace_spans (trace_id, span_id, parent_id, name, start_ms, duration_us, "
        "status, attributes) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        row(999_998, 1),
    )
    await tracing.prune(None, None)
    roots = await db.query("SELECT count(*) FROM trace_spans WHERE parent_id IS NULL")
    assert roots[0][0] == 11
    await tracing.prune(1, None)
    old = await db.query("SELECT count(*) FROM trace_spans WHERE start_ms = 1")
    assert old[0][0] == 0
    tracing.shutdown()
    await db.close()


async def test_a_log_line_names_its_trace(tmp_path: Path) -> None:
    db = Database(tmp_path / "seneschal.db", MIGRATIONS)
    await db.open()
    tracing = Tracing(db)
    formatter = telemetry.JsonFormatter("seneschal-core", "0.0.0", log_context)
    record = logging.LogRecord("seneschal.test", logging.INFO, __file__, 1, "hi", (), None)
    assert telemetry.validate(formatter.format(record)).trace_id is None
    with tracing.tracer.start_as_current_span("conversation") as span:
        line = telemetry.validate(formatter.format(record))
        context = span.get_span_context()
    assert line.trace_id == f"{context.trace_id:032x}"
    assert line.span_id == f"{context.span_id:016x}"
    tracing.shutdown()
    await db.close()


class Captured(SpanProcessor):
    def __init__(self) -> None:
        self.spans: list[ReadableSpan] = []

    def on_end(self, span: ReadableSpan) -> None:
        self.spans.append(span)


async def test_spans_name_their_service_and_namespace(tmp_path: Path) -> None:
    db = Database(tmp_path / "seneschal.db", MIGRATIONS)
    await db.open()
    tracing = Tracing(db)
    captured = Captured()
    tracing.add_processor(captured)
    with tracing.tracer.start_as_current_span("conversation"):
        pass
    tracing.ingest(
        wire.SPEAKER_ID,
        [
            wire.WireSpan(
                trace_id="a" * 32, span_id="b" * 16, name="speaker_id.embed", start_ns=1, end_ns=2
            )
        ],
    )
    services = {
        s.name: {k: s.resource.attributes.get(k) for k in ("service.namespace", "service.name")}
        for s in captured.spans
    }
    assert services == {
        "conversation": {"service.namespace": "seneschal", "service.name": "seneschal-core"},
        "speaker_id.embed": {
            "service.namespace": "seneschal",
            "service.name": "seneschal-speaker-id",
        },
    }
    tracing.shutdown()
    await db.close()


async def test_steps_of_a_request_that_never_ended_go_after_a_day(tmp_path: Path) -> None:
    db = Database(tmp_path / "seneschal.db", MIGRATIONS)
    await db.open()
    tracing = Tracing(db)
    now = int(time.time() * 1000)
    hour = 3_600_000
    for name, start in (("under way", now), ("cut off", now - 25 * hour)):
        await db.execute(
            "INSERT INTO trace_spans (trace_id, span_id, parent_id, name, start_ms, duration_us, "
            "status, attributes) VALUES (?, ?, 'root', ?, ?, 1, 'ok', '{}')",
            (name, name, name, start),
        )
    await tracing.prune(None, 1000)
    assert await db.query("SELECT name FROM trace_spans") == [("under way",)]
    await db.close()
