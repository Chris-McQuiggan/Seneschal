"""Characters: personas with a name, a voice and an endpoint (design 5).

Each character lives in `characters/<id>/` in the data directory (ADR-014): `meta.json` (the
schema version of the folder's layout, and optional credits), `character.json`, `lore.md`, an
optional `LICENCE`, `packs/<locale>.json`, an optional `portrait.webp` and with it optional
pictures of states and moods, `portraits/<name>.webp` (ADR-031). Structured data is JSON; prose has
a file of its own (ADR-025). An archive holds the same files.

Seneschal ships the cast of its world (design 5.1): `cast/<id>/` in this package, the same files as
a character's folder, less the port. The default one, Isabeau, is created when there is no
character, so the core answers out of the box; the administrator adds the others from the panel.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import shutil
import unicodedata
import zipfile
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from importlib import resources
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from seneschal.api import Voice

log = logging.getLogger(__name__)

FIRST_PORT = 10700
ID_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
# CC BY 4.0, unlike Piper's en_GB-alan voices (see the dependency register).
DEFAULT_VOICE = "en_GB-cori-medium"


_MODULE_OR_TOOL = r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$"


class Permissions(BaseModel):
    """What a character may not use (design 5.1). Everything not named here is allowed, so a
    skill or tool added later is allowed too until the administrator denies it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Skills (module IDs, `core.skill.maths`) the character may not use at all.
    denied_skills: tuple[Annotated[str, Field(pattern=_MODULE_OR_TOOL)], ...] = Field(
        default=(), max_length=200
    )
    #: Single tools (`core.ha.call_service`) it may not use.
    denied_tools: tuple[Annotated[str, Field(pattern=_MODULE_OR_TOOL)], ...] = Field(
        default=(), max_length=1000
    )

    def allows(self, skill: str, tool: str) -> bool:
        return skill not in self.denied_skills and tool not in self.denied_tools


#: The layout of a character's folder and archive (ADR-024). It says how to read the files, never
#: what they say: a character's own revision is `Meta.version`. A folder or archive without
#: `meta.json` has schema version 1; an older one is migrated as it is read, a newer one refused.
SCHEMA_VERSION = 1
#: The longest LICENCE text, in characters.
LICENCE_MAX = 64 * 1024
#: The longest lore, in characters.
LORE_MAX = 20000


class Meta(BaseModel):
    """Credits for a character, all optional: kept in `meta.json` beside the schema version."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    author: str = Field(default="", max_length=128)
    url: str = Field(default="", max_length=2048, pattern=r"^(https?://\S+)?$")
    #: The character's own revision, as its author numbers it ("1.2"); not the schema version.
    version: str = Field(default="", max_length=32)


class MetaFile(Meta):
    """`meta.json` as stored: the credits and the schema version."""

    schema_version: int = Field(ge=1)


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
    lore: str = Field(default="", max_length=LORE_MAX)
    permissions: Permissions = Permissions()
    #: Kept in `meta.json`, not `character.json`.
    meta: Meta = Meta()
    #: The terms the character is shared under, kept in `LICENCE`; empty for none.
    licence: str = Field(default="", max_length=LICENCE_MAX)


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
    lore: str = Field(default="", max_length=LORE_MAX)
    permissions: Permissions = Permissions()
    #: Kept in `meta.json`, not `character.json`.
    meta: Meta = Meta()
    #: The terms the character is shared under, kept in `LICENCE`; empty for none.
    licence: str = Field(default="", max_length=LICENCE_MAX)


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


#: A character's portrait, in its folder and archive: WebP, at most 1 MiB.
PORTRAIT_FILE = "portrait.webp"
PORTRAIT_MAX = 1024**2
#: Its pictures of what the assistant is doing (`seneschal_surface.STATES`) and of moods, which
#: are the cues of its lines, each `<name>.webp` in this folder; and the most it has of them.
PORTRAITS_FOLDER = "portraits"
PORTRAIT_NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}")
PORTRAITS_MAX = 16
#: The shipped character created when there is none.
DEFAULT_ID = "isabeau"


def portrait_file(name: str | None) -> str:
    """The file of a character's portrait, or of its picture of a state or a mood."""
    return PORTRAIT_FILE if name is None else f"{PORTRAITS_FOLDER}/{name}.webp"


