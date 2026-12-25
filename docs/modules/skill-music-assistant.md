# Music Assistant Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

The music requests that Home Assistant's own voice commands do not cover, for homes with
[Music Assistant](https://www.music-assistant.io/) (design 9.3): choosing an album, a playlist, a
radio station or an audiobook, shuffling, adding to the queue, moving music between rooms, stopping
it later, and what is playing. Every reply is in the character's own words.

"Play Abba in the kitchen", pause, skip and the volume stay with Home Assistant, whose commands work
with Music Assistant's players. They need nothing from this module.

## Status

Draft, awaiting approval

## Manifest summary

| Field             | Value                                                                                                                                                                                                                   |
| ----------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `skill.music_assistant`                                                                                                                                                                                                 |
| Kinds             | `skill`                                                                                                                                                                                                                 |
| Module API        | 0 (internal)                                                                                                                                                                                                            |
| Isolation         | `in_process`                                                                                                                                                                                                            |
| Resources         | Negligible                                                                                                                                                                                                              |
| Tools             | `music.play`, `music.queue`, `music.move`, `music.stop_later`, `music.keep_playing`, `music.now_playing`                                                                                                                |
| Outcomes          | `music.playing`, `music.queued`, `music.moved`, `music.stopping_later`, `music.kept_playing`, `music.now_playing`, `music.nothing_playing`, `music.not_found`, `music.no_player`, `music.failed`; the core's `ask.room` |
| Network           | None of its own (Home Assistant through the core)                                                                                                                                                                       |
| Home Assistant    | Actions `music_assistant.play_media`, `transfer_queue`, `get_queue`, `set_sleep_timer` and `clear_sleep_timer`; the entity registry's display list; states of `media_player` entities                                   |
| Secrets           | None                                                                                                                                                                                                                    |
| Locales           | `en` at first                                                                                                                                                                                                           |
| Runtime libraries | None beyond the core's                                                                                                                                                                                                  |

## User experience

| Said                                                                | Tool                 | What happens                                                |
| ------------------------------------------------------------------- | -------------------- | ----------------------------------------------------------- |
| "Play the album Arrival", "play the playlist Sunday in the kitchen" | `music.play`         | Plays that kind of item, not whatever a search finds first  |
| "Play something like Abba"                                          | `music.play`         | Starts from that artist and goes on with similar music      |
| "Play the radio station Example FM", "play the audiobook Emma"      | `music.play`         | Plays that station or book                                  |
| "Shuffle the album Arrival", "shuffle songs by Abba"                | `music.play`         | Plays it in a random order; "play" puts it in its own order |
| "Play the album Arrival on the bookshelf speaker"                   | `music.play`         | Uses the player with that name, whichever room it is in     |
| "Play Waterloo next", "add Arrival to the queue"                    | `music.queue`        | Adds it after the current song, or at the end               |
| "Move the music to the study"                                       | `music.move`         | Carries on in the study from the same place, and stops here |
| "Stop the music in half an hour", "stop after this song"            | `music.stop_later`   | Sets Music Assistant's sleep timer                          |
| "Keep the music playing"                                            | `music.keep_playing` | Clears it                                                   |
| "What's playing?", "what's on next?"                                | `music.now_playing`  | Says the song and artist, and what follows if asked         |

- The reply names what was found, so that a mishearing is obvious: a character might say "Arrival,
  by Abba. Dancing shoes on."
- With no room or speaker named, the speaker is the one in the room of the device that heard the
  request. If that room has no Music Assistant player, or the device has no room, it is the default
  player; with none chosen, the character asks which room.
- "What's playing?" with nothing playing in the room answers for the one other room where something
  is, and otherwise says that nothing is.
- Lines are edited on the **Responses** page and sentences on the **Modules** page, like any other
  tool's.

## Configuration

Optional:

- `room_player`: per room, the Music Assistant player to use there. Default: the one already playing,
  else the first by name.
- `default_player`: the player to use when the request names no room or speaker and the room it came
  from has none. Default: none, so the character asks.

The module is off until the administrator switches it on. It then reports whether Home Assistant has
Music Assistant.

## Integration

Home Assistant's [Music Assistant integration](https://www.home-assistant.io/integrations/music_assistant/),
through its actions, as the non-administrator user. This was read from Home Assistant's development
source on 25 December 2026, not tried:

- **Players** are the `media_player` entities whose platform is `music_assistant` in
  `config/entity_registry/list_for_display`. Dashboard displays are players too, and are left out by
  their `tv` device class: these actions work only with speakers.
- **Play and queue** use `play_media` with a name, a `media_type` (`artist`, `album`, `track`,
  `playlist`, `radio` or `audiobook`), an artist if one was said, and `shuffle` on or off.
  Music Assistant finds the item, so the module does not search. `radio_mode` gives similar music, and
  `enqueue` puts it next or last. Not every music service supports radio mode.
- **A named speaker** is matched against the players' names and aliases in Home Assistant, after the
  rooms' names, so that "in the study" stays a room.
- **Move** uses `transfer_queue` with the room's player as `source_player`.
- **What's playing** uses `get_queue`, which answers from what Home Assistant already knows. It is
  read again after `play_media`, to say what was found.
- **Whose music.** Music Assistant plays as its own user with the same name as Home Assistant's user,
  if there is one. Every request therefore plays as Seneschal's, never as the person who spoke.
- **Limits on control** are those of `skill.homeassistant` (ADR-012): a player that its list of
  patterns denies is not used, and is not named.

A request takes as long as Music Assistant's search. After 10 seconds it gives `music.failed`, though
the music may still start.

The design also names Music Assistant's own API. Nothing here needs it, so this module has no address
or token of its own.

## Privacy

What people ask to hear goes to Music Assistant, and from there to the music services it uses, as with
Home Assistant's own commands. The module keeps nothing.

## Health and fallback

| Health     | Examples                                                    | Behaviour and fallback                                                    |
| ---------- | ----------------------------------------------------------- | ------------------------------------------------------------------------- |
| `degraded` | Home Assistant has no Music Assistant, or no players of its | Requests give `music.no_player`; Home Assistant's own commands still work |
| `down`     | Home Assistant unreachable                                  | `ha.unavailable`                                                          |

## Future work

- Podcasts, and "carry on with my book".
- Playing as the person who spoke, once their voice is known. A voice match authorises nothing
  (ADR-006), so this needs a decision of its own.
- Making a song a favourite.
- Showing the cover on a display.

## Definition of done

- [ ] Each sentence above reaches its tool, and "play Abba in the kitchen" still goes to Home
      Assistant.
- [ ] Each tool calls its action with the room's player, against a fake Home Assistant.
- [ ] Every kind of item can be asked for, shuffled where that makes sense, in a room, on a named
      speaker, or on the default player.
- [ ] Nothing found, no player in the room, and a slow search each have their own reply.
- [ ] A player the administrator's patterns deny is never used.
- [ ] Each shipped character has lines for every outcome.
- [ ] Tried against a real Music Assistant with at least two speakers.
