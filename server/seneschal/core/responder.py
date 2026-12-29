"""The plain responder: a neutral line for every core and built-in outcome (design 6, ADR-005).

Used when a character's pack has no line, or when no responder module is running. Its lines
contain no reply markup, so they are safe for Home Assistant, TTS and text surfaces as they are
(design 6.3).
"""

from __future__ import annotations

from seneschal.api import Outcome, TextFact, formatting

PLAIN_LINES: dict[str, str] = {
    "core.ha.done": "Done.",
    "core.ha.query_answer": "Here's what I found.",
    "core.ha.no_match": "Sorry, I didn't understand that.",
    "core.ha.denied": "Sorry, I'm not allowed to do that.",
    "core.ha.unavailable": "Sorry, I can't reach the house right now.",
    "core.ha.state": "{entity} is {state}.",
    "core.stt.unavailable": "Sorry, I couldn't hear that.",
    "core.voice.unavailable": "Sorry, I've lost my voice for a moment.",
    "core.clock.time": "It's {now:time}.",
    "core.clock.date": "It's {date}.",
    "core.clock.day": "It's {date:day}.",
    "core.maths.result": "That's {result}.",
    "core.maths.converted": "{from} is {to}.",
    "core.maths.error.not_understood": "Sorry, I couldn't work that out.",
    "core.maths.error.divide_by_zero": "You can't divide by zero.",
    "core.maths.error.too_large": "That number is too large for me.",
    "core.maths.error.incompatible_units": "I can't turn {from_unit} into {to_unit}.",
    "core.maths.error.unknown_ingredient": "I don't know how much {ingredient} weighs.",
    "core.random.coin.heads": "Heads.",
    "core.random.coin.tails": "Tails.",
    "core.random.dice": "{total}.",
    "core.random.number": "{number}.",
    "core.random.pick": "{choice}.",
    "core.random.error.range": "I can only pick whole numbers, up to {highest}.",
    "core.random.error.too_many": "I can roll up to {dice} dice, with up to {sides} sides each.",
    "core.chat.hello": "Hello.",
    "core.chat.good_morning": "Good morning.",
    "core.chat.good_afternoon": "Good afternoon.",
    "core.chat.good_evening": "Good evening.",
    "core.chat.how_are_you": "I'm well, thank you.",
    "core.chat.thanks": "You're welcome.",
    "core.chat.goodbye": "Goodbye.",
    "core.chat.good_night": "Good night.",
    "core.chat.who": "I'm {name}.",
    "core.chat.who_am_i": "You're {person}.",
    "core.chat.who_am_i.unknown": "Sorry, I can't tell who you are.",
    "core.chat.help": "You can ask me for the time, a timer or a sum, or to turn something on.",
    "core.chat.real": "I'm an assistant, not a person.",
    "core.chat.joke": "Sorry, I don't know any jokes.",
    "core.chat.praise": "Thank you.",
    "core.chat.sorry": "That's all right.",
    "core.chat.fond": "That's kind of you.",
    "core.chat.wishes": "And to you.",
    "core.chat.age": "I don't have an age.",
    "core.chat.maker": "I'm part of Seneschal.",
    "core.chat.home": "I live here.",
    "core.chat.favourite": "I don't have a favourite.",
    "core.chat.doing": "Waiting to help.",
    "core.chat.sleep": "I'm always awake.",
    "core.chat.there": "I'm here.",
    "core.chat.bored": "Would a joke help? Just ask.",
    "core.chat.tired": "I hope you can rest soon.",
    "core.chat.sad": "I'm sorry to hear that.",
    "core.chat.song": "Sorry, I can't sing.",
    "core.chat.grumble": "I'm sorry. I'll try to do better.",
    "core.feedback.ask": "I heard “{heard}”. What should I have done?",
    "core.feedback.sent": "Thank you. I've passed that on.",
    "core.feedback.cancelled": "All right. I haven't passed anything on.",
    "core.feedback.error.nothing": "I haven't done anything lately to report.",
    "core.feedback.error.not_kept": "Sorry, I couldn't pass that on.",
    "core.error.internal": "Sorry, something went wrong.",
    "core.character.not_permitted": "Sorry, I'm not able to do that.",
    "core.enrolment.next": "Thank you. Next, please say: {prompt}",
    "core.enrolment.again": "Sorry, I didn't get that. Please say: {prompt}",
    "core.enrolment.done": "Thank you, {person}. I'll know your voice now.",
    "core.person.claimed": "Hello, {person}.",
    "core.person.claim_refused": "You sound like {person} to me, not {claimed}.",
    "core.person.unknown": "Sorry, I need to know who you are for that.",
    "core.person.voice_unavailable": "Sorry, I can't recognise voices just now.",
    "core.ask.person": "Who's asking?",
    "core.ask.room": "Which room?",
    "core.ask.cancelled": "All right.",
    "core.ask.called": "Yes?",
    "core.ask.nothing_again": "I haven't said anything lately.",
    "core.timer.started": "A {duration} timer is running in the {room}.",
    "core.timer.no_timer_list": "Sorry, nothing in the {room} can hold a timer.",
    "core.timer.failed": "Sorry, I couldn't start the timer in the {room}.",
    "core.room.unknown": "Sorry, I don't know that room.",
    "core.ask.person_between": "Is that {first} or {second}?",
    "core.display.done": "Done.",
    "core.display.shown": "It's on the screen.",
    "core.display.refused": "Sorry, {display} won't: {reason}",
    "core.display.not_here": "Sorry, not now: {reason}",
    "core.display.no_client": "Sorry, there's no display here that can do that.",
    "core.display.ambiguous": "Which display: {displays:or}?",
    "core.display.which": "Which one: {choices:or}?",
    "core.display.no_such_item": "Sorry, the screen doesn't show that many.",
    "core.display.said": "{display_speech}",
    "core.display.no_offer": "Sorry, nothing like that is on offer.",
    "core.display.unavailable": "Sorry, {display} isn't answering.",
}

