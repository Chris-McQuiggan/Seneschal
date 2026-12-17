#!/usr/bin/env bash
# Every repository check, as CI runs it. Run `uv sync` once first.
set -euo pipefail
cd "$(dirname "$0")/.."

uv run --frozen rumdl check .
uv run --frozen python scripts/check_list_continuation.py
uv run --frozen yamllint --strict .
