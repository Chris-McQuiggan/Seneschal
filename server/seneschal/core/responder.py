"""The plain responder: a neutral line for every core and built-in outcome (design 6, ADR-005).

Used when a character's pack has no line, or when no responder module is running. Its lines
contain no reply markup, so they are safe for Home Assistant, TTS and text surfaces as they are
(design 6.3).
"""

from __future__ import annotations

from seneschal.api import Outcome, TextFact, formatting

PLAIN_LINES: dict[str, str] = {
    "core.ha.done": "Done.",
    "core.ha.partly_done": "{result}. I couldn't do the rest.",
    "core.ha.query_answer": "Here's what I found.",
    "core.ha.no_match": "Sorry, I didn't understand that.",
    "core.ha.no_match.later": "I can't do that at a set time. I can do it now, or in ten minutes, "
    "for example.",
    "core.ha.no_match.rule": "That needs an automation. An administrator can set one up.",
    "core.ha.no_match.except": "I can't leave any out. Please name the ones you mean.",
    "core.ha.no_match.amount": "I need a number for that, such as 30 percent.",
    "core.ha.no_match.several": "One thing at a time, please. I haven't done any of that.",
    "core.ha.no_match.reminder": "I can set timers, but no alarms or reminders.",
    "core.ha.no_match.question": "Sorry, I can't tell you that.",
    "core.ha.no_match.now_only": "I only know how things are now.",
    "core.ha.left_alone": "All right. I haven't changed anything.",
    "core.ha.done.later": "I'll do that in {duration}.",
    "core.ha.done.timer_started": "The timer is set for {duration}.",
    "core.ha.error.no_valid_targets": "Sorry, I don't know of anything like that here.",
    "core.ha.error.not_exposed": "I'm not allowed to use the {name}. An administrator can change "
    "that.",
    "core.ha.error.several": "There is more than one {name}. Please name the room as well.",
    "core.ha.error.nothing_found": "Sorry, I couldn't find that.",
    "core.ha.error.no_list": "There's no shopping list here.",
    "core.ha.denied": "Sorry, I'm not allowed to do that.",
    "core.ha.unavailable": "Sorry, I can't reach the house right now.",
    "core.ha.state": "{entity} is {state}.",
    "core.stt.unavailable": "Sorry, I couldn't hear that.",
    "core.voice.unavailable": "Sorry, I've lost my voice for a moment.",
    "core.clock.time": "It's {now:time}.",
    "core.clock.date": "It's {date}.",
    "core.clock.day": "It's {date:day}.",
    "core.lists.added": "Added {things} to the {list}.",
    "core.lists.added.day": "Added {things} to the {list} for {day:relative}.",
    "core.lists.added.some": "Added {things} to the {list}. It has {already} already.",
    "core.lists.added.partly": "Added {things} to the {list}, but not {failed}.",
    "core.lists.added.instead": "Added {things} to the {list} instead of {instead}.",
    "core.lists.added.moved": "Moved {things} to the {list}.",
    "core.lists.no_dates": "Added {things} to the {list}, but it has no days.",
    "core.lists.already": "The {list} has that already: {things}.",
    "core.lists.on_it": "The {list} has {count}: {things:relative}.",
    "core.lists.on_it.more": "The {list} has {count}: {things:relative}, and {more} more. "
    "Shall I go on?",
    "core.lists.on_it.rest": "Then {things:relative}, and {more} more. Shall I go on?",
    "core.lists.on_it.day": "The {list} has {count} for {day:relative}: {things}.",
    "core.lists.on_it.late": "Overdue on the {list}: {things}.",
    "core.lists.empty": "The {list} is empty.",
    "core.lists.empty.day": "The {list} has nothing for {day:relative}.",
    "core.lists.empty.days": "The {list} has nothing for {days}.",
    "core.lists.empty.late": "Nothing on the {list} is overdue.",
    "core.lists.empty.done": "Nothing on the {list} is ticked off.",
    "core.lists.count": "The {list} has {count}.",
    "core.lists.count.day": "The {list} has {count} for {day:relative}.",
    "core.lists.count.days": "The {list} has {count} for {days}.",
    "core.lists.amount": "The {list} says {things}.",
    "core.lists.yes": "Yes, the {list} says {things}.",
    "core.lists.yes.amount": "Yes, {amount}.",
    "core.lists.yes.some": "The {list} says {things}, but not {missing:or}.",
    "core.lists.no": "The {list} doesn't have {missing:or}.",
    "core.lists.no.done": "No, you've ticked off {things} already.",
    "core.lists.no.near": "No, the {list} only has {things}.",
    "core.lists.done": "Ticked off {things}.",
    "core.lists.done.some": "Ticked off {things}. I can't find {missing:or} on the {list}.",
    "core.lists.done.instead": "Ticked off {things} instead of {instead}.",
    "core.lists.done.all": "Ticked off everything on the {list}.",
    "core.lists.done.already": "You've ticked off {things} already.",
    "core.lists.removed": "Took {things} off the {list}.",
    "core.lists.removed.some": "Took {things} off the {list}. I can't find {missing:or}.",
    "core.lists.removed.instead": "Took {things} off the {list}, and put {instead} back.",
    "core.lists.cleared": "The {list} is empty now.",
    "core.lists.cleared.done": "Cleared {count} from the {list}.",
    "core.lists.clear_all": "That's {count}. Shall I clear the {list}?",
    "core.lists.back": "Put {things} back on the {list}.",
    "core.lists.nothing_back": "There's nothing to take back.",
    "core.lists.which_thing": "Which one: {things:or}?",
    "core.lists.which_thing.one": "Do you mean {things}?",
    "core.lists.which_list": "Which list: {lists:or}?",
    "core.lists.what": "What shall I put on the {list}?",
    "core.lists.add_it": "Shall I put {things} on the {list}?",
    "core.lists.not_on_it": "I can't find {things:or} on the {list}.",
    "core.lists.no_list": "There's no {list}. I know these: {lists}.",
    "core.lists.no_list.new": "I can't make a new list. You can make one in Home Assistant.",
    "core.lists.lists": "I know of {count}: {lists}.",
    "core.lists.private": "That list is somebody's own.",
    "core.lists.fixed": "I can't do that with the {list}.",
    "core.lists.failed": "Sorry, the {list} isn't answering.",
    "core.calendar.agenda": "{when}: {things}.",
    "core.calendar.agenda.partly": "{when}: {things}. {missing} didn't answer, so there may be "
    "more.",
    "core.calendar.agenda.more": "{when}: {things}, and {more} more. Shall I go on?",
    "core.calendar.agenda.rest": "Then {things:relative}.",
    "core.calendar.nothing_on": "There's nothing on the calendar {when}.",
    "core.calendar.nothing_on.partly": "I can't see anything {when}, but {missing} didn't answer.",
    "core.calendar.nothing_on.more": "There's nothing more on the calendar {when}.",
    "core.calendar.next": "Next: {things:relative}.",
    "core.calendar.next.partly": "Next: {things:relative}, as far as I can see. {missing} didn't "
    "answer.",
    "core.calendar.nothing_ahead": "There's nothing on the calendar from now on.",
    "core.calendar.nothing_ahead.partly": "I can't see anything from now on, but {missing} didn't "
    "answer.",
    "core.calendar.found": "{things:relative}.",
    "core.calendar.found.place": "{things:relative}. The place is {place}.",
    "core.calendar.found.no_place": "The calendar doesn't say where, only when: {things:relative}.",
    "core.calendar.not_found": "I can't find {what} on the calendar.",
    "core.calendar.not_found.partly": "I can't find {what}, but {missing} didn't answer.",
    "core.calendar.free": "The calendar is free {when}.",
    "core.calendar.free.partly": "The calendar looks free {when}, but {missing} didn't answer.",
    "core.calendar.busy": "{when} there's something on: {things}.",
    "core.calendar.added": "It's on the calendar: {things:relative}.",
    "core.calendar.added.instead": "Changed: {things:relative}.",
    "core.calendar.which_day": "Which day is {what}?",
    "core.calendar.what_time": "What time is {what} {when}?",
    "core.calendar.removed": "It's off the calendar again: {things:relative}.",
    "core.calendar.stays": "I can't take that off from here. It's still on the calendar: "
    "{things:relative}.",
    "core.calendar.read_only": "I can't add anything to that calendar.",
    "core.calendar.private": "That calendar is somebody's own.",
    "core.calendar.failed": "Sorry, the calendar isn't answering.",
    "core.weather.now": "It's {now}. Expect {later:expect}.",
    "core.weather.day": "{weather:when} it will be {weather}.",
    "core.weather.days": "{weather:when} it will be {weather}.",
    "core.weather.yes": "Yes, {reason:expect}.",
    "core.weather.perhaps": "Perhaps, {reason:expect}.",
    "core.weather.no": "No, {reason:expect}.",
    "core.weather.no.now": "No, it's {weather}.",
    "core.weather.starts": "{weather:expect}.",
    "core.weather.stops": "It stops {at}.",
    "core.weather.stops.none": "There is none now. It's {weather}.",
    "core.weather.not_in_sight": "The forecast has {weather:expect}.",
    "core.weather.not_in_sight.end": "The forecast has no end to it until {until:relative}.",
    "core.weather.measured": "{weather:expect}.",
    "core.weather.sunrise": "The sun rises {at}.",
    "core.weather.sunset": "The sun sets {at}.",
    "core.weather.too_far": "I only have the forecast until {until:relative}.",
    "core.weather.unknown_place": "I only know the weather at home.",
    "core.weather.unknown": "The weather service doesn't say.",
    "core.weather.unavailable": "Sorry, I can't get the forecast right now.",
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
    "core.calls.message": "A message from the {room}: {message}",
    "core.calls.question": "A question from the {room}: {question}",
    "core.calls.told": "I'll tell them in the {room}.",
    "core.calls.missed": "I couldn't say it in the {rooms}.",
    "core.calls.what": "What should I say?",
    "core.calls.what.instead": "I can't connect a call, but I can pass on a message. What should I "
    "say?",
    "core.calls.where": "Which room are they in? Or shall I say it everywhere?",
    "core.calls.which_room": "I can ask in one room at a time. Which one?",
    "core.calls.asking": "I'll ask in the {room}.",
    "core.calls.asked": "The answer from the {room}: {answer}",
    "core.calls.no_answer": "Nobody answered in the {room}.",
    "core.calls.quiet": "It's quiet time in the {room}, so I haven't said anything.",
    "core.calls.error.here": "You're already in the {room}.",
    "core.calls.error.cannot_ask": "I can't listen for an answer in the {room}. I can say a "
    "message there.",
    "core.calls.error.busy": "Something else was being said in the {room}. Please try again.",
    "core.calls.error.unavailable": "Sorry, I can't speak in the {room} right now.",
    "core.calls.error.no_phone": "I can't phone anyone. I can pass a message to another room.",
    "core.calls.need": "Shall I tell everyone at home that you need help?",
    "core.calls.alerting": "If anyone is in danger, ring the emergency services from a phone. I'm "
    "alerting the house. Say cancel to stop.",
    "core.calls.alerting_fire": "Get everyone out, and ring the fire service from a phone outside. "
    "I'm alerting the house. Say cancel to stop.",
    "core.calls.help": "Help is needed in the {room}. Please go now.",
    "core.calls.fire": "There is a fire in the {room}. Please leave the house now, and ring the "
    "fire service from outside.",
    "core.calls.alerted": "I've told everyone I can.",
    "core.calls.alert_failed": "I couldn't tell anyone. Please ring for help from a phone.",
    "core.calls.alert_cancelled": "Cancelled. I haven't told anyone.",
    "core.calls.stood_down": "I'm telling everyone it was a false alarm.",
    "core.calls.false_alarm": "It was a false alarm. Nobody needs help.",
    "core.calls.emergency_number": "I can't call the emergency services. Please ring them from a "
    "phone now.",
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
    "core.timer.started_ringing": "A {duration} timer is running in the {room}. It will also ring "
    "in the {rings}.",
    "core.timer.ringing_changed": "It will also ring in the {rings}.",
    "core.timer.rings_here": "It will ring here.",
    "core.timer.which": "Which one: {timers:or}?",
    "core.timer.how_long": "For how long?",
    "core.timer.how_much": "How much time?",
    "core.timer.too_much": "It only has {left} left.",
    "core.timer.left": "Left now: {timers}.",
    "core.timer.alike": "I can't tell those timers apart.",
    "core.timer.cancel_alike": "Those timers are alike: {timers}. Shall I cancel them all, "
    "or only the first?",
    "core.timer.which_alike": "Those timers are alike: {timers}. Do you mean all of them, "
    "or only the first?",
    "core.timer.over": "That timer rang {ago} ago.",
    "core.meals.planned": "On the meal plan: {meals}.",
    "core.meals.ahead": "On the meal plan: {meals:day}.",
    "core.meals.nothing_planned": "Nothing is planned.",
    "core.meals.nothing_ahead": "Nothing is planned.",
    "core.meals.added": "{recipe} is on the meal plan for {meal}.",
    "core.meals.already": "{recipe} is on the meal plan for {meal} already.",
    "core.meals.no_recipe": (
        "I can't find a recipe for {recipe}. Shall I put it on the meal plan anyway?"
    ),
    "core.meals.which_day": "For which day?",
    "core.recipes.found": "I found {recipes}.",
    "core.recipes.not_found": "I can't find a recipe for {recipe}.",
    "core.recipes.which": "Which recipe: {recipes:or}?",
    "core.recipes.similar": "I can't find a recipe for {recipe}. Did you mean {recipes:or}?",
    "core.recipes.for_which": "For which recipe?",
    "core.recipes.ingredients": "For {recipes} you need {ingredients}.",
    "core.recipes.no_ingredients": "There are no ingredients for {recipes}.",
    "core.recipes.put_on_list": (
        "That is {count} ingredients. Shall I put them on the shopping list?"
    ),
    "core.recipes.on_list": "The ingredients for {recipes} are on the shopping list.",
    "core.recipes.adding": "I'm putting {count} ingredients on the shopping list.",
    "core.recipes.partly_on_list": (
        "Only {count} of the {total} ingredients for {recipes} are on the shopping list."
    ),
    "core.recipes.no_list": "There's no shopping list I can use.",
    "core.recipes.failed": "Sorry, the recipes can't be reached.",
    "core.music.playing": "Playing {title}.",
    "core.music.queued": "Added {title}.",
    "core.music.moved": "Moved the music.",
    "core.music.stopping_later": "The music will stop by itself.",
    "core.music.kept_playing": "The music will keep playing.",
    "core.music.favourite": "Added to the favourites.",
    "core.music.nothing_to_carry_on": "There's nothing to carry on with.",
    "core.music.now_playing": "This is {title}.",
    "core.music.nothing_playing": "No music is playing.",
    "core.music.not_found": "I can't find {title}.",
    "core.music.no_player": "There's no speaker I can use for that.",
    "core.music.failed": "Sorry, the music didn't work.",
    "core.timer.not_found": "There's no such timer.",
    "core.timer.finished": "The timer in the {room} has finished.",
    "core.timer.silenced": "Stopped.",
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
    "core.ha.partly_done": "I've done some of that, but not all of it.",
    "core.calls.message": "A message for you: {message}",
    "core.calls.question": "A question for you: {question}",
    "core.calls.told": "I'll pass it on.",
    "core.calls.quiet": "It's quiet time everywhere else, so I haven't said anything.",
    "core.calls.error.busy": "Something else was being said. Please try again.",
    "core.calls.error.unavailable": "Sorry, I can't speak anywhere else right now.",
    "core.calls.help": "Someone at home needs help. Please check on everyone now.",
    "core.calls.fire": "There is a fire at home. Please leave the house now, and ring the fire "
    "service from outside.",
    "core.chat.who": "I'm your assistant.",
    "core.lists.on_it.rest": "Then {things:relative}.",
    "core.lists.back": "Put {count} back on the {list}.",
    "core.lists.no_list": "There's no {list}.",
    "core.lists.failed": "Sorry, that list isn't answering.",
    "core.weather.now": "It's {now}.",
    "core.timer.started_ringing": "The timer is running, but it can only ring where it is.",
    "core.timer.ringing_changed": "It will only ring where it is.",
    "core.timer.finished": "A timer has finished.",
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
    generic = GENERIC_INFO if outcome.severity == "info" else GENERIC_ERROR
    for line in (_line(outcome.key), BARE_LINES.get(outcome.key)):
        try:
            if line is not None:
                said = formatting.render(line, outcome.facts, timezone)
                return said[:1].upper() + said[1:] if line.startswith("{") else said
        except KeyError:
            continue
    return generic


def _own_speech(outcome: Outcome) -> str:
    if outcome.key == "core.ha.unavailable":
        return ""
    said = (outcome.facts.get(name) for name in _OWN_SPEECH)
    return next((f.value.strip() for f in said if isinstance(f, TextFact) and f.value.strip()), "")


def _line(key: str) -> str | None:
    return PLAIN_LINES.get(key) or PLAIN_LINES.get(key.rsplit(".", 1)[0])
