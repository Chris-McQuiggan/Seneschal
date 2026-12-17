"""`intent.templates`: matches transcripts to tool calls with hassil sentence templates
(design 3.3 step 5, 9.1).

Sentence files use hassil's structure (the one Home Assistant's intents use), written as plain
JSON (ADR-014): `{"language": "en", "intents": {...}, "lists": {...}, "expansion_rules": {...}}`.
An intent's name is the tool ID it calls and its slots are the tool's arguments. Sources come
from the running modules and from the administrator's `sentences/<locale>/` directory; a source
with an error is left out and named in the problems.

A match becomes a tool call only when its arguments fit the tool's argument schema: each
argument's type (`string`, `integer`, `number`, `boolean`), with a trailing `?` for one that may
be left out. Anything else is not matched, so the request goes to Home Assistant's agent.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, cast

from hassil import Intents, recognize_best
from pydantic import BaseModel, ConfigDict

from seneschal.api import (
    MODULE_API_VERSION,
    ArgumentValue,
    Health,
    IntentMatch,
    Manifest,
    Module,
    ModuleHost,
    RequestContext,
    ToolSpec,
)

SECTIONS = ("intents", "lists", "expansion_rules")


class IntentTemplatesSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Tools whose sentences are not matched; their requests go to Home Assistant.
    disabled_tools: tuple[str, ...] = ()


def coerce(kind: str, value: object) -> ArgumentValue | None:
    """A slot value as the schema's type, or None when it does not fit."""
    match kind:
        case "string":
            text = str(value).strip() if isinstance(value, str | int | float) else ""
            return text or None
        case "integer":
            if isinstance(value, bool):
                return None
            if isinstance(value, int):
                return value
            if isinstance(value, float) and value.is_integer():
                return int(value)
            if isinstance(value, str) and value.strip().lstrip("-").isdigit():
                return int(value)
            return None
        case "number":
            if isinstance(value, bool):
                return None
            if isinstance(value, int | float):
                return value
            try:
                return float(str(value))
            except ValueError:
                return None
        case "boolean":
            return value if isinstance(value, bool) else None
        case _:
            return None


def fit_arguments(spec: ToolSpec, slots: Mapping[str, object]) -> dict[str, ArgumentValue] | None:
    """The slots as the tool's arguments, or None when they do not fit its schema."""
    schema = {k: str(v) for k, v in spec.arguments.items()}
    if set(slots) - set(schema):
        return None
    out: dict[str, ArgumentValue] = {}
    for name, declared in schema.items():
        optional = declared.endswith("?")
        if name not in slots:
            if optional:
                continue
            return None
        value = coerce(declared.removesuffix("?"), slots[name])
        if value is None:
            return None
        out[name] = value
    return out


def _check(intents: Intents) -> None:
    """Parse every sentence now: hassil parses them only when first used."""
    for intent in intents.intents.values():
        for data in intent.data:
            _ = data.sentences


def _merge(target: dict[str, Any], source: Mapping[str, Any], where: str) -> list[str]:
    problems: list[str] = []
    for section in SECTIONS:
        part = source.get(section, {})
        if not isinstance(part, dict):
            problems.append(f"{where}: {section} is not an object")
            continue
        into = cast("dict[str, Any]", target.setdefault(section, {}))
        for key, value in cast("dict[str, Any]", part).items():
            if section == "intents" and key in into:
                existing = cast("dict[str, Any]", into[key])
                data = cast("list[Any]", existing.setdefault("data", []))
                data.extend(cast("dict[str, Any]", value).get("data", []))
            elif key in into and into[key] != value:
                problems.append(f"{where}: {section} {key!r} is already defined differently")
            else:
                into[key] = value
    return problems


class TemplateIntents(Module[IntentTemplatesSettings]):
    settings_model = IntentTemplatesSettings

    def __init__(self, host: ModuleHost, settings: IntentTemplatesSettings) -> None:
        super().__init__(host, settings)
        self._intents: dict[str, Intents] = {}
        self._tools: dict[str, ToolSpec] = {}
        self._problems: tuple[str, ...] = ()

    @classmethod
    def manifest(cls) -> Manifest:
        return Manifest(
            id="intent.templates",
            version="0.1.0",
            api=MODULE_API_VERSION,
            kinds=("intent",),
            resources="a few MB of compiled templates",
        )

    def load_sentences(
        self, sources: Mapping[str, Mapping[str, str]], tools: Mapping[str, ToolSpec]
    ) -> tuple[str, ...]:
        problems: list[str] = []
        merged: dict[str, dict[str, Any]] = {}
        for source, locales in sorted(sources.items()):
            for locale, text in sorted(locales.items()):
                where = f"{source} ({locale})"
                try:
                    raw = json.loads(text)
                except ValueError as err:
                    problems.append(f"{where}: not valid JSON: {err}")
                    continue
                if not isinstance(raw, dict):
                    problems.append(f"{where}: a sentence file is an object")
                    continue
                data = cast("dict[str, Any]", raw)
                try:
                    _check(Intents.from_dict({"language": locale, "intents": {}, **data}))
                except Exception as err:
                    problems.append(f"{where}: {type(err).__name__}: {err}")
                    continue
                target = merged.setdefault(locale, {"language": locale, "intents": {}})
                problems.extend(_merge(target, data, where))
        compiled: dict[str, Intents] = {}
        usable = set(tools) - set(self.settings.disabled_tools)
        for locale, data in merged.items():
            intents = cast("dict[str, Any]", data.get("intents", {}))
            data["intents"] = {k: v for k, v in intents.items() if k in usable}
            try:
                compiled[locale] = Intents.from_dict(data)
            except Exception as err:
                problems.append(f"{locale}: {type(err).__name__}: {err}")
        self._intents = compiled
        self._tools = dict(tools)
        self._problems = tuple(problems)
        for p in problems:
            self.host.logger.warning("sentence problem: %s", p)
        self.host.report_health(self.health())
        return self._problems

    def health(self) -> Health:
        if not self._intents:
            return Health.down("no sentences loaded")
        if self._problems:
            return Health.degraded(f"{len(self._problems)} sentence problems")
        return Health.ok()

    def _locale(self, language: str) -> Intents | None:
        tag = language.replace("_", "-")
        return self._intents.get(tag) or self._intents.get(tag.split("-")[0])

    def recognize(self, text: str, context: RequestContext) -> IntentMatch | None:
        intents = self._locale(context.language)
        if intents is None or not text.strip():
            return None
        result = recognize_best(text, intents)
        if result is None:
            return None
        spec = self._tools.get(result.intent.name)
        if spec is None:
            return None
        slots: dict[str, object] = {k: e.value for k, e in result.entities.items()}
        arguments = fit_arguments(spec, slots)
        if arguments is None:
            self.host.logger.info("sentence for %s matched with unfit arguments", spec.id)
            return None
        return IntentMatch(tool_id=spec.id, arguments=arguments)
