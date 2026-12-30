"""`core.responder.templates`: words outcomes from each character's response packs (design 6.2).

A pack is `packs/<locale>.json` in the character's directory: for each outcome key, a list of
variants with `say` (a line or a list of lines), an optional `when` and an optional `weight`.
A list of lines expands at load into one variant per line. A line is chosen at random by
weight from the variants whose condition holds and whose placeholders all have facts, avoiding
the last few lines used for that outcome. An outcome with no line falls back to its parent key
(`core.ha.error.timeout` to `core.ha.error`), then to `_default`; with none there either, the
core's plain responder answers.
"""

from __future__ import annotations

import difflib
import json
import random
import re
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from seneschal.api import (
    MODULE_API_VERSION,
    Health,
    LinePreview,
    Manifest,
    Module,
    ModuleHost,
    Outcome,
    Reference,
    RequestContext,
    formatting,
)
from seneschal.api.outcome import (
    AgendaFact,
    DateFact,
    Fact,
    InstantFact,
    ListFact,
    TextFact,
    TimersFact,
    WeatherFact,
)
from seneschal.modules.responder_templates import conditions

KEY = re.compile(r"^(_default|[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+)$")
PLACEHOLDER = formatting.PLACEHOLDER
MAX_LINE = 1000
#: Any cues, then a placeholder: a line that starts with a fact.
_LEADING_FACT = re.compile(r"((?:\[[^\]]*\]\s*)*)\{[a-z]")


class ResponderTemplatesSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    #: How many recent lines per outcome to avoid repeating.
    avoid_repeats: int = Field(default=3, ge=0, le=20)


class _VariantFile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    say: str | list[str] = Field(min_length=1)
    when: str | None = None
    weight: float = Field(default=1.0, gt=0, le=1000)


@dataclass(frozen=True)
class Variant:
    line: str
    when: conditions.Condition | None
    weight: float
    needs: frozenset[str]


type Pack = dict[str, tuple[Variant, ...]]


def _placeholders(line: str) -> frozenset[str]:
    names = {m.group(1) for m in PLACEHOLDER.finditer(line) if m.group(1)}
    specs = {m.group(2) for m in PLACEHOLDER.finditer(line) if m.group(2)}
    if specs - formatting.SPECS:
        raise ValueError(f"unknown format {sorted(specs - formatting.SPECS)[0]!r}")
    stray = PLACEHOLDER.sub("", line)
    if "{" in stray or "}" in stray:
        raise ValueError("a brace that is not a placeholder: write {{ or }}")
    return frozenset(names)


def _specs(fact: Fact) -> tuple[str | None, ...]:
    """The placeholder formats a fact offers: none; for times and dates also their parts, for a
    list its items as a choice, for an agenda its days, also the only one, for timers what they
    are called, as a choice too, and for the weather what there is, and when."""
    if isinstance(fact, InstantFact):
        return (None, "time", "date", "day", "relative")
    if isinstance(fact, DateFact):
        return (None, "date", "day", "relative")
    if isinstance(fact, ListFact):
        return (None, "or")
    if isinstance(fact, AgendaFact):
        return (None, "relative", "day")
    if isinstance(fact, TimersFact):
        return (None, "names", "or")
    if isinstance(fact, WeatherFact):
        return (None, "expect", "when")
    return (None,)


def _with_guess(name: str, known: Mapping[str, object] | tuple[str, ...]) -> str:
    """`name`, and the known name it was likely meant to be."""
    guess = difflib.get_close_matches(name, list(known), n=1, cutoff=0.6)
    return f"{name} (did you mean {guess[0]}?)" if guess else name


