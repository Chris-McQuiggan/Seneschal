# <Module Name> Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

What the module does and why it exists.

## Status

Draft, awaiting approval | Approved | Built (v1, v2 or vx) | Experimental

## Manifest summary

| Field             | Value                                                                        |
| ----------------- | ---------------------------------------------------------------------------- |
| ID                | Dotted ID, such as `skill.mealie`                                            |
| Kinds             | `stt` \| `tts` \| `speaker_id` \| `intent` \| `responder` \| `skill` \| …    |
| Module API        | The version it was written for (internal until third-party modules; ADR-019) |
| Isolation         | `in_process` or `companion`                                                  |
| Resources         | Expected memory                                                              |
| Tools             | For skills: each tool's ID, with its arguments and results in brief          |
| Outcomes          | Outcome keys it may produce, with their facts                                |
| Network           | Hosts contacted, as declared in the manifest's `network`                     |
| Home Assistant    | Domains and services it may call, or none                                    |
| Secrets           | Names of the secrets it reads, or none                                       |
| Locales           | Languages its sentence templates and text come in                            |
| Runtime libraries | Third-party runtime dependencies and models (each needs a register entry)    |

## User experience

What a household member can now say or do, and what the administrator sees in the admin panel.

## Configuration

The settings model, from which the admin panel builds the form. Mark which settings are secrets;
secrets are stored encrypted and are never logged.

Required:

- Setting

Optional:

- Setting

## Integration

External system, API or protocol, and links to its current official documentation.

## Privacy

What personal data the module reads, stores or sends (voice audio, embeddings, a person's
accounts), for how long, and where. "None" if it handles none.

## Health and fallback

| Health     | Examples | Behaviour and fallback |
| ---------- | -------- | ---------------------- |
| `degraded` |          |                        |
| `down`     |          |                        |

## Future work

- Enhancement

## Definition of done

- [ ] Requirement
