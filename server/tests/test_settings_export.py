from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel

from seneschal.core.people import IdentitySettings
from seneschal.core.settings_export import (
    EXPORT_VERSION,
    MIGRATIONS,
    Section,
    SettingsImportError,
    changes,
    parse,
)
from seneschal.modules.skill_maths import MathsSettings
from tests.test_admin_api import Api

MATHS = "module.skill.maths"


async def export(api: Api) -> dict[str, Any]:
    r = await api.http.get(f"{api.base}/api/admin/settings/export", ssl=False)
    assert r.status == 200
    assert "seneschal-settings.json" in r.headers["Content-Disposition"]
    return json.loads(await r.text())


async def test_export_holds_every_section_and_no_secrets(api: Api) -> None:
    doc = await export(api)
    assert doc["version"] == EXPORT_VERSION
    settings = doc["settings"]
    assert {"core", "rooms", "identity", "person_needs", MATHS} <= settings.keys()
    assert "ha_setup" not in settings
    assert settings["identity"] == {"threshold": 0.45, "margin": 0.1}
    text = json.dumps(doc)
    assert "token" not in text.lower()
    actions = [r[2] for r in await api.core.audit.recent()]
    assert "settings.export" in actions


async def test_import_is_checked_then_applied(api: Api) -> None:
    doc = await export(api)
    doc["settings"]["identity"]["threshold"] = 0.6
    doc["settings"][MATHS]["cup"] = "us"
    status, out = await api.call("POST", "/api/admin/settings/import/check", {"document": doc})
    assert status == 200, out
    assert out["changes"] == [
        {"section": "identity", "path": "threshold", "before": 0.45, "after": 0.6},
        {"section": MATHS, "path": "cup", "before": None, "after": "us"},
    ]
    status, out = await api.call(
        "POST", "/api/admin/settings/import", {"document": doc, "base": out["base"]}
    )
    assert status == 200, out
    assert out["sections"] == ["identity", MATHS]
    assert api.core.identity_settings.threshold == 0.6
    maths = await api.core.settings.get(MATHS, MathsSettings)
    assert maths.cup == "us"
    assert api.core.modules.modules["skill.maths"].instance is not None
    actions = [r[2] for r in await api.core.audit.recent()]
    assert "settings.import" in actions


async def test_import_refuses_when_settings_changed_since_the_check(api: Api) -> None:
    doc = await export(api)
    doc["settings"]["identity"]["margin"] = 0.2
    _, out = await api.call("POST", "/api/admin/settings/import/check", {"document": doc})
    status, _ = await api.call("PUT", "/api/admin/settings/identity", {"threshold": 0.5})
    assert status == 200
    status, out = await api.call(
        "POST", "/api/admin/settings/import", {"document": doc, "base": out["base"]}
    )
    assert status == 409
    assert out["error"]["code"] == "settings_changed"
    assert api.core.identity_settings.margin == 0.1


async def test_invalid_import_changes_nothing(api: Api) -> None:
    doc = await export(api)
    doc["settings"]["identity"]["threshold"] = 0.7
    doc["settings"]["rooms"]["overrides"] = "not a map"
    _, checked = await api.call("POST", "/api/admin/settings/import/check", {"document": {}})
    assert checked["error"]["code"] == "invalid_settings"
    status, out = await api.call(
        "POST", "/api/admin/settings/import", {"document": doc, "base": "x"}
    )
    assert status == 422
    assert out["error"]["message"].startswith("rooms.overrides")
    assert api.core.identity_settings.threshold == 0.45


async def test_core_settings_import_is_put_to_use(api: Api) -> None:
    doc = await export(api)
    doc["settings"]["core"]["allowed_hosts"] = ["192.0.2.7"]
    _, out = await api.call("POST", "/api/admin/settings/import/check", {"document": doc})
    status, out = await api.call(
        "POST", "/api/admin/settings/import", {"document": doc, "base": out["base"]}
    )
    assert status == 200, out
    assert api.core.core_settings.allowed_hosts == ("192.0.2.7",)


def sections() -> dict[str, Section]:
    async def keep(_value: BaseModel, _actor: str) -> None:
        return None

    return {"identity": Section(IdentitySettings, keep)}


def problem(raw: object) -> str:
    try:
        parse(raw, sections())
    except SettingsImportError as err:
        return str(err)
    raise AssertionError("no problem found")


def test_parse_names_the_first_problem() -> None:
    assert "not a JSON object" in problem([])
    assert "no version" in problem({"settings": {}})
    assert "no version" in problem({"version": True})
    assert "newer Seneschal" in problem({"version": EXPORT_VERSION + 1, "settings": {}})
    assert "Unknown key 'extra'" in problem({"version": 1, "settings": {}, "extra": 1})
    assert "no settings object" in problem({"version": 1})
    assert "Unknown settings section 'x'" in problem({"version": 1, "settings": {"x": {}}})
    assert problem({"version": 1, "settings": {"identity": {"threshold": 2}}}).startswith(
        "identity.threshold"
    )


def test_parse_leaves_out_sections_the_import_does_not_name() -> None:
    assert parse({"version": 1, "settings": {}}, sections()) == {}


def test_older_versions_are_migrated(monkeypatch: Any) -> None:
    monkeypatch.setattr("seneschal.core.settings_export.EXPORT_VERSION", 2)

    def to_2(doc: dict[str, object]) -> dict[str, object]:
        return {"version": 2, "settings": {"identity": doc["identity"]}}

    monkeypatch.setitem(MIGRATIONS, 1, to_2)
    parsed = parse({"version": 1, "identity": {"margin": 0.3}}, sections())
    assert parsed["identity"] == IdentitySettings(margin=0.3)


def test_changes_compare_nested_maps() -> None:
    class Rooms(BaseModel):
        overrides: dict[str, str] = {}

    found = changes(
        {"rooms": Rooms(overrides={"a": "kitchen", "b": "hall"})},
        {"rooms": Rooms(overrides={"a": "office", "c": "hall"})},
    )
    assert [(c.path, c.before, c.after) for c in found] == [
        ("overrides.a", "kitchen", "office"),
        ("overrides.b", "hall", None),
        ("overrides.c", None, "hall"),
    ]
