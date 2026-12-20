"""What an upstream Wyoming server offers, for the panel's Speech page (ADR-014): it is asked
with Wyoming's `describe`, as the speech modules ask it, and answers with its programs."""

from __future__ import annotations

import asyncio
import contextlib
import logging

from pydantic import BaseModel, ConfigDict
from wyoming.client import AsyncTcpClient
from wyoming.info import Describe, Info

from seneschal.modules.stt_wyoming import parse_server

log = logging.getLogger(__name__)

#: How long a server has to answer `describe`. A server that can download voices lists them all,
#: which can be a large reply.
DESCRIBE_TIMEOUT_S = 5.0
#: It closed the connection, or sent what the client cannot read: a web server, for example.
NOT_WYOMING = "it did not answer as a Wyoming server"
#: The most voice or model names kept for each program.
NAMES_MAX = 50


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


def summarise(uri: str, info: Info) -> ServerInfo:
    stt = [
        _program(
            p.name,
            p.description,
            p.version,
            [(m.name, list(m.languages), bool(m.installed)) for m in p.models],
        )
        for p in info.asr
    ]
    tts = [
        _program(
            p.name,
            p.description,
            p.version,
            [(v.name, list(v.languages), bool(v.installed)) for v in p.voices],
        )
        for p in info.tts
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
