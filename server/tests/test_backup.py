from __future__ import annotations

import io
import json
import shutil
import sqlite3
import tempfile
import zipfile
from pathlib import Path
from typing import Any

import aiohttp
import pytest

from seneschal.core import app as core_app
from seneschal.core import backup
from seneschal.core.app import Core
from seneschal.core.backup import BackupError
from seneschal.core.capture import CAPTURE_TABLE
from seneschal.core.config import HA_TOKEN_SECRET
from seneschal.core.people import IDENTITY_SETTINGS, IdentitySettings
from seneschal.core.schema import MIGRATIONS
from seneschal.core.settings import SettingsStore
from seneschal.core.storage import Database
from seneschal.core.vault import Secrets, read_wrapping_key
from tests.fakes.home_assistant import FakeHomeAssistant
from tests.test_admin_api import TOKEN, Api, make_config

PASSPHRASE = "correct horse battery"
VOICE = b"VOICE-PROFILE-BYTES" * 64


async def install(
    root: Path, threshold: float, voice: bool = True
) -> tuple[Database, Secrets, Path]:
    data = root / "data"
    key = root / "keys" / "seneschal.key"
    db = Database(data / "seneschal.db", MIGRATIONS)
    await db.open()
    secrets = Secrets(db)
    await secrets.unlock(key)
    await secrets.set(HA_TOKEN_SECRET, f"token-{threshold}", "test")
    await SettingsStore(db).set(IDENTITY_SETTINGS, IdentitySettings(threshold=threshold), "test")
    if voice:
        await db.execute(
            "INSERT INTO people (id, name, created_ms) VALUES ('p000000000001', 'Ada', 1)"
        )
        await db.execute(
            "INSERT INTO voice_profiles VALUES ('p000000000001', 'm', 3, ?, 1)", (VOICE,)
        )
    (data / "characters" / "alpha").mkdir(parents=True)
    (data / "sentences" / "en").mkdir(parents=True)
    (data / "sentences" / "en" / "panel.json").write_text("{}")
    (data / "characters" / "alpha" / "character.json").write_text(f'{{"t": {threshold}}}')
    return db, secrets, key


async def make(root: Path, threshold: float) -> bytes:
    db, secrets, _ = await install(root, threshold)
    snapshot = root / "snap.db"
    await db.copy_to(snapshot)
    raw = backup.make_backup(
        snapshot,
        root / "data",
        secrets.data_key(),
        PASSPHRASE,
        created_ms=1_800_000_000_000,
        core_version="0.0.0",
    )
    await db.close()
    return raw


async def opened(root: Path, key: Path) -> tuple[Database, Secrets]:
    db = Database(root / "data" / "seneschal.db", MIGRATIONS)
    await db.open()
    secrets = Secrets(db)
    await secrets.unlock(key)
    return db, secrets


def schema() -> int:
    return len(MIGRATIONS)


async def test_backup_leaves_out_voice_data_and_wraps_the_key(tmp_path: Path) -> None:
    raw = await make(tmp_path, 0.5)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        names = archive.namelist()
        manifest = json.loads(archive.read(backup.MANIFEST))
        database = archive.read(backup.DATABASE)
    assert names[:2] == [backup.MANIFEST, backup.DATABASE]
    assert {"characters/alpha/character.json", "sentences/en/panel.json"} <= set(names)
    assert manifest["voice"] is False
    assert manifest["kdf"]["name"] == "argon2id"
    assert b"VOICE-PROFILE-BYTES" not in database
    copy = tmp_path / "copy.db"
    copy.write_bytes(database)
    conn = sqlite3.connect(copy)
    assert conn.execute("SELECT count(*) FROM voice_profiles").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM people").fetchone()[0] == 1
    conn.close()


async def test_restore_on_another_install_then_undo(tmp_path: Path) -> None:
    raw = await make(tmp_path / "a", 0.5)
    db, _, key = await install(tmp_path / "b", 0.7, voice=False)
    await db.close()
    data = tmp_path / "b" / "data"
    with pytest.raises(BackupError, match="passphrase does not open"):
        backup.stage_restore(raw, "the wrong passphrase", data, read_wrapping_key(key), schema())
    assert backup.pending_restore(data) is None
    manifest = backup.stage_restore(raw, PASSPHRASE, data, read_wrapping_key(key), schema())
    assert manifest.created_ms == 1_800_000_000_000
    assert backup.pending_restore(data) is not None
    assert backup.apply_pending(data) is not None
    assert backup.pending_restore(data) is None
    db, secrets = await opened(tmp_path / "b", key)
    assert await secrets.get(HA_TOKEN_SECRET) == "token-0.5"
    assert (await SettingsStore(db).get(IDENTITY_SETTINGS, IdentitySettings)).threshold == 0.5
    assert "0.5" in (data / "characters" / "alpha" / "character.json").read_text()
    await db.close()
    assert backup.undo_available(data) is not None
    assert backup.stage_undo(data)
    assert backup.apply_pending(data) is not None
    db, secrets = await opened(tmp_path / "b", key)
    assert await secrets.get(HA_TOKEN_SECRET) == "token-0.7"
    await db.close()


