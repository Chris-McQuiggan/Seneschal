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
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from functools import lru_cache
from itertools import islice, zip_longest
from typing import Any, NamedTuple, cast

from hassil import Intents
from hassil.expression import (
    Alternative,
    Expression,
    Group,
    ListReference,
    RuleReference,
    Sentence,
    TextChunk,
)
from hassil.intents import Intent, RangeSlotList, TextSlotList, WildcardSlotList
from hassil.intents import SlotList as HassilSlotList
from hassil.models import MatchEntity
from hassil.parse_expression import parse_sentence
from hassil.recognize import RecognizeResult, recognize_ranked
from hassil.util import TrackedText, normalize_for_matching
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

#: What the files of a language share: a sentence of one may use a list or a rule of another.
SHARED = ("lists", "expansion_rules")
#: In the `metadata` of a group of sentences: where several tools have the same words, the one these
#: are for is tried first. "Next" is for a page on the screen before it is for the music. These
#: win over the other sentences of their tool as well, also when they only fit a request as it was
#: said: without the politeness around it, "no, I said oat milk" is just another "oat milk".
FIRST = "first"
#: There too, by wildcard: words that it never holds, or the name of the file's list of them. "How
#: much {ingredient}" is not for "how much time is left".
WITHOUT = "without"
#: There too: these are tried only once Home Assistant has not understood a request, as all of a
#: `last_resort` tool's are. "Open the lasagne" is for a recipe when nothing at home is called that.
LAST = "last"
#: The most numbers of a range that is said in words. Each is worked out when the range is first
#: used, and nobody is answered meanwhile: a hundred thousand take seconds.
MOST_IN_WORDS = 2_000
#: How many files are kept parsed: every module's, each display client's and the administrator's,
#: in more than one language.
FILES_KEPT = 64
#: A rule that nothing matches, for one that no file has: hassil gives up on a request over those.
_NOTHING = Sentence(Alternative())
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


def rank(result: RecognizeResult) -> tuple[bool, bool]:
    """Where a match comes among all of them, before hassil's own order: one marked `FIRST` before
    the others, and after them one that says nothing itself. Any words are "{things}", and "how
    many eggs are in the pancakes" is more likely what a sentence with some of these words means."""
    says_nothing = not result.text_chunks_matched and all(
        entity.is_wildcard or not entity.text for entity in result.entities_list
    )
    return not (result.intent_metadata or {}).get(FIRST), says_nothing


def without_punctuation(text: str) -> TrackedText:
    """A request as it is matched, and where each of its letters is in the request. hassil leaves
    the punctuation out as well, but says of a wildcard in a sentence that can be read in two ways
    that it ends too late, by a letter for each comma in it. Here nothing is left for it to do, so
    that it counts in the letters it was given."""
    bare = normalize_for_matching(text)
    while (again := normalize_for_matching(bare.text)).text != bare.text:
        bare = TrackedText(again.text, [bare.offsets[at] for at in again.offsets])
    return bare


def as_said(entity: MatchEntity, request: str, places: Sequence[int]) -> object:
    """What a slot holds: the words of a wildcard as the request has them, with the full stops of
    "H. G. Wells" and the commas between things. `places` says where each letter that was matched
    is in the request."""
    if not entity.is_wildcard or entity.text_span is None:
        return entity.value
    if not (at := places[slice(*entity.text_span)]):
        return entity.value
    return " ".join(request[at[0] : at[-1] + 1].split()).replace("\u2019", "'")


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


def _end_words(expression: Expression, *, ends: bool = True) -> None:
    """Let a wildcard at the end of a rule or a group stop only where a word does, as hassil does
    elsewhere: without this, "in London tomorrow" is also in "Lond", "on tomorrow". `ends`: whether
    no letter follows it."""
    if isinstance(expression, ListReference):
        expression.is_end_of_word = ends
    elif isinstance(expression, Alternative):
        for item in expression.items:
            _end_words(item, ends=ends)
    elif isinstance(expression, Group):
        for item, after in zip_longest(expression.items, expression.items[1:]):
            space = isinstance(after, TextChunk) and after.text[:1].isspace()
            _end_words(item, ends=ends if after is None else space)


