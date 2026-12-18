# The core's image, `seneschal` (ADR-020): no ML library, an unprivileged user, a health check.
# Build from the repository root: docker build -f packaging/Dockerfile .
ARG PYTHON_IMAGE=python:3.12-slim-bookworm
ARG UV_VERSION=0.13.15
ARG NODE_IMAGE=node:26-bookworm-slim
ARG PNPM_VERSION=12.16.1

FROM ghcr.io/astral-sh/uv:${UV_VERSION} AS uv

# The admin panel, built into the core's package (ADR-020 1). Node stays in this stage only.
FROM ${NODE_IMAGE} AS panel
ARG PNPM_VERSION
RUN npm install --global "pnpm@${PNPM_VERSION}"
WORKDIR /src/admin
COPY admin/package.json admin/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY admin/ ./
RUN pnpm build

FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY server/ server/
COPY wire/ wire/
COPY protocol/ protocol/
COPY speaker-id/pyproject.toml speaker-id/pyproject.toml
COPY --from=panel /src/server/seneschal/panel server/seneschal/panel
RUN uv sync --frozen --no-dev --package seneschal --no-editable

FROM ${PYTHON_IMAGE}
LABEL org.opencontainers.image.title="Seneschal" \
      org.opencontainers.image.description="A voice assistant layered on Home Assistant Assist" \
      org.opencontainers.image.licenses="AGPL-3.0-or-later" \
      org.opencontainers.image.source="https://github.com/Chris-McQuiggan/Seneschal"
RUN useradd --system --uid 10001 --home-dir /data --shell /usr/sbin/nologin seneschal \
    && mkdir -p /data /keys /pairing && chown seneschal /data /keys /pairing \
    && chmod 700 /keys /pairing
COPY --from=build /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    SENESCHAL_DATA_DIR=/data
USER seneschal
# /keys holds the key that wraps the data key, apart from the data (ADR-023). /pairing, when
# SENESCHAL_PAIRING_DIR names it, is shared with companion services on this host (design 4.3).
VOLUME ["/data", "/keys", "/pairing"]
# Character endpoints start at 10700, one port per character; 8765 serves the admin panel, the
# Admin API and /healthz over HTTPS, with a self-signed certificate unless one is configured.
EXPOSE 10700 8765
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import ssl,urllib.request,sys; c=ssl._create_unverified_context(); sys.exit(0 if urllib.request.urlopen('https://127.0.0.1:8765/healthz', timeout=4, context=c).status == 200 else 1)"]
ENTRYPOINT ["seneschal"]
