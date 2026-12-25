"""A character's Wyoming endpoint: speech-to-text, conversation and text-to-speech on one port
(design 5.3, ADR-004). Home Assistant opens a new connection for each stage (spike S2).

Wyoming has no authentication, so the endpoint accepts connections only from the configured
Home Assistant addresses (ADR-012).
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
import math
import struct
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from typing import NamedTuple, Protocol, cast

from opentelemetry import trace
from opentelemetry.trace import Span, StatusCode, Tracer
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.event import Event, async_read_event, async_write_event
from wyoming.handle import Handled
from wyoming.info import (
    AsrModel,
    AsrProgram,
    Attribution,
    Describe,
    HandleModel,
    HandleProgram,
    Info,
    TtsProgram,
    TtsVoice,
)
from wyoming.tts import Synthesize

from seneschal import __version__
from seneschal.api import AudioFormat, SpeechChunk, SpeechUnavailable, SttProvider, SttSession
from seneschal.core.characters import Character
from seneschal.core.conversation import Reply
from seneschal.core.tracing import trace_id_of

log = logging.getLogger(__name__)

ATTRIBUTION = Attribution(name="Seneschal", url="https://github.com/Chris-McQuiggan/Seneschal")
CHIME_RATE = 16000

type Network = ipaddress.IPv4Network | ipaddress.IPv6Network


class ConversationHandler(Protocol):
    async def __call__(
        self,
        character: Character,
        text: str,
        *,
        language: str | None,
        conversation_id: str | None,
        device_id: str | None,
        satellite_id: str | None,
    ) -> Reply: ...


class Listener(Protocol):
    """A request's audio, copied to speaker ID as speech-to-text hears it (design 3.3)."""

    async def feed(self, audio: bytes) -> None: ...

    def heard(self, transcript: str) -> None: ...

    async def abort(self) -> None: ...


class Recorder(Protocol):
    """A request's audio, kept with its transcript by debug capture (design 13)."""

    def feed(self, audio: bytes, fmt: AudioFormat) -> None: ...

    def finish(self, text: str) -> None: ...


async def _no_listener(_character: Character, _fmt: AudioFormat) -> Listener | None:
    return None


def parse_networks(entries: Iterable[str]) -> tuple[Network, ...]:
    """Addresses or CIDR networks; a bare address is one host."""
    return tuple(ipaddress.ip_network(e.strip(), strict=False) for e in entries if e.strip())


class ProgramNames(NamedTuple):
    """The program names a character endpoint reports; Home Assistant names its entities after
    them (the entities' original names), so the core can tell its entities apart."""

    stt: str
    tts: str
    agent: str


def program_names(character: Character) -> ProgramNames:
    base = f"Seneschal - {character.name}"
    return ProgramNames(stt=base, tts=f"{base} voice", agent=f"{base} agent")


def chime(rate: int = CHIME_RATE) -> bytes:
    """A short, wordless two-note chime: the fallback when no voice can speak (design 6.4)."""
    out = bytearray()
    for freq, ms in ((660.0, 140), (880.0, 220)):
        n = rate * ms // 1000
        for i in range(n):
            envelope = min(1.0, i / (rate * 0.01)) * min(1.0, (n - i) / (rate * 0.04))
            out += struct.pack("<h", int(6000 * envelope * math.sin(2 * math.pi * freq * i / rate)))
    return bytes(out)


