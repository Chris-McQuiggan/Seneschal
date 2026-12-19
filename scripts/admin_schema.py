"""Write the Admin API's JSON Schemas for the panel's generated types (ADR-018 5).

Run `uv run python scripts/admin_schema.py`, then `pnpm types` in admin/. A test fails while the
committed file is out of date.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from seneschal.transports.admin_api import json_schemas

TARGET = Path(__file__).resolve().parent.parent / "admin" / "src" / "api" / "schema.json"

#: The JSON Schema dialect Pydantic writes.
DIALECT = "https://json-schema.org/draft/2020-12/schema"
#: Where the released schema is published: the file on the release branch.
SCHEMA_ID = (
    "https://raw.githubusercontent.com/Chris-McQuiggan/Seneschal/master/admin/src/api/schema.json"
)


def render() -> str:
    schema = {"$schema": DIALECT, "$id": SCHEMA_ID, **json_schemas()}
    return json.dumps(schema, indent="\t", sort_keys=True, ensure_ascii=False) + "\n"


def main() -> None:
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(render(), encoding="utf-8")
    print(f"wrote {TARGET}", file=sys.stderr)


if __name__ == "__main__":
    main()
