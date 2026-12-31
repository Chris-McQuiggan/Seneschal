"""`core.skill.chat`: small talk. Each kind is a tool that only returns its outcome, for the
character to answer in its own words; the administrator's own small talk is `core.chat.own`, with
one outcome for each entry. All are last-resort tools: Home Assistant is asked first, since a
household may have an automation on "good night"."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from seneschal.api import (
    DECLINED,
    MODULE_API_VERSION,
    Fact,
    FactSpec,
    Health,
    Manifest,
    Module,
    Outcome,
    OutcomeSpec,
    RequestContext,
    SlotList,
    TextFact,
    ToolSpec,
    formatting,
)

#: Each kind of small talk, and what the panel says it is.
KINDS: dict[str, str] = {
    "hello": "Hello",
    "good_morning": "Good morning",
    "good_afternoon": "Good afternoon",
    "good_evening": "Good evening",
    "how_are_you": "Being asked how they are",
    "thanks": "Thank you",
    "goodbye": "Goodbye",
    "good_night": "Good night",
    "who": "Being asked who they are",
    "who_am_i": "Being asked who is speaking",
    "help": "Being asked what they can do",
    "real": "Being asked whether they are real",
    "joke": "A joke",
    "praise": "Being praised",
    "sorry": "An apology",
    "fond": "Being told they are liked",
    "wishes": "Good wishes for the day",
    "age": "Being asked how old they are",
    "maker": "Being asked who made them",
    "home": "Being asked where they live",
    "favourite": "Being asked what they like",
    "doing": "Being asked what they are doing",
    "sleep": "Being asked whether they sleep",
    "there": "Being asked whether they are there",
    "bored": "Someone is bored",
    "tired": "Someone is tired",
    "sad": "Someone is sad",
    "song": "Being asked for a song or a poem",
    "grumble": "Being grumbled at",
}
#: Kinds whose answer may give the character's name.
_NAMED = ("who", "help")
#: Kinds that people say last.
_LAST = ("thanks", "praise", "wishes", "goodbye", "good_night")
#: The outcome of "who am I?" when nobody knows.
STRANGER = "core.chat.who_am_i.unknown"
OWN = "core.chat.own"
#: "Another one", which is for what was just told or sung. It is asked for before Home Assistant is,
#: which would look for something called that.
ANOTHER = "core.chat.another"
_MORE = ("core.chat.joke", "core.chat.song")
#: What a reply may use beyond its own words. Each may be missing from a request.
_IN_REPLIES = ("person", "sunrise", "sunset")
MAX_ENTRIES = 200

type Words = Annotated[str, Field(min_length=1, max_length=200)]
type Line = Annotated[str, Field(min_length=1, max_length=1000)]


class SmallTalk(BaseModel):
    """Something people say, and what any character may answer."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Names the entry in response packs (`core.chat.own.<id>`), so it never changes.
    id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")
    language: str = Field(default="en", pattern=r"^[a-z]{2,3}(-[A-Z]{2})?$")
    says: tuple[Words, ...] = Field(min_length=1, max_length=20)
    replies: tuple[Line, ...] = Field(min_length=1, max_length=20)


class ChatSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    own: tuple[SmallTalk, ...] = Field(default=(), max_length=MAX_ENTRIES)

    @model_validator(mode="after")
    def _usable(self) -> ChatSettings:
        if found := problem(self.own):
            raise ValueError(found)
        return self


def said_key(text: str) -> str:
    """The same for two texts that differ only in capitals, punctuation and apostrophes."""
    return " ".join(re.findall(r"[^\W_]+", re.sub(r"['\u2019]", "", text.casefold())))


def problem(entries: Sequence[SmallTalk]) -> str | None:
    """Why the entries cannot be used, naming the one at fault; None when they can."""
    ids: set[str] = set()
    seen: dict[tuple[str, str], str] = {}
    for entry in entries:
        if entry.id in ids:
            return f"Two entries have the ID {entry.id}."
        ids.add(entry.id)
        for says in entry.says:
            if re.search(r"[\[\](){}|<>]", says):
                return f"“{says}”: brackets do not work here; write each way to say it in full."
            key = said_key(says)
            if not key:
                return f"“{says}” has no words."
            if (first := seen.get((entry.language, key))) is not None:
                return f"“{says}” is already there, in “{first}”."
            seen[entry.language, key] = entry.says[0]
        for line in entry.replies:
            if found := _reply_problem(line):
                return f"“{line}”: {found}"
        if all(formatting.PLACEHOLDER.search(line) for line in entry.replies):
            return (
                f"“{entry.says[0]}” needs a reply without a name in braces, for when nobody "
                "knows who is speaking."
            )
    return None


def _reply_problem(line: str) -> str | None:
    if not line.strip():
        return "a reply is empty."
    for match in formatting.PLACEHOLDER.finditer(line):
        name, spec = match.group(1), match.group(2)
        if name and name not in _IN_REPLIES:
            return f"{{{name}}} is not known here; replies can use {{person}}."
        if spec and spec not in formatting.SPECS:
            return f"there is no format “{spec}”."
    if re.search(r"[{}]", formatting.PLACEHOLDER.sub("", line)):
        return "a brace is not closed."
    return None