def _check(intents: Intents) -> frozenset[str]:
    """Parse every sentence and look at every range now: hassil does so only when first used. The
    names of the rules they use."""
    rules: set[str] = set()
    sentences = [s for i in intents.intents.values() for data in i.data for s in data.sentences]
    for sentence in (*sentences, *intents.expansion_rules.values()):
        _end_words(sentence.expression)
        for found in _references(sentence.expression, {}):
            if isinstance(found, str):
                rules.add(found)
            elif (problem := _range_problem(found, intents.slot_lists)) is not None:
                raise ValueError(problem)
    return frozenset(rules)


class _UnusableError(Exception):
    """Says why a sentence file cannot be used."""


class _File(NamedTuple):
    """A sentence file, as it is written and as it is matched. It is used again whenever sentences
    are loaded, so nothing may change it."""

    data: Mapping[str, Any]
    intents: Intents
    #: The rules that it uses, its own and others'.
    uses: frozenset[str]


def _name_words(data: Mapping[str, Any]) -> None:
    """Put a list's words in place of its name, where a group of sentences leaves those out."""
    groups = (group for intent in data.get("intents", {}).values() for group in intent["data"])
    for group in groups:
        never = group.get("metadata", {}).get(WITHOUT, {})
        for slot, words in never.items():
            if isinstance(words, str):
                never[slot] = data["lists"][words]["values"]


@lru_cache(maxsize=FILES_KEPT)
def _parsed(locale: str, text: str, rules: str = "") -> _File:
    """A sentence file, parsed; raises `_UnusableError`. That takes nearly all of the time that
    loading does, and nobody is answered meanwhile. So a file stays parsed when another changes: a
    display client declares its commands whenever it connects. hassil keeps in each sentence what
    the rules make of it, so a file that uses other files' `rules` is parsed for just those."""
    try:
        raw = json.loads(text)
    except ValueError as err:
        raise _UnusableError(f"not valid JSON: {err}") from err
    if not isinstance(raw, dict):
        raise _UnusableError("a sentence file is an object")
    data = cast("dict[str, Any]", raw)
    try:
        _name_words(data)
        intents = Intents.from_dict({"intents": {}, **data, "language": locale})
        return _File(data, intents, _check(intents))
    except Exception as err:
        raise _UnusableError(f"{type(err).__name__}: {err}") from err


def _with_rules(locale: str, text: str, rules: Mapping[str, str]) -> Intents:
    """A sentence file's sentences, for matching with the `rules` of all files."""
    file = _parsed(locale, text)
    own = file.data.get("expansion_rules", {})
    if any(own.get(name) != rules.get(name) for name in file.uses):
        file = _parsed(locale, text, json.dumps(rules, sort_keys=True))
    return file.intents


def _merge(target: dict[str, Any], source: Mapping[str, Any], where: str) -> list[str]:
    """Add a file's lists and rules to those of its language; returns those it defines otherwise."""
    problems: list[str] = []
    for section in SHARED:
        into = cast("dict[str, Any]", target.setdefault(section, {}))
        for key, value in cast("dict[str, Any]", source.get(section, {})).items():
            if into.setdefault(key, value) != value:
                problems.append(f"{where}: {section} {key!r} is already defined differently")
    return problems


def _used_lists(intents: Intents) -> set[str]:
    """The lists the sentences use that no file defines."""
    texts = [rule.text or "" for rule in intents.expansion_rules.values()]
    for intent in intents.intents.values():
        for data in intent.data:
            texts += data.sentence_texts
    used = {name for text in texts for name in _LIST_REF.findall(text)}
    return used - intents.slot_lists.keys()


def _in_turn(
    files: Iterable[Intents], tools: Mapping[str, ToolSpec]
) -> tuple[dict[str, Intent], dict[str, Intent]]:
    """These tools' sentences to try before Home Assistant is asked, and those to try after it
    (`LAST`)."""
    turns: tuple[dict[str, Intent], dict[str, Intent]] = {}, {}
    for file in files:
        for tool, intent in file.intents.items():
            if tool not in tools:
                continue
            for data in intent.data:
                last = tools[tool].last_resort or bool((data.metadata or {}).get(LAST))
                turns[last].setdefault(tool, Intent(tool)).data.append(data)
    return turns


