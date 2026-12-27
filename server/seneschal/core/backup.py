"""Backups the administrator downloads, and restoring one (ADR-017 point 7, design 3.5).

A backup is a zip archive: `manifest.json`, a snapshot of the database, and the characters, the
administrator's sentences, the world and any wake-word models, as files. In the snapshot the data
key is wrapped by a key derived from the backup passphrase (Argon2id) instead of this install's key
file, so every secret, sealed with the data key, opens only with the passphrase. Voice data (voice
profiles, match scores) is deleted from the snapshot and the file vacuumed so that nothing of it
remains; so are sessions and the setup code, which belong to this install's running state, and debug
capture, whose time is short.

A restore is validated, the data key rewrapped by this install's key file, and staged in
`restore-pending/`. The next start swaps it in before the database opens, keeping the data it
replaces in `restore-undo/`; staging that copy again undoes the restore.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import secrets as random
import shutil
import sqlite3
import zipfile
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import Literal

from argon2.low_level import Type, hash_secret_raw
from cryptography.exceptions import InvalidTag
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from seneschal.core.capture import CAPTURE_TABLE
from seneschal.core.feedback import FEEDBACK_TABLE
from seneschal.core.storage import empty_tables
from seneschal.core.vault import KEY_BYTES, open_sealed, seal

log = logging.getLogger(__name__)

BACKUP_VERSION = 1
MANIFEST = "manifest.json"
DATABASE = "seneschal.db"
#: Directories of the data directory a backup holds, as files.
FOLDERS = ("characters", "sentences", "world", "wakewords")
PENDING = "restore-pending"
UNDO = "restore-undo"
#: Written last when staging, so a half-staged restore is never swapped in.
READY = "ready"
#: In the undo copy while a restore is being swapped in, and once all it replaces is there.
SWAPPING = "swapping"
MOVED_OUT = "moved-out"
#: What a restore replaces.
_REPLACED = (DATABASE, f"{DATABASE}-wal", f"{DATABASE}-shm", *FOLDERS)
PASSPHRASE_MIN = 10
PASSPHRASE_MAX = 1024
#: The most an archive may hold, uncompressed, and how many files.
MAX_SIZE = 1024**3
MAX_FILES = 10_000

_DATA_KEY = "data"
_DATA_KEY_AAD = b"seneschal data key"
_BACKUP_KEY_AAD = b"seneschal backup data key"
#: Deleted from every snapshot: this install's running state, match scores, debug capture
#: and feedback.
_LEFT_OUT = ("match_scores", "sessions", "setup_code", CAPTURE_TABLE, FEEDBACK_TABLE)
#: Voice data, deleted unless the administrator includes it for that backup (design 3.5).
VOICE_TABLES = ("voice_profiles",)


class RestoreUnfinished(Exception):
    """A restore stopped with the data in neither state; the next start goes on with it."""


class BackupError(Exception):
    """A backup that cannot be made, or an archive that cannot be restored."""


class Kdf(BaseModel):
    """How the passphrase becomes the key that wraps the data key (RFC 9106's second
    recommended Argon2id parameters, which a Pi 4 derives in about a second)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: Literal["argon2id"] = "argon2id"
    salt: str
    time_cost: int = Field(default=3, ge=1, le=10)
    memory_kib: int = Field(default=64 * 1024, ge=8 * 1024, le=1024 * 1024)
    parallelism: int = Field(default=4, ge=1, le=16)


class BackupManifest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["seneschal-backup"] = "seneschal-backup"
    version: int
    created_ms: int
    #: The core that made it, and its database schema.
    core_version: str
    schema_version: int
    #: Whether voice data (voice profiles) is included. It is sealed with the data key, which
    #: the passphrase wraps, so it is encrypted under the passphrase.
    voice: bool = False
    kdf: Kdf


def derive(passphrase: str, kdf: Kdf) -> bytes:
    return hash_secret_raw(
        passphrase.encode("utf-8"),
        base64.b64decode(kdf.salt),
        time_cost=kdf.time_cost,
        memory_cost=kdf.memory_kib,
        parallelism=kdf.parallelism,
        hash_len=KEY_BYTES,
        type=Type.ID,
    )


def check_passphrase(passphrase: str) -> None:
    if not PASSPHRASE_MIN <= len(passphrase) <= PASSPHRASE_MAX:
        raise BackupError(
            f"The passphrase must be {PASSPHRASE_MIN} to {PASSPHRASE_MAX} characters long."
        )