def portrait_problem(data: bytes, name: str | None = None) -> str | None:
    """Why `data` is not a picture Seneschal keeps, or None."""
    if len(data) > PORTRAIT_MAX:
        return f"{portrait_file(name)} is larger than {PORTRAIT_MAX // 1024} KiB."
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return f"{portrait_file(name)} is not a WebP image."
    return None


@dataclass(frozen=True)
class Shipped:
    """A character Seneschal ships, as its archive would hold it."""

    character: ArchivedCharacter
    packs: dict[str, str]
    portrait: bytes | None
    portraits: dict[str, bytes]


@cache
def shipped_cast() -> dict[str, Shipped]:
    """The shipped characters, by ID, read from `cast/` in this package."""
    root = resources.files("seneschal.core") / "cast"
    found: dict[str, Shipped] = {}
    for folder in sorted(root.iterdir(), key=lambda f: f.name):
        if not folder.is_dir() or folder.name.startswith(("_", ".")):
            continue
        meta = read_meta((folder / "meta.json").read_text(encoding="utf-8"))
        prose = {
            field: (folder / name).read_text(encoding="utf-8")
            for field, name in PROSE_FILES.items()
            if (folder / name).is_file()
        }
        text = (folder / "character.json").read_text(encoding="utf-8")
        character = combine(ArchivedCharacter, text, meta, prose)
        packs = {
            item.name.removesuffix(".json"): item.read_text(encoding="utf-8")
            for item in (folder / "packs").iterdir()
            if item.name.endswith(".json")
        }
        picture, pictures = folder / PORTRAIT_FILE, folder / PORTRAITS_FOLDER
        found[character.id] = Shipped(
            character,
            packs,
            picture.read_bytes() if picture.is_file() else None,
            {
                item.name.removesuffix(".webp"): item.read_bytes()
                for item in (pictures.iterdir() if pictures.is_dir() else ())
            },
        )
    return found


def default_character() -> Character:
    shipped = shipped_cast()[DEFAULT_ID].character
    return Character(**shipped.model_dump(), port=FIRST_PORT)