class CharacterEndpoint:
    """Serves one character on its own port."""

    def __init__(
        self,
        character: Character,
        *,
        allowed: tuple[Network, ...],
        stt: Callable[[], SttProvider | None],
        conversation: ConversationHandler,
        speech: Callable[[str, Character], AsyncIterator[SpeechChunk]],
        fallback: Callable[[Character], tuple[AudioFormat, bytes] | None] = lambda _c: None,
        listen: Callable[[Character, AudioFormat], Awaitable[Listener | None]] = _no_listener,
        record: Callable[[str, str], Recorder | None] = lambda _character, _trace: None,
        host: str = "0.0.0.0",
        tracer: Tracer | None = None,
    ) -> None:
        self.character = character
        self._tracer: Tracer = tracer if tracer is not None else trace.NoOpTracer()
        self._allowed = allowed
        self._stt = stt
        self._conversation = conversation
        self._speech = speech
        self._fallback = fallback
        self._listen = listen
        self._record = record
        self._host = host
        self._server: asyncio.Server | None = None
        self.refused = 0
        self.last_error = ""

    @property
    def port(self) -> int:
        if self._server is None:
            return self.character.port
        return int(self._server.sockets[0].getsockname()[1])

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._serve, self._host, self.character.port)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._server.wait_closed(), 2)
            self._server = None

    def info(self) -> Info:
        c = self.character
        langs = [c.language]
        return Info(
            asr=[
                AsrProgram(
                    name=program_names(c).stt,
                    description=f"{c.name}'s speech-to-text",
                    attribution=ATTRIBUTION,
                    installed=True,
                    version=__version__,
                    models=[
                        AsrModel(
                            name=c.id,
                            description=c.name,
                            attribution=ATTRIBUTION,
                            installed=True,
                            languages=langs,
                            version=__version__,
                        )
                    ],
                )
            ],
            tts=[
                TtsProgram(
                    name=program_names(c).tts,
                    description=f"{c.name}'s voice",
                    attribution=ATTRIBUTION,
                    installed=True,
                    version=__version__,
                    supports_synthesize_streaming=False,
                    voices=[
                        TtsVoice(
                            name=c.id,
                            description=c.name,
                            attribution=ATTRIBUTION,
                            installed=True,
                            languages=langs,
                            version=__version__,
                        )
                    ],
                )
            ],
            handle=[
                HandleProgram(
                    name=program_names(c).agent,
                    description=f"{c.name}, a Seneschal character",
                    attribution=ATTRIBUTION,
                    installed=True,
                    version=__version__,
                    models=[
                        HandleModel(
                            name=c.id,
                            description=c.name,
                            attribution=ATTRIBUTION,
                            installed=True,
                            languages=langs,
                            version=__version__,
                        )
                    ],
                )
            ],
        )

    def set_allowed(self, allowed: tuple[Network, ...]) -> None:
        """Change who may connect; connections already open are not affected."""
        self._allowed = allowed

    def allowed(self, peer: object) -> bool:
        if not self._allowed:
            return False
        if not isinstance(peer, tuple) or not peer:
            return False
        try:
            address = ipaddress.ip_address(str(peer[0]))  # pyright: ignore[reportUnknownArgumentType]
        except ValueError:
            return False
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        return any(address in net for net in self._allowed)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if not self.allowed(writer.get_extra_info("peername")):
            self.refused += 1
            log.warning(
                "character %s refused a connection from an unlisted address", self.character.id
            )
            writer.close()
            return
        session = _Connection(self, reader, writer)
        try:
            while True:
                event = await async_read_event(reader)
                if event is None or not await session.handle(event):
                    break
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        except Exception:
            log.exception("character %s connection failed", self.character.id)
        finally:
            await session.close()
            writer.close()


