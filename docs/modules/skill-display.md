# Display Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Turns the voice commands each display client declares into tools, and lets voice accept a
client's offers, without Seneschal knowing anything specific about any client (design 12,
[ADR-009](../adr/ADR-009-display-clients-and-surface-api.md)).

## Status

Approved

## Manifest summary

| Field             | Value                                                                                                                                                                                                                           |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `skill.display`                                                                                                                                                                                                                 |
| Kinds             | `skill`                                                                                                                                                                                                                         |
| Module API        | 0 (internal)                                                                                                                                                                                                                    |
| Isolation         | `in_process`                                                                                                                                                                                                                    |
| Resources         | Negligible                                                                                                                                                                                                                      |
| Tools             | Registered at run time from each client's declared commands; `display.accept_offer` (optional offer kind)                                                                                                                       |
| Outcomes          | `display.done`, `display.shown` (not speakable), `display.refused`, `display.not_here`, `display.no_client`, `display.ambiguous`, `display.no_offer`, `display.unavailable`; the outcome keys clients declare, used as they are |
| Network           | None (clients connect to the core)                                                                                                                                                                                              |
| Home Assistant    | None                                                                                                                                                                                                                            |
| Secrets           | None (clients' pairing tokens are the core's)                                                                                                                                                                                   |
| Locales           | Those each client declares sentences for                                                                                                                                                                                        |
| Runtime libraries | None beyond the core's                                                                                                                                                                                                          |

## User experience

- In a room with a display, its own commands work by voice ("open the pancake recipe", "close
  that", "go home"), with the sentences the client supplies. Commands that take free text, such
  as a recipe's name, need a free-speech upstream STT (design 7.1).
- "Start the timer" accepts a timer the display is offering, such as a recipe step's.
- "On the kitchen screen" sends a command to the kitchen's display from elsewhere.
- What can be said follows what is on screen: the recipes listed now can be opened by name or
  position ("open the second one"), and a command that does not apply to this screen is
  answered with the display's reason.
- The administrator sees each client's commands and sentences on the **Display clients** page,
  and can switch any of them off for voice in Seneschal as well.

## Configuration

Optional:

- `disabled_commands`: per client, commands Seneschal will not offer to voice.

## Integration

The Surface API (`protocol/surface/`), at 0.x until the v1 release
([ADR-019](../adr/ADR-019-api-versioning.md)):

- **Declarations.** On connecting, a client declares commands (ID, argument schema, sentence
  templates per locale, result outcomes with a neutral line per locale). Command `id` of client
  `instance` becomes the tool `display.<instance>.<id>`, validated like a declared one; its
  sentences go to `intent.templates`, each also with "on the <display>" after it. A client that
  disconnects keeps its commands for a minute, answering `display.unavailable`, so that a
  reconnect does not send its sentences to Home Assistant meanwhile; then they are removed.
- **Targeting.** The client the request names ("on the kitchen screen", by its name or its room's
  name with "screen" or "display"); else the client paired with the requesting satellite; else
  the one in the request's room; with no room known (a typed request), the only client that has
  the command. Several candidates give `display.ambiguous`, which lists them, so that the person
  can name one.
- **Invocation.** The tool sends `command.invoke` with the arguments; the client checks it against
  its own rules and returns a result: done with facts, shown, or refused.
- **Context.** The client's reported context fills arguments such as the target of "close that":
  an argument the request leaves out takes the context's value of the same name.
- **Dynamic content.** While connected, a client may send updates as its screen changes:
  - `commands.update`: add, change or remove commands; their tools and sentences follow.
  - `commands.availability`: mark commands available or not on the current screen. An
    unavailable command still matches, so that the character can say why, and returns
    `display.not_here` with the client's reason instead of being invoked.
  - `lists.update`: replace the values of a list its sentences use (`{recipe}`, `{item}`), for
    example the names on screen, with their order so that ordinals ("the second one") resolve.

  Each update carries a sequence number; the latest wins and stale ones are dropped. Lists are
  matched at run time, so a list update recompiles no sentences; a commands update recompiles
  them, before the next request. Each value can also be said by its position ("the second
  one"). Limits on commands, lists and update rate are the core's (`seneschal_surface`), and a
  client over them is told so and keeps its previous vocabulary.
- **Offers.** `display.accept_offer` picks the newest open offer of the asked kind on the
  targeted client and sends `offer.accept`; the client carries it out. Its sentences ask for the
  kind `timer` ("start the timer") or any kind ("accept the offer").
- **Words.** A client's outcome keys are response-pack keys, used as they are, and Seneschal
  keeps no list of them. A client may name a key the characters already word, such as
  `timer.started`, or one of its own, such as `recipe.opened` or `media.paused`, which any other
  client may name too. The Responses page offers every key a connected client declares, with its
  facts, so that an administrator can word it in each character's pack; until then the
  character says the client's neutral line (`display_speech`, with its facts in place), not the
  pack's `_default`. Each outcome carries `display`, the client's name, and `room`, its room when
  known, so that `timer.started` is said with the lines the character uses for any timer. A
  `duration` fact is sent in seconds. An offer's result may name an outcome declared on any of
  the client's commands.

## Privacy

Clients receive command arguments, never the request's text or the person. Context and offers
from clients are held in memory.

## Health and fallback

| Health     | Examples                                    | Behaviour and fallback                                           |
| ---------- | ------------------------------------------- | ---------------------------------------------------------------- |
| `degraded` | A client reconnecting                       | Its commands return `display.unavailable` until it is back       |
| `ok`       | No client connected                         | Display sentences are not loaded; nothing else changes           |

## Future work

- Asking which display, when several could, and taking the answer as a pending question.
- Commands that need a known person (for example personal media), with the person passed as an
  argument only when the client declares it needs one.

## Definition of done

- [x] Declared commands become tools and sentences, and disappear on disconnect.
- [ ] Targeting follows the order above, with ambiguity asked about. (The order is built;
      ambiguity names the candidates but is not yet a pending question.)
- [x] A client's refusal is spoken as such and nothing else happens.
- [x] A client's outcome keys are pack keys: the panel offers its own for wording, and a key the
      characters already word is said with their lines.
- [x] Offers are accepted only on the targeted client.
- [x] Command, availability and list updates take effect before the next request, stale updates
      are dropped, and a list update recompiles no sentences.
- [x] Ordinals resolve against a list's current order; an unavailable command returns
      `display.not_here` with the client's reason.
- [ ] The reference client in `protocol/` exercises every behaviour above in tests; it becomes
      the conformance kit at Surface API 1.0.