class CharacterStore:
    """Reads and writes the characters' directories."""

    def __init__(self, root: Path) -> None:
        self.root = root
        #: Each picture's tag, by its file, with the file's size and time it was for.
        self._portrait_tags: dict[Path, tuple[tuple[int, int], str]] = {}
        self.notices: list[str] = []

    def load(self) -> list[Character]:
        """All valid characters, creating the default one when none exists."""
        self.root.mkdir(parents=True, exist_ok=True)
        found: list[Character] = []
        for path in sorted(self.root.glob("*/character.json")):
            try:
                found.append(self._read(path.parent))
            except (ValueError, OSError) as err:  # ValidationError and JSON errors included
                note = f"Character {path.parent.name} is invalid and was skipped: {err}"
                self.notices.append(note)
                log.error("%s", note)
        if not found and not any(self.root.iterdir()):
            character = default_character()
            self.save(character)
            self.install_shipped_files(character.id, shipped_cast()[DEFAULT_ID])
            found.append(character)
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

    @staticmethod
    def _read(directory: Path) -> Character:
        meta_path = directory / "meta.json"
        meta = (
            read_meta(meta_path.read_text(encoding="utf-8"))
            if meta_path.exists()
            else MetaFile(schema_version=1)
        )
        prose = {
            field: path.read_text(encoding="utf-8")
            for field, name in PROSE_FILES.items()
            if (path := directory / name).exists()
        }
        text = (directory / "character.json").read_text(encoding="utf-8")
        return combine(Character, text, meta, prose)

    def save(self, character: Character) -> None:
        directory = self.root / character.id
        directory.mkdir(parents=True, exist_ok=True)
        files = character_files(character.model_dump(mode="json"))
        for name, text in files.items():
            tmp = directory / f"{name}.tmp"
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(directory / name)
        for name in PROSE_FILES.values():
            if name not in files:
                (directory / name).unlink(missing_ok=True)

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
        return dict(shipped_cast()[DEFAULT_ID].packs)

    def install_shipped_files(self, character_id: str, shipped: Shipped) -> None:
        """A shipped character's packs and pictures, into a character's folder."""
        for locale, text in shipped.packs.items():
            self.save_pack(character_id, locale, text)
        if shipped.portrait is not None:
            self.save_portraits(character_id, shipped.portrait, shipped.portraits)

    # A character's pictures. Where a method takes a name, that is a state's or a mood's (ADR-031);
    # without one it is about the portrait.

    def _picture(self, character_id: str, name: str | None) -> Path:
        if not ID_PATTERN.fullmatch(character_id):
            raise ValueError(f"not a character ID: {character_id!r}")
        if name is not None and not PORTRAIT_NAME.fullmatch(name):
            raise ValueError(f"not a picture's name: {name!r}")
        return self.root / character_id / portrait_file(name)

    def portrait(self, character_id: str, name: str | None = None) -> bytes | None:
        try:
            path = self._picture(character_id, name)
            return path.read_bytes() if path.is_file() else None
        except ValueError:
            return None
        except OSError as err:
            log.error("character %s: %s unreadable: %s", character_id, portrait_file(name), err)
            return None

    def portrait_names(self, character_id: str) -> tuple[str, ...]:
        """The states and moods the character has pictures of. It has none without a portrait,
        which is shown wherever there is no other."""
        portrait = self._picture(character_id, None)
        if not portrait.is_file():
            return ()
        found = (p.stem for p in (portrait.parent / PORTRAITS_FOLDER).glob("*.webp"))
        return tuple(sorted(n for n in found if PORTRAIT_NAME.fullmatch(n))[:PORTRAITS_MAX])

    def portrait_tag(self, character_id: str, name: str | None = None) -> str | None:
        """A short hash of a picture, which changes when it does; None without one. The file is
        read only when its size or time changes."""
        path = self._picture(character_id, name)
        try:
            stat = path.stat()
        except OSError:
            self._portrait_tags.pop(path, None)
            return None
        key = (stat.st_size, stat.st_mtime_ns)
        cached = self._portrait_tags.get(path)
        if cached is None or cached[0] != key:
            data = self.portrait(character_id, name)
            if data is None:
                return None
            cached = (key, hashlib.sha256(data).hexdigest()[:16])
            self._portrait_tags[path] = cached
        return cached[1]

    def save_portrait(self, character_id: str, data: bytes | None, name: str | None = None) -> None:
        """Write a picture, or remove it with None; the caller has checked it. The portrait takes
        the others with it, which are nothing without one."""
        path = self._picture(character_id, name)
        if data is None:
            path.unlink(missing_ok=True)
            if name is None:
                shutil.rmtree(path.parent / PORTRAITS_FOLDER, ignore_errors=True)
            return
        path.parent.mkdir(exist_ok=True)
        tmp = path.with_name(f"{path.name}.tmp")
        tmp.write_bytes(data)
        tmp.replace(path)

    def portraits(self, character_id: str) -> tuple[bytes | None, dict[str, bytes]]:
        """The character's portrait and its other pictures, by name."""
        found = {n: self.portrait(character_id, n) for n in self.portrait_names(character_id)}
        others = {name: data for name, data in found.items() if data is not None}
        return self.portrait(character_id), others

    def save_portraits(
        self, character_id: str, portrait: bytes | None, portraits: Mapping[str, bytes]
    ) -> None:
        """Make these all the pictures the character has."""
        self.save_portrait(character_id, portrait)
        for name in set(self.portrait_names(character_id)) - portraits.keys():
            self.save_portrait(character_id, None, name)
        for name, data in portraits.items():
            self.save_portrait(character_id, data, name)


#: Character archives (design 5.1, ADR-024): a zip of the character's folder, less its port,
#: which belongs to the install, and the files Seneschal makes for itself there (the fallback
#: audio). The voice is named, not included.
ARCHIVE_MAX_FILES = 100
ARCHIVE_MAX_FILE = 1024**2
ARCHIVE_MAX_TOTAL = 20 * 1024**2
#: The outcomes of the administrator's own small talk (`core.skill.chat`).
OWN_SMALL_TALK = "core.chat.own."
_ARCHIVE_PACK = re.compile(r"^packs/([a-z]{2,3}(?:-[A-Z]{2})?)\.json$")
_ARCHIVE_PORTRAIT = re.compile(rf"^{PORTRAITS_FOLDER}/({PORTRAIT_NAME.pattern})\.webp$")
#: Prose fields, each kept in a file of its own (ADR-025), and their longest text.
PROSE_FILES = {"lore": "lore.md", "licence": "LICENCE"}
_PROSE_MAX = {"lore": LORE_MAX, "licence": LICENCE_MAX}
_ALWAYS = frozenset({"lore.md"})
_ARCHIVE_FILES = frozenset({"meta.json", "character.json", *PROSE_FILES.values(), PORTRAIT_FILE})
#: The fields kept in files of their own rather than in `character.json`.
_SPLIT = {"meta": "meta.json", **PROSE_FILES}


