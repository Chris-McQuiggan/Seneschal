# Chat Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Small talk without an LLM: a character greets, takes thanks and says who it is, in its own words
(design 5.4). Today "thank you" gets the line for a request nobody understood.

## Status

Draft, awaiting approval

## Manifest summary

| Field             | Value                                                                                         |
| ----------------- | --------------------------------------------------------------------------------------------- |
| ID                | `skill.chat`                                                                                  |
| Kinds             | `skill`                                                                                       |
| Module API        | 0 (internal)                                                                                  |
| Isolation         | `in_process`                                                                                  |
| Resources         | Negligible                                                                                    |
| Tools             | `chat.hello`, `chat.how_are_you`, `chat.thanks`, `chat.goodbye`, `chat.who`, `chat.help`      |
| Outcomes          | One per tool, with the same key; `chat.who` and `chat.help` carry the character's `name`      |
| Network           | None                                                                                          |
| Home Assistant    | None                                                                                          |
| Secrets           | None                                                                                          |
| Locales           | `en` in v1                                                                                    |
| Runtime libraries | None beyond the core's                                                                        |

## User experience

| Said                                        | Tool               | Isabeau might say                                     |
| ------------------------------------------- | ------------------ | ----------------------------------------------------- |
| "Hello", "good morning"                     | `chat.hello`       | "Good morning, Sam. The hall is dusted."              |
| "How are you?"                              | `chat.how_are_you` | "Immaculate, thank you for asking."                   |
| "Thank you", "thanks, Isabeau"              | `chat.thanks`      | "My pleasure. Do use a coaster."                      |
| "Good night", "goodbye"                     | `chat.goodbye`     | "Good night. I'll see to the candles."                |
| "Who are you?", "what's your name?"         | `chat.who`         | "Isabeau. I keep the hall, and most of its secrets."  |
| "What can you do?"                          | `chat.help`        | "Lights, timers, sums, and tidying up after you all." |

- Each shipped character has several lines for each. Packs can use what they already can: the
  person's name when the voice is known, the time of day, and what is on in the world, so a
  greeting on Christmas Day can say so.
- The lines are edited on the **Responses** page like any other. Sentences are added like any
  tool's.
- Nothing is remembered between requests, and the character never starts a conversation. Free
  conversation comes with the LLM (v2), which takes these requests over with the same outcomes as
  its fallback.

## After Home Assistant

These sentences are tried **last**: only when neither Seneschal's other sentences nor Home Assistant
understood the request. Households often have an automation on "good night" or "good morning", and
small talk must never take those over. Home Assistant answers in a few tens of milliseconds, so
waiting for it is not noticed.

A tool says so in its manifest (`last_resort`), and the router tries such tools when delegation
gives `ha.no_match`. With `skill.homeassistant` off or Home Assistant unreachable, they are tried
in its place.

## Configuration

None.

## Privacy

None. The request's text is matched and dropped, as for every tool.

## Health and fallback

| Health     | Examples               | Behaviour and fallback                                        |
| ---------- | ---------------------- | ------------------------------------------------------------- |
| `degraded` | None expected          | —                                                             |
| `down`     | Module failed to start | Small talk gets the character's `ha.no_match` line, as today  |

## Future work

- Free conversation with the LLM (v2).

## Definition of done

- [ ] Each tool returns its outcome, and each shipped character has at least three lines for each.
- [ ] A sentence trigger in Home Assistant on "good night" still runs, and its reply is given.
- [ ] Small talk is answered while Home Assistant is unreachable.
- [ ] A pack without the keys falls back to its `_default` line.
