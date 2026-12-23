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
# Stage 1: Install Python dependencies into an isolated prefix
# ==============================================================================
FROM python:3.14-alpine AS builder

WORKDIR /build
COPY requirements.txt .

# Python 3.14 includes stdlib compression.zstd, so `zstandard` is skipped.
# --no-compile omits .pyc files to keep the image small and read-only friendly.
# Note: `cryptography` ships prebuilt musllinux wheels for amd64/arm64, so no
# compiler toolchain is normally needed. On uncommon architectures without a
# prebuilt wheel, add `apk add --no-cache build-base rust cargo openssl-dev`
# before `pip install` (it stays in the builder stage and adds 0 MB to runtime).
RUN pip install --no-cache-dir --no-compile --prefix=/install -r requirements.txt


# ==============================================================================
# Stage 2: Minimal non-root runtime image
# ==============================================================================
FROM python:3.14-alpine AS runtime

ARG UID=1000
ARG GID=1000

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    DOTACORE_CONFIG_DIR=/config

# Copy installed Python packages from builder stage
COPY --from=builder /install /usr/local

# Create non-root runtime user and the two persistent storage locations:
#   - /data/replays : replays and downloads.json archive store
#   - /config       : config.yaml and credentials.enc.json (0700 private dir)
# Docker copies directory ownership/permissions into empty named volumes.
RUN addgroup -g "${GID}" dotacore \
    && adduser -D -u "${UID}" -G dotacore -h /home/dotacore -s /sbin/nologin dotacore \
    && mkdir -p /app /data/replays /config /home/dotacore \
    && chown root:root /data \
    && chmod 0755 /data \
    && chown dotacore:dotacore /data/replays /config /home/dotacore \
    && chmod 0755 /data/replays \
    && chmod 0700 /config

# Copy only runtime source files (owned by root so the runtime user cannot modify code)
COPY --chown=root:root dotacore.py /app/dotacore.py
COPY --chown=root:root backend /app/backend
COPY --chown=root:root frontend /app/frontend
COPY --chown=root:root redu_config_manager /app/redu_config_manager

# Run from /data so Path.cwd() / "replays" resolves directly to /data/replays
WORKDIR /data
USER dotacore

# Match WatchEngine's KeyboardInterrupt handler for graceful watch/archive shutdown
STOPSIGNAL SIGINT

ENTRYPOINT ["python", "/app/dotacore.py"]
CMD ["--help"]
