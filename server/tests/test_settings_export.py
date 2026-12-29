from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel

from seneschal.core.people import IdentitySettings
from seneschal.core.settings_export import (
    EXPORT_VERSION,
    MIGRATIONS,
    Problem,
    Section,
    SectionCheck,
    SettingsImportError,
    changes,
    check,
)
from seneschal.modules.skill_maths import MathsSettings
from tests.test_admin_api import Api

MATHS = "module.core.skill.maths"


async def export(api: Api) -> dict[str, Any]:
    r = await api.http.get(f"{api.base}/api/admin/settings/export", ssl=False)
    assert r.status == 200
    assert "seneschal-settings.json" in r.headers["Content-Disposition"]
    return json.loads(await r.text())


async def test_export_holds_every_section_and_no_secrets(api: Api) -> None:
    doc = await export(api)
    assert doc["version"] == EXPORT_VERSION
    settings = doc["settings"]
    assert {"core", "rooms", "identity", "person_needs", "world", "retention", MATHS} <= (
        settings.keys()
    )
    assert "ha_setup" not in settings
    assert settings["identity"] == {"threshold": 0.45, "margin": 0.1}
    text = json.dumps(doc)
    assert "token" not in text.lower()
    actions = [r[2] for r in await api.core.audit.recent()]
    assert "settings.export" in actions


async def dry_run(api: Api, doc: dict[str, Any]) -> dict[str, Any]:
    status, out = await api.call("POST", "/api/admin/settings/import/check", {"document": doc})
    assert status == 200, out
    return out


async def apply(
    api: Api, doc: dict[str, Any], base: str, sections: list[str]
) -> tuple[int, dict[str, Any]]:
    return await api.call(
        "POST",
        "/api/admin/settings/import",
        {"document": doc, "base": base, "sections": sections},
    )


async def test_import_is_checked_then_applied(api: Api) -> None:
    doc = await export(api)
    doc["settings"]["identity"]["threshold"] = 0.6
    doc["settings"][MATHS]["cup"] = "us"
    doc["settings"]["world"]["hemisphere"] = "south"
    doc["settings"]["retention"]["audit_days"] = None
    out = await dry_run(api, doc)
    by_section = {s["section"]: s for s in out["sections"]}
    assert by_section["identity"] == {
        "section": "identity",
        "status": "changed",
        "problems": [],
        "changes": [{"path": "threshold", "before": 0.45, "after": 0.6}],
    }
    assert by_section[MATHS]["changes"] == [{"path": "cup", "before": None, "after": "us"}]
    assert by_section["retention"]["changes"] == [
        {"path": "audit_days", "before": 365, "after": None}
    ]
    assert by_section["world"]["changes"] == [
        {"path": "hemisphere", "before": "auto", "after": "south"}
    ]
    assert by_section["rooms"]["status"] == "unchanged"
    assert [s["section"] for s in out["sections"]] == sorted(doc["settings"])
    everything = [s["section"] for s in out["sections"]]
    status, done = await apply(api, doc, out["base"], everything)
    assert status == 200, done
    assert done == {"sections": ["identity", MATHS, "retention", "world"], "failed": []}
    assert api.core.identity_settings.threshold == 0.6
    assert api.core.world_settings.hemisphere == "south"
    assert api.core.retention.audit_days is None
    maths = await api.core.settings.get(MATHS, MathsSettings)
    assert maths.cup == "us"
    assert api.core.modules.modules["core.skill.maths"].instance is not None
    actions = [r[2] for r in await api.core.audit.recent()]
    assert "settings.import" in actions


async def test_only_the_chosen_sections_are_applied(api: Api) -> None:
    doc = await export(api)
    doc["settings"]["identity"]["threshold"] = 0.6
    doc["settings"]["world"]["hemisphere"] = "south"
    out = await dry_run(api, doc)
    status, done = await apply(api, doc, out["base"], ["world"])
    assert status == 200, done
    assert done["sections"] == ["world"]
    assert api.core.world_settings.hemisphere == "south"
    assert api.core.identity_settings.threshold == 0.45


async def test_import_refuses_when_settings_changed_since_the_check(api: Api) -> None:
    doc = await export(api)
    doc["settings"]["identity"]["margin"] = 0.2
    out = await dry_run(api, doc)
    status, _ = await api.call("PUT", "/api/admin/settings/identity", {"threshold": 0.5})
    assert status == 200
    status, out = await apply(api, doc, out["base"], ["identity"])
    assert status == 409
    assert out["error"]["code"] == "settings_changed"
    assert api.core.identity_settings.margin == 0.1


