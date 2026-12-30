# ADR-026: Characters word what Home Assistant did

## Status

Accepted

Date: 2026-12-25; accepted 2026-12-26; point 4, on questions, added
2026-12-26

## Context

Most requests are about the home, and go to Home Assistant's own agent
([ADR-001](ADR-001-home-assistant-assist-backbone.md)). Every reply must be in the character's voice
([ADR-005](ADR-005-responders-and-reply-markup.md)), and v1's first acceptance criterion is that "turn
on the kitchen lights" is answered in the character's words.

`conversation/process` returns Home Assistant's sentence, the kind of answer and what changed. It does
not return the action, so a response pack can only repeat "Turned on the lights" or say something that
fits every action. The shipped characters repeated it.

Home Assistant has a second command, `conversation/agent/homeassistant/debug`, behind the sentence
tester in its developer tools. It recognises a sentence as its agent would and runs nothing: it gives
the intent, the slots, the targets, whether everything matched, and whether the sentence is one of
Home Assistant's own. It is not limited to administrators. On a production Home Assistant, with a
standard user, it named the action for the common commands tried and mostly took 10 to 40 ms.

## Decision

1. `core.skill.homeassistant` sends each delegated request to `conversation/process` as before, and asks
   `conversation/agent/homeassistant/debug` what it understood. The reply waits at most 0.3 s longer
   for that than for the request itself. A satellite's request is sent at the same time. One that
   names no satellite, such as a typed one, is sent once the recognition has answered or 0.3 s have
   passed: Home Assistant shares unfinished results between the two, and could say that it did not
   follow the request when it only could not find the device. (Amended 2026-12-29.) A request in which
   Home Assistant's looser matching could pass over a word is recognised first. It is sent only when one
   of Home Assistant's sentences covers all of it, in other words or one part at a time if need be, or when
   every word is known or in the name of something in the home. That matching unlocks the door for "don't
   unlock the front door". Of a request that is not sent, the character says why.
2. When Home Assistant did what was asked, the outcome is **one key per action**, `core.ha.done.<action>`
   (`core.ha.done.turned_on`, `core.ha.done.list_added`, `core.ha.done.playing`), with the name, room and values as
   facts. `ha_speech` stays a fact of each. A pack with no line for the action falls back to `core.ha.done`.
3. When Home Assistant did something this does not name, the outcome is `core.ha.done.other`, with Home
   Assistant's sentence, without its full stop, as the fact `result`. A pack's line is put round it
   ("Brightness set. All in order."), so what was done is still said. This is so when Home Assistant's
   looser matching, which the recognition command does not cover, understood the request; when the
   entities changed are not the ones recognised; and for an intent with no key of its own.
4. The answer to a question is only in Home Assistant's sentence. Its outcome is
   `core.ha.query_answer.<question>` (`core.ha.query_answer.temperature`, `.weather`, `.state`, `.yes`, `.no`), with
   that sentence without its full stop as the fact `answer`, and a number from it where that is the
   whole answer. A pack's line is put round the answer. A question not named, as in point 3, is
   `core.ha.query_answer.other`. When Home Assistant does not know a device, room or floor,
   `core.ha.error.no_valid_targets` names it in the fact `unknown`.
5. The outcome stays `core.ha.done` or `core.ha.query_answer`, and the packs say Home Assistant's sentence as it
   is, when part of the action failed, or the command is missing, refused or slow.
6. An administrator's own sentences and sentence triggers keep the reply written for them.
7. The shipped characters have lines of their own for every action and question.
8. No custom Home Assistant integration is needed for this. One is still reconsidered with audio
   agents (ADR-001); the outcome keys and packs would not change.

## Consequences

### Benefits

- Commands are answered in the character's words, in v1 and without an LLM. The LLM responder (v2)
  gets the same facts.
- Administrators can write lines for each action, with the room and device in them.
- Music works the same way through any player Home Assistant can search, Music Assistant's included: the
  title that was found is a fact.

### Costs

- The recognition command is a developer tool, not a documented API, and may change in any release.
  Replies then go back to Home Assistant's words, with one warning in the log; nothing else stops.
- Home Assistant recognises each delegated sentence twice. (Amended 2026-12-29.) A request that names a
  device is recognised before it is sent, so its reply comes that much later.
- (Amended 2026-12-29.) The words that change what is wanted, and those that change nothing, are lists that
  Seneschal keeps for each language, English first.
- "Turn it off" is resolved from the conversation, which the recognition command does not see, so
  the character says Home Assistant's sentence with a line of its own round it.
- Names go into lines as they are in Home Assistant, so "the {name}" reads oddly for a device
  called "Alex's lamp".

## Alternatives Considered

### Work out the action from Home Assistant's sentence

Its sentences differ by language and version, and an administrator can change them.

### Seneschal's own sentences for lights, covers and the rest

It would repeat Home Assistant's sentence matching, exposure and area awareness, and be worse at
them.

### A custom Home Assistant integration

It could pass on the intent and the matched states of the same run. It is an extra install to keep
up to date, and would rely on Home Assistant's internal code, which changes as freely as this
command.

### Lines that fit every action

"Consider it seen to." does not say what was heard, so a wrong room or device goes unnoticed.
