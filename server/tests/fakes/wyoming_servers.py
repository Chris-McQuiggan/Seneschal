"""Fake upstream Wyoming speech servers for tests, on ephemeral local ports."""

from __future__ import annotations

import asyncio
import math
import struct
from dataclasses import dataclass, field
from typing import Self

from wyoming.asr import Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.error import Error
from wyoming.event import Event, async_read_event, async_write_event
from wyoming.info import AsrModel, AsrProgram, Attribution, Describe, Info, TtsProgram, TtsVoice
from wyoming.tts import Synthesize

ATTR = Attribution(name="test", url="https://example.com")


def tone(ms: int, rate: int = 16000) -> bytes:
    n = rate * ms // 1000
    return b"".join(
        struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate))) for i in range(n)
    )


@dataclass
class FakeServer:
    """Base: accepts connections and records every event type it receives."""

    received: list[Event] = field(default_factory=list[Event])
    connections: int = 0
    _server: asyncio.Server | None = None

    @property
    def uri(self) -> str:
        assert self._server is not None
        port = self._server.sockets[0].getsockname()[1]
        return f"tcp://127.0.0.1:{port}"

    async def start(self, port: int = 0) -> Self:
        """Listen on `port`, or any free one; a closed server can start again on its old one."""
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", port)
        return self

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        try:
            while True:
                event = await async_read_event(reader)
                if event is None:
                    break
                self.received.append(event)
                if not await self.handle(event, writer):
                    break
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    async def handle(self, event: Event, writer: asyncio.StreamWriter) -> bool:
        raise NotImplementedError


@dataclass
class FakeStt(FakeServer):
    """Answers `audio-stop` with `transcript`; can drop the connection or stall instead."""

    transcript: str = "turn on the kitchen light"
    fail: bool = False
    stall: bool = False
    #: Answer with an `error` event and keep the connection open.
    error: Error | None = None
    audio_bytes: int = 0

    async def handle(self, event: Event, writer: asyncio.StreamWriter) -> bool:
        if Describe.is_type(event.type):
            model = AsrModel(
                name="small-int8",
                description="small",
                attribution=ATTR,
                installed=True,
                languages=["en", "de"],
                version="1",
            )
            program = AsrProgram(
                name="fake-stt",
                description="fake",
                attribution=ATTR,
                installed=True,
                version="0",
                models=[model],
            )
            await async_write_event(Info(asr=[program]).event(), writer)
            return True
        if AudioChunk.is_type(event.type):
            self.audio_bytes += len(AudioChunk.from_event(event).audio)
        if AudioStop.is_type(event.type):
            if self.fail:
                return False
            if self.error is not None:
                await async_write_event(self.error.event(), writer)
                return True
            if self.stall:
                await asyncio.sleep(0.5)
            await async_write_event(Transcript(text=self.transcript).event(), writer)
            return False
        return True


@dataclass
class FakeTts(FakeServer):
    """Speaks a tone with any of its voices; can fail before the first audio."""

    voices: tuple[str, ...] = ("en_GB-test-medium",)
    fail: bool = False
    texts: list[str] = field(default_factory=list[str])
    #: The voice each of `texts` was asked for in.
    asked: list[str] = field(default_factory=list[str])
    #: The languages of voices that do not speak plain `en`.
    languages: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    #: Voices it lists but has not downloaded, and voices it lists but cannot speak in.
    not_installed: tuple[str, ...] = ()
    broken: tuple[str, ...] = ()
    sample: int = 1000
    describe_delay_s: float = 0.0
    speak_delay_s: float = 0.0
    #: Stop answering, with the connection open, after the start of the audio and this many pieces.
    stall_after: int | None = None
    #: Answer with an `error` event and keep the connection open.
    error: Error | None = None

    async def handle(self, event: Event, writer: asyncio.StreamWriter) -> bool:
        if Describe.is_type(event.type):
            await asyncio.sleep(self.describe_delay_s)
            info = Info(
                tts=[
                    TtsProgram(
                        name="fake-tts",
                        description="fake",
                        attribution=ATTR,
                        installed=True,
                        version="0",
                        voices=[
                            TtsVoice(
                                name=v,
                                description=v,
                                attribution=ATTR,
                                installed=v not in self.not_installed,
                                languages=self.languages.get(v, ["en"]),
                                version="0",
                            )
                            for v in self.voices
                        ],
                    )
                ]
            )
            await async_write_event(info.event(), writer)
            return True
        if Synthesize.is_type(event.type):
            request = Synthesize.from_event(event)
            voice = (request.voice.name if request.voice else None) or ""
            self.texts.append(request.text)
            self.asked.append(voice)
            if self.fail or voice in self.broken:
                return False
            if self.error is not None:
                await async_write_event(self.error.event(), writer)
                return True
            await asyncio.sleep(self.speak_delay_s)
            pcm = struct.pack("<h", self.sample) * 1600
            await async_write_event(AudioStart(rate=16000, width=2, channels=1).event(), writer)
            for i in range(0, len(pcm), 1024):
                if self.stall_after is not None and i // 1024 >= self.stall_after:
                    await asyncio.sleep(0.6)
                    return False
                chunk = AudioChunk(rate=16000, width=2, channels=1, audio=pcm[i : i + 1024])
                await async_write_event(chunk.event(), writer)
            await async_write_event(AudioStop().event(), writer)
            return False
        return True
