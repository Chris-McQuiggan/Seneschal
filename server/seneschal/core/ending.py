"""Hearing what someone says about the conversation itself (design 6.5): that they want to end it,
"never mind" or "stop", or to hear the last reply again; whether they answer yes or no; and leaving
the character's name out of a request."""

from __future__ import annotations

import re
from typing import Literal

from seneschal.api import without_politeness
from seneschal.core.ledger import normalise

# English, like v1. As `normalise` leaves them: no capitals, and spaces for punctuation.

#: These take a request back.
_TAKES_BACK = frozenset(
    {
        "never mind",
        "nevermind",
        "forget it",
        "forget that",
        "forget about it",
        "forget i asked",
        "i changed my mind",
        "i ve changed my mind",
        "i have changed my mind",
    }
)
#: These end a conversation at any time: they ask for nothing else.
_ALWAYS = _TAKES_BACK | {
    "it doesn t matter",
    "doesn t matter",
    "don t worry",
    "don t worry about it",
    "stop talking",
    "stop listening",
}
#: These are for what sounds, on a display too; where nothing does, they are for the character.
_QUIET = frozenset({"be quiet", "quiet", "shut up", "hush", "shush"})
#: These say after a request that there is no other, and end a conversation while listening.
_THAT_IS_ALL = frozenset(
    {
        "that s all",
        "that is all",
        "that ll be all",
        "that will be all",
        "that s it",
        "that is it",
        "nothing else",
        "i m done",
        "we re done",
    }
)
#: These end one only while the character is listening for more. Otherwise "stop" may be for the
#: music, and "cancel" for a timer.
_WHILE_LISTENING = frozenset(
    {
        "stop",
        "stop it",
        "stop that",
        "cancel",
        "cancel it",
        "cancel that",
        "no",
        "nope",
        "no thanks",
        "no thank you",
        "nothing",
        "none",
        "none of them",
        "none of those",
        "neither",
        *_THAT_IS_ALL,
        "leave it",
        "quit",
        "exit",
        "done",
        *_QUIET,
        "go away",
    }
)
#: Of those, the ones that may be for what was just done: "cancel that", after a timer was set.
_FOR_WHAT_WAS_DONE = frozenset(
    {
        "cancel",
        "cancel it",
        "cancel that",
        "stop it",
        "stop that",
        "undo",
        "undo it",
        "undo that",
        "don t do it",
        "don t do that",
    }
)
#: What agrees with a question and asks for nothing else: one or more of these. Not "fine" or "all
#: right", which may be how somebody is.
_YES = (
    r"yes|yeah|yea|yep|yup|yah|aye|ok|okay|sure(?: thing)?|of course|certainly|absolutely"
    r"|definitely|indeed|exactly|correct|by all means|why not|sounds good|good idea"
    r"|(?:yes )?please|(?:please )?do(?: (?:it|that|so))?|go (?:on|ahead|for it)"
    r"|(?:i|we) (?:do|am|are|did|would)|i d (?:like|love) (?:that|to)|it is|that s right"
    r"|you (?:should|can|could|may)|(?:right )?now|quick(?:ly)?|hurry(?: up)?"
)
#: What refuses, beyond what ends a conversation: one or more of these, or of those.
_NO = (
    r"no|nope|nah|nobody|no one|not (?:now|really|today|yet|necessary)"
    r"|no need(?: (?:to|for (?:that|it)))?"
    r"|(?:please )?don t(?: (?:bother|worry|do (?:it|that)|tell (?:them|anyone|anybody|everyone"
    r"|everybody)))?"
    r"|(?:i|we) don t(?: (?:think so|need (?:it|that|to|(?:any )?help|anything|anyone|anybody)))?"
    r"|(?:i m|i am|we re|we are|it s|it is|that s|everything s|everything is|all)"
    r" (?:fine|ok|okay|good|all right|alright|well|safe)"
    r"|(?:of course|certainly|definitely|absolutely|please) not"
    r"|i didn t mean (?:it|that|to)|it (?:was|s) (?:nothing|a mistake|an accident)"
    r"|(?:(?:it was|it s) )?(?:a )?false alarm|(?:i (?:m|was) )?(?:only|just) (?:joking|kidding)"
)
_SMALL = r"thanks|thank you|really|sorry|then|oh|um|uh|er|well"
_AGREES = re.compile(rf"(?:(?:{_SMALL}) )*(?:{_YES})(?: (?:{_YES}|{_SMALL}))*")
_REFUSES = re.compile(rf"(?:(?:{_SMALL}) )*(?:{_NO})(?: (?:{_NO}|{_SMALL}))*")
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


def takes_back(text: str) -> bool:
    """Whether the end of a request takes it back: "oh, never mind"."""
    return not _TAKES_BACK.isdisjoint(_ways(text, ""))


def is_all(text: str) -> bool:
    """Whether the end of a request says that there is no other: "and that's all"."""
    return not _THAT_IS_ALL.isdisjoint(_ways(text, ""))


def undoes(text: str, name: str) -> bool:
    """Whether the text may be for what was just done, which may also end a conversation:
    "cancel that" is, and "stop talking" is not; `name` is the character's, as for `ends`."""
    return not _FOR_WHAT_WAS_DONE.isdisjoint(_ways(text, name))


def hushes(text: str, name: str) -> bool:
    """Whether the text asks for quiet, and nothing else; `name` is the character's."""
    return not _QUIET.isdisjoint(_ways(text, name))


def agrees(text: str, name: str) -> bool:
    """Whether the text is a yes to a question, and nothing else; `name` is the character's."""
    return _AGREES.fullmatch(_nameless(text, name)) is not None


def refuses(text: str, name: str) -> bool:
    """Whether the text is a no to a question, and nothing else, as `ends` is while listening or in
    other words, such as "no, I'm fine"."""
    said = _nameless(text, name)
    return ends(text, name, listening=True) or _REFUSES.fullmatch(said) is not None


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
    """The text without the character's name before it, as in "Isabeau, open the blinds" or "good
    morning, Isabeau, open the blinds", or set apart after it, as in "open the blinds, Isabeau"; a
    text that is only the name is left as it is."""
    for said in (text, without_politeness(text, "en")):
        rest = _without(
            said, name, r"^\s*(?:(?:hey|oh|ok|okay)[\s,]+)?{name}(?![\w'\u2019])[\s,.;:!?\-]*"
        )
        if rest != said:
            text = rest
            break
    return _without(text, name, r"\s*[,.;:!?\-]\s*{name}[\s,.;:!?\-]*$")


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
