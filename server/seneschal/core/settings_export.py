"""Settings exported as JSON and imported again (ADR-014 point 3).

The export holds every settings section the administrator owns, keyed as the database keys
them, under a `version`. It holds no secrets: those live in the vault, never in settings. An
import is validated as a whole, migrated from older versions, compared with the settings in use,
and applied only when the administrator confirms the difference they were shown.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import cast

from pydantic import BaseModel, ValidationError

#: The version of the export format this core writes and the newest it reads.
EXPORT_VERSION = 1
#: Migrations from each older version to the next, by the version they read. Empty while
#: version 1 is the only one.
MIGRATIONS: dict[int, Callable[[dict[str, object]], dict[str, object]]] = {}


class SettingsImportError(Exception):
    """An import that cannot be applied; the message names the first problem."""


@dataclass(frozen=True)
class Section:
    """A settings section: its model, and how to store it and put it to use."""

    model: type[BaseModel]
    apply: Callable[[BaseModel, str], Awaitable[None]]


@dataclass(frozen=True)
class Change:
    section: str
    #: Dotted path within the section; empty for the whole section.
    path: str
    before: object
    after: object


def document(current: Mapping[str, BaseModel]) -> dict[str, object]:
    """The export document for the settings in use."""
    return {
        "version": EXPORT_VERSION,
        "settings": {key: current[key].model_dump(mode="json") for key in sorted(current)},
    }


def fingerprint(current: Mapping[str, BaseModel]) -> str:
    """A hash of the settings in use, so that an import applies only to what was compared."""
    raw = json.dumps(document(current), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def parse(raw: object, sections: Mapping[str, Section]) -> dict[str, BaseModel]:
    """Validate an export document as a whole, migrating an older one. Sections it leaves out
    are not in the result: an import changes only the sections it names."""
    doc = _as_map(raw)
    if doc is None:
        raise SettingsImportError("The file is not a settings export: it is not a JSON object.")
    version = doc.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise SettingsImportError("The file is not a settings export: it has no version.")
    if version > EXPORT_VERSION:
        raise SettingsImportError(
            f"The file is from a newer Seneschal (settings version {version}; this core reads "
            f"up to {EXPORT_VERSION})."
        )
    while version < EXPORT_VERSION:
        doc = MIGRATIONS[version](doc)
        version += 1
    stray = sorted(set(doc) - {"version", "settings"})
    if stray:
        raise SettingsImportError(f"Unknown key '{stray[0]}' in the file.")
    settings = _as_map(doc.get("settings"))
    if settings is None:
        raise SettingsImportError("The file has no settings object.")
    result: dict[str, BaseModel] = {}
    for name, value in settings.items():
        section = sections.get(name)
        if section is None:
            raise SettingsImportError(
                f"Unknown settings section '{name}': no such section, or its module is not "
                "installed here."
            )
        try:
            result[name] = section.model.model_validate(value)
        except ValidationError as err:
            first = err.errors()[0]
            where = ".".join(str(p) for p in (name, *first["loc"]))
            raise SettingsImportError(f"{where}: {first['msg']}") from err
    return result


def changes(current: Mapping[str, BaseModel], incoming: Mapping[str, BaseModel]) -> list[Change]:
    """What an import would change, field by field, in section order."""
    found: list[Change] = []
    for key in sorted(incoming):
        before = current[key].model_dump(mode="json")
        after = incoming[key].model_dump(mode="json")
        _compare(key, "", before, after, found)
    return found


def _compare(section: str, path: str, before: object, after: object, out: list[Change]) -> None:
    if before == after:
        return
    b, a = _as_map(before), _as_map(after)
    if b is not None and a is not None:
        for name in sorted(b.keys() | a.keys()):
            inner = f"{path}.{name}" if path else name
            _compare(section, inner, b.get(name), a.get(name), out)
        return
    out.append(Change(section, path, before, after))


def _as_map(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    items = cast("dict[object, object]", value)
    return {str(k): v for k, v in items.items()}
