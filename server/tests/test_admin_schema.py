"""The panel's copy of the Admin API's JSON Schemas is current (ADR-018 5)."""

import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "admin_schema.py"


def test_panel_schema_is_current() -> None:
    spec = importlib.util.spec_from_file_location("admin_schema", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    committed = module.TARGET.read_text(encoding="utf-8")
    assert committed == module.render(), (
        "admin/src/api/schema.json is out of date: run `uv run python scripts/admin_schema.py` "
        "and `pnpm types` in admin/"
    )
    schema = json.loads(committed)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"].endswith("/master/admin/src/api/schema.json")
