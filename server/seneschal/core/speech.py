"""What an upstream Wyoming server offers, for the panel's Speech page (ADR-014): it is asked
with Wyoming's `describe`, as the speech modules ask it, and answers with its programs. Servers
are also found on the LAN for the administrator to add (the setup wizard's "finding Wyoming
servers"): those announced over zeroconf, as Wyoming servers started with `--zeroconf` are, and
the usual addresses of the compose file's and Home Assistant's speech servers."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
import re
import socket
import sys
import time
from array import array
from collections.abc import Awaitable, Callable, Iterable
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict
from wyoming.client import AsyncTcpClient
from wyoming.info import Describe, Info

from seneschal.api import AudioFormat, SttTester
from seneschal.modules.stt_wyoming import parse_server

log = logging.getLogger(__name__)

#: How long a server has to answer `describe`. A server that can download voices lists them all,
#: which can be a large reply.
DESCRIBE_TIMEOUT_S = 5.0
#: It closed the connection, or sent what the client cannot read: a web server, for example.
NOT_WYOMING = "it did not answer as a Wyoming server"
#: The most voice or model names kept for each program.
NAMES_MAX = 50


#: Said to a speech-to-text server to test it, by a character's own voice.
SAMPLE = "Turn on the kitchen light"
#: What Home Assistant sends speech-to-text servers: 16 kHz, 16-bit, mono.
SPOKEN = AudioFormat(rate=16000, width=2, channels=1)
#: Quiet before and after the sample, as a satellite's audio has.
_QUIET = bytes(SPOKEN.rate * SPOKEN.width * 3 // 10)


class TranscriptionTest(BaseModel):
    """What a speech-to-text server made of the sample."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    said: str
    #: Null when it gave no transcript.
    heard: str | None = None
    #: Whether it heard what was said, but for case and punctuation.
    correct: bool = False
    ms: int = 0
    problem: str = ""


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.casefold())


