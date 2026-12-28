"""Words of politeness around a request: "could you open the calendar for me, please?".

People say please to a butler. No sentence, phrase or display's command needs to allow for it:
what understands a request leaves these words out.
"""

from __future__ import annotations

import re

_GAP = r"[\s,.;:!?\-]"

#: By language: the words that may come before a request, and after one. Any of them, in any
#: order. English, like v1.
_AROUND: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "en": (
        (
            "please",
            "kindly",
            "can you",
            "could you",
            "would you",
            "will you",
            "can we",
            "could we",
            "can i",
            "could i",
            "may i",
            "i want to",
            "i want you to",
            "i would like to",
            "i would like you to",
            "i'd like to",
            "i'd like you to",
            "i need to",
            "i need you to",
            "let me",
            "let us",
            "let's",
            "go ahead and",
            "just",
            "and",
            "now",
            "so",
            "well",
            "right",
            "ok",
            "okay",
            "oh",
            "hey",
            "um",
            "uh",
            "er",
            "erm",
            "actually",
        ),
        (
            "please",
            "for me",
            "for us",
            "thanks",
            "thank you",
            "cheers",
            "if you can",
            "if you could",
            "if you would",
            "if you don't mind",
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
    ),
}


def _any(ways: tuple[str, ...]) -> str:
    """Any of the ways, the longest that fits. Speech-to-text may write either apostrophe, or
    leave it out."""
    return "|".join(
        r"\s+".join(re.escape(word) for word in way.split()).replace("'", "['\u2019]?")
        for way in sorted(ways, key=len, reverse=True)
    )


_PATTERNS = {
    language: (
        re.compile(rf"^{_GAP}*(?:(?:{_any(before)})(?![\w'\u2019]){_GAP}*)+", re.IGNORECASE),
        re.compile(rf"(?:{_GAP}+(?:{_any(after)}))+{_GAP}*$", re.IGNORECASE),
    )
    for language, (before, after) in _AROUND.items()
}


def without_politeness(text: str, language: str) -> str:
    """The request without the words of politeness around it. One that is nothing else, such as
    "thank you", stays as it is, and so does one in a language whose words are not known."""
    patterns = _PATTERNS.get(language.replace("_", "-").split("-")[0].lower())
    if patterns is None:
        return text
    before, after = patterns
    rest = before.sub("", text)
    if not rest.strip():
        return text
    return after.sub("", rest)


__all__ = ["without_politeness"]