def character_files(data: Mapping[str, object]) -> dict[str, str]:
    """A dumped character as its folder's files (without packs): `meta.json`, `character.json`
    and `lore.md`, always, and `LICENCE` when it has one."""
    meta = Meta.model_validate(data.get("meta", {}))
    files = {
        "meta.json": _json(
            {"schema_version": SCHEMA_VERSION, **meta.model_dump(exclude_defaults=True)}
        ),
        "character.json": _json({k: v for k, v in data.items() if k not in _SPLIT}),
    }
    for field, name in PROSE_FILES.items():
        text = data.get(field, "")
        if isinstance(text, str) and (text or name in _ALWAYS):
            files[name] = text if not text or text.endswith("\n") else f"{text}\n"
    return files


def read_meta(text: str) -> MetaFile:
    """`meta.json`; raises ValueError for a schema this Seneschal does not know yet."""
    meta = MetaFile.model_validate_json(text)
    if meta.schema_version > SCHEMA_VERSION:
        raise ValueError(
            f"schema version {meta.schema_version} needs a newer Seneschal "
            f"(this one reads up to {SCHEMA_VERSION})"
        )
    return meta


def combine[M: BaseModel](
    model: type[M], character: str, meta: Meta, prose: Mapping[str, str]
) -> M:
    """A character from its files: `character.json`'s text, `meta.json`, and the prose files'
    texts by field (`lore`, `licence`). Schema version 1 needs no migration; a later version
    migrates older files here. Raises ValueError (a ValidationError among them)."""
    data = json.loads(character)
    if not isinstance(data, dict):
        raise ValueError("it is not a JSON object")
    fields = cast(dict[str, object], data)
    stray = sorted(_SPLIT.keys() & fields.keys())
    if stray:
        raise ValueError("; ".join(f"{field} belongs in {_SPLIT[field]}" for field in stray))
    credits = Meta.model_validate(meta.model_dump(include=set(Meta.model_fields)))
    texts = {field: prose.get(field, "").rstrip("\n") for field in PROSE_FILES}
    return model.model_validate({**fields, "meta": credits, **texts})


class ArchivedCharacter(CharacterDraft):
    """A character as an archive carries it: its ID, to recognise it, but not its port."""

    id: str = Field(pattern=ID_PATTERN.pattern)


