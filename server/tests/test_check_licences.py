"""SEN003, the licence check over the dependency register (ADR-015)."""

import importlib.util
import io
import json
from email.message import Message
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_licences.py"


@pytest.fixture(scope="module")
def sen003() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_licences", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def entry(**fields: Any) -> dict[str, Any]:
    return {
        "name": "pkg",
        "licence": "MIT",
        "purpose": "p",
        "replacement": "r",
        "status": "approved",
        **fields,
    }


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("MIT", True),
        ("GPL-2.0-only", False),
        ("Apache-2.0 AND MIT", True),
        ("MIT AND GPL-2.0-only", False),
        ("GPL-2.0-only OR MIT", True),
        ("(MIT OR GPL-2.0-only) AND BSD-3-Clause", True),
        ("Apache-2.0 WITH LLVM-exception", True),
        ("LicenseRef-Proprietary", False),
    ],
)
def test_expressions(sen003: ModuleType, expression: str, expected: bool) -> None:
    assert sen003.allowed(expression) is expected


@pytest.mark.parametrize(
    "expression", ["", "MIT AND", "(MIT", "MIT)", "To verify", "AND MIT", "Not chosen"]
)
def test_not_expressions(sen003: ModuleType, expression: str) -> None:
    with pytest.raises(sen003.LicenceError):
        sen003.allowed(expression)


def test_register_entries(sen003: ModuleType) -> None:
    register = {
        "core": [
            entry(),
            entry(name="gpl2", licence="GPL-2.0-only"),
            entry(name="prose", licence="To verify"),
            entry(name="odd", status="maybe", colour="blue"),
            entry(name="false", optional=False),
            {"name": "bare"},
        ],
        "models": [entry(name="voice", licence="CC-BY-NC-4.0", optional=True)],
    }
    problems = sen003.check_register(register)
    assert problems == [
        "core: gpl2: shipped, but GPL-2.0-only is not allowed",
        "core: prose: 'To verify' is not an SPDX expression",
        "core: odd: unknown colour",
        "core: odd: status must be one of approved, proposed",
        'core: false: "optional" is true or absent',
        "core: bare: missing licence, purpose, replacement, status",
        "core: bare: status must be one of approved, proposed",
    ]


def test_direct_dependencies_need_shipped_approved_entries(
    sen003: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    register = {
        "core": [entry(name="Good_Pkg"), entry(name="later", status="proposed")],
        "models": [entry(name="voice (a model)", optional=True)],
    }
    monkeypatch.setattr(
        sen003,
        "direct_dependencies",
        lambda: [("server", "good-pkg"), ("server", "later"), ("admin", "voice"), ("admin", "x")],
    )
    assert sen003.check_direct(register) == [
        "server: later is not approved in the register (proposed)",
        "admin: voice has no shipped entry in the register",
        "admin: x has no shipped entry in the register",
    ]


def test_the_repository_passes(sen003: ModuleType) -> None:
    register = sen003.load_register()
    assert sen003.check_register(register) == []
    assert sen003.check_direct(register) == []
    packages, problems = sen003.python_packages()
    assert problems == []
    assert sen003.check_packages(packages) == []
    assert {"aiohttp", "pydantic"} <= {p.name for p in packages}
    assert "tzdata" not in {p.name for p in packages}  # Windows only


def metadata(**headers: str | list[str]) -> Message:
    message = Message()
    for key, value in headers.items():
        for item in value if isinstance(value, list) else [value]:
            message[key.replace("_", "-")] = item
    return message


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({"License_Expression": "MIT OR Apache-2.0"}, ("MIT OR Apache-2.0", "License-Expression")),
        ({"License": "Apache 2.0"}, ("Apache-2.0", "License")),
        ({"License": "BSD-3-Clause"}, ("BSD-3-Clause", "License")),
        (
            {"License": "see LICENSE", "Classifier": ["License :: OSI Approved :: MIT License"]},
            ("MIT", "classifier"),
        ),
        ({"Classifier": ["License :: OSI Approved :: BSD License"]}, None),
        ({"License": "Copyright the authors, all rights reserved"}, None),
        ({"License": "AND"}, None),
    ],
)
def test_installed_licences(
    sen003: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    headers: dict[str, str | list[str]],
    expected: tuple[str, str] | None,
) -> None:
    def found(_name: str) -> Message:
        return metadata(**headers)

    monkeypatch.setattr(sen003.importlib.metadata, "metadata", found)
    assert sen003.installed_licence("pkg") == expected


def test_unreadable_and_missing_python_packages(
    sen003: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    def licence(name: str) -> tuple[str, str] | None:
        if name in {"gone", "windows-only"}:
            raise sen003.importlib.metadata.PackageNotFoundError(name)
        return None

    monkeypatch.setattr(
        sen003,
        "locked_packages",
        lambda: iter([("gone", "1", False), ("windows-only", "1", True), ("vague", "2", False)]),
    )
    monkeypatch.setattr(sen003, "installed_licence", licence)
    packages, problems = sen003.python_packages()
    assert packages == []
    assert problems == [
        "python: gone is locked but not installed; run uv sync",
        "python: vague 2 states no licence this check can read",
    ]


def test_panel_listing(
    sen003: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    listing = {
        "MIT": [{"name": "vue", "versions": ["3.5.0"]}],
        "(MIT OR Apache-2.0)": [{"name": "both", "versions": ["1.0.0"]}],
        "GPL-2.0-only": [{"name": "copyleft", "versions": ["2.0.0"]}],
        "UNLICENSED": [{"name": "private", "versions": ["0.1.0"]}],
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(listing)))
    assert sen003.main(["--panel", "-", "--report"]) == 1
    out, err = capsys.readouterr()
    assert "admin   vue" in out
    assert err.splitlines() == [
        "SEN003 admin: copyleft 2.0.0: GPL-2.0-only is not allowed",
        "SEN003 admin: private 0.1.0: UNLICENSED is not allowed",
    ]
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"MIT": listing["MIT"]})))
    assert sen003.main(["--panel", "-"]) == 0
    assert "1 packages checked" in capsys.readouterr().out


def test_main_over_the_repository(sen003: ModuleType, capsys: pytest.CaptureFixture[str]) -> None:
    assert sen003.main([]) == 0
    assert "every licence allowed" in capsys.readouterr().out


def test_a_licence_read_by_hand_is_the_last_resort(
    sen003: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sen003.READ_BY_HAND, "pkg", "MIT AND MPL-2.0")
    stated = metadata(License="Copyright the authors\nand more")

    def found(_name: str) -> Message:
        return stated

    monkeypatch.setattr(sen003.importlib.metadata, "metadata", found)
    assert sen003.installed_licence("pkg") == ("MIT AND MPL-2.0", "READ_BY_HAND")
    stated["License-Expression"] = "ISC"
    assert sen003.installed_licence("pkg") == ("ISC", "License-Expression")
