"""The sentences each tool is matched by, for the Modules page, and the administrator's own.

The administrator's sentences are files, `sentences/<locale>/*.json` in the data directory, in the
structure modules use. The panel writes one of them, `panel.json`, and shows the others as they are.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

log = logging.getLogger(__name__)

#: The file the panel writes, in each locale's folder, and the name of its source.
PANEL_FILE = "panel.json"
PANEL_SOURCE = "custom panel"
#: What the panel may store for one tool in one locale.
MAX_SENTENCES = 100
MAX_LENGTH = 500


class SentencesError(Exception):
    """A change to the administrator's sentences that was refused; `code` says why."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class SourceSentences:
    """One source's sentences for one tool in one locale."""

    tool: str
    locale: str
    source: str
    sentences: tuple[str, ...]


def _object(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


def _listed(value: object) -> list[object]:
    return cast("list[object]", value) if isinstance(value, list) else []


def by_tool(sources: Mapping[str, Mapping[str, str]]) -> Iterator[SourceSentences]:
    """Every source's sentences, tool by tool. A file that is not as it should be gives what can
    be read of it: the intent module names its problems."""
    for source, locales in sorted(sources.items()):
        for locale, text in sorted(locales.items()):
            try:
                intents = _object(_object(json.loads(text)).get("intents"))
            except ValueError:
                continue
            for tool, intent in intents.items():
                found = [
                    str(sentence)
                    for entry in _listed(_object(intent).get("data"))
                    for sentence in _listed(_object(entry).get("sentences"))
                ]
                if found:
                    yield SourceSentences(tool, locale, source, tuple(found))


class SentenceStore:
    """The administrator's sentence files."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def sources(self) -> dict[str, dict[str, str]]:
        """Each file's text, by source name and then by locale."""
        found: dict[str, dict[str, str]] = {}
        for path in sorted(self.root.glob("*/*.json")):
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as err:
                log.error("custom sentences %s unreadable: %s", path.name, err)
                continue
            found.setdefault(f"custom {path.stem}", {})[path.parent.name] = text
        return found

    def save(self, tool: str, locale: str, sentences: Sequence[str]) -> None:
        """Replace the panel's sentences for a tool; none takes the tool out of its file. The
        rest of the file is kept, but one that is not JSON is not written over."""
        path = self.root / locale / PANEL_FILE
        try:
            data = _object(json.loads(path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            data = {}
        except (OSError, ValueError) as err:
            raise SentencesError(
                "unreadable", f"sentences/{locale}/{PANEL_FILE} cannot be read: {err}"
            ) from err
        intents = _object(data.get("intents"))
        if sentences:
            intents[tool] = {"data": [{"sentences": list(sentences)}]}
        else:
            intents.pop(tool, None)
        data["intents"] = intents
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(data, indent="\t", ensure_ascii=False) + "\n", encoding="utf-8"
        )
        temporary.replace(path)
