"""A simulated Wyoming satellite, which Home Assistant connects to: it streams audio after its
wake word, and records what is played and the timers it is told of (ADR-021 point 3)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.event import Event, async_write_event
from wyoming.info import Describe, Info, Satellite
from wyoming.ping import Ping, Pong
from wyoming.pipeline import PipelineStage, RunPipeline
from wyoming.satellite import RunSatellite
from wyoming.snd import Played
from wyoming.timer import TimerStarted

from tests.fakes.wyoming_servers import ATTR, FakeServer


@dataclass
class FakeSatellite(FakeServer):
    name: str = "Kitchen satellite"
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    played: asyncio.Event = field(default_factory=asyncio.Event)
    audio: bytearray = field(default_factory=bytearray)
    timers: list[TimerStarted] = field(default_factory=list[TimerStarted])
    _writer: asyncio.StreamWriter | None = None

    async def handle(self, event: Event, writer: asyncio.StreamWriter) -> bool:
        if Describe.is_type(event.type):
            info = Info(
                satellite=Satellite(
                    name=self.name,
                    description="simulated",
                    attribution=ATTR,
                    installed=True,
                    version="0",
                )
            )
            await async_write_event(info.event(), writer)
        elif Ping.is_type(event.type):
            await async_write_event(Pong(text=Ping.from_event(event).text).event(), writer)
        elif RunSatellite.is_type(event.type):
            self._writer = writer
            self.ready.set()
        elif AudioChunk.is_type(event.type):
            self.audio += AudioChunk.from_event(event).audio
        elif AudioStop.is_type(event.type):
            self.played.set()
            await async_write_event(Played().event(), writer)
        elif TimerStarted.is_type(event.type):
            self.timers.append(TimerStarted.from_event(event))
        return True

    async def say(self, audio: bytes) -> bytes:
        """Speak after the wake word; what the satellite then plays."""
        assert self._writer is not None
        self.audio.clear()
        self.played.clear()
        run = RunPipeline(start_stage=PipelineStage.ASR, end_stage=PipelineStage.TTS)
        await async_write_event(run.event(), self._writer)
        fmt = {"rate": 16000, "width": 2, "channels": 1}
        await async_write_event(AudioStart(**fmt).event(), self._writer)
        for i in range(0, len(audio), 1024):
            chunk = AudioChunk(audio=audio[i : i + 1024], **fmt)
            await async_write_event(chunk.event(), self._writer)
        await async_write_event(AudioStop().event(), self._writer)
        await asyncio.wait_for(self.played.wait(), 30)
        return bytes(self.audio)
