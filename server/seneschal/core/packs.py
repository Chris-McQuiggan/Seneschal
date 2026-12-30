"""The outcomes a pack can word, and sample facts for the pack editor's preview (design 6.2).

The catalogue joins the outcomes every module declares in its manifest with the core's own. A
key ending in `.*` is a family: its lines go on the parent key (`core.ha.error.*` on
`core.ha.error`), which every member falls back to.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence

from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError
from whenever import Instant, TimeDelta

from seneschal.api import (
    AgendaFact,
    AgendaItem,
    CountFact,
    DateFact,
    DurationFact,
    Fact,
    FactSpec,
    InstantFact,
    ListFact,
    Manifest,
    NumberFact,
    OutcomeSpec,
    RoomFact,
    TextFact,
    TimerItem,
    TimersFact,
    WeatherFact,
    WeatherItem,
    WeatherSpell,
)
from seneschal.core import markup
from seneschal.core.responder import says_more

LOCALE_PATTERN = re.compile(r"^[a-z]{2,3}(-[A-Z]{2})?$")
SAMPLE_ROOM = RoomFact(area_id="kitchen", name="Kitchen")

#: Outcomes the core itself produces, outside any module.
CORE_OUTCOMES = (
    OutcomeSpec(key="core.error.internal", description="Something went wrong inside Seneschal"),
    OutcomeSpec(key="core.stt.unavailable", description="No speech-to-text server could hear it"),
    OutcomeSpec(
        key="core.voice.unavailable",
        description="The fallback line, said when no TTS server can speak",
    ),
    OutcomeSpec(
        key="core.character.not_permitted",
        description="The request needs a skill or tool this character may not use",
        facts={
            "tool": FactSpec(
                type="text",
                example=TextFact(value="core.maths.calculate"),
                description="The tool the request matched",
            ),
            "skill": FactSpec(
                type="text",
                example=TextFact(value="core.skill.maths"),
                description="The skill that offers it",
            ),
            "others": FactSpec(
                type="list",
                optional=True,
                example=ListFact(items=("Cook",)),
                description="The other characters that may use it; missing when none may",
            ),
        },
    ),
)


_PROMPT = FactSpec(
    type="text",
    example=TextFact(value="Please turn on the lights in the kitchen and close the curtains."),
    description="The sentence to say next",
)
ENROLMENT_OUTCOMES = (
    OutcomeSpec(
        key="core.enrolment.next",
        description="A sentence said to a satellite in enrolment was kept; asks for the next",
        facts={
            "prompt": _PROMPT,
            "count": FactSpec(
                type="count", example=CountFact(value=2), description="Sentences kept so far"
            ),
            "needed": FactSpec(
                type="count", example=CountFact(value=5), description="Sentences needed in all"
            ),
        },
    ),
    OutcomeSpec(
        key="core.enrolment.again",
        description="A sentence said to a satellite in enrolment could not be used; asks again",
        facts={"prompt": _PROMPT},
    ),
    OutcomeSpec(
        key="core.enrolment.done",
        description="Enrolment through a satellite has finished",
        facts={
            "person": FactSpec(
                type="text", example=TextFact(value="Sam"), description="Who was enrolled"
            )
        },
    ),
)


def _name(example: str, description: str) -> FactSpec:
    return FactSpec(type="text", example=TextFact(value=example), description=description)


#: Saying who you are, and asking (design 6.5, 7.3).
PERSON_OUTCOMES = (
    OutcomeSpec(
        key="core.person.claimed",
        description="Someone said who they are, and nothing else",
        facts={"person": _name("Sam", "Who they said they are")},
    ),
    OutcomeSpec(
        key="core.person.claim_refused",
        description=(
            "Someone said they are one person, but their voice is another's; said before the "
            "request's own reply, which is for the person the voice matched"
        ),
        facts={
            "person": _name("Alex", "Who the voice matched"),
            "claimed": _name("Sam", "Who they said they are"),
        },
    ),
    OutcomeSpec(
        key="core.person.unknown",
        description="The request needs to know who is speaking, and nobody it could be was named",
    ),
    OutcomeSpec(
        key="core.person.voice_unavailable",
        description="The request needs a voice it knows, and voices cannot be recognised now",
    ),
    OutcomeSpec(key="core.ask.person", description="Asks who is speaking; the request waits"),
    OutcomeSpec(
        key="core.ask.room",
        description="Asks which room the request is for; the request waits (design 6.5, 8)",
    ),
    OutcomeSpec(
        key="core.ask.cancelled",
        description='Someone ended the conversation, such as with "never mind"; nothing is done',
    ),
    OutcomeSpec(
        key="core.ask.called",
        description="Someone said the character's name and nothing else; asks what they want",
    ),
    OutcomeSpec(
        key="core.ask.nothing_again",
        description='"Say that again", when nothing was said there in the last five minutes, or it '
        "was for somebody else",
    ),
    OutcomeSpec(
        key="core.room.unknown",
        description="A room was needed, and the one given is not a room Seneschal knows",
        facts={
            "room": FactSpec(
                type="text",
                optional=True,
                example=TextFact(value="attic"),
                description="What was said; missing when nothing could be asked",
            )
        },
    ),
    OutcomeSpec(
        key="core.ask.person_between",
        description="Asks which of two people is speaking; the request waits",
        facts={
            "first": _name("Sam", "The person the voice was most like"),
            "second": _name("Alex", "The person it was next most like"),
        },
    ),
)


class SourceTool(BaseModel):
    """A read-only tool that can fetch real facts for an outcome, and the arguments it takes:
    each a name and `string`, or `string?` when it may be left out."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tool: str
    module: str
    arguments: dict[str, str]


