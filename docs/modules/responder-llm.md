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
- `remember_minutes`: how long the turns of a conversation are kept. Default 5; 0 keeps none.

Guardrails are edited on the **World** page, for the household and per character (ADR-025).

## How a request is handled

1. Templates and Home Assistant are tried first. If neither understood, this module is asked.
2. The LLM gets the character, the world, the room, the person if known, the recent turns, and the
   tools marked `llm`.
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

- [ ] With the module off, every existing test gives the same reply as before.
- [ ] A fake LLM that calls an unknown tool, a tool not marked `llm`, or a tool with bad arguments
      runs nothing.
- [ ] A reply that leaves out or changes a fact is replaced by the pack's line.
- [ ] A reply on a declined topic is replaced, and so is one whose check does not finish.
- [ ] With rewording on, a command that would unlock a door is refused by default.
- [ ] Notes about one person are never sent for a request from another, or to a public address.
- [ ] Every deadline is kept with a server that never answers.
- [ ] Tried in the household's own rooms with a named model, with the times written down.
