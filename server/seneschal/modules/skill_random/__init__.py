"""`core.skill.random`: a coin, dice, a number or a choice, drawn with the system's own
randomness."""

from __future__ import annotations

import re
import secrets
from collections.abc import Mapping

from seneschal.api import (
    DECLINED,
    MODULE_API_VERSION,
    CountFact,
    FactSpec,
    Health,
    ListFact,
    Manifest,
    Module,
    NoSettings,
    NumberFact,
    Outcome,
    OutcomeSpec,
    RequestContext,
    TextFact,
    ToolSpec,
)
from seneschal.modules.skill_random.numbers import whole

MAX_DICE = 20
MAX_SIDES = 1000
#: The furthest from zero a number may be drawn.
LIMIT = 10**9


def _between(low: str, high: str) -> tuple[int, int] | None:
    """The two ends of a range. "A hundred and a hundred and five" may have been split at the
    wrong "and", so each is tried."""
    parts = re.split(r"\s+and\s+", f"{low} and {high}", flags=re.IGNORECASE)
    for at in range(1, len(parts)):
        ends = whole(" and ".join(parts[:at])), whole(" and ".join(parts[at:]))
        if ends[0] is not None and ends[1] is not None:
            return min(ends[0], ends[1]), max(ends[0], ends[1])
    return None


def as_said(words: str, request: str) -> str:
    """The words as the request has them: matching a sentence drops the commas between things."""
    pattern = r"[\s,]+".join(re.escape(w) for w in words.split())
    found = re.search(pattern, request, re.IGNORECASE) if pattern else None
    return found.group() if found else words


def choices(text: str) -> tuple[str, ...]:
    """The things to choose between: "pizza, curry or fish and chips". With an "or", an "and"
    belongs to a thing's name."""
    text = text.strip(" .?!")
    joins = r"\s*,\s*(?:or\s+)?|\s+or\s+" if re.search(r"\sor\s", text, re.IGNORECASE) else None
    if joins is None:
        joins = r"\s*,\s*(?:and\s+)?|\s+and\s+"
    found = [p.strip() for p in re.split(joins, text, flags=re.IGNORECASE)]
    return tuple(dict.fromkeys(p for p in found if p))


