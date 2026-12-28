# OpenAI-Compatible LLM Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

The connection to an LLM server on another machine (design 5.4, ADR-013): llama.cpp's server, Ollama
or vLLM. It sends questions and returns answers. What is asked and what is done with the answer belong
to [`responder.llm`](responder-llm.md).

## Status

Draft, awaiting approval. It also needs
[ADR-028](../adr/ADR-028-what-an-llm-may-do.md), which is proposed.

## Manifest summary

| Field             | Value                                                         |
| ----------------- | ------------------------------------------------------------- |
| ID                | `llm.openai_compatible`                                       |
| Kinds             | `llm`                                                         |
| Module API        | 0 (internal)                                                  |
| Isolation         | `in_process`                                                  |
| Resources         | Negligible in the core; the server needs a machine of its own |
| Tools             | None                                                          |
| Outcomes          | None                                                          |
| Network           | `{ "setting": "url" }`, the LLM server                        |
| Home Assistant    | None                                                          |
| Secrets           | `api_key`                                                     |
| Locales           | Any the model knows                                           |
| Runtime libraries | None beyond the core's (`aiohttp`)                            |

## User experience

The administrator enters the server's address and picks a model from the list it offers. **Test**
asks it one question, one tool call and one answer in a fixed format, and says which worked and how
long each took. Household members never meet this module.

## Configuration

Required:

- `url`: the server's address, ending in `/v1`.
- `model`: one the server lists.

Optional:

- `api_key` (secret).
- `allow_http`: accept plain HTTP to a private address. Default off (ADR-028 point 6).
- `thinking`: let the model reason before it answers. Default off, because it costs seconds.

## Integration

`GET /v1/models` and `POST /v1/chat/completions`. Read from each project's documentation on 25
December 2026, not tried:

| Need                                         | llama.cpp              | Ollama                     | vLLM                                                       |
| -------------------------------------------- | ---------------------- | -------------------------- | ---------------------------------------------------------- |
| Tool calls                                   | Needs `--jinja`        | Yes                        | Needs `--enable-auto-tool-choice` and `--tool-call-parser` |
| Forcing a tool (`tool_choice`)               | Not relied on          | Not supported              | Yes                                                        |
| Answer in a given format (`response_format`) | Yes                    | Yes                        | Yes                                                        |
| Turning thinking off                         | `chat_template_kwargs` | `reasoning_effort: "none"` | Either, depending on the model                             |

- The module uses only what all three offer: tools are offered and never forced, and a fixed format is
  asked for with a JSON schema. The answer is checked again here, whatever the server promised.
- Some models cannot turn thinking off. Reasoning is dropped wherever it arrives: in a field of its
  own (`reasoning`, `reasoning_content`) or in `<think>` tags.
- Each server can reuse its work on the start of a prompt: llama.cpp does so unless told not to, and vLLM
  has a setting for it (`--enable-prefix-caching`). Ollama's documentation describes it only for its MLX
  engine. `responder.llm` [orders what it sends](responder-llm.md#what-the-llm-is-sent-and-in-what-order) for
  this, and this module passes messages and tools on in the order it is given them. (Read on 28 December
  2026, not tried.)
- Every call has a deadline from its caller. When it passes, the module closes the connection.
- At most two calls run at once. Another waits, within its own deadline.
- Redirects are refused, so that an address cannot pass requests on to another one.
- The API key goes only to `url`.

**Module API.** A new protocol for the `llm` kind, `LlmProvider`, with one method: messages, tools, an
optional answer format and a deadline in; text or tool calls out. The core hands the enabled provider
to `responder.llm`, so neither module imports the other.

## Privacy

What is sent is listed in ADR-028 point 5. The module logs times, token counts and errors, never text.
Whether the server keeps what it is sent is the administrator's to check, and the settings say so.

## Health and fallback

| Health     | Examples                                                          | Behaviour and fallback                                                                     |
| ---------- | ----------------------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| `degraded` | The model is not in the server's list; the last call was too slow | Packs answer; the panel says why                                                           |
| `down`     | Server unreachable, or it refuses the key                         | Packs answer, and nobody waits: calls fail at once until a check every 30 seconds succeeds |

A server that loads its model on first use is slow once. The module asks a one-word question when it
starts and when the server comes back, so that a person does not wait for that.

## Future work

- Sending the reply to text-to-speech as it is written.
- A second server to fall back to.

## Definition of done

- [ ] A fake server covers each row of the table above, including reasoning in both places.
- [ ] A slow, broken or missing server never delays a request that needs no LLM.
- [ ] Plain HTTP is refused until it is accepted, and always refused to a public address.
- [ ] No request or reply text reaches a log, trace or metric.
- [ ] Tried against a real llama.cpp server, Ollama and vLLM, with the models tried written down.