def _repeated(intents: Mapping[str, Intent], where: str) -> list[str]:
    """The sentences that two of the tools share, word for word, when neither passes on what is
    not for it: only one of them is ever called."""
    owners: dict[str, str] = {}
    problems: list[str] = []
    for tool, intent in sorted(intents.items()):
        for data in intent.data:
            for sentence in data.sentence_texts:
                owner = owners.setdefault(" ".join(sentence.casefold().split()), tool)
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
        texts: dict[str, list[tuple[str, str]]] = {}
        shared: dict[str, dict[str, Any]] = {}
        for source, locales in sorted(sources.items()):
            for locale, text in sorted(locales.items()):
                where = f"{source} ({locale})"
                try:
                    data = _parsed(locale, text).data
                except _UnusableError as err:
                    problems.append(f"{where}: {err}")
                    continue
                texts.setdefault(locale, []).append((where, text))
                problems.extend(_merge(shared.setdefault(locale, {}), data, where))
        compiled: dict[str, Intents] = {}
        last: dict[str, Intents] = {}
        missing: set[str] = set()
        usable = {t: spec for t, spec in tools.items() if t not in self.settings.disabled_tools}
        for locale, own in texts.items():
            language = locale.split("-")[0]
            regional = language != locale and language in texts
            if regional:
                _merge(shared[locale], shared[language], locale)
            rules = cast("dict[str, str]", shared[locale]["expansion_rules"])
            files: list[Intents] = []
            unknown: set[str] = set()
            for where, text in (*own, *(texts[language] if regional else ())):
                files.append(_with_rules(locale, text, rules))
                no_rule = _parsed(locale, text).uses - rules.keys()
                problems += [f"{where}: there is no rule <{name}>" for name in sorted(no_rule)]
                unknown |= no_rule
            now, then = _in_turn(files, usable)
            problems += _repeated({t: i for t, i in now.items() if not tools[t].shared}, locale)
            # The first file to define a list or rule is the one that counts.
            compiled[locale] = Intents(
                language=locale,
                intents=now,
                slot_lists={n: found for f in reversed(files) for n, found in f.slot_lists.items()},
                expansion_rules=dict.fromkeys(unknown, _NOTHING)
                | {n: found for f in reversed(files) for n, found in f.expansion_rules.items()},
            )
            last[locale] = replace(compiled[locale], intents=then)
            missing |= _used_lists(compiled[locale]) | _used_lists(last[locale])
        self._intents = compiled
        self._last = last
        self._missing = {name: TextSlotList(name=name, values=[]) for name in missing}
        self._tools = dict(tools)
        self._problems = tuple(dict.fromkeys(problems))
        for p in self._problems:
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
        """Each tool's best sentence whose arguments fit, the best tool first (`rank`). The bare
        request comes before the polite one, so that no wildcard takes in the "please" after it; and
        "a 10-minute timer" is first one of 10 minutes, and then as it is written, which a thing may
        be called."""
        if intents is None or not text.strip():
            return ()
        lists = {**self._missing, **self._lists}
        found: dict[str, IntentMatch] = {}
        unfit: set[str] = set()
        every = (
            (said, bare.offsets, result)
            for said in dict.fromkeys((without_politeness(text, language), text))
            for way in dict.fromkeys((_JOINED.sub(" ", said), said))
            for bare in (without_punctuation(way),)
            for result in recognize_ranked(
                bare.text, intents, slot_lists=lists, best_metadata_key=FIRST
            )
        )
        for said, places, result in sorted(every, key=lambda match: rank(match[2])):
            tool = result.intent.name
            if tool in found or takes_too_much(result):
                continue
            if (call := self._call(result, said, places)) is not None:
                found[tool] = call
            else:
                unfit.add(tool)
        for tool in sorted(unfit - found.keys()):
            self.host.logger.info("sentence for %s matched with unfit arguments", tool)
        return tuple(found.values())

    def _call(
        self, result: RecognizeResult, said: str, places: Sequence[int]
    ) -> IntentMatch | None:
        """The tool call a matched sentence gives, when its arguments fit."""
        spec = self._tools.get(result.intent.name)
        if spec is None:
            return None
        slots: dict[str, object] = {
            name: as_said(entity, said, places) for name, entity in result.entities.items()
        }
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