def _condition_warnings(condition: conditions.Condition, outcome: Outcome) -> tuple[str, ...]:
    """Names in a condition that give nothing whatever the facts: a fact these facts lack, a
    field the fact does not have, or a context or person name that does not exist."""
    found: list[str] = []
    for path in conditions.paths(condition):
        root, rest = path[0], path[1:]
        text = ".".join(path)
        if root == "facts" and rest:
            fact = outcome.facts.get(rest[0])
            if fact is None:
                found.append(f"{text}: no fact {_with_guess(rest[0], outcome.facts)} here, so none")
            elif len(rest) == 2 and rest[1] not in type(fact).model_fields:
                fields = [f for f in type(fact).model_fields if f != "type"]
                found.append(f"{text}: no field {_with_guess(rest[1], tuple(fields))}")
            elif len(rest) > 2:
                found.append(f"{text}: too many parts")
        elif root == "context" and (len(rest) != 1 or rest[0] not in conditions.CONTEXT_NAMES):
            found.append(
                f"{text}: no such name; context offers {', '.join(conditions.CONTEXT_NAMES)}"
            )
        elif root == "person" and (
            len(rest) > 1 or (rest and rest[0] not in conditions.PERSON_FIELDS)
        ):
            found.append(
                f"{text}: no such name; person offers {', '.join(conditions.PERSON_FIELDS)}"
            )
    return tuple(dict.fromkeys(found))


def _with_context(outcome: Outcome, context: RequestContext) -> Outcome:
    """The outcome with the speaker's name as `{person}`, when the core knows who is speaking,
    so that a line can address them; a line that says `{person}` is skipped when no one is
    known. The next sunrise and sunset are `{sunrise}` and `{sunset}` in the same way, while
    Home Assistant reports them. A fact of the outcome's own of the same name comes first."""
    extra: dict[str, Fact] = {}
    if context.person is not None:
        extra["person"] = TextFact(value=context.person.name)
    world = context.world
    if world is not None:
        for name in conditions.WORLD_TIMES:
            ms = getattr(world, f"{name}_ms")
            if ms is not None:
                extra[name] = InstantFact(epoch_ms=ms)
    extra = {k: v for k, v in extra.items() if k not in outcome.facts}
    if not extra:
        return outcome
    return outcome.model_copy(update={"facts": {**outcome.facts, **extra}})


def _no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    seen: dict[str, object] = {}
    for key, value in pairs:
        if key in seen:
            raise ValueError(f"duplicate key {key!r}")
        seen[key] = value
    return seen


def parse_pack(text: str) -> tuple[Pack, list[str]]:
    """A pack from its JSON text, and the problems found. Invalid entries are left out."""
    problems: list[str] = []
    try:
        raw: object = json.loads(text, object_pairs_hook=_no_duplicates)
    except ValueError as err:
        return {}, [f"not valid JSON: {err}"]
    if not isinstance(raw, dict):
        return {}, ["a pack is an object of outcome keys"]
    pack: Pack = {}
    for raw_key, entries in raw.items():  # pyright: ignore[reportUnknownVariableType]
        key = str(raw_key)  # pyright: ignore[reportUnknownArgumentType]
        if not KEY.match(key):
            problems.append(f"{key}: not an outcome key")
            continue
        if not isinstance(entries, list):
            problems.append(f"{key}: expected a list of variants")
            continue
        variants: list[Variant] = []
        for n, entry in enumerate(entries):  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
            where = f"{key}[{n}]"
            try:
                spec = _VariantFile.model_validate(entry)
                when = conditions.parse(spec.when) if spec.when else None
                lines = [spec.say] if isinstance(spec.say, str) else spec.say
                for line in lines:
                    if not line.strip() or len(line) > MAX_LINE:
                        raise ValueError("a line is empty or too long")
                    variants.append(Variant(line, when, spec.weight, _placeholders(line)))
            except (ValidationError, conditions.ConditionError, ValueError) as err:
                problems.append(f"{where}: {_short(err)}")
        if variants:
            pack[key] = tuple(variants)
    return pack, problems


def _short(err: Exception) -> str:
    if isinstance(err, ValidationError):
        first = err.errors()[0]
        place = ".".join(str(p) for p in first["loc"])
        return f"{place}: {first['msg']}" if place else first["msg"]
    return str(err)


def _fallback_keys(outcome: Outcome) -> list[str]:
    parts = outcome.key.split(".")
    keys = [".".join(parts[:i]) for i in range(len(parts), 1, -1)]
    return [*keys, *([outcome.like] if outcome.like else []), "_default"]


def _locale_candidates(language: str) -> list[str]:
    tag = language.replace("_", "-")
    base = tag.split("-")[0]
    return [tag, base] if tag != base else [tag]


