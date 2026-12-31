"""`core.stt.wyoming`: speech-to-text through upstream Wyoming servers, in order
(design 7.1, docs/modules/stt-wyoming.md).

Audio is passed on as it arrives and kept in memory for the utterance, so that a server that
fails before its transcript can be replaced by the next one with the same audio.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from typing import Annotated
from urllib.parse import urlparse

from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncTcpClient
from wyoming.error import Error
from wyoming.event import Event

from seneschal import __version__
from seneschal.api import (
    MODULE_API_VERSION,
    AudioFormat,
    Health,
    Manifest,
    Module,
    ModuleHost,
)

log = logging.getLogger(__name__)


class TranscriptionUnavailable(Exception):
    """No upstream server produced a transcript."""


def parse_server(uri: str) -> tuple[str, int]:
    parsed = urlparse(uri)
    if parsed.scheme != "tcp" or not parsed.hostname or parsed.port is None:
        raise ValueError(f"not a tcp://host:port URI: {uri}")
    return parsed.hostname, parsed.port


def _server(uri: str) -> str:
    parse_server(uri)
    return uri


def _refusal(event: Event) -> ConnectionError:
    """What to report of a server's `error` event: its code, never its text, which may repeat
    what was said."""
    code = str(event.data.get("code") or "")
    named = f" ({code})" if re.fullmatch(r"[\w.-]{1,40}", code) else ""
    return ConnectionError(f"the server reported an error{named}; its own log says more")


class WyomingSttSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    servers: tuple[Annotated[str, AfterValidator(_server)], ...] = ()
    language: str | None = None
    connect_timeout_ms: int = Field(default=1000, ge=50)
    transcribe_timeout_ms: int = Field(default=8000, ge=100)


class _Upstream:
    """One connection to one upstream server for one utterance."""

    def __init__(self, uri: str, settings: WyomingSttSettings) -> None:
        host, port = parse_server(uri)
        self.uri = uri
        self._client = AsyncTcpClient(host, port)
        self._settings = settings
        self._started = False

    async def connect(self, language: str | None) -> None:
        await asyncio.wait_for(self._client.connect(), self._settings.connect_timeout_ms / 1000)
        await self._client.write_event(Transcribe(language=language).event())

    async def send(self, audio: bytes, fmt: AudioFormat) -> None:
        if not self._started:
            await self._client.write_event(
                AudioStart(rate=fmt.rate, width=fmt.width, channels=fmt.channels).event()
            )
            self._started = True
        await self._client.write_event(
            AudioChunk(rate=fmt.rate, width=fmt.width, channels=fmt.channels, audio=audio).event()
        )

    async def finish(self) -> str:
        await self._client.write_event(AudioStop().event())
        deadline = self._settings.transcribe_timeout_ms / 1000
        async with asyncio.timeout(deadline):
            while True:
                event = await self._client.read_event()
                if event is None:
                    raise ConnectionError("server closed the connection")
                if Error.is_type(event.type):
                    raise _refusal(event)
                if Transcript.is_type(event.type):
                    return Transcript.from_event(event).text.strip()

    async def close(self) -> None:
        with contextlib.suppress(OSError, RuntimeError):
            await self._client.disconnect()


class WyomingSttSession:
    """One utterance: forwards audio to the current server and fails over with a replay."""

    def __init__(self, stt: WyomingStt, language: str | None) -> None:
        self._stt = stt
        self._language = stt.settings.language or language
        self._buffer: list[tuple[bytes, AudioFormat]] = []
        self._upstream: _Upstream | None = None
        self._order = list(stt.settings.servers)

    async def _next_upstream(self) -> _Upstream | None:
        while self._order:
            uri = self._order.pop(0)
            upstream = _Upstream(uri, self._stt.settings)
            try:
                await upstream.connect(self._language)
                for audio, fmt in self._buffer:
                    await upstream.send(audio, fmt)
            except (OSError, TimeoutError, ConnectionError, ValueError) as err:
                self._stt.server_failed(uri, err)
                await upstream.close()
                continue
            return upstream
        return None

    async def feed(self, audio: bytes, fmt: AudioFormat) -> None:
        self._buffer.append((audio, fmt))
        if self._upstream is None:
            self._upstream = await self._next_upstream()
            return  # the buffer, including this chunk, was replayed
        try:
            await self._upstream.send(audio, fmt)
        except (OSError, ConnectionError) as err:
            self._stt.server_failed(self._upstream.uri, err)
            await self._upstream.close()
            self._upstream = await self._next_upstream()

    async def finish(self) -> str:
        if self._upstream is None:
            self._upstream = await self._next_upstream()
        while self._upstream is not None:
            current = self._upstream
            try:
                text = await current.finish()
            except (OSError, TimeoutError, ConnectionError) as err:
                self._stt.server_failed(current.uri, err)
                await current.close()
                self._upstream = await self._next_upstream()
                continue
            await current.close()
            self._stt.server_ok(current.uri)
            return text
        self._stt.all_failed()
        raise TranscriptionUnavailable("no speech-to-text server answered")

    async def abort(self) -> None:
        if self._upstream is not None:
            await self._upstream.close()
            self._upstream = None


class WyomingStt(Module[WyomingSttSettings]):
    settings_model = WyomingSttSettings

    def __init__(self, host: ModuleHost, settings: WyomingSttSettings) -> None:
        super().__init__(host, settings)
        self._failures: dict[str, str] = {}
        self._all_failed = False

    @classmethod
    def manifest(cls) -> Manifest:
        return Manifest(
            id="core.stt.wyoming",
            version=__version__,
            api=MODULE_API_VERSION,
            kinds=("stt",),
            network=("{setting: servers}",),
            locales=("*",),
        )

    async def open_session(self, language: str | None) -> WyomingSttSession:
        return WyomingSttSession(self, language)

    async def test_server(
        self, uri: str, audio: bytes, fmt: AudioFormat, language: str | None, timeout_s: float
    ) -> str:
        """One server's transcript of a sample. How it did is not counted in its health. A server
        may load its model first, so the caller gives the wait."""
        settings = self.settings.model_copy(update={"transcribe_timeout_ms": timeout_s * 1000})
        upstream = _Upstream(uri, settings)
        try:
            await upstream.connect(self.settings.language or language)
            step = fmt.rate * fmt.width * fmt.channels // 10  # a tenth of a second, as HA sends it
            for start in range(0, len(audio), step):
                await upstream.send(audio[start : start + step], fmt)
            return await upstream.finish()
        finally:
            await upstream.close()

    def server_failed(self, uri: str, err: BaseException) -> None:
        reason = str(err) or type(err).__name__
        self._failures[uri] = reason
        log.warning("speech-to-text server %s failed: %s", uri, reason)

    def server_ok(self, uri: str) -> None:
        self._failures.pop(uri, None)
        self._all_failed = False

    def all_failed(self) -> None:
        self._all_failed = True

    def server_states(self) -> dict[str, bool]:
        return {uri: uri not in self._failures for uri in self.settings.servers}

    def health(self) -> Health:
        if not self.settings.servers:
            return Health.not_set_up("no speech-to-text server is configured")
        if self._all_failed:
            return Health.down("no speech-to-text server answered the last request")
        first = self.settings.servers[0]
        if first in self._failures:
            return Health.degraded(f"{first} failed ({self._failures[first]}); using the next")
        return Health.ok()
