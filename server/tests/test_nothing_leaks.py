"""Acceptance criterion 10, over a whole run of the core: no secret or voice is in a log, a trace,
an answer of the Admin API, a backup or a file; cues never reach Home Assistant; and a character
endpoint answers only the hosts allowed (ADR-006, ADR-012, design 6.3 and 13)."""

from __future__ import annotations

import contextlib
import io
import itertools
import json
import logging
import re
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest
import seneschal_surface as surface
from wyoming.asr import Transcript
from wyoming.audio import AudioChunk
from wyoming.client import AsyncTcpClient
from wyoming.handle import Handled
from wyoming.info import Describe

from seneschal.core.identity import MIN_SAMPLES
from seneschal.transports.admin_api import COOKIE
from seneschal.transports.character_endpoint import parse_networks
from tests.fakes.home_assistant import TOKEN
from tests.test_admin_api import PASSWORD
from tests.test_core_wyoming import exchange
from tests.test_people import ByteEmbedder, World, world

__all__ = ["world"]

PASSPHRASE = "a long backup passphrase"
#: What the test's speaker says to enrol, and what `World.say` sends for them.
ENROLLED = b"\x01" * 6400
SAID = b"\x01" * 3200


@pytest.fixture
def full_log() -> Iterator[io.StringIO]:
    """Everything any library logs, at any level. Asked for before `world`, it has the start of
    the core too, when it signs in to Home Assistant."""
    text = io.StringIO()
    handler = logging.StreamHandler(text)
    root = logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    yield text
    root.setLevel(level)
    root.removeHandler(handler)


async def answers(world: World) -> dict[str, bytes]:
    """What each GET route of the Admin API answers, with the IDs this run made."""
    api = world.api
    runner = api.core._http  # pyright: ignore[reportPrivateUsage]
    assert runner is not None
    _, people = await api.call("GET", "/api/admin/people")
    _, traces = await api.call("GET", "/api/admin/traces")
    made = [
        people["people"][0]["person"]["id"],
        traces[0]["trace_id"],
        "alpha",
        "en",
        "core.stt.wyoming",
    ]
    found: dict[str, bytes] = {}
    for route in runner.app.router.routes():
        if route.method != "GET" or route.resource is None:
            continue
        info = route.resource.get_info()
        path = str(info.get("path") or info.get("formatter") or "")
        if not path.startswith("/api/admin/"):
            continue
        names = re.findall(r"{(\w+)}", path)
        for values in itertools.product(made, repeat=len(names)):
            url = api.base + path.format(**dict(zip(names, values, strict=True)))
            async with api.http.get(url, ssl=False) as r:
                if r.ok:
                    found[path] = await r.read()
                    break
    return found


async def test_no_secret_or_voice_leaks(
    full_log: io.StringIO, world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = world.api
    _, display = await api.call("POST", "/api/admin/displays", {"name": "Kitchen display"})
    _, monitor = await api.call("POST", "/api/admin/monitoring-tokens", {"name": "Prometheus"})
    pairing = json.loads((tmp_path / "pairing" / "speaker_id.json").read_text())
    secrets = {
        "the Home Assistant token": TOKEN,
        "the password": PASSWORD,
        "the session": next(c.value for c in api.http.cookie_jar if c.key == COOKIE),
        "a display client's pairing code": display["code"],
        "a display client's token": surface.Pairing.read(display["code"]).token,
        "a monitoring token": monitor["token"],
        "a companion's token": pairing["token"],
        "the backup passphrase": PASSPHRASE,
    }
    assert all(len(s) >= 10 for s in secrets.values())

    _, sam = await api.call("POST", "/api/admin/people", {"name": "Sam"})
    for _ in range(MIN_SAMPLES):
        await world.upload(sam["id"], ENROLLED)
    status, _ = await api.call("POST", f"/api/admin/people/{sam['id']}/enrolment")
    assert status == 200

    embedded: list[bytes] = []
    embed = ByteEmbedder.embed

    def recorded(
        self: ByteEmbedder, pcm: bytes, rate: int, channels: int
    ) -> tuple[list[float] | None, int]:
        embedded.append(pcm)
        return embed(self, pcm, rate, channels)

    monkeypatch.setattr(ByteEmbedder, "embed", recorded)
    assert await world.say(1, "turn on the light") == "Done, Sam."
    # Speech-to-text and speaker ID had the same audio, all of it.
    forwarded = [AudioChunk.from_event(e).audio for e in world.stt.received if e.payload]
    assert b"".join(forwarded) == SAID
    assert embedded == [SAID]

    await api.core.tracing.flush()
    async with api.http.post(
        f"{api.base}/api/admin/backup",
        json={"passphrase": PASSPHRASE},
        headers={"X-CSRF-Token": api.csrf},
        ssl=False,
    ) as r:
        assert r.status == 200
        backup = await r.read()
    await api.core.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    places = {f"GET {path}": raw for path, raw in (await answers(world)).items()}
    assert {
        "GET /api/admin/settings/export",
        "GET /api/admin/audit",
        "GET /api/admin/traces/{id}",
        "GET /api/admin/people/{id}/export",
        "GET /api/admin/modules/{id}/settings",
    } <= set(places)
    with zipfile.ZipFile(io.BytesIO(backup)) as archive:
        places |= {f"{n} in the backup": archive.read(n) for n in archive.namelist()}
    data = tmp_path / "data"
    places |= {str(p.relative_to(data)): p.read_bytes() for p in data.rglob("*") if p.is_file()}
    assert "seneschal.db" in places
    places["the log"] = full_log.getvalue().encode()
    assert b"database migrated" in places["the log"]

    for where, raw in places.items():
        for what, secret in secrets.items():
            assert secret.encode() not in raw, f"{what} is in {where}"
        assert SAID not in raw, f"a voice is in {where}"


@pytest.mark.parametrize(
    "line",
    [
        "[smile] {}",
        "{} [gesture:bow]",
        "[smile][gesture:bow] {} [nod_twice]",
        "Done[smile], Sam[gesture:wave-2].",
        "[a]Done, [b] Sam [c].",
    ],
)
async def test_no_cue_reaches_home_assistant(world: World, line: str) -> None:
    text = json.dumps({"core.ha.done": [{"say": line.replace("{}", "Done, Sam.")}]})
    status, out = await world.api.call(
        "PUT", "/api/admin/characters/alpha/packs/en", {"text": text}
    )
    assert status == 200, out
    said = Transcript(text="turn on the light", language="en").event()
    [handled] = await exchange(world.port, said)
    assert Handled.from_event(handled).text == "Done, Sam."


async def test_a_host_that_is_not_allowed_gets_no_answer(world: World) -> None:
    async def described() -> bool:
        client = AsyncTcpClient("127.0.0.1", world.port)
        try:
            await client.connect()
            await client.write_event(Describe().event())
            return await client.read_event() is not None
        except ConnectionError:
            return False
        finally:
            with contextlib.suppress(ConnectionError):
                await client.disconnect()

    assert await described()
    world.core.endpoints[0].set_allowed(parse_networks(["192.0.2.10"]))
    assert not await described()
    assert world.core.endpoints[0].refused == 1
