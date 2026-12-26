# sherpa-onnx Speaker ID Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Turns a request's or an enrolment's audio into a voice embedding, so that the core's identity
service can tell who is speaking (design 7.3, [ADR-006](../adr/ADR-006-speaker-identification.md)).
Matching against people is the core's, not this module's: the module keeps nothing.

## Status

Approved

## Manifest summary

| Field             | Value                                                                                                        |
| ----------------- | ------------------------------------------------------------------------------------------------------------ |
| ID                | `speaker_id.sherpa_onnx`                                                                                     |
| Kinds             | `speaker_id`                                                                                                 |
| Module API        | 0 (internal)                                                                                                 |
| Isolation         | `companion`: the `seneschal-speaker-id` service, on the core's host or beside the upstream STT (design 4.3)  |
| Resources         | About 100 MB (to be measured in S1)                                                                          |
| Tools             | None                                                                                                         |
| Outcomes          | None                                                                                                         |
| Network           | Connects out to the core (WSS, paired), and to sherpa-onnx's release (HTTPS) to download its speaker model   |
| Home Assistant    | None                                                                                                         |
| Secrets           | None                                                                                                         |
| Locales           | Any                                                                                                          |
| Runtime libraries | `sherpa-onnx`, `numpy`; the Silero VAD model; a speaker model, downloaded on first use (dependency register) |

## User experience

- An enrolled person is greeted by name and gets their own calendar or accounts; anyone else is
  `unknown`.
- The administrator sees, per person, the match scores of recent requests (never audio) on the
  **People** page, to tune the threshold and margin.

## Configuration

Optional:

- `model`: the speaker model; default the 3D-Speaker CAM++ model for English
  (`3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx`). Either the file name of a model in
  sherpa-onnx's speaker recognition release, or the name of an `.onnx` file the administrator has
  put in the service's model directory. Changing the model invalidates every voice profile: the
  panel warns first, and people enrol again.

Seneschal's image does not carry a speaker model. On first use the service downloads the chosen
model from sherpa-onnx's release into its model directory, checks it against the SHA-256 the
service records for each model it knows, and keeps it; a release model with no recorded checksum,
or one that fails the check, is refused. A file already in the model directory is used as it is,
which also serves a host with no internet access. Until a model is in place the service reports
its health as down with the reason, tries again after 30 seconds and then at growing intervals of up
to an hour, and every request's speaker is `unknown` (design 14).

- `threads`: default 2, so that a Pi keeps cores free for speech-to-text.
- `min_speech_ms`: audio shorter than this after trimming silence is not embedded; default 1000,
  to be tuned by spike S6.

The threshold and margin are the core's identity settings, not this module's. The S6 baseline
(public read speech, simulated rooms) suggests starting at 0.45 and 0.1.

## Integration

[sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) (Apache-2.0) runs pre-exported speaker
embedding models from 3D-Speaker, WeSpeaker and NeMo ([the
models](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models); the tag's
spelling is upstream's). Each model has its own licence, recorded in the dependency register. The
speaker ID service uses `SpeakerEmbeddingExtractor` (with `SpeakerEmbeddingExtractorConfig`) and
sherpa-onnx's voice activity detector with the Silero VAD model. Its interface to the core is
internal (design 4.3), defined in [the wire package](../../wire/seneschal_wire/__init__.py):

- A stream per request: audio frames arrive while the person speaks; at the end the speaker ID
  service trims silence, runs the extractor and returns an embedding, or `too_short`.
- Each enrolment recording is a stream of its own.

The settings above are the service's environment: `SENESCHAL_SPEAKER_MODEL`, `SENESCHAL_THREADS`
and `SENESCHAL_MIN_SPEECH_MS` ([its README](../../speaker-id/README.md)).

## Privacy

Receives request audio and enrolment audio, which are biometric data. It keeps neither, nor the
embeddings, after answering; returns embeddings only to the core, over its TLS connection; never
logs audio or embeddings. Voice profiles live only in the core, encrypted (design 13).

## Health and fallback

| Health     | Examples                                                                               | Behaviour and fallback                                     |
| ---------- | -------------------------------------------------------------------------------------- | ---------------------------------------------------------- |
| `degraded` | Embeddings late for the ledger's wait                                                  | Late requests get `unknown`; the panel shows the latency   |
| `down`     | Service disconnected or stopped; model failed to load; version differs from the core's | Every request's person is `unknown`; personal tools say so |

## Future work

- Other sherpa-onnx models (WeSpeaker ResNet, ERes2Net) compared in spike S6, offered by setting.
- Adapting voice profiles from confident matches, with the administrator's consent.
- Using the wake word's audio as a second, phrase-specific embedding, combined with the
  command's, for short commands and far-field speech. Blocked: Home Assistant removes the wake
  word's audio before speech-to-text ([the HA document](../integrations/home-assistant.md)).
  Revisit if Home Assistant passes it on, or with audio agents. Profiles for the phrase could come
  from the wake-word recordings collected for training (v2).

## Definition of done

- [ ] The same audio gives the same embedding.
- [ ] In CI, synthetic speakers from a multi-speaker voice are told apart at the default
      threshold.
- [x] Nothing (audio or embeddings) is kept or logged after a request; tested.
- [x] Short audio returns `too_short` and gives `unknown`.
- [ ] Changing the model marks every voice profile for re-enrolment; tested.
- [ ] Latency stays within the 200 ms budget on a Pi 4 beside the core, and from another host
      across the LAN (spike S1); accuracy from spike S6 is recorded as scores only.
- [x] On one host the compose file pairs the speaker ID service with no step from the
      administrator; a speaker ID service on another host pairs with a token; a speaker ID service
      of another version is refused; tested.
