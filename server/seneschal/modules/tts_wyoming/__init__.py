"""`core.tts.wyoming`: text-to-speech through upstream Wyoming servers that have the character's
voice (design 7.2, docs/modules/tts-wyoming.md).

The first server that has the voice speaks; if it fails before its first audio, the next one
is asked. Audio streams back as it arrives, with the character's volume applied. If none can
speak in that voice, a reply is spoken in another voice of the same language (design 6.4).
"""

from __future__ import annotations

import array
import asyncio
import contextlib
import logging
import re
import sys
import time
from collections.abc import AsyncGenerator, AsyncIterator, Sequence
from typing import Annotated
from urllib.parse import urlparse

from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncTcpClient
from wyoming.error import Error
from wyoming.event import Event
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
#: How long after fallback audio to look for the voice again: at first, and at most, since the
#: wait doubles each time.
RECOVERY_PROBE_S = 10.0
RECOVERY_PROBE_MAX_S = 300.0
#: The longest silence between two pieces of a reply before its server counts as stuck.
STALL_S = 15.0


def parse_server(uri: str) -> tuple[str, int]:
    parsed = urlparse(uri)
    if parsed.scheme != "tcp" or not parsed.hostname or parsed.port is None:
        raise ValueError(f"not a tcp://host:port URI: {uri}")
    return parsed.hostname, parsed.port


