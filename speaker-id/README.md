# Seneschal speaker ID service

The `seneschal-speaker-id` companion service turns a request's audio into a voice embedding for the
Seneschal core, which matches it against enrolled people (design 7.3,
[the module document](../docs/modules/speaker-id-sherpa-onnx.md)). It keeps nothing: no audio, no
embeddings. Run it from its container image; [packaging](../packaging/) pairs it with the core.

## Settings

| Variable                       | Default                       | Meaning                                                                       |
| ------------------------------ | ----------------------------- | ----------------------------------------------------------------------------- |
| `SENESCHAL_CORE_URL`           | (required)                    | The core, as `wss://host:8765`                                                |
| `SENESCHAL_PAIRING_FILE`       | `/pairing/speaker_id.json`    | The pairing the core writes on its own host, read at each connection          |
| `SENESCHAL_PAIRING_TOKEN`      |                               | On another host: the token the panel shows once, in place of the pairing file |
| `SENESCHAL_PAIRING_TOKEN_FILE` |                               | The token, read from a file such as a Docker secret                           |
| `SENESCHAL_CORE_FINGERPRINT`   |                               | With the token: the core certificate's SHA-256 fingerprint, which is pinned   |
| `SENESCHAL_SPEAKER_MODEL`      | the CAM++ English model       | A model from sherpa-onnx's release, or an `.onnx` file in the model directory |
| `SENESCHAL_MODEL_DIR`          | `/models`                     | Where the speaker model is downloaded and kept                                |
| `SENESCHAL_VAD_MODEL`          | `/app/models/silero_vad.onnx` | The Silero VAD model, which the image carries                                 |
| `SENESCHAL_THREADS`            | `2`                           | CPU threads for the speaker model                                             |
| `SENESCHAL_MIN_SPEECH_MS`      | `1000`                        | Less speech than this, after trimming silence, is `too_short`                 |
| `SENESCHAL_LOG_LEVEL`          | `INFO`                        | The log level; logs never hold audio or embeddings                            |
| `SENESCHAL_LOG_FORMAT`         | `json`                        | `json` lines ([the log schema](../protocol/telemetry/README.md)), or `text`   |

To pair it on another host, add a pairing under **General** in the admin panel and give the
service the settings it shows. The service connects out to the core, so it needs no open port. It
reports its health to the core, which shows it under **Health**; while it is down, every request's
person is `unknown`.

## Testing with the real model

The tests use a stand-in for the model. To run the one that loads the real models, put the speaker
model and `silero_vad.onnx` in a folder, optionally with a `speech.wav` of several seconds of one
voice, and set `SENESCHAL_TEST_MODEL_DIR` to it.