def as_home_assistant_sends(audio: bytes, fmt: AudioFormat) -> bytes:
    """Synthesised audio as SPOKEN, with quiet around it. Straight lines between samples are
    enough for speech to be understood; it is never heard. Raises ValueError unless 16-bit."""
    if fmt.width != SPOKEN.width:
        raise ValueError(f"{fmt.width * 8}-bit audio")
    samples = array("h")
    samples.frombytes(audio[: len(audio) - len(audio) % (fmt.width * fmt.channels)])
    if sys.byteorder == "big":
        samples.byteswap()
    mono = [
        sum(samples[i : i + fmt.channels]) // fmt.channels
        for i in range(0, len(samples), fmt.channels)
    ]
    out = array("h")
    for n in range(len(mono) * SPOKEN.rate // fmt.rate):
        at, part = divmod(n * fmt.rate, SPOKEN.rate)
        after = mono[min(at + 1, len(mono) - 1)]
        out.append(mono[at] + (after - mono[at]) * part // SPOKEN.rate)
    if sys.byteorder == "big":
        out.byteswap()
    return _QUIET + out.tobytes() + _QUIET


async def test_transcription(
    tester: SttTester, uri: str, audio: bytes, language: str, timeout_s: float
) -> TranscriptionTest:
    """Have a server transcribe SAMPLE, spoken as `audio` in the SPOKEN format."""
    started = time.monotonic()
    try:
        heard = await tester.test_server(uri, audio, SPOKEN, language, timeout_s)
    except TimeoutError:
        return TranscriptionTest(said=SAMPLE, problem="did not answer in time")
    except OSError as err:
        return TranscriptionTest(said=SAMPLE, problem=err.strerror or str(err))
    except Exception as err:
        log.info("%s did not transcribe as a Wyoming server: %s", uri, err)
        return TranscriptionTest(said=SAMPLE, problem=NOT_WYOMING)
    return TranscriptionTest(
        said=SAMPLE,
        heard=heard,
        correct=_words(heard) == _words(SAMPLE),
        ms=round((time.monotonic() - started) * 1000),
    )


class ProgramInfo(BaseModel):
    """A speech-to-text or text-to-speech program a server runs."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    description: str = ""
    version: str | None = None
    languages: list[str]
    #: How many models (speech-to-text) or voices (text-to-speech) it offers, installed or not.
    count: int
    installed: int
    #: The first NAMES_MAX of their names.
    names: list[str]


class ServerInfo(BaseModel):
    """What a server said of itself, or why it could not be asked."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    uri: str
    reachable: bool
    problem: str = ""
    stt: list[ProgramInfo] = []
    tts: list[ProgramInfo] = []


def _program(
    name: str,
    description: str | None,
    version: str | None,
    items: list[tuple[str, list[str], bool]],
) -> ProgramInfo:
    languages = sorted({lang for _, langs, _ in items for lang in langs})
    return ProgramInfo(
        name=name,
        description=description or "",
        version=version,
        languages=languages,
        count=len(items),
        installed=sum(1 for *_, installed in items if installed),
        names=[n for n, *_ in items[:NAMES_MAX]],
    )


#: Programs Seneschal's own character endpoints describe; never offered as upstream servers.
OWN_ATTRIBUTION = "Seneschal"


def summarise(uri: str, info: Info) -> ServerInfo:
    """A server's speech programs, leaving out any of Seneschal's own (a character endpoint, of
    this install or another, is not an upstream server)."""
    asr = [p for p in info.asr if p.attribution.name != OWN_ATTRIBUTION]
    voices = [p for p in info.tts if p.attribution.name != OWN_ATTRIBUTION]
    stt = [
        _program(
            p.name,
            p.description,
            p.version,
            [(m.name, list(m.languages), bool(m.installed)) for m in p.models],
        )
        for p in asr
    ]
    tts = [
        _program(
            p.name,
            p.description,
            p.version,
            [(v.name, list(v.languages), bool(v.installed)) for v in p.voices],
        )
        for p in voices
    ]
    return ServerInfo(uri=uri, reachable=True, stt=stt, tts=tts)


async def describe(uri: str, timeout_s: float | None = None) -> ServerInfo:
    """Ask a server what it offers. Raises ValueError for a URI that is not `tcp://host:port`;
    a server that cannot be reached, or does not answer in time, gives `reachable` False."""
    host, port = parse_server(uri)
    client = AsyncTcpClient(host, port)
    try:
        async with asyncio.timeout(DESCRIBE_TIMEOUT_S if timeout_s is None else timeout_s):
            await client.connect()
            await client.write_event(Describe().event())
            while True:
                event = await client.read_event()
                if event is None:
                    return ServerInfo(uri=uri, reachable=False, problem=NOT_WYOMING)
                if Info.is_type(event.type):
                    return summarise(uri, Info.from_event(event))
    except TimeoutError:
        return ServerInfo(uri=uri, reachable=False, problem="did not answer in time")
    except OSError as err:
        return ServerInfo(uri=uri, reachable=False, problem=err.strerror or type(err).__name__)
    except Exception as err:
        # JSON, but not Wyoming's.
        log.info("%s did not answer as a Wyoming server: %s", uri, err)
        return ServerInfo(uri=uri, reachable=False, problem=NOT_WYOMING)
    finally:
        with contextlib.suppress(Exception):
            await client.disconnect()


#: How long the LAN is browsed for announced servers, and how long each found one has to answer.
BROWSE_S = 3.0
FOUND_DESCRIBE_S = 2.0
#: How long an announced service has to give its address.
RESOLVE_MS = 1000
SERVICE_TYPE = "_wyoming._tcp.local."
#: The ports the compose file's and Home Assistant's Whisper and Piper servers listen on.
STT_PORT = 10300
TTS_PORT = 10200

Source = Literal["zeroconf", "compose", "home_assistant"]


class FoundServer(BaseModel):
    """A speech server found on the LAN, with what it offers."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: How it was found: announced over zeroconf, or at the compose file's or Home Assistant's
    #: usual address.
    source: Source
    #: The announced name, if any.
    name: str = ""
    info: ServerInfo
    #: The same server's other addresses: by IP address, and as found or in use already.
    also: tuple[str, ...] = ()


type Browse = Callable[[float], Awaitable[list[tuple[str, str]]]]


async def browse_zeroconf(seconds: float) -> list[tuple[str, str]]:
    """The Wyoming services announced on the LAN, as (name, tcp URI), leaving out Seneschal's
    own character endpoints. Multicast does not leave a container's bridge network, so in a
    container this finds only what host networking lets it see."""
    from zeroconf import IPVersion, ServiceStateChange  # noqa: PLC0415 - only when browsing
    from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf  # noqa: PLC0415

    names: set[str] = set()

    def changed(**kwargs: Any) -> None:
        if kwargs.get("state_change") is ServiceStateChange.Added:
            names.add(str(kwargs["name"]))

    async def resolve(zc: AsyncZeroconf, name: str) -> tuple[str, str] | None:
        info = AsyncServiceInfo(SERVICE_TYPE, name)
        if not await info.async_request(zc.zeroconf, RESOLVE_MS) or b"seneschal" in info.properties:
            return None
        addresses = info.parsed_addresses(IPVersion.V4Only)
        if not addresses or not info.port:
            return None
        return name.removesuffix("." + SERVICE_TYPE), f"tcp://{addresses[0]}:{info.port}"

    try:
        zc = AsyncZeroconf(ip_version=IPVersion.V4Only)
        try:
            browser = AsyncServiceBrowser(zc.zeroconf, SERVICE_TYPE, handlers=[changed])
            await asyncio.sleep(seconds)
            await browser.async_cancel()
            found = await asyncio.gather(*(resolve(zc, name) for name in sorted(names)))
        finally:
            await zc.async_close()
    except Exception as err:  # a host with no multicast, or no network at all
        log.warning("could not browse the LAN for Wyoming servers: %s", err)
        return []
    return [f for f in found if f]


def usual_addresses(ha_host: str | None) -> list[tuple[Source, str]]:
    """Where speech servers usually listen: the compose file's services by name, and Home
    Assistant's host, where the Whisper and Piper apps listen once their ports are published."""
    found: list[tuple[Source, str]] = [
        ("compose", f"tcp://whisper:{STT_PORT}"),
        ("compose", f"tcp://piper:{TTS_PORT}"),
    ]
    if ha_host:
        found.append(("home_assistant", _uri(ha_host, STT_PORT)))
        found.append(("home_assistant", _uri(ha_host, TTS_PORT)))
    return found


def _uri(host: str, port: int) -> str:
    return f"tcp://[{host}]:{port}" if ":" in host else f"tcp://{host}:{port}"


def _is_ip(uri: str) -> bool:
    try:
        ipaddress.ip_address(parse_server(uri)[0])
    except ValueError:
        return False
    return True


async def ip_uris(uri: str) -> frozenset[str]:
    """The URI by each IP address its host has; empty if the name is not found in time."""
    try:
        host, port = parse_server(uri)
        async with asyncio.timeout(FOUND_DESCRIBE_S):
            found = await asyncio.get_running_loop().getaddrinfo(
                host, port, type=socket.SOCK_STREAM
            )
    except (OSError, ValueError):  # a TimeoutError is an OSError
        return frozenset()
    return frozenset(_uri(str(address[0]), port) for *_, address in found)


async def discover(
    ha_host: str | None,
    known: Iterable[str] = (),
    browse: Browse | None = None,
    describe_one: Callable[[str, float], Awaitable[ServerInfo]] | None = None,
) -> list[FoundServer]:
    """The speech servers that answer on the LAN, each asked what it offers; servers that do not
    answer, or offer no speech of their own (Seneschal's endpoints), are left out.

    Servers with an IP address and port in common are one server, given by its host name if it was
    found by one, as an IP address may change. `known` are the servers already in use, so that one
    found by another address is recognised."""
    browse = browse or browse_zeroconf
    describe_one = describe_one or describe
    candidates: dict[str, tuple[Source, str]] = {}
    for name, uri in await browse(BROWSE_S):
        candidates.setdefault(uri, ("zeroconf", name))
    for source, uri in usual_addresses(ha_host):
        candidates.setdefault(uri, (source, ""))
    uris = list(candidates)
    known = list(known)
    infos, ips, known_ips = await asyncio.gather(
        asyncio.gather(*(describe_one(u, FOUND_DESCRIBE_S) for u in uris)),
        asyncio.gather(*(ip_uris(u) for u in uris)),
        asyncio.gather(*(ip_uris(u) for u in known)),
    )
    answered = [
        (info, addresses)
        for info, addresses in zip(infos, ips, strict=True)
        if info.reachable and (info.stt or info.tts)
    ]
    found: list[FoundServer] = []
    # Names first, so that each server keeps its name.
    for info, addresses in sorted(answered, key=lambda a: _is_ip(a[0].uri)):
        source, name = candidates[info.uri]
        same = next((i for i, f in enumerate(found) if addresses & {f.info.uri, *f.also}), None)
        if same is None:
            also = addresses | {
                k for k, theirs in zip(known, known_ips, strict=True) if addresses & theirs
            }
            found.append(
                FoundServer(
                    source=source, name=name, info=info, also=tuple(sorted(also - {info.uri}))
                )
            )
            continue
        kept = found[same]
        also = {*kept.also, *addresses, info.uri} - {kept.info.uri}
        update: dict[str, object] = {"also": tuple(sorted(also))}
        if source == "zeroconf" and kept.source != "zeroconf":
            update |= {"source": source, "name": name}
        found[same] = kept.model_copy(update=update)
    return found


# --- Setup profiles (ADR-013 point 4) ---------------------------------------------------------
#
# The setup wizard asks where speech runs, in plain words, and fills in both modules' server
# lists from what answers: `all_local` uses the speech servers on the core's own host (the
# compose file's `whisper` and `piper`, or servers on the host itself); `remote_speech` uses those
# on another host first, keeping this host's as the fallback when asked to.

Profile = Literal["all_local", "remote_speech"]


class ProfilePlan(BaseModel):
    """The servers a profile would use, in order, and what was tried and did not answer."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    profile: Profile
    #: The other host, for `remote_speech`, as it was understood.
    host: str = ""
    #: Whether that host is Home Assistant's, whose Whisper and Piper apps publish no ports
    #: until their Network settings give them one.
    home_assistant: bool = False
    stt: list[ServerInfo]
    tts: list[ServerInfo]
    #: Addresses that were tried and did not answer, or answered with no speech.
    missed: list[ServerInfo]


def local_addresses() -> list[str]:
    """Where this host's speech servers listen: the compose file's services by name, or the host
    itself when the core runs outside a container or with host networking."""
    return [
        f"tcp://whisper:{STT_PORT}",
        f"tcp://piper:{TTS_PORT}",
        _uri("127.0.0.1", STT_PORT),
        _uri("127.0.0.1", TTS_PORT),
    ]


def host_of(text: str) -> str:
    """The host in what a person typed: a name, an address, or a URL such as Home Assistant's.
    Raises ValueError when there is none."""
    text = text.strip()
    if "://" in text:
        text = urlsplit(text).hostname or ""
    elif text.startswith("[") and "]" in text:
        text = text[1 : text.index("]")]
    elif text.count(":") == 1:
        text = text.split(":", 1)[0]
    if not text or any(c.isspace() or c in "/?#@[]" for c in text):
        raise ValueError("no host")
    return text.lower()


async def plan_profile(
    profile: Profile,
    host: str = "",
    *,
    keep_local: bool = True,
    ha_host: str | None = None,
    describe_one: Callable[[str, float], Awaitable[ServerInfo]] | None = None,
    resolve: Callable[[str], Awaitable[frozenset[str]]] | None = None,
) -> ProfilePlan:
    """What a profile would use, each server asked what it offers. A server with two of the
    addresses is given once, by the first. Raises ValueError for a `remote_speech` plan without a
    host."""
    describe_one = describe_one or describe
    resolve = resolve or ip_uris
    remote = ""
    uris: list[str] = []
    if profile == "remote_speech":
        remote = host_of(host)
        uris += [_uri(remote, STT_PORT), _uri(remote, TTS_PORT)]
    if profile == "all_local" or keep_local:
        uris += [u for u in local_addresses() if u not in uris]
    # The full time, as a slow computer listing many voices must not be called missing.
    answers, ips = await asyncio.gather(
        asyncio.gather(*(describe_one(u, DESCRIBE_TIMEOUT_S) for u in uris)),
        asyncio.gather(*(resolve(u) for u in uris)),
    )
    infos: list[ServerInfo] = []
    seen: set[str] = set()
    for info, addresses in zip(answers, ips, strict=True):
        if info.reachable:
            if addresses & seen:
                continue
            seen |= addresses
        infos.append(info)
    return ProfilePlan(
        profile=profile,
        host=remote,
        home_assistant=bool(remote) and remote == (ha_host or "").lower(),
        stt=[i for i in infos if i.reachable and i.stt],
        tts=[i for i in infos if i.reachable and i.tts],
        missed=[i for i in infos if not (i.reachable and (i.stt or i.tts))],
    )
