"""SEN002: every JSON file must be strict JSON (RFC 8259) with no duplicate keys.

Python's json module accepts duplicate keys silently (the last one wins), which would hide an
edit made to the wrong copy of an entry. This check reports parse errors and duplicate keys.

Usage: check_json.py [FILE ...]. With no files, checks every JSON file git tracks or would track.
"""

import json
import subprocess
import sys
from pathlib import Path
from typing import Any


class DuplicateKeyError(ValueError):
    pass


def _reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateKeyError(f"duplicate key {key!r}")
        result[key] = value
    return result


def _reject_constant(name: str) -> None:
    raise ValueError(f"{name} is not valid JSON")


def check(path: Path) -> list[str]:
    try:
        json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_reject_duplicates,
            parse_constant=_reject_constant,
        )
    except (ValueError, UnicodeDecodeError) as error:
        return [f"{path}: SEN002 {error}"]
    return []


def _json_files() -> list[Path]:
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.json"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()
    return [Path(name) for name in listed if Path(name).is_file()]


def main(argv: list[str]) -> int:
    paths = [Path(arg) for arg in argv] or _json_files()
    findings = [finding for path in paths for finding in check(path)]
    for finding in findings:
        print(finding)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
