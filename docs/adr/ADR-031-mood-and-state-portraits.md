# ADR-031: A portrait for each mood and state

## Status

Accepted

Date: 2026-12-28; accepted 2026-12-29

## Context

A display shows one portrait, whatever is going on. A character looks the same while nobody talks to it,
while it listens, while it thinks, and when it tells a joke or gives bad news.

Seneschal already knows what a face would show. It tells each display what the assistant is doing: `idle`,
`listening`, `thinking` or `speaking` ([ADR-010](ADR-010-avatar-vrm-and-performances.md)). A character's
lines carry its mood too, as cues such as `[smile]`, `[puzzled]` and `[sad]` (design 6.3). The core reads
the cues and removes them, and in v1 nothing else uses them.

ADR-010 plans full expressions with an animated model and a timeline for each reply, in vx. That needs
speech timings and a model that few administrators have. A few more pictures need neither.

## Decision

1. **A picture for each state and each mood, by its name.** A character may have more portraits, each in
   `portraits/<name>.webp` in its folder and archive. The file's name is the whole of the mapping:
   - A state's name (`idle`, `listening`, `thinking` or `speaking`) is the picture for that state. A state
     that the Surface API gains later can have one in the same way.
   - Any other name is a mood, which is the name of a cue: `portraits/smile.webp` goes with `[smile]`. Cues
     with a colon, such as `[gesture:bow]`, are not moods.
   - A cue with a state's name, such as `[thinking]`, uses that state's picture.
2. **Which one is shown.** While the character speaks, it is the picture for the reply's mood, or else the
   one for `speaking`. In every other state it is that state's. Where there is none, it is `portrait.webp`,
   which stays the character's ordinary face and the one shown everywhere else. So each picture is optional,
   and a character with none looks as it does today.
3. **The same rules as the portrait.** Each picture is WebP of at most 1 MiB, and the panel accepts PNG
   and JPEG as it does for the portrait. A character has at most 16, states and moods together, and needs
   `portrait.webp` to fall back on. An archive may then hold 20 MiB in all, where 5 MiB is the most now. The
   archive's `schema_version` stays 1 if this is built before the first release, and is raised if it is
   built after it.
4. **One mood for each reply.** It is the first cue in the reply that the character has a picture for, or
   none. A picture that changed part-way through a reply would need the timings that v1 does not have.
5. **What a display is told.** These are additions to the Surface API, for `avatar` clients, and a client
   that ignores them works as before:
   - `assistant.character` gains `portraits`, an object from each name to its picture's path, so that a
     client can fetch them before they are needed. The paths work as `portrait` does: the client's token
     fetches them, and a path changes when its picture does.
   - `assistant.state` gains `mood` when the state is `speaking`: a name from `portraits`, or null.
   - `assistant.character` is sent when a request arrives, as well as with its answer. The character seen
     thinking is then the one who was asked.
6. **How a client shows them.** A mood lasts as long as that one `speaking` state. How the client moves
   between the pictures is its own choice, and so is leaving out one that would be seen for only a moment.
   It still shows in its own way that the assistant is listening, such as with a light or a word: a character
   may have no picture for that, and two pictures can look alike.
7. **Announcements too.** A finished timer or another line that the core announces in a character's words
   carries that line's mood. An announcement that is not the core's has none.
8. **Nothing about a person decides.** A state is what the satellite and the core are doing. A mood is what
   the pack's author, or later the LLM, wrote for the character. It is never worked out from a person's
   voice, words or face. It is kept in memory until the reply is spoken, and is in no log, trace or metric.
9. **In the panel.** The character's page lists the four states, then the moods its lines use and how many
   lines use each. It shows which have no picture yet. Each can be added, replaced, removed and previewed
   there. Any other mood can be added by name.
10. **With an LLM (v2).** The LLM is told the character's moods, and may use only those.

## Consequences

### Benefits

- A character looks as it sounds, on any display and on small hardware.
- Its face shows that it heard, before it says anything.
- Lines already written work at once: the shipped characters use three moods that suit a picture.
- Pictures can be added one at a time.
- An animated model can use the same cues later, and a display without one keeps the pictures.

### Costs

- The pictures must look like the same character, in the same pose and framing, or the change jars. The
  states matter most here, because they change several times in each exchange.
- The shipped characters need up to 35 more pictures, with their licence: the four states, `smile`,
  `puzzled` and `sad`, for five characters. Until they are made, those characters keep one portrait.
- A character's archive can be up to four times as large as now.
- Each display client has to be changed to show them.
- Which character was called is known only once the words arrive. Where several answer in one room, the one
  seen listening is the last who answered there, as the portrait is now.
- `[nod]`, the most used cue, is a movement. It stays without a picture unless someone adds one.

## Alternatives Considered

### Wait for the animated avatar

It would show more, but it is vx, and it needs a model for each character.

### A fixed list of moods

A client could prepare for them all, but a character's author could not add one, and most characters would
leave most of them empty.

### Separate folders for states and moods

No cue could then share a state's name. Sharing one does no harm, because both mean the same face, and an
author has one folder to fill.

### Have the core say which picture to show

A client would not need the order in point 2. But the core would have to say it again whenever the character
changes during a state, and a client that shows a mood in another way, such as by colour, would not know it.

### Send the mood with the character, before the reply is spoken

One message fewer to change, but the face would change while the character is still thinking.

### Send every cue with its place in the text

The client could change the picture part-way through a reply, but nothing tells it when each word is
spoken until vx.

### Let an LLM name the mood of each finished reply

It would suit lines that have no cue, but it needs an LLM, adds a wait to every reply, and would overrule
what the line's author wrote.
