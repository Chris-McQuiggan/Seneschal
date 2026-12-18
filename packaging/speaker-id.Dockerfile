# The speaker ID service's image, `seneschal-speaker-id` (design 4.3): sherpa-onnx with Silero
# VAD, an unprivileged user, no speaker model. The model downloads on first start into /models
# and is checked against its recorded SHA-256 (the dependency register).
# Build from the repository root: docker build -f packaging/speaker-id.Dockerfile .
ARG PYTHON_IMAGE=python:3.12-slim-bookworm
ARG UV_VERSION=0.13.15

FROM ghcr.io/astral-sh/uv:${UV_VERSION} AS uv

FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY server/pyproject.toml server/pyproject.toml
COPY wire/ wire/
COPY protocol/telemetry/ protocol/telemetry/
COPY protocol/surface/pyproject.toml protocol/surface/pyproject.toml
COPY speaker-id/ speaker-id/
RUN uv sync --frozen --no-dev --package seneschal-speaker-id --no-editable

# Silero VAD trims silence before embedding. It ships in the image: it is small, and it is
# checked here against the checksum the dependency register records.
FROM ${PYTHON_IMAGE} AS vad
ARG VAD_URL=https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx
ARG VAD_SHA256=9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6
ADD --checksum=sha256:${VAD_SHA256} ${VAD_URL} /models/silero_vad.onnx
# ADD keeps a download readable by root only.
RUN chmod 755 /models && chmod 644 /models/silero_vad.onnx

FROM ${PYTHON_IMAGE}
LABEL org.opencontainers.image.title="Seneschal speaker ID" \
      org.opencontainers.image.description="Seneschal's speaker ID companion service" \
      org.opencontainers.image.licenses="AGPL-3.0-or-later" \
      org.opencontainers.image.source="https://github.com/Chris-McQuiggan/Seneschal"
# The same user ID as the core's image, so that it can read the pairing file the core writes
# (mode 0600) in the volume they share.
RUN useradd --system --uid 10001 --home-dir /models --shell /usr/sbin/nologin seneschal \
    && mkdir -p /models /pairing && chown seneschal /models /pairing && chmod 700 /pairing
COPY --from=build /app/.venv /app/.venv
COPY --from=vad /models/ /app/models/
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1
USER seneschal
VOLUME ["/models"]
ENTRYPOINT ["seneschal-speaker-id"]
