"""Characters: personas with a name, a voice and an endpoint (design 5).

Each character lives in `characters/<id>/` in the data directory, described by a plain JSON
`character.json` (ADR-014). A default character is created when there is none, so the core
answers out of the box.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import unicodedata
from collections.abc import Iterable
from importlib import resources
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from seneschal.api import Voice

log = logging.getLogger(__name__)

FIRST_PORT = 10700
ID_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
# CC BY 4.0, unlike Piper's en_GB-alan voices (see the dependency register).
DEFAULT_VOICE = "en_GB-cori-medium"


class Character(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=ID_PATTERN.pattern)
    name: str = Field(min_length=1, max_length=64)
    port: int = Field(ge=1024, le=65535)
    language: str = Field(default="en", pattern=r"^[A-Za-z]{2,3}([_-][A-Za-z0-9]{2,8})*$")
    voice: Voice = Voice(name=DEFAULT_VOICE)
    pronouns: str = Field(default="", max_length=32)
    description: str = Field(default="", max_length=280)
    accent: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    lore: str = Field(default="", max_length=20000)


class CharacterDraft(BaseModel):
    """A character as the panel edits it: everything but its ID and port, which Seneschal
    chooses and keeps."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    language: str = Field(default="en", pattern=r"^[A-Za-z]{2,3}([_-][A-Za-z0-9]{2,8})*$")
    voice: Voice = Voice(name=DEFAULT_VOICE)
    pronouns: str = Field(default="", max_length=32)
    description: str = Field(default="", max_length=280)
    accent: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    lore: str = Field(default="", max_length=20000)


class CharacterError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def new_id(name: str, taken: Iterable[str]) -> str:
    """A character ID from its name: lower-case ASCII letters, digits and hyphens, unique."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")[:28] or "character"
    if not base[0].isalpha():
        base = f"c-{base}"[:28]
    used = set(taken)
    candidate, n = base, 2
    while candidate in used:
        candidate, n = f"{base}-{n}", n + 1
    return candidate


def free_port(used: Iterable[int], first: int = FIRST_PORT) -> int:
    """The lowest port from `first` that no character uses."""
    taken = set(used)
    port = first
    while port in taken:
        port += 1
    return port


DEFAULT_CHARACTER = Character(id="seneschal", name="Seneschal", port=FIRST_PORT)


class CharacterStore:
    """Reads and writes the characters' directories."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.notices: list[str] = []

    def load(self) -> list[Character]:
        """All valid characters, creating the default one when none exists."""
        self.root.mkdir(parents=True, exist_ok=True)
        found: list[Character] = []
        for path in sorted(self.root.glob("*/character.json")):
            try:
                found.append(Character.model_validate_json(path.read_text(encoding="utf-8")))
            except (ValidationError, OSError) as err:
                note = f"Character {path.parent.name} is invalid and was skipped: {err}"
                self.notices.append(note)
                log.error("%s", note)
        if not found and not any(self.root.iterdir()):
            self.save(DEFAULT_CHARACTER)
            self._install_default_packs(DEFAULT_CHARACTER)
            found.append(DEFAULT_CHARACTER)
        ports = [c.port for c in found]
        clashes = {p for p in ports if ports.count(p) > 1}
        if clashes:
            self.notices.append(f"Characters share ports {sorted(clashes)}; later ones skipped.")
            seen: set[int] = set()
            unique: list[Character] = []
            for c in found:
                if c.port not in seen:
                    unique.append(c)
                    seen.add(c.port)
            found = unique
        return found

    def save(self, character: Character) -> None:
        directory = self.root / character.id
        directory.mkdir(parents=True, exist_ok=True)
        data = character.model_dump(mode="json")
        tmp = directory / "character.json.tmp"
        tmp.write_text(json.dumps(data, indent="\t", ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(directory / "character.json")

    def delete(self, character_id: str) -> None:
        """Remove the character's directory and everything in it."""
        if not ID_PATTERN.fullmatch(character_id):
            raise ValueError(f"not a character ID: {character_id!r}")
        directory = self.root / character_id
        if directory.is_dir() and not directory.is_symlink():
            shutil.rmtree(directory)

    def ids(self) -> list[str]:
        """Every character directory, valid or not."""
        if not self.root.is_dir():
            return []
        return sorted(p.name for p in self.root.iterdir() if p.is_dir())

    def packs(self, character_id: str) -> dict[str, str]:
        """The character's response packs as text, keyed by locale (`packs/<locale>.json`)."""
        directory = self.root / character_id / "packs"
        found: dict[str, str] = {}
        for path in sorted(directory.glob("*.json")):
            try:
                found[path.stem] = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as err:
                note = f"Character {character_id}: pack {path.name} unreadable: {err}"
                self.notices.append(note)
                log.error("%s", note)
        return found

    def save_pack(self, character_id: str, locale: str, text: str) -> None:
        """Write a pack, replacing any for that locale; the caller has checked both."""
        if not ID_PATTERN.fullmatch(character_id):
            raise ValueError(f"not a character ID: {character_id!r}")
        directory = self.root / character_id / "packs"
        directory.mkdir(parents=True, exist_ok=True)
        tmp = directory / f"{locale}.json.tmp"
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(directory / f"{locale}.json")

    def delete_pack(self, character_id: str, locale: str) -> None:
        if not ID_PATTERN.fullmatch(character_id):
            raise ValueError(f"not a character ID: {character_id!r}")
        (self.root / character_id / "packs" / f"{locale}.json").unlink(missing_ok=True)

    @staticmethod
    def shipped_packs() -> dict[str, str]:
        """The default character's packs as Seneschal ships them, keyed by locale."""
        shipped = resources.files("seneschal.core") / "default_character" / "packs"
        return {
            item.name.removesuffix(".json"): item.read_text(encoding="utf-8")
            for item in shipped.iterdir()
            if item.name.endswith(".json")
        }

    def _install_default_packs(self, character: Character) -> None:
        shipped = resources.files("seneschal.core") / "default_character" / "packs"
        target = self.root / character.id / "packs"
        target.mkdir(parents=True, exist_ok=True)
        for item in shipped.iterdir():
            if item.name.endswith(".json"):
                (target / item.name).write_text(item.read_text(encoding="utf-8"), encoding="utf-8")
