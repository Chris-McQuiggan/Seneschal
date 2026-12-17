"""SEN001: reject "lazy" list continuation lines in Markdown.

In CommonMark, a non-blank line directly after a list item joins that item even when it is not
indented. That silently turns an intended paragraph into part of the previous bullet. This check
reports such lines so a blank line (to end the list) or proper indentation (to continue the item)
can be chosen deliberately.

Usage: check_list_continuation.py [FILE ...]. With no files, checks every Markdown file git tracks
or would track.
"""

import re
import subprocess
import sys
from pathlib import Path

LIST_ITEM = re.compile(r"^(\s*)([-*+]|\d{1,9}[.)])(\s+)\S")
FENCE = re.compile(r"^\s*(```|~~~)")
BLOCK_START = re.compile(r"^\s*(#{1,6}\s|>|\||<!--)")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def check(path: Path) -> list[str]:
    findings: list[str] = []
    in_fence = False
    content_indent: int | None = None  # content column of the current list item
    previous_blank = True

    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if FENCE.match(line):
            in_fence = not in_fence
            previous_blank = False
            continue
        if in_fence:
            continue
        if not line.strip():
            previous_blank = True
            continue

        item = LIST_ITEM.match(line)
        if item:
            content_indent = sum(len(group) for group in item.groups())
        elif content_indent is not None and _indent(line) < content_indent:
            if not previous_blank and not BLOCK_START.match(line):
                findings.append(
                    f"{path}:{number}: SEN001 Unindented line directly after a list item joins "
                    f"that item. Indent by {content_indent} to continue the item, or add a blank "
                    "line before it to end the list."
                )
            content_indent = None
        previous_blank = False

    return findings


def _markdown_files() -> list[Path]:
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.md"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()
    return [Path(name) for name in listed if Path(name).is_file()]


def main(argv: list[str]) -> int:
    files = [Path(name) for name in argv] or _markdown_files()
    findings = [finding for path in files for finding in check(path)]
    for finding in findings:
        print(finding)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