class RandomSkill(Module[NoSettings]):
    settings_model = NoSettings

    @classmethod
    def manifest(cls) -> Manifest:
        number = NumberFact(value="17")
        return Manifest(
            id="core.skill.random",
            version="0.1.0",
            api=MODULE_API_VERSION,
            kinds=("skill",),
            tools=(
                ToolSpec(
                    id="core.random.coin",
                    read_only=True,
                    description="Flip a coin",
                    outcomes=("core.random.coin.heads", "core.random.coin.tails"),
                ),
                ToolSpec(
                    id="core.random.dice",
                    arguments={"count": "integer?", "sides": "integer?"},
                    read_only=True,
                    description="Roll dice, one with six sides unless said otherwise",
                    outcomes=("core.random.dice", "core.random.error.too_many"),
                ),
                ToolSpec(
                    id="core.random.number",
                    arguments={"lowest": "string?", "highest": "string?"},
                    read_only=True,
                    description="Draw a whole number between two others, from 1 to 10 unless "
                    "said otherwise",
                    outcomes=("core.random.number", "core.random.error.range"),
                ),
                ToolSpec(
                    id="core.random.pick",
                    arguments={"choices": "string"},
                    read_only=True,
                    description="Choose one of the things named",
                    outcomes=("core.random.pick",),
                ),
            ),
            outcomes=(
                OutcomeSpec(key="core.random.coin.heads"),
                OutcomeSpec(key="core.random.coin.tails"),
                OutcomeSpec(
                    key="core.random.dice",
                    facts={
                        "total": FactSpec(type="number", example=NumberFact(value="6")),
                        "dice": FactSpec(
                            type="list",
                            optional=True,
                            example=ListFact(items=("4", "2")),
                            description="What each die shows, when there are several",
                        ),
                        "count": FactSpec(type="count", example=CountFact(value=2)),
                        "sides": FactSpec(type="count", example=CountFact(value=6)),
                    },
                ),
                OutcomeSpec(
                    key="core.random.number",
                    facts={
                        "number": FactSpec(type="number", example=number),
                        "lowest": FactSpec(type="number", example=NumberFact(value="8")),
                        "highest": FactSpec(type="number", example=NumberFact(value="20")),
                    },
                ),
                OutcomeSpec(
                    key="core.random.pick",
                    facts={
                        "choice": FactSpec(type="text", example=TextFact(value="curry")),
                        "others": FactSpec(type="list", example=ListFact(items=("pizza", "pasta"))),
                    },
                ),
                OutcomeSpec(
                    key="core.random.error.range",
                    facts={
                        "lowest": FactSpec(
                            type="number",
                            example=NumberFact(value=str(-LIMIT)),
                            description="The lowest number that can be drawn",
                        ),
                        "highest": FactSpec(
                            type="number",
                            example=NumberFact(value=str(LIMIT)),
                            description="The highest number that can be drawn",
                        ),
                    },
                ),
                OutcomeSpec(
                    key="core.random.error.too_many",
                    facts={
                        "dice": FactSpec(
                            type="number",
                            example=NumberFact(value=str(MAX_DICE)),
                            description="The most dice that can be rolled",
                        ),
                        "sides": FactSpec(
                            type="number",
                            example=NumberFact(value=str(MAX_SIDES)),
                            description="The most sides a die can have",
                        ),
                    },
                ),
            ),
        )

    def health(self) -> Health:
        return Health.ok()

    async def run(
        self, tool_id: str, arguments: Mapping[str, object], context: RequestContext
    ) -> Outcome:
        match tool_id:
            case "core.random.coin":
                return Outcome(
                    key=secrets.choice(("core.random.coin.heads", "core.random.coin.tails"))
                )
            case "core.random.dice":
                return self._dice(arguments.get("count", 1), arguments.get("sides", 6))
            case "core.random.number":
                return self._number(arguments.get("lowest"), arguments.get("highest"))
            case "core.random.pick":
                return self._pick(as_said(str(arguments.get("choices", "")), context.text))
            case _:
                return Outcome(key=DECLINED)

    def _dice(self, count: object, sides: object) -> Outcome:
        if not isinstance(count, int) or not isinstance(sides, int):
            return Outcome(key=DECLINED)
        if not (1 <= count <= MAX_DICE and 2 <= sides <= MAX_SIDES):
            return Outcome(
                key="core.random.error.too_many",
                severity="warning",
                facts={
                    "dice": NumberFact(value=str(MAX_DICE)),
                    "sides": NumberFact(value=str(MAX_SIDES)),
                },
            )
        shown = [secrets.randbelow(sides) + 1 for _ in range(count)]
        facts = {
            "total": NumberFact(value=str(sum(shown))),
            "count": CountFact(value=count),
            "sides": CountFact(value=sides),
        }
        if count == 1:
            return Outcome(key="core.random.dice", facts={**facts})
        dice = ListFact(items=tuple(str(d) for d in shown))
        return Outcome(key="core.random.dice", facts={**facts, "dice": dice})

    def _number(self, lowest: object, highest: object) -> Outcome:
        if highest is None:
            ends = (1, 10) if lowest is None else None
        elif lowest is None:
            top = whole(str(highest))
            ends = None if top is None else (min(1, top), max(1, top))
        else:
            ends = _between(str(lowest), str(highest))
        if ends is None or ends[0] < -LIMIT or ends[1] > LIMIT:
            return Outcome(
                key="core.random.error.range",
                severity="warning",
                facts={
                    "lowest": NumberFact(value=str(-LIMIT)),
                    "highest": NumberFact(value=str(LIMIT)),
                },
            )
        low, high = ends
        return Outcome(
            key="core.random.number",
            facts={
                "number": NumberFact(value=str(low + secrets.randbelow(high - low + 1))),
                "lowest": NumberFact(value=str(low)),
                "highest": NumberFact(value=str(high)),
            },
        )

    def _pick(self, text: str) -> Outcome:
        given = choices(text)
        if len(given) < 2:
            return Outcome(key=DECLINED)
        choice = secrets.choice(given)
        return Outcome(
            key="core.random.pick",
            facts={
                "choice": TextFact(value=choice),
                "others": ListFact(items=tuple(c for c in given if c != choice)),
            },
        )
