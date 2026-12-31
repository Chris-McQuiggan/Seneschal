"""The Surface SDK's example in Node, against a real core: what a client in another language needs
is in the SDK's guide and schemas, and works. Needs Node and the `ws` package, which the panel's
installed packages include; skipped without them, except in CI, which sets `SURFACE_NODE_TESTS`."""

from __future__ import annotations

import asyncio
import os
import shutil
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import seneschal_surface as surface

from tests.test_admin_api import Api
from tests.test_cast import WEBP
from tests.test_presence import home
from tests.test_surface import pair, wait_for
from tests.test_timers import house, say

__all__ = ["home", "house"]

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "protocol" / "surface" / "examples" / "client.mjs"
NODE = shutil.which("node")
WS = next(iter(sorted((ROOT / "admin" / "node_modules" / ".pnpm").glob("ws@*"))), None)

pytestmark = pytest.mark.skipif(
    (NODE is None or WS is None) and not os.environ.get("SURFACE_NODE_TESTS"),
    reason="needs Node and the panel's packages",
)


class Node:
    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self.process = process
        self.lines: list[str] = []
        self.reading = asyncio.create_task(self._read())

    async def _read(self) -> None:
        assert self.process.stdout is not None
        async for line in self.process.stdout:
            self.lines.append(line.decode().rstrip())

    async def until(self, line: str) -> None:
        for _ in range(500):
            if line in self.lines:
                return
            await asyncio.sleep(0.02)
        raise AssertionError(f"{line!r} not in {self.lines}")


@pytest.fixture
async def running() -> AsyncIterator[list[Node]]:
    nodes: list[Node] = []
    yield nodes
    for node in nodes:
        if node.process.returncode is None:
            node.process.kill()
        await node.process.wait()
        await node.reading


@pytest.fixture
def example(tmp_path: Path) -> Path:
    assert WS is not None
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "ws").symlink_to(WS / "node_modules" / "ws")
    return Path(shutil.copy(EXAMPLE, tmp_path))


async def start(example: Path, nodes: list[Node], code: str) -> Node:
    assert NODE is not None
    node = Node(
        await asyncio.create_subprocess_exec(
            NODE,
            str(example),
            env={"PATH": os.environ["PATH"], "SENESCHAL_PAIRING": code},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
    )
    nodes.append(node)
    return node


async def test_the_node_example_does_all_a_display_does(
    home: Api, example: Path, running: list[Node]
) -> None:
    await home.core.set_portrait("isabeau", WEBP, "test", "thinking")
    pairing, code = await pair(home, satellite_device_id="dev-ka")
    # Pasted from a message that wrapped it.
    node = await start(example, running, f"{code[:40]}\n {code[40:]}\n")
    await node.until("place Kitchen")
    await node.until("ready")
    await node.until("state idle")
    await node.until("coming not_set_up 0")
    # What any display may do is said in Seneschal's words, and answered in the character's.
    reply = await say(home, "how do I make pancakes", "dev-ka")
    assert reply.outcome_key == "core.recipe.opened"
    assert "Pancakes" in reply.text
    assert reply.text != surface.REPLIES["core.recipe.opened"].lines["en"].format(recipe="Pancakes")
    await node.until('invoke core.recipe.open {"recipe":"r1"}')
    await node.until("heard how do I make pancakes")
    await node.until(f"reply {reply.text}")
    # What it finds is on its screen, to choose from.
    reply = await say(home, "show me some pie recipes", "dev-ka")
    assert reply.outcome_key == "core.search.shown"
    await node.until('invoke core.recipe.search {"query":"pie"}')
    reply = await say(home, "open the second one", "dev-ka")
    assert "Fish pie" in reply.text
    await node.until('invoke core.item.open {"item":"r3"}')
    # Nothing plays on it, so the request goes on to Home Assistant.
    assert (await say(home, "pause", "dev-ka")).outcome_key == "core.ha.done"
    await node.until("invoke core.media.pause {}")
    # What only it does, it has the words for.
    reply = await say(home, "make the text bigger", "dev-ka")
    assert reply.outcome_key == "example.large_text"
    assert "The text is large now." in reply.text
    portrait = home.core.characters.portrait("isabeau")
    assert portrait is not None
    await node.until(f"character {home.core.known['isabeau'].name} {len(portrait)}")
    # Its picture is that of what it is doing, where it has one.
    pictures = home.core.pictures("isabeau")
    await node.until(f"shows {pictures.portraits['thinking']}")
    await node.until(f"shows {pictures.portrait}")
    # Words the characters have already, for a timer the display starts.
    reply = await say(home, "start the five minute timer", "dev-ka")
    assert reply.outcome_key == "core.timer.started"
    await node.until("accept step-2")
    # Moved in the panel, it is told where it is now.
    await home.call("PUT", f"/api/admin/displays/{pairing}/place", {"area_id": "hall"})
    await node.until("place Hall")


async def test_the_node_example_sends_its_token_to_no_one_else(
    home: Api, example: Path, running: list[Node]
) -> None:
    pairing, code = await pair(home)
    given = surface.Pairing.read(code)
    other = given.model_copy(update={"fingerprint": ":".join(["AB"] * 32)})
    node = await start(example, running, other.code())
    assert await asyncio.wait_for(node.process.wait(), 10) == 1
    await node.reading
    assert "not the core that was paired" in " ".join(node.lines)
    _, listed = await home.call("GET", "/api/admin/displays")
    [entry] = [d for d in listed["displays"] if d["pairing"]["id"] == pairing]
    assert entry["pairing"]["last_used_ms"] is None  # nothing was sent to it
    node = await start(example, running, given.model_copy(update={"token": "wrong"}).code())
    assert await asyncio.wait_for(node.process.wait(), 10) == 1
    await node.reading
    assert "401" in " ".join(node.lines)
    for wrong, reason in (("hello", "starts with seneschal:"), (code[:-9], "copy it again")):
        node = await start(example, running, wrong)
        assert await asyncio.wait_for(node.process.wait(), 10) == 1
        await node.reading
        assert reason in " ".join(node.lines)
    await wait_for(lambda: not home.core.displays.connected)
