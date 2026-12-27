# Jellyfin Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Carrying on with a series by voice, for homes with [Jellyfin](https://jellyfin.org/) (design 9.3): the
next episode on the screen in the room, and what is next.

"Play the film Paddington in the lounge", pause, stop and the volume stay with Home Assistant, whose
commands work with Jellyfin's players. They need nothing from this module.

## Status

Draft, awaiting approval

## Manifest summary

| Field             | Value                                                                                                                                                 |
| ----------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `skill.jellyfin`                                                                                                                                      |
| Kinds             | `skill`                                                                                                                                               |
| Module API        | 0 (internal)                                                                                                                                          |
| Isolation         | `in_process`                                                                                                                                          |
| Resources         | Negligible                                                                                                                                            |
| Tools             | `series.play_next`, `series.play_episode`, `series.whats_next`                                                                                        |
| Outcomes          | `series.playing`, `series.next_up`, `series.finished`, `series.not_found`, `series.which`, `series.no_screen`, `series.failed`; the core's `ask.room` |
| Network           | `{ "setting": "url" }`, the Jellyfin server                                                                                                           |
| Home Assistant    | Action `media_player.play_media`; the entity registry's display list; states of `media_player` entities                                               |
| Secrets           | `token`, made by the module when it signs in                                                                                                          |
| Locales           | `en` at first                                                                                                                                         |
| Runtime libraries | None beyond the core's (`aiohttp`)                                                                                                                    |

## User experience

| Said                                                  | Tool                  | What happens                                                                 |
| ----------------------------------------------------- | --------------------- | ---------------------------------------------------------------------------- |
| "Play the next episode of Bluey"                      | `series.play_next`    | Plays the first episode not yet watched, or carries on with one half watched |
| "Play series two episode four of Bluey in the lounge" | `series.play_episode` | Plays that episode                                                           |
| "What's next in Bluey?"                               | `series.whats_next`   | Says the episode's number and title                                          |

- The reply names the series and the episode, so that a mishearing is obvious.
- With no room named, the screen is the one in the room of the device that heard the request. From a
  device with no room, the character asks which.
- **Jellyfin must be open on the screen.** A Jellyfin app that is closed cannot be told to play, and
  the character says so (`series.no_screen`). The module does not switch a television on.

## Configuration

Required:

- `url`: the server's address.
- **Sign in**, with Jellyfin's Quick Connect: the panel shows a code, which the administrator enters
  in a Jellyfin app that is already signed in. Seneschal never sees the password. Quick Connect must be on in Jellyfin, and the panel says so when it is not.

Optional:

- `room_player`: per room, the screen to use there. Default: the one already open.

**Which Jellyfin user.** What is next depends on who has been watching. The sign-in should be the user
that the screens are signed in as, or the wrong episode is played.

The module is off until the administrator switches it on.

## Integration

This was read from Jellyfin's source (release 12.4) and Home Assistant's development source on 25
December 2026, not tried:

- **Finding** uses `GET /Items` for the series, `GET /Shows/NextUp` for the next episode, and
  `GET /Shows/{seriesId}/Episodes` for a numbered one.
- **Playing** goes through Home Assistant, whose Jellyfin integration makes a `media_player` for each
  open app. The module calls `media_player.play_media` with the episode's ID. The room comes from
  Home Assistant's area for that player, as for any device.
- **Limits on control** are those of `skill.homeassistant` (ADR-012): a player that its list of
  patterns denies is not used, and is not named.
- Plain HTTP is accepted only to a private address, and only once the administrator accepts that the
  sign-in can be read on the network. Redirects to another address are refused.

### Why Jellyfin's API as well as Home Assistant

Home Assistant's integration can search and play, but does not say which episode is next.

### Why not an API key

The design named an API key. A Jellyfin key belongs to the server, not to a user, and can do anything
an administrator can. A sign-in can do only what that user can.

## Privacy

The series asked for goes to the Jellyfin server. The module keeps nothing, and writes no titles to its
logs.

## Health and fallback

| Health     | Examples                                       | Behaviour and fallback                                      |
| ---------- | ---------------------------------------------- | ----------------------------------------------------------- |
| `degraded` | Home Assistant has no Jellyfin integration     | `series.whats_next` works; playing gives `series.no_screen` |
| `down`     | Server unreachable, or the sign-in was revoked | `series.failed`; Home Assistant's own commands still work   |

## Future work

- Opening Jellyfin on the television first, through Home Assistant.
- The next episode for the person who spoke, with a sign-in each.
- Carrying on with a half-watched film.

## Definition of done

- [ ] Each sentence above reaches its tool, and "play the film Paddington" still goes to Home
      Assistant.
- [ ] A half-watched, a finished and an unknown series each give their own result, against a fake
      server.
- [ ] No open screen, and several in one room, each have their own reply.
- [ ] A player the administrator's patterns deny is never used.
- [ ] Each shipped character has lines for every outcome.
- [ ] Tried against a real Jellyfin with an app open on a television.
