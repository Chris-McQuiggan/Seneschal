"""Debug capture: what a request sounded like and what was heard (design 13).

Off unless the administrator turns it on, and the panel warns on every page while it is. While on,
each request's audio and its full transcript are kept beside the request's trace, for a set time
(24 hours by default), encrypted with the data key. They stay in the database: they are left out of
its snapshots, of backups and of what a restore replaces, each of which would outlive that time.

Nothing is captured while someone enrols through a satellite: those recordings are not kept
(design 7.3).
"""

from __future__ import annotations

import asyncio
import io
import logging
import wave
from collections.abc import Callable, Coroutine

from pydantic import BaseModel, ConfigDict, Field
from whenever import Instant

from seneschal.api import AudioFormat
from seneschal.core.storage import Database
from seneschal.core.vault import Secrets, SecretsLocked

log = logging.getLogger(__name__)

CAPTURE_SETTINGS = "debug_capture"
#: Captures live in this table, which snapshots, backups and undo copies leave out.
CAPTURE_TABLE = "captures"
HOUR_MS = 3600 * 1000
#: The most audio kept of one request: about a minute at 16 kHz, 16-bit mono.
AUDIO_MAX = 2 * 1024 * 1024
#: The newest requests kept, whatever their age.
CAPTURES_KEPT = 1000


class CaptureSettings(BaseModel):
    """Debug capture (design 13): bounded, so that it never becomes a store of recordings."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = Field(
        default=False,
        title="Debug capture",
        description="Keep each request's audio and full transcript for a set time.",
    )
    hours: int = Field(
        default=24,
        ge=1,
        le=168,
        title="Hours kept",
        description="Hours each request's audio and transcript are kept.",
    )


class Captured(BaseModel):
    """What was captured of one request."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: What speech-to-text heard, or what the conversation was asked; empty if nothing.
    text: str
    #: The audio's length; None for a request that has none, such as a conversation request.
    audio_ms: int | None
    #: Whether the audio was longer than is kept.
    truncated: bool


class Recording:
    """One request's audio, held in memory until its transcript is known."""

    def __init__(self, captures: Captures, character_id: str, trace_id: str) -> None:
        self._captures = captures
        self._character_id = character_id
        self._trace_id = trace_id
        self._at_ms = _now_ms()
        self._fmt: AudioFormat | None = None
        self._audio = bytearray()
        self._truncated = False

    def feed(self, audio: bytes, fmt: AudioFormat) -> None:
        if self._fmt is None:
            self._fmt = fmt
        if fmt != self._fmt or len(self._audio) + len(audio) > AUDIO_MAX:
            self._truncated = True
        if not self._truncated:
            self._audio += audio

    def finish(self, text: str) -> None:
        """Keep it, in the background: the request does not wait."""
        self._captures.keep(
            self._character_id,
            self._trace_id,
            self._at_ms,
            text,
            None if self._fmt is None else (self._fmt, bytes(self._audio)),
            truncated=self._truncated,
        )


