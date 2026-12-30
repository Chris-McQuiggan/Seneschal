"""`core.intent.templates`: matches transcripts to tool calls with hassil sentence templates
(design 3.3 step 5, 9.1).

Sentence files use hassil's structure (the one Home Assistant's intents use), written as plain
JSON (ADR-014): `{"language": "en", "intents": {...}, "lists": {...}, "expansion_rules": {...}}`.
An intent's name is the tool ID it calls and its slots are the tool's arguments. Sources come
from the running modules and from the administrator's `sentences/<locale>/` directory; a source
with an error is left out and named in the problems.

A match becomes a tool call only when its arguments fit the tool's argument schema: each
argument's type (`string`, `integer`, `number`, `boolean`), with a trailing `?` for one that may
be left out. Anything else is not matched, so the request goes to Home Assistant's agent.

A language's sentences are also those of its regions: `en` for a request in `en-GB`, beside any
of `en-GB`'s own, whose lists and rules replace those of the same name.

No sentence needs to allow for politeness: a request is matched without its "could you" and "please"
first, and then as it was said.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from itertools import islice
from typing import Any, cast

from hassil import Intents
from hassil.expression import Expression, Group, ListReference, RuleReference
from hassil.intents import RangeSlotList, TextSlotList, WildcardSlotList
from hassil.intents import SlotList as HassilSlotList
from hassil.models import MatchEntity
from hassil.parse_expression import parse_sentence
from hassil.recognize import RecognizeResult, recognize_ranked
from pydantic import BaseModel, ConfigDict

from seneschal.api import (
    MODULE_API_VERSION,
    ArgumentValue,
    Claim,
    Health,
    IntentMatch,
    Manifest,
    Module,
    ModuleHost,
    RequestContext,
    SentenceState,
    SlotList,
    ToolSpec,
    without_politeness,
)

SECTIONS = ("intents", "lists", "expansion_rules")
#: In the `metadata` of a group of sentences: where several tools have the same words, the one these
#: are for is tried first. "Next" is for a page on the screen before it is for the music.
FIRST = "first"
#: There too, by wildcard: words that it never holds. "How much {ingredient}" is not for "how much
#: time is left".
WITHOUT = "without"
#: There too: these are tried only once Home Assistant has not understood a request, as all of a
#: `last_resort` tool's are. "Open the lasagne" is for a recipe when nothing at home is called that.
LAST = "last"
#: The most numbers of a range that is said in words. Each is worked out when the range is first
#: used, and nobody is answered meanwhile: a hundred thousand take seconds.
MOST_IN_WORDS = 2_000
#: How a person says who they are, per locale, before a name (design 7.3). An apostrophe also
#: matches a typographic one, and may be left out, as speech-to-text sometimes does.
CLAIM_PHRASES: dict[str, tuple[str, ...]] = {
    "en": ("it's", "it is", "this is", "i'm", "i am"),
}
_GAP = r"[\s,.;:!?\-]"
_END = r"[\s.!?]*$"
#: A name not among the people, in an answer: one or two words.
_ANY_NAME = r"[^\W\d_][\w'\u2019\-]*(?:\s+[^\W\d_][\w'\u2019\-]*)?"
#: A number joined to the word after it, as speech is often written down.
_JOINED = re.compile(r"(?<=\d)-(?=[^\W\d_])")
#: A list a sentence uses: `{name}` or `{name:slot}`.
_LIST_REF = re.compile(r"\{\s*([A-Za-z0-9_]+)\s*(?::[^}]*)?\}")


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


def takes_too_much(result: RecognizeResult) -> bool:
    """Whether a wildcard took in a word that its sentences say it never holds (`WITHOUT`)."""
    without = (result.intent_metadata or {}).get(WITHOUT)
    if not isinstance(without, Mapping):
        return False
    never = cast(Mapping[str, Sequence[str]], without)
    return any(
        entity.is_wildcard
        and not set(never.get(entity.name, ())).isdisjoint(entity.text.casefold().split())
        for entity in result.entities_list
    )


def as_said(entity: MatchEntity, request: str) -> object:
    """What a slot holds: the words of a wildcard as the request has them. Matching leaves out the
    full stops of "H. G. Wells" and the commas between things."""
    if not entity.is_wildcard or entity.text_span is None:
        return entity.value
    start, end = entity.text_span
    return " ".join(request[start:end].split()).replace("\u2019", "'")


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


def _phrases(locale: str) -> str | None:
    phrases = CLAIM_PHRASES.get(locale.replace("_", "-").split("-")[0].lower())
    if phrases is None:
        return None
    return "|".join(re.escape(p).replace("'", "['\u2019]?") for p in phrases)


def find_claim(
    text: str, language: str, people: Mapping[str, str], *, answer: bool = False
) -> Claim | None:
    """A claim before or after a request ("it's Sam, set a timer", "set a timer, it's Sam"), or,
    with `answer`, a name alone. Only the names of `people` (ID to name) are claims."""
    phrases = _phrases(language)
    if phrases is None:
        return None
    ids = {" ".join(name.casefold().split()): pid for pid, name in people.items() if name.strip()}
    if ids:
        names = "|".join(
            r"\s+".join(re.escape(w) for w in n.split()) for n in sorted(ids, key=len, reverse=True)
        )
        name = rf"(?P<name>{names})(?![\w'\u2019])"
        patterns = [
            rf"^\s*(?:{phrases})\s+{name}{_GAP}*(?P<rest>.*?)\s*$",
            rf"^(?P<rest>.*?){_GAP}+(?:{phrases})\s+{name}{_END}",
        ]
        if answer:
            patterns.insert(0, rf"^\s*{name}{_END}")
        for pattern in patterns:
            found = re.match(pattern, text, re.IGNORECASE | re.DOTALL)
            if found is not None:
                pid = ids[" ".join(found["name"].casefold().split())]
                rest = (found.groupdict().get("rest") or "").strip()
                return Claim(person_id=pid, text=rest)
    if answer and re.match(rf"^\s*(?:{phrases})\s+{_ANY_NAME}{_END}", text, re.IGNORECASE):
        return Claim(person_id=None, text="")
    return None


def _check(intents: Intents) -> None:
    """Parse every sentence and look at every range now: hassil does so only when first used."""
    sentences = [s for i in intents.intents.values() for data in i.data for s in data.sentences]
    for sentence in (*sentences, *intents.expansion_rules.values()):
        for found in _references(sentence.expression, {}):
            if isinstance(found, ListReference):
                problem = _range_problem(found, intents.slot_lists)
                if problem is not None:
                    raise ValueError(problem)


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


def _used_lists(data: Mapping[str, Any]) -> set[str]:
    """The lists a locale's sentences use that its own `lists` do not define."""
    defined = set(cast("dict[str, Any]", data.get("lists", {})))
    used: set[str] = set()
    for intent in cast("dict[str, Any]", data.get("intents", {})).values():
        for entry in cast("dict[str, Any]", intent).get("data", []):
            for sentence in cast("dict[str, Any]", entry).get("sentences", []):
                used |= set(_LIST_REF.findall(str(sentence)))
    for rule in cast("dict[str, Any]", data.get("expansion_rules", {})).values():
        used |= set(_LIST_REF.findall(str(rule)))
    return used - defined


