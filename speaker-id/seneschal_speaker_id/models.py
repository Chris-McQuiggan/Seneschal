"""The speaker model: downloaded from sherpa-onnx's release on first use and checked against the
SHA-256 recorded here, or a file the administrator put in the model directory, used as it is.

Seneschal's image carries no speaker model (the dependency register); a model from the release
with no recorded checksum, or one that fails the check, is refused.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import aiohttp

log = logging.getLogger(__name__)

RELEASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/"
DEFAULT_MODEL = "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx"
#: Models from the release this service knows, with their SHA-256.
KNOWN: dict[str, str] = {
    DEFAULT_MODEL: "98daf9bcf1c8abf3db374fec4c27a5eda7c58705bb3f180d057b085a72a88bb5",
}
MAX_BYTES = 200 * 1024**2
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}\.onnx$")

type Fetch = Callable[[str], AsyncIterator[bytes]]


class ModelError(Exception):
    """The model cannot be found, fetched or trusted; the message says why."""


async def fetch_http(url: str) -> AsyncIterator[bytes]:
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=60)
    async with aiohttp.ClientSession(timeout=timeout) as session, session.get(url) as response:
        if response.status != 200:
            raise ModelError(f"the release answered HTTP {response.status}")
        async for chunk in response.content.iter_chunked(1024**2):
            yield chunk


async def ensure_model(name: str, directory: Path, fetch: Fetch = fetch_http) -> Path:
    """The model's path, downloading it first if it is a release model not yet in `directory`."""
    if not _NAME.fullmatch(name):
        raise ModelError(f"{name!r} is not a model file name")
    path = directory / name
    if path.is_file():
        return path
    expected = KNOWN.get(name)
    if expected is None:
        raise ModelError(
            f"{name} is not in the model directory, and is not a release model this service "
            "knows the checksum of"
        )
    await asyncio.to_thread(directory.mkdir, parents=True, exist_ok=True)
    partial = directory / f".{name}.part"
    digest = hashlib.sha256()
    size = 0
    log.info("downloading the speaker model %s", name)
    try:
        with partial.open("wb") as out:
            async for chunk in fetch(RELEASE + name):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ModelError(f"{name} is larger than expected")
                digest.update(chunk)
                out.write(chunk)
        if digest.hexdigest() != expected:
            raise ModelError(f"{name} failed its checksum and was not kept")
        os.replace(partial, path)
    except (aiohttp.ClientError, TimeoutError, OSError) as err:
        raise ModelError(f"{name} could not be downloaded: {err}") from err
    finally:
        partial.unlink(missing_ok=True)
    log.info("speaker model %s downloaded and checked", name)
    return path
