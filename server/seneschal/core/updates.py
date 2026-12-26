"""Whether a newer release is out (ADR-020 point 6: the panel reports a newer release).

The core asks the project's releases API once a day, and when the administrator asks. It is on by
default and can be switched off. The request carries nothing about the install but Seneschal's
version, in its User-Agent. A check that fails is shown on the panel's Updates card only: an
install with no internet is not unhealthy.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable

import aiohttp
from pydantic import BaseModel, ConfigDict, Field

from seneschal import __version__

log = logging.getLogger(__name__)

UPDATE_SETTINGS = "updates"
#: The latest release, from GitHub's REST API; a Forgejo instance's
#: `/api/v1/repos/<owner>/<repo>/releases/latest` answers the same fields.
DEFAULT_URL = "https://api.github.com/repos/Chris-McQuiggan/Seneschal/releases/latest"
#: The first check waits this long after the start, then they are a day apart.
FIRST_CHECK_S = 60.0
INTERVAL_S = 24 * 3600.0
TIMEOUT_S = 10.0
#: The largest answer read.
MAX_BYTES = 1024 * 1024

_VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-~.]?(.*))?$")


class UpdateSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Ask once a day whether a newer release is out.
    check: bool = True
    #: Where the latest release is described (GitHub's or Forgejo's releases API).
    url: str = Field(default=DEFAULT_URL, max_length=500, pattern=r"^https?://\S+$")


class Release(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: str
    #: The release's page, with its notes.
    url: str
    published: str | None = None


class UpdateState(BaseModel):
    """What the last check found."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    current: str
    check: bool
    latest: Release | None = None
    #: True when the latest release is newer than this one.
    newer: bool = False
    #: When the last check was made, epoch milliseconds; null before the first.
    checked_ms: int | None = None
    #: Why the last check failed; empty when it did not.
    problem: str = ""


type PreRelease = tuple[tuple[int, int, str], ...]


def _pre_release(text: str) -> PreRelease:
    """`rc10` as its word and its number, so that it sorts after `rc2`."""
    return tuple(
        (0, int(part), "") if part.isdigit() else (1, 0, part)
        for part in re.findall(r"[0-9]+|[a-z]+", text.lower())
    )


def version_key(version: str) -> tuple[int, int, int, int, PreRelease] | None:
    """A sortable key for `v1.2.3`, `1.2.3rc1`, `1.2.3-rc1` or `1.2.3~rc1`: a pre-release sorts
    before its release. None for anything else."""
    m = _VERSION.match(version.strip())
    if m is None:
        return None
    pre = m.group(4) or ""
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), 0 if pre else 1, _pre_release(pre))


def is_newer(latest: str, current: str) -> bool:
    a, b = version_key(latest), version_key(current)
    return a is not None and b is not None and a > b


type Fetch = Callable[[str], Awaitable[object]]


async def fetch_json(url: str) -> object:
    """GET a JSON document, with only Seneschal's version in the User-Agent."""
    headers = {
        "Accept": "application/json",
        "User-Agent": f"Seneschal/{__version__}",
    }
    timeout = aiohttp.ClientTimeout(total=TIMEOUT_S)
    async with (
        aiohttp.ClientSession(timeout=timeout) as http,
        http.get(url, headers=headers) as response,
    ):
        if response.status == 404:
            raise LookupError("no release has been published yet")
        response.raise_for_status()
        raw = bytearray()
        async for chunk in response.content.iter_chunked(64 * 1024):
            raw += chunk
            if len(raw) > MAX_BYTES:
                raise ValueError("the answer is too large")
        return json.loads(raw)


def parse_release(data: object) -> Release:
    """The release in a GitHub or Forgejo `releases/latest` answer."""
    if not isinstance(data, dict):
        raise ValueError("the answer is not a release")
    fields: dict[str, object] = {str(k): v for k, v in data.items()}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    tag, url = fields.get("tag_name"), fields.get("html_url")
    if not isinstance(tag, str) or version_key(tag) is None:
        raise ValueError("the release has no version")
    if not isinstance(url, str) or not url.startswith("https://"):
        raise ValueError("the release has no page")
    published = fields.get("published_at")
    return Release(
        version=tag.removeprefix("v"),
        url=url,
        published=published if isinstance(published, str) else None,
    )


class UpdateCheck:
    def __init__(
        self,
        settings: Callable[[], UpdateSettings],
        fetch: Fetch = fetch_json,
        current: str = __version__,
    ) -> None:
        self._settings = settings
        self._fetch = fetch
        self._current = current
        self._latest: Release | None = None
        self._checked_ms: int | None = None
        self._problem = ""
        self._lock = asyncio.Lock()

    def state(self) -> UpdateState:
        latest = self._latest
        return UpdateState(
            current=self._current,
            check=self._settings().check,
            latest=latest,
            newer=latest is not None and is_newer(latest.version, self._current),
            checked_ms=self._checked_ms,
            problem=self._problem,
        )

    def notice(self) -> str | None:
        """For the health summary, while a newer release is out."""
        state = self.state()
        if state.latest is None or not state.newer or not state.check:
            return None
        return f"Seneschal {state.latest.version} is available: {state.latest.url}"

    async def check(self) -> UpdateState:
        """Ask now, whether or not daily checks are on."""
        async with self._lock:
            try:
                self._latest = parse_release(await self._fetch(self._settings().url))
                self._problem = ""
            except LookupError as err:
                self._latest, self._problem = None, str(err)
            except Exception as err:
                self._problem = f"could not check: {type(err).__name__}: {err}"[:300]
                log.info("could not check for a newer release: %s", err)
            self._checked_ms = int(time.time() * 1000)
        state = self.state()
        if state.newer and state.latest is not None:
            log.info("Seneschal %s is available", state.latest.version)
        return state

    async def run(self, first_s: float = FIRST_CHECK_S, interval_s: float = INTERVAL_S) -> None:
        """Check soon after the start, then once a day, while checks are on."""
        await asyncio.sleep(first_s)
        while True:
            if self._settings().check:
                await self.check()
            await asyncio.sleep(interval_s)
