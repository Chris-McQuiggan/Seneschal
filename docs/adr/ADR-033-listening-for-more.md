# ADR-033: Listening for more after a reply

## Status

Accepted

Date: 2026-12-28; accepted 2026-12-31

## Context

People do not say someone's name before every sentence, but they say a satellite's wake word before
every request. Home Assistant lets a reply tell the satellite to listen again. Seneschal uses that
for its own questions; every other reply ends with the satellite waiting for its wake word.

Listening after every reply has a price:

- Home Assistant gives a person up to 15 seconds to begin to speak, and a satellite keeps its music
  turned down for as long as it listens.
- People go on talking to each other, so much of what is heard then is not meant for the assistant.
- Home Assistant does not say whether a request began with the wake word, and "stop" means something
  else in each case.

## Decision

1. **A satellite may listen for more after a reply that asks nothing.** What is said next then needs no
   wake word. The administrator chooses for each satellite: automatic, always or never. A question
   always waits for its answer.
2. **By default, only where it costs little.** Automatic means that the satellite has a display of its
   own, connected now, that can end the wait, and that nothing is playing in the room.
3. **The display ends an empty wait.** Seneschal says how many seconds to give a person to begin. The
   display never cuts off someone who is speaking, and ends the wait at once while it plays something
   itself. One that cannot tell whether someone is speaking must not offer to do this.
4. **Not when nothing is likely to follow.** The satellite stops listening once a conversation is over,
   after thanks and goodbyes, after a request about what is playing or how loud, once a sound was
   ended, and after a failure.
5. **What nothing takes then was not meant for the character.** That is what nobody understands, and
   words such as "carry on" with nothing playing. The character says nothing, a display takes the words
   away and Seneschal forgets them. It answers as usual when it was called by name. When it did not follow
   a request, it listens for that to be said in other words, once.
6. **What the satellite does shows how a request came.** Seneschal follows the satellite's states in Home
   Assistant, and so knows whether it was listening for more or had been woken. "Stop" ends the
   conversation in the first case and is a request like any other in the second.
7. **A wake word said again does no harm.** It is dropped from the request, as a character's name is. A
   name and nothing else is answered by asking what is wanted.

## Consequences

### Benefits

- Several requests in a row are said as they would be to a person.
- Where nothing can end the wait, nobody's music goes quiet for longer without the administrator having
  chosen so.
- Any display client that can control its satellite can offer this. It needs nothing new of Home
  Assistant or the satellite.

### Costs

- The microphone stays open for some seconds after a reply, and what people say to each other meanwhile
  is turned into text. An administrator who does not want that switches it off for the satellite.
- A television or a guest may say something that happens to be a request, and it is carried out.
- A request that nothing takes goes unanswered while the satellite listens for more. A display shows
  what was heard for a moment; without one, people have to say it again.
- A satellite may make its own sound when it stops listening.
- Whether a satellite listens for more depends on what is beside it, so two in one home can differ.
- Seneschal follows the states of the media players around each satellite whose display can end the wait.

## Alternatives Considered

### After every reply, on every satellite

Without something to end the wait, music in the room would stay quiet for up to 15 seconds after each
request.

### Only after questions

What satellites do today. Each of several requests in a row needs the wake word.

### A shorter wait in Home Assistant

The wait is a constant of Home Assistant's, the same for a question and for this. Home Assistant offers no
way to stop a satellite that is listening either, other than making it say something.

### Judging from the voice whether the assistant is meant

It takes a model that hears how something is said, and it errs in both directions. Whether the words are a
request that anything understands is a simpler test, and leaves room for such a model later.
