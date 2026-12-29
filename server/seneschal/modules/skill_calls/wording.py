"""Messages and questions as they are put to those they are for. English, like v1.

Whoever asks speaks about them: "tell the kids to brush their teeth", "ask Sam if he wants tea".
There it is "brush your teeth" and "if you want tea".
"""

from __future__ import annotations

import re

#: Whom a message is for, when that depends on who speaks ("my wife") and so is not said aloud.
MINE = "my"

#: "To come down", but not "to the left".
_TO_DO = re.compile(
    r"(not )?to (?!(?:the|an?|my|our|your|his|her|its|their|this|that|these|those|him|them|us|me"
    r"|you|it|all|both|every\w*|some\w*|any\w*)\b)(?=\S)",
    re.IGNORECASE,
)
#: "Their tea is ready", and "they can come down now": nobody else has been spoken of.
_THEIR_OWN = re.compile(r"their\b", re.IGNORECASE)
_THEY_MAY = re.compile(
    r"they (?:can(?:['\u2019]?t|not)?|could|should(?:n['\u2019]?t)?|must(?:n['\u2019]?t)?|may|might"
    r"|need to|have (?:got )?to|(?:are|aren['\u2019]?t) allowed to|ought to)\b",
    re.IGNORECASE,
)
_ONES_OWN = re.compile(r"(?:his|her) (?!the\b|an?\b)(?=\S)", re.IGNORECASE)
_ONE_MAY = re.compile(
    r"s?he (?:can(?:['\u2019]?t|not)?|could|should(?:n['\u2019]?t)?|must(?:n['\u2019]?t)?|may|might"
    r"|needs to|has (?:got )?to|(?:is|isn['\u2019]?t) allowed to|ought to)\b",
    re.IGNORECASE,
)
#: What may follow a message and belongs to it: "come down now, please".
_HURRIED = re.compile(r"(?:please )?(?:right )?now(?: please)?|please", re.IGNORECASE)

#: "If they want tea", and not "do you want tea".
_ABOUT = re.compile(r"(?:if|whether|what|when|where|who|whose|why|how|which)\b", re.IGNORECASE)
_TO_YOU = {
    "they": "you",
    "them": "you",
    "their": "your",
    "theirs": "yours",
    "themselves": "yourselves",
    "they're": "you're",
    "they've": "you've",
    "they'd": "you'd",
    "they'll": "you'll",
}
#: The same of one person, whose verb changes too.
_ONE_TO_YOU = {
    "his": "your",
    "her": "your",
    "hers": "yours",
    "him": "you",
    "himself": "yourself",
    "herself": "yourself",
    "he's": "you're",
    "she's": "you're",
    "he'd": "you'd",
    "she'd": "you'd",
    "he'll": "you'll",
    "she'll": "you'll",
}
#: Of those, what can only be about them in something they are to do. "Call them" is not.
_IN_INSTRUCTIONS = {k: _TO_YOU[k] for k in ("their", "theirs", "themselves")}
_ONE_IN_INSTRUCTIONS = {k: _ONE_TO_YOU[k] for k in ("his", "himself", "herself")}
_VERBS = {
    "is": "are",
    "isn't": "aren't",
    "was": "were",
    "wasn't": "weren't",
    "has": "have",
    "hasn't": "haven't",
    "does": "do",
    "doesn't": "don't",
}


def as_said(words: str, text: str) -> str:
    """Some words of a text with its commas, and with the "now" after them, which the sentence that
    found them leaves out."""
    wanted, given = [_bare(w) for w in words.split()], text.split()
    for n in range(len(given) - len(wanted) + 1):
        end = n + len(wanted)
        if [_bare(w) for w in given[n:end]] == wanted:
            hurried = _HURRIED.fullmatch(" ".join(_bare(w) for w in given[end:])) is not None
            return " ".join(given[n:] if hurried else given[n:end])
    return words.strip()


def message_for(message: str, character: str | None, person: str | None = None) -> str:
    """A message as it is said to those it is for, or to the one `person`. The name of the character
    who was asked is no part of it."""
    message = message.strip()
    if character:
        name = r"\s+".join(re.escape(part) for part in character.split())
        message = re.sub(rf"\s*,\s*{name}[\s.!?]*$", "", message, flags=re.IGNORECASE) or message
    one = _is_one(person)
    if (_ONE_MAY if one else _THEY_MAY).match(message):
        return question_for(message, person)
    to_do = _TO_DO.match(message)
    if to_do is None and (_ONES_OWN if one else _THEIR_OWN).match(message) is None:
        return message
    words = _IN_INSTRUCTIONS | (_ONE_IN_INSTRUCTIONS if one else {})
    parts = _parts(message[to_do.end() :] if to_do else message)
    if to_do is None:
        words |= {"her": "your"}
    said = "".join(_in_place_of(p, words.get(_bare(p))) for p in parts)
    return f"don't {said}" if to_do is not None and to_do.group(1) else said


def is_about_them(question: str) -> bool:
    """Whether a question is told ("if they want tea") rather than asked ("do you want tea")."""
    return _ABOUT.match(question) is not None


def question_for(question: str, person: str | None = None) -> str:
    """A question about people as it is put to them; or about one `person`, if it is for them."""
    parts = _parts(question)
    one = _is_one(person)
    name = (person or "").casefold() if person != MINE else ""
    verb_next = False
    for n, part in enumerate(parts):
        word = _bare(part)
        if not word:
            continue
        new = _TO_YOU.get(word)
        if verb_next and new is None:
            new = _VERBS.get(word) or _second_person(word)
        verb_next = False
        if one and new is None:
            if word in {"he", "she"} or (name and word == name):
                new, verb_next = "you", True
            elif name and word == f"{name}'s":
                new = "you're"
            elif word == "her" and n == len(parts) - 1:
                new = "you"
            else:
                new = _ONE_TO_YOU.get(word)
        parts[n] = _in_place_of(part, new)
    return "".join(parts)


def _is_one(person: str | None) -> bool:
    """Whether a message is for one person, and not "the kids"."""
    return person is not None and not person.startswith("the ")


def _parts(text: str) -> list[str]:
    """A text's words and the spaces between them."""
    return re.split(r"(\s+)", text)


def _bare(word: str) -> str:
    return word.strip(" .,?!;:").casefold().replace("\u2019", "'")


def _in_place_of(part: str, new: str | None) -> str:
    """Another word for this one, with the punctuation around it."""
    return part if new is None else re.sub(r"[^\s.,?!;:]+", new, part, count=1)


def _second_person(verb: str) -> str | None:
    """ "Wants" as in "you want"; None for a word that is no such verb, such as "can"."""
    if not re.fullmatch(r"[a-z]{2,}s", verb) or verb.endswith("ss"):
        return None
    if verb.endswith("ies"):
        return f"{verb[:-3]}y"
    return verb[:-2] if re.search(r"(?:s|sh|ch|x|z|o)es$", verb) else verb[:-1]