class TemplateResponder(Module[ResponderTemplatesSettings]):
    settings_model = ResponderTemplatesSettings

    def __init__(
        self,
        host: ModuleHost,
        settings: ResponderTemplatesSettings,
        rng: random.Random | None = None,
    ) -> None:
        super().__init__(host, settings)
        self._packs: dict[str, dict[str, Pack]] = {}
        self._shared: dict[str, Pack] = {}
        self._problems: dict[str, tuple[str, ...]] = {}
        self._recent: dict[tuple[str, str, str], deque[str]] = {}
        self._rng = rng or random.Random()

    @classmethod
    def manifest(cls) -> Manifest:
        return Manifest(
            id="core.responder.templates",
            version="0.1.0",
            api=MODULE_API_VERSION,
            kinds=("responder",),
            resources="the loaded packs",
        )

    def load_packs(self, character_id: str, packs: Mapping[str, str]) -> tuple[str, ...]:
        loaded: dict[str, Pack] = {}
        problems: list[str] = []
        for locale, text in packs.items():
            pack, found = parse_pack(text)
            loaded[locale] = pack
            problems.extend(f"{locale}: {p}" for p in found)
        self._packs[character_id] = loaded
        self._problems[character_id] = tuple(problems)
        self._recent = {k: v for k, v in self._recent.items() if k[0] != character_id}
        for p in problems:
            self.host.logger.warning("pack problem for character %s: %s", character_id, p)
        self.host.report_health(self.health())
        return tuple(problems)

    def load_shared_packs(self, packs: Mapping[str, str]) -> tuple[str, ...]:
        problems: list[str] = []
        self._shared = {}
        for locale, text in packs.items():
            self._shared[locale], found = parse_pack(text)
            problems.extend(f"{locale}: {p}" for p in found)
        for p in problems:
            self.host.logger.warning("problem with the lines for every character: %s", p)
        return tuple(problems)

    def check_pack(self, text: str) -> list[str]:
        """The problems in a pack's text, as `load_packs` would report them."""
        return parse_pack(text)[1]

    def preview_lines(
        self, text: str, key: str, outcome: Outcome, context: RequestContext
    ) -> list[LinePreview]:
        """Each line written for `key`, rendered with `outcome`'s facts, or why it would not be
        used. Problems elsewhere in the pack do not stop the preview."""
        try:
            raw: object = json.loads(text, object_pairs_hook=_no_duplicates)
        except ValueError:
            return []
        entries: object = raw.get(key) if isinstance(raw, dict) else None  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        if not isinstance(entries, list):
            return []
        previews: list[LinePreview] = []
        for group, entry in enumerate(entries):  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
            try:
                spec = _VariantFile.model_validate(entry)
            except ValidationError as err:
                previews.append(LinePreview(group=group, line=0, source="", reason=_short(err)))
                continue
            lines = [spec.say] if isinstance(spec.say, str) else spec.say
            for n, line in enumerate(lines):
                previews.append(self._preview(group, n, line, spec.when, outcome, context))
        return previews

    def _preview(  # noqa: PLR0917 - one line's parts
        self,
        group: int,
        n: int,
        line: str,
        when: str | None,
        outcome: Outcome,
        context: RequestContext,
    ) -> LinePreview:
        base = LinePreview(group=group, line=n, source=line)
        outcome = _with_context(outcome, context)
        try:
            if not line.strip() or len(line) > MAX_LINE:
                raise ValueError("a line is empty or too long")
            needs = _placeholders(line)
            condition = conditions.parse(when) if when else None
        except (conditions.ConditionError, ValueError) as err:
            return base.model_copy(update={"reason": str(err)})
        if condition is not None:
            base = base.model_copy(update={"warnings": _condition_warnings(condition, outcome)})
        missing = sorted(needs - outcome.facts.keys())
        if missing:
            named = ", ".join(_with_guess(m, outcome.facts) for m in missing)
            return base.model_copy(update={"reason": f"needs {named}"})
        if condition is not None and not condition(outcome.facts, context):
            return base.model_copy(update={"reason": "its condition does not hold"})
        return base.model_copy(update={"text": self._render(line, outcome, context)})

    def references(self, outcome: Outcome, context: RequestContext) -> list[Reference]:
        found: list[Reference] = []
        for name, fact in sorted(outcome.facts.items()):
            for spec in _specs(fact):
                text = f"{{{name}:{spec}}}" if spec else f"{{{name}}}"
                try:
                    said: str | None = formatting.fact(fact, context.timezone, spec=spec)
                except (ValueError, KeyError):
                    said = None
                found.append(Reference(kind="line", text=text, value=said, fact=name))
            for path in [("facts", name)] + [
                ("facts", name, f) for f in conditions.fact_fields(fact)
            ]:
                value = conditions.value_of(path, outcome.facts, context)
                found.append(
                    Reference(
                        kind="condition",
                        text=".".join(path),
                        value=conditions.literal(value),
                        fact=name,
                    )
                )
        others = [("context", n) for n in conditions.CONTEXT_NAMES]
        others += [("person",)] + [("person", f) for f in conditions.PERSON_FIELDS]
        others += [("world", n) for n in (*conditions.WORLD_LISTS, "date", *conditions.WORLD_TIMES)]
        if context.world is not None:
            others += [("world", f) for f in sorted(context.world.facts)]
            others += [("world", "day", *e.split(".")) for e in sorted(context.world.event_day)]
        for path in others:
            value = conditions.value_of(path, outcome.facts, context)
            found.append(
                Reference(kind="condition", text=".".join(path), value=conditions.literal(value))
            )
        return found

    def health(self) -> Health:
        bad = sorted(c for c, p in self._problems.items() if p)
        if bad:
            return Health.degraded(f"pack problems for {', '.join(bad)}")
        return Health.ok()

    @staticmethod
    def _in_language(packs: Mapping[str, Pack], context: RequestContext) -> tuple[str, Pack] | None:
        for locale in _locale_candidates(context.language):
            if locale in packs:
                return locale, packs[locale]
        base = _locale_candidates(context.language)[-1]
        for locale in sorted(packs):
            if locale.split("-")[0] == base:
                return locale, packs[locale]
        return None

    def respond(
        self, outcome: Outcome, context: RequestContext, *, catch_all: bool = True
    ) -> str | None:
        found = self._in_language(self._packs.get(context.character_id, {}), context)
        shared = self._in_language(self._shared, context)
        if found is None and shared is None:
            return None
        empty: Pack = {}
        locale, pack = found or ("", empty)
        everyone = shared[1] if shared else empty
        outcome = _with_context(outcome, context)
        for key in _fallback_keys(outcome):
            if key == "_default" and not catch_all:
                return None
            line = self._choose(
                pack.get(key, ()), (context.character_id, locale, key), outcome, context
            )
            if line is None and key == outcome.key:
                line = self._choose(
                    everyone.get(key, ()), (context.character_id, "shared", key), outcome, context
                )
            if line is not None:
                return line
        return None

    def _choose(
        self,
        variants: tuple[Variant, ...],
        recent_key: tuple[str, str, str],
        outcome: Outcome,
        context: RequestContext,
    ) -> str | None:
        usable = [
            v
            for v in variants
            if v.needs <= outcome.facts.keys()
            and (v.when is None or v.when(outcome.facts, context))
        ]
        if not usable:
            return None
        recent = self._recent.setdefault(recent_key, deque(maxlen=self.settings.avoid_repeats))
        # With too few lines to avoid every recent one, the oldest may be said again first, so
        # that the last line is not said twice in a row while there is another.
        avoid = list(recent)
        while not (fresh := [v for v in usable if v.line not in avoid]):
            avoid.pop(0)
        chosen = self._rng.choices(fresh, weights=[v.weight for v in fresh])[0]
        if recent.maxlen:
            recent.append(chosen.line)
        return self._render(chosen.line, outcome, context)

    @staticmethod
    def _render(line: str, outcome: Outcome, context: RequestContext) -> str:
        text = formatting.render(line, outcome.facts, context.timezone)
        start = _LEADING_FACT.match(line)
        if start is None:
            return text
        # "{room} lights, on" starts a sentence with a name kept in lower case.
        cues = start.end(1)
        first, rest = text[cues : cues + 1], text[cues + 1 :]
        return text if rest[:1].isupper() else f"{text[:cues]}{first.upper()}{rest}"