class _Connection:
    """One Home Assistant connection: one pipeline stage."""

    def __init__(
        self,
        endpoint: CharacterEndpoint,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        self._endpoint = endpoint
        self._reader = reader
        self._writer = writer
        self._stt: SttSession | None = None
        self._listener: Listener | None = None
        self._listening = False
        self._recorder: Recorder | None = None
        #: The request's audio, from its first frame to its transcript: speech-to-text and
        #: speaker ID are its children.
        self._listen_span: Span | None = None
        self._language: str | None = None
        self._fmt = AudioFormat(rate=16000, width=2, channels=1)

    async def write(self, event: Event) -> None:
        await async_write_event(event, self._writer)

    async def handle(self, event: Event) -> bool:
        """Handle one event; False ends the connection."""
        ep = self._endpoint
        if Describe.is_type(event.type):
            await self.write(ep.info().event())
            return True
        if Transcribe.is_type(event.type):
            self._language = Transcribe.from_event(event).language
            return True
        if AudioStart.is_type(event.type):
            start = AudioStart.from_event(event)
            self._fmt = AudioFormat(rate=start.rate, width=start.width, channels=start.channels)
            self._start_listening()
            await self._open_stt()
            return True
        if AudioChunk.is_type(event.type):
            chunk = AudioChunk.from_event(event)
            fmt = AudioFormat(rate=chunk.rate, width=chunk.width, channels=chunk.channels)
            self._start_listening()
            if self._recorder is not None:
                self._recorder.feed(chunk.audio, fmt)
            if self._stt is None:
                await self._open_stt()
            if self._stt is not None:
                await self._stt.feed(chunk.audio, fmt)
                if not self._listening:
                    with trace.use_span(self._start_listening(), end_on_exit=False):
                        await self._open_listener(fmt)
                if self._listener is not None:
                    await self._listener.feed(chunk.audio)
            return True
        if AudioStop.is_type(event.type):
            span = self._start_listening()
            with trace.use_span(span, end_on_exit=False):
                text = await self._finish_stt()
                listener, self._listener = self._listener, None
                if listener is not None:
                    # Home Assistant hangs up on a cancelled run: no request will follow.
                    if text and not self._reader.at_eof():
                        listener.heard(text)  # before Home Assistant can ask the conversation
                    else:
                        await listener.abort()
                if self._recorder is not None:
                    self._recorder.finish(text)
            self._end_listening()
            await self.write(Transcript(text=text).event())
            return False
        if Transcript.is_type(event.type):
            await self._converse(event)
            return False
        if Synthesize.is_type(event.type):
            await self._synthesize(Synthesize.from_event(event).text)
            return False
        return True

    def _start_listening(self) -> Span:
        if self._listen_span is None:
            tracer = self._endpoint._tracer  # pyright: ignore[reportPrivateUsage]
            self._listen_span = tracer.start_span(
                "listen", attributes={"seneschal.character": self._endpoint.character.id}
            )
            if (trace_id := trace_id_of(self._listen_span)) is not None:
                self._recorder = self._endpoint._record(  # pyright: ignore[reportPrivateUsage]
                    self._endpoint.character.id, trace_id
                )
        return self._listen_span

    def _end_listening(self) -> None:
        span, self._listen_span = self._listen_span, None
        self._recorder = None
        if span is not None:
            span.end()

    async def _open_stt(self) -> None:
        if self._stt is not None:
            return
        provider = self._endpoint._stt()  # pyright: ignore[reportPrivateUsage]
        if provider is None:
            return
        self._stt = await provider.open_session(self._language)

    async def _open_listener(self, fmt: AudioFormat) -> None:
        """Copy the audio to speaker ID; any failure leaves the person unknown, nothing else."""
        self._listening = True
        ep = self._endpoint
        try:
            self._listener = await ep._listen(ep.character, fmt)  # pyright: ignore[reportPrivateUsage]
        except Exception:
            log.exception("speaker ID could not listen")
            self._listener = None

    async def _finish_stt(self) -> str:
        if self._stt is None:
            log.warning("no speech-to-text module is running")
            return ""
        tracer = self._endpoint._tracer  # pyright: ignore[reportPrivateUsage]
        with tracer.start_as_current_span(
            "stt", attributes={"seneschal.character": self._endpoint.character.id}
        ) as span:
            try:
                return await self._stt.finish()
            except Exception as err:
                log.warning("speech-to-text failed: %s", type(err).__name__)
                span.set_status(StatusCode.ERROR)
                span.set_attribute("error.type", type(err).__qualname__)
                return ""
            finally:
                self._stt = None

    async def _converse(self, event: Event) -> None:
        ep = self._endpoint
        transcript = Transcript.from_event(event)
        raw = event.data.get("context") if event.data else None
        ctx = cast(dict[str, object], raw) if isinstance(raw, dict) else {}
        reply = await ep._conversation(  # pyright: ignore[reportPrivateUsage]
            ep.character,
            transcript.text,
            language=transcript.language,
            conversation_id=_opt_str(ctx.get("conversation_id")),
            device_id=_opt_str(ctx.get("device_id")),
            satellite_id=_opt_str(ctx.get("satellite_id")),
        )
        context: dict[str, object] = {}
        if conversation_id := _opt_str(ctx.get("conversation_id")):
            context["conversation_id"] = conversation_id
        await self.write(
            Handled(
                text=reply.text,
                context=context or None,
                continue_conversation=reply.continue_conversation,
            ).event()
        )

    async def _synthesize(self, text: str) -> None:
        ep = self._endpoint
        with ep._tracer.start_as_current_span(  # pyright: ignore[reportPrivateUsage]
            "tts", attributes={"seneschal.character": ep.character.id}
        ) as span:
            fallback = await self._speak(text)
            span.set_attribute("seneschal.fallback", fallback)

    async def _speak(self, text: str) -> bool:
        """Stream the speech; True if the fallback line had to be sent instead."""
        ep = self._endpoint
        started = False
        try:
            async for chunk in ep._speech(text, ep.character):  # pyright: ignore[reportPrivateUsage]
                if not started:
                    f = chunk.fmt
                    await self.write(
                        AudioStart(rate=f.rate, width=f.width, channels=f.channels).event()
                    )
                    started = True
                f = chunk.fmt
                await self.write(
                    AudioChunk(
                        rate=f.rate, width=f.width, channels=f.channels, audio=chunk.audio
                    ).event()
                )
        except SpeechUnavailable:
            if not started:
                await self._send_fallback()
                return True
        if not started:
            await self._send_fallback()
            return True
        await self.write(AudioStop().event())
        return False

    async def _send_fallback(self) -> None:
        """The character's pre-rendered line, or the chime before one exists (design 6.4)."""
        ep = self._endpoint
        line = ep._fallback(ep.character)  # pyright: ignore[reportPrivateUsage]
        if line is None:
            fmt, audio = AudioFormat(rate=CHIME_RATE, width=2, channels=1), chime()
        else:
            fmt, audio = line
        step = 2048 * fmt.width * fmt.channels
        await self.write(AudioStart(rate=fmt.rate, width=fmt.width, channels=fmt.channels).event())
        for i in range(0, len(audio), step):
            await self.write(
                AudioChunk(
                    rate=fmt.rate, width=fmt.width, channels=fmt.channels, audio=audio[i : i + step]
                ).event()
            )
        await self.write(AudioStop().event())

    async def close(self) -> None:
        self._end_listening()
        if self._listener is not None:
            with contextlib.suppress(Exception):
                await self._listener.abort()
            self._listener = None
        if self._stt is not None:
            with contextlib.suppress(Exception):
                await self._stt.abort()
            self._stt = None


def _opt_str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None
