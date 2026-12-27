"""The plain responder: a neutral line for every core and built-in outcome (design 6, ADR-005).

Used when a character's pack has no line, or when no responder module is running. Until
response packs land (roadmap step 2), it is the only responder. Its lines contain no reply
markup, so they are safe for Home Assistant, TTS and text surfaces as they are (design 6.3).
"""

from __future__ import annotations

from seneschal.api import Outcome, TextFact, formatting

PLAIN_LINES: dict[str, str] = {
    "ha.done": "Done.",
    "ha.query_answer": "Here's what I found.",
    "ha.no_match": "Sorry, I didn't understand that.",
    "ha.denied": "Sorry, I'm not allowed to do that.",
    "ha.unavailable": "Sorry, I can't reach the house right now.",
    "ha.state": "{entity} is {state}.",
    "stt.unavailable": "Sorry, I couldn't hear that.",
    "voice.unavailable": "Sorry, I've lost my voice for a moment.",
    "clock.time": "It's {now:time}.",
    "clock.date": "It's {date}.",
    "clock.day": "It's {date:day}.",
    "maths.result": "That's {result}.",
    "maths.converted": "{from} is {to}.",
    "maths.error.not_understood": "Sorry, I couldn't work that out.",
    "maths.error.divide_by_zero": "You can't divide by zero.",
    "maths.error.too_large": "That number is too large for me.",
    "maths.error.incompatible_units": "I can't turn {from_unit} into {to_unit}.",
    "maths.error.unknown_ingredient": "I don't know how much {ingredient} weighs.",
    "random.coin.heads": "Heads.",
    "random.coin.tails": "Tails.",
    "random.dice": "{total}.",
    "random.number": "{number}.",
    "random.pick": "{choice}.",
    "random.error.range": "I can only pick whole numbers, up to {highest}.",
    "random.error.too_many": "I can roll up to {dice} dice, with up to {sides} sides each.",
    "error.internal": "Sorry, something went wrong.",
    "character.not_permitted": "Sorry, I'm not able to do that.",
    "enrolment.next": "Thank you. Next, please say: {prompt}",
    "enrolment.again": "Sorry, I didn't get that. Please say: {prompt}",
    "enrolment.done": "Thank you, {person}. I'll know your voice now.",
    "person.claimed": "Hello, {person}.",
    "person.claim_refused": "You sound like {person} to me, not {claimed}.",
    "person.unknown": "Sorry, I need to know who you are for that.",
    "person.voice_unavailable": "Sorry, I can't recognise voices just now.",
    "ask.person": "Who's asking?",
    "ask.room": "Which room?",
    "ask.cancelled": "All right.",
    "timer.started": "A {duration} timer is running in {room}.",
    "timer.no_timer_list": "Sorry, nothing in {room} can hold a timer.",
    "timer.failed": "Sorry, I couldn't start the timer in {room}.",
    "room.unknown": "Sorry, I don't know that room.",
    "ask.person_between": "Is that {first} or {second}?",
    "display.done": "Done.",
    "display.shown": "It's on the screen.",
    "display.refused": "Sorry, {display} won't: {reason}",
    "display.not_here": "Sorry, not now: {reason}",
    "display.no_client": "Sorry, there's no display here that can do that.",
    "display.ambiguous": "Which display: {displays}?",
    "display.no_offer": "Sorry, nothing like that is on offer.",
    "display.unavailable": "Sorry, {display} isn't answering.",
}

#: Lines for outcomes whose usual line needs an optional fact the outcome lacks.
BARE_LINES: dict[str, str] = {
    "display.refused": "Sorry, the display won't do that.",
    "display.not_here": "Sorry, that doesn't apply to what's on screen.",
    "display.unavailable": "Sorry, the display isn't answering.",
}

#: Facts carrying the words of whatever did the work (Home Assistant, a display client), for
#: an outcome no line covers.
_OWN_SPEECH = ("ha_speech", "display_speech")

GENERIC_ERROR = "Sorry, something went wrong."
GENERIC_INFO = "Done."


def plain_reply(outcome: Outcome, timezone: str = "UTC") -> str:
    """Words for an outcome: Home Assistant's own speech where it has some, else a neutral line."""
    for name in _OWN_SPEECH:
        speech = outcome.facts.get(name)
        if (
            isinstance(speech, TextFact)
            and speech.value.strip()
            and outcome.key != "ha.unavailable"
        ):
            return speech.value.strip()
    line = PLAIN_LINES.get(outcome.key)
    if line is None:
        prefix = outcome.key.rsplit(".", 1)[0]
        line = PLAIN_LINES.get(prefix)
    if line is None:
        return GENERIC_ERROR if outcome.severity == "error" else GENERIC_INFO
    try:
        return formatting.render(line, outcome.facts, timezone)
    except KeyError:
        bare = BARE_LINES.get(outcome.key)
        if bare is not None:
            return bare
        return GENERIC_ERROR if outcome.severity == "error" else GENERIC_INFO
