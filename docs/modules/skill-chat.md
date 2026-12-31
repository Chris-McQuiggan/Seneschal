# Chat Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Small talk without an LLM: a character greets, takes thanks and says who it is, in its own words
(design 5.4). Today "thank you" gets the line for a request nobody understood.

## Status

Approved

## Manifest summary

| Field             | Value                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| ----------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `core.skill.chat`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| Kinds             | `skill`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| Module API        | 0 (internal)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| Isolation         | `in_process`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| Resources         | Negligible                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| Tools             | `core.chat.hello`, `core.chat.good_morning`, `core.chat.good_afternoon`, `core.chat.good_evening`, `core.chat.how_are_you`, `core.chat.thanks`, `core.chat.goodbye`, `core.chat.good_night`, `core.chat.who`, `core.chat.who_am_i`, `core.chat.help`, `core.chat.real`, `core.chat.joke`, `core.chat.praise`, `core.chat.sorry`, `core.chat.fond`, `core.chat.wishes`, `core.chat.age`, `core.chat.maker`, `core.chat.home`, `core.chat.favourite`, `core.chat.doing`, `core.chat.sleep`, `core.chat.there`, `core.chat.bored`, `core.chat.tired`, `core.chat.sad`, `core.chat.song`, `core.chat.grumble`, `core.chat.own` |
| Outcomes          | One per tool, whose key is the tool's after `core.`, but `core.chat.own.<entry>` for the administrator's own; `core.chat.who` and `core.chat.help` carry the character's `name`; `core.chat.who_am_i` carries the `person`, or is `core.chat.who_am_i.unknown`                                                                                                                                                                                                                                                                                                                                                             |
| Network           | None                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| Home Assistant    | None                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| Secrets           | None                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| Locales           | `en` in v1                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| Runtime libraries | None beyond the core's                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |

## User experience

| Said                                                                                | Tool                       | Isabeau might say                                                                              |
| ----------------------------------------------------------------------------------- | -------------------------- | ---------------------------------------------------------------------------------------------- |
| "Hello", "hi", "hey there", "I'm home"                                              | `core.chat.hello`          | "Hello, Sam. Shoes, please."                                                                   |
| "Good morning", "morning, Isabeau"                                                  | `core.chat.good_morning`   | "Good morning, Sam. The hall is dusted."                                                       |
| "Good afternoon", "afternoon"                                                       | `core.chat.good_afternoon` | "Good afternoon. The light is showing up every fingerprint."                                   |
| "Good evening", "evening, Isabeau"                                                  | `core.chat.good_evening`   | "Good evening, Sam. The lamps are lit."                                                        |
| "How are you?", "how's it going?", "are you all right?", "how was your day?"        | `core.chat.how_are_you`    | "Immaculate, thank you for asking."                                                            |
| "Thank you", "thanks", "thanks, Isabeau", "cheers", "much appreciated"              | `core.chat.thanks`         | "My pleasure. Do use a coaster."                                                               |
| "Goodbye", "bye", "see you later", "I'm off out"                                    | `core.chat.goodbye`        | "Goodbye. I'll mind the hall."                                                                 |
| "Good night", "sleep well", "I'm going to bed"                                      | `core.chat.good_night`     | "Good night. I'll see to the candles."                                                         |
| "Who are you?", "what's your name?", "tell me about yourself", "what do you do?"    | `core.chat.who`            | "Isabeau. I keep the hall, and most of its secrets."                                           |
| "Who am I?", "what's my name?", "do you recognise me?"                              | `core.chat.who_am_i`       | "You're Sam. I never forget who walks on my floors."                                           |
| "What can you do?", "help", "what can I ask you?", "how can you help?"              | `core.chat.help`           | "Try me with the lights, a timer, an alarm for the morning or the shopping list. I also dust." |
| "Are you real?", "are you human?", "are you a robot?", "are you an AI?"             | `core.chat.real`           | "I'm no person, but the dust is real enough."                                                  |
| "Tell me a joke", "make me laugh", "say something funny"                            | `core.chat.joke`           | "I told the suit of armour to stand down. It fell apart."                                      |
| "Tell me another one", "one more", just after a joke or a song                      | as the last one            | "The rug and I have an understanding. It lies, and I see through it."                          |
| "Well done", "good job", "you're the best", "nice one", "that's perfect"            | `core.chat.praise`         | "I do have standards."                                                                         |
| "Sorry", "my mistake", "I didn't mean that"                                         | `core.chat.sorry`          | "Already swept away."                                                                          |
| "I love you", "I like you", "I missed you"                                          | `core.chat.fond`           | "And I you. Now, wipe your feet."                                                              |
| "Merry Christmas", "happy new year", "happy birthday"                               | `core.chat.wishes`         | "And to you, Sam. The silver is out."                                                          |
| "How old are you?", "when is your birthday?"                                        | `core.chat.age`            | "Older than the carpets, younger than the stain on them."                                      |
| "Who made you?", "who do you work for?"                                             | `core.chat.maker`          | "I came with Seneschal. The polish is my own."                                                 |
| "Where do you live?", "where are you from?"                                         | `core.chat.home`           | "Here, in the hall. Someone must."                                                             |
| "What's your favourite colour?", "what do you like?", "what's your favourite food?" | `core.chat.favourite`      | "Beeswax. In all three senses."                                                                |
| "What are you doing?", "are you busy?", "what are you up to?"                       | `core.chat.doing`          | "Counting the spoons. Do go on."                                                               |
| "Do you sleep?", "are you awake?", "did you sleep well?"                            | `core.chat.sleep`          | "Only when the clocks are wound."                                                              |
| "Are you there?", "can you hear me?", "testing"                                     | `core.chat.there`          | "Where else would I be?"                                                                       |
| "I'm bored", "entertain me", "what should I do?"                                    | `core.chat.bored`          | "There is always the silver."                                                                  |
| "I'm tired", "I'm exhausted", "it's been a long day"                                | `core.chat.tired`          | "Then sit, Sam. The hall will keep."                                                           |
| "I'm sad", "I've had a bad day", "I'm lonely"                                       | `core.chat.sad`            | "I'm sorry, Sam. I'm glad you said so."                                                        |
| "Sing me a song", "can you sing?", "tell me a poem"                                 | `core.chat.song`           | "Dust to dust, and wax to floor; kindly wipe your feet once more."                             |
| "You're useless", "you're annoying", "I don't like you"                             | `core.chat.grumble`        | "Noted. The hall is still spotless."                                                           |

