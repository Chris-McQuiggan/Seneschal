"""Debug capture: requests' audio and transcripts, for a set time only (design 13)."""

from __future__ import annotations

import asyncio
import io
import json
import sqlite3
import wave
from collections.abc import AsyncIterator, Coroutine
from pathlib import Path

import pytest

from seneschal.api import AudioFormat
from seneschal.core import backup, capture
from seneschal.core.capture import AUDIO_MAX, HOUR_MS, Captures, CaptureSettings
from seneschal.core.schema import MIGRATIONS
from seneschal.core.storage import Database, empty_tables
from seneschal.core.vault import Secrets
from tests.test_admin_api import Api
from tests.test_permissions import ask

FMT = AudioFormat(rate=16000, width=2, channels=1)
TRACE = "a" * 32
OTHER = "b" * 32
ON = CaptureSettings(enabled=True)


class Kept:
    """Captures over a real database, whose background work can be waited for."""

    def __init__(self, db: Database, secrets: Secrets) -> None:
        self.db = db
        self.enrolling = False
        self.tasks: list[asyncio.Task[None]] = []
        self.captures = Captures(db, secrets, self._spawn, lambda: self.enrolling)
        self.captures.settings = ON

    def _spawn(self, work: Coroutine[object, object, None]) -> None:
        self.tasks.append(asyncio.ensure_future(work))

    async def settle(self) -> None:
        await asyncio.gather(*self.tasks)

    async def count(self) -> int:
        return int(str((await self.db.query("SELECT COUNT(*) FROM captures"))[0][0]))


@pytest.fixture
async def kept(tmp_path: Path) -> AsyncIterator[Kept]:
    db = Database(tmp_path / "seneschal.db", MIGRATIONS, not_in_snapshots=(capture.CAPTURE_TABLE,))
    await db.open()
    secrets = Secrets(db)
    await secrets.unlock(tmp_path / "keys" / "seneschal.key")
    yield Kept(db, secrets)
    await db.close()


async def test_a_spoken_request_is_kept_encrypted(kept: Kept) -> None:
    recording = kept.captures.record("alpha", TRACE)
    assert recording is not None
    recording.feed(b"\x01\x02" * 8000, FMT)
    recording.feed(b"\x03\x04" * 8000, FMT)
    recording.finish("open the gate")
    await kept.settle()
    found = await kept.captures.get(TRACE)
    assert found is not None
    assert (found.text, found.audio_ms, found.truncated) == ("open the gate", 1000, False)
    raw = await kept.captures.audio(TRACE)
    assert raw is not None
    with wave.open(io.BytesIO(raw)) as wav:
        assert (wav.getframerate(), wav.getsampwidth(), wav.getnchannels()) == (16000, 2, 1)
        assert wav.readframes(wav.getnframes()) == b"\x01\x02" * 8000 + b"\x03\x04" * 8000
    assert await kept.captures.traces() == {TRACE}
    text, audio = (await kept.db.query("SELECT text, audio FROM captures"))[0]
    assert isinstance(text, bytes)
    assert isinstance(audio, bytes)
    assert b"open the gate" not in text
    assert b"\x01\x02" * 16 not in audio


async def test_nothing_is_kept_while_off_or_while_someone_enrols(kept: Kept) -> None:
    kept.captures.settings = CaptureSettings()
    assert kept.captures.record("alpha", TRACE) is None
    kept.captures.note("alpha", TRACE, "hello")
    kept.captures.settings = ON
    kept.enrolling = True
    assert kept.captures.record("alpha", TRACE) is None
    kept.captures.note("alpha", TRACE, "hello")
    # An enrolment, or turning capture off, between the first word and the last.
    kept.enrolling = False
    recording = kept.captures.record("alpha", TRACE)
    assert recording is not None
    recording.feed(b"\x01\x02", FMT)
    kept.enrolling = True
    recording.finish("hello")
    await kept.settle()
    assert await kept.count() == 0


