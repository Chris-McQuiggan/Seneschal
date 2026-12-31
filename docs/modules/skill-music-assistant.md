# Music Assistant Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

The music requests that Home Assistant's own voice commands do not cover, or would do less well, for
homes with [Music Assistant](https://www.music-assistant.io/) (design 9.3): some music when nothing is
named, an artist, album, playlist, radio station, audiobook or podcast, more of what plays, carrying
on with a book, playing on several speakers together, shuffling, adding to the queue, moving music
between rooms, stopping it later, keeping a favourite, and what is playing. It plays as the person who
spoke, when their voice is known. Every reply is in the character's own words.

Pause, skip and the volume stay with Home Assistant, whose commands work with Music Assistant's
players and need nothing from this module. So does ["play" with a name alone](#what-stays-with-home-assistant)
where Home Assistant does it as well.

## Status

Approved and built. Tested against a fake Home Assistant, and tried by text with Music Assistant 2.11.3
and the development version of Home Assistant 2027.1: three silent speakers and two groups of them, two
Music Assistant users, and a small library of files made for it, with books, a podcast and two stations.
Not tried with a streaming service, real speakers or speech.

## Manifest summary

| Field             | Value                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| ID                | `core.skill.music_assistant`                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| Kinds             | `skill`                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| Module API        | 0 (internal)                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| Isolation         | `in_process`                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| Resources         | Negligible                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| Tools             | `core.music.play`, `core.music.carry_on`, `core.music.queue`, `core.music.move`, `core.music.stop_later`, `core.music.keep_playing`, `core.music.favourite`, `core.music.now_playing`                                                                                                                                                                                                                                                                              |
| Outcomes          | `core.music.playing` (and `.music`, `.favourites`), `core.music.queued`, `core.music.moved`, `core.music.stopping_later`, `core.music.kept_playing`, `core.music.favourite`, `core.music.which`, `core.music.nothing_to_carry_on`, `core.music.now_playing`, `core.music.nothing_playing`, `core.music.not_found` (and `.music`, `.favourites`), `core.music.no_player` (and `.together`), `core.music.failed`; the core's `core.ask.room` and `core.room.unknown` |
| Network           | None of its own (Home Assistant through the core)                                                                                                                                                                                                                                                                                                                                                                                                                  |
| Home Assistant    | Actions `music_assistant.play_media`, `transfer_queue`, `get_queue`, `get_library`, `set_sleep_timer` and `clear_sleep_timer`, and `button.press` on a player's favourite button; the entity registry (`config/entity_registry/list_for_display` and `get_entries`); states of `media_player` entities                                                                                                                                                             |
| Secrets           | None                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| Locales           | `en` at first                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| Runtime libraries | None beyond the core's                                                                                                                                                                                                                                                                                                                                                                                                                                             |

## User experience

| Said                                                                  | Tool                      | What happens                                                                                |
| --------------------------------------------------------------------- | ------------------------- | ------------------------------------------------------------------------------------------- |
| "Play some Abba", "play something by Queen", "play Arrival by Abba"   | `core.music.play`         | Plays that artist, or the album or song by them                                             |
| "Play the album Arrival", "play my Sunday playlist in the kitchen"    | `core.music.play`         | Plays that kind of item, not whatever a search finds first                                  |
| "Play some music", "play my favourites"                               | `core.music.play`         | Plays a mix of the library, or the favourites in a random order                             |
| "Play Abba everywhere", "play some music upstairs"                    | `core.music.play`         | Uses the group of speakers for the whole home or that floor                                 |
| "Play something like Abba"                                            | `core.music.play`         | Starts from that artist and goes on with similar music                                      |
| "Play more like this", "play more by this artist", "play this album"  | `core.music.play`         | More of what plays. "Like this" lets the song end and changes what follows it               |
| "Start this song again"                                               | `core.music.play`         | Plays it from its beginning; what follows stays                                             |
| "Play Example FM", "play the audiobook Emma"                          | `core.music.play`         | Plays that station, or the book from where it was left                                      |
| "Play the podcast Example Weekly"                                     | `core.music.play`         | Plays the first episode not yet heard, from where it was left                               |
| "Play the latest episode of Example Weekly"                           | `core.music.play`         | Plays the newest one                                                                        |
| "Carry on with my book", "carry on with my podcast", "play the radio" | `core.music.carry_on`     | Plays the one that was on last, a book from where it was left                               |
| "Carry on with Emma"                                                  | `core.music.carry_on`     | Plays that book or podcast from where it was left                                           |
| "Shuffle the album Arrival", "shuffle songs by Abba"                  | `core.music.play`         | Plays it in a random order; "play" puts it in its own order                                 |
| "Play the album Arrival on the bookshelf speaker"                     | `core.music.play`         | Uses the player with that name, whichever room it is in                                     |
| "Play Waterloo next", "add the Sunday playlist to the queue"          | `core.music.queue`        | Adds it after the current song, or at the end. With nothing playing, what is next plays now |
| "Move the music to the study", "play this everywhere"                 | `core.music.move`         | Carries on there from the same place, and stops here                                        |
| "Stop the music in half an hour", "stop after this song"              | `core.music.stop_later`   | Sets Music Assistant's sleep timer                                                          |
| "Keep the music playing"                                              | `core.music.keep_playing` | Clears it                                                                                   |
| "Add this song to my favourites", "I love this song"                  | `core.music.favourite`    | Makes what is playing in the room a favourite                                               |
| "What's playing?", "what album is this?", "what's on next?"           | `core.music.now_playing`  | Says the song and artist, its album, or what follows                                        |

- The reply names what was found, so that a mishearing is obvious: a character might say "Arrival,
  by Abba. Dancing shoes on."
- With no room or speaker named, the speaker is the one in the room of the device that heard the
  request. If that room has no Music Assistant player, or the device has no room, it is the default
  player; with none chosen, the character asks which room.
- "Everywhere" is Music Assistant's largest group of speakers. A floor is the group named like it, else
  the largest group whose speakers are all on it, else its only speaker. Without such a group the
  character says that the speakers there do not play together: the module joins none itself.
- "What's playing?", "more like this", "stop after this song" and the like are about the music in the
  room, a group's included. With none in the room they are about the only music there is elsewhere, and
  the reply says where; when several rooms have some, it names them.
- A book is the one the person last asked for, when they are known, else the last that was on anywhere
  and that nobody else asked for. Podcasts are found in the same way. "The radio" is the station that
  was on last, whoever chose it. When nobody can tell and there are several, the character asks which.
- When the person is known, by their voice or because they said who they are, music plays as their
  Music Assistant user: their playlists, their history and their place in a book. Anyone else plays
  as Seneschal's user. The character never asks who is speaking just to play music.
- Lines are edited on the **Responses** page and sentences on the **Skills** page, like any other
  tool's.

### What stays with Home Assistant

The module declines these, and Home Assistant's own commands answer them:

- "Play Abba", a name and no more, in a room where Home Assistant has one player to choose. It finds the
  same music. The module answers where Home Assistant would not do as well: in a room with several
  players, or with one that Home Assistant's voice commands may not use; for a person with a user of
  their own; when the player is set to shuffle, which "play" there leaves on; and after a "please" or
  "for me", which it takes for part of the name.
- Anything on a player that is not Music Assistant's.
- "Play the next song", "play it again" and other words that name no music.

## Configuration

On the panel's **Music** page. Optional:

- `room_player`: per room, the Music Assistant player to use there. Default: the one already playing,
  else the first by name.
- `default_player`: the player to use when the request names no room or speaker and the room it came
  from has none. Default: none, so the character asks.
- `listeners`: for each person, the name of their Music Assistant user. Default: none, so everything
  plays as Seneschal's user.

Groups of speakers are made in Music Assistant. A group called "Upstairs" is used for "upstairs",
whichever speakers it has.

The module is off until the administrator switches it on, on the **Skills** page. It then reports
whether Home Assistant has Music Assistant.

## Integration

Home Assistant's [Music Assistant
integration](https://www.home-assistant.io/integrations/music_assistant/), through its actions, as
the non-administrator user:

- **Players** are the `media_player` entities whose platform is `music_assistant` in
  `config/entity_registry/list_for_display`; those whose `mass_player_type` is `group` are groups.
  Dashboard displays are players too, and are left out by their `tv` device class: these actions work
  only with speakers.
- **Play and queue** use `play_media` with a name, a `media_type` (`artist`, `album`, `track`,
  `playlist`, `radio`, `audiobook` or `podcast`), an artist if one was said, and `shuffle` on or off.
  `radio_mode` gives similar music, and `enqueue` puts it next or last. Not every music service supports
  radio mode.
- **A name with no kind.** Music Assistant looks for it in the library, for exactly that name, and then
  takes the first that a search finds, which is often a song. The module therefore looks first with
  `get_library` for an artist or playlist of that name, and for a station when "radio" or "FM" is in it.
  "By" is the artist when that finds something of theirs, and otherwise part of the name ("Stand by Me").
  "My Sunday" may be a playlist's whole name, and "some jazz" is a playlist before it is a song.
- **Some music and the favourites** are Music Assistant's own playlists: `infinite_mix`, else
  `random_tracks`, and `all_favorite_tracks`. Favourites are each user's own. A person whose user has
  none hears those of the one Music Assistant user that Home Assistant is connected as, which is where
  "I love this song" puts them. Music Assistant keeps the list for two minutes, so a new one may be
  missing for that long.
- **A named speaker** is matched against the players' names and aliases in Home Assistant, after the
  rooms' names, so that "in the study" stays a room. A name that is no player's stays part of what
  was asked for.
- **Move** uses `transfer_queue` with the room's player as `source_player`.
- **What's playing** uses `get_queue`, which answers from what Home Assistant already knows, and the
  player's state for what the queue leaves out: a station's song, a podcast's name and a book's author.
  It is read again after `play_media`, to say what was found; when the player does not say within a few
  seconds, the reply uses the name that was asked for.
- **Whose music.** `play_media` and `get_library` take a `username`, the Music Assistant user to act
  as; the module gives the person's from `listeners`. Without one, Music Assistant uses the user
  linked to Seneschal's in Home Assistant, or its default. A name Music Assistant does not know is
  tried again without it, and shown on the Overview page.
- **What a voice match decides here** is whose playlists, history and place in a book are used, and
  nothing else. Someone mistaken for another person could hear that person's playlists, or move their
  place in a book. It gives control of no player that a stranger's request would not (ADR-006).
- **Podcasts.** `play_media` with a podcast plays the first episode not yet heard, from where it was
  left; `start_item: latest` plays the newest.
- **Carry on.** Music Assistant keeps each user's place in a book, but Home Assistant passes on neither
  which books are begun nor when a book or station was last on: `get_library` dates a book only once it is
  finished, and a station only after hours. So the module goes by the players' states, which name what
  each has or had while Seneschal runs, and then asks. For a podcast that no player has, `get_library`
  knows which was asked for last (`order_by: last_played_desc`).
- **A favourite** is saved by pressing the favourite button that Home Assistant has for each Music
  Assistant player (`favorite_now_playing`). The button cannot say whose favourite it is, so whoever
  asks, it is saved for the one Music Assistant user that Home Assistant is connected as.
- **Limits on control** are those of `core.skill.homeassistant` (ADR-012): a player that its list of
  patterns denies is not used, and is not named. While that module is off nothing keeps the list, so
  no player may be used, and the Overview page says so.

A request takes as long as Music Assistant's search. After 10 seconds it gives `core.music.failed`, though
the music may still start.

The design also names Music Assistant's own API. Nothing here needs it, so this module has no address
or token of its own.

## Privacy

What people ask to hear goes to Music Assistant, and from there to the music services it uses, as with
Home Assistant's own commands. The module stores nothing. Until Seneschal restarts it remembers, in
memory, which books, podcasts and stations the players had, and which of them a known person asked for.

## Health and fallback

| Health     | Examples                                                    | Behaviour and fallback                                                         |
| ---------- | ----------------------------------------------------------- | ------------------------------------------------------------------------------ |
| `degraded` | Home Assistant has no Music Assistant, or no players of its | Requests give `core.music.no_player`; Home Assistant's own commands still work |
| `degraded` | A person's Music Assistant user does not exist              | Their music plays as Seneschal's user                                          |
| `down`     | Home Assistant unreachable                                  | `core.ha.unavailable`                                                          |

## Future work

- Shuffling or repeating what already plays, and clearing the queue. They need Home Assistant's
  `media_player.shuffle_set`, `repeat_set` and `clear_playlist`, which Seneschal does not use.
- Joining speakers that have no group, which needs `media_player.join`.
- Favourites for each person. Everyone's favourites are shared for now, because Home Assistant cannot
  yet save one for a particular Music Assistant user.
- Showing the cover on a display.

## Definition of done

- [x] Each sentence above reaches its tool, and "play Abba in the kitchen" still goes to Home
      Assistant where that has one player to choose.
- [x] Each tool calls its action with the room's player, against a fake Home Assistant.
- [x] Every kind of item can be asked for, shuffled where that makes sense, in a room, on a floor,
      everywhere, on a named speaker, or on the default player.
- [x] A known person's requests are made as their Music Assistant user, anyone else's as Seneschal's,
      and an unknown user name still plays.
- [x] A podcast plays its next episode or its newest, and a book carries on from where it was left. "My
      book" is the person's own, and when nobody can tell which, the character asks.
- [x] What is playing becomes a favourite.
- [x] Nothing found, no player in the room, no group for several speakers, and a slow search each have
      their own reply.
- [x] A player the administrator's patterns deny is never used or named.
- [x] Each shipped character has lines for every outcome.
- [x] Tried against a real Music Assistant with at least two speakers and two users.