def make_backup(
    snapshot: Path,
    data_dir: Path,
    data_key: bytes,
    passphrase: str,
    *,
    created_ms: int,
    core_version: str,
    voice: bool = False,
) -> bytes:
    """The archive, from a snapshot of the database that this function may change. Blocking."""
    check_passphrase(passphrase)
    kdf = Kdf(salt=base64.b64encode(random.token_bytes(16)).decode("ascii"))
    wrapped = seal(derive(passphrase, kdf), data_key, _BACKUP_KEY_AAD)
    conn = sqlite3.connect(snapshot, isolation_level=None)
    try:
        schema = int(conn.execute("PRAGMA user_version").fetchone()[0])
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("BEGIN")
        for table in _LEFT_OUT if voice else (*_LEFT_OUT, *VOICE_TABLES):
            conn.execute(f"DELETE FROM {table}")
        conn.execute("UPDATE keys SET wrapped = ? WHERE name = ?", (wrapped, _DATA_KEY))
        conn.execute("COMMIT")
        conn.execute("VACUUM")
    finally:
        conn.close()
    manifest = BackupManifest(
        version=BACKUP_VERSION,
        created_ms=created_ms,
        core_version=core_version,
        schema_version=schema,
        voice=voice,
        kdf=kdf,
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(MANIFEST, manifest.model_dump_json(indent=2) + "\n")
        archive.write(snapshot, DATABASE)
        for folder in FOLDERS:
            root = data_dir / folder
            if not root.is_dir():
                continue
            for path in sorted(root.rglob("*")):
                if path.is_file() and not path.is_symlink():
                    archive.write(path, path.relative_to(data_dir).as_posix())
    return out.getvalue()


def read_manifest(archive: zipfile.ZipFile) -> BackupManifest:
    try:
        raw = archive.read(MANIFEST)
    except KeyError as err:
        raise BackupError("This is not a Seneschal backup: it has no manifest.json.") from err
    try:
        version = json.loads(raw).get("version")
    except (ValueError, AttributeError):
        version = None
    if isinstance(version, int) and version > BACKUP_VERSION:
        raise BackupError(f"The backup is from a newer Seneschal (backup version {version}).")
    try:
        return BackupManifest.model_validate_json(raw)
    except ValidationError as err:
        raise BackupError("This is not a Seneschal backup: its manifest is not valid.") from err


def _members(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    infos = archive.infolist()
    if len(infos) > MAX_FILES:
        raise BackupError("The backup holds too many files.")
    if sum(i.file_size for i in infos) > MAX_SIZE:
        raise BackupError("The backup is too large.")
    for info in infos:
        path = PurePosixPath(info.filename)
        if (
            path.is_absolute()
            or ".." in path.parts
            or "\\" in info.filename
            or not (
                info.filename in {MANIFEST, DATABASE}
                or (path.parts[0] in FOLDERS and (len(path.parts) > 1 or info.is_dir()))
            )
        ):
            raise BackupError(f"The backup holds an unexpected file: {info.filename}.")
    if DATABASE not in archive.namelist():
        raise BackupError("The backup holds no database.")
    return infos


def stage_restore(
    raw: bytes, passphrase: str, data_dir: Path, wrapping_key: bytes, schema_version: int
) -> BackupManifest:
    """Validate a backup and stage it for the next start, with its data key wrapped by this
    install's key. Raises BackupError, naming the problem, and then stages nothing. Blocking."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as err:
        raise BackupError("This is not a Seneschal backup: it is not a zip archive.") from err
    with archive:
        manifest = read_manifest(archive)
        infos = _members(archive)
        if manifest.schema_version > schema_version:
            raise BackupError(
                f"The backup's database is from a newer Seneschal (schema "
                f"{manifest.schema_version}; this core knows {schema_version})."
            )
        key = derive(passphrase, manifest.kdf)
        pending = data_dir / PENDING
        shutil.rmtree(pending, ignore_errors=True)
        pending.mkdir(parents=True)
        try:
            for info in infos:
                if info.is_dir() or info.filename == MANIFEST:
                    continue
                target = pending / info.filename
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source, target.open("wb") as dest:
                    shutil.copyfileobj(source, dest)
            _rewrap(pending / DATABASE, key, wrapping_key)
            (pending / MANIFEST).write_bytes(archive.read(MANIFEST))
            (pending / READY).write_text("ready\n", encoding="ascii")
        except BaseException:
            shutil.rmtree(pending, ignore_errors=True)
            raise
    return manifest


def _rewrap(database: Path, backup_key: bytes, wrapping_key: bytes) -> None:
    try:
        conn = sqlite3.connect(database, isolation_level=None)
    except sqlite3.Error as err:
        raise BackupError("The backup's database cannot be opened.") from err
    try:
        try:
            healthy = conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            rows = conn.execute("SELECT wrapped FROM keys WHERE name = ?", (_DATA_KEY,)).fetchall()
        except sqlite3.Error as err:
            raise BackupError("The backup's database is damaged.") from err
        if not healthy:
            raise BackupError("The backup's database is damaged.")
        # Seneschal's schema has no triggers or views; one in a backup would run on later writes.
        extra = conn.execute(
            "SELECT count(*) FROM sqlite_master WHERE type IN ('trigger', 'view')"
        ).fetchone()[0]
        if extra:
            raise BackupError(
                "The backup's database holds triggers or views Seneschal never makes."
            )
        if not rows or not isinstance(rows[0][0], bytes):
            raise BackupError("The backup's database holds no data key.")
        try:
            data_key = open_sealed(backup_key, rows[0][0], _BACKUP_KEY_AAD)
        except InvalidTag as err:
            raise BackupError("The passphrase does not open this backup.") from err
        conn.execute(
            "UPDATE keys SET wrapped = ? WHERE name = ?",
            (seal(wrapping_key, data_key, _DATA_KEY_AAD), _DATA_KEY),
        )
    finally:
        conn.close()


def pending_restore(data_dir: Path) -> BackupManifest | None:
    """The staged restore, if one is ready."""
    return _staged(data_dir / PENDING)


def undo_available(data_dir: Path) -> BackupManifest | None:
    """What the last restore replaced, if it is kept: its manifest describes the restore."""
    return _staged(data_dir / UNDO)


def _staged(folder: Path) -> BackupManifest | None:
    if not (folder / READY).exists():
        return None
    try:
        return BackupManifest.model_validate_json((folder / MANIFEST).read_bytes())
    except (OSError, ValidationError):
        return None


def cancel_restore(data_dir: Path) -> None:
    shutil.rmtree(data_dir / PENDING, ignore_errors=True)


def stage_undo(data_dir: Path) -> bool:
    """Stage what the last restore replaced, so that the next start brings it back."""
    undo = data_dir / UNDO
    if _staged(undo) is None:
        return False
    cancel_restore(data_dir)
    undo.rename(data_dir / PENDING)
    return True


def apply_pending(data_dir: Path) -> BackupManifest | None:
    """At start, before the database opens: swap a staged restore in, keeping what it replaces
    in `restore-undo/`. Returns the manifest of what was restored.

    A swap that was cut short, by a crash or a power cut, is finished at the next start. Its
    markers in `restore-undo/` say how far it got, and each step can be run again. Raises
    OSError when nothing was changed, and RestoreUnfinished when the core must not run on what
    is there."""
    pending, undo = data_dir / PENDING, data_dir / UNDO
    manifest = _staged(pending)
    if manifest is None and (undo / SWAPPING).exists():
        # Cut short while tidying up: everything was in place.
        manifest = _staged(undo)
        shutil.rmtree(pending, ignore_errors=True)
        (undo / MOVED_OUT).unlink(missing_ok=True)
        (undo / SWAPPING).unlink()
        return manifest
    if manifest is None:
        if pending.exists():
            log.warning("an incomplete restore was found and removed")
            shutil.rmtree(pending, ignore_errors=True)
        return None
    if not (undo / SWAPPING).exists():
        if undo.exists():
            shutil.rmtree(undo)
        undo.mkdir()
        (undo / SWAPPING).touch()
    if not (undo / MOVED_OUT).exists():
        try:
            _move(_REPLACED, data_dir, undo)
            (undo / MOVED_OUT).touch()
        except OSError:
            _put_back(data_dir, undo)
            raise
    if (undo / DATABASE).exists():
        # The undo copy is kept until the next restore, far longer than debug capture may be.
        # Before the swap is finished, so that a crash here is made good at the next start.
        try:
            empty_tables(undo / DATABASE, (CAPTURE_TABLE, FEEDBACK_TABLE))
        except sqlite3.Error:
            log.warning(
                "debug capture and feedback could not be removed from the data a restore replaced"
            )
    try:
        # What an undo brings back may have a write-ahead log, if the core did not stop cleanly:
        # its last changes are only there.
        _move([DATABASE, f"{DATABASE}-wal", *FOLDERS], pending, data_dir)
        # The undo copy describes the restore that it undoes.
        shutil.copyfile(pending / MANIFEST, undo / MANIFEST)
        (undo / READY).write_text("ready\n", encoding="ascii")
        # Everything is in place. From here the staged copy must never be applied again.
        (pending / READY).unlink()
        shutil.rmtree(pending, ignore_errors=True)
        (undo / MOVED_OUT).unlink()
        (undo / SWAPPING).unlink()
    except OSError as err:
        raise RestoreUnfinished(
            f"A restore could not be finished: {err}. The core stops rather than run on half "
            "of it, and tries again when it next starts."
        ) from err
    log.info("a backup was restored; the data it replaced is kept in %s", UNDO)
    return manifest


def _move(names: Sequence[str], source: Path, target: Path) -> None:
    for name in names:
        if (source / name).exists():
            (source / name).rename(target / name)


def _put_back(data_dir: Path, undo: Path) -> None:
    try:
        _move(_REPLACED, undo, data_dir)
        shutil.rmtree(undo)
    except OSError as err:
        raise RestoreUnfinished(
            f"A restore could not be started, nor what it had moved put back: {err}. The core "
            "stops rather than run without its data, and tries again when it next starts."
        ) from err
