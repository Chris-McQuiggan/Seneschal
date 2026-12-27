# SparkyFitness Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Logging to the diary of the person who speaks, for homes with
[SparkyFitness](https://github.com/CodeWithCJ/SparkyFitness) (design 9.3): water, weight and saved
meals.

## Status

Draft, awaiting approval

## Manifest summary

| Field             | Value                                                                                                                                                                                                                              |
| ----------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `skill.sparkyfitness`                                                                                                                                                                                                              |
| Kinds             | `skill`                                                                                                                                                                                                                            |
| Module API        | 0 (internal)                                                                                                                                                                                                                       |
| Isolation         | `in_process`                                                                                                                                                                                                                       |
| Resources         | Negligible                                                                                                                                                                                                                         |
| Tools             | `fitness.log_water`, `fitness.log_weight`, `fitness.log_meal`, `fitness.water_today`                                                                                                                                               |
| Outcomes          | `fitness.water_logged`, `fitness.weight_logged`, `fitness.weight_unlikely`, `fitness.meal_logged`, `fitness.meal_not_found`, `fitness.water_today`, `fitness.no_account`, `fitness.failed`; the core's `ask.person` and `person.*` |
| Network           | `{ "setting": "url" }`, the SparkyFitness server                                                                                                                                                                                   |
| Home Assistant    | None                                                                                                                                                                                                                               |
| Secrets           | One API key per person                                                                                                                                                                                                             |
| Locales           | `en` at first                                                                                                                                                                                                                      |
| Runtime libraries | None beyond the core's (`aiohttp`)                                                                                                                                                                                                 |

## User experience

| Said                                                     | Tool                  | What happens                                    |
| -------------------------------------------------------- | --------------------- | ----------------------------------------------- |
| "I've had a glass of water", "log half a litre of water" | `fitness.log_water`   | Adds it to today                                |
| "Log my weight, 70 kilos"                                | `fitness.log_weight`  | Sets today's weight                             |
| "Log porridge for breakfast"                             | `fitness.log_meal`    | Logs one serving of the saved meal of that name |
| "How much water have I had today?"                       | `fitness.water_today` | Says today's total                              |

- The person comes from the voice, or from what they say ("log my weight, it's Sam"). With neither,
  the character asks who it is (design 7.3).
- The reply names the person, so that an entry in the wrong diary is noticed: "Half a litre, Sam."
- A weight more than 10% from the last one is not logged. The character says what it heard, and the
  person can enter it in the app.
- A weight is never said unless the person has just said it, and there is no question that reads one
  out.
- Only meals already saved in SparkyFitness can be logged. Guessing what is in a meal is not a job for
  a voice command.

## Configuration

Required:

- `url`: the server's address.
- For each person, on their page under **People**: an API key they make in SparkyFitness, with full
  access. It is a secret, kept and deleted with the person, and never in an export.

Optional:

- `glass_ml`: what "a glass" is. Default 250.

A person with no key gets `fitness.no_account`. The module is off until the administrator switches it on.

**What each tool needs** of the person is `any`: matched or claimed. The administrator can require a
matched voice instead (design 7.3). Neither proves who is speaking (ADR-006): someone who sounds like
Sam, or says they are, can add to Sam's diary.

## Integration

The SparkyFitness API, with the person's key as a bearer token. This was read from its source on 25
December 2026 (release 1.14.1), not tried:

- **Water**: `POST /api/v2/measurements/water-intake/custom` with the day and millilitres.
- **Weight**: `POST /api/measurements/check-in` with the day and kilograms. The last weight comes from
  `GET /api/measurements/check-in/latest-on-or-before-date`.
- **Meals**: `GET /api/meals/search`, then `POST /api/food-entry-meals`. Exactly what a saved meal needs
  when it is logged is to be tried before this tool is built.
- **Today's water**: `GET /api/daily-summary`.
- The day is the one in Home Assistant's time zone.
- SparkyFitness warns that releases may break compatibility. An answer the module does not understand is
  `fitness.failed`, and the panel names the version.
- A request that gets no answer is not sent again, because it may have been logged.
- Plain HTTP is accepted only to a private address, and only once the administrator accepts that the
  keys and entries can be read on the network. Redirects to another address are refused.

**A new part of the module API**: a secret per person. A module declares one, the People page shows a
field for it, and the core passes the module only the key of the person a request is for.

### Why not SparkyFitness's Home Assistant integration

It logs water and weight, but serves one account per Home Assistant, so it cannot keep the household's
diaries apart.

## Privacy

These are health data. They go only to the household's SparkyFitness server, over the person's own key.
Amounts, weights and meals are never written to logs, traces or metrics, and the module keeps nothing.
Replies are heard by whoever is in the room.

## Health and fallback

| Health     | Examples                                   | Behaviour and fallback                                                            |
| ---------- | ------------------------------------------ | --------------------------------------------------------------------------------- |
| `degraded` | One person's key is refused or has expired | Theirs gives `fitness.failed`; others work. The panel says whose, but logs do not |
| `down`     | Server unreachable                         | `fitness.failed`                                                                  |

## Future work

- Undoing the last entry.
- Workouts, medicines and fasting.

## Definition of done

- [ ] Each sentence above reaches its tool and logs to the right person, against a fake server.
- [ ] A request from one person never uses another's key, including after "it's Sam" is refused.
- [ ] An unlikely weight is not logged.
- [ ] No amount, weight, meal, name or key reaches a log, trace, metric or export.
- [ ] Deleting a person deletes their key.
- [ ] Each shipped character has lines for every outcome.
- [ ] Tried against a real SparkyFitness with two accounts.