class Archive(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    character: ArchivedCharacter
    packs: dict[str, str]
    portrait: bytes | None = None
    portraits: dict[str, bytes] = Field(default_factory=dict[str, bytes])


class ArchiveSummary(BaseModel):
    """What an archive would import, for the panel to show before anything changes."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    character: ArchivedCharacter
    packs: list[str]
    #: Whether the archive holds a portrait, and the states and moods it holds pictures of.
    portrait: bool = False
    portraits: list[str] = Field(default_factory=list[str])
    #: Problems that stop the import, such as a pack that would not load.
    problems: list[str]
    #: Whether a speech server offers the voice; None when the servers do not list voices.
    voice_offered: bool | None
    #: The existing character with the archive's ID, which the import could replace.
    clash: str | None
    #: The name the character would get as a new character, if its own is taken.
    copy_name: str


def copy_name(name: str, taken: Iterable[str]) -> str:
    """`name`, or `name 2`, `name 3`… when another character has it, in any case."""
    names = {t.casefold() for t in taken}
    if name.casefold() not in names:
        return name
    n = 2
    while (candidate := f"{name[: 64 - len(str(n)) - 1]} {n}").casefold() in names:
        n += 1
    return candidate


def without_own_small_talk(text: str) -> str:
    """A pack less its lines for the administrator's own small talk: the entries they answer
    are settings, which a character's archive does not hold."""
    try:
        pack: object = json.loads(text)
    except ValueError:
        return text
    if not isinstance(pack, dict):
        return text
    lines = cast("dict[str, object]", pack)
    kept = {k: v for k, v in lines.items() if not k.startswith(OWN_SMALL_TALK)}
    return text if len(kept) == len(lines) else _json(kept)


def write_archive(
    character: Character,
    packs: Mapping[str, str],
    portrait: bytes | None = None,
    portraits: Mapping[str, bytes] = MappingProxyType({}),
) -> bytes:
    """The character's folder, less its port, with its packs and pictures, as a zip archive."""
    out = io.BytesIO()
    files = character_files(character.model_dump(mode="json", exclude={"port"}))
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, text in files.items():
            archive.writestr(name, text)
        for locale, text in sorted(packs.items()):
            archive.writestr(f"packs/{locale}.json", without_own_small_talk(text))
        if portrait is not None:
            for name, data in ((None, portrait), *sorted(portraits.items())):
                archive.writestr(portrait_file(name), data, compress_type=zipfile.ZIP_STORED)
    return out.getvalue()


def _json(data: object) -> str:
    return json.dumps(data, indent="\t", ensure_ascii=False) + "\n"


def read_archive(data: bytes) -> Archive:
    """The character and packs in an archive; raises CharacterError("invalid_archive") saying
    what is wrong. Reads only the files it knows, within size limits, and writes nothing."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as err:
        raise _bad("This is not a character archive (a zip file).") from err
    with archive:
        entries = [i for i in archive.infolist() if not i.is_dir()]
        if len(entries) > ARCHIVE_MAX_FILES:
            raise _bad(f"The archive holds more than {ARCHIVE_MAX_FILES} files.")
        names = {i.filename for i in entries}
        pictures = {n: m.group(1) for n in names if (m := _ARCHIVE_PORTRAIT.match(n))}
        unknown = sorted(
            n
            for n in names - pictures.keys()
            if n not in _ARCHIVE_FILES and not _ARCHIVE_PACK.match(n)
        )
        if unknown:
            raise _bad(f"The archive holds files a character does not have: {', '.join(unknown)}.")
        if len(pictures) > PORTRAITS_MAX:
            raise _bad(f"The archive holds more than {PORTRAITS_MAX} pictures of states and moods.")
        if pictures and PORTRAIT_FILE not in names:
            raise _bad(f"The archive holds pictures of states and moods but no {PORTRAIT_FILE}.")
        if sum(i.file_size for i in entries) > ARCHIVE_MAX_TOTAL:
            raise _bad("The archive is too large.")
        images = pictures.keys() | {PORTRAIT_FILE}
        texts = {i.filename: _read(archive, i) for i in entries if i.filename not in images}
        found = {
            pictures.get(i.filename): _read_bytes(archive, i)
            for i in entries
            if i.filename in images
        }
    for name, picture in found.items():
        if problem := portrait_problem(picture, name):
            raise _bad(problem)
    character_text = texts.get("character.json")
    if character_text is None:
        raise _bad("This isn't a character archive: it has no character.json.")
    meta = MetaFile(schema_version=1)
    if (meta_text := texts.get("meta.json")) is not None:
        meta = _valid("meta.json", lambda: read_meta(meta_text))
    prose: dict[str, str] = {}
    for field, name in PROSE_FILES.items():
        text = texts.get(name, "")
        if len(text.rstrip("\n")) > _PROSE_MAX[field]:
            raise _bad(f"{name} is longer than {_PROSE_MAX[field]} characters.")
        prose[field] = text
    character = _valid(
        "character.json", lambda: combine(ArchivedCharacter, character_text, meta, prose)
    )
    packs = {m.group(1): text for name, text in texts.items() if (m := _ARCHIVE_PACK.match(name))}
    return Archive(
        character=character,
        packs=packs,
        portrait=found.get(None),
        portraits={name: data for name, data in found.items() if name is not None},
    )


def _read_bytes(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    with archive.open(info) as f:
        raw = f.read(ARCHIVE_MAX_FILE + 1)  # the size in the header may lie
    if len(raw) > ARCHIVE_MAX_FILE:
        raise _bad(f"{info.filename} is too large.")
    return raw


def _read(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> str:
    raw = _read_bytes(archive, info)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as err:
        raise _bad(f"{info.filename} is not UTF-8 text.") from err


def _valid[T](name: str, make: Callable[[], T]) -> T:
    try:
        return make()
    except ValidationError as err:
        first = err.errors()[0]
        where = ".".join(str(p) for p in first["loc"]) or "it"
        raise _bad(f"{name} is not valid: {where}: {first['msg']}.") from err
    except ValueError as err:
        raise _bad(f"{name}: {err}.") from err


def _bad(message: str) -> CharacterError:
    return CharacterError("invalid_archive", message)