#: Lines for outcomes whose usual line needs an optional fact the outcome lacks.
BARE_LINES: dict[str, str] = {
    "core.chat.who": "I'm your assistant.",
    "core.display.refused": "Sorry, the display won't do that.",
    "core.display.not_here": "Sorry, that doesn't apply to what's on screen.",
    "core.display.unavailable": "Sorry, the display isn't answering.",
    "core.display.which": "Which one? They're on the screen.",
}

#: Facts carrying the words of whatever did the work (Home Assistant, a display client), for
#: an outcome no line covers.
_OWN_SPEECH = ("ha_speech", "display_speech")

GENERIC_ERROR = "Sorry, something went wrong."
GENERIC_INFO = "Done."


def says_more(key: str) -> bool:
    """Whether the plain line for an outcome says more than that something was done."""
    return _line(key) not in {None, GENERIC_INFO}


def has_words(outcome: Outcome) -> bool:
    """Whether the plain reply says more of an outcome than a pack's line for anything at all, which
    would say "Done." of a failure, or to someone who asked for the time."""
    return outcome.severity != "info" or _own_speech(outcome) != "" or says_more(outcome.key)


def plain_reply(outcome: Outcome, timezone: str = "UTC") -> str:
    """Words for an outcome: Home Assistant's own speech where it has some, else a neutral line."""
    if speech := _own_speech(outcome):
        return speech
    line = _line(outcome.key)
    generic = GENERIC_INFO if outcome.severity == "info" else GENERIC_ERROR
    if line is None:
        return generic
    try:
        return formatting.render(line, outcome.facts, timezone)
    except KeyError:
        return BARE_LINES.get(outcome.key, generic)


def _own_speech(outcome: Outcome) -> str:
    if outcome.key == "core.ha.unavailable":
        return ""
    said = (outcome.facts.get(name) for name in _OWN_SPEECH)
    return next((f.value.strip() for f in said if isinstance(f, TextFact) and f.value.strip()), "")


def _line(key: str) -> str | None:
    return PLAIN_LINES.get(key) or PLAIN_LINES.get(key.rsplit(".", 1)[0])
