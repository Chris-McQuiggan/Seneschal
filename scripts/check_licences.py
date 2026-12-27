"""SEN003: everything Seneschal ships is registered, approved and under a licence it allows.

Checks, against the dependency register (docs/dependencies.json, ADR-015):

1. Every entry is well formed.
2. Every entry Seneschal ships (any without `"optional": true`) has an allowed licence.
3. Every direct runtime dependency has an approved entry that is not optional: the workspace
   members' `[project] dependencies`, and the panel's `dependencies` in admin/package.json.
4. Every Python package those pull in, from uv.lock, has an allowed licence, read from the
   installed environment's metadata (run `uv sync --all-packages` first), or from READ_BY_HAND
   where that cannot be read. A package that is not
   installed and has a platform marker is skipped: Seneschal ships for Linux only.

With `--panel FILE`, checks instead the panel's packages that reach the built app, from the JSON
of `pnpm licenses list --prod --json` (`-` reads standard input). With `--report`, also prints
each package and its licence.

ALLOWED lists the licences compatible with Seneschal's own, AGPL-3.0-or-later. If Seneschal's
licence changes, change ALLOWED, and this check names every package the change affects.

Usage: check_licences.py [--report] [--panel FILE]
"""

import argparse
import importlib.metadata
import json
import re
import sys
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[1]
REGISTER = ROOT / "docs" / "dependencies.json"
PANEL = ROOT / "admin" / "package.json"

ALLOWED = frozenset(
    {
        "0BSD",
        "AGPL-3.0-only",
        "AGPL-3.0-or-later",
        "Apache-2.0",
        "BSD-2-Clause",
        "BSD-3-Clause",
        "BSL-1.0",
        "CC0-1.0",
        # For assets, such as the shipped portraits: the FSF lists it as compatible with GPLv3.
        "CC-BY-4.0",
        "GPL-3.0-only",
        "GPL-3.0-or-later",
        "ISC",
        "LGPL-2.1-only",
        "LGPL-2.1-or-later",
        "LGPL-3.0-only",
        "LGPL-3.0-or-later",
        "MIT",
        "MIT-0",
        "MPL-2.0",
        "PSF-2.0",
        "Python-2.0",
        "Unlicense",
        "Zlib",
    }
)

# Older packages state their licence in prose or a classifier, not an SPDX expression.
ALIASES = {
    "Apache 2.0": "Apache-2.0",
    "Apache License 2.0": "Apache-2.0",
    "Apache Software License": "Apache-2.0",
    "Apache licensed, as found in the LICENSE file": "Apache-2.0",
    "ISC License (ISCL)": "ISC",
    "MIT License": "MIT",
    "Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
    "Python Software Foundation License": "PSF-2.0",
}

# Packages whose metadata holds a licence's text and nothing this check can read: what their
# licence files say, read by a person.
READ_BY_HAND = {
    # The library, with Google's pyu2f and Mozilla's public suffix list in it.
    "fido2": "BSD-2-Clause AND Apache-2.0 AND MPL-2.0",
}

FIELDS = {"name", "licence", "purpose", "replacement", "status"}
OPTIONAL_FIELDS = {"training_data_licence", "notes", "optional"}
STATUSES = {"proposed", "approved"}
SPDX_ID = re.compile(r"^[A-Za-z0-9.+-]+$")


class LicenceError(ValueError):
    pass


def allowed(expression: str) -> bool:
    """Whether an SPDX expression permits use under ALLOWED: one side of an OR suffices, every
    side of an AND must be allowed. Raises LicenceError if it is not an expression."""
    tokens = re.findall(r"\(|\)|[^\s()]+", expression)
    if not tokens:
        raise LicenceError("empty licence")
    position = 0

    def peek() -> str | None:
        return tokens[position] if position < len(tokens) else None

    def take() -> str:
        nonlocal position
        token = peek()
        if token is None:
            raise LicenceError(f"incomplete expression {expression!r}")
        position += 1
        return token

    def factor() -> bool:
        token = take()
        if token == "(":
            value = either()
            if take() != ")":
                raise LicenceError(f"unbalanced parentheses in {expression!r}")
            return value
        if token in {")", "AND", "OR", "WITH"} or not SPDX_ID.match(token):
            raise LicenceError(f"{expression!r} is not an SPDX expression")
        if peek() == "WITH":  # an exception only widens what the licence allows
            take()
            take()
        return token in ALLOWED

    def both() -> bool:
        value = factor()
        while peek() == "AND":
            take()
            value = factor() and value
        return value

    def either() -> bool:
        value = both()
        while peek() == "OR":
            take()
            value = both() or value
        return value

    result = either()
    if peek() is not None:
        raise LicenceError(f"{expression!r} is not an SPDX expression")
    return result


