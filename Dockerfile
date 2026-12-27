# syntax=docker/dockerfile:1
#
# DotaCore container image (multi-stage Alpine build, targeting < 100 MB).
#
# Prebuilt image:
#   ghcr.io/ridwan0110/dotacore:latest
#
# Build locally:
#   docker build -t dotacore:local .
#   docker build --build-arg UID=$(id -u) --build-arg GID=$(id -g) -t dotacore:local .
#
# To build from source with Docker Compose instead of pulling from ghcr.io,
# see the commented `build:` section inside docker-compose.yml.

# ==============================================================================
# Stage 1: Build and install the DotaCore wheel into an isolated prefix
# ==============================================================================
FROM python:3.14-alpine AS builder

WORKDIR /build
COPY pyproject.toml README.md LICENSE ./
COPY src ./src

# Python 3.14 includes stdlib compression.zstd, so `zstandard` is skipped.
# --no-compile omits .pyc files to keep the image small and read-only friendly.
# Note: `cryptography` ships prebuilt musllinux wheels for amd64/arm64, so no
# compiler toolchain is normally needed. On uncommon architectures without a
# prebuilt wheel, add `apk add --no-cache build-base rust cargo openssl-dev`
# before `pip install` (it stays in the builder stage and adds 0 MB to runtime).
RUN pip install --no-cache-dir --no-compile --prefix=/install .


# ==============================================================================
# Stage 2: Minimal non-root runtime image
# ==============================================================================
FROM python:3.14-alpine AS runtime

ARG UID=1000
ARG GID=1000

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DOTACORE_CONFIG_DIR=/config

# Copy installed Python packages and the `dotacore` console script from builder
COPY --from=builder /install /usr/local

# Create non-root runtime user and persistent storage locations:
#   - /config         : config.yaml, credentials.enc.json, and cache/ (0700 private dir)
#   - /config/replays : default replay archive store and downloads.json
# Docker copies directory ownership/permissions into empty named volumes.
RUN addgroup -g "${GID}" dotacore \
    && adduser -D -u "${UID}" -G dotacore -h /home/dotacore -s /sbin/nologin dotacore \
    && mkdir -p /data /config/replays /home/dotacore \
    && chown root:root /data \
    && chmod 0755 /data \
    && chown -R dotacore:dotacore /config /home/dotacore \
    && chmod 0700 /config \
    && chmod 0755 /config/replays

WORKDIR /data
USER dotacore

# Match WatchEngine's KeyboardInterrupt handler for graceful watch/archive shutdown
STOPSIGNAL SIGINT

ENTRYPOINT ["dotacore"]
CMD ["--help"]
