"""Voice embeddings: silence trimmed with sherpa-onnx's voice activity detector (Silero VAD),
then a speaker model's embedding (design 7.3). Nothing is kept between calls."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol, cast

import numpy as np
import numpy.typing as npt

RATE = 16000

type Samples = npt.NDArray[np.float32]


class Embedder(Protocol):
    def embed(self, pcm: bytes, rate: int, channels: int) -> tuple[list[float] | None, int]:
        """The embedding and the speech it was made from in ms; None when the speech is
        shorter than the minimum."""
        ...


def to_samples(pcm: bytes, rate: int, channels: int) -> Samples:
    """16-bit little-endian PCM as mono float samples at 16 kHz."""
    usable = len(pcm) - len(pcm) % (2 * channels)
    data = np.frombuffer(pcm[:usable], dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1).astype(np.float32)
    if rate != RATE and len(data) > 0:
        count = round(len(data) * RATE / rate)
        positions = np.linspace(0, len(data) - 1, num=count, dtype=np.float64)
        data = np.interp(positions, np.arange(len(data)), data).astype(np.float32)
    return data


class SherpaEmbedder:
    """sherpa-onnx's SpeakerEmbeddingExtractor with its voice activity detector."""

    def __init__(self, model: Path, vad_model: Path, threads: int, min_speech_ms: int) -> None:
        import sherpa_onnx  # noqa: PLC0415 - loaded only in the service, which needs it

        so = cast(Any, sherpa_onnx)
        config = so.SpeakerEmbeddingExtractorConfig(model=str(model), num_threads=threads)
        if not config.validate():
            raise ValueError(f"the speaker model {model.name} cannot be loaded")
        self._extractor: Any = so.SpeakerEmbeddingExtractor(config)
        vad = so.VadModelConfig()
        vad.silero_vad.model = str(vad_model)
        vad.sample_rate = RATE
        vad.num_threads = 1
        self._vad_config: Any = vad
        self._so: Any = so
        self.min_speech_ms = min_speech_ms
        try:
            self._vad()  # load it once now, so that a model it cannot read fails at start
        except RuntimeError as err:
            raise ValueError(f"the voice activity model {vad_model.name} cannot be loaded") from err

    def _vad(self) -> Any:
        return self._so.VoiceActivityDetector(self._vad_config, buffer_size_in_seconds=60)

    def trim(self, samples: Samples) -> Samples:
        """The speech in `samples`, silence removed."""
        vad = self._vad()
        window = int(self._vad_config.silero_vad.window_size)
        for start in range(0, len(samples) - window + 1, window):
            vad.accept_waveform(samples[start : start + window])
        vad.flush()
        parts: list[Samples] = []
        while not vad.empty():
            parts.append(np.asarray(vad.front.samples, dtype=np.float32))
            vad.pop()
        return np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)

    def embed(self, pcm: bytes, rate: int, channels: int) -> tuple[list[float] | None, int]:
        speech = self.trim(to_samples(pcm, rate, channels))
        speech_ms = len(speech) * 1000 // RATE
        if speech_ms < self.min_speech_ms:
            return None, speech_ms
        stream: Any = self._extractor.create_stream()
        stream.accept_waveform(RATE, speech)
        stream.input_finished()
        vector = cast(list[float], list(self._extractor.compute(stream)))
        return [float(v) for v in vector], speech_ms
