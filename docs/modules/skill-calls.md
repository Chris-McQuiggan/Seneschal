# Calls Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Passes messages between rooms, connects calls between rooms and to people, and reaches chosen people
in an emergency ([ADR-029](../adr/ADR-029-calls-over-sip.md)).

## Status

Approved

## Stages

Each stage is complete by itself.

| Stage | Version | What it adds                                                                             | Needs                                                                             |
| ----- | ------- | ---------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------- |
| 1     | v2      | Messages and questions between rooms; the household alert                                | Nothing more than Home Assistant                                                  |
| 2     | vx      | Two-way calls between rooms, calls to contacts, and ringing emergency contacts, over SIP | VoIP Stack, and satellites that are SIP phones; a phone line for ordinary numbers |
| 3     | vx      | Contacts reached on Matrix                                                               | A Matrix homeserver with calls, and the companion                                 |

## Manifest summary

| Field             | Value                                                                                                                                                                                                                                                                                                             |
| ----------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `skill.calls`                                                                                                                                                                                                                                                                                                     |
| Kinds             | `skill`                                                                                                                                                                                                                                                                                                           |
| Module API        | 0 (internal)                                                                                                                                                                                                                                                                                                      |
| Isolation         | `in_process`; stage 3 adds a companion for Matrix                                                                                                                                                                                                                                                                 |
| Resources         | Negligible in the core                                                                                                                                                                                                                                                                                            |
| Tools             | `calls.tell` (room or everywhere, message), `calls.ask` (room, question), `calls.alert`; from stage 2 `calls.call` (a room or contact), `calls.answer`, `calls.decline`, `calls.hang_up`                                                                                                                          |
| Outcomes          | `calls.told` (where); `calls.asked` (room, answer); `calls.no_answer` (whom); `calls.calling` (whom); `calls.incoming` (whom); `calls.ended`; `calls.alerted` (who answered, who did not); `calls.error.unknown` (what was heard); `calls.error.busy` (whom); `calls.error.unavailable`; `calls.emergency_number` |
| Network           | None in stages 1 and 2; the homeserver in stage 3, from the companion                                                                                                                                                                                                                                             |
| Home Assistant    | `assist_satellite.announce`, `assist_satellite.ask_question`, a notification to chosen devices; from stage 2 `voip_stack.call`, `answer`, `decline` and `hangup`                                                                                                                                                  |
| Secrets           | None in stages 1 and 2; the satellites' Matrix accounts in stage 3                                                                                                                                                                                                                                                |
| Locales           | `en` in v1                                                                                                                                                                                                                                                                                                        |
| Runtime libraries | None beyond the core's in stages 1 and 2; stage 3's need approval                                                                                                                                                                                                                                                 |

## User experience

| Said                               | What happens                                                           |
| ---------------------------------- | ---------------------------------------------------------------------- |
| "Tell the kitchen dinner's ready"  | The kitchen's satellite says who it is from, if known, and the message |
| "Tell everyone we're leaving"      | The same, on every satellite                                           |
| "Ask the study if they want tea"   | The study is asked, and the answer is said back in the room that asked |
| "Call the kitchen"                 | The kitchen rings, and its character asks whether to answer            |
| "Call Sam"                         | The character says it is calling Sam, then the call starts             |
| "Isabeau, hang up", "end the call" | The call ends, for both sides                                          |
| "Help, call my emergency contacts" | See below                                                              |
| "Call 999"                         | The character says at once that it cannot, and to ring from a phone    |

- **Contacts** are added by the administrator: a name, other names for them, and how to reach them,
  in order. Only contacts and rooms can be called. When two match, the character asks which.
- **A room is called, not a person's whereabouts.** Seneschal does not know who is where (ADR-007).
- **Answering is always someone's choice.** A room never opens its microphone to a caller by itself:
  that would let anyone listen in. The administrator can allow it for one room, such as that of
  someone who cannot reach the button; the satellite then says that a call is starting.
- **Quiet times.** A room can refuse messages and calls between set times. The alert ignores them.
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

## Emergencies

"Help, call my emergency contacts" and the administrator's own phrases for it:

1. The character says to ring the emergency services from a phone if anyone is in danger, and that it
   is alerting the household.
2. Every satellite says that help is needed, and in which room. The chosen devices get a critical
   notification.
3. From stage 2, the emergency contacts are rung in order. Each hears which house and room it is from,
   and presses a key to say they have understood. Voicemail does not press a key, so the next is
   rung.
4. The character says who has confirmed and who has not, and goes on until someone does or everyone
   has been tried twice.

- "Cancel" within ten seconds stops it. After that "false alarm" tells everyone who was alerted.
- It needs no known person, and a character's list of allowed skills never blocks it.
- **It is no alarm system.** It needs power, the network and speech recognition, and calls outside
  need the internet. The panel says so where it is set up, and has a test that rings one contact.
- A contact's outside number of three digits or fewer is refused, so that none is an emergency
  number.

## Configuration

Required: nothing for messages between rooms.

Optional:

- Contacts: name, other names, and SIP address, phone number or Matrix ID, in order.
- Emergency contacts, in order, the devices to notify, and the phrases.
- Which phone each satellite is (stage 2), found from Home Assistant's device where possible.
- For each room: quiet times, and whether calls may be answered by themselves (off).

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

**To be tried before stage 3:** a program that joins a Matrix call, encrypted included, and rings the
person's app.

## Privacy

- Call audio never reaches Seneschal, except what follows the wake word, as for any request.
- Contacts are encrypted, and left out of logs, telemetry and settings exports.
- A message or question is spoken and dropped. Traces say that a call was made and how it ended, not
  to whom.
- A phone line's provider knows whom it calls, as with any phone.

## Health and fallback

Calls appear on the Health page only once they are set up.

| Health     | Examples                                                                              | Behaviour and fallback                                                                 |
| ---------- | ------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| `degraded` | The exchange or a phone line is not available; an emergency contact cannot be reached | Messages between rooms still work; the character says a call could not be made         |
| `down`     | Home Assistant is unreachable                                                         | The character says so. An emergency request still gets the advice to ring from a phone |

## Future work

- Video on a display client, which the client must declare (a Skyhold proposal).
- Taking a message when nobody answers.

## Definition of done

Stage 1:

- [ ] A message and a question reach one room, and a message reaches all; the answer comes back.
- [ ] The alert reaches every satellite and chosen device, can be cancelled, and works for anyone.
- [ ] "Call 999", and the same for other countries' numbers, gets the advice and nothing else.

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

Stage 3:

- [ ] A contact's Matrix app rings, and they talk with the satellite, in an encrypted room.