def _template(says: str) -> str:
    """A sentence template for plain words: speech-to-text may write either apostrophe, or
    leave it out."""
    words = re.sub(r"[?!.,;:\"]", " ", says).split()
    return " ".join(
        f"({w.replace(mark, "'")}|{w.replace(mark, '\u2019')}|{w.replace(mark, '')})"
        if (mark := next((m for m in "'\u2019" if m in w), None))
        else w
        for w in words
    )


class ChatSkill(Module[ChatSettings]):
    settings_model = ChatSettings

    @classmethod
    def manifest(cls) -> Manifest:
        name = FactSpec(
            type="text",
            optional=True,
            example=TextFact(value="Isabeau"),
            description="The character's name",
        )
        person = FactSpec(type="text", example=TextFact(value="Sam"), description="Who is speaking")
        known = {"who_am_i": {"person": person}}
        return Manifest(
            id="core.skill.chat",
            version="0.1.0",
            api=MODULE_API_VERSION,
            kinds=("skill",),
            tools=(
                *(
                    ToolSpec(
                        id=f"core.chat.{kind}",
                        outcomes=(f"core.chat.{kind}", STRANGER)
                        if kind in known
                        else (f"core.chat.{kind}",),
                        read_only=True,
                        last_resort=True,
                        description=description,
                    )
                    for kind, description in KINDS.items()
                ),
                ToolSpec(
                    id=ANOTHER,
                    outcomes=_MORE,
                    read_only=True,
                    description="Another joke or song, just after one",
                ),
                ToolSpec(
                    id=OWN,
                    arguments={"entry": "string"},
                    outcomes=(f"{OWN}.*",),
                    last_resort=True,
                    description="Your own small talk",
                ),
            ),
            outcomes=(
                *(
                    OutcomeSpec(
                        key=f"core.chat.{kind}",
                        description=description,
                        facts={"name": name} if kind in _NAMED else known.get(kind, {}),
                    )
                    for kind, description in KINDS.items()
                ),
                OutcomeSpec(
                    key=STRANGER,
                    description="Being asked who is speaking, when the voice was not recognised "
                    "and they have not said",
                ),
            ),
            runtime_tools=True,
        )

    def health(self) -> Health:
        return Health.ok()

    async def run(
        self, tool_id: str, arguments: Mapping[str, object], context: RequestContext
    ) -> Outcome:
        if tool_id == ANOTHER:
            return Outcome(key=context.after if context.after in _MORE else DECLINED)
        # The administrator's own comes first, so that it can replace a kind.
        entry = self._own(context)
        if entry is None and tool_id == OWN:
            entry = next((e.id for e in self.settings.own if e.id == arguments.get("entry")), None)
        if entry is not None:
            return Outcome(key=f"{OWN}.{entry}")
        kind = tool_id.removeprefix("core.chat.")
        if kind not in KINDS:
            return Outcome(key=DECLINED)
        facts: dict[str, Fact] = {}
        if kind == "who_am_i":
            if context.person is None:
                return Outcome(key=STRANGER)
            facts["person"] = TextFact(value=context.person.name)
        if kind in _NAMED and context.character_name:
            facts["name"] = TextFact(value=context.character_name)
        return Outcome(key=tool_id, facts=facts, ends=kind in _LAST)

    def _own(self, context: RequestContext) -> str | None:
        """The administrator's entry the request is, word for word."""
        key = said_key(context.text)
        language = context.language.replace("_", "-")
        return next(
            (
                e.id
                for wanted in (language, language.split("-")[0])
                for e in self.settings.own
                if e.language == wanted and key in {said_key(s) for s in e.says}
            ),
            None,
        )

    # The administrator's own small talk.

    def runtime_tools(self) -> list[ToolSpec]:
        return []

    def runtime_lists(self) -> dict[str, SlotList]:
        return {}

    def runtime_sentences(self) -> dict[str, dict[str, str]]:
        data: dict[str, list[dict[str, object]]] = {}
        for entry in self.settings.own:
            data.setdefault(entry.language, []).append(
                {"sentences": [_template(s) for s in entry.says], "slots": {"entry": entry.id}}
            )
        if not data:
            return {}
        return {
            "own": {
                language: json.dumps({"intents": {OWN: {"data": entries}}})
                for language, entries in data.items()
            }
        }

    def runtime_outcomes(self) -> list[OutcomeSpec]:
        return [
            OutcomeSpec(key=f"{OWN}.{e.id}", description=f"Your small talk: “{e.says[0]}”")
            for e in self.settings.own
        ]

    def shared_packs(self) -> dict[str, str]:
        packs: dict[str, dict[str, object]] = {}
        for entry in self.settings.own:
            packs.setdefault(entry.language, {})[f"{OWN}.{entry.id}"] = [
                {"say": list(entry.replies)}
            ]
        return {language: json.dumps(pack) for language, pack in packs.items()}
