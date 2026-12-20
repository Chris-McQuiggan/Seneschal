"""`tts.wyoming`: text-to-speech through upstream Wyoming servers that have the character's voice
(design 7.2, docs/modules/tts-wyoming.md).

The first server that has the voice speaks; if it fails before its first audio, the next one
is asked. Audio streams back as it arrives, with the character's volume applied.
"""

from __future__ import annotations

import array
import asyncio
import contextlib
import logging
import sys
import time
from collections.abc import AsyncGenerator, AsyncIterator, Sequence
from typing import Annotated
from urllib.parse import urlparse

from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncTcpClient
from wyoming.info import Describe, Info
from wyoming.tts import Synthesize, SynthesizeVoice

from seneschal import __version__
from seneschal.api import (
    MODULE_API_VERSION,
    AudioFormat,
    HaAccess,
    Health,
    HomeAssistantError,
    HomeAssistantUnavailable,
    Manifest,
    Module,
    ModuleHost,
    ReadyVoice,
    SpeechChunk,
    SpeechUnavailable,
    Voice,
    VoiceCheck,
    VoiceOption,
)

log = logging.getLogger(__name__)

VOICES_TTL_S = 60.0
RECOVERY_PROBE_S = 10.0


def parse_server(uri: str) -> tuple[str, int]:
    parsed = urlparse(uri)
    if parsed.scheme != "tcp" or not parsed.hostname or parsed.port is None:
        raise ValueError(f"not a tcp://host:port URI: {uri}")
    return parsed.hostname, parsed.port


def _server(uri: str) -> str:
    parse_server(uri)
    return uri


class WyomingTtsSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    servers: tuple[Annotated[str, AfterValidator(_server)], ...] = ()
    connect_timeout_ms: int = Field(default=1000, ge=50)
    first_audio_timeout_ms: int = Field(default=3000, ge=100)
    describe_timeout_ms: int = Field(default=5000, ge=100)
    # How often to see whether each server is reachable, to ready voices again on one that comes
    # back (after a restart, say); 0 turns it off.
    watch_interval_ms: int = Field(default=15000, ge=0)
    # The wait for a readying request's first audio, which may include fetching the voice.
    ready_timeout_ms: int = Field(default=60000, ge=100)


def scale_volume(audio: bytes, width: int, volume: float) -> bytes:
    """Scale 16-bit PCM by `volume`, clipping; other widths pass unchanged."""
    if volume == 1.0 or width != 2 or not audio:
        return audio
    samples = array.array("h")
    samples.frombytes(audio[: len(audio) - len(audio) % 2])
    if sys.byteorder == "big":
        samples.byteswap()
    for i, s in enumerate(samples):
        samples[i] = max(-32768, min(32767, round(s * volume)))
    if sys.byteorder == "big":
        samples.byteswap()
    return samples.tobytes()