async def test_long_audio_keeps_its_beginning(kept: Kept) -> None:
    recording = kept.captures.record("alpha", TRACE)
    assert recording is not None
    half = b"\x01" * (AUDIO_MAX // 2)
    for _ in range(3):
        recording.feed(half, FMT)
    recording.feed(b"\x01\x01", FMT)
    recording.finish("a long story")
    await kept.settle()
    found = await kept.captures.get(TRACE)
    assert found is not None
    assert found.truncated
    assert found.audio_ms == AUDIO_MAX * 1000 // 32000


async def test_what_is_past_its_time_is_not_shown_and_is_deleted(
    kept: Kept, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 1_900_000_000_000
    monkeypatch.setattr(capture, "_now_ms", lambda: now)
    kept.captures.keep("alpha", TRACE, now - 25 * HOUR_MS, "old", (FMT, b"\x01\x02"))
    kept.captures.keep("alpha", OTHER, now - 23 * HOUR_MS, "newer", None)
    await kept.settle()
    assert await kept.captures.get(TRACE) is None
    assert await kept.captures.audio(TRACE) is None
    assert await kept.captures.traces() == {OTHER}
    await kept.captures.prune()
    assert await kept.count() == 1
    assert await kept.captures.audio(OTHER) is None  # a conversation request has no audio
    kept.captures.settings = CaptureSettings(enabled=False, hours=1)
    await kept.captures.prune()  # what was kept goes on time once capture is off, too
    assert await kept.count() == 0


async def test_only_the_newest_are_kept(kept: Kept, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(capture, "CAPTURES_KEPT", 1)
    now = capture._now_ms()  # pyright: ignore[reportPrivateUsage]
    kept.captures.keep("alpha", TRACE, now - 1000, "first", None)
    kept.captures.keep("alpha", OTHER, now, "second", None)
    await kept.settle()
    await kept.captures.prune()
    assert await kept.captures.traces() == {OTHER}


async def test_locked_secrets_keep_nothing_and_say_so(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    db = Database(tmp_path / "seneschal.db", MIGRATIONS)
    await db.open()
    locked = Kept(db, Secrets(db))
    locked.captures.note("alpha", TRACE, "open the gate")
    await locked.settle()
    assert await locked.count() == 0
    assert "secrets are locked" in caplog.text
    assert "open the gate" not in caplog.text
    await db.close()


def rows(path: Path) -> int:
    conn = sqlite3.connect(path)
    try:
        return int(conn.execute("SELECT COUNT(*) FROM captures").fetchone()[0])
    finally:
        conn.close()


async def test_snapshots_and_backups_leave_captures_out(kept: Kept, tmp_path: Path) -> None:
    kept.captures.note("alpha", TRACE, "open the gate")
    await kept.settle()
    snapshot = await kept.db.snapshot()
    assert snapshot is not None
    assert rows(snapshot) == 0
    assert [p.name for p in snapshot.parent.iterdir()] == [snapshot.name]
    assert await kept.count() == 1
    assert capture.CAPTURE_TABLE in backup._LEFT_OUT  # pyright: ignore[reportPrivateUsage]
    # An undo copy is emptied in place; a copy from before the table existed is left as it is.
    copy = tmp_path / "copy.db"
    await kept.db.copy_to(copy)
    assert rows(copy) == 1
    empty_tables(copy, (capture.CAPTURE_TABLE, "not_there"))
    assert rows(copy) == 0


async def set_capture(api: Api, enabled: bool, hours: int = 24) -> tuple[int, object]:
    return await api.call(
        "PUT", "/api/admin/settings/capture", {"enabled": enabled, "hours": hours}
    )


async def test_the_admin_api_shows_and_deletes_captures(api: Api) -> None:
    assert await api.call("GET", "/api/admin/settings/capture") == (
        200,
        {"enabled": False, "hours": 24},
    )
    await ask(api, "isabeau", "what is one plus one")
    _, traces = await api.call("GET", "/api/admin/traces")
    assert [t["captured"] for t in traces if t["name"] == "conversation"] == [False]

    assert (await set_capture(api, True, 2))[0] == 200
    await ask(api, "isabeau", "what is two plus two")
    ids: list[str] = []
    for _ in range(100):
        _, traces = await api.call("GET", "/api/admin/traces")
        ids = [t["trace_id"] for t in traces if t["captured"]]
        if ids:
            break
        await asyncio.sleep(0.02)
    [trace] = ids
    status, found = await api.call("GET", f"/api/admin/traces/{trace}/capture")
    assert (status, found) == (
        200,
        {"text": "what is two plus two", "audio_ms": None, "truncated": False},
    )
    assert (await api.call("GET", f"/api/admin/traces/{trace}/audio"))[0] == 404

    api.core.captures.keep(
        "isabeau",
        OTHER,
        capture._now_ms(),  # pyright: ignore[reportPrivateUsage]
        "hello",
        (FMT, b"\x01\x02" * 160),
    )
    for _ in range(100):
        if OTHER in await api.core.captures.traces():
            break
        await asyncio.sleep(0.02)
    async with api.http.get(f"{api.base}/api/admin/traces/{OTHER}/audio", ssl=False) as r:
        assert (r.status, r.content_type) == (200, "audio/wav")
        assert r.headers["Cache-Control"] == "no-store"
        assert (await r.read()).startswith(b"RIFF")

    assert (await api.call("DELETE", "/api/admin/captures"))[0] == 204
    assert (await api.call("GET", f"/api/admin/traces/{trace}/capture"))[0] == 404
    entries = [(r[1], r[2], json.loads(r[3])) for r in await api.core.audit.recent()]
    for action, detail in (
        ("capture.read", {"trace": trace}),
        ("capture.play", {"trace": OTHER}),
        ("capture.clear", {}),
    ):  # and none for the text that was no longer there
        assert entries.count(("admin", action, detail)) == 1, action
    _, exported = await api.call("GET", "/api/admin/settings/export")
    assert "debug_capture" not in str(exported)  # a settings file never starts recording


async def test_capture_settings_are_bounded_and_need_the_key(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert (await set_capture(api, True, 169))[0] in {400, 422}
    monkeypatch.setattr(Secrets, "unlocked", property(lambda _self: False))
    status, _ = await set_capture(api, True)
    assert status == 409
    assert (await set_capture(api, False))[0] == 200
