# Dev/runtime image for every Quantsnare subnet process (validator, miners, tests).
# Default builds from scratch (python:3.12-slim + pinned bittensor). To reuse the local
# prebuilt base: docker compose build --build-arg BASE_IMAGE=qs-btsdk:11.3.8
ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}

RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential curl ca-certificates git \
 && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.5.31 /uv /usr/local/bin/uv

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

WORKDIR /app/subnet
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --group dev

COPY . .
RUN uv sync --frozen --group dev

# Set by scripts/live.sh for a release; empty in the dev image. Last, so it never busts the cache.
ARG GIT_COMMIT=
ENV QS_GIT_COMMIT=${GIT_COMMIT}
