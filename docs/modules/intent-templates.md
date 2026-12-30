# Template Intent Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Matches a transcript to a tool call using sentence templates, so that Seneschal's own tools
answer exact, known requests quickly; anything it does not match goes to Home Assistant's agent
(design 3.3, 9.1).

## Status

Approved

## Manifest summary

| Field             | Value                                                                       |
| ----------------- | --------------------------------------------------------------------------- |
| ID                | `core.intent.templates`                                                     |
| Kinds             | `intent`                                                                    |
| Module API        | 0 (internal)                                                                |
| Isolation         | `in_process`                                                                |
| Resources         | A few MB of compiled templates                                              |
| Tools             | None (it calls other modules' tools)                                        |
| Outcomes          | None                                                                        |
| Network           | None                                                                        |
| Home Assistant    | None directly; lists of areas and floors come from the core's registry copy |
| Secrets           | None                                                                        |
| Locales           | `en` in v1                                                                  |
| Runtime libraries | `hassil`                                                                    |

## User experience

- "Set a timer in the kitchen for ten minutes" or a display's own command is understood exactly.
- The administrator sees every sentence per tool on the **Modules** page, and can add their own. What
  displays may be asked is there while one of them can do it.
  The **Phrases** page tries a request to see which tool and arguments it gives. Trying runs
  nothing. A sentence that
  could never call its tool (a list or rule that does not exist, or an argument the tool lacks or
  still needs) is refused with the reason.

## Configuration

Optional:

- The administrator's sentences are files, `sentences/<locale>/*.json` in the data directory. The
  panel writes `panel.json` there and shows the others, which are edited by hand and read at the
  next start. Backups include them all.
- `disabled_tools`: tools whose sentences are not matched (their requests then go to Home
  Assistant).

## Integration

[hassil](https://pypi.org/project/hassil/) templates, the format Home Assistant's own intents use,
written as plain JSON with hassil's structure (`intents`, `lists`, `expansion_rules`; ADR-014). An
intent's name is the tool ID it calls, and its slots are the tool's arguments. A module ships its
sentences as `sentences/<locale>.json` in its package.

- **Sources:** each installed module's sentence files per locale; each display client's declared
  sentences (design 12); the administrator's custom sentences.
- **Lists:** areas and floors from Home Assistant's registries (`{area}` and `{floor}`, each
  name and alias giving the area's or floor's ID; an area's own name wins over another area's
  alias), the names of the people on the **People** page (`{person}`, each giving the name as it is written
  there), and lists a module or client declares. A client's lists can change while it is connected (design 12);
  an update recompiles no sentences, and a list that has not changed is not built again.
- **Changes:** nobody is answered while sentences are parsed, so a file stays parsed when another changes. A
  display client that connects or declares other commands, a renamed area or a new sentence of the
  administrator's costs only its own.
- **Expansion rules:** a file may use those of another. A rule that no file has matches nothing, and is named
  in the problems with the file that uses it.
- **Regions:** a language's sentences are also those of its regions: a request in `en-GB` matches the
  sentences of `en` and any of `en-GB`'s own, whose lists and expansion rules replace those of the same name.
- **Politeness:** no sentence needs to allow for "good morning", "thank you", "could you", "please" or "for
  me". A request is matched without such words around it first, and then as it was said, so that a wildcard
  takes in no "please" and a sentence that has such words of its own is still heard. The same is so for the
  administrator's phrases. The words are listed per locale.
- **Numbers** are often written joined to the word after them. "A 10-minute timer" is matched as "a 10
  minute timer" first, and then as it was written; a wildcard keeps what was written ("7-up").
- **Ranges:** a range of numbers, which can be said in words or in digits, holds at most 2,000 of them.
  Every number is worked out in words when a range is first used, and nobody is answered meanwhile: a
  hundred thousand take seconds. A source with a longer one, or with one that runs from the higher
  number to the lower, is left out like any other mistake. A longer range in a file is marked
  `"words": false` and matches digits only.
- **Claims:** "it's {person}", "this is {person}" and "I'm {person}" are accepted before or after
  any sentence, per locale, and give the request a claimed person (design 7.3). The same phrases,
  or the name alone, answer "who's asking?".
- **Answers:** while a question is pending (design 6.5), the next turn is matched first against
  the answer's sentences: an area or floor for a room, a person's name or a claim for a person, a choice, or
  a yes or a no. No match drops the question and the turn is matched as usual.
- **Wildcards:** a template may take free text where a client's command needs it ("open the
  {recipe} recipe"), as a hassil wildcard. Every supported upstream STT hears free speech
  (design 7.1). A group of sentences can name words that a wildcard never holds, by slot:
  `"metadata": {"without": {"ingredient": ["is", "do"]}}`. "How much {ingredient}" is then not matched
  by "how much time is left". Groups that leave out the same words can name a list of the file instead:
  `{"without": {"place": "no_place"}}`.
- **Result:** each tool the text matches, the most specific sentence first, with arguments
  validated against the tool's argument schema. Where two tools have the same words, the one whose group
  of sentences has `"metadata": {"first": true}` comes first: "next" is for a page on the screen before it
  is for the music. A sentence that is nothing but a wildcard, for what is said alone in answer to the last
  reply, comes after all others. The core tries them in turn until one answers, since
  a tool may pass a request on. The panel reports a sentence that two tools share when neither says it
  passes requests on (`shared`), and trying a sentence names every tool it matches. In v1 an argument
  schema maps each argument to `string`, `integer`, `number` or `boolean`, with a trailing `?`
  for one that may be left out; slots that do not fit are not a match, so the request goes to
  Home Assistant. A tool may also decline a wildcard match by returning `router.declined`;
  the request then goes to the next tool it matches, or to Home Assistant.
- **Last resort:** the sentences of a tool whose manifest says `last_resort`, and any group of sentences with
  `"metadata": {"last": true}`, are compiled apart. They are tried only when Home Assistant did not
  understand the request, has nothing by the name said, or cannot be reached: "open the lasagne" is for a
  recipe once nothing at home is called that. A tool that passes such a request on, or has already passed it
  on, leaves the reply as it was. One that the request was not for, as it was understood before, is still
  asked: "what's the humidity?" is about the weather when that was just spoken of, and otherwise once nothing at
  home measures it.
- **The character's name** is left out by the core, for Home Assistant too: at once before a request
  ("Isabeau, open the blinds") or set apart after it ("open the blinds, Isabeau"). After one with nothing
  between, which is how some speech-to-text writes both, it is left out only when nothing followed the
  request with it, since "play Isabeau" may be a song.
- **The reason for a request** is left out by the core when no tool matches it as it was said: "it's dark in
  here, turn on the lights", "turn it down, the baby's asleep", or "it's Robin, open the blinds" from somebody
  not known here. A tool that matches it without comes first; else Home Assistant is asked as it was said,
  and without politeness and reason once that is not followed, unless the outcome says why: "can I open the
  door?" is no request to open it. What a reason says of the request is kept: the room ("it's dark in the
  kitchen, turn on the lights") and what "it" is ("we're out of milk, add it to the shopping list"). A
  condition or a correction is no reason, nor is what goes on after a pause: "I can't, open the door".
  Each of several requests has its own reason (design 6.6). English, like v1.
- **Several requests in one sentence** are taken apart by the core (design 6.6), which asks what each part
  matches. No sentence needs an "and" for that, and a wildcard that takes in the next request is no harm.

## Privacy

Sees transcripts, in memory only.

## Health and fallback

| Health     | Examples                                | Behaviour and fallback                                         |
| ---------- | --------------------------------------- | -------------------------------------------------------------- |
| `degraded` | A sentence file failed to load          | Other templates work; the panel names the file and the error   |
| `down`     | No templates loaded                     | Every request goes to Home Assistant's agent                   |

## Future work

- Templates for a second language (vx).
- Using templates as examples for the LLM's tool calling (v2).

## Definition of done

- [x] Templates from modules, clients and the administrator load, and conflicts are reported.
- [x] Matches produce validated tool arguments; invalid ones are rejected, not guessed.
- [x] A client's sentences appear when it connects. When it disconnects they answer that the screen
      is unavailable for a grace period, then go.
- [x] A wildcard template passes free text to the tool, validated like any argument.
- [x] A claim before or after a sentence sets the claimed person without changing the match; an
      unenrolled name is not a claim.
- [x] A request with words of politeness around it, the character's name or a reason, does what it does without
      them.
- [x] Each of several requests in one sentence is matched by itself, and a name, a number or a message with
      an "and" in it stays whole.
- [x] Sentences that are tried last are matched only once Home Assistant has not understood a request, and
      leave its reply as it was when their tool passes the request on.
- [x] With a question pending, an answer fills it, and anything else is routed as a new request.
