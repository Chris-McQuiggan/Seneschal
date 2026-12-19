"""Write the Surface API's JSON Schemas, `protocol/surface/schema.json` (ADR-009).

Run `uv run python scripts/surface_schema.py` after changing a message in
`protocol/surface/seneschal_surface`. A test fails while the committed file is out of date.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import seneschal_surface as surface
from pydantic.json_schema import models_json_schema

TARGET = Path(__file__).resolve().parent.parent / "protocol" / "surface" / "schema.json"

#: The JSON Schema dialect Pydantic writes.
DIALECT = "https://json-schema.org/draft/2020-12/schema"
#: Where the released schema is published: the file on the release branch.
SCHEMA_ID = (
    "https://raw.githubusercontent.com/Chris-McQuiggan/Seneschal/master/"
    "protocol/surface/schema.json"
)


def render() -> str:
    _, schema = models_json_schema(
        [(m, "validation") for m in surface.MESSAGES],
        title=f"Seneschal Surface API {surface.PROTOCOL}",
    )
    schema = {"$schema": DIALECT, "$id": SCHEMA_ID, **schema}
    return json.dumps(schema, indent="\t", sort_keys=True, ensure_ascii=False) + "\n"


def main() -> None:
    TARGET.write_text(render(), encoding="utf-8")
    print(f"wrote {TARGET}", file=sys.stderr)


if __name__ == "__main__":
    main()
