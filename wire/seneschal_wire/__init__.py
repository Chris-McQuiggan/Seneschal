"""The wire format between the core and its companion services (design 4.3, ADR-003).

Internal: the core and its companion services are released together, and the core refuses a
companion service of another version (ADR-019 7). Readers ignore fields they do not know and
check the ones they do (ADR-019 3).

A companion service connects to the core's WebSocket at `PATH`, over TLS with the core's
certificate pinned, sending its pairing token as `Authorization: Bearer <token>`.

- **Text frames** carry JSON-RPC 2.0. The companion service's first message is the `hello`
  request ([Hello]); the core answers [Welcome], or an error and closes. The companion service
  then sends a `status` notification ([Status]) whenever its health changes.
- **Speaker ID.** The core sends `embed.open` ([OpenStream]), then the audio as binary frames,
  then `embed.close` ([StreamRef]), answered with [Embedding]; or `embed.cancel` ([StreamRef]),
  a notification, to drop a stream. The companion service keeps nothing once it has answered.
- **Traces** (ADR-022 1). A request may carry the core's W3C `traceparent`; the companion
  service then sends its finished spans for that request in a `spans` notification ([Spans]).
  A span's attributes never hold audio, embeddings, scores or anything about a person.
- **Binary frames** carry audio for an open stream: the stream number as 4 big-endian bytes,
  then the stream's PCM samples.
"""

from __future__ import annotations

import json
import struct
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

PATH = "/api/companion"
SPEAKER_ID = "speaker_id"

Kind = Literal["speaker_id"]
State = Literal["ok", "degraded", "down"]

# JSON-RPC error codes: the standard ones, and Seneschal's own from -32001.
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
VERSION_MISMATCH = -32001
KIND_CONNECTED = -32002
UNKNOWN_STREAM = -32003
NOT_READY = -32004

MAX_STREAM = 2**32 - 1
TRACEPARENT = r"^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$"
MAX_SPANS = 100
MAX_SPAN_ATTRIBUTES = 16


class Message(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


class Status(Message):
    """A companion service's health, as it reports it."""

    state: State
    reason: str = Field(default="", max_length=500)
    #: The model it uses, by name: never a path.
    model: str = Field(default="", max_length=200)


class Hello(Message):
    kind: Kind
    version: str = Field(max_length=64)
    status: Status


class Welcome(Message):
    version: str


class OpenStream(Message):
    stream: int = Field(ge=1, le=MAX_STREAM)
    rate: int = Field(ge=8000, le=48000)
    width: Literal[2] = 2
    channels: int = Field(default=1, ge=1, le=2)
    #: The core's span this stream belongs to, as a W3C `traceparent`.
    traceparent: str | None = Field(default=None, pattern=TRACEPARENT)


class StreamRef(Message):
    stream: int = Field(ge=1, le=MAX_STREAM)


class Embedding(Message):
    """A stream's voice embedding, or `too_short` when it held too little speech to embed."""

    vector: tuple[float, ...] | None = None
    too_short: bool = False
    #: Speech left after trimming silence.
    speech_ms: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _one_of(self) -> Self:
        if (self.vector is None) != self.too_short:
            raise ValueError("an embedding has a vector or is too short, not both or neither")
        return self


type AttributeValue = str | int | float | bool


class WireSpan(Message):
    """One finished span from a companion service, with its times in epoch nanoseconds."""

    trace_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    span_id: str = Field(pattern=r"^[0-9a-f]{16}$")
    parent_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")
    name: str = Field(min_length=1, max_length=64)
    start_ns: int = Field(ge=0)
    end_ns: int = Field(ge=0)
    error: bool = False
    attributes: dict[str, AttributeValue] = Field(
        default_factory=dict[str, AttributeValue], max_length=MAX_SPAN_ATTRIBUTES
    )

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.end_ns < self.start_ns:
            raise ValueError("a span ends before it starts")
        return self


class Spans(Message):
    spans: tuple[WireSpan, ...] = Field(max_length=MAX_SPANS)


class RpcError(Message):
    code: int
    message: str = Field(max_length=1000)


class Envelope(Message):
    """One JSON-RPC 2.0 message: a request (method and id), a notification (method, no id), or
    a response (id with result or error)."""

    jsonrpc: Literal["2.0"]
    id: int | None = None
    method: str | None = Field(default=None, max_length=64)
    params: dict[str, Any] | None = None
    result: dict[str, Any] | None = None
    error: RpcError | None = None


class WireError(ValueError):
    """A frame that does not follow the wire format."""


def parse(text: str) -> Envelope:
    try:
        return Envelope.model_validate_json(text)
    except ValidationError as err:
        raise WireError(f"not a JSON-RPC 2.0 message: {err.errors()[0]['msg']}") from err


def params[M: Message](model: type[M], envelope: Envelope) -> M:
    """A message's params as `model`; raises WireError if they do not fit."""
    try:
        return model.model_validate(envelope.params or {})
    except ValidationError as err:
        raise WireError(f"invalid params: {err.errors()[0]['msg']}") from err


def result_of[M: Message](model: type[M], envelope: Envelope) -> M:
    try:
        return model.model_validate(envelope.result or {})
    except ValidationError as err:
        raise WireError(f"invalid result: {err.errors()[0]['msg']}") from err


def _dump(message: Message | None) -> dict[str, Any] | None:
    return None if message is None else message.model_dump(mode="json")


def request(id_: int, method: str, message: Message | None = None) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": id_, "method": method, "params": _dump(message)})


def notification(method: str, message: Message | None = None) -> str:
    return json.dumps({"jsonrpc": "2.0", "method": method, "params": _dump(message)})


def result(id_: int, message: Message | None = None) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": id_, "result": _dump(message) or {}})


def error(id_: int | None, code: int, message: str) -> str:
    return json.dumps(
        {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message[:1000]}}
    )


_STREAM = struct.Struct(">I")


def audio_frame(stream: int, pcm: bytes) -> bytes:
    return _STREAM.pack(stream) + pcm


def parse_audio_frame(frame: bytes) -> tuple[int, bytes]:
    if len(frame) < _STREAM.size:
        raise WireError("an audio frame needs its stream number")
    (stream,) = _STREAM.unpack_from(frame)
    return stream, frame[_STREAM.size :]
