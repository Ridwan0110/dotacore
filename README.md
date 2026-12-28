# DotaCore
[![CI Tests](https://github.com/Ridwan0110/dotacore/actions/workflows/ci.yml/badge.svg)](https://github.com/Ridwan0110/dotacore/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue?logo=python)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green)](https://opensource.org/license/mit/)
[![Version](https://img.shields.io/github/v/release/Ridwan0110/dotacore?include_prereleases&label=version&color=blue)](https://github.com/Ridwan0110/dotacore/releases) <!-- Included pre-release. TODO: After v1.0.0 release, disclude pre-releases. -->
[![GitHub](https://img.shields.io/badge/source-GitHub-blue?logo=github)](https://github.com/Ridwan0110/dotacore)

A cross-platform CLI toolkit and background companion for **Dota 2** — covering match lookup and scoreboards, player history, replay downloading/decompression and filtered archiving, client launching/status/auto-accept, HMAC-authenticated outage failover, and a windowless user-session daemon.

## Features

- **Clean Non-Interactive CLI**: Subcommand-driven interface (`match`, `player`, `archive`, `dota`, `daemon`, `failover`, `credentials`, `config`) with POSIX exit codes (`0`, `1`, `2`, `130`), `--version` (`-V`), and on-demand `--examples`.
- **API Providers**: Query match and player data via **OpenDota** (default) or **Stratz**.
- **Replays & Compatibility**: Verifies replay availability, handle decompression and save under Dota 2 automatically if compatible.
- **Replay Archiving**: Continuously scans a player's recent matches, keeps compressed archives indexed in `~/.dotacore/replays/downloads.json`, supports **filters**.
- **Dota 2 Client Utilities (`dota`)**: Print summary of the game, launch via Steam URI or directly (with optional Steam account switching) and auto-accept found matches by monitoring `console.log` (requires `-condebug` launch option).
- **Background Daemon (`daemon`)**: Run loop tasks in a single logged-in user-session process, with rotating logs, config drift warnings, OS login autostart (`install`/`uninstall`), and per-command `-d` / `--daemon` ephemeral workers guarded by task locks.
- **Outage Failover (`failover`)**: Connects a primary gaming PC to a backup machine over the internet using signed heartbeats and other verifications. Auto start Dota 2 on the backup machine if primary machine disconnects. Supports auto Steam account switching.
- **Secure Credentials & Config**: Stores non-secret settings in `~/.dotacore/config.yaml` and secrets via `env > OS keyring > scrypt+Fernet encrypted vault` (never plaintext).

## Installation

Ensure you have **Python 3.11+** installed.

> **Note:** On Python 3.11–3.13, installing the package automatically installs the `zstandard` package.

Install from a GitHub Release wheel (recommended):

```bash
pip install https://github.com/Ridwan0110/dotacore/releases/download/v0.9.1/dotacore-0.9.1-py3-none-any.whl
```

From a cloned repository:

```bash
pip install -e ".[dev]"
```

Installing the package adds `dotacore` in the Path. Dotacore can be used with `dotacore` or `python -m dotacore`. If installed inside a Virtual Environment, make sure to activate it first.

## Quick Start & Commands

Run with no arguments to see all commands, or append `--examples` to any command's help:

```bash
dotacore
dotacore --examples
dotacore match --examples
```

| Command | Purpose | Example  |
|---|---|---|
| `dotacore match` | Look up match details and scoreboards, download replays | `dotacore match -m 9172499001` |
| `dotacore player` | List recent matches for a player profile | `dotacore player -p 386771075` |
| `dotacore archive` | Continuously archive profile replays and manage the local archive store | `dotacore archive --profile 386771075` |
| `dotacore dota` | Local dota client utilities | `dotacore dota auto-accept` |
| `dotacore daemon` | Manage the background daemon and autostart on OS login | `dotacore daemon start` |
| `dotacore failover` | Configure and run failover | `dotacore failover setup` |
| `dotacore credentials` | Manage API keys and secrets | `dotacore credentials status` |
| `dotacore config` | View, update, or reset persistent settings in `~/.dotacore/config.yaml` | `dotacore config list` |

Full references:
- [CLI Arguments](docs/CLI%20Arguments.md)
- [Backend Capabilities](docs/Backend%20Capabilities.md)
- [Config & Environment Variables](docs/VARIABLES.md)

## Docker

DotaCore ships as a non-root Alpine image (`ghcr.io/ridwan0110/dotacore:latest`) using Python 3.14. It stores persistent data in two locations:

- **`/config`:** `config.yaml`, the encrypted credentials vault (`credentials.enc.json`) and cache
- **`/config/replays`:** downloaded/archived replays and `downloads.json`

> **Note:** Docker cannot access your desktop session directly without configuration, so use Docker for headless `archive` workloads and the native `dotacore daemon` for client interactable workloads (`auto-accept`, `failover`).

### Docker Compose (Recommended)

Clone the repository or download the [`docker-compose.yml`](docker-compose.yml):
```bash
git clone https://github.com/Ridwan0110/dotacore.git
cd dotacore
docker compose up -d
```

### Docker Run

Using named Docker volumes:

```bash
docker run --rm \
  -v dotacore_config:/config \
  -v dotacore_replays:/config/replays \
  ghcr.io/ridwan0110/dotacore:latest match -m 9032315904 -e
```

Using host bind mounts:

```bash
docker run --rm \
  --user "$(id -u):$(id -g)" \
  -v "$(pwd)/config:/config" \
  -v "$(pwd)/replays:/config/replays" \
  ghcr.io/ridwan0110/dotacore:latest match -m 9032315904 -e
```

## Running Tests

```bash
pip install -e ".[dev]"  # Installs dotacore on venv alongside dependencies
pytest
```

## Building the Wheel

```bash
python -m build
twine check dist/*
```

## Disclaimer

This project is an independent open-source tool and is not affiliated with, authorized, maintained, sponsored, or endorsed by Valve Corporation. Dota and Dota 2 are registered trademarks of Valve Corporation.
