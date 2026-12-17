import asyncio

from seneschal.api import PersonRef
from seneschal.core.ledger import UtteranceLedger, normalise

SAM = PersonRef(id="p1", name="Sam", source="voice")
ALEX = PersonRef(id="p2", name="Alex", source="voice")


def test_normalise() -> None:
    assert normalise(" Turn on the Kitchen light. ") == "turn on the kitchen light"
    assert normalise("\u2063\u200bturn\u200d on") == "turn on"
    assert normalise("\uff34\uff55\uff52\uff4e   ON!") == "turn on"


async def test_exactly_one_match_gives_the_person_once() -> None:
    ledger = UtteranceLedger()
    entry = ledger.record("alpha", "Turn on the light.")
    ledger.resolve(entry, SAM)
    assert await ledger.match("alpha", "turn on the light") == SAM
    assert await ledger.match("alpha", "turn on the light") is None
    assert len(ledger) == 0


async def test_waits_briefly_for_a_pending_person() -> None:
    ledger = UtteranceLedger()
    entry = ledger.record("alpha", "hello")

    async def later() -> None:
        await asyncio.sleep(0.05)
        ledger.resolve(entry, ALEX)

    task = asyncio.create_task(later())
    assert await ledger.match("alpha", "hello", wait_s=0.5) == ALEX
    await task


async def test_slow_person_is_unknown() -> None:
    ledger = UtteranceLedger()
    entry = ledger.record("alpha", "hello")
    assert await ledger.match("alpha", "hello", wait_s=0.01) is None
    ledger.resolve(entry, SAM)  # too late: ignored


async def test_identical_text_on_one_endpoint_is_ambiguous() -> None:
    ledger = UtteranceLedger()
    ledger.resolve(ledger.record("alpha", "stop"), SAM)
    ledger.resolve(ledger.record("alpha", "stop"), ALEX)
    assert await ledger.match("alpha", "stop") is None


async def test_endpoints_are_separate_and_unknown_voice_is_none() -> None:
    ledger = UtteranceLedger()
    ledger.resolve(ledger.record("alpha", "stop"), SAM)
    ledger.resolve(ledger.record("bravo", "stop"), None)
    assert await ledger.match("bravo", "stop") is None
    assert await ledger.match("alpha", "stop") == SAM
    assert await ledger.match("charlie", "stop") is None


async def test_entries_expire_after_thirty_seconds() -> None:
    now = [0.0]
    ledger = UtteranceLedger(clock=lambda: now[0])
    ledger.record("alpha", "hello")
    now[0] = 31
    assert await ledger.match("alpha", "hello") is None
    assert len(ledger) == 0