async def test_dry_run_shows_every_problem_and_unknown_sections(api: Api) -> None:
    doc = await export(api)
    doc["settings"]["identity"]["threshold"] = 0.7
    doc["settings"]["rooms"]["overrides"] = "not a map"
    doc["settings"]["retention"] = {"audit_days": 0, "snapshots": "seven"}
    doc["settings"]["module.core.skill.gone"] = {}
    out = await dry_run(api, doc)
    by_section = {s["section"]: s for s in out["sections"]}
    assert by_section["rooms"]["status"] == "invalid"
    assert by_section["rooms"]["changes"] == []
    assert [p["path"] for p in by_section["rooms"]["problems"]] == ["overrides"]
    assert [p["path"] for p in by_section["retention"]["problems"]] == [
        "audit_days",
        "snapshots",
    ]
    assert by_section["module.core.skill.gone"]["status"] == "unknown"
    assert by_section["identity"]["status"] == "changed"
    for broken in ("rooms", "module.core.skill.gone"):
        status, refused = await apply(api, doc, out["base"], ["identity", broken])
        assert status == 422
        assert refused["error"]["code"] == "section_invalid"
    status, refused = await apply(api, doc, out["base"], ["absent"])
    assert refused["error"]["code"] == "not_in_file"
    assert api.core.identity_settings.threshold == 0.45
    status, done = await apply(api, doc, out["base"], ["identity"])
    assert status == 200, done
    assert api.core.identity_settings.threshold == 0.7


async def test_a_file_that_is_not_an_export_is_refused(api: Api) -> None:
    status, out = await api.call("POST", "/api/admin/settings/import/check", {"document": {}})
    assert status == 422
    assert out["error"]["code"] == "invalid_settings"
    status, out = await apply(api, {}, "x", [])
    assert status == 422


async def test_sections_are_stored_together_or_not_at_all(api: Api, monkeypatch: Any) -> None:
    doc = await export(api)
    doc["settings"]["identity"]["threshold"] = 0.6
    doc["settings"]["world"]["hemisphere"] = "south"
    out = await dry_run(api, doc)

    async def broken(*_args: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(api.core.db, "transaction", broken)
    status, _ = await apply(api, doc, out["base"], ["identity", "world"])
    assert status == 500
    monkeypatch.undo()
    assert (await dry_run(api, doc))["base"] == out["base"]
    assert api.core.identity_settings.threshold == 0.45


async def test_a_section_that_fails_to_be_put_to_use_is_reported(
    api: Api, monkeypatch: Any
) -> None:
    doc = await export(api)
    doc["settings"]["core"]["allowed_hosts"] = ["192.0.2.7"]
    doc["settings"]["identity"]["threshold"] = 0.6
    out = await dry_run(api, doc)

    async def broken(_settings: object) -> None:
        raise RuntimeError("no connection")

    monkeypatch.setattr(api.core, "apply_core_settings", broken)
    status, done = await apply(api, doc, out["base"], ["core", "identity"])
    assert status == 200, done
    assert done["sections"] == ["core", "identity"]
    assert done["failed"] == [{"section": "core", "message": "RuntimeError: no connection"}]
    assert api.core.identity_settings.threshold == 0.6
    stored = await export(api)
    assert stored["settings"]["core"]["allowed_hosts"] == ["192.0.2.7"]


async def test_core_settings_import_is_put_to_use(api: Api) -> None:
    doc = await export(api)
    doc["settings"]["core"]["allowed_hosts"] = ["192.0.2.7"]
    out = await dry_run(api, doc)
    status, done = await apply(api, doc, out["base"], ["core"])
    assert status == 200, done
    assert api.core.core_settings.allowed_hosts == ("192.0.2.7",)


def sections() -> dict[str, Section]:
    async def keep(_value: BaseModel) -> None:
        return None

    return {"identity": Section(IdentitySettings, keep)}


def problem(raw: object) -> str:
    try:
        check(raw, sections())
    except SettingsImportError as err:
        return str(err)
    raise AssertionError("no problem found")


def test_a_file_that_cannot_be_read_names_its_problem() -> None:
    assert "not a JSON object" in problem([])
    assert "no version" in problem({"settings": {}})
    assert "no version" in problem({"version": True})
    assert "newer Seneschal" in problem({"version": EXPORT_VERSION + 1, "settings": {}})
    assert "Unknown key 'extra'" in problem({"version": 1, "settings": {}, "extra": 1})
    assert "no settings object" in problem({"version": 1})


def test_each_section_is_checked_on_its_own() -> None:
    checked = check(
        {"version": 1, "settings": {"x": {}, "identity": {"threshold": 2, "margin": -1}}},
        sections(),
    )
    assert list(checked) == ["identity", "x"]
    assert not checked["x"].known
    assert checked["x"].value is None
    identity = checked["identity"]
    assert identity.known
    assert identity.value is None
    assert [p.path for p in identity.problems] == ["threshold", "margin"]
    good = check({"version": 1, "settings": {"identity": {"margin": 0.2}}}, sections())
    assert good["identity"] == SectionCheck("identity", IdentitySettings(margin=0.2))
    assert Problem("", "x").path == ""


def test_check_leaves_out_sections_the_import_does_not_name() -> None:
    assert check({"version": 1, "settings": {}}, sections()) == {}


def test_older_versions_are_migrated(monkeypatch: Any) -> None:
    monkeypatch.setattr("seneschal.core.settings_export.EXPORT_VERSION", 2)

    def to_2(doc: dict[str, object]) -> dict[str, object]:
        return {"version": 2, "settings": {"identity": doc["identity"]}}

    monkeypatch.setitem(MIGRATIONS, 1, to_2)
    checked = check({"version": 1, "identity": {"margin": 0.3}}, sections())
    assert checked["identity"].value == IdentitySettings(margin=0.3)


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
