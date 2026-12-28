# ADR-028: What an LLM may do and see

## Status

Proposed

Date: 2026-12-25

## Context

From v2 an LLM can understand requests that no sentence matches, and write replies (design 5.4,
ADR-005). It differs from everything before it in three ways. It can choose the wrong tool with
confidence. It can state things that are not so. And everything it is to use must be sent to it,
including what was said and what the household has written about a person.

The LLM server is always a separate machine (ADR-013), often one that serves plain HTTP on the home
network, and the same API is offered by services on the internet.

## Decision

1. **Order.** Sentence templates first, then Home Assistant, then the LLM. A request that worked
   without an LLM works the same with one, at the same speed.
2. **Tools.** The LLM may call only tools whose module marks them `llm` in its manifest, with the
   arguments checked like any other call. It never gets a tool that calls a Home Assistant action of
   its own choosing (`ha.call_service`) or speaks in another room (`ha.announce`).
3. **Home Assistant.** The LLM may reword a request as a plain command ("it's too dark in here"
   becomes "turn on the study light"), which goes to Home Assistant's own agent. This is **off by
   default**. When it is on, the command is first recognised without being run (as ADR-026 proposes), and it runs
   only if everything it would act on passes `skill.homeassistant`'s `control` patterns. A command that
   matches one of the household's own sentences is refused, because what it does cannot be seen. By default
   those deny locks, alarm panels, covers, valves and scripts.
4. **What was done is never the LLM's word.** Tools still return outcomes. A reply about an outcome is
   used only if it contains the outcome's facts, as Seneschal formats them; otherwise the pack's line
   is said.
5. **What it is sent.** The request, the recent turns of that conversation, the character's card and
   lore, the world (with only the parts of its lore the conversation is about, when it is long), the room, and, for a person the request is known to come from, their name, notes
   and relationship with the character. Never audio, voice match scores, other people's notes, or a
   secret.
6. **Where it is sent.** One server the administrator names. HTTPS is the default. Plain HTTP is
   allowed only to a private address, once the administrator accepts that what is said can be read on
   the network. A server on a public address is never sent notes or relationships, and the panel says
   that what is said leaves the home.
7. **Guardrails** (ADR-025) are checked by a second, short question to the same server: which topics
   does this reply touch, from the fixed list. A reply that breaks a rule, or whose check does not
   finish in time, is replaced by a pack line.
8. **Text from elsewhere is data.** Names from Home Assistant, recipes, calendars and people's notes
   reach the LLM marked as data. That does not make it immune to instructions hidden in them, so points
   2 and 3 limit what such an instruction could do.

## Consequences

### Benefits

- Turning the LLM off, or losing it, takes away conversation and nothing else.
- The worst a wrong choice can do is limited by the tools offered, not by the model.
- Characters never claim that something was done when it was not.

### Costs

- Each LLM reply takes two calls to the server, so it is slower.
- A request that only an LLM can understand waits for Home Assistant to fail first.
- Requiring every fact in a reply sends some good replies back to the pack's line.
- "It's too dark in here" does nothing until the administrator turns rewording on.
- Plain HTTP on the home network can be read by others on it. The design asked for HTTPS only, which
  few home LLM servers offer without a proxy in front.

## Alternatives Considered

### Home Assistant's own LLM agents

Home Assistant can already use an LLM as a conversation agent. It would know nothing of Seneschal's
characters, lore, people or outcomes, and it would write the reply.

### Give the LLM every tool

More would work. One misunderstanding could then open a door or announce something to the whole house.

### Let the LLM check its own reply in the same call

Faster, but the text that broke the rule would come with its own claim that it had not.

### Send everything to the LLM first

More natural conversation, but slower for every light switch, and nothing would work without it.
