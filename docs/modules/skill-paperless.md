# Paperless-ngx Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Finding documents by voice, for homes with [Paperless-ngx](https://docs.paperless-ngx.com/) (design
9.3): whether there is one, when it is from, and how many wait in the inbox.

## Status

Draft, awaiting approval

## Manifest summary

| Field             | Value                                                                                                                                              |
| ----------------- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `skill.paperless`                                                                                                                                  |
| Kinds             | `skill`                                                                                                                                            |
| Module API        | 0 (internal)                                                                                                                                       |
| Isolation         | `in_process`                                                                                                                                       |
| Resources         | Negligible                                                                                                                                         |
| Tools             | `documents.find`, `documents.latest`, `documents.inbox`                                                                                            |
| Outcomes          | `documents.found`, `documents.not_found`, `documents.latest`, `documents.inbox`, `documents.inbox_empty`, `documents.no_inbox`, `documents.failed` |
| Network           | `{ "setting": "url" }`, the Paperless-ngx server                                                                                                   |
| Home Assistant    | None                                                                                                                                               |
| Secrets           | `token`                                                                                                                                            |
| Locales           | `en` at first                                                                                                                                      |
| Runtime libraries | None beyond the core's (`aiohttp`)                                                                                                                 |

## User experience

| Said                                          | Tool               | What happens                                                         |
| --------------------------------------------- | ------------------ | -------------------------------------------------------------------- |
| "Do we have a document about the boiler?"     | `documents.find`   | Names up to three with their dates, and says how many more there are |
| "When is the latest letter from the council?" | `documents.latest` | Says the newest one's title and date                                 |
| "How many documents are in the inbox?"        | `documents.inbox`  | Says how many                                                        |

- Only titles, dates and senders are said. What is written in a document is never read aloud.
- Search terms are free speech, so they need a free-speech upstream STT (design 7.1).

**On a display.** Opening a document on a screen is the display client's own command (ADR-009,
[`skill.display`](skill-display.md)), so it works only where a client offers one. This module never
tells a display what to show.

## Configuration

Required:

- `url`: the server's address.
- `token` (secret): the API token of a Paperless-ngx user.

**The user decides what can be heard.** A voice is not proof of who is asking (ADR-006), so anyone in
the house can ask about anything this user can see. The settings say so, and suggest a user of its own
who can see only documents that everyone at home may know about.

The module is off until the administrator switches it on.

## Integration

The [Paperless-ngx REST API](https://docs.paperless-ngx.com/api/), version 10. This was read from its
documentation and source on 25 December 2026 (release 3.6.3), not tried:

- **Find** asks `GET /api/documents/` with `title_search`. If no title matches, it asks again with
  `text`, which also searches what the documents say.
- **Latest** adds the sender when one matches a correspondent, and sorts by the document's date.
- **Inbox** reads `documents_inbox` from `GET /api/statistics/`. It has no value when no tag is marked
  as an inbox tag, which has its own reply.
- The module only reads. It asks for the fields it needs and drops any document text at once.
- Plain HTTP is accepted only to a private address, and only once the administrator accepts that the
  token and the titles can be read on the network. Redirects to another address are refused.

Home Assistant's Paperless-ngx integration has sensors for the counts but cannot search, so it is not
used.

## Privacy

Search terms go to the Paperless-ngx server and nowhere else. Titles can be private, so neither they
nor search terms are written to logs or traces.

## Health and fallback

| Health     | Examples                                    | Behaviour and fallback             |
| ---------- | ------------------------------------------- | ---------------------------------- |
| `degraded` | The last request was too slow               | `documents.failed` after 5 seconds |
| `down`     | Server unreachable, or it refuses the token | `documents.failed` at once         |

## Future work

- "Mark it as done", which removes the inbox tag.
- Asking what a document says, with the LLM.

## Definition of done

- [ ] Each sentence above reaches its tool and gives its outcome, against a fake server.
- [ ] No document text, title or search term reaches a log, trace or metric.
- [ ] A refused token, a slow server and a missing inbox tag each have their own result.
- [ ] Each shipped character has lines for every outcome.
- [ ] Tried against a real Paperless-ngx with a user who can see only some documents.