def _refusal(event: Event) -> ConnectionError:
    """What to report of a server's `error` event: its code, never its text, which may repeat
    what was said."""
    code = str(event.data.get("code") or "")
    named = f" ({code})" if re.fullmatch(r"[\w.-]{1,40}", code) else ""
    return ConnectionError(f"the server reported an error{named}; its own log says more")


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
        #: Voices, by name, whose replies got a substitute or fallback audio, which Home Assistant
        #: has cached since, each with the language it was asked to speak.
        self._missed: dict[str, tuple[Voice, str | None]] = {}
        #: Voices last asked for that no server offers, though each one answered.
        self._unoffered: set[str] = set()
        #: The voice that last stood in for each voice that could not speak.
        self._substitutes: dict[str, str] = {}
        self._probe: asyncio.Task[None] | None = None
        self._ready: tuple[ReadyVoice, ...] = ()
        self._reachable: dict[str, bool] = {}
        self._watch: asyncio.Task[None] | None = None
        self._readying: set[asyncio.Task[None]] = set()

    @classmethod
    def manifest(cls) -> Manifest:
        return Manifest(
            id="core.tts.wyoming",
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
            return Health.not_set_up("no text-to-speech server is configured")
        if self._all_failed:
            return Health.down("no text-to-speech server could speak the last reply")
        problems: list[str] = []
        first = self.settings.servers[0]
        if first in self._failures:
            problems.append(f"{first} failed ({self._failures[first]}); using the next")
        for name in sorted({v.voice.name for v in self._ready}):
            substitute = self._substitutes.get(name)
            if name not in self._unoffered and substitute is None:
                continue
            problem = (
                f"no server has the voice {name}"
                if name in self._unoffered
                else f"no server can speak with the voice {name}"
            )
            problems.append(f"{problem}, so {substitute} is used" if substitute else problem)
        return Health.degraded("; ".join(problems)) if problems else Health.ok()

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
        await self._spoke(voice)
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

    def synthesize(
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
        return self._speak(text, voice, language, first_deadline, substitute=False)

    def synthesize_or_substitute(
        self, text: str, voice: Voice, language: str | None
    ) -> AsyncIterator[SpeechChunk]:
        first_deadline = self.settings.first_audio_timeout_ms / 1000
        return self._speak(text, voice, language, first_deadline, substitute=True)

    async def _speak(
        self,
        text: str,
        voice: Voice,
        language: str | None,
        first_deadline: float,
        *,
        substitute: bool,
    ) -> AsyncGenerator[SpeechChunk]:
        answering: list[str] = []  # servers that may speak in another voice
        refused: list[str] = []  # those that have the voice, but could not speak in it
        failed = False
        for uri in self.settings.servers:
            try:
                if voice.name not in await self.voices(uri):
                    answering.append(uri)
                    continue
            except (OSError, TimeoutError, ConnectionError) as err:
                self._failed(uri, err)
                failed = True
                continue
            opened = await self._open(uri, text, voice, language, first_deadline)
            if opened is None:
                refused.append(uri)
                failed = True
                continue
            await self._spoke(voice)
            async for chunk in self._stream(uri, *opened):
                yield chunk
            return
        # One voice that no server has says nothing about how the servers are.
        if not failed:
            self._unoffered.add(voice.name)
        self._fallback_served(voice, language)
        if substitute:
            for uri, name in await self._stand_ins(voice.name, language, [*answering, *refused]):
                other = Voice(name=name, volume=voice.volume)
                opened = await self._open(uri, text, other, language, first_deadline)
                if opened is None:
                    failed = True
                    continue
                self._all_failed = False
                if self._substitutes.get(voice.name) != name:
                    log.warning("voice %s cannot speak; using %s", voice.name, name)
                self._substitutes[voice.name] = name
                async for chunk in self._stream(uri, *opened):
                    yield chunk.model_copy(update={"substitute": name})
                return
            self._substitutes.pop(voice.name, None)
        if failed:
            self._all_failed = True
        raise SpeechUnavailable(f"no text-to-speech server can speak with voice {voice.name}")

    async def _open(
        self, uri: str, text: str, voice: Voice, language: str | None, first_deadline: float
    ) -> tuple[SpeechChunk, AsyncGenerator[SpeechChunk]] | None:
        """The first piece of the speech and the rest of it; None if the server cannot speak."""
        stream = self._from_server(uri, text, voice, language, first_deadline)
        try:
            first = await anext(stream)
        except (OSError, TimeoutError, ConnectionError, StopAsyncIteration) as err:
            self._failed(uri, err if not isinstance(err, StopAsyncIteration) else None)
            await stream.aclose()
            return None
        self._failures.pop(uri, None)
        return first, stream

    async def _stream(
        self, uri: str, first: SpeechChunk, rest: AsyncGenerator[SpeechChunk]
    ) -> AsyncGenerator[SpeechChunk]:
        yield first
        try:
            async for chunk in rest:
                yield chunk
        except (OSError, TimeoutError) as err:
            # Part of the reply has gone out, so no other server can take over.
            self._failed(uri, err)
            raise ConnectionError(f"{uri} stopped partway through a reply") from err

    async def _stand_ins(
        self, voice: str, language: str | None, servers: Sequence[str]
    ) -> list[tuple[str, str]]:
        """The best installed voice for `language` on each of `servers`, best first, as server and
        voice. The one already standing in for `voice` comes first, so that a character does not
        change voice between replies; then those no other character speaks with."""
        if language is None:
            return []
        wanted = _locale(language)
        taken = {v.voice.name for v in self._ready} | {
            name for missing, name in self._substitutes.items() if missing != voice
        }
        ranked: list[tuple[bool, bool, bool, bool, str, int]] = []
        for i, uri in enumerate(servers):
            try:
                options = await self._catalogue(uri)
            except (OSError, TimeoutError, ConnectionError):
                continue
            # A server that has just failed to speak is asked last.
            has_voice = any(option.name == voice for option in options)
            own: list[tuple[bool, bool, bool, bool, str, int]] = []
            for option in options:
                locales = [_locale(spoken) for spoken in option.languages]
                if (
                    option.name == voice
                    or not option.installed
                    or wanted[0] not in {spoken[0] for spoken in locales}
                ):
                    continue
                current = option.name == self._substitutes.get(voice)
                own.append(
                    (
                        has_voice,
                        not current,
                        option.name in taken,
                        wanted not in locales,
                        option.name,
                        i,
                    )
                )
            if own:
                ranked.append(min(own))
        return [(servers[i], name) for *_, name, i in sorted(ranked)]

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
            # Until the first audio, not only the message that announces it.
            first_by = time.monotonic() + first_deadline
            speaking = False
            while True:
                wait_s = STALL_S if speaking else max(first_by - time.monotonic(), 0)
                event = await asyncio.wait_for(client.read_event(), wait_s)
                if event is None:
                    raise ConnectionError("server closed the connection")
                if Error.is_type(event.type):
                    raise _refusal(event)
                if AudioStart.is_type(event.type):
                    start = AudioStart.from_event(event)
                    fmt = AudioFormat(rate=start.rate, width=start.width, channels=start.channels)
                elif AudioChunk.is_type(event.type):
                    chunk = AudioChunk.from_event(event)
                    fmt = fmt or AudioFormat(
                        rate=chunk.rate, width=chunk.width, channels=chunk.channels
                    )
                    speaking = True
                    yield SpeechChunk(
                        fmt=fmt, audio=scale_volume(chunk.audio, fmt.width, voice.volume)
                    )
                elif AudioStop.is_type(event.type):
                    return
        finally:
            await _disconnect(client)

    async def _spoke(self, voice: Voice) -> None:
        """`voice` can speak: forget that it could not, and have Home Assistant forget what it
        cached meanwhile."""
        self._all_failed = False
        self._unoffered.discard(voice.name)
        if self._substitutes.pop(voice.name, None):
            log.info("voice %s can speak again", voice.name)
        if voice.name in self._missed:
            await self._clear_cache()

    def _fallback_served(self, voice: Voice, language: str | None) -> None:
        """Home Assistant caches whatever the endpoint sends under the reply's text, fallback
        audio or a substitute voice included, so its cache is cleared once a server can speak
        with that voice again (design 6.4)."""
        self._missed[voice.name] = (voice, language)
        if self._probe is None or self._probe.done():
            self._probe = asyncio.create_task(self._recover(), name="tts-recovery")

    async def _recover(self) -> None:
        """Try the missed voices until one speaks, which clears the cache. Being listed is not
        enough: a server can list a voice it then fails to fetch or load."""
        wait_s = RECOVERY_PROBE_S
        timeout_s = self.settings.ready_timeout_ms / 1000
        while self._missed:
            await asyncio.sleep(wait_s)
            wait_s = min(wait_s * 2, RECOVERY_PROBE_MAX_S)
            for uri in self.settings.servers:
                self._voices.pop(uri, None)
            for voice, language in list(self._missed.values()):
                text = next((v.text for v in self._ready if v.voice.name == voice.name), voice.name)
                for uri in self.settings.servers:
                    check = await self._check(uri, text, voice, language, timeout_s, refresh=False)
                    if check.ready:
                        break

    async def _clear_cache(self) -> None:
        try:
            await self.host.home_assistant.command(
                "call_service", domain="tts", service="clear_cache", service_data={}
            )
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            log.warning("could not clear Home Assistant's TTS cache: %s", type(err).__name__)
            return
        self._missed.clear()
        log.info("cleared Home Assistant's TTS cache after fallback audio")

    def _failed(self, uri: str, err: BaseException | None) -> None:
        reason = (str(err) or type(err).__name__) if err else "no audio"
        self._failures[uri] = reason
        log.warning("text-to-speech server %s failed: %s", uri, reason)


def _locale(language: str) -> tuple[str, str]:
    """The language and region of a tag such as `en-GB` or `en_GB`; the region may be empty."""
    base, _, region = language.lower().replace("_", "-").partition("-")
    return base, region


async def _disconnect(client: AsyncTcpClient) -> None:
    with contextlib.suppress(OSError, RuntimeError):
        await client.disconnect()


def _problem(err: BaseException) -> str:
    return str(err) or type(err).__name__