def python_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def register_name(entry: dict[str, Any]) -> str:
    """The package name an entry stands for: its name before any parenthesis."""
    return str(entry["name"]).split(" (", 1)[0]


@dataclass(frozen=True)
class Package:
    ecosystem: str
    name: str
    version: str
    licence: str
    source: str


def load_register() -> dict[str, list[dict[str, Any]]]:
    return cast(dict[str, list[dict[str, Any]]], json.loads(REGISTER.read_text("utf-8")))


def check_register(register: dict[str, list[dict[str, Any]]]) -> list[str]:
    problems: list[str] = []
    for section, entries in register.items():
        for entry in entries:
            where = f"{section}: {entry.get('name', '?')}"
            missing = FIELDS - entry.keys()
            unknown = entry.keys() - FIELDS - OPTIONAL_FIELDS
            if missing:
                problems.append(f"{where}: missing {', '.join(sorted(missing))}")
            if unknown:
                problems.append(f"{where}: unknown {', '.join(sorted(unknown))}")
            if entry.get("status") not in STATUSES:
                problems.append(f"{where}: status must be one of {', '.join(sorted(STATUSES))}")
            if "optional" in entry and entry["optional"] is not True:
                problems.append(f'{where}: "optional" is true or absent')
            if entry.get("optional") or "licence" not in entry:
                continue
            try:
                if not allowed(str(entry["licence"])):
                    problems.append(f"{where}: shipped, but {entry['licence']} is not allowed")
            except LicenceError as err:
                problems.append(f"{where}: {err}")
    return problems


def shipped_approved(register: dict[str, list[dict[str, Any]]]) -> dict[str, str]:
    """Each shipped entry's package name, normalised, with its status."""
    return {
        python_name(register_name(e)): str(e["status"])
        for entries in register.values()
        for e in entries
        if not e.get("optional")
    }


def workspace_members() -> list[Path]:
    root = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    return [ROOT / m for m in root["tool"]["uv"]["workspace"]["members"]]


def requirement_name(requirement: str) -> str:
    match = re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", requirement)
    if match is None:
        raise LicenceError(f"cannot read requirement {requirement!r}")
    return match.group(0)


def direct_dependencies() -> list[tuple[str, str]]:
    """(where, name) for every direct runtime dependency, leaving out the workspace's own
    packages."""
    projects = {
        member.name: tomllib.loads((member / "pyproject.toml").read_text("utf-8"))["project"]
        for member in workspace_members()
    }
    own = {python_name(project["name"]) for project in projects.values()}
    found: list[tuple[str, str]] = []
    for where, project in projects.items():
        found += [
            (where, name)
            for name in map(requirement_name, project.get("dependencies", []))
            if python_name(name) not in own
        ]
    panel = json.loads(PANEL.read_text("utf-8"))
    found += [("admin", name) for name in panel.get("dependencies", {})]
    return found


def check_direct(register: dict[str, list[dict[str, Any]]]) -> list[str]:
    statuses = shipped_approved(register)
    problems: list[str] = []
    for where, name in direct_dependencies():
        status = statuses.get(python_name(name))
        if status is None:
            problems.append(f"{where}: {name} has no shipped entry in the register")
        elif status != "approved":
            problems.append(f"{where}: {name} is not approved in the register ({status})")
    return problems


