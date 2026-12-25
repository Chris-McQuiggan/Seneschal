"""The pre-rendered fallback line (design 6.4)."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from seneschal.api import AudioFormat, SpeechChunk, SpeechUnavailable, Voice
from seneschal.core.characters import Character
from seneschal.core.fallback import FallbackLines, fingerprint

FMT = AudioFormat(rate=22050, width=2, channels=1)
ALPHA = Character(id="alpha", name="Alpha", port=10700)


class Speaker:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.down = False
        self.chunks: list[SpeechChunk] = [SpeechChunk(fmt=FMT, audio=b"\x01\x00" * 100)] * 3

    def __call__(self, text: str, _character: Character) -> AsyncIterator[SpeechChunk]:
        self.calls.append(text)
        return self._stream()

    async def _stream(self) -> AsyncIterator[SpeechChunk]:
        if self.down:
            raise SpeechUnavailable("down")
        for c in self.chunks:
            yield c


def lines(tmp_path: Path, speaker: Speaker, packs: dict[str, str] | None = None) -> FallbackLines:
    current = packs if packs is not None else {"en": "{}"}
    return FallbackLines(
        tmp_path, speech=speaker, line=lambda _c: "Lost my voice.", packs=lambda _id: current
    )


async def test_renders_stores_and_reloads(tmp_path: Path) -> None:
    speaker = Speaker()
    fb = lines(tmp_path, speaker)
    assert fb.audio(ALPHA) is None
    assert not fb.load(ALPHA)
    assert await fb.render(ALPHA)
    assert fb.audio(ALPHA) == (FMT, b"\x01\x00" * 300)
    assert speaker.calls == ["Lost my voice."]
    again = lines(tmp_path, speaker)
    assert again.load(ALPHA)
    assert again.audio(ALPHA) == (FMT, b"\x01\x00" * 300)


async def test_voice_or_pack_change_needs_a_new_render(tmp_path: Path) -> None:
    speaker = Speaker()
    assert await lines(tmp_path, speaker).render(ALPHA)
    louder = ALPHA.model_copy(update={"voice": Voice(name=ALPHA.voice.name, volume=0.5)})
    assert not lines(tmp_path, speaker).load(louder)
    assert not lines(tmp_path, speaker, {"en": '{"a.b": []}'}).load(ALPHA)
    assert fingerprint(ALPHA, {"en": "{}"}) == fingerprint(ALPHA, {"en": "{}"})


async def test_no_voice_no_line(tmp_path: Path) -> None:
    speaker = Speaker()
    speaker.down = True
    fb = lines(tmp_path, speaker)
    assert not await fb.render(ALPHA)
    speaker.down = False
    speaker.chunks = []
    assert not await fb.render(ALPHA)
    empty = FallbackLines(tmp_path, speech=speaker, line=lambda _c: "", packs=lambda _id: {})
    assert not await empty.render(ALPHA)
    assert fb.audio(ALPHA) is None


async def test_format_change_or_overlong_audio_is_refused(tmp_path: Path) -> None:
    speaker = Speaker()
    other = AudioFormat(rate=16000, width=2, channels=1)
    speaker.chunks = [SpeechChunk(fmt=FMT, audio=b"\0\0"), SpeechChunk(fmt=other, audio=b"\0\0")]
    assert not await lines(tmp_path, speaker).render(ALPHA)
    speaker.chunks = [SpeechChunk(fmt=FMT, audio=b"\0" * (3 * 1024 * 1024))] * 2
    assert not await lines(tmp_path, speaker).render(ALPHA)


async def test_damaged_files_are_rendered_again(tmp_path: Path) -> None:
    speaker = Speaker()
    assert await lines(tmp_path, speaker).render(ALPHA)
    (tmp_path / "alpha" / "fallback.wav").write_bytes(b"not a wave")
    assert not lines(tmp_path, speaker).load(ALPHA)
    (tmp_path / "alpha" / "fallback.json").write_text("{", encoding="utf-8")
    assert not lines(tmp_path, speaker).load(ALPHA)


async def test_a_line_in_a_substitute_voice_gives_way_to_the_characters_own(
    tmp_path: Path,
) -> None:
    speaker = Speaker()
    own = speaker.chunks
    speaker.chunks = [SpeechChunk(fmt=FMT, audio=b"\x02\x00" * 100, substitute="other")]
    assert await lines(tmp_path, speaker).render(ALPHA)
    # After a restart too, it is played but still to be replaced.
    fb = lines(tmp_path, speaker)
    task = asyncio.create_task(fb.keep_current(lambda: [ALPHA], retry_s=60, check_s=0.01))
    try:
        await asyncio.sleep(0.05)
        assert fb.audio(ALPHA) == (FMT, b"\x02\x00" * 100)
        speaker.down = True  # not even the substitute: the line is kept, and nothing is urgent
        await asyncio.sleep(0.05)
        assert fb.audio(ALPHA) == (FMT, b"\x02\x00" * 100)
        speaker.down = False
        speaker.chunks = own
        async with asyncio.timeout(3):
            while fb.audio(ALPHA) != (FMT, b"\x01\x00" * 300):  # noqa: ASYNC110
                await asyncio.sleep(0.01)
        rendered = len(speaker.calls)
        await asyncio.sleep(0.05)
        assert len(speaker.calls) == rendered
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def test_keep_current_retries_until_a_voice_speaks(tmp_path: Path) -> None:
    speaker = Speaker()
    speaker.down = True
    fb = lines(tmp_path, speaker)
    task = asyncio.create_task(fb.keep_current(lambda: [ALPHA], retry_s=0.01, check_s=0.01))
    await asyncio.sleep(0.05)
    assert fb.audio(ALPHA) is None
    speaker.down = False
    for _ in range(100):
        if fb.audio(ALPHA) is not None:
            break
        await asyncio.sleep(0.01)
    assert fb.audio(ALPHA) is not None
    rendered = len(speaker.calls)
    await asyncio.sleep(0.05)
    assert len(speaker.calls) == rendered  # current, so not rendered again
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


async def test_keep_current_survives_a_failing_render(tmp_path: Path) -> None:
    def broken(_c: Character) -> str:
        raise RuntimeError("boom")

    fb = FallbackLines(tmp_path, speech=Speaker(), line=broken, packs=lambda _id: {})
    task = asyncio.create_task(fb.keep_current(lambda: [ALPHA], retry_s=0.01, check_s=0.01))
    await asyncio.sleep(0.05)
    assert not task.done()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
