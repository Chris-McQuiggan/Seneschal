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

| Field             | Value                                                                                                                                                                                                                                                                                                                                                                                |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| ID                | `core.skill.display`                                                                                                                                                                                                                                                                                                                                                                 |
| Kinds             | `skill`                                                                                                                                                                                                                                                                                                                                                                              |
| Module API        | 0 (internal)                                                                                                                                                                                                                                                                                                                                                                         |
| Isolation         | `in_process`                                                                                                                                                                                                                                                                                                                                                                         |
| Resources         | Negligible                                                                                                                                                                                                                                                                                                                                                                           |
| Tools             | Registered at run time from each client's declared commands; `core.display.accept_offer` (optional offer kind)                                                                                                                                                                                                                                                                       |
| Outcomes          | `core.display.done`, `core.display.said`, `core.display.shown` (not speakable), `core.display.refused`, `core.display.not_here`, `core.display.no_client`, `core.display.ambiguous`, `core.display.which`, `core.display.no_offer`, `core.display.unavailable`; the [common ones](#integration); the outcome keys clients declare, used as they are, their own under their namespace |
| Network           | None (clients connect to the core)                                                                                                                                                                                                                                                                                                                                                   |
| Home Assistant    | None                                                                                                                                                                                                                                                                                                                                                                                 |
| Secrets           | None (clients' pairing tokens are the core's)                                                                                                                                                                                                                                                                                                                                        |
| Locales           | Those each client declares sentences for                                                                                                                                                                                                                                                                                                                                             |
| Runtime libraries | None beyond the core's                                                                                                                                                                                                                                                                                                                                                               |

## User experience

- In a room with a display, its own commands work by voice ("open the pancake recipe", "close
  that", "go home"), with the sentences the client supplies. Commands that take free text, such
  as a recipe's name, need a free-speech upstream STT (design 7.1).
- "Start the timer" accepts a timer the display is offering, such as a recipe step's.
- "On the kitchen screen" sends a command to the kitchen's display from elsewhere.
- What can be said follows what is on screen: the recipes listed now can be opened by name or
  position ("open the second one"), and a command that does not apply to this screen is
  answered with the display's reason.
- "Turn it up" in a room with no display goes to Home Assistant, for the speaker there, and so does
  "stop" when the display there has nothing to stop. "Open the pancake recipe" in a room with no
  display is answered with "no display here can do that".
- "Play lasagne" that fits two videos is answered with "Which would you like: Beef lasagne or
  Vegetable lasagne?"; "the beef one" plays it.
- The administrator sees each client's commands and sentences on the **Display clients** page,
  and can switch any of them off for voice in Seneschal as well.

## Configuration

Optional:

- `disabled_commands`: per client, commands Seneschal will not offer to voice.
- `tell_who`: the clients told who asked, for the commands that need it. None by default.

## Integration

The Surface API (`protocol/surface/`), at 0.x until the v1 release
([ADR-019](../adr/ADR-019-api-versioning.md)):

- **Declarations.** On connecting, a client declares commands (ID, argument schema, sentence
  templates per locale, result outcomes with a neutral line per locale). Command `id` of client
  `instance` becomes the tool `core.display.<instance>.<id>`, with the instance's name in lower case and
  `_` for `-`, validated like a declared one; its
  sentences go to `core.intent.templates`, each also with "on the <display>" after it. A client that
  disconnects keeps its commands for a minute, answering `core.display.unavailable`, so that a
  reconnect does not send its sentences to Home Assistant meanwhile; then they are removed.
- **Targeting.** The client the request names ("on the kitchen screen", by its name or its room's
  name with "screen" or "display"); else the client paired with the requesting satellite; else
  the one in the request's room; with no room known (a typed request), the only client that can do
  it. A client can do it when it has the command and, in its lists, what the request names. Several
  candidates give `core.display.ambiguous`, which lists them and asks which (design 6.5): the answer may
  give a display's name, its room's name with or without "screen" or "display", or its position.
  When no client named or in the room can do it, the request is passed on, and `core.display.no_client` is
  said only if nothing else understands it (`Outcome.yields`).
- **Each display's own tools.** Displays of one product declare the same sentences, so a request
  matches each one's tool. Only that of the display it is for runs (`SelectiveTools`): what a character
  may do and who must be known are asked about that one alone. The tools say `shared`, so that
  sentences they have in common are no problem.
- **Invocation.** The tool sends `command.invoke` with the arguments; the client checks it against
  its own rules and returns a result: done with facts, shown, refused, passed on, or a question. A
  refusal may name an outcome with its facts (`core.recipe.last_step`), so that the character words it, and
  give a reason for when it cannot; one with only a reason is `core.display.refused`.
- **Passing on.** A client passes a request on with the result `passed`, for "stop" with nothing
  playing. A command declared with `passes` does so itself while it is not available and while its client
  is gone. The router then tries the request's other tools and Home Assistant, and says the client's
  outcome or reason only when none of them understands it. A refusal goes no further.
- **Questions.** The result `ask` names an argument and 2 to 10 choices. `core.display.which` asks about them,
  naming up to three and otherwise saying that they are on the screen, unless the client gives an outcome
  of its own for the question. The answer invokes the command again on the same client with the choice's
  value.
- **Who asked.** A command may declare `person`: it needs to know who asked, such as to open that
  person's own app. `command.invoke` then carries the person's ID and name, if the administrator turned
  that on for this client and somebody is known, by voice or because they said so. Otherwise the command
  runs without it: nobody is asked who they are. A client that may be told can also ask who there is, so that
  its own settings can say which of its people each one is. It is context, never permission
  ([ADR-006](../adr/ADR-006-speaker-identification.md)).
- **Context.** The client's reported context fills arguments such as the target of "close that":
  an argument the request leaves out takes the context's value of the same name.
- **Dynamic content.** While connected, a client may send updates as its screen changes:
  - `commands.update`: add, change or remove commands; their tools and sentences follow.
  - `commands.availability`: mark commands available or not on the current screen. An
    unavailable command still matches, so that the character can say why, and returns
    `core.display.not_here` with the client's reason instead of being invoked, or the outcome the client
    gives for it (`core.recipe.none_open`).
  - `lists.update`: replace the values of a list its sentences use (`{recipe}`, `{item}`), for
    example the names on screen, with their order so that ordinals ("the second one") resolve.

  Each update carries a sequence number; the latest wins and stale ones are dropped. Lists are
  matched at run time, so a list update recompiles no sentences; a commands update recompiles
  them, before the next request. A match gives the words said, and the client's list then gives the
  value they stand for, as the type its argument declares. Each value can also be said by its position
  ("the second one"). Limits on commands, lists and update rate are the core's (`seneschal_surface`), and a
  client over them is told so and keeps its previous vocabulary.
- **Offers.** `core.display.accept_offer` picks the newest open offer of the asked kind on the
  targeted client and sends `offer.accept`; the client carries it out. Its sentences ask for the
  kind `timer` ("start the timer") or any kind ("accept the offer").
- **Words.** A client's outcome keys are response-pack keys, used as they are. A client may name a
  key the characters already word, or one of its own, which begins with the namespace it gives in `hello`,
  such as `skyhold.not_allowed`. Besides other skills' keys, such as `core.timer.started`, every shipped
  character has lines for what any display may do or refuse: `core.app.opened`, `core.app.closed`, `core.app.unknown`,
  `core.list.opened`, `core.media.stopped`, `core.recipe.opened`, `core.recipe.step`, `core.recipe.first_step`, `core.recipe.last_step`,
  `core.recipe.none_open`, `core.search.shown`, `core.search.nothing`, `core.sound.silenced` and `core.video.playing`. Their facts
  are in the [SDK's guide](../../protocol/surface/README.md#replies).
- **A client's own keys need no line in any character.** The character says its general line for what
  happened, with the client's neutral line or reason in it (`display_speech`, with its facts in place):
  `core.display.said` when done, `core.display.refused` when refused, `core.display.not_here` when not available now. The
  Responses page also offers the keys in a connected client's namespace, for an administrator who wants a
  character to have its own words for one. A key in neither place is not offered. Displays of one product
  share their keys, and two products cannot meet in one.
- **Facts.** Each outcome carries `display`, the client's name, and `room`, its room when known, so that
  `core.timer.started` is said with the lines the character uses for any timer. A `duration` fact is sent in
  seconds, and a `list` fact as an array. An offer's result may name an outcome declared on any of the
  client's commands.

## Privacy

Clients receive command arguments, never the request's text. A client learns who the household's people
are, and which of them asked, only as [above](#integration): IDs and names alone, who asked with that
command alone, and only while the administrator allows it. Forgetting a client or revoking its pairing
takes that back. Context and offers from clients are held in memory.

## Health and fallback

| Health     | Examples              | Behaviour and fallback                                          |
| ---------- | --------------------- | --------------------------------------------------------------- |
| `degraded` | A client reconnecting | Its commands return `core.display.unavailable` until it is back |
| `ok`       | No client connected   | Display sentences are not loaded; nothing else changes          |

## Definition of done

- [x] Declared commands become tools and sentences, and disappear on disconnect.
- [x] Targeting follows the order above, with ambiguity asked about.
- [x] A display in another room never refuses a request, or asks who is speaking, on behalf of the one
      it is for.
- [x] A request a client passes on reaches the other tools that match it and Home Assistant, and the
      client's own answer is said only when none of them understands it.
- [x] A client's question is asked in the character's words and answered by name, part of a name or
      position, and only that client is invoked with the answer.
- [x] A client's refusal is spoken as such and nothing else happens; one that names an outcome is
      worded by the character.
- [x] In a room with no display that has the command, the request reaches Home Assistant, and the
      character says that no display can do it only when that does not understand either.
- [x] Every shipped character has a line for each common outcome, with and without its optional facts.
- [x] A client's outcome keys are pack keys: the panel offers those in its namespace for wording, and a
      key the characters already word is said with their lines.
- [x] A character with no line for a client's own key says its general line, with the client's words.
- [x] Offers are accepted only on the targeted client.
- [x] Who asked reaches only a client the administrator allowed, and only with a command that declared
      it needs it.
- [x] Command, availability and list updates take effect before the next request, stale updates
      are dropped, and a list update recompiles no sentences.
- [x] Ordinals resolve against a list's current order; an unavailable command returns
      `core.display.not_here` with the client's reason, or the client's own outcome.
- [ ] The reference client in `protocol/` exercises every behaviour above in tests; it becomes
      the conformance kit at Surface API 1.0.
