"""Hearing that someone wants to end a conversation, "never mind" or "stop" (design 6.5), and
leaving the character's name out of a request."""

from __future__ import annotations

import re

from seneschal.core.ledger import normalise

# English, like v1. As `normalise` leaves them: no capitals, and spaces for punctuation.

#: These end a conversation at any time: they ask for nothing else.
_ALWAYS = frozenset(
    {
        "never mind",
        "nevermind",
        "forget it",
        "forget that",
        "forget about it",
        "forget i asked",
        "it doesn t matter",
        "doesn t matter",
        "don t worry",
        "don t worry about it",
        "i changed my mind",
        "i ve changed my mind",
        "i have changed my mind",
    }
)
#: These end one only while the character is listening for more. Otherwise "stop" may be for the
#: music, and "cancel" for a timer.
_WHILE_LISTENING = frozenset(
    {
        "stop",
        "stop it",
        "stop that",
        "stop talking",
        "stop listening",
        "cancel",
        "cancel it",
        "cancel that",
        "no",
        "nope",
        "no thanks",
        "no thank you",
        "nothing",
        "nothing else",
        "none",
        "none of them",
        "none of those",
        "neither",
        "that s all",
        "that is all",
        "that ll be all",
        "that will be all",
        "that s it",
        "leave it",
        "quit",
        "exit",
        "done",
        "i m done",
        "we re done",
        "be quiet",
        "quiet",
        "shut up",
        "go away",
    }
)
_BEFORE = re.compile(r"^(?:(?:oh|ok|okay|no|actually|sorry|well|um|uh|please|just)\s+)+")
_AFTER = re.compile(r"(?:\s+(?:please|thanks|thank you|then|now))+$")


def ends(text: str, name: str, *, listening: bool) -> bool:
    """Whether the text asks to end the conversation and nothing else; `name` is the character's,
    which may come before or after, and `listening` whether they had asked or kept listening."""
    said = f" {normalise(text)} "
    if name := normalise(name):
        said = said.replace(f" {name} ", " ")
    said = said.strip()
    known = _ALWAYS | _WHILE_LISTENING if listening else _ALWAYS
    shorter = _AFTER.sub("", said)
    return not known.isdisjoint({said, shorter, _BEFORE.sub("", said), _BEFORE.sub("", shorter)})


def called(text: str, name: str) -> str:
    """The text without the character's name before it, as in "Isabeau, open the blinds"; a text
    that is only the name is left as it is."""
    return _without(
        text, name, r"^\s*(?:(?:hey|oh|ok|okay)[\s,]+)?{name}(?![\w'\u2019])[\s,.;:!?\-]*"
    )


def only_called(text: str, name: str) -> bool:
    """Whether the text is a name and nothing else, as in "Hey, Isabeau?"."""
    return bool(name) and called(f"{text} x", name) == "x"


def woken_by(wake_word: str) -> str:
    """The name in a wake word as Home Assistant lists it: "Jarvis" for "Hey Jarvis (OWW)"."""
    return re.sub(r"^(?:hey|hi|oh|ok|okay)\s+|\s*\(\w+\)$", "", wake_word.strip(), flags=re.I)


def without_name(text: str, name: str) -> str:
    """The text without the character's name before or after it, as in "good morning, Isabeau"."""
    return _without(called(text, name), name, r"[\s,.;:!?\-]+{name}[\s,.;:!?\-]*$")


def _without(text: str, name: str, pattern: str) -> str:
    if not name.strip():
        return text
    said = r"\s+".join(re.escape(part) for part in name.split())
    rest = re.sub(pattern.replace("{name}", said), "", text, flags=re.IGNORECASE)
    return rest if rest.strip() else text
