"""Write the structured log line's JSON Schema, `protocol/telemetry/log-line.schema.json`
(ADR-022 point 3).

Run `uv run python scripts/telemetry_schema.py` after changing `LogLine` in
`protocol/telemetry/seneschal_telemetry`. A test fails while the committed file is out of date.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import seneschal_telemetry as telemetry

TARGET = Path(__file__).resolve().parent.parent / "protocol" / "telemetry" / "log-line.schema.json"
#: The JSON Schema dialect Pydantic writes.
DIALECT = "https://json-schema.org/draft/2020-12/schema"
#: Where the released schema is published: the file on the release branch.
SCHEMA_ID = (
    "https://raw.githubusercontent.com/Chris-McQuiggan/Seneschal/master/"
    "protocol/telemetry/log-line.schema.json"
)


def render() -> str:
    schema = {
        "$schema": DIALECT,
        "$id": SCHEMA_ID,
        **telemetry.LogLine.model_json_schema(by_alias=True, mode="validation"),
    }
    schema["title"] = f"Seneschal log line {telemetry.SCHEMA_VERSION}"
    return json.dumps(schema, indent="\t", sort_keys=True, ensure_ascii=False) + "\n"


def main() -> None:
    TARGET.write_text(render(), encoding="utf-8")
    print(f"wrote {TARGET}", file=sys.stderr)


if __name__ == "__main__":
    main()
