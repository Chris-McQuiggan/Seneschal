# Feedback Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

When a character gets something wrong, anyone in the household can say so there and then. The
administrator gets what was said, what happened, and what the person expected, instead of hearing
later that "it doesn't work".

## Status

Approved

## Manifest summary

| Field             | Value                                                                                                                                                                    |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| ID                | `core.skill.feedback`                                                                                                                                                    |
| Kinds             | `skill`                                                                                                                                                                  |
| Module API        | 0 (internal)                                                                                                                                                             |
| Isolation         | `in_process`                                                                                                                                                             |
| Resources         | Negligible                                                                                                                                                               |
| Tools             | `core.feedback.report` (what was expected, if said)                                                                                                                      |
| Outcomes          | `core.feedback.ask` (what was heard); `core.feedback.sent`; `core.feedback.cancelled`; `core.feedback.error.nothing` (no recent request); `core.feedback.error.not_kept` |
| Network           | None                                                                                                                                                                     |
| Home Assistant    | A notification to one device the administrator chooses, if any                                                                                                           |
| Secrets           | None                                                                                                                                                                     |
| Locales           | `en` in v1                                                                                                                                                               |
| Runtime libraries | None beyond the core's                                                                                                                                                   |

## User experience

> **Sam:** Turn on the lamp.
> **Isabeau:** The hall lamp is lit.
> **Sam:** That's not what I meant.
> **Isabeau:** I heard "turn on the lamp". What should I have done?
> **Sam:** The one in the kitchen.
> **Isabeau:** Noted. I have left word for whoever runs this house.

- **Starting one:** "that's wrong", "that's not what I meant", "that's not what I asked for",
  "report a problem", "send feedback". "I wanted the kitchen lamp" after one of these is taken as
  the answer, without asking.
- **It reports the last request** on the same satellite or chat, from the last five minutes.
  With none, the character says there is nothing to report.
- **The answer can be anything.** It is kept as it was heard and never acted on, however many requests it
  sounds like. "Never mind", or no answer, sends nothing.
- **It does not put the mistake right.** The person asks again as usual.
- Grumbles that are not about a request, such as "you're useless", stay small talk.

**In the panel,** a **Feedback** page lists each report, newest first, with a count of new ones in
the menu:

| Part                                          | From                                                                |
| --------------------------------------------- | ------------------------------------------------------------------- |
| What was said, and what the person expected   | The request and the answer, as speech-to-text heard them            |
| What the character replied, and what was done | The reply, and the tool and its outcome                             |
| When, which character, and which room         | The request                                                         |
| Who                                           | The person, only if their voice was matched or they said their name |

From a report the administrator can open the request's trace, try the sentence again, or give it a
meaning on the **Phrases** page, then mark it done or delete it.

## Configuration

Optional:

- Whom to tell in Home Assistant: a notification says there is new feedback, and from which
  character. It holds none of the words, since it may pass through the phone maker's servers. None by
  default; the panel's count is always there.
- How long reports are kept: 30 days by default, set with the other periods on the **General** page.
  The newest 1,000 are kept at most.

## Integration

- **Asking back** (design 6.5) today takes a value the core can check, such as a room. This adds a
  question whose answer is any words, with the same limits: 30 seconds, one turn, one at a time.
- **The notification** uses Home Assistant's
  [notify entities](https://www.home-assistant.io/integrations/notify/), called as Seneschal's own
  user.

## Privacy

- Requests are otherwise not kept in words. The last exchange of each satellite or chat is held in
  memory for five minutes, so that it can be reported or its reply said again (design 6.5), and then
  dropped.
- A report is kept only because someone asked for it. It is encrypted, deleted after its time, and
  left out of telemetry, logs, settings exports, snapshots and backups. Reading reports is in the
  audit log. The person is kept by ID, so a report no longer names someone who was removed.
- No audio is kept. Reports stay in the house: none go to the Seneschal project.
- Everyone who uses a satellite can hear the last request repeated, for five minutes.

## Health and fallback

| Health     | Examples                                          | Behaviour and fallback                       |
| ---------- | ------------------------------------------------- | -------------------------------------------- |
| `degraded` | The chosen notification fails                     | The report is still in the panel             |
| `down`     | Secrets are locked, or the module failed to start | The character says it could not be passed on |

## Future work

- With the LLM (v2), suggesting a fix, such as a phrase, for the administrator to accept.

## Definition of done

- [x] A complaint after a request makes a report with everything in the table.
- [x] "Never mind", silence, and a complaint with no recent request keep nothing.
- [x] The expected action is never carried out from the answer.
- [x] Reports are encrypted, go after their time, and appear in no log, trace or telemetry.
- [x] A notification holds none of the words.
- [x] Each shipped character has lines for every outcome.
