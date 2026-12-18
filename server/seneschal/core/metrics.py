"""Metrics (ADR-022 point 2), served for Prometheus at `/metrics` when the administrator turns it
on, to a monitoring token.

They are recorded from the request spans as they end, so that what is measured is what is traced:
how long each step takes, requests per character and per outcome kind, and fallback lines used;
and each health component's state, read when scraped. Metric names start with `seneschal_` and
are 0.x (ADR-019). No metric has a person label, and none records a room (ADR-022 point 5).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping

from opentelemetry.exporter.prometheus import PrometheusMetricReader
from opentelemetry.metrics import CallbackOptions, Observation
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, generate_latest
from pydantic import BaseModel, ConfigDict

from seneschal import __version__

MONITORING_SETTINGS = "monitoring"
CONTENT_TYPE = CONTENT_TYPE_LATEST
#: Seconds: from a fast template match to a slow upstream server.
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)
STATES = ("ok", "degraded", "down")


class MonitoringSettings(BaseModel):
    """Monitoring the administrator turns on (ADR-022); everything is off by default."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Serve `/metrics` for Prometheus, to a monitoring token.
    prometheus: bool = False


class Metrics:
    def __init__(self, states: Callable[[], Mapping[str, str]]) -> None:
        self._states = states
        self.registry = CollectorRegistry(auto_describe=True)
        self._reader = PrometheusMetricReader(registry=self.registry, scope_info_enabled=False)
        self._provider = MeterProvider(
            resource=Resource.create({"service.name": "seneschal", "service.version": __version__}),
            metric_readers=[self._reader],
        )
        meter = self._provider.get_meter("seneschal", __version__)
        self.step_duration = meter.create_histogram(
            "seneschal.step.duration",
            unit="s",
            description="How long each step of a request took",
            explicit_bucket_boundaries_advisory=BUCKETS,
        )
        self.requests = meter.create_counter(
            "seneschal.requests",
            description="Requests answered, by character and outcome kind",
        )
        self.fallbacks = meter.create_counter(
            "seneschal.fallbacks",
            description="Times a character's fallback line was spoken instead of speech",
        )
        meter.create_observable_gauge(
            "seneschal.component.state",
            callbacks=[self._observe],
            description="1 for each component's current state: ok, degraded or down",
        )
        self.processor = MetricsProcessor(self)

    def _observe(self, _options: CallbackOptions) -> Iterable[Observation]:
        for component, state in self._states().items():
            for each in STATES:
                yield Observation(
                    1 if state == each else 0, {"component": component, "state": each}
                )

    def exposition(self) -> bytes:
        return generate_latest(self.registry)

    def shutdown(self) -> None:
        self._provider.shutdown()


class MetricsProcessor(SpanProcessor):
    """Records metrics from request spans as they end."""

    def __init__(self, metrics: Metrics) -> None:
        self._metrics = metrics

    def on_end(self, span: ReadableSpan) -> None:
        if span.start_time is None or span.end_time is None:
            return
        attributes = span.attributes or {}
        seconds = (span.end_time - span.start_time) / 1e9
        self._metrics.step_duration.record(seconds, {"step": span.name})
        character = attributes.get("seneschal.character")
        character = character if isinstance(character, str) else ""
        if span.name == "conversation" and span.parent is None:
            outcome = attributes.get("seneschal.outcome")
            kind = outcome.split(".", 1)[0] if isinstance(outcome, str) else "none"
            self._metrics.requests.add(1, {"character": character, "outcome": kind})
        if span.name == "tts" and attributes.get("seneschal.fallback") is True:
            self._metrics.fallbacks.add(1, {"character": character})
