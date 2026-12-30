# Display Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Turns what each display client says voice may do into tools, and lets voice accept a client's offers,
without Seneschal knowing anything specific about any client (design 12,
[ADR-009](../adr/ADR-009-display-clients-and-surface-api.md)). For what any display may do, it has the
words ([ADR-032](../adr/ADR-032-words-for-any-display.md)).

## Status

Approved

## Manifest summary

| Field             | Value                                                                                                                                                                                                                                                                                                                                                                                                             |
| ----------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `core.skill.display`                                                                                                                                                                                                                                                                                                                                                                                              |
| Kinds             | `skill`                                                                                                                                                                                                                                                                                                                                                                                                           |
| Module API        | 0 (internal)                                                                                                                                                                                                                                                                                                                                                                                                      |
| Isolation         | `in_process`                                                                                                                                                                                                                                                                                                                                                                                                      |
| Resources         | Negligible                                                                                                                                                                                                                                                                                                                                                                                                        |
| Tools             | One for each action that a connected client says it can do, such as `core.app.open` (the [SDK's guide](../../protocol/surface/README.md#what-any-display-may-do) lists them), and always those for what is playing and how loud, which a speaker can do too; one for each command of a client's own, registered at run time; `core.display.accept_offer` (optional offer kind and name)                           |
| Outcomes          | `core.display.done`, `core.display.said`, `core.display.shown` (not speakable), `core.display.refused`, `core.display.not_here`, `core.display.no_client`, `core.display.ambiguous`, `core.display.which`, `core.display.no_such_item`, `core.display.no_offer`, `core.display.unavailable`; the [common ones](#integration); the outcome keys clients declare, used as they are, their own under their namespace |
| Network           | None (clients connect to the core)                                                                                                                                                                                                                                                                                                                                                                                |
| Home Assistant    | None                                                                                                                                                                                                                                                                                                                                                                                                              |
| Secrets           | None (clients' pairing tokens are the core's)                                                                                                                                                                                                                                                                                                                                                                     |
| Locales           | `en` for the actions and for naming a display; for a client's own commands, those it declares sentences for                                                                                                                                                                                                                                                                                                       |
| Runtime libraries | None beyond the core's                                                                                                                                                                                                                                                                                                                                                                                            |

## User experience

- In a room with a display, people say what they would to somebody in front of it, in the same words
  whichever display it is: "open the calendar", "look for bike repairs on YouTube", "the second one",
  "next step", "how much butter do I need", "turn it down a bit", "close that". What only one display
  can do works too, with the sentences its client supplies. What is said freely, such as what to
  search for, needs a free-speech upstream STT (design 7.1).
- "Stop" ends the alarm on whichever display in the room has one; with none, the video or music on the
  display; and with neither it goes to Home Assistant.
- "Start the timer" accepts a timer the display is offering, such as a recipe step's. With two on
  offer, "start the pasta timer" or "start the twelve minute timer" says which, and "start the timer" is
  answered with "Which would you like: pasta or five minutes?".
- "On the kitchen screen" or "in the kitchen", before or after a command, sends it to the kitchen's
  display from elsewhere.
- What can be said follows what is on screen. What it shows to choose from can be said by name, by its
  place ("open the second one", "the last video") or by a part of its name ("the Halfords one"). A
  command that does not apply to this screen is answered with the display's reason.
- "Open the fifth one" with three on the screen is answered with "There are only 3".
- "Turn it up", "volume five" and "carry on" work for the speaker in a room just as for a display, in a
  home with no display too, and so does "stop" when the display there has nothing to stop. When nothing
  is playing on either, the character says so. "Open the pancake recipe" in a room with no display is
  answered with "no display here can do that".
- "Next" and "go back" are for what is on the screen first, then for what is playing.
- "Open the lasagne", "what's on the shopping list" and "what's for dinner" may be for the home. They are for a
  display only when neither another skill nor Home Assistant understands them.
- A step and its ingredients are read out in full: "1½ tbsp" is "one and a half tablespoons", and "200°C/180°C
  fan" is "200 degrees or 180 degrees fan".
- "Play lasagne" that fits two videos is answered with "Which would you like: Beef lasagne or
  Vegetable lasagne?"; "the beef one" plays it. So is "open the calendar" on a display with two.
- The administrator sees each client's commands on the **Display clients** page, with what to say for
  them, and can switch any of them off for voice in Seneschal as well. On the **Modules** page they can
  add sentences for an action, which every display then has.

## Configuration

Optional:

- `disabled_commands`: per client, commands Seneschal will not offer to voice.
- `tell_who`: the clients told who asked, for the commands that need it. None by default.

## Integration

The Surface API (`protocol/surface/`), at 0.x until the v1 release
([ADR-019](../adr/ADR-019-api-versioning.md)):

- **Actions.** What any display may do is a catalogue in the SDK (`ACTIONS`), with sentences in this
  module's sentence file. A client declares one by its ID alone. It is then one tool for every client
  that has it, with the action's ID, and there while one does; those for what is playing and how loud are
  always there, for the home's speakers. Its lists are matched by what all clients
  have in theirs together, and what was said is then looked up in the list of the client it is for. A
  recipe may be said in any words where a client's list takes any.
- **What may be for the home** is [tried last](intent-templates.md#integration), so nothing that a household has
  a sentence or a device for is taken over: a recipe by its name alone, and what is on a list or planned for a
  meal. A client passes on what it does not find. The reply is then as if it had not been asked.
- **Declarations.** For anything else, a client declares commands of its own (ID, argument schema, sentence
  templates per locale, result outcomes with a neutral line per locale). Command `id` of client
  `instance` becomes the tool `core.display.<instance>.<id>`, with the instance's name in lower case and
  `_` for `-`, validated like a declared one; its
  sentences go to `core.intent.templates`, each also with "on the <display>" before or after it, in the
  languages this module has a sentence file for. A client that
  disconnects keeps its commands for a minute, answering `core.display.unavailable`, so that a
  reconnect does not send its sentences to Home Assistant meanwhile; then they are removed.
- **Targeting.** The client the request names, by the name the administrator gave it or else its room's,
  alone or with a word for a display ("in the kitchen", "on the kitchen screen", "pause the kitchen
  display"); else the client paired with the requesting satellite; else
  the one in the request's room; with no room known (a typed request), the only client that can do
  it. A client can do it when it has the command and, in its lists, what the request names. Of several,
  one that can do it now is meant: "pause" is for the one that plays. When that leaves several,
  the outcome is `core.display.ambiguous`, which lists them and asks which (design 6.5): the answer may
  give a display's name, its room's as above, or its place among those named.
  When no client named or in the room can do it, the request is passed on, and `core.display.no_client` is
  said only if nothing else understands it (`Outcome.yields`). For what is playing and how loud, that is
  `core.media.nothing_playing`, and any room of the home may be named.
- **Ending a sound.** `core.sound.silence` runs on every client in the room that has it, or on the one
  named, and the first that ended something answers. The tool says `silences`, so the router tries it
  before what only plays, and before "stop" ends a conversation (design 3.3).
- **What people ask last.** After an action about what is playing or how loud, one that ends a sound, and
  the screen going off, the satellite does not listen for more (design 6.5): the catalogue says which, and
  which replies, such as a video that starts. A display's own commands never say so.
- **Each display's own tools.** Displays of one product declare the same sentences for commands of their
  own, so a request matches each one's tool. Only that of the display it is for runs (`SelectiveTools`): what a character
  may do and who must be known are asked about that one alone. The tools say `shared`, so that
  sentences they have in common are no problem.
- **Invocation.** The tool sends `command.invoke` with the arguments; the client checks it against
  its own rules and returns a result: done with facts, shown, refused, passed on, or a question. A
  refusal may name an outcome with its facts (`core.recipe.last_step`), so that the character words it, and
  give a reason for when it cannot; one with only a reason is `core.display.refused`.
- **Passing on.** A client passes a request on with the result `passed`, for "stop" with nothing
  playing. An action that may be for something else in the room, and a command declared with `passes`, do
  so themselves while they are not available and while their client is gone. The router then tries the
  request's other tools and Home Assistant, which has [its own words](skill-homeassistant.md#integration)
  for some of them. The client's outcome or reason is said only when none of them understands it. A refusal
  goes no further.
- **Names.** A list's value is meant by any of its names, in any case, with or without accents and
  punctuation, with numbers as words or digits, without what is in brackets, and by the main part of a
  title ("Blade Runner" for "Blade Runner: The Final Cut"). The words of a request are looked up in the
  client's list each time, so a list that has just changed is what counts.
- **What is on the screen.** The list `item` also takes places ("the second one", "number two", "the
  last video"), the start of a long name (four words or more) and a part of a name with a word for
  what it is ("the Halfords one", "the video about the puncture"). A whole name comes before a place, and a
  place before a part. "The last song" is the one before while something plays, and otherwise the last on a
  screen that shows any. A place with nothing there gives `core.display.no_such_item`, with how many there
  are.
- **Questions.** For a request that fits several values, `core.display.which` asks which before the
  client is invoked. The result `ask` does the same for what only the client knows: it names an argument
  and 2 to 10 choices, and may give an outcome of its own for the question. Up to three things on the
  screen are named, and more are said to be on the screen. "The second one" is then the second of those named,
  or the second on the screen. The answer invokes the command on the same client with the choice's value.
- **Who asked.** A command may declare `person`: it needs to know who asked, such as to open that
  person's own app. `command.invoke` then carries the person's ID and name, if the administrator turned
  that on for this client and somebody is known, by voice or because they said so. Otherwise the command
  runs without it: nobody is asked who they are. A client that may be told can also ask who there is, so that
  its own settings can say which of its people each one is. Its settings page may ask the same over HTTPS,
  without connecting. It is context, never permission
  ([ADR-006](../adr/ADR-006-speaker-identification.md)).
- **Context.** The client's reported context fills arguments of its own commands: one the request leaves
  out takes the context's value of the same name. An action comes without it ("close that" has no
  `app`), since the client knows what is on its screen.
- **Dynamic content.** While connected, a client may send updates as its screen changes:
  - `commands.update`: add, change or remove commands; their tools and sentences follow.
  - `commands.availability`: mark commands available or not on the current screen. An
    unavailable command still matches, so that the character can say why, and returns
    `core.display.not_here` with the client's reason instead of being invoked, or the outcome the client
    gives for it (`core.recipe.none_open`).
  - `lists.update`: replace the values of a list its sentences use, such as `{recipe}`, or `{item}`
    for what is on the screen.

  Each update carries a sequence number; the latest wins and stale ones are dropped. Lists are
  matched at run time, so a list update recompiles no sentences; a commands update recompiles
  them, before the next request. A match gives the words said, and the client's list then gives the
  value they stand for, as the type its argument declares. Limits on commands, lists and update rate are the core's (`seneschal_surface`), and a
  client over them is told so and keeps its previous vocabulary.
- **Offers.** `core.display.accept_offer` sends `offer.accept` for an open offer of the targeted
  client, which carries it out. A timer on offer comes before a new one of
  [the timers' own](skill-timers.md), so "start the pasta timer" asks for how long only when none by that
  name is on offer. Its sentences ask for the kind `timer` ("start the timer") or any kind
  ("accept the offer"), and may name one, by its names or how long it lasts. When several fit and differ
  in either, `core.display.which` asks; otherwise the newest is meant.
- **Words.** A client's outcome keys are response-pack keys, used as they are. What any display may
  answer or refuse is in the same catalogue (`REPLIES`, in the
  [SDK's guide](../../protocol/surface/README.md#replies)): every shipped character has lines for each, and a
  result names one without declaring it. For anything else a client declares a key of its own, which
  begins with the namespace it gives in `hello`, such as `skyhold.not_allowed`.
- **Amounts.** A recipe's step and ingredients come as the screen shows them. The catalogue marks those facts,
  and their fractions, units, degrees and ranges are said in full, for a request in English.
- **What a display did is said as of a speaker.** A client that paused, skipped or changed the volume and
  names no outcome gets the one that a speaker gets (`core.ha.done.paused`), so a line written for one is
  said of both. The same goes for a sound that ended (`core.sound.stopped`). Anything else without an
  outcome is `core.display.done`.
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

Clients receive command arguments, not the request's text, which only
[the display surface](surface-display.md#privacy) may send. A client learns who the household's people
are, and which of them asked, only as [above](#integration): IDs and names alone, who asked with that
command alone, and only while the administrator allows it. Forgetting a client or revoking its pairing
takes that back. Context and offers from clients are held in memory.

## Health and fallback

| Health     | Examples              | Behaviour and fallback                                          |
| ---------- | --------------------- | --------------------------------------------------------------- |
| `degraded` | A client reconnecting | Its commands return `core.display.unavailable` until it is back |
| `ok`       | No client connected   | Only the words that are for speakers too are loaded             |

## Definition of done

- [x] Declared commands become tools and sentences, and disappear on disconnect.
- [x] An action any display may do is understood in Seneschal's own words once a client declares its ID,
      and by none before. Each example in the catalogue reaches its action, and requests that are for the
      home, a speaker or a timer reach none.
- [x] What may be for the home reaches a display only when Home Assistant does not understand it, and changes
      nothing about the reply when the display does not know it either.
- [x] A step and its ingredients are said with their amounts in full, and names and titles as they are.
- [x] Two displays share an action's tool, each with its own names for things; switched off for one, it
      still works for the other.
- [x] One "stop" ends the sound on every display in the room, before a video, music or a conversation.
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
- [x] What is playing and how loud is asked for in the same words of a display and of a speaker, with or
      without a display in the home. A page, or a recipe's step, is never taken for the next track.
- [x] Every shipped character has a line for each reply in the catalogue, with and without its optional
      facts.
- [x] A client's outcome keys are pack keys: the panel offers those in its namespace for wording, and a
      key the characters already word is said with their lines.
- [x] A character with no line for a client's own key says its general line, with the client's words.
- [x] Of several displays that could, one that can do it now is asked before one that cannot.
- [x] Offers are accepted only on the targeted client.
- [x] Who asked reaches only a client the administrator allowed, and only with a command that declared
      it needs it.
- [x] Command, availability and list updates take effect before the next request, stale updates
      are dropped, and a list update recompiles no sentences.
- [x] An unavailable command returns `core.display.not_here` with the client's reason, or the client's own
      outcome.
- [x] What is on the screen is chosen by name, by place in its current order and by a part of a name;
      several that fit are asked about, and a place with nothing there says how many there are.
- [x] One of several offers is accepted by its name or length, or asked about.
- [x] A display is called by its name or its room's, before or after the command. The administrator
      gives the name, which counts from the next request on, and no two displays share one.
- [ ] The reference client in `protocol/` exercises every behaviour above in tests; it becomes
      the conformance kit at Surface API 1.0.
