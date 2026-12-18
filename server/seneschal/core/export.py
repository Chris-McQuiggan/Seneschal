"""OTLP export of spans and metrics (ADR-022 points 1, 2 and 5), off unless the administrator
gives an OTLP/HTTP endpoint.

What leaves the core is cut to what point 5 allows: a span keeps only the attributes in the trace
allowlist, loses its events (an exception recorded on a span carries its message) and its status
description, and keeps its name, timings and IDs. Metrics carry only their own labels.
"""

from __future__ import annotations

from collections.abc import Sequence

from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.trace import Status

from seneschal.core.tracing import ATTRIBUTES

#: How often metrics are pushed.
METRICS_INTERVAL_MS = 60_000


def allowed(span: ReadableSpan) -> ReadableSpan:
    """The span as it may leave the core."""
    return ReadableSpan(
        name=span.name,
        context=span.context,
        parent=span.parent,
        resource=span.resource,
        attributes={k: v for k, v in (span.attributes or {}).items() if k in ATTRIBUTES},
        kind=span.kind,
        status=Status(span.status.status_code),
        start_time=span.start_time,
        end_time=span.end_time,
        instrumentation_scope=span.instrumentation_scope,
    )


class AllowedSpans(SpanExporter):
    """Exports spans through another exporter, cut to what may leave the core."""

    def __init__(self, inner: SpanExporter) -> None:
        self._inner = inner

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        return self._inner.export([allowed(s) for s in spans])

    def shutdown(self) -> None:
        self._inner.shutdown()

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        return self._inner.force_flush(timeout_millis)


def span_processor(endpoint: str) -> BatchSpanProcessor:
    return BatchSpanProcessor(
        AllowedSpans(OTLPSpanExporter(endpoint=f"{endpoint.rstrip('/')}/v1/traces"))
    )


def metric_reader(endpoint: str) -> MetricReader:
    return PeriodicExportingMetricReader(
        OTLPMetricExporter(endpoint=f"{endpoint.rstrip('/')}/v1/metrics"),
        export_interval_millis=METRICS_INTERVAL_MS,
    )
