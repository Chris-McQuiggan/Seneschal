"""The pre-rendered fallback line (design 6.4).

While a character's voice can speak, the core renders its `voice.unavailable` line, written by
its responder like any other line, and keeps the audio with the character as `fallback.wav`.
When no upstream TTS server can speak, the endpoint plays that audio instead of the chime, so the
satellite still says something in the character's voice. The line is rendered again when the
voice, speaker, volume, language or the character's packs change. Rendering at start also warms
the upstream server's model for the voice.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import wave
from collections.abc import AsyncIterator, Callable, Mapping
from pathlib import Path

from seneschal.api import AudioFormat, SpeechChunk, SpeechUnavailable
from seneschal.core.characters import Character

log = logging.getLogger(__name__)

AUDIO_FILE = "fallback.wav"
STAMP_FILE = "fallback.json"
MAX_AUDIO_BYTES = 4 * 1024 * 1024
RETRY_S = 30.0
CHECK_S = 300.0

type Speech = Callable[[str, Character], AsyncIterator[SpeechChunk]]


def fingerprint(character: Character, packs: Mapping[str, str]) -> str:
    """What the rendered line depends on; never the line's text, which varies."""
    data = {
        "voice": character.voice.model_dump(mode="json"),
        "language": character.language,
        "packs": {k: hashlib.sha256(v.encode()).hexdigest() for k, v in sorted(packs.items())},
    }
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


class FallbackLines:
    def __init__(
        self,
        root: Path,
        *,
        speech: Speech,
        line: Callable[[Character], str],
        packs: Callable[[str], Mapping[str, str]],
    ) -> None:
        self._root = root
        self._speech = speech
        self._line = line
        self._packs = packs
        self._audio: dict[str, tuple[AudioFormat, bytes]] = {}

    def audio(self, character: Character) -> tuple[AudioFormat, bytes] | None:
        return self._audio.get(character.id)

    def _dir(self, character: Character) -> Path:
        return self._root / character.id

    def load(self, character: Character) -> bool:
        """Use the stored line if it is still current."""
        stamp = self._dir(character) / STAMP_FILE
        try:
            stored = json.loads(stamp.read_text(encoding="utf-8"))
            if stored.get("fingerprint") != fingerprint(character, self._packs(character.id)):
                return False
            with wave.open(str(self._dir(character) / AUDIO_FILE), "rb") as w:
                fmt = AudioFormat(
                    rate=w.getframerate(), width=w.getsampwidth(), channels=w.getnchannels()
                )
                audio = w.readframes(w.getnframes())
        except (OSError, ValueError, wave.Error, EOFError):
            return False
        if not audio:
            return False
        self._audio[character.id] = (fmt, audio)
        return True

    async def render(self, character: Character) -> bool:
        """Render and store the line; False when no voice can speak it now."""
        text = self._line(character)
        if not text:
            return False
        fmt: AudioFormat | None = None
        parts: list[bytes] = []
        size = 0
        try:
            async for chunk in self._speech(text, character):
                if fmt is None:
                    fmt = chunk.fmt
                elif chunk.fmt != fmt:
                    log.warning("fallback line for %s changed format mid-stream", character.id)
                    return False
                parts.append(chunk.audio)
                size += len(chunk.audio)
                if size > MAX_AUDIO_BYTES:
                    log.warning("fallback line for %s is too long; not kept", character.id)
                    return False
        except SpeechUnavailable:
            return False
        if fmt is None or size == 0:
            return False
        audio = b"".join(parts)
        self._store(character, fmt, audio)
        self._audio[character.id] = (fmt, audio)
        log.info("rendered the fallback line for character %s", character.id)
        return True

    def _store(self, character: Character, fmt: AudioFormat, audio: bytes) -> None:
        directory = self._dir(character)
        directory.mkdir(parents=True, exist_ok=True)
        tmp = directory / (AUDIO_FILE + ".tmp")
        with wave.open(str(tmp), "wb") as w:
            w.setnchannels(fmt.channels)
            w.setsampwidth(fmt.width)
            w.setframerate(fmt.rate)
            w.writeframes(audio)
        tmp.replace(directory / AUDIO_FILE)
        stamp = {"fingerprint": fingerprint(character, self._packs(character.id))}
        tmp_stamp = directory / (STAMP_FILE + ".tmp")
        tmp_stamp.write_text(json.dumps(stamp, indent="\t") + "\n", encoding="utf-8")
        tmp_stamp.replace(directory / STAMP_FILE)

    async def keep_current(
        self,
        characters: Callable[[], list[Character]],
        *,
        retry_s: float = RETRY_S,
        check_s: float = CHECK_S,
    ) -> None:
        """Render every character's line, retrying while no voice can speak; then check now and
        then that each is still current."""
        while True:
            pending = False
            for character in characters():
                if self.load(character):
                    continue
                try:
                    done = await self.render(character)
                except Exception:
                    log.exception("rendering the fallback line for %s failed", character.id)
                    done = False
                pending = pending or not done
            await asyncio.sleep(retry_s if pending else check_s)
