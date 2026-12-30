#!/usr/bin/env bash
# Python checks, as CI runs them: ruff, pyright strict and pytest with the coverage gate
# (ADR-002, ADR-021). Run `uv sync --all-packages` once first.
set -euo pipefail
cd "$(dirname "$0")/.."

# Coverage by Python's own monitoring. The tracer that is the default before Python 3.14 is called
# for each function call in every library too: with it, some tests take ten times as long.
export COVERAGE_CORE="${COVERAGE_CORE:-sysmon}"

uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen pyright
uv run --frozen pytest --cov=seneschal --cov=seneschal_wire --cov=seneschal_surface --cov=seneschal_telemetry --cov=seneschal_speaker_id --cov-report=term --cov-fail-under=90 "$@"