The table shows examples; each tool has more, with the small words people add ("oh, thank you so
much").

- Each shipped character has several lines for each. Packs can use what they already can: the
  person's name when the voice is known, the time of day, and what is on in the world, so a
  greeting on Christmas Day can say so.
- The lines are edited on the **Responses** page like any other.
- **The administrator adds more ways to say each one,** in either of the two places that do this
  already: sentences for a tool, on the **Modules** page, or a phrase of their own on the
  **Phrases** page ("ta very much" means "thank you").
- `core.chat.sad` is answered kindly and plainly by every character, never with a joke. It gives no
  advice.
- The words said choose the tool, not the clock: a pack can have a line for "good morning" said in
  the afternoon.
- `core.chat.who_am_i` says who the voice was matched to, or who the person said they were a moment ago.
  When it knows neither, it says so and never guesses.
- `core.chat.real` never claims to be a person, whatever the character.
- Thanks, praise, good wishes, goodbyes and good nights are what people say last: a satellite does not
  listen for more after them (design 6.5).
- "Another one" is for the joke or song that was just told, for the few minutes in which "it" would
  mean something too. After anything else it is left to the other skills and Home Assistant.
- Nothing else is remembered between requests, and the character never starts a conversation. Free
  conversation comes with the LLM (v2), which takes these requests over with the same outcomes as
  its fallback.

## The administrator's own small talk

On the **Phrases** page, under **Your own small talk**, the administrator adds what people might say
and what to answer: "who's the fairest of them all?", "You are, Sam. I checked."

| Part                    | What it holds                                                                             |
| ----------------------- | ----------------------------------------------------------------------------------------- |
| Said                    | One or more ways to say it, checked as a phrase is; brackets are refused                  |
| Replies for everyone    | One or more; any character uses them, chosen as other lines are                           |
| Replies for a character | None, or some that this character uses instead, edited on its **Responses** page          |

- Replies can use what a pack's lines can, such as the person's name, and are checked in the same
  way.
- Within small talk, the administrator's own are tried before the tools above, so they can replace
  one. A sentence already in another entry is refused, naming that entry.
- Entries belong to a language, as sentences do. There can be 200.
- The skill matches the sentence and returns the outcome `core.chat.own.<entry>`. The responder writes
  the words (ADR-005): the character's own lines for that key, or else those for everyone.
- Entries are this module's settings, so a settings export has them. A character's own replies are
  in its pack; an exported character leaves them out, since the entry they answer is not in it.
- An entry only replies. To make a phrase do something, give it a meaning on the same page.

## After Home Assistant

These sentences are tried **last**: only when neither Seneschal's other sentences nor Home Assistant
understood the request. Households often have an automation on "good night" or "good morning", and
small talk must never take those over. Home Assistant answers in a few tens of milliseconds, so
waiting for it is not noticed.

A tool says so in its manifest (`last_resort`), and the router tries such tools when delegation
gives `core.ha.no_match` or finds nothing by the name said. With `core.skill.homeassistant` off or Home
Assistant unreachable, they are tried in its place.

## Configuration

The administrator's own small talk, above. Nothing else.

## Privacy

The request's text is matched and dropped, as for every tool.

## Health and fallback

| Health     | Examples               | Behaviour and fallback                                            |
| ---------- | ---------------------- | ----------------------------------------------------------------- |
| `degraded` | None expected          | —                                                                 |
| `down`     | Module failed to start | Small talk gets the character's `core.ha.no_match` line, as today |

## Future work

- Free conversation with the LLM (v2).

## Definition of done

- [x] Each tool returns its outcome, and each shipped character has at least three lines for
      each, and ten jokes.
- [x] A sentence the administrator adds to a tool, and a phrase that means one, are answered.
- [x] An entry of the administrator's own gets its reply for everyone, a character's own reply where
      there is one, and goes when the entry is deleted.
- [x] No shipped line for `core.chat.sad` is a joke, and none for `core.chat.real` claims to be a person.
- [ ] A sentence trigger in Home Assistant on "good night" still runs, and its reply is given (tested
      with a fake Home Assistant only).
- [x] Small talk is answered while Home Assistant is unreachable.
- [x] A character without lines for the keys says the plain ones.
