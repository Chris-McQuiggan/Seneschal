"""OTLP export of spans and metrics (ADR-022 points 1, 2 and 5), off unless the administrator
gives an OTLP/HTTP endpoint.

What leaves the core is cut to what point 5 allows: a span keeps only the attributes in the trace
allowlist, loses its events (an exception recorded on a span carries its message) and its status
description, and keeps its name, timings and IDs. Metrics carry only their own labels.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics.export import (
    MetricExportResult,
    MetricReader,
    MetricsData,
    PeriodicExportingMetricReader,
)
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.trace import Status

from seneschal.api import Health
from seneschal.core.tracing import ATTRIBUTES

#: How often metrics are pushed.
METRICS_INTERVAL_MS = 60_000
#: The vault's name for the headers the receiver needs, such as an API key (a secret).
HEADERS_SECRET = "monitoring.otlp_headers"
_HEADER_NAME = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]{1,128}$")


class HeadersError(ValueError):
    pass


class ExportStatus:
    """How export is going, for the core's health: set only while an endpoint is set. Exports
    run on OpenTelemetry's threads, which only record here."""

    def __init__(self) -> None:
        #: Why export runs without what it was set up with, such as its headers.
        self.problem = ""
        self._failed: dict[str, bool] = {}

    def record(self, kind: str, ok: bool) -> None:
        self._failed[kind] = not ok

    def health(self) -> Health:
        failed = sorted(k for k, bad in self._failed.items() if bad)
        reasons = [r for r in (self.problem,) if r]
        if failed:
            reasons.append(f"the OTLP receiver did not accept the last {' or '.join(failed)}")
        return Health.degraded("; ".join(reasons)) if reasons else Health.ok()


def parse_headers(text: str) -> dict[str, str]:
    """Headers written one per line as `Name: value`; raises HeadersError naming a bad line."""
    headers: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        name, colon, value = line.partition(":")
        name, value = name.strip(), value.strip()
        if not colon or not _HEADER_NAME.match(name) or not value or "\r" in value:
            raise HeadersError(f"Line {number} is not a header written as 'Name: value'.")
        headers[name] = value
    return headers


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

    def __init__(self, inner: SpanExporter, status: ExportStatus | None = None) -> None:
        self._inner = inner
        self._status = status

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        result = self._inner.export([allowed(s) for s in spans])
        if self._status is not None:
            self._status.record("spans", result == SpanExportResult.SUCCESS)
        return result

    def shutdown(self) -> None:
        self._inner.shutdown()

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        return self._inner.force_flush(timeout_millis)


class _RecordedMetrics(OTLPMetricExporter):
    """The OTLP metric exporter, recording whether each export was accepted."""

    def __init__(self, status: ExportStatus | None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._status = status

    def export(
        self, metrics_data: MetricsData, timeout_millis: float | None = 10_000, **kwargs: Any
    ) -> MetricExportResult:
        # The SDK leaves **kwargs untyped.
        result = super().export(metrics_data, timeout_millis=timeout_millis, **kwargs)  # pyright: ignore[reportUnknownMemberType]
        if self._status is not None:
            self._status.record("metrics", result == MetricExportResult.SUCCESS)
        return result


def span_processor(
    endpoint: str, headers: Mapping[str, str], status: ExportStatus | None = None
) -> BatchSpanProcessor:
    return BatchSpanProcessor(
        AllowedSpans(
            OTLPSpanExporter(endpoint=f"{endpoint.rstrip('/')}/v1/traces", headers=dict(headers)),
            status,
        )
    )


def metric_reader(
    endpoint: str, headers: Mapping[str, str], status: ExportStatus | None = None
) -> MetricReader:
    return PeriodicExportingMetricReader(
        _RecordedMetrics(
            status, endpoint=f"{endpoint.rstrip('/')}/v1/metrics", headers=dict(headers)
        ),
        export_interval_millis=METRICS_INTERVAL_MS,
    )
