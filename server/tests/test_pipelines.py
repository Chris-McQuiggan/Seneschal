"""Checking each character's Assist pipelines against the setup requirements (design 5.3)."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from seneschal.api import HomeAssistantError, HomeAssistantUnavailable
from seneschal.core.characters import Character
from seneschal.core.pipelines import PipelineCheck

ALPHA = Character(id="alpha", name="Alpha", port=10700)
BRAVO = Character(id="bravo", name="Bravo", port=10701)

ORIGINAL = {
    "conversation.alpha_renamed": "Seneschal - Alpha agent",
    "stt.alpha": "Seneschal - Alpha",
    "tts.alpha": "Seneschal - Alpha voice",
    "stt.other": "Whisper",
    "tts.other": "Piper",
    "conversation.home_assistant": None,
}


class Ha:
    def __init__(self, pipelines: list[dict[str, object]]) -> None:
        self.pipelines = pipelines
        self.down = False
        self.callbacks: list[Callable[[], Awaitable[None]]] = []
        self.calls = 0

    def on_connect(self, callback: Callable[[], Awaitable[None]]) -> None:
        self.callbacks.append(callback)

    async def command(self, type_: str, **payload: object) -> object:
        self.calls += 1
        if self.down:
            raise HomeAssistantUnavailable("down")
        if type_ == "assist_pipeline/pipeline/list":
            return {"pipelines": self.pipelines, "preferred_pipeline": None}
        entity = str(payload["entity_id"])
        name = ORIGINAL.get(entity)
        if name is None:
            raise HomeAssistantError("not_found", "Entity not found")
        return {"entity_id": entity, "original_name": name}


def pipeline(name: str, **over: object) -> dict[str, object]:
    return {
        "name": name,
        "conversation_engine": "conversation.alpha_renamed",
        "stt_engine": "stt.alpha",
        "tts_engine": "tts.alpha",
        "prefer_local_intents": False,
        **over,
    }


async def test_a_correct_pipeline_has_no_problems() -> None:
    check = PipelineCheck(Ha([pipeline("Alpha")]), lambda: [ALPHA])
    assert await check.check()
    assert check.problems("alpha") == ()
    assert check.owner("Alpha") == ALPHA
    assert check.owner("Home Assistant") is None


async def test_problems_are_named() -> None:
    ha = Ha(
        [
            pipeline("Local", prefer_local_intents=True),
            pipeline("Mixed", stt_engine="stt.other", tts_engine="tts.other"),
            pipeline("HA", conversation_engine="conversation.home_assistant"),
            pipeline("Nothing", conversation_engine=None),
        ]
    )
    check = PipelineCheck(ha, lambda: [ALPHA, BRAVO])
    assert await check.check()
    assert check.problems("alpha") == (
        "pipeline 'Local' has Prefer handling commands locally on",
        "pipeline 'Mixed' uses another speech-to-text",
        "pipeline 'Mixed' uses another voice",
    )
    assert check.problems("bravo") == ("no Home Assistant pipeline uses this character",)


async def test_unreachable_home_assistant() -> None:
    ha = Ha([pipeline("Alpha")])
    ha.down = True
    check = PipelineCheck(ha, lambda: [ALPHA])
    assert not await check.check()
    assert check.problems("alpha") == ()


async def test_checks_on_connect_and_keeps_checking() -> None:
    ha = Ha([pipeline("Alpha", prefer_local_intents=True)])
    check = PipelineCheck(ha, lambda: [ALPHA], interval_s=0.01)
    check.attach()
    await ha.callbacks[0]()
    await ha.callbacks[0]()  # a second connection does not start a second loop
    await asyncio.sleep(0.05)
    assert check.problems("alpha")
    calls = ha.calls
    await asyncio.sleep(0.05)
    assert ha.calls > calls
    ha.down = True
    await asyncio.sleep(0.05)
    await check.close()


async def test_a_renamed_character_is_still_found_under_its_old_name() -> None:
    prime = ALPHA.model_copy(update={"name": "Alpha Prime"})
    lost = PipelineCheck(Ha([pipeline("Alpha")]), lambda: [prime])
    assert await lost.check()
    assert lost.problems("alpha") == ("no Home Assistant pipeline uses this character",)
    found = PipelineCheck(Ha([pipeline("Alpha")]), lambda: [prime], former=lambda _id: ["Alpha"])
    assert await found.check()
    assert found.problems("alpha") == ()
    assert found.owner("Alpha") == prime