class Captures:
    def __init__(
        self,
        db: Database,
        secrets: Secrets,
        spawn: Callable[[Coroutine[object, object, None]], None],
        enrolling: Callable[[], bool] = lambda: False,
    ) -> None:
        self._db = db
        self._secrets = secrets
        self._spawn = spawn
        self._enrolling = enrolling
        self.settings = CaptureSettings()

    @property
    def on(self) -> bool:
        return self.settings.enabled and not self._enrolling() and not self._db.read_only

    def record(self, character_id: str, trace_id: str) -> Recording | None:
        """Start recording a spoken request; None while capture is off."""
        return Recording(self, character_id, trace_id) if self.on else None

    def note(self, character_id: str, trace_id: str, text: str) -> None:
        """Keep a conversation request's text, while capture is on."""
        self.keep(character_id, trace_id, _now_ms(), text, None)

    def keep(
        self,
        character_id: str,
        trace_id: str,
        at_ms: int,
        text: str,
        audio: tuple[AudioFormat, bytes] | None,
        *,
        truncated: bool = False,
    ) -> None:
        # Asked again here: capture may have been turned off, or an enrolment begun, meanwhile.
        if self.on:
            self._spawn(
                self._store(character_id, trace_id, at_ms, text, audio, truncated=truncated)
            )

    async def _store(
        self,
        character_id: str,
        trace_id: str,
        at_ms: int,
        text: str,
        audio: tuple[AudioFormat, bytes] | None,
        *,
        truncated: bool,
    ) -> None:
        try:
            sealed_text = self._secrets.seal(text.encode("utf-8"), _aad("text", trace_id))
            sealed_audio: bytes | None = None
            audio_ms: int | None = None
            if audio is not None:
                fmt, raw = audio
                audio_ms = len(raw) * 1000 // (fmt.rate * fmt.width * fmt.channels)
                sealed_audio = await asyncio.to_thread(
                    lambda: self._secrets.seal(_wav(fmt, raw), _aad("audio", trace_id))
                )
            await self._db.execute(
                "INSERT OR REPLACE INTO captures "
                "(trace_id, character_id, at_ms, text, audio, audio_ms, truncated) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    trace_id,
                    character_id,
                    at_ms,
                    sealed_text,
                    sealed_audio,
                    audio_ms,
                    int(truncated),
                ),
            )
        except SecretsLocked:
            log.warning("a request was not captured: secrets are locked")
        except Exception:
            log.exception("a request could not be captured")

    def _oldest_ms(self) -> int:
        return _now_ms() - self.settings.hours * HOUR_MS

    async def get(self, trace_id: str) -> Captured | None:
        """What was captured of a request, or None if nothing was or its time has passed."""
        rows = await self._db.query(
            "SELECT text, audio_ms, truncated FROM captures WHERE trace_id = ? AND at_ms >= ?",
            (trace_id, self._oldest_ms()),
        )
        if not rows:
            return None
        text, audio_ms, truncated = rows[0]
        assert isinstance(text, bytes)
        return Captured(
            text=self._secrets.open(text, _aad("text", trace_id)).decode("utf-8"),
            audio_ms=None if audio_ms is None else int(str(audio_ms)),
            truncated=bool(truncated),
        )

    async def audio(self, trace_id: str) -> bytes | None:
        """A captured request's audio as a WAV file."""
        rows = await self._db.query(
            "SELECT audio FROM captures WHERE trace_id = ? AND at_ms >= ?",
            (trace_id, self._oldest_ms()),
        )
        sealed = rows[0][0] if rows else None
        if not isinstance(sealed, bytes):
            return None
        return await asyncio.to_thread(self._secrets.open, sealed, _aad("audio", trace_id))

    async def traces(self) -> set[str]:
        """The traces of the requests captured."""
        rows = await self._db.query(
            "SELECT trace_id FROM captures WHERE at_ms >= ?", (self._oldest_ms(),)
        )
        return {str(r[0]) for r in rows}

    async def clear(self) -> None:
        await self._db.execute("DELETE FROM captures")

    async def prune(self) -> None:
        """Delete what has been kept for its time, and all but the newest."""
        await self._db.execute(
            "DELETE FROM captures WHERE at_ms < ? OR trace_id NOT IN "
            "(SELECT trace_id FROM captures ORDER BY at_ms DESC LIMIT ?)",
            (self._oldest_ms(), CAPTURES_KEPT),
        )


def _now_ms() -> int:
    return Instant.now().timestamp(unit="millisecond")


def _aad(part: str, trace_id: str) -> bytes:
    return f"capture-{part}:{trace_id}".encode("ascii")


def _wav(fmt: AudioFormat, raw: bytes) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as writer:
        writer.setnchannels(fmt.channels)
        writer.setsampwidth(fmt.width)
        writer.setframerate(fmt.rate)
        writer.writeframes(raw)
    return out.getvalue()
