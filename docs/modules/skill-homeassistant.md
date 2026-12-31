# Home Assistant Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Lets characters control and ask about the home: by handing unmatched requests to Home
Assistant's own agent and rewording its answer, and by a few direct tools other skills need
(design 9.1, [the HA document](../integrations/home-assistant.md)).

## Status

Approved

## Manifest summary

| Field             | Value                                                                                                                                                                                                                                                                                                                                                  |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| ID                | `core.skill.homeassistant`                                                                                                                                                                                                                                                                                                                             |
| Kinds             | `skill`                                                                                                                                                                                                                                                                                                                                                |
| Module API        | 0 (internal)                                                                                                                                                                                                                                                                                                                                           |
| Isolation         | `in_process`                                                                                                                                                                                                                                                                                                                                           |
| Resources         | Negligible                                                                                                                                                                                                                                                                                                                                             |
| Tools             | `core.ha.delegate` (text, used by the router), `core.ha.call_service` (domain, action, target, data), `core.ha.state` (entity), `core.ha.announce` (room or satellite, text)                                                                                                                                                                           |
| Outcomes          | `core.ha.done`, `core.ha.done.<action>`, `core.ha.query_answer`, `core.ha.query_answer.<question>`, `core.ha.partly_done`, `core.ha.no_match`, `core.ha.no_match.<reason>`, `core.ha.left_alone`, `core.ha.error.<code>`, `core.ha.denied`, `core.ha.unavailable`; those of a request that Home Assistant answered carry its own speech as `ha_speech` |
| Network           | `{ "setting": "url" }`, the Home Assistant instance                                                                                                                                                                                                                                                                                                    |
| Home Assistant    | `conversation/process`; `conversation/agent/homeassistant/debug`; actions in its declared domains; `assist_satellite.announce`; state reads                                                                                                                                                                                                            |
| Secrets           | `ha_token`                                                                                                                                                                                                                                                                                                                                             |
| Locales           | Any Home Assistant supports                                                                                                                                                                                                                                                                                                                            |
| Runtime libraries | None beyond the core's (`aiohttp`)                                                                                                                                                                                                                                                                                                                     |

## User experience

- "Turn on the kitchen lights", "is the back door open?" and anything else Home Assistant's own
  agent understands work, answered in the character's words. So do requests that Home Assistant has
  other words for ("turn off the lights in half an hour", "did I leave the garage door open?"), with words
  in them that change nothing ("right now", "again"), and several in one: "lock the front door and turn
  off the kitchen and hall lights".
- What Home Assistant could misread is not left to it. "Don't unlock the front door", "turn on the lights
  at seven" and "turn off the lights except the hall" do nothing, and the character says why: that it
  leaves things as they are, that a time of day needs an automation, or that it cannot leave any out.
- A thing that is not in the home is named: "I can't place disco ball". What was asked for beside it is done,
  and the character says both.
- "Dim the lights", "a bit warmer" and "turn it off again" are for [`core.skill.devices`](skill-devices.md). A value that
  is named, such as 50 percent, stays with Home Assistant.
- "Add milk to the shopping list" is for [`core.skill.lists`](skill-lists.md). With that off, it works with Home
  Assistant's own shopping list, or else with a to-do list whose name says that it is for shopping or groceries. With
  neither, the character names the lists there are.
- The administrator edits what direct tools may control in the module's settings on the
  **Skills** page, with a warning while the list allows a domain denied by default.

## Configuration

Required:

- `url`: Home Assistant's address.
- `ha_token` (secret): the non-admin user's long-lived access token.

Optional:

- `delegate`: hand unmatched requests to Home Assistant; default on.
- `control`: what direct tools may control, as patterns in any order. `light.*` is every light,
  `light.kitchen` is one, and `*` is everything; `!` in front denies, and always wins. What no
  pattern allows is denied, so an empty list denies everything. Default `*`, `!lock.*`,
  `!alarm_control_panel.*`, `!cover.*`, `!valve.*`, `!script.*`: a starting point the administrator can change
  either way. It does not limit delegated requests, which follow Home Assistant's list of exposed
  entities.

## Integration