def locked_packages() -> Iterator[tuple[str, str, bool]]:
    """(name, version, has a marker) for every package the workspace members need at run time,
    from uv.lock, following extras but not development groups."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text("utf-8"))
    packages = {p["name"]: p for p in lock["package"]}
    members = {
        python_name(tomllib.loads((m / "pyproject.toml").read_text("utf-8"))["project"]["name"])
        for m in workspace_members()
    }
    seen: dict[str, bool] = {}
    todo = [(name, False) for name in members]
    while todo:
        name, marked = todo.pop()
        package = packages[name]
        deps = list(package.get("dependencies", []))
        for dep in list(deps):
            for extra in dep.get("extra", []):
                deps += packages[dep["name"]].get("optional-dependencies", {}).get(extra, [])
        for dep in deps:
            dep_marked = marked or "marker" in dep
            if dep["name"] in seen and (not seen[dep["name"]] or dep_marked):
                continue
            seen[dep["name"]] = dep_marked
            todo.append((dep["name"], dep_marked))
    for name, marked in sorted(seen.items()):
        if name not in members:
            yield name, str(packages[name].get("version", "")), marked


def installed_licence(name: str) -> tuple[str, str] | None:
    """The licence an installed package declares, and where it was found; None if unclear."""
    metadata = importlib.metadata.metadata(name)
    expression = metadata.get("License-Expression")
    if expression:
        return expression, "License-Expression"
    text = (metadata.get("License") or "").strip()
    if text in ALIASES:
        return ALIASES[text], "License"
    if text and all(SPDX_ID.match(t) for t in text.split()) and "\n" not in text:
        try:
            allowed(text)
        except LicenceError:
            pass
        else:
            return text, "License"
    classifiers = {
        ALIASES.get(c.rsplit("::", 1)[-1].strip())
        for c in metadata.get_all("Classifier") or []
        if c.startswith("License ::")
    }
    if len(classifiers) == 1 and None not in classifiers:
        return cast(str, classifiers.pop()), "classifier"
    if name in READ_BY_HAND:
        return READ_BY_HAND[name], "READ_BY_HAND"
    return None


def python_packages() -> tuple[list[Package], list[str]]:
    packages: list[Package] = []
    problems: list[str] = []
    for name, version, marked in locked_packages():
        try:
            found = installed_licence(name)
        except importlib.metadata.PackageNotFoundError:
            if not marked:
                problems.append(f"python: {name} is locked but not installed; run uv sync")
            continue
        if found is None:
            problems.append(f"python: {name} {version} states no licence this check can read")
            continue
        packages.append(Package("python", name, version, found[0], found[1]))
    return packages, problems


def panel_packages(listing: dict[str, list[dict[str, Any]]]) -> list[Package]:
    return [
        Package("admin", str(p["name"]), ", ".join(p.get("versions", [])), licence, "pnpm")
        for licence, entries in listing.items()
        for p in entries
    ]


def check_packages(packages: list[Package]) -> list[str]:
    problems: list[str] = []
    for p in packages:
        try:
            if not allowed(p.licence):
                problems.append(f"{p.ecosystem}: {p.name} {p.version}: {p.licence} is not allowed")
        except LicenceError as err:
            problems.append(f"{p.ecosystem}: {p.name} {p.version}: {err}")
    return problems


def report(packages: list[Package]) -> None:
    width = max((len(p.name) for p in packages), default=0)
    for p in sorted(packages, key=lambda p: (p.ecosystem, p.name)):
        print(f"{p.ecosystem:7} {p.name:{width}} {p.licence}  ({p.version}; {p.source})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    parser.add_argument("--report", action="store_true", help="print each package's licence")
    parser.add_argument("--panel", metavar="FILE", help="pnpm licenses list --prod --json output")
    args = parser.parse_args(argv)
    if args.panel is not None:
        text = sys.stdin.read() if args.panel == "-" else Path(args.panel).read_text("utf-8")
        packages = panel_packages(json.loads(text))
        problems = check_packages(packages)
    else:
        register = load_register()
        packages, problems = python_packages()
        problems = check_register(register) + check_direct(register) + problems
        problems += check_packages(packages)
    if args.report:
        report(packages)
    for problem in problems:
        print(f"SEN003 {problem}", file=sys.stderr)
    if not problems:
        print(f"SEN003: {len(packages)} packages checked, every licence allowed")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
