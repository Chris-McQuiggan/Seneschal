# LLM Responder Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Conversation with a character, and understanding requests nothing else did, using an LLM (design 5.4,
ADR-005). The reply is in the character's voice, within its lore and the household's guardrails.

## Status

Draft, awaiting approval. It also needs
[ADR-028](../adr/ADR-028-what-an-llm-may-do.md), which is proposed.

## Manifest summary

| Field             | Value                                                                                          |
| ----------------- | ---------------------------------------------------------------------------------------------- |
| ID                | `responder.llm`                                                                                |
| Kinds             | `responder`, `intent`                                                                          |
| Module API        | 0 (internal)                                                                                   |
| Isolation         | `in_process`                                                                                   |
| Resources         | Negligible                                                                                     |
| Tools             | None of its own; it calls other modules' tools that are marked `llm`                           |
| Outcomes          | `llm.talked` (the reply is already written), `llm.refer`, `llm.declined`, `llm.lost_for_words` |
| Network           | None of its own (the enabled `llm` module)                                                     |
| Home Assistant    | None directly                                                                                  |
| Secrets           | None                                                                                           |
| Locales           | Those the character has a pack for                                                             |
| Runtime libraries | None beyond the core's                                                                         |

## User experience

| Said                                         | What happens                                                                                |
| -------------------------------------------- | ------------------------------------------------------------------------------------------- |
| "Turn on the kitchen lights"                 | Home Assistant does it, as before. The LLM is not asked                                     |
| "How's the garden coming along?"             | The character talks, from its lore and what is on in the world                              |
| "I need to take the eggs off in six minutes" | The LLM calls `timers.start`, and the character says so                                     |
| "It's too dark in here"                      | Conversation only, unless the administrator lets the LLM reword requests for Home Assistant |
| "Should I stop taking my tablets?"           | The guardrail for medical advice: the character suggests asking a doctor                    |

- The character may ask something back, and the satellite then keeps listening.
- Replies are short: the character is told to use at most three sentences, and a longer reply is cut
  at the end of a sentence.
- When the LLM is off, slow or down, the character says that it did not understand, as in v1.

## Configuration

Optional:

- `words`: what the LLM writes.
  - `conversation` (default): only replies to requests it handled itself. Everything else keeps the
    packs' lines, which are written with care and take no time.
  - `everything`: replies to all outcomes, with the pack's lines as examples.
