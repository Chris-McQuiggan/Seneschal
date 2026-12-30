"""core.skill.random: coins, dice, numbers and choices (module document)."""

from __future__ import annotations

import secrets
from collections.abc import Callable
from importlib import resources

import pytest

from seneschal.api import (
    DECLINED,
    CountFact,
    ListFact,
    NoSettings,
    NumberFact,
    Outcome,
    RequestContext,
    Skill,
    TextFact,
)
from seneschal.core.responder import plain_reply
from seneschal.modules.intent_templates import IntentTemplatesSettings, TemplateIntents
from seneschal.modules.skill_maths import MathsSkill
from seneschal.modules.skill_random import LIMIT, RandomSkill, choices
from seneschal.modules.skill_random.numbers import whole
from tests.fakes.host import FakeHost

CTX = RequestContext(character_id="alpha", language="en", text="")


def skill() -> RandomSkill:
    return RandomSkill(FakeHost(), NoSettings())


async def draw(tool: str, **arguments: object) -> Outcome:
    return await skill().run(f"core.random.{tool}", arguments, CTX)


@pytest.fixture
def top(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every draw gives the highest."""
    highest: Callable[[int], int] = lambda n: n - 1  # noqa: E731
    monkeypatch.setattr(secrets, "randbelow", highest)


@pytest.mark.parametrize(
    ("said", "value"),
    [
        ("8", 8),
        ("1,000", 1000),
        ("1,000,000", 1_000_000),
        ("-5", -5),
        ("minus five", -5),
        ("negative 12", -12),
        ("twenty", 20),
        ("twenty-one", 21),
        ("a hundred", 100),
        ("one hundred and five", 105),
        ("nineteen hundred", 1900),
        ("two thousand and six", 2006),
        ("three hundred and forty-two thousand one hundred", 342_100),
        ("5 million", 5_000_000),
        ("a billion", 10**9),
        ("zero", 0),
        ("1.5", None),
        ("one point five", None),
        ("a", None),
        ("", None),
        ("and", None),
        ("one two", None),
        ("twenty twelve", None),
        ("5 five", None),
        ("one hundred and", None),
        ("Monday", None),
        ("9" * 40, None),
    ],
)
def test_whole_numbers(said: str, value: int | None) -> None:
    assert whole(said) == value


async def test_a_coin_lands_either_way() -> None:
    drawn = {(await draw("coin")).key for _ in range(200)}
    assert drawn == {"core.random.coin.heads", "core.random.coin.tails"}


async def test_dice() -> None:
    one = await draw("dice")
    assert one.key == "core.random.dice"
    assert "dice" not in one.facts
    assert one.facts["sides"] == CountFact(value=6)
    drawn: set[int] = set()
    for _ in range(300):
        o = await draw("dice", count=2, sides=3)
        dice, total = o.facts["dice"], o.facts["total"]
        assert isinstance(dice, ListFact)
        assert isinstance(total, NumberFact)
        assert sum(map(int, dice.items)) == int(total.value)
        drawn |= set(map(int, dice.items))
    assert drawn == {1, 2, 3}
    for wrong in ({"count": 21}, {"count": 0}, {"sides": 1}, {"sides": 1001}):
        assert (await draw("dice", **wrong)).key == "core.random.error.too_many"
    assert (await draw("dice", count="lots")).key == DECLINED


async def test_both_ends_of_a_range_are_drawn() -> None:
    drawn: set[str] = set()
    for _ in range(300):
        number = (await draw("number", lowest="20", highest="18")).facts["number"]
        assert isinstance(number, NumberFact)
        drawn.add(number.value)
    assert drawn == {"18", "19", "20"}


@pytest.mark.parametrize(
    ("lowest", "highest", "ends"),
    [
        (None, None, ("1", "10")),
        (None, "a hundred", ("1", "100")),
        (None, "-5", ("-5", "1")),
        ("8", "20", ("8", "20")),
        ("minus 3", "3", ("-3", "3")),
        ("7", "7", ("7", "7")),
        ("one hundred", "one hundred and five", ("100", "105")),
        # As a sentence may split "one hundred and five and two hundred".
        ("one hundred", "five and two hundred", ("105", "200")),
        (str(-LIMIT), str(LIMIT), (str(-LIMIT), str(LIMIT))),
    ],
)
@pytest.mark.usefixtures("top")
async def test_ranges(lowest: str | None, highest: str | None, ends: tuple[str, str]) -> None:
    given = {k: v for k, v in (("lowest", lowest), ("highest", highest)) if v is not None}
    o = await draw("number", **given)
    assert o.key == "core.random.number"
    assert o.facts["lowest"] == NumberFact(value=ends[0])
    assert o.facts["highest"] == o.facts["number"] == NumberFact(value=ends[1])


@pytest.mark.parametrize(
    "given",
    [
        {"lowest": "1.5", "highest": "3"},
        {"lowest": "Monday", "highest": "Friday"},
        {"highest": "2 billion"},
        {"lowest": "1"},
    ],
)
async def test_other_ranges_are_refused_in_words(given: dict[str, str]) -> None:
    o = await draw("number", **given)
    assert o.key == "core.random.error.range"
    assert "whole numbers" in plain_reply(o)


@pytest.mark.parametrize(
    ("said", "things"),
    [
        ("pizza, curry and pasta", ("pizza", "curry", "pasta")),
        ("pizza, curry, and pasta?", ("pizza", "curry", "pasta")),
        ("red or blue", ("red", "blue")),
        ("the red one and the blue one", ("the red one", "the blue one")),
        ("fish and chips or curry", ("fish and chips", "curry")),
        ("tea, tea", ("tea",)),
        ("friends", ("friends",)),
        ("", ()),
    ],
)
def test_choices(said: str, things: tuple[str, ...]) -> None:
    assert choices(said) == things


async def test_pick() -> None:
    drawn: set[str] = set()
    for _ in range(200):
        o = await draw("pick", choices="pizza, curry and pasta")
        choice, others = o.facts["choice"], o.facts["others"]
        assert isinstance(choice, TextFact)
        assert isinstance(others, ListFact)
        assert {choice.value, *others.items} == {"pizza", "curry", "pasta"}
        assert choice.value not in others.items
        drawn.add(choice.value)
    assert drawn == {"pizza", "curry", "pasta"}
    assert (await draw("pick", choices="friends")).key == DECLINED


async def test_a_spoken_choice_keeps_its_commas(recognizer: TemplateIntents) -> None:
    said = "Pick between fish and chips, curry, or pasta."
    match, *_ = recognizer.recognize(said, CTX)
    o = await skill().run(match.tool_id, match.arguments, CTX.model_copy(update={"text": said}))
    choice, others = o.facts["choice"], o.facts["others"]
    assert isinstance(choice, TextFact)
    assert isinstance(others, ListFact)
    assert {choice.value, *others.items} == {"fish and chips", "curry", "pasta"}


async def test_is_a_skill() -> None:
    assert isinstance(skill(), Skill)
    assert skill().health().state == "ok"
    assert (await draw("nothing")).key == DECLINED


# Sentences, beside the maths skill's wildcards.


@pytest.fixture(scope="module")
def recognizer() -> TemplateIntents:
    def sentences(name: str) -> dict[str, str]:
        file = resources.files(f"seneschal.modules.{name}") / "sentences" / "en.json"
        return {"en": file.read_text(encoding="utf-8")}

    tools = {t.id: t for m in (RandomSkill, MathsSkill) for t in m.manifest().tools}
    r = TemplateIntents(FakeHost(), IntentTemplatesSettings())
    given = {n: sentences(n) for n in ("skill_random", "skill_maths")}
    assert r.load_sentences(given, tools) == ()
    return r


@pytest.mark.parametrize(
    ("said", "tool", "arguments"),
    [
        ("Flip a coin.", "coin", {}),
        ("Heads or tails?", "coin", {}),
        ("Can you toss a coin for me?", "coin", {}),
        ("Roll a dice", "dice", {}),
        ("Roll the dice", "dice", {}),
        ("Roll a d20.", "dice", {"sides": 20}),
        ("roll a D 20", "dice", {"sides": 20}),
        ("Roll two dice.", "dice", {"count": 2}),
        ("Roll 3 d 6", "dice", {"count": 3, "sides": 6}),
        ("roll 3d6", "dice", {"count": 3, "sides": 6}),
        ("Roll a twenty-sided dice", "dice", {"sides": 20}),
        ("roll two 8 sided dice", "dice", {"count": 2, "sides": 8}),
        ("roll fifty dice", "dice", {"count": 50}),
        ("roll a pair of dice", "dice", {"count": 2}),
        ("Roll both dice", "dice", {"count": 2}),
        ("roll a hundred sided dice", "dice", {"sides": 100}),
        ("roll a one thousand-sided dice", "dice", {"sides": 1000}),
        ("roll a hundred dice", "dice", {"count": 100}),
        ("roll 5000 dice", "dice", {"count": 5000}),
        ("roll 2 d 5000", "dice", {"count": 2, "sides": 5000}),
        ("Pick a number between 8 and 20.", "number", {"lowest": "8", "highest": "20"}),
        ("Give me a number from one to ten", "number", {"lowest": "one", "highest": "ten"}),
        ("A random number up to 100", "number", {"highest": "100"}),
        ("give me a random number", "number", {}),
        ("Pick a number", "number", {}),
        ("Think of a number between 1 and 5", "number", {"lowest": "1", "highest": "5"}),
        (
            "Pick between pizza, curry and pasta.",
            "pick",
            {"choices": "pizza, curry and pasta"},
        ),
        (
            "Pick a number between 1,000 and 2,000",
            "number",
            {"lowest": "1,000", "highest": "2,000"},
        ),
        ("Choose for me between tea or coffee", "pick", {"choices": "tea or coffee"}),
        ("Help me decide between red and blue", "pick", {"choices": "red and blue"}),
    ],
)
def test_spoken_requests(
    recognizer: TemplateIntents, said: str, tool: str, arguments: dict[str, object]
) -> None:
    match, *_ = recognizer.recognize(said, CTX)
    assert (match.tool_id, match.arguments) == (f"core.random.{tool}", arguments)


@pytest.mark.parametrize("said", ["pick a song", "roll the blinds down", "pick up the phone"])
def test_other_requests_are_left_alone(recognizer: TemplateIntents, said: str) -> None:
    assert not recognizer.recognize(said, CTX)