class CatalogueEntry(BaseModel):
    """An outcome key the pack editor offers, who declares it and the facts it carries."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    key: str
    source: str
    family: bool = False
    description: str = ""
    facts: dict[str, FactSpec]
    #: Whether Seneschal's plain line for it says more than "Done.", and so comes before the pack's
    #: `_default`.
    plain: bool = False
    #: Read-only tools that return this outcome, to fetch real facts with; empty when only a
    #: request that changes something, or none at all, gives them.
    sources: tuple[SourceTool, ...] = ()


def _sources(key: str, family: bool, manifests: Iterable[Manifest]) -> tuple[SourceTool, ...]:
    found: list[SourceTool] = []
    for manifest in manifests:
        for tool in manifest.tools:
            gives = any(o == key or (family and o.startswith(f"{key}.")) for o in tool.outcomes)
            simple = all(t in {"string", "string?"} for t in tool.arguments.values())
            if tool.read_only and gives and simple:
                arguments = {name: str(t) for name, t in tool.arguments.items()}
                found.append(SourceTool(tool=tool.id, module=manifest.id, arguments=arguments))
    return tuple(found)


def catalogue(
    manifests: Iterable[Manifest],
    runtime: Iterable[tuple[str, Sequence[OutcomeSpec]]] = (),
) -> list[CatalogueEntry]:
    """Every outcome the core and its modules declare, once each, sorted by key: those in
    manifests first, then those modules declare as they run (`runtime`, by module), such as the
    outcomes display clients name."""
    manifests = list(manifests)
    found: dict[str, CatalogueEntry] = {}
    sources = [("core", CORE_OUTCOMES + ENROLMENT_OUTCOMES + PERSON_OUTCOMES)] + [
        (m.id, m.outcomes) for m in manifests
    ]
    sources += [(mid, tuple(specs)) for mid, specs in runtime]
    for source, specs in sources:
        for spec in specs:
            family = spec.key.endswith(".*")
            key = spec.key.removesuffix(".*")
            found.setdefault(
                key,
                CatalogueEntry(
                    key=key,
                    source=source,
                    family=family,
                    description=spec.description,
                    facts=dict(spec.facts),
                    plain=says_more(key),
                    sources=_sources(key, family, manifests),
                ),
            )
    return sorted(found.values(), key=lambda e: e.key)


class _Variant(BaseModel):
    """What a pack says, whatever else it has on when it does."""

    say: str | list[str]


_PACK = TypeAdapter(dict[str, list[_Variant]])


def cues(packs: Iterable[str]) -> Counter[str]:
    """How many of the lines in these packs have each cue. A pack that does not load has none:
    the pack editor says what is wrong with it."""
    found: Counter[str] = Counter()
    for text in packs:
        try:
            pack = _PACK.validate_json(text)
        except ValidationError:
            continue
        for variant in (v for variants in pack.values() for v in variants):
            for line in [variant.say] if isinstance(variant.say, str) else variant.say:
                found.update({c.name for c in markup.parse(line).cues})
    return found


def sample_fact(name: str, spec: FactSpec, now: Instant, timezone: str) -> Fact:
    """The spec's example, or a made-up value of its type."""
    if spec.example is not None:
        return spec.example
    match spec.type:
        case "text":
            return TextFact(value=name.replace("_", " "))
        case "count":
            return CountFact(value=3)
        case "number":
            return NumberFact(value="2.5")
        case "duration":
            return DurationFact.of(TimeDelta(minutes=5, seconds=30))
        case "instant":
            return InstantFact.of(now)
        case "date":
            return DateFact.of(now.to_tz(timezone).date())  # pyright: ignore[reportUnknownMemberType]
        case "room":
            return SAMPLE_ROOM
        case "list":
            return ListFact(items=("the kitchen light", "the hall light"))
        case "agenda":
            today = now.to_tz(timezone).date()  # pyright: ignore[reportUnknownMemberType]
            days = ((today, "the first thing"), (today.add(days=1), "the second"))
            return AgendaFact(items=tuple(AgendaItem(iso=d.format_iso(), name=n) for d, n in days))
        case "timers":
            return TimersFact(
                items=(
                    TimerItem(name="pasta", length_ms=600_000, left_ms=240_000),
                    TimerItem(length_ms=900_000, left_ms=480_000),
                )
            )
        case "weather":
            tomorrow = now.to_tz(timezone).date().add(days=1)  # pyright: ignore[reportUnknownMemberType]
            rain = WeatherSpell(what="rain", amount="light")
            item = WeatherItem(iso=tomorrow.format_iso(), sky="cloudy", low=4, high=11)
            return WeatherFact(items=(item.model_copy(update={"spells": (rain,)}),))


def sample_facts(
    entry: CatalogueEntry | None,
    now: Instant,
    timezone: str,
    *,
    optional: bool = True,
) -> dict[str, Fact]:
    """Facts for previewing an outcome: every required fact, and the optional ones too unless
    `optional` is false."""
    if entry is None:
        return {}
    return {
        name: sample_fact(name, spec, now, timezone)
        for name, spec in entry.facts.items()
        if optional or not spec.optional
    }