class WyomingTts(Module[WyomingTtsSettings]):
    settings_model = WyomingTtsSettings

    def __init__(self, host: ModuleHost, settings: WyomingTtsSettings) -> None:
        super().__init__(host, settings)
        self._voices: dict[str, tuple[tuple[VoiceOption, ...], float]] = {}
        self._failures: dict[str, str] = {}
        self._all_failed = False
        self._needs_clear = False
        self._probe: asyncio.Task[None] | None = None
        self._ready: tuple[ReadyVoice, ...] = ()
        self._reachable: dict[str, bool] = {}
        self._watch: asyncio.Task[None] | None = None
        self._readying: set[asyncio.Task[None]] = set()

    @classmethod
    def manifest(cls) -> Manifest:
        return Manifest(
            id="tts.wyoming",
            version=__version__,
            api=MODULE_API_VERSION,
            kinds=("tts",),
            network=("{setting: servers}",),
            ha=HaAccess(actions=("tts.clear_cache",)),
            locales=("*",),
        )

    async def start(self) -> None:
        if self.settings.watch_interval_ms and self.settings.servers:
            self._watch = asyncio.create_task(self._watch_servers(), name="tts-watch")

    async def stop(self) -> None:
        for task in [*self._readying, *([self._watch] if self._watch else [])]:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._readying.clear()
        self._watch = None
        if self._probe is not None:
            self._probe.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._probe
            self._probe = None

    def server_states(self) -> dict[str, bool]:
        return {uri: uri not in self._failures for uri in self.settings.servers}

    def health(self) -> Health:
        if not self.settings.servers:
            return Health.down("no text-to-speech server is configured")
        if self._all_failed:
            return Health.down("no text-to-speech server could speak the last reply")
        first = self.settings.servers[0]
        if first in self._failures:
            return Health.degraded(f"{first} failed ({self._failures[first]}); using the next")
        return Health.ok()

    async def voices(self, uri: str) -> frozenset[str]:
        """The voice names a server reports, cached for a minute."""
        return frozenset(v.name for v in await self._catalogue(uri))

    async def _catalogue(self, uri: str) -> tuple[VoiceOption, ...]:
        cached = self._voices.get(uri)
        now = time.monotonic()
        if cached and now - cached[1] < VOICES_TTL_S:
            return cached[0]
        host, port = parse_server(uri)
        client = AsyncTcpClient(host, port)
        try:
            await asyncio.wait_for(client.connect(), self.settings.connect_timeout_ms / 1000)
            await client.write_event(Describe().event())
            # A server that can download voices lists them all, which can be a large reply.
            async with asyncio.timeout(self.settings.describe_timeout_ms / 1000):
                while True:
                    event = await client.read_event()
                    if event is None:
                        raise ConnectionError("server closed the connection")
                    if Info.is_type(event.type):
                        info = Info.from_event(event)
                        break
        finally:
            await _disconnect(client)
        options = tuple(
            VoiceOption(
                name=v.name,
                description=v.description or "",
                languages=tuple(v.languages),
                speakers=tuple(s.name for s in v.speakers or ()),
                installed=bool(v.installed),
            )
            for program in info.tts
            for v in program.voices
        )
        self._voices[uri] = (options, now)
        return options

    def keep_ready(self, voices: Sequence[ReadyVoice]) -> None:
        """Keep `voices` ready on every server: ready each one new to the list now, and all of
        them on a server that comes back after being unreachable."""
        known = {(v.voice, v.language) for v in self._ready}
        unique: dict[tuple[Voice, str | None], ReadyVoice] = {}
        for v in voices:
            unique.setdefault((v.voice, v.language), v)
        new = tuple(v for key, v in unique.items() if key not in known)
        self._ready = tuple(unique.values())
        for uri in self.settings.servers:
            self._ready_on(uri, new)

    def _ready_on(self, uri: str, voices: Sequence[ReadyVoice]) -> None:
        if not voices:
            return
        task = asyncio.create_task(self._ready_voices(uri, tuple(voices)), name="tts-ready")
        self._readying.add(task)
        task.add_done_callback(self._readying.discard)

    async def _ready_voices(self, uri: str, voices: tuple[ReadyVoice, ...]) -> None:
        timeout_s = self.settings.ready_timeout_ms / 1000
        for i, ready in enumerate(voices):
            check = await self._check(
                uri, ready.text, ready.voice, ready.language, timeout_s, refresh=i == 0
            )
            if check.ready:
                log.info(
                    "voice %s ready on %s (first audio after %d ms)",
                    ready.voice.name,
                    uri,
                    check.first_audio_ms,
                )
            elif check.listed or check.problem:
                log.warning(
                    "could not ready voice %s on %s: %s", ready.voice.name, uri, check.problem
                )

    async def _watch_servers(self) -> None:
        while True:
            for uri in self.settings.servers:
                up = await self._can_connect(uri)
                was = self._reachable.get(uri)
                self._reachable[uri] = up
                if up and was is False:
                    log.info("text-to-speech server %s is back; readying its voices", uri)
                    self._ready_on(uri, self._ready)
            await asyncio.sleep(self.settings.watch_interval_ms / 1000)

    async def _can_connect(self, uri: str) -> bool:
        host, port = parse_server(uri)
        try:
            _reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), self.settings.connect_timeout_ms / 1000
            )
        except (OSError, TimeoutError):
            return False
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()
        return True

    async def check_voice(
        self, text: str, voice: Voice, language: str | None, timeout_s: float
    ) -> list[VoiceCheck]:
        """Ask every server that lists `voice` to speak `text`, all at once, waiting up to
        `timeout_s` for each one's first audio. The voice lists are asked afresh."""
        return list(
            await asyncio.gather(
                *(
                    self._check(uri, text, voice, language, timeout_s)
                    for uri in self.settings.servers
                )
            )
        )

    async def _check(
        self,
        uri: str,
        text: str,
        voice: Voice,
        language: str | None,
        timeout_s: float,
        *,
        refresh: bool = True,
    ) -> VoiceCheck:
        if refresh:
            self._voices.pop(uri, None)
        try:
            listed = voice.name in await self.voices(uri)
        except (OSError, TimeoutError, ConnectionError, ValueError) as err:
            return VoiceCheck(server=uri, listed=False, ready=False, problem=_problem(err))
        if not listed:
            return VoiceCheck(server=uri, listed=False, ready=False)
        started = time.monotonic()
        first: float | None = None
        try:
            async for _chunk in self._from_server(uri, text, voice, language, timeout_s):
                if first is None:
                    first = time.monotonic() - started
        except (OSError, TimeoutError, ConnectionError) as err:
            return VoiceCheck(server=uri, listed=True, ready=False, problem=_problem(err))
        if first is None:
            return VoiceCheck(server=uri, listed=True, ready=False, problem="no audio")
        self._failures.pop(uri, None)
        return VoiceCheck(server=uri, listed=True, ready=True, first_audio_ms=round(first * 1000))

    async def voice_options(self) -> list[VoiceOption]:
        """Every voice the servers offer, once each, from the first server that has it. A
        server that cannot be asked is skipped."""
        found: dict[str, VoiceOption] = {}
        for uri in self.settings.servers:
            try:
                options = await self._catalogue(uri)
            except (OSError, TimeoutError, ValueError) as err:
                log.warning("cannot list the voices of %s: %s", uri, err)
                continue
            for option in options:
                found.setdefault(option.name, option)
        return sorted(found.values(), key=lambda v: v.name)

    async def synthesize(
        self,
        text: str,
        voice: Voice,
        language: str | None,
        *,
        first_audio_timeout_s: float | None = None,
    ) -> AsyncIterator[SpeechChunk]:
        first_deadline = (
            self.settings.first_audio_timeout_ms / 1000
            if first_audio_timeout_s is None
            else first_audio_timeout_s
        )
        for uri in self.settings.servers:
            try:
                if voice.name not in await self.voices(uri):
                    continue
            except (OSError, TimeoutError, ConnectionError) as err:
                self._failed(uri, err)
                continue
            stream = self._from_server(uri, text, voice, language, first_deadline)
            try:
                first = await anext(stream)
            except (OSError, TimeoutError, ConnectionError, StopAsyncIteration) as err:
                self._failed(uri, err if not isinstance(err, StopAsyncIteration) else None)
                await stream.aclose()
                continue
            self._failures.pop(uri, None)
            self._all_failed = False
            if self._needs_clear:
                await self._clear_cache()
            yield first
            async for chunk in stream:
                yield chunk
            return
        self._all_failed = True
        self._fallback_served()
        raise SpeechUnavailable(f"no text-to-speech server can speak with voice {voice.name}")

    async def _from_server(
        self, uri: str, text: str, voice: Voice, language: str | None, first_deadline: float
    ) -> AsyncGenerator[SpeechChunk]:
        host, port = parse_server(uri)
        client = AsyncTcpClient(host, port)
        try:
            await asyncio.wait_for(client.connect(), self.settings.connect_timeout_ms / 1000)
            await client.write_event(
                Synthesize(
                    text=text,
                    voice=SynthesizeVoice(
                        name=voice.name, language=language, speaker=voice.speaker
                    ),
                ).event()
            )
            fmt: AudioFormat | None = None
            while True:
                if fmt is None:
                    event = await asyncio.wait_for(client.read_event(), first_deadline)
                else:
                    event = await client.read_event()
                if event is None:
                    raise ConnectionError("server closed the connection")
                if AudioStart.is_type(event.type):
                    start = AudioStart.from_event(event)
                    fmt = AudioFormat(rate=start.rate, width=start.width, channels=start.channels)
                elif AudioChunk.is_type(event.type):
                    chunk = AudioChunk.from_event(event)
                    fmt = fmt or AudioFormat(
                        rate=chunk.rate, width=chunk.width, channels=chunk.channels
                    )
                    yield SpeechChunk(
                        fmt=fmt, audio=scale_volume(chunk.audio, fmt.width, voice.volume)
                    )
                elif AudioStop.is_type(event.type):
                    return
        finally:
            await _disconnect(client)

    def _fallback_served(self) -> None:
        """Home Assistant caches whatever the endpoint sends under the reply's text, fallback
        audio included, so its cache is cleared once a server can speak again (design 6.4)."""
        self._needs_clear = True
        if self._probe is None or self._probe.done():
            self._probe = asyncio.create_task(self._recover(), name="tts-recovery")

    async def _recover(self) -> None:
        while self._needs_clear:
            await asyncio.sleep(RECOVERY_PROBE_S)
            for uri in self.settings.servers:
                self._voices.pop(uri, None)
                try:
                    await self.voices(uri)
                except (OSError, TimeoutError, ConnectionError):
                    continue
                await self._clear_cache()
                break

    async def _clear_cache(self) -> None:
        try:
            await self.host.home_assistant.command(
                "call_service", domain="tts", service="clear_cache", service_data={}
            )
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            log.warning("could not clear Home Assistant's TTS cache: %s", type(err).__name__)
            return
        self._needs_clear = False
        log.info("cleared Home Assistant's TTS cache after fallback audio")

    def _failed(self, uri: str, err: BaseException | None) -> None:
        reason = (str(err) or type(err).__name__) if err else "no audio"
        self._failures[uri] = reason
        log.warning("text-to-speech server %s failed: %s", uri, reason)


async def _disconnect(client: AsyncTcpClient) -> None:
    with contextlib.suppress(OSError, RuntimeError):
        await client.disconnect()


def _problem(err: BaseException) -> str:
    return str(err) or type(err).__name__
