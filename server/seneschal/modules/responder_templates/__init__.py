"""`responder.templates`: words outcomes from each character's response packs (design 6.2).

A pack is `packs/<locale>.json` in the character's directory: for each outcome key, a list of
variants with `say` (a line or a list of lines), an optional `when` and an optional `weight`.
A list of lines expands at load into one variant per line. A line is chosen at random by
weight from the variants whose condition holds and whose placeholders all have facts, avoiding
the last few lines used for that outcome. An outcome with no line falls back to its parent key
(`ha.error.timeout` to `ha.error`), then to `_default`; with none there either, the core's plain
responder answers.
"""

from __future__ import annotations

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
    Manifest,
    Module,
    ModuleHost,
    Outcome,
    RequestContext,
    formatting,
)
from seneschal.modules.responder_templates import conditions

KEY = re.compile(r"^(_default|[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+)$")
PLACEHOLDER = formatting.PLACEHOLDER
MAX_LINE = 1000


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


def _fallback_keys(key: str) -> list[str]:
    parts = key.split(".")
    keys = [".".join(parts[:i]) for i in range(len(parts), 1, -1)]
    return [*keys, "_default"]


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
        self._problems: dict[str, tuple[str, ...]] = {}
        self._recent: dict[tuple[str, str, str], deque[str]] = {}
        self._rng = rng or random.Random()

    @classmethod
    def manifest(cls) -> Manifest:
        return Manifest(
            id="responder.templates",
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

    def health(self) -> Health:
        bad = sorted(c for c, p in self._problems.items() if p)
        if bad:
            return Health.degraded(f"pack problems for {', '.join(bad)}")
        return Health.ok()

    def _pack(self, context: RequestContext) -> tuple[str, Pack] | None:
        packs = self._packs.get(context.character_id, {})
        for locale in _locale_candidates(context.language):
            if locale in packs:
                return locale, packs[locale]
        base = _locale_candidates(context.language)[-1]
        for locale in sorted(packs):
            if locale.split("-")[0] == base:
                return locale, packs[locale]
        return None

    def respond(self, outcome: Outcome, context: RequestContext) -> str | None:
        found = self._pack(context)
        if found is None:
            return None
        locale, pack = found
        for key in _fallback_keys(outcome.key):
            line = self._choose(
                pack.get(key, ()), (context.character_id, locale, key), outcome, context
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
        fresh = [v for v in usable if v.line not in recent] or usable
        chosen = self._rng.choices(fresh, weights=[v.weight for v in fresh])[0]
        if recent.maxlen:
            recent.append(chosen.line)
        return self._render(chosen.line, outcome, context)

    @staticmethod
    def _render(line: str, outcome: Outcome, context: RequestContext) -> str:
        return formatting.render(line, outcome.facts, context.timezone)
