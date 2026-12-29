"""Hearing what someone says about the conversation itself (design 6.5): that they want to end it,
"never mind" or "stop", or to hear the last reply again; and leaving the character's name out of a
request."""

from __future__ import annotations

import re
from typing import Literal

from seneschal.api import without_politeness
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
_MORE = r"(?:again|once again|once more|one more time)"
_YOU_SAID = r"(?:what )?you (?:just )?said"
#: What was said, as people speak of it.
_THAT = (
    rf"(?:that|it|this|you|yourself|{_YOU_SAID}"
    rf"|(?:the|that|your) (?:last )?(?:bit|part|thing|question|answer|reply)(?: {_YOU_SAID})?)"
)
_HOW = r"(?: (?:a (?:bit|little) )?(?:louder|slower|slowly|more slowly|more clearly))?"
_ALOUD = r"(?: (?:out|aloud|out loud|to me|to us))*"
#: These ask for the last reply again. "Again" and "once more" may be for what was done instead.
_AGAIN = re.compile(
    "|".join(
        (
            rf"(?:(?:do you )?mind )?(?:say|hear)(?:ing)? (?:that|it|this) {_MORE}{_HOW}",
            rf"(?:(?:do you )?mind )?repeat(?:ing)?(?: {_THAT})?(?: {_MORE})?{_HOW}",
            rf"(?:say|come) again|(?:tell|ask) (?:me )?(?:that |it )?{_MORE}",
            r"(?:what )?what (?:did|d|were|are) you (?:just )?(?:say|saying)(?: to me)?"
            r"(?: again)?",
            rf"what was (?:that|(?:that|it) {_YOU_SAID}|(?:the|your) (?:question|answer))"
            r"(?: again)?",
            r"(?:(?:i )?beg your )?pardon",
            r"(?:i )?(?:didn ?t|did not|couldn ?t|could not) (?:quite |really |properly )?"
            rf"(?:hear|(?:hear|catch|get|understand) (?:(?:all|any|half|a word) of )?{_THAT})"
            r"(?: properly| clearly| very well)?(?: over .+)?",
            rf"i (?:can ?t|cannot) hear (?:you|{_YOU_SAID}|what you(?: are| ?re) saying)"
            r"(?: over .+)?",
            rf"(?:i )?missed (?:that|it|{_YOU_SAID}|(?:the|that) last (?:bit|part))",
        )
    )
)
#: "What?", but not "what now?", which asks what comes next.
_WHAT = re.compile(r"(?:(?:oh|uh|um|wait|sorry|i m sorry) )*what(?: sorry)?")
#: These do so only as a question. Otherwise "sorry" is an apology.
_ASKED = re.compile(r"(?:(?:oh|uh|um|i m) )*(?:sorry|excuse me|pardon me|huh|eh|hm+)")
#: These ask for what was read out, which a tool may know better, such as a recipe's step.
_READ = re.compile(
    rf"read (?:me |us )?(?:that|it|this|them|those|these)"
    rf"(?: back(?: to me| to us)?|{_ALOUD} {_MORE}{_ALOUD}{_HOW})"
)
_BEFORE = re.compile(
    r"^(?:(?:oh|ok|okay|no|actually|i m sorry|sorry|excuse me|wait|hang on|hold on|well|um|uh"
    r"|please|just)\s+)+"
)
_AFTER = re.compile(r"(?:\s+(?:please|thanks|thank you|sorry|then|now))+$")


def ends(text: str, name: str, *, listening: bool) -> bool:
    """Whether the text asks to end the conversation and nothing else; `name` is the character's,
    which may come before or after, and `listening` whether they had asked or kept listening."""
    known = _ALWAYS | _WHILE_LISTENING if listening else _ALWAYS
    return not known.isdisjoint(_ways(text, name))


def asks_again(text: str, name: str) -> Literal["said", "read"] | None:
    """Whether the text asks for the last reply again and nothing else, as in "sorry, what did you
    say?", or for what was read out, as in "read that again"; `name` is the character's, as for
    `ends`."""
    said = _nameless(text, name)
    if _WHAT.fullmatch(said) or (text.rstrip().endswith("?") and _ASKED.fullmatch(said)):
        return "said"
    # First as it was written: "if you don't mind" is known by its apostrophe.
    given = (text, without_politeness(text, "en"))
    ways = {without_politeness(way, "en") for words in given for way in _ways(words, name)}
    if any(_AGAIN.fullmatch(way) for way in ways):
        return "said"
    return "read" if any(_READ.fullmatch(way) for way in ways) else None


def _nameless(text: str, name: str) -> str:
    said = f" {normalise(text)} "
    if name := normalise(name):
        said = said.replace(f" {name} ", " ")
    return said.strip()


def _ways(text: str, name: str) -> set[str]:
    """What may be meant by the text: without the character's name, and with or without the small
    words around it."""
    said = _nameless(text, name)
    shorter = _AFTER.sub("", said)
    return {said, shorter, _BEFORE.sub("", said), _BEFORE.sub("", shorter)}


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
