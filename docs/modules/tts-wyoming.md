# Wyoming Text-to-Speech Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Speaks each character's replies in that character's voice by asking an upstream Wyoming
text-to-speech server the administrator runs, such as Piper on the core's host or any other
(design 6.4, 7.2). It loads no model, so it runs inside the core.

## Status

Approved

## Manifest summary

| Field             | Value                                                                     |
| ----------------- | ------------------------------------------------------------------------- |
| ID                | `tts.wyoming`                                                             |
| Kinds             | `tts`                                                                     |
| Module API        | 0 (internal)                                                              |
| Isolation         | `in_process`                                                              |
| Resources         | Memory for the audio of one reply in flight per request                   |
| Tools             | None                                                                      |
| Outcomes          | None                                                                      |
| Network           | `{ "setting": "servers[].uri" }`, on the LAN                              |
| Home Assistant    | `tts.clear_cache`                                                         |
| Secrets           | None                                                                      |
| Locales           | Those of the voices the upstream servers report in their Wyoming `info`   |
| Runtime libraries | `wyoming`                                                                 |

## User experience

- Each character speaks in its own voice on every satellite.
- The administrator lists upstream servers on the **Speech** page, in order of preference.
  Servers announced on the LAN are offered; others are entered by hand. Each shows its voices and
  its health.
- When no server can speak in a character's voice, its replies are spoken in another voice for the
  same language, and Health names both voices.
- When every TTS server is down, a character still says its fallback line ("Sorry, I've lost my
  voice for a moment"), and the reply shows as text in Home Assistant.
- On a character's page the administrator chooses a voice from those the servers offer, a speaker
  for a voice with several, and a volume, and hears a preview. A server without the voice is
  marked.
- **Check voice** on a character asks every server that offers its voice to speak the character's
  name, all at once, and shows each one's result and time to first audio. A server that downloads
  or loads voices on first use (Piper does both) then has it ready before a reply needs it, for
  example after the server restarts.
- The module also readies every character's voice by itself: on start, when a character is added
  or its voice or language changes, and when a server that could not be reached can be again (it
  tries to connect to each server every 15 seconds). A restart quicker than that goes unseen, and
  the next reply may be slow; **Check voice** readies it.

## Configuration

Required:

- `servers`: the upstream servers in order, each a `tcp://host:port` URI.

Per character:

- `voice` (required): the voice's name, as the servers report it.
- `speaker` (optional): for a voice with several speakers; default the voice's own.
- `volume` (optional): applied by the core to the audio; default 1.0.

Optional:

- `connect_timeout_ms`: default 1000.
- `first_audio_timeout_ms`: time from the request to the first audio; default 3000. A caller that
  is not in a conversation may wait longer: the panel's voice preview waits up to 60 seconds,
  since a server such as Piper downloads or loads a voice before its first use.
- `watch_interval_ms`: how often to see whether each server can be reached; default 15000, 0 turns
  it off.
- `ready_timeout_ms`: the wait for first audio when readying a voice; default 60000.

The speaking rate and other synthesis settings belong to the server, are set there, and apply to
every character it speaks for. A character that needs another rate uses a server instance of its
own.

## Integration

[Wyoming](https://github.com/OHF-Voice/wyoming) text-to-speech, as Home Assistant's Wyoming
integration speaks it to the character endpoint:

1. HA sends `synthesize` with the reply's plain text to the character's endpoint.
2. The module picks the first healthy server that has the character's voice and sends it
   `synthesize` with that voice and speaker.
3. The server's `audio-start`, `audio-chunk`s and `audio-stop` stream back to HA as they arrive,
   with the character's volume applied. If a server fails, or stops answering, before its first
   audio, the next one is asked. One that fails partway, or sends nothing for 15 seconds, ends the
   reply there: the connection closes without `audio-stop`, so Home Assistant does not keep it.
4. When a character's voice, speaker or volume changes, the core calls `tts.clear_cache`, so that
   Home Assistant does not replay audio in the old voice
   ([the HA document](../integrations/home-assistant.md)).
5. **Substitute voice.** When every server has been tried without a word in the character's
   voice, the servers that answered are asked to speak the reply in another voice, with the
   character's volume and that voice's default speaker. A voice qualifies if the server lists it as
   installed (Piper also lists voices it would have to download) and for the character's language,
   whatever the region. The order is: the voice already standing in, voices no other character
   uses, voices for the character's region, then by name. Each server is asked for one voice, a
   server that has just failed to speak last. With no such voice, the fallback line is played.
6. **Fallback line.** While the character can be heard, the module renders each variant
   of the character's `voice.unavailable` line (written by its responder, design 6.4) and stores
   the audio as WAV in the character's directory, keyed by voice, speaker, volume and line. It
   renders again after any of these change, and in the background, never while answering a
   request. When no server can speak a reply, the endpoint streams one of those clips (a variant
   at random) instead of an error; before any exists, it streams the shipped chime. After serving
   fallback audio or a substitute voice, the module calls `tts.clear_cache` once a server speaks in
   the character's voice again, because Home Assistant has cached the other audio under the reply's
   text. It tries the voice after 10 seconds, then at doubling intervals up to 5 minutes; a server
   that lists the voice but cannot speak in it clears nothing. A line rendered in a substitute
   voice is rendered again within 5 minutes of the character's own voice speaking.

Upstream servers: [wyoming-piper](https://github.com/OHF-Voice/wyoming-piper) (MIT, running Piper,
GPL-3.0), which downloads stock voices by name and loads the administrator's own voices from its
data directory; Home Assistant's Piper app; or any other Wyoming text-to-speech server.

## Privacy

Only reply text, which may contain household members' names, sent to the administrator's upstream
server. Nothing is kept after a request.

## Health and fallback

| Health     | Examples                                                                  | Behaviour and fallback                                                                           |
| ---------- | ------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| `degraded` | A server down, slow or reporting an error, or without a character's voice | Requests go to the next server with the voice, or to a substitute voice; the panel shows which   |
| `down`     | No server could speak a reply                                             | The character's pre-rendered fallback line, or the chime; Home Assistant shows the reply as text |

## Future work

- Streaming synthesis for LLM replies (v2).
- `tts.piper` (vx), Seneschal's own Piper server with phoneme timings for avatar performances
  ([its document](tts-piper.md)).

## Definition of done

- [ ] Ordering, skipping a server without the voice, fallback before the first audio, and
      timeouts are tested against fake Wyoming servers.
- [ ] The character's volume is applied, and the audio is otherwise passed through unchanged.
- [ ] Changing a character's voice calls `tts.clear_cache`; tested against a real Home Assistant.
- [ ] Health reflects each server and is shown in the panel.
- [ ] With no server able to speak in the character's voice, an installed voice for its language
      speaks the reply, the same one each time; the panel's preview and check use no substitute.
- [ ] The fallback line is rendered while the voice is available and again after the voice,
      speaker, volume or line changes; with every server down the endpoint streams it, or the
      chime before one exists; HA's TTS cache is cleared when a server recovers; tested against a
      real Home Assistant.
- [ ] The default character's pack has a `voice.unavailable` line.
- [ ] An end-to-end test runs a Home Assistant pipeline from text through a character endpoint to
      a wyoming-piper container.