def test_an_incomplete_restore_is_removed(tmp_path: Path) -> None:
    (tmp_path / backup.PENDING).mkdir()
    assert backup.apply_pending(tmp_path) is None
    assert not (tmp_path / backup.PENDING).exists()
    assert not backup.stage_undo(tmp_path)


def archive_of(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return out.getvalue()


async def test_bad_archives_stage_nothing(tmp_path: Path) -> None:
    raw = await make(tmp_path / "a", 0.5)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        manifest = json.loads(archive.read(backup.MANIFEST))
        database = archive.read(backup.DATABASE)
    key = bytes(32)
    data = tmp_path / "b"

    def problem(raw: bytes, known: int = schema()) -> str:
        with pytest.raises(BackupError) as err:
            backup.stage_restore(raw, PASSPHRASE, data, key, known)
        assert not (data / backup.PENDING).exists()
        return str(err.value)

    good = json.dumps(manifest).encode()
    assert "not a zip" in problem(b"nope")
    assert "no manifest" in problem(archive_of({"seneschal.db": database}))
    assert "not valid" in problem(archive_of({"manifest.json": b"[]"}))
    newer = json.dumps({**manifest, "version": 9}).encode()
    assert "newer Seneschal (backup version 9)" in problem(archive_of({"manifest.json": newer}))
    assert "unexpected file: ../x" in problem(
        archive_of({"manifest.json": good, "seneschal.db": database, "../x": b""})
    )
    assert "no database" in problem(archive_of({"manifest.json": good}))
    assert "unexpected file: world" in problem(
        archive_of({"manifest.json": good, "seneschal.db": database, "world": b""})
    )
    trap = tmp_path / "trap.db"
    trap.write_bytes(database)
    conn = sqlite3.connect(trap)
    conn.execute("CREATE TRIGGER t AFTER INSERT ON audit BEGIN DELETE FROM audit; END")
    conn.commit()
    conn.close()
    assert "triggers or views" in problem(
        archive_of({"manifest.json": good, "seneschal.db": trap.read_bytes()})
    )
    assert "newer Seneschal (schema" in problem(raw, known=1)
    assert "damaged" in problem(archive_of({"manifest.json": good, "seneschal.db": b"x" * 4096}))


def test_short_passphrases_are_refused() -> None:
    with pytest.raises(BackupError, match="10 to 1024"):
        backup.check_passphrase("short")


async def restore(api: Api, raw: bytes, passphrase: str) -> tuple[int, dict[str, object]]:
    form = aiohttp.FormData()
    form.add_field("passphrase", passphrase)
    form.add_field("archive", raw, filename="b.zip", content_type="application/zip")
    async with api.http.post(
        f"{api.base}/api/admin/backup/restore",
        data=form,
        headers={"X-CSRF-Token": api.csrf},
        ssl=False,
    ) as r:
        return r.status, await r.json()


async def test_the_admin_api_makes_and_stages_backups(api: Api) -> None:
    status, out = await api.call("POST", "/api/admin/backup", {"passphrase": "short"})
    assert status == 422
    async with api.http.post(
        f"{api.base}/api/admin/backup",
        json={"passphrase": PASSPHRASE},
        headers={"X-CSRF-Token": api.csrf},
        ssl=False,
    ) as r:
        assert r.status == 200
        assert "seneschal-backup-" in r.headers["Content-Disposition"]
        raw = await r.read()
    status, out = await api.call("GET", "/api/admin/backup/restore")
    assert out == {"pending": None, "undo": None}
    status, out = await restore(api, raw, "a wrong passphrase")
    assert status == 422
    assert "passphrase" in str(out)
    status, out = await restore(api, raw, PASSPHRASE)
    assert status == 200, out
    assert isinstance(out["pending"], dict)
    status, out = await api.call("DELETE", "/api/admin/backup/restore")
    assert out["pending"] is None
    status, out = await api.call("POST", "/api/admin/backup/undo")
    assert status == 409
    actions = [r[2] for r in await api.core.audit.recent()]
    assert {"backup.create", "backup.restore_staged", "backup.restore_cancelled"} <= set(actions)


async def test_a_staged_restore_is_applied_at_the_next_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(core_app, "PANEL_DIR", None)
    ha = FakeHomeAssistant()
    await ha.start()
    config = make_config(tmp_path, ha)
    core = Core(config)
    await core.start()
    raw = await core.make_backup(PASSPHRASE)
    await core.settings.set(IDENTITY_SETTINGS, IdentitySettings(threshold=0.9), "test")
    await core.stage_restore(raw, PASSPHRASE)
    await core.stop()
    core = Core(config)
    await core.start()
    try:
        restored = await core.settings.get(IDENTITY_SETTINGS, IdentitySettings)
        assert restored.threshold == IdentitySettings().threshold
        assert await core.secrets.get(HA_TOKEN_SECRET) == TOKEN
        assert any("was restored" in n for n in core.notices)
        assert backup.undo_available(config.data_dir) is not None
    finally:
        await core.stop()
        await ha.close()


async def test_voice_data_is_included_only_when_asked(tmp_path: Path) -> None:
    db, secrets, _ = await install(tmp_path / "a", 0.5)
    snapshot = tmp_path / "snap.db"
    await db.copy_to(snapshot)
    raw = backup.make_backup(
        snapshot,
        tmp_path / "a" / "data",
        secrets.data_key(),
        PASSPHRASE,
        created_ms=1,
        core_version="0.0.0",
        voice=True,
    )
    await db.close()
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        assert json.loads(archive.read(backup.MANIFEST))["voice"] is True
        assert b"VOICE-PROFILE-BYTES" in archive.read(backup.DATABASE)
    target, _, key = await install(tmp_path / "b", 0.7, voice=False)
    await target.close()
    data = tmp_path / "b" / "data"
    backup.stage_restore(raw, PASSPHRASE, data, read_wrapping_key(key), schema())
    backup.apply_pending(data)
    db, _ = await opened(tmp_path / "b", key)
    rows = await db.query("SELECT sealed FROM voice_profiles")
    assert rows[0][0] == VOICE
    await db.close()


def test_an_undo_keeps_changes_the_database_had_not_merged(tmp_path: Path) -> None:
    """After a core that was killed, its last changes are only in the write-ahead log."""
    live = sqlite3.connect(tmp_path / "live.db", isolation_level=None)
    live.execute("PRAGMA journal_mode=WAL")
    live.execute("CREATE TABLE t (v TEXT)")
    live.execute("INSERT INTO t VALUES ('last change')")
    data = tmp_path / "data"
    undo = data / backup.UNDO
    undo.mkdir(parents=True)
    for suffix in ("", "-wal"):
        shutil.copyfile(tmp_path / f"live.db{suffix}", undo / f"{backup.DATABASE}{suffix}")
    live.close()
    manifest = backup.BackupManifest(
        version=1, created_ms=0, core_version="0", schema_version=1, kdf=backup.Kdf(salt="")
    )
    (undo / backup.MANIFEST).write_text(manifest.model_dump_json(), encoding="utf-8")
    (undo / backup.READY).write_text("ready", encoding="utf-8")

    assert backup.stage_undo(data)
    assert backup.apply_pending(data) is not None
    conn = sqlite3.connect(data / backup.DATABASE)
    assert conn.execute("SELECT v FROM t").fetchall() == [("last change",)]
    conn.close()


class Crash(BaseException):
    """The core dying at a step of a restore."""


def live_database(folder: Path, text: str) -> None:
    """A database as a core that did not stop cleanly leaves it, its last changes only in the
    write-ahead log: `text`, and a request debug capture recorded."""
    with tempfile.TemporaryDirectory() as made:
        live = Path(made) / backup.DATABASE
        conn = sqlite3.connect(live)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(f"CREATE TABLE kept (text); CREATE TABLE {CAPTURE_TABLE} (text)")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.execute("INSERT INTO kept VALUES (?)", (text,))
        conn.execute(f"INSERT INTO {CAPTURE_TABLE} VALUES ('overheard')")
        conn.commit()
        for suffix in ("", "-wal"):
            shutil.copyfile(f"{live}{suffix}", folder / f"{backup.DATABASE}{suffix}")
        conn.close()


def kept(folder: Path) -> tuple[list[str], int]:
    """A database's text and how many captures it has, read from a copy."""
    with tempfile.TemporaryDirectory() as made:
        for suffix in ("", "-wal"):
            if (given := folder / f"{backup.DATABASE}{suffix}").exists():
                shutil.copyfile(given, Path(made) / given.name)
        conn = sqlite3.connect(Path(made) / backup.DATABASE)
        texts = [str(row[0]) for row in conn.execute("SELECT text FROM kept")]
        captures = conn.execute(f"SELECT COUNT(*) FROM {CAPTURE_TABLE}").fetchone()[0]
        conn.close()
    return texts, captures


def an_install_with_a_staged_restore(root: Path) -> Path:
    data = root / "data"
    pending = data / backup.PENDING
    for folder, text in ((data, "old"), (pending, "new")):
        (folder / "characters").mkdir(parents=True)
        (folder / "characters" / "a.json").write_text(text)
        (folder / backup.DATABASE).write_text(text)
    (data / f"{backup.DATABASE}-wal").write_text("old")
    (data / "world").mkdir()
    manifest = backup.BackupManifest(
        version=1, created_ms=7, core_version="0", schema_version=1, kdf=backup.Kdf(salt="")
    )
    (pending / backup.MANIFEST).write_text(manifest.model_dump_json(), encoding="utf-8")
    (pending / backup.READY).write_text("ready", encoding="utf-8")
    return data


def files(folder: Path) -> dict[str, str]:
    return {
        str(p.relative_to(folder)): p.read_text()
        for p in sorted(folder.rglob("*"))
        if p.is_file() and p.name != backup.MANIFEST
    }


OLD = {backup.DATABASE: "old", f"{backup.DATABASE}-wal": "old", "characters/a.json": "old"}


def fail_at(monkeypatch: pytest.MonkeyPatch, step: int, error: BaseException) -> list[str]:
    """Make the numbered change to the disk raise instead of happening."""
    done: list[str] = []

    def failing(owner: object, name: str) -> None:
        original = getattr(owner, name)

        def call(*args: Any, **kwargs: Any) -> Any:
            if len(done) == step:
                raise error
            done.append(name)
            return original(*args, **kwargs)

        monkeypatch.setattr(owner, name, call)

    for name in ("rename", "touch", "unlink", "write_text"):
        failing(Path, name)
    for name in ("copyfile", "rmtree"):
        failing(shutil, name)
    return done


def test_a_restore_cut_short_anywhere_is_finished_at_the_next_start(tmp_path: Path) -> None:
    step = 0
    while True:
        data = an_install_with_a_staged_restore(tmp_path / str(step))
        live_database(data, "old")
        with pytest.MonkeyPatch.context() as patch:
            fail_at(patch, step, Crash())
            try:
                backup.apply_pending(data)
                finished = True
            except Crash:
                finished = False
        if not finished:
            manifest = backup.apply_pending(data)
            assert manifest is not None, step
            assert manifest.created_ms == 7, step
        undo = data / backup.UNDO
        assert backup.undo_available(data) is not None, step
        # A debug recording's time is far shorter than this copy is kept.
        assert kept(undo) == (["old"], 0), step
        for suffix in ("", "-wal", "-shm"):
            (undo / f"{backup.DATABASE}{suffix}").unlink(missing_ok=True)
        assert files(undo) == {"characters/a.json": "old", backup.READY: "ready\n"}, step
        shutil.rmtree(undo)
        assert files(data) == {backup.DATABASE: "new", "characters/a.json": "new"}, step
        assert backup.apply_pending(data) is None, step
        if finished:
            break
        step += 1
    assert step > 10


def test_a_disk_error_leaves_the_old_data_or_stops_the_core(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rename = Path.rename

    def refuse(name: str, times: int) -> None:
        left = [times]

        def call(self: Path, target: Path) -> Path:
            if self.name == name and left[0]:
                left[0] -= 1
                raise OSError(5, "Input/output error")
            return rename(self, target)

        monkeypatch.setattr(Path, "rename", call)

    data = an_install_with_a_staged_restore(tmp_path / "out")
    refuse("characters", 1)
    with pytest.raises(OSError, match="Input/output"):
        backup.apply_pending(data)
    assert backup.pending_restore(data) is not None
    assert not (data / backup.UNDO).exists()
    assert {k: v for k, v in files(data).items() if not k.startswith(backup.PENDING)} == OLD
    assert backup.apply_pending(data) is not None

    data = an_install_with_a_staged_restore(tmp_path / "in")
    (data / "characters" / "a.json").unlink()
    (data / "characters").rmdir()
    refuse("characters", 1)
    with pytest.raises(backup.RestoreUnfinished, match="when it next starts"):
        backup.apply_pending(data)
    assert backup.apply_pending(data) is not None
    assert (data / backup.DATABASE).read_text() == "new"