def _in_turn(
    intents: Mapping[str, Any], tools: Mapping[str, ToolSpec]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The sentences to try before Home Assistant is asked, and those to try after it (`LAST`)."""
    turns: tuple[dict[str, Any], dict[str, Any]] = {}, {}
    for tool, intent in intents.items():
        for entry in intent.get("data", []):
            last = tools[tool].last_resort or bool(entry.get("metadata", {}).get(LAST))
            turns[last].setdefault(tool, {**intent, "data": []})["data"].append(entry)
    return turns


def _repeated(intents: Mapping[str, Any], where: str) -> list[str]:
    """The sentences that two of the tools share, word for word, when neither passes on what is
    not for it: only one of them is ever called."""
    owners: dict[str, str] = {}
    problems: list[str] = []
    for tool, intent in sorted(intents.items()):
        for entry in intent.get("data", []):
            for sentence in entry.get("sentences", []):
                owner = owners.setdefault(" ".join(str(sentence).casefold().split()), tool)
                if owner != tool:
                    problems.append(f"{where}: {sentence!r} is a sentence of {owner} and {tool}")
    return problems


def _references(
    expression: Expression, rules: Mapping[str, Any], within: frozenset[str] = frozenset()
) -> list[ListReference | str]:
    """The lists an expression uses, through its rules, and the names of rules there are not.
    `within` is the rules being followed, so that one naming itself ends."""
    if isinstance(expression, ListReference):
        return [expression]
    if isinstance(expression, RuleReference):
        name = expression.rule_name
        if name in within:
            return []
        rule = rules.get(name)
        return [name] if rule is None else _references(rule.expression, rules, within | {name})
    if isinstance(expression, Group):
        return [found for item in expression.items for found in _references(item, rules, within)]
    return []


def _range_problem(found: ListReference, lists: Mapping[str, HassilSlotList]) -> str | None:
    """Why a range of numbers cannot be used: `{10..1}`, or more of them than `MOST_IN_WORDS`."""
    name = found.list_name
    numbers = lists.get(name)
    if numbers is None and (ends := found.get_inline_range()) is not None:
        first, last, step = ends
        if first > last or step < 1:
            return f"{{{name}}} has no numbers in it."
        numbers = RangeSlotList(name=name, start=first, stop=last, step=step)
    if not isinstance(numbers, RangeSlotList) or not numbers.words:
        return None
    if next(islice(numbers.get_numbers(), MOST_IN_WORDS, None), None) is None:
        return None
    return f"{{{name}}} has too many numbers: at most {MOST_IN_WORDS:,} can be said in words."


class TemplateIntents(Module[IntentTemplatesSettings]):
    settings_model = IntentTemplatesSettings

    def __init__(self, host: ModuleHost, settings: IntentTemplatesSettings) -> None:
        super().__init__(host, settings)
        self._intents: dict[str, Intents] = {}
        #: The sentences that are tried last, matched apart.
        self._last: dict[str, Intents] = {}
        self._tools: dict[str, ToolSpec] = {}
        self._problems: tuple[str, ...] = ()
        #: Lists the sentences use that no sentence file defines: empty until set at run time.
        self._missing: dict[str, HassilSlotList] = {}
        self._lists: dict[str, HassilSlotList] = {}
        #: What those were made from: one that has not changed is kept, with its index.
        self._given: dict[str, SlotList] = {}

    @classmethod
    def manifest(cls) -> Manifest:
        return Manifest(
            id="core.intent.templates",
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
        for locale, data in merged.items():
            language = merged.get(locale.split("-")[0], data)
            if language is not data:
                _merge(data, language, locale)
        compiled: dict[str, Intents] = {}
        last: dict[str, Intents] = {}
        usable = set(tools) - set(self.settings.disabled_tools)
        for locale, data in merged.items():
            intents = cast("dict[str, Any]", data.get("intents", {}))
            data["intents"] = {t: i for t, i in intents.items() if t in usable}
            now, then = _in_turn(data["intents"], tools)
            alone = {t: i for t, i in now.items() if not tools[t].shared}
            problems.extend(_repeated(alone, locale))
            try:
                compiled[locale] = Intents.from_dict({**data, "intents": now})
                last[locale] = Intents.from_dict({**data, "intents": then})
            except Exception as err:
                problems.append(f"{locale}: {type(err).__name__}: {err}")
        self._intents = compiled
        self._last = last
        self._missing = {
            name: TextSlotList(name=name, values=[])
            for data in merged.values()
            for name in _used_lists(data)
        }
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

    def _locale(self, language: str, *, last: bool = False) -> Intents | None:
        tag = language.replace("_", "-")
        intents = self._last if last else self._intents
        return intents.get(tag) or intents.get(tag.split("-")[0])

    def recognize(self, text: str, context: RequestContext) -> tuple[IntentMatch, ...]:
        return self._recognize(self._locale(context.language), text, context.language)

    def recognize_last(self, text: str, context: RequestContext) -> tuple[IntentMatch, ...]:
        intents = self._locale(context.language, last=True)
        return self._recognize(intents, text, context.language)

    def _recognize(
        self, intents: Intents | None, text: str, language: str
    ) -> tuple[IntentMatch, ...]:
        """Each tool's best sentence whose arguments fit, the best tool first, and before it one
        whose sentence is marked `FIRST`. The bare request comes before the polite one, so that no
        wildcard takes in the "please" after it; and "a 10-minute timer" is first one of 10 minutes,
        and then as it is written, which a thing may be called."""
        if intents is None or not text.strip():
            return ()
        lists = {**self._missing, **self._lists}
        found: dict[str, IntentMatch] = {}
        unfit: set[str] = set()
        ranked = (
            (said, result)
            for said in dict.fromkeys((without_politeness(text, language), text))
            for way in dict.fromkeys((_JOINED.sub(" ", said), said))
            for result in recognize_ranked(way, intents, slot_lists=lists, best_metadata_key=FIRST)
        )
        for said, result in ranked:
            tool = result.intent.name
            if tool in found or takes_too_much(result):
                continue
            if (call := self._call(result, said)) is not None:
                found[tool] = call
            else:
                unfit.add(tool)
        for tool in sorted(unfit - found.keys()):
            self.host.logger.info("sentence for %s matched with unfit arguments", tool)
        return tuple(found.values())

    def _call(self, result: RecognizeResult, said: str) -> IntentMatch | None:
        """The tool call a matched sentence gives, when its arguments fit."""
        spec = self._tools.get(result.intent.name)
        if spec is None:
            return None
        slots: dict[str, object] = {k: as_said(e, said) for k, e in result.entities.items()}
        arguments = fit_arguments(spec, slots)
        return None if arguments is None else IntentMatch(tool_id=spec.id, arguments=arguments)

    # For the panel.

    def sentence_state(self) -> SentenceState:
        return SentenceState(
            problems=self._problems, disabled_tools=tuple(self.settings.disabled_tools)
        )

    def sentence_problem(self, tool: ToolSpec, locale: str, sentence: str) -> str | None:
        try:
            parsed = parse_sentence(sentence)
        except Exception as err:
            return f"It cannot be read: {err}"
        intents = self._locale(locale)
        rules = intents.expansion_rules if intents else {}
        shipped = intents.slot_lists if intents else {}
        lists = {**shipped, **self._missing, **self._lists}
        slots: set[str] = set()
        for found in _references(parsed.expression, rules):
            if isinstance(found, str):
                return f"There is no <{found}>."
            if not found.is_inline_range and found.list_name not in lists:
                return f"There is no list {{{found.list_name}}}."
            if (problem := _range_problem(found, lists)) is not None:
                return problem
            slots.add(found.slot_name)
        schema = {name: str(kind) for name, kind in tool.arguments.items()}
        if extra := sorted(slots - set(schema)):
            return f"{tool.id} takes no {', '.join(extra)}."
        needed = {name for name, kind in schema.items() if not kind.endswith("?")}
        if missing := sorted(needed - slots):
            return f"{tool.id} also needs {', '.join(missing)}: say where it comes in the sentence."
        return None

    def set_slot_lists(self, lists: Mapping[str, SlotList]) -> None:
        """Lists matched at run time, such as a display's names on screen (design 12)."""
        built: dict[str, HassilSlotList] = {}
        for name, given in lists.items():
            if given == self._given.get(name):
                built[name] = self._lists[name]
            elif given.wildcard:
                built[name] = WildcardSlotList(name=name)
            else:
                built[name] = TextSlotList.from_tuples(
                    given.values, allow_template=False, name=name
                )
        self._lists, self._given = built, dict(lists)

    def claim(
        self,
        text: str,
        context: RequestContext,
        people: Mapping[str, str],
        *,
        answer: bool = False,
    ) -> Claim | None:
        return find_claim(text, context.language, people, answer=answer)
