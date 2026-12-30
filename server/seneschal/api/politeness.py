"""Words of politeness around a request: "good morning, could you open the calendar for me?".

People greet a butler, and say please and thank you. No sentence, phrase or display's command needs
to allow for it: what understands a request leaves these words out.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

_GAP = r"[\s,.;:!?\-]"
_WORD_ENDS = r"(?![\w'\u2019])"


@dataclass(frozen=True)
class _Words:
    """A language's words of politeness."""

    #: Those that may come before a request, any of them in any order.
    before: tuple[str, ...]
    #: These too, but only set apart from it, or before another of those: "perfect, turn it off",
    #: but not "perfect temperature".
    apart: tuple[str, ...]
    #: Those that may come after one.
    after: tuple[str, ...]
    #: The words after which those are no politeness: "an hour from now".
    joined: tuple[str, ...]
    #: What makes a question of what follows, when that begins with one of `questions`: "I wonder
    #: what time it is", but not "I wonder if I should lock the door".
    wondering: tuple[str, ...]
    questions: tuple[str, ...]
    #: What asks for something by the name of doing it, "would you mind turning it up"; and the
    #: requests that those names are.
    asks: str
    doing: Mapping[str, str]


#: English, like v1.
_WORDS = {
    "en": _Words(
        before=(
            "hello",
            "hello there",
            "hi",
            "hi there",
            "hiya",
            "hey",
            "hey there",
            "good morning",
            "good afternoon",
            "good evening",
            "good night",
            "goodnight",
            "excuse me",
            "pardon me",
            "sorry",
            "sorry to bother you",
            "sorry to bother you but",
            "thanks",
            "thanks a lot",
            "thank you",
            "thank you very much",
            "well done",
            "good job",
            "please",
            "kindly",
            "can you",
            "could you",
            "would you",
            "will you",
            "do you think you could",
            "i was wondering if you could",
            "i wonder if you could",
            "can we",
            "could we",
            "can i",
            "could i",
            "may i",
            "may we",
            "i want to",
            "i want you to",
            "i would like to",
            "i would like you to",
            "i'd like to",
            "i'd like you to",
            "i need to",
            "i need you to",
            "i said",
            "i just said",
            "i told you to",
            "i asked you to",
            "let me",
            "let us",
            "let's",
            "go ahead and",
            "do me a favour",
            "do me a favour and",
            "do me a favor",
            "do me a favor and",
            "be a dear and",
            "be so kind as to",
            "you be so kind as to",
            "you be kind enough to",
            "if you don't mind",
            "if it's not too much trouble",
            "when you have a moment",
            "when you have a minute",
            "when you get a chance",
            "when you're ready",
            "by the way",
            "one more thing",
            "quick",
            "quickly",
            "hurry",
            "hurry up",
            "just",
            "and",
            "now",
            "so",
            "well",
            "right",
            "yes",
            "yeah",
            "yep",
            "ok",
            "okay",
            "oh",
            "um",
            "uh",
            "er",
            "erm",
            "actually",
        ),
        apart=(
            "morning",
            "afternoon",
            "evening",
            "great",
            "good",
            "perfect",
            "excellent",
            "brilliant",
            "lovely",
            "wonderful",
            "amazing",
            "awesome",
            "nice",
            "nice one",
            "cool",
            "fine",
            "all right",
            "alright",
            "don't worry",
            "never mind",
            "no",
            "nope",
            "wait",
            "hang on",
            "hold on",
            "listen",
            "look",
        ),
        after=(
            "please",
            "for me",
            "for us",
            "thanks",
            "thank you",
            "cheers",
            "if you can",
            "if you could",
            "if you would",
            "if you would be so kind",
            "if you don't mind",
            "if it's not too much trouble",
            "when you have a moment",
            "when you have a minute",
            "when you get a chance",
            "when you're ready",
            "would you",
            "will you",
            "could you",
            "can you",
            "now",
            "right now",
            "then",
            "ok",
            "okay",
        ),
        joined=("from", "until", "till", "by"),
        wondering=(
            "i wonder",
            "i was wondering",
            "i was just wondering",
            "i want to know",
            "i need to know",
            "i would like to know",
            "i'd like to know",
        ),
        questions=("what", "what's", "who", "who's", "when", "where", "why", "how", "which"),
        asks=r"(?:(?:would|do) you )?mind(?: just)?",
        doing={
            "adding": "add",
            "asking": "ask",
            "calling": "call",
            "changing": "change",
            "checking": "check",
            "closing": "close",
            "dimming": "dim",
            "finding": "find",
            "giving": "give",
            "going": "go",
            "locking": "lock",
            "lowering": "lower",
            "making": "make",
            "opening": "open",
            "pausing": "pause",
            "playing": "play",
            "putting": "put",
            "raising": "raise",
            "reading": "read",
            "repeating": "repeat",
            "saying": "say",
            "sending": "send",
            "setting": "set",
            "showing": "show",
            "shutting": "shut",
            "skipping": "skip",
            "starting": "start",
            "stopping": "stop",
            "switching": "switch",
            "telling": "tell",
            "turning": "turn",
            "unlocking": "unlock",
        },
    ),
}


def _any(ways: Iterable[str]) -> str:
    """Any of the ways, the longest that fits. Speech-to-text may write either apostrophe, or
    leave it out."""
    return "|".join(
        r"\s+".join(re.escape(word) for word in way.split()).replace("'", "['\u2019]?")
        for way in sorted(ways, key=len, reverse=True)
    )


class _Around:
    """What leaves a language's words of politeness out."""

    def __init__(self, words: _Words) -> None:
        before = (
            rf"(?:(?:{_any(words.before)}){_WORD_ENDS}"
            rf"|(?:{_any(words.wondering)})(?={_GAP}+(?:{_any(words.questions)}){_WORD_ENDS}))"
        )
        apart = rf"(?:{_any(words.apart)})"
        self._before = re.compile(
            rf"^{_GAP}*(?:{before}{_GAP}*|{apart}(?:\s*[,.;:!?\-]{_GAP}*|\s+(?={before})))+",
            re.IGNORECASE,
        )
        self._after = re.compile(
            "".join(rf"(?<!\b{re.escape(word)})" for word in words.joined)
            + rf"(?:{_GAP}+(?:{_any(words.after)}))+{_GAP}*$",
            re.IGNORECASE,
        )
        self._asked = re.compile(
            rf"^{words.asks}{_GAP}+({_any(words.doing)}){_WORD_ENDS}", re.IGNORECASE
        )
        self._doing = words.doing

    def before(self, text: str) -> str:
        found = self._before.match(text)
        return found[0] if found and text[found.end() :].strip() else ""

    def without(self, text: str) -> str:
        rest = self._before.sub("", text)
        rest = self._asked.sub(lambda said: self._doing[said[1].lower()], rest)
        return self._after.sub("", rest) if rest.strip() else text


_AROUND = {language: _Around(words) for language, words in _WORDS.items()}


def _around(language: str) -> _Around | None:
    return _AROUND.get(language.replace("_", "-").split("-")[0].lower())


def politeness_before(text: str, language: str) -> str:
    """The words of politeness that a request begins with; empty when there are none, and when it
    is nothing else."""
    around = _around(language)
    return "" if around is None else around.before(text)


def without_politeness(text: str, language: str) -> str:
    """The request without the words of politeness around it. One that is nothing else, such as
    "thank you", stays as it is, and so does one in a language whose words are not known."""
    around = _around(language)
    return text if around is None else around.without(text)


__all__ = ["politeness_before", "without_politeness"]
