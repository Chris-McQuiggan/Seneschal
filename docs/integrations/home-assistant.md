# Home Assistant

How Seneschal and Home Assistant meet: what Home Assistant calls, what Seneschal calls, and the
permissions each needs. The design ([sections 3, 5.3, 9.1 and 10.1](../seneschal.md)) and
[ADR-001](../adr/ADR-001-home-assistant-assist-backbone.md) give the reasons. Every Home Assistant
behaviour the design relies on is listed under
[Facts the design relies on](#facts-the-design-relies-on), with what it was checked against; other
documents link here rather than restate them. Home Assistant changes monthly: recheck a fact against
current source or documentation before building on it.

## Requirements

- Home Assistant **2027.1 or later**, so that every kind of satellite has a timer list
  ([Timers](#timers)).
- A dedicated **non-administrator** Home Assistant user for Seneschal, with a long-lived access
  token, which Seneschal keeps encrypted in its database.
- Entities Seneschal should control through Home Assistant's own agent **exposed to Assist**.
- No custom integration: Home Assistant's built-in Wyoming integration is enough in v1.

## Home Assistant → Seneschal

Each character has a **character endpoint**: a Wyoming service on its own port, announced on the
LAN as "Seneschal – <name>". Home Assistant's Wyoming integration discovers it; an HA
administrator confirms it once; it then provides three entities. The Home Assistant app (v2)
cannot announce more than one endpoint through the Supervisor's discovery (spike S12), so
**Set up in Home Assistant** adds its characters' entries through the administrator sign-in
([ADR-020](../adr/ADR-020-packaging.md)). HA titles the entry with the name of the endpoint's
speech-to-text program, so that program carries the "Seneschal – <name>" name. Each request
arrives on a connection of its own: speech-to-text, then the conversation a few milliseconds
after the transcript, then text-to-speech. From 2027.1, HA also asks each endpoint to describe
itself every 30 seconds, on a separate connection.

| Entity             | What Home Assistant sends                                                                                        | What Seneschal returns                                                                                                                       |
| ------------------ | ---------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| Speech-to-text     | `transcribe` with the language, then the audio (16 kHz, 16-bit mono). No device or conversation context.         | `transcript`                                                                                                                                 |
| Conversation agent | `transcript` with the text, the language and a context holding `conversation_id`, `device_id` and `satellite_id` | `handled` (text, `continue_conversation`) or `not-handled`. HA ignores a conversation ID in the reply's context, and its `acknowledge` field |
| Text-to-speech     | `synthesize` with the text and the voice name. No context.                                                       | Audio from an upstream TTS server in the character's voice (the speech cache in vx)                                                          |

Character endpoints accept connections only from the configured Home Assistant hosts
([ADR-012](../adr/ADR-012-security-model.md)). They declare no streaming in v1.

## Pipelines

One Assist pipeline per character:

| Setting                          | Value                                                    |
| -------------------------------- | -------------------------------------------------------- |
| Speech-to-text                   | The character endpoint's speech-to-text entity           |
| Conversation agent               | The character endpoint's conversation entity             |
| Text-to-speech                   | The character endpoint's text-to-speech entity and voice |
| Prefer handling commands locally | Off; required                                            |

Creating and updating pipelines needs an HA administrator. Seneschal's **Set up in Home Assistant**
asks an HA administrator to sign in once through Home Assistant's own sign-in, does it, and revokes
and discards the token (spike S8). The panel also gives the steps to do it by hand. Seneschal never
deletes a pipeline it did not create.

**Prefer handling commands locally** must be off; Seneschal's setup creates pipelines that way.
If it is switched on, Home Assistant answers the commands its own sentences match before the
character's agent is called, in HA's words, and Seneschal has no person, trace or asking back for
those requests. HA's short acknowledgement chime, played instead of speech when every target is in
the satellite's area, is used only when HA's own agent handled the request, so a character's
pipeline never plays it. The core reads each character's pipeline (a non-admin user may: spike
S14) and also watches for transcripts that do not come back as conversation requests, and reports
a character with the setting on as misconfigured (design 5.3).

## Seneschal → Home Assistant

Over the WebSocket API, as the non-admin user unless marked otherwise.

| Purpose                                                         | Home Assistant API                                                                           | Admin? | Status                                                   |
| --------------------------------------------------------------- | -------------------------------------------------------------------------------------------- | ------ | -------------------------------------------------------- |
| Rooms: devices, areas, floors                                   | Registry list commands and their update events                                               | No     | Checked (S11)                                            |
| Delegation to HA's own agent                                    | `conversation/process` with `agent_id`, `text`, `language`, `device_id`, `satellite_id`      | No     | Checked (S2, S11)                                        |
| A satellite's timer list and wake words                         | `assist_satellite/get_configuration`                                                         | No     | Checked                                                  |
| Reading timer lists                                             | `timer_list/item/subscribe`, `timer_list/item/list` (read permission)                        | No     | Checked                                                  |
| Starting a timer in another room                                | Action `timer_list.create_timer` (control permission)                                        | No     | Checked (S11)                                            |
| Assigning wake words and characters                             | Action `select.select_option` on the satellite's wake word and assistant selects             | No     | Checked with Linux Voice Assistant; S3 on hardware       |
| Clearing HA's TTS cache                                         | Action `tts.clear_cache`, after a character's voice changes                                  | No     | Checked (S2)                                             |
| Assistant state for displays                                    | `subscribe_entities` with `include: {domains: [assist_satellite]}`                           | No     | Checked                                                  |
| Time zone; home latitude for the world's seasons (ADR-025 6)    | `get_config` (`time_zone`, `latitude`)                                                       | No     | Time zone checked; latitude not yet                      |
| The world's holidays (ADR-025 point 5)                          | Action `calendar.get_events` with `return_response`, once a day                              | No     | Checked with the Holiday integration                     |
| Announcements (v2 multi-room ringing)                           | Action `assist_satellite.announce`                                                           | No     | —                                                        |
| Direct tools                                                    | Actions in the module's declared domains, within the allowlist and deny list                 | No     | —                                                        |
| Creating and updating pipelines                                 | `assist_pipeline/pipeline/create`, `update`                                                  | Yes    | One-time sign-in only                                    |
| Removing a deleted character's pipeline                         | `assist_pipeline/pipeline/delete`, only a pipeline Seneschal made                            | Yes    | One-time sign-in, confirmed by the administrator         |
| Renaming a character's entities                                 | REST `POST /api/config/config_entries/entry/{id}/reload`                                     | Yes    | One-time sign-in only; checked with the 2027.1 dev image |
| Removing a deleted character's Wyoming entry                    | REST `DELETE /api/config/config_entries/entry/{id}`                                          | Yes    | One-time sign-in, confirmed by the administrator         |
| Adding a character's Wyoming entry                              | `config_entries/get`, `config_entries/flow/progress`; REST `/api/config/config_entries/flow` | Yes    | One-time sign-in only; checked with the 2027.1 dev image |
| Entity states (`ha.state`; the world's weather bridge, ADR-025) | `get_states`                                                                                 | No     | Used by `ha.state`; the weather bridge not yet built     |
| Reading pipelines (the local-handling check)                    | `assist_pipeline/pipeline/list`, `get`                                                       | No     | Checked (S14)                                            |
| Restarting HA for new wake words (v2)                           | Actions `homeassistant.check_config`, then `homeassistant.restart`                           | Yes    | Sign-in per restart, confirmed by the administrator      |
| Wake-word files (v2)                                            | Home Assistant's `custom_wake_words/` folder; ESPHome Device Builder's folder                | Files  | Home Assistant app (v2) only                             |

Home Assistant's `assist_satellite/set_wake_words` command needs an administrator, so Seneschal
uses the satellite's select entities instead. After setting them it reads the satellite's
configuration back and sets them again if HA and the satellite disagree (seen once with Linux
Voice Assistant, right after pairing).

Delegation uses a conversation ID of Seneschal's own for each conversation, because only the user
who started a conversation may continue it (design 9.1). The ID must not be a ULID: HA replaces a
ULID it does not know with a new one, and keeps any other string. HA's own agent never asks for a
follow-up; keeping the ID lets a later request refer back ("turn it off") to the devices of an
earlier one.

The administrator sign-in for **Set up in Home Assistant** uses the panel's own address as the
sign-in client, with the return address on the same scheme, host and port. Home Assistant accepts
a host name or a private (RFC 1918), loopback or link-local address there, and refuses a public
address. Revoking the refresh token (`/auth/revoke`) ends the access token at once.

Home Assistant does not restrict a non-admin user to some entities. Seneschal's own limits apply
(design 13): delegated requests reach only entities exposed to Assist, and direct tools are
limited by each module's declared domains, the administrator's allowlist and the default deny
list.

As a Home Assistant app (v2), Seneschal does not use the Supervisor's Home Assistant API access
(`homeassistant_api`), which acts as an administrator; it connects as the same non-admin user.

## Timers

Timers live in Home Assistant's timer lists ([ADR-008](../adr/ADR-008-timers-in-home-assistant.md)).

- ESPHome-protocol satellites (Voice PE, other ESPHome devices, Linux Voice Assistant) have a
  timer list from 2026.12. Satellites that connect over the Wyoming protocol have one from 2027.1
  (the change was merged on 4 December 2026, after 2026.12 shipped). Seneschal requires 2027.1 so
  that every kind of satellite has one, including the simulated Wyoming satellite its end-to-end
  tests use.
- HA holds timers in memory, so they survive a satellite disconnect but not an HA restart or a
  reload of the satellite's integration entry. When a Wyoming-protocol satellite reconnects, HA
  does not send it the running timers again, so a satellite that keeps a copy reads its list.
- Finished and cancelled timers stay on the list as an archive of the ten most recent.
- HA's voice timer intents find timers across every list by name, area and starting duration,
  preferring the asking device, its area, then its floor.
- Seneschal delegates timer requests to HA with the satellite's device, and starts timers on
  another room's list with `timer_list.create_timer`.

## Satellites

- ESPHome-protocol satellites (Voice PE, other ESPHome devices, Linux Voice Assistant) have two
  wake words and two assistants, set through select entities. Seneschal's **Devices** page sets
  them. It finds them by the translation keys in the entity registry, which do not change when a
  user renames an entity: `wake_word` and `wake_word_n` (options: the wake words' names and
  `no_wake_word`), `pipeline` and `pipeline_n` (options: the pipelines' names and `preferred`).
  A Wyoming-protocol satellite has one `pipeline` select and no wake word select (checked on the
  2027.1 development image with Linux Voice Assistant 2.2.1 and simulated Wyoming satellites).
  `assist_satellite/get_configuration` reports active wake words by ID, such as
  `Internal - MWW - Alexa`; its `available_wake_words` maps the select's names to those IDs.
- Linux Voice Assistant names its device from its network card's MAC address. In a container
  without host networking, recreating it changes the MAC and HA refuses the device as unexpected;
  run it with host networking, as its own compose file and Seneschal's satellite deployment do,
  or a fixed MAC address.
- Linux Voice Assistant's README warns that without wake-word verification, Home Assistant's Voice
  Support integration may delay replies by about 15 seconds, and suggests disabling it.
  Unverified here; spike S13 checks it.
- A display hub that is also a satellite is an ordinary satellite; its display client names the
  satellite's device when it pairs with Seneschal.
- A satellite may send the wake word's audio ahead of the command, for a second check on the
  server. Home Assistant removes it before speech-to-text and checks nothing yet, so custom wake
  words work as stock ones do.

## Facts the design relies on

In the table, "2026.12.0 source" means Home Assistant's source at its 2026.12.0 release, and
"Development branch" means its development branch in December 2026, not yet in a release. "Live"
means observed on 13 or 14 December 2026 in a throwaway Home Assistant, with the spike given:
a 2026.12.2 container for S2, S3 and S8, the development image 2027.1.0.dev202612130220 for
S11, both of these for S14 (16 December), and a Home Assistant OS virtual machine (HA and the Supervisor 2026.12.2) for S12. Spike
results are on [the status page](../status.md#spike-results).

| Fact                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | Checked against                                                                                         | Used by                            |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------- | ---------------------------------- |
| The Wyoming conversation agent sends `conversation_id`, `device_id` and `satellite_id` in its context, and reads `continue_conversation` from the reply                                                                                                                                                                                                                                                                                                                                                                                                                                          | Live (S2, S11, Linux Voice Assistant)                                                                   | Design 3.3, 7.3; ADR-001, ADR-006  |
| The speech-to-text transcript reaches the conversation agent unchanged                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           | Live (S2): 2–3 ms after the transcript, on the same endpoint                                            | Design 7.3 (the utterance ledger)  |
| Zero-width characters in the transcript, and in the reply, reach the conversation agent and the text-to-speech request unchanged, including with streamed text-to-speech                                                                                                                                                                                                                                                                                                                                                                                                                         | Live, S14                                                                                               |                                    |
| HA's TTS cache treats text that differs only in zero-width characters as different text                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          | Live, S14                                                                                               |                                    |
| A non-admin user can read pipelines (`assist_pipeline/pipeline/list` and `get`), including `prefer_local_intents`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                | Live, S14                                                                                               |                                    |
| Speech-to-text gets no conversation, device or satellite context, from Wyoming or from any other provider                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        | 2026.12.0 source                                                                                        | ADR-001, ADR-006                   |
| Text-to-speech gets only the text, the language and the voice options                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            | Live (S2)                                                                                               | Design 6.4; ADR-016                |
| HA's TTS cache is keyed by the text, the language, the options and the engine, and its files do not expire; `tts.clear_cache` empties it, and a non-admin user may call it                                                                                                                                                                                                                                                                                                                                                                                                                       | 2026.12.0 source; cache hits and the non-admin clear live (S2)                                          | Design 6.4; ADR-016; `tts.wyoming` |
| `conversation/process` takes `device_id` and `satellite_id` and is not limited to administrators                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 | Live (S2, S11)                                                                                          | Design 9.1; `skill.homeassistant`  |
| Only the user who started a conversation may continue it                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         | Live in 2026.12.2 (S2): another user gets an `Unauthorized` error response                              | Design 9.1; `skill.homeassistant`  |
| The acknowledgement chime plays only when HA's own agent handled the request and every target is in the satellite's area                                                                                                                                                                                                                                                                                                                                                                                                                                                                         | 2026.12.0 source                                                                                        | Design 5.3; ADR-001, ADR-004       |
| A Wyoming speech-to-text, conversation or text-to-speech entity is not marked unavailable when its server is down, and recovers by itself                                                                                                                                                                                                                                                                                                                                                                                                                                                        | Live (S2), down for 90 s                                                                                | Design 14.2                        |
| ESPHome-protocol satellites have timer lists from 2026.12, and Wyoming-protocol satellites from 2027.1                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           | 2026.12.0 source; PR #193494, merged on 4 December 2026                                                 | Design 10.1; ADR-008               |
| Timer list actions, voice intents, the `timer_list/item/subscribe` subscription, and `timer_list_entity_id` in `assist_satellite/get_configuration`                                                                                                                                                                                                                                                                                                                                                                                                                                              | Live (S11), non-admin                                                                                   | ADR-008; `skill.timers`            |
| Two wake words and two assistants per satellite, as select entities a non-admin user can set; `assist_satellite/set_wake_words` needs an administrator                                                                                                                                                                                                                                                                                                                                                                                                                                           | Live with Linux Voice Assistant 2.2.1 in a container; S3 to confirm on hardware                         | Design 5.3; ADR-004                |
| Models in `custom_wake_words/` are read once, when HA starts, and then offered in the wake word selects; Linux Voice Assistant downloads one when it is selected, after which the select shows no wake word until the renamed option is chosen again                                                                                                                                                                                                                                                                                                                                             | Live (S3, Linux Voice Assistant 2.2.1); Voice PE not tested                                             | Design 7.4; ADR-011                |
| Creating and updating pipelines needs an administrator                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           | Live (S2, S8)                                                                                           | ADR-004                            |
| `homeassistant.restart` and `homeassistant.check_config` are administrator actions                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               | 2026.12.2 source                                                                                        | ADR-011                            |
| A non-admin user is not restricted to some entities                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              | Development branch                                                                                      | Design 9.1, 13; ADR-012            |
| A caller-chosen conversation ID that is a ULID HA does not know is replaced with a new one; any other string is kept                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | Live (S2); `helpers/chat_session.py`                                                                    | Design 9.1; `skill.homeassistant`  |
| HA's own agent never sets `continue_conversation`; within one conversation ID it resolves "it" and "that" to the devices of earlier requests                                                                                                                                                                                                                                                                                                                                                                                                                                                     | Live (S2)                                                                                               | Design 9.1                         |
| A satellite keeps one conversation ID across wake-word activations until it has been idle for 5 minutes, shared by both of its pipelines                                                                                                                                                                                                                                                                                                                                                                                                                                                         | 2026.12.2 source; live (S11, Linux Voice Assistant)                                                     | Design 7.3, 9.1                    |
| HA asks text-to-speech for a reply's audio as soon as the pipeline reaches that stage, before any client fetches it                                                                                                                                                                                                                                                                                                                                                                                                                                                                              | Live (S2)                                                                                               | ADR-016                            |
| A non-admin user can list the area, device, entity and floor registries and subscribe to their update events                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     | Live (S11)                                                                                              | Design 3, 10.1                     |
| A non-admin user can call `calendar.get_events` with `return_response` and gets the events under `response.<entity>.events`, each with `start`, `end` (exclusive) and `summary`; the Holiday integration's all-day events include one-off holidays and give weekend substitutes as events of their own, named with " (observed)" in English. It names its events in Home Assistant's language (`hass.config.language`), and they carry no ID of their own. Asked for a window over three calendar years, it gives the events of only the first and the last, so Seneschal reads a year at a time | Live (2027.1 development image, 18 December 2026)                                                       | Design 5.5; ADR-025                |
| A non-admin user can make `subscribe_entities` filtered to the `assist_satellite` domain; the first event lists each satellite's compressed state (`a`, state as `s`), later ones the changed fields under `c` and `+`                                                                                                                                                                                                                                                                                                                                                                           | Live (2027.1 development image) for the first event; the change format from the 2027.1 source           | Design 11; `surface.display`       |
| The administrator sign-in accepts a client on a host name or a private address with a return address on the same origin; `/auth/revoke` ends both tokens at once                                                                                                                                                                                                                                                                                                                                                                                                                                 | Live (S8)                                                                                               | ADR-004                            |
| An app with `homeassistant_api` acts as an administrator; an app's `backup_exclude` leaves files out of HA's backups of it                                                                                                                                                                                                                                                                                                                                                                                                                                                                       | App developer documentation, December 2026; `backup_exclude` live (S12, HAOS with Supervisor 2026.12.2) | ADR-012, ADR-020                   |
| The Supervisor keeps one discovery message per app and service: a second Wyoming announcement from the same app replaces the first, and accepting it beside a manually added entry for the same port duplicates its entities                                                                                                                                                                                                                                                                                                                                                                     | Live (S12, Supervisor 2026.12.2)                                                                        | ADR-020                            |
| HA's manual Wyoming flow, run with an administrator's token, adds an endpoint by host and port and titles the entry with the endpoint's speech-to-text program name                                                                                                                                                                                                                                                                                                                                                                                                                              | Live (S12)                                                                                              | ADR-020                            |
| Audio agents are merged (PR #188283, 9 December 2026), but not yet offered in pipeline or satellite settings                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     | Development branch                                                                                      | ADR-001; design 17                 |
| Wake-word audio sent ahead of the command is removed before speech-to-text, and nothing checks it yet (PR #190436, merged 9 November 2026)                                                                                                                                                                                                                                                                                                                                                                                                                                                       | Development branch                                                                                      | Design 7.4; ADR-011                |

## Later: audio agents

Home Assistant has merged conversation agents that take the user's audio and return spoken audio (PR #188283, after 2026.12). Once Home Assistant offers them in pipeline and satellite settings, an

optional custom Home Assistant integration could give each character such an agent: the core would
receive the audio together with the device, and produce the speech itself, removing the utterance
ledger and, with avatar performances (vx), the speech cache's matching (design 17).
