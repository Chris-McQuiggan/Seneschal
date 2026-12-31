# Calls Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Passes messages between rooms, connects calls between rooms and to people, and reaches chosen people
in an emergency ([ADR-029](../adr/ADR-029-calls-over-sip.md)).

## Status

Approved. Stage 1 is built; stages 2 and 3 are not. [Calls on a display](#calls-on-a-display), which belongs to
stage 2, is approved and not built.

## Stages

Each stage is complete by itself.

| Stage | Version | What it adds                                                                             | Needs                                                                             |
| ----- | ------- | ---------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------- |
| 1     | v2      | Messages and questions between rooms; the household alert                                | Nothing more than Home Assistant                                                  |
| 2     | vx      | Two-way calls between rooms, calls to contacts, and ringing emergency contacts, over SIP | VoIP Stack, and satellites that are SIP phones; a phone line for ordinary numbers |
| 3     | vx      | Contacts reached on Matrix                                                               | A Matrix homeserver with calls, and the companion                                 |

## Manifest summary

| Field             | Value                                                                                                                                                                                                                                                                                                                                                                                                                   |
| ----------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `core.skill.calls`                                                                                                                                                                                                                                                                                                                                                                                                      |
| Kinds             | `skill`                                                                                                                                                                                                                                                                                                                                                                                                                 |
| Module API        | 0 (internal)                                                                                                                                                                                                                                                                                                                                                                                                            |
| Isolation         | `in_process`; stage 3 adds a companion for Matrix                                                                                                                                                                                                                                                                                                                                                                       |
| Resources         | Negligible in the core                                                                                                                                                                                                                                                                                                                                                                                                  |
| Tools             | `core.calls.tell` (a room, two rooms, a floor, everywhere, a person or whoever spoke last; message), `core.calls.ask` (a room, or one that is asked for; question), `core.calls.call` (nobody, in stage 1), `core.calls.alert` (help or a fire), `core.calls.cancel_alert`, `core.calls.emergency`; from stage 2 `core.calls.call` (a room or contact), `core.calls.answer`, `core.calls.decline`, `core.calls.hang_up` |
| Outcomes          | Those of the manifest, each with a line of every character's. From stage 2 also `core.calls.calling` (whom), `core.calls.incoming` (whom), `core.calls.ended`, `core.calls.error.unknown` (what was heard)                                                                                                                                                                                                              |
| Network           | None in stages 1 and 2; the homeserver in stage 3, from the companion                                                                                                                                                                                                                                                                                                                                                   |
| Home Assistant    | `assist_satellite.announce`, `assist_satellite.ask_question`, `notify.mobile_app_*` and `notify.send_message` to chosen devices; from stage 2 `voip_stack.call`, `answer`, `decline` and `hangup`                                                                                                                                                                                                                       |
| Secrets           | None in stages 1 and 2; the satellites' Matrix accounts in stage 3                                                                                                                                                                                                                                                                                                                                                      |
| Locales           | `en` in v1                                                                                                                                                                                                                                                                                                                                                                                                              |
| Runtime libraries | None beyond the core's in stages 1 and 2; stage 3's need approval                                                                                                                                                                                                                                                                                                                                                       |

## User experience

| Said                                                 | What happens                                                                                                               |
| ---------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| "Tell the kitchen dinner's ready"                    | The kitchen's satellite says who it is from, if known, and the message                                                     |
| "Tell everyone we're leaving", "announce dinner"     | The same, once in every other room                                                                                         |
| "Tell everyone upstairs to come down"                | The same, in every room of that floor                                                                                      |
| "Tell the kids to brush their teeth"                 | The character asks which room they are in, or whether to say it everywhere; there it is "brush your teeth"                 |
| "Tell them I'm coming"                               | The answer to the last message goes to the room it came from                                                               |
| "Ask the study if they want tea"                     | The study is asked, and the answer is said back in the room that asked                                                     |
| "Tell the study", "make an announcement"             | The character asks what to say                                                                                             |
| "Call the kitchen"                                   | Stage 1: the character offers to say a message there. Stage 2: the kitchen rings, and its character asks whether to answer |
| "Call Sam"                                           | Stage 1: the character says that it cannot phone anyone. Stage 2: it says that it is calling Sam, then the call starts     |
| "Isabeau, hang up", "end the call"                   | Stage 2: the call ends, for both sides                                                                                     |
| "Help, call my emergency contacts", "there's a fire" | See below                                                                                                                  |
| "Call 999"                                           | The character says at once that it cannot, and to ring from a phone                                                        |

- **Where it speaks.** In a room with several satellites, on the first that can. One that is
  listening or answering is waited for, for up to 15 seconds. The room is spoken to by the character
  who answers there, in that satellite's voice.
- **People are told by room.** Seneschal does not know who is where (ADR-007), so for "Sam", "mum" or "the
  kids" the character asks which room they are in; "I don't know" and "yes" mean everywhere. Where only one
  other room has a satellite, nobody is asked. The names are those on the **People** page. "Upstairs" is
  asked about in the same way while Home Assistant has no such floor.
- **Something for later is no message.** "Tell everyone when the pasta is done" is for a timer of that
  name ([the timers document](skill-timers.md#what-people-can-say)); with none running, nothing is said.
- **What is said back** goes to the room that last spoke there, for half an hour: "tell them", "tell her",
  "reply", "ask them". After that the character asks which room.
- **Said again.** Whoever did not catch a message says "say that again" in that room (design 6.5). A question
  is put again, up to three times, when the answer is "pardon?" or "what?".
- **The reply does not wait** for the message to be said. If it could not be, or when an answer comes,
  the character says so where it was asked for. A chat waits instead.
- **Not every satellite can be asked.** Those of Home Assistant's Wyoming integration can say a message
  but not listen for the answer; the character says so. Voice PE and Linux Voice Assistant use the
  ESPHome protocol, whose satellites say themselves whether they can.
- **Messages and questions are put as if said there:** "if they want tea" becomes "if you want tea", and "to
  brush their teeth" "brush your teeth". A question is asked in one room at a time.
- **All that follows is the message** or the question: "tell everyone that dinner is ready and to wash their
  hands". A request before it is one of its own: "turn off the lights and tell everyone that dinner is ready"
  (design 6.6).
- **Contacts** are added by the administrator: a name, other names for them, and how to reach them,
  in order. Only contacts and rooms can be called. When two match, the character asks which.
- **Answering is always someone's choice.** A room never opens its microphone to a caller by itself:
  that would let anyone listen in. The administrator can allow it for one room, such as that of
  someone who cannot reach the button; the satellite then says that a call is starting.
- **Quiet times** (design 8). A room takes no messages, questions or calls in its quiet time. The alert
  ignores them.
- **Answering by voice.** When a room is called, its character says who is calling and listens:
  "Sam is calling. Shall I answer?" "Yes", "answer" or "no" is enough, without the wake word. If
  nobody replies it keeps ringing, and "answer" or "decline" after the wake word still works.
- **Hanging up by voice.** The wake word keeps listening during a call, on the satellite as always.
  "Hang up", "end the call" or "goodbye" after it ends the call; the character says that it has.
  The other side may hear the wake word and the request. Until the wake word is heard, nothing said
  in a call reaches Seneschal.
- Everything that can be said can also be done with the satellite's button. A call also ends when
  the other side hangs up.
- **Not every satellite can do all of this by voice.** One that can answer and hang up in some way,
  such as by its button, can still be called and make calls. The panel warns the administrator, on
  the satellite and where calls are set up, which of the two needs the button. When it is called,
  its character says to press the button instead of offering what it cannot hear. One with no way to
  answer or no way to hang up is not offered for calls.
- **Only hang-up is heard in a call.** Any other request after the wake word waits: the character
  says to hang up first. Replies are not played into the call. Timers still ring.

## Calls on a display

A display client ([ADR-009](../adr/ADR-009-display-clients-and-surface-api.md)) in the room of a satellite that can
make calls may show them and give people something to touch. It is a remote control for the satellite: the sound
stays between the satellite and the exchange, and no display gets any of it.

- **What it is told,** when it declares that it shows calls: who can be called from there; the call at its own
  satellite or, without one of its own, at a satellite in its room; and when that changes. A call has whom it is with,
  whether they called, whether it is ringing, connecting or connected, since when, what is muted, and what can be done
  now. When it ends, it has why: hung up, declined, busy, not answered, or failed.
- **What it can ask for:** to call one of those it was told of, to answer, to decline, to end the call, and to mute or
  unmute the microphone or the speaker.
- **Names and no numbers.** Each room and contact has its name, whether it is a room or a person, and an ID that means
  nothing elsewhere. A number or address never leaves the core for a display.
- **The same rules as by voice.** Only rooms and contacts can be called, quiet times hold, and a call at a room rings
  there until somebody answers. A touch needs no known person, as anyone in the room could press the satellite's
  button.
- **Muting is the satellite's.** Where Home Assistant has a switch or a volume of that satellite that does it, the
  display may use it, and what was muted for a call is unmuted when it ends. Where it has none, the display is told that it
  cannot be muted.
- **The administrator decides for each display** whether it shows calls, and for each contact whether a display may
  list them. Both are on. The emergency contacts are not marked as such, and no display can start an emergency.
- **A missed call** is told once to each display that shows calls in that room, with whom and when, so that a display can
  keep it for people who come back from a holiday. The core keeps it for as long as the administrator chooses, 30 days
  by default, also over a restart, and tells a display that was away when it is back. One that was called back or put
  away on one display goes from the others.

## Emergencies

"Help, call my emergency contacts", "call for help", "I've fallen", "she's not breathing" and the
administrator's own phrases for it, which are given the meaning "call for help" on the **Phrases** page:

1. The character says to ring the emergency services from a phone if anyone is in danger, and that it
   is alerting the household.
2. Ten seconds after it has said so, every other satellite says that help is needed, in which room, and for
   whom if that is known. The chosen devices get a critical notification.
3. From stage 2, the emergency contacts are rung in order. Each hears which house and room it is from,
   and presses a key to say they have understood. Voicemail does not press a key, so the next is
   rung.
4. The character says who has confirmed and who has not, and goes on until someone does or everyone
   has been tried twice.

- **"Help me", "I need help" and "I've hurt myself" are asked about first:** "Shall I fetch someone?" "Yes", or
  asking for help again, means it. "Help", "can you help me?" and "help me with my homework" ask for something
  else.
- **"There's a fire"** does the same with other words: the character says to get everyone out and to ring the
  fire service from outside, and so does every other satellite, with the place if it was named.
- "Cancel", "no" or "I'm fine" within those ten seconds stops it, without the wake word, where help was asked
  for; "false alarm" does from anywhere. After that "false alarm" tells everyone who was alerted, for an hour.
  "Sorry?" and "pardon?" stop nothing: the character says it again.
- "Yes", "hurry" or asking again sends it at once.
- It comes before anything else in the same sentence ("turn on the lights and call for help"), and so does the
  "yes" of "yes, and turn on the lights".
- The character then says that the household has been told, and names any room or device that could
  not be.
- A satellite that is busy with something else is interrupted for it.
- With nobody to tell, or without Home Assistant, the character says at once to ring from a phone.
- It needs no known person, and a character's list of allowed skills never blocks it.
- **It is no alarm system.** It needs power, the network and speech recognition, and calls outside
  need the internet. The panel says so where it is set up, and can send each device a test; from
  stage 2 it can also ring one contact.
- A contact's outside number of three digits or fewer is refused, so that none is an emergency
  number.

## Configuration

Required: nothing for messages between rooms.

Optional:

- Contacts: name, other names, and SIP address, phone number or Matrix ID, in order.
- The devices to notify. From stage 2, the emergency contacts, in order.
- Which phone each satellite is (stage 2), found from Home Assistant's device where possible.
- For each room: quiet times, which are the core's, and whether calls may be answered by themselves (off).
- For each display, whether it shows calls (on), and for each contact, whether displays list them (on).
- How long missed calls are kept (30 days), beside the other times on how long things are kept.

## Integration

- [Assist satellite actions](https://www.home-assistant.io/integrations/assist_satellite/) for
  messages and questions.
- [VoIP Stack](https://github.com/n-IA-hane/esphome-intercom) for calls. It lists phone lines
  from any SIP provider as its trunks.
- A Linux satellite needs a SIP program that shares the microphone and speaker with the voice
  assistant.

**To be tried before stage 2 is built,** as its behaviour is known only from its documents:

- `voip_stack.call`, `answer` and `hangup` from a user who is not an administrator.
- A message with a key press to confirm, started by such a user. VoIP Stack says calls from an
  automation need an administrator, so this may need a script in Home Assistant.
- A call between an ESPHome satellite and a Linux one, with echo cancellation, and the wake word
  afterwards.
- The Voice PE. Its experimental profile in VoIP Stack
  [pauses the wake word during a call](https://github.com/n-IA-hane/esphome-intercom/tree/main/yamls/experimental/home-assistant-voice-pe),
  so it is hung up with its button, with the warning, until that changes. The full profiles for other boards keep it on in
  calls without video.
- Answering by voice while a satellite rings, and the wake word and "hang up" during a call, with
  the other side talking. What each kind of
  satellite can do decides its warning.

- What `voip_stack`'s sensor of each phone tells a user who is not an administrator: its state, the name of the other side
  and why a call ended.
- Muting a satellite in a call. VoIP Stack documents no action for it, so it depends on what each satellite offers.

**To be tried before stage 3:** a program that joins a Matrix call, encrypted included, and rings the
person's app.

## Privacy

- Call audio never reaches Seneschal, except what follows the wake word, as for any request.
- The alert's notification says the room and the character asked, and passes through the servers of the
  phone's maker. It does not say who asked.
- Contacts are encrypted, and left out of logs, telemetry and settings exports.
- A message or question is spoken, kept in memory for five minutes where it was said so that it can be said
  again, and dropped; only from which room the last one came is kept for half an hour. Traces say that a call
  was made and how it ended, not to whom.
- A display is told the names of those it may call and of who is calling, which anyone who passes it can read.
- A missed call is kept with whom it was from, in which room and when, encrypted like the contacts, for the time that the
  administrator chose. It is in no log or settings export.
- A phone line's provider knows whom it calls, as with any phone.

## Health and fallback

Calls appear on the Overview page only once they are set up. In stage 1 that means that a device chosen
for the alert, and no longer in Home Assistant, degrades it.

| Health     | Examples                                                                              | Behaviour and fallback                                                                 |
| ---------- | ------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| `degraded` | The exchange or a phone line is not available; an emergency contact cannot be reached | Messages between rooms still work; the character says a call could not be made         |
| `down`     | Home Assistant is unreachable                                                         | The character says so. An emergency request still gets the advice to ring from a phone |

## Future work

- A question for everyone, whose answers come back together.
- Telling a person where they are without asking, once something says who is where.
- Video on a display client, which the client must declare (a Skyhold proposal).
- Taking a message when nobody answers.

## Definition of done

Stage 1:

- [x] A message and a question reach one room, and a message reaches a floor or all; the answer comes back.
- [x] A message for a person is said where they are, once somebody has said which room that is.
- [x] A message is answered from the room it was said in, and can be said there again.
- [x] The alert reaches every satellite and chosen device, can be cancelled, and works for anyone. Words that
      may ask for something else are asked about first.
- [x] "Call 999", and the same for other countries' numbers, gets the advice and nothing else.
- [ ] Heard on real satellites, and on a silenced phone.

Stage 2:

- [ ] The trials above are done, with their results in the qualification documents.
- [ ] A call is answered, declined and hung up by voice alone, on a satellite that can.
- [ ] A satellite that needs its button for either can be called, and the panel warns of it. One with
      no way to do either is not offered.
- [ ] Nothing said in a call reaches Seneschal, except after the wake word.
- [ ] Two satellites talk both ways, and a contact is called and hangs up.
- [ ] A number that is not a contact's is never dialled, however it is said.
- [ ] No room answers by itself unless it is allowed to.
- [ ] Emergency contacts are rung until one confirms; voicemail does not count.

On a display:

- [ ] A call is shown, answered, declined, muted and ended there, and one that ended elsewhere is gone at once.
- [ ] Nobody but those it was told of can be called from it, and no number is sent to it.
- [ ] A display outside the room is told nothing of a call.
- [ ] A call missed while the display was off, or over a restart, is told once it is back, and is gone after the time that
      was chosen.

Stage 3:

- [ ] A contact's Matrix app rings, and they talk with the satellite, in an encrypted room.