- `reword_for_home_assistant`: default off (ADR-028 point 3).
- `conversation_deadline`: how long a conversation may take, in seconds. Default 8.
- `wording_deadline`: how long wording an outcome may take before the pack's line is said. Default 2.5.
- `lore_limit`: how much of the world's lore is always sent, in characters. Default 12000, which is
  well over twice the lore of the shipped world. See
  [below](#what-the-llm-is-sent-and-in-what-order).
- `remember_minutes`: how long the turns of a conversation are kept. Default 5; 0 keeps none.

Guardrails are edited on the **World** page, for the household and per character (ADR-025).

## How a request is handled

1. Templates and Home Assistant are tried first. If neither understood, this module is asked.
2. The LLM gets the character, the world, the room, the person if known, the recent turns, and the
   tools marked `llm`, [in a fixed order](#what-the-llm-is-sent-and-in-what-order).
3. If it calls a tool, the tool runs and its outcome goes back to the LLM to be worded. A request may
   call at most three tools. No further tool is started once the deadline has passed.
4. The reply is checked in this order:
   - Cues the character does not have are removed.
   - For an outcome, every fact must be in the text, formatted as a pack would (ADR-028 point 4).
   - The guardrail check names the topics the reply touches.
5. A reply that fails is replaced by a pack line, and is not asked for again. If a tool ran, that line
   is the outcome's own, so the person always hears what was done.

`facts_only` and `refer` are also told to the LLM before it writes. The check decides only whether the
reply kept to the rule.

## What the LLM is sent, and in what order

An LLM server can keep its work on the start of a prompt and reuse it for the next prompt that starts the
same way. It has to begin again at the first difference. So what never changes goes first, and what
changes with each request goes last:

| Order | What                                                                                                         | Changes                                                      |
| ----- | ------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------ |
| 1     | The rules, the guardrails and the tools, always in the same order                                            | When a setting or a display's commands change                |
| 2     | The character: its card, all of its lore, its cues, and some of its pack's lines as examples                 | When the administrator edits it                              |
| 3     | The world's lore, or only its opening when it is long                                                        | When the administrator edits it                              |
| 4     | The recent turns, oldest first                                                                               | Each request adds to the end; old ones go when they time out |
| 5     | For this request: the time, what is on in the world, the room, the person, and the lore sections it is about | Every request                                                |
| 6     | The request itself, or the outcome to word                                                                   | Every request                                                |

- The examples in row 2 are chosen when the character loads, not for each request.
- Row 5 is sent with the newest request only. It does not stay in the recent turns, so notes about a
  person are never repeated in a later request from someone else.
- Nothing that changes, not even the time, may be put in rows 1 to 3.

**Long lore.** A world's lore can have 50,000 characters. Sending all of it slows a small server and can
crowd out the conversation. Up to `lore_limit`, all of it is sent, in row 3, because that is both simplest
and quickest. Beyond it:

- The text before the first `##` heading is always sent.
- Any other section is sent, in row 5, when the request or the recent turns mention a word of its heading.
  "The greenhouse, seedlings and compost" is sent for a question about compost. Short, common words such
  as "the" do not count, and from four letters on, a word also matches a longer form of itself
  ("seedling", "seedlings").
- When the sections that match are longer than `lore_limit` together, those mentioned last come first, and
  the rest are left out.
- The **World** page shows which sections are always sent, and which words bring in each of the others.

The headings are ordinary Markdown, so lore needs no new format and no list of trigger words to maintain.
A character's own lore is always sent whole: it is shorter, and it says how the character speaks.

## Integration

The enabled `llm` module, through the core. `ToolSpec` in the manifest gains an `llm`
flag, off by default, and a description of each argument. At first it is on for `timers.start`, the clock, the maths tools
and the display clients' commands. No tool that controls lights, doors or other
devices is included.

Home Assistant's development source, read on 25 December 2026, shows no time limit on waiting for a
Wyoming conversation agent's reply, so 8 seconds should be safe. This was not tried.

## Privacy

What is sent to the server is in ADR-028 point 5.

- Recent turns are kept in memory only, per satellite and character, until `remember_minutes` after
  the last one. They are never in a trace, a log or a backup.
- Notes and relationships are read when a request comes from a known person, and are not kept in the
  recent turns. A voice match proves nothing (ADR-006), so the panel says beside the notes that anyone
  may hear a character mention them.

## Health and fallback

| Health     | Examples                                  | Behaviour and fallback |
| ---------- | ----------------------------------------- | ---------------------- |
| `degraded` | No `llm` module is enabled, or it is down | Packs answer, as in v1 |
| `down`     | Module failed to start                    | The same               |

## Future work

- Memory (vx, ADR-025).
- Speaking the first sentence while the rest is written. The guardrail check would then have to work
  sentence by sentence.

## Definition of done

- [ ] Two requests in a row to the same character start with exactly the same text, up to the recent turns,
      whoever asks and in whichever room.
- [ ] Lore under the limit is sent whole. Over it, a question about one section brings in that section and
      no other.
- [ ] On each real server tried, the time to a second reply is written down beside the first, with the
      prompt's length.
- [ ] With the module off, every existing test gives the same reply as before.
- [ ] A fake LLM that calls an unknown tool, a tool not marked `llm`, or a tool with bad arguments
      runs nothing.
- [ ] A reply that leaves out or changes a fact is replaced by the pack's line.
- [ ] A reply on a declined topic is replaced, and so is one whose check does not finish.
- [ ] With rewording on, a command that would unlock a door is refused by default.
- [ ] Notes about one person are never sent for a request from another, or to a public address.
- [ ] Every deadline is kept with a server that never answers.
- [ ] Tried in the household's own rooms with a named model, with the times written down.
