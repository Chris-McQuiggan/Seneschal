# ADR-032: Seneschal's words for what any display may do

## Status

Accepted

Date: 2026-12-28; accepted 2026-12-29

## Context

Under [ADR-009](ADR-009-display-clients-and-surface-api.md) each display client brings the sentences
for its own commands. Most of what people ask of a display is the same on all of them: open the
calendar, look for a video, the second one, next step, go back, turn it down, stop. To say those as
freely as to a person takes many sentences, which each display's project would write, test and
translate again. People would have to know which words which display accepts.

Sentences are also weighed against each other. "Stop" may be for an alarm, a video or a speaker.
"Turn off the kitchen display" is for a display, and "turn off the kitchen" for the lights. Only
Seneschal sees the sentences of every display, of its own skills and of Home Assistant together.

## Decision

1. **Seneschal has the words for what any display may do.** The Surface API includes a catalogue of
   these actions: opening and closing apps, lists and cameras; searching; choosing from the screen and
   moving through it; following a recipe; what is playing and how loud; and ending an alarm. A client
   declares the ones it can do by name alone, and sends the names of its own things: its apps,
   its lists, its recipes.
2. **The catalogue describes no product.** An action belongs in it only if people would ask the same
   of any display that has such a thing. What is peculiar to one display, its client still declares
   with sentences of its own.
3. **The client still decides.** It declares only what its own settings open to voice, and checks
   each request against its own rules. What no display in the room declares goes to whatever else
   understands the words. What is playing and how loud is asked for in the same words of a speaker, in a
   home with no display too: Seneschal puts it to Home Assistant in words that Home Assistant knows.
4. **Replies are shared in the same way.** The catalogue also holds what any display may answer, and
   every shipped character has its own words for each. A client gives such an answer without declaring
   it.
5. **An action is one tool for every display that has it.** The administrator adds words to it, or
   refuses it to a character, once. They can still turn it off for one display.
6. **A sound ends first.** A request that can end a sound, such as "stop", goes to everything in the
   room that may be sounding, before anything that merely plays, and before it ends a conversation.
7. **New actions and replies are additions.** A client that does not know them works as before.

## Consequences

### Benefits

- The same words work on every display, and a better sentence reaches them all without a release of
  their clients.
- A new client has no sentences to write for what is common.
- Words that could be for several things are settled and tested in one place.
- Another language is one project's work.

### Costs

- Seneschal decides what is common. For anything else a client writes sentences, or waits.
- Every shipped character needs lines for each reply in the catalogue.
- A mistake in a shared sentence reaches every display at once.
- What is put to Home Assistant for a speaker depends on its sentences, which any of its releases may
  change.
- A display that another assistant is to control as well needs that assistant to have such words too.

## Alternatives Considered

### Every client brings all its sentences

What ADR-009 first decided. It leaves the hardest part of a natural request, its many wordings, to be
solved again by each display, and no display can see what its words collide with.

### Sentences for clients to copy

Seneschal could publish sentences that each client declares as its own. Each display would then
understand what was known when it was last released, and an administrator would correct a sentence
once for each display.

### Home Assistant's own sentences

Home Assistant has sentences for media players and volume, which a display could be. It has none for
apps, searches, recipes or what is on a screen, and it cannot tell that "stop" is for an alarm there.
What no display takes still goes to it.