[Home Assistant WebSocket API](https://developers.home-assistant.io/docs/api/websocket).

- **Delegation** sends `conversation/process` with `agent_id: conversation.home_assistant`, the
  text, the language, the request's `device_id` and `satellite_id`, and a conversation ID of
  Seneschal's own (not a ULID, which HA would replace), kept per character endpoint and pipeline
  conversation ID for as long as HA keeps that conversation. Home Assistant lets only the user
  who started a conversation continue it, so the pipeline's own conversation ID is not reused.
  Keeping the ID lets HA resolve "it" and "that" to earlier requests' devices; HA's own agent
  never asks for a follow-up (spike S2). The response becomes an outcome:
  `action_done` → `core.ha.done` with the targets; `query_answer` → `core.ha.query_answer`; `error` →
  `core.ha.error.<code>` (for example `no_intent_match` → `core.ha.no_match`). HA's speech is always kept as
  `ha_speech`, so a pack can reword it or say it as it is.
- **What could be misread.** Where none of its sentences fits a request in English, Home Assistant tries a
  looser matcher, which passes over a few words that it does not know, acts on the rest and does not say
  so: it unlocks the door for "don't unlock the front door". So a request is sent at once only when there
  is nothing in it to pass over: one thing, in words that Home Assistant makes proper sense of and those in
  the names of its rooms and floors. Any other is recognised first, which runs nothing. Then:
  - It is sent when one of Home Assistant's sentences covers every word of it, or an administrator wrote
    the sentence. It is tried as it was said, without the words that change nothing or the character's name,
    in words that Home Assistant has, and by what else a thing may go by ("light" for "lamp"). `asking.json`
    has these for each language.
  - Several requests in one, up to six, are sent one after the other, each with what it leaves to the
    others to say. When one of them is nothing that Home Assistant does, none is sent. What is set apart but
    says nothing alone belongs to the one after it: "in half an hour, turn off the fan", "don't, open the
    door". What follows a question about somebody is more of it: "did you turn off the lights and unlock the
    door?" unlocks nothing. A "no" at the end takes all of it back.
  - A sentence may have requests for other skills too (design 6.6). The core then asks which parts are one to
    Home Assistant as they stand (`Separating`), such as "turn off the hall lights", and not only what one is
    about, such as "the hall lights". Those that stand side by side come here together, each after the "can I"
    that it was said with.
  - What none of its sentences covers is left to the looser matcher only when each word is known, or is in
    the name of something in the home. A word much like one in a name counts, since names are often misheard,
    but not where a door or a lock is concerned, and only like a room or a floor where the weather or how warm it
    is somewhere is asked: Brighton is not the brightness of a lamp. There is also only one thing to do, and it comes first:
    "show me how to open the garage door", "cancel open the door" and "the kids want to open the door" are
    not sent. Neither is a number of nothing, "set it to nine", which would be taken for the volume,
    nor a question about the humidity, a battery or the like of something: without a sensor of that name, the
    answer would be whether the kitchen's speaker plays.
  - A question is not left for later: "what's the time in half an hour" would be answered then, to nobody.
  - Anything else is not sent, and the outcome says why: `core.ha.no_match.later`, `.rule`, `.except`, `.amount`,
    `.several`, `.reminder`, `.question` or `.now_only`, `core.ha.left_alone`, `core.ha.error.no_valid_targets` with what
    it does not know as `unknown`, or plain `core.ha.no_match`. The router takes each reason below `core.ha.no_match` for
    "not understood", so that small talk may still answer.
  - "Can I", "may we" and the like are politeness before most requests, but a question where a door or a
    lock is concerned, whatever is said before them: "excuse me, can I open the garage door?" is not sent.
  - What a request is to do after a while is held to the same, because Home Assistant tries it as a request of
    its own when the time comes.
  - Should Home Assistant not say what it recognises, what is held back is a request whose words change
    what is wanted, and one about a door or a lock with a word that is not known.
  - In a language that `asking.json` does not have, a request is sent as it was said: Home Assistant's looser
    matcher knows English alone.
- **Partly done.** When some of the things in a request were done and one could not be, the outcome is
  `core.ha.partly_done`, with Home Assistant's words for what was as `result`, and `unknown` or `name` for what was
  not. It is never tried again, with or without the character's name, or part of it would happen twice.
- **The panel's checks** on the **Phrases** page ask this module what would come of a request (`Rehearsing`),
  so they show the words that Home Assistant is asked in, what it makes of them, or why it is not asked.
- **In its own words.** A request that another skill understood but passed on is put in a sentence that
  Home Assistant has, for the few that need it (`Rewording`). As they were said, it would not know "carry
  on", would take "volume five" for 5 percent, and would skip a track for "next step", because where
  none of its sentences fits it tries a looser matcher. `words.json` lists, for each language and tool,
  the sentences to try in turn, each for a call with just the arguments it names. One that Home Assistant
  has no word for is named without being said, as in `resume{kind:.0}`. For a tool listed with
  none, such as a recipe's next step, Home Assistant is not asked; a tool that is not listed keeps what was
  said. "Turn it off" is asked as it was said first, since it may be for the light that was just turned on.
  Home Assistant can mute only the room it is asked in: another room's volume is set to 0 percent instead,
  and to 30 to unmute it.
  A sentence that an administrator wrote in Home Assistant, or gave an automation, is sent as it was
  said instead. The core looks for one (`OwnSentences`) before a tool that has Home Assistant's agent do its
  work, too, such as those for timers; it counts also without politeness around it.
- **What was understood** ([ADR-026](../adr/ADR-026-wording-home-assistant-results.md)):
  `conversation/agent/homeassistant/debug` is asked about the same text. It runs nothing. A
  satellite's request is sent at the same time; a typed one just after, because Home Assistant can
  mix up the two. When the action was done and is certain, the outcome is `core.ha.done.<action>`, with
  what was said as facts: `name`, `room`, `floor`, `domain`, and values such as `brightness`,
  `item` or `media`. The Responses page lists every action and its facts. The reply waits up to
  0.3 s longer than the request for it, and otherwise is `core.ha.done`. What Home Assistant did
  without naming it is `core.ha.done.other`, with its sentence as `result`. A question's outcome is
  `core.ha.query_answer.<question>` in the same way, with HA's sentence as `answer` for a line to go
  round ("{answer}. I checked on my last round."), and `core.ha.query_answer.other` when it is not
  named. When HA does not know a device, room or floor, `core.ha.error.no_valid_targets` has it as
  `unknown`; when there is nothing of a kind in a room, it has the `kind` and the `room` or `floor`. A device
  that is not exposed to Assist is `core.ha.error.not_exposed`, one of several by that name
  `core.ha.error.several`, a request that several would do when none was named ("play some jazz", with a speaker
  in every room, or "speak louder" when none of the room's plays) `core.ha.error.which_one`, and music that is not found `core.ha.error.nothing_found`. A request for later is
  `core.ha.done.later`, with the `duration` and the `command`. Home Assistant has no way to take such a
  request back, so "cancel that" or "undo that" after it is `core.ha.error.on_its_way`: it will still be done.
- **The shopping list.** Home Assistant's sentences for "the shopping list" are for its Shopping List
  integration, and give an error where that is not set up. The item then goes to the first to-do list by
  name that has a word for it in its name (`shopping` in `asking.json`); without one the outcome is
  `core.ha.error.no_list`, with the `lists` there are.
- **Music** needs nothing of its own. "Play ... in the kitchen" is Home Assistant's
  `HassMediaSearchAndPlay`, which works with any player that can search, Music Assistant's included;
  `media` is the title it found. Pausing, skipping and the volume work the same way.
  [`core.skill.music_assistant`](skill-music-assistant.md) adds what those commands do not cover, and
  answers "play" itself in rooms where they could not choose a player.
- **What people ask last.** After music, its volume and "never mind" the outcome `ends`, so the satellite does
  not listen for more (design 6.5).
- **A slow answer**, such as a search of a music service, gives `core.ha.error.timeout` after 10 seconds.
  Home Assistant carries on, so the lines say that it may still happen.
- **Direct tools** check `control` before calling an action, and return `core.ha.denied` when it allows
  nothing asked for. An entity named on its own must be allowed. A room, floor, label, device or
  `group.*` entity is resolved to its entities with `extract_from_target`; those denied are left
  out, and the action names the rest. An action with no target, such as `notify.send`, is matched
  by its own name, as is one that works on another integration's entities.
- Two things `control` cannot see into: an entity that combines others, such as a light group made
  as one `light.*` entity, controls all its members; and a script or scene does all it was written
  to do. Deny those entities themselves; scripts are denied by default.

## Privacy

Request text and the device go to Home Assistant, on the LAN. Nothing is stored beyond traces.

## Health and fallback

| Health     | Examples                                  | Behaviour and fallback                                              |
| ---------- | ----------------------------------------- | ------------------------------------------------------------------- |
| `degraded` | Reconnecting to Home Assistant            | Requests wait briefly, then get `core.ha.unavailable`               |
| `down`     | Token refused; Home Assistant unreachable | `core.ha.unavailable`; the character says the house isn't answering |

## Future work

- Resolving "turn it off" to the action and device, for a reply in the character's words.

## Definition of done

- [ ] Delegated requests carry the device and satellite, and HA's area awareness applies (tested
      against a Home Assistant container).
- [ ] Each HA response type maps to its outcome, with `ha_speech` kept.
- [ ] A built-in command that was done gives its own action's outcome; anything uncertain keeps
      HA's sentence.
- [ ] A later request that refers back ("turn it off") completes under Seneschal's own
      conversation ID, and a ULID is never used as that ID (spike S2).
- [x] What Home Assistant could misread does nothing: a request not to do something, for a time of day, with
      a condition or an exception, what somebody else is to do, and a question (tested with its own English
      sentences, and against a Home Assistant container). Each way of putting a request in `asking.json` is
      one of its sentences.
- [x] A request that names the character, or that was partly done, is carried out once.
- [x] What is playing and how loud reaches a speaker however it was said, unless an administrator's own
      sentence in Home Assistant takes it (tested against a Home Assistant container). Each sentence in
      `words.json` is one that Home Assistant has.
- [x] Direct tools control only what `control` allows, and what is denied is left out of a room,
      floor, label, device or `group.*` entity.
- [x] The token never appears in logs or traces.
