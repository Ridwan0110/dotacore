# DotaCore
[![CI Tests](https://github.com/Ridwan0110/dotacore/actions/workflows/ci.yml/badge.svg)](https://github.com/Ridwan0110/dotacore/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue?logo=python)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green)](https://opensource.org/license/mit/)
[![Version](https://img.shields.io/github/v/release/Ridwan0110/dotacore?include_prereleases&label=version&color=blue)](https://github.com/Ridwan0110/dotacore/releases) <!-- Included pre-release. TODO: After v1.0.0 release, disclude pre-releases. -->
[![GitHub](https://img.shields.io/badge/source-GitHub-blue?logo=github)](https://github.com/Ridwan0110/dotacore)

A cross-platform CLI toolkit and background companion for **Dota 2** — covering match lookup and scoreboards, player history, replay downloading/decompression and filtered archiving, client launching/status/auto-accept, HMAC-authenticated outage failover, and a windowless user-session daemon.

## Features

- **Clean Non-Interactive CLI**: Subcommand-driven interface (`match`, `player`, `archive`, `dota`, `daemon`, `failover`, `credentials`, `config`) with POSIX exit codes (`0`, `1`, `2`, `130`), `--version` (`-V`), and on-demand `--examples`.
- **Pluggable API Providers**: Query match and player data via **OpenDota REST** (default) or **Stratz GraphQL**, with smart URL parsing for **OpenDota**, **Dotabuff**, **Stratz**, and **Steam Community** links.
- **Replays & Compatibility**: Verifies availability on Valve's CDN, detects compression via magic bytes (`zstd`, `bz2`, `gzip`, raw), decompresses into Source 2 `.dem` files, extracts engine build headers, and checks version compatibility against your local `steam.inf`.
- **Automated Replay Archiving**: Continuously scans a player's recent matches, keeps compressed archives indexed in `~/.dotacore/replays/downloads.json`, supports **22 two-stage session filters**, and provides `list`, `check`, `repair`, `copy`, and `delete` commands.
- **Dota 2 Client Utilities (`dota` / `game`)**: Inspect running state, install path, actual on-disk size, build/update status, and active/last Steam profile; launch via Steam URI or directly (with optional Steam account switching); and auto-accept found matches from `console.log`.
- **Windowless Background Daemon (`daemon` / `agent`)**: Run `auto-accept`, `failover-send`, or `failover-server` in a single logged-in user-session process (avoiding Windows Session 0 isolation), with rotating logs, stale-config drift warnings, OS login autostart (`install`/`uninstall`), and per-command `-d` / `--daemon` ephemeral workers guarded by task locks.
- **Outage Failover (`failover`)**: Connects a primary gaming PC to a backup machine over Tailscale/LAN using HMAC-SHA256 signed heartbeats, startup checks, Steam account verification/auto-switch, launch verification waits, and optional Discord webhook alerts.
- **Secure Credentials & Config**: Stores non-secret settings in `~/.dotacore/config.yaml` and secrets via `env > OS keyring > scrypt+Fernet encrypted vault` (never plaintext).

## Installation

Ensure you have **Python 3.11+** installed.

> **Note:** Modern Dota 2 replays use Zstandard (`zstd`) compression (even though Valve keeps the `.dem.bz2` filename). Python 3.14+ includes `compression.zstd` in the standard library; on Python 3.11–3.13, installing the wheel automatically installs the `zstandard` package.

Install from a GitHub Release wheel (recommended — installs the `dotacore` command, e.g. `dotacore.exe` on Windows):

```bash
pip install https://github.com/Ridwan0110/dotacore/releases/download/v0.8.0/dotacore-0.8.0-py3-none-any.whl
```

From a cloned repository:

```bash
pip install -e ".[dev]"
```

## Quick Start & Commands

Run with no arguments to see all commands, or append `--examples` to any command's help:

```bash
dotacore
dotacore --examples
dotacore match --examples
# or: python -m dotacore
```

| Command | Aliases | Purpose |
|---|---|---|
| `dotacore match` | — | Look up match cards, 10-player scoreboards, and download/decompress replays |
| `dotacore player` | `profile` | List paginated recent matches for a player profile |
| `dotacore archive` | `archives`, `replay`, `replays` | Continuously archive profile replays and manage the local archive store |
| `dotacore dota` | `game` | Local client utilities: `launch`, `status`, and `auto-accept` (`accept`) |
| `dotacore daemon` | `agent` | Manage the windowless user-session background daemon and login autostart |
| `dotacore failover` | — | Configure and run HMAC-authenticated outage failover (`setup`, `server`, `send`, `status`, `stand-down`, `reset`) |
| `dotacore credentials` | `cred`, `creds`, `auth` | Manage API keys and failover secrets securely |
| `dotacore config` | `cfg` | View, update, or reset persistent settings in `~/.dotacore/config.yaml` |

Full generated references:
- [CLI Arguments](docs/CLI%20Arguments.md)
- [Backend Capabilities](docs/Backend%20Capabilities.md)
- [Config & Environment Variables](docs/VARIABLES.md)

### Match Lookup & Replays (`match`)

```bash
# Show match overview card (--match-id aliases: --match, -m)
dotacore match -m 9032315904
dotacore match -m https://www.dotabuff.com/matches/9032315904

# Include the detailed 10-player scoreboard (--expanded-scoreboard alias: -e)
dotacore match -m 9032315904 -e

# Download, decompress, clean up archive, and save into Dota 2's replays folder
dotacore match -m 9032315904 --download-replay

# Combine options
dotacore match -m 9032315904 -e --download-replay -o ./my_replays --keep-archive
```

Options with `--download-replay`:
- `-o / --output-dir <dir>`: save to a custom folder instead of Dota 2's `game/dota/replays/`.
- `--dota-path <dir>`: runtime override for the Dota 2 installation directory.
- `--keep-archive`: keep the compressed archive alongside the `.dem` file.
- `--no-decompress`: save the raw compressed archive without decompressing.
- `--no-parse`: skip automatically requesting/waiting for an OpenDota parse job when replay coordinates are missing.
- `--force / -f`: overwrite an existing replay file instead of skipping download.
- `--provider {opendota,stratz}`: one-shot API provider override.

### Player Match History (`player` / `profile`)

```bash
# List 10 most recent matches (account ID, Steam64 ID, or profile URL)
dotacore player -p 86745124

# Paginate through older matches
dotacore profile -p 86745124 --limit 10 --offset 10
```

### Dota 2 Client Utilities (`dota` / `game`)

```bash
# Show running state, install path, on-disk size, version/build, update state, and Steam profile
dotacore dota status
dotacore dota status --json

# Launch via Steam URI (default) or directly, with optional launch options and Steam ID check/switch
dotacore dota launch
dotacore dota launch --launch-mode direct --dota-path "D:/SteamLibrary/steamapps/common/dota 2 beta"
dotacore dota launch --dota-launch-options "-novid -condebug" --steam-id 86745124

# Auto-accept found matches by tailing console.log (requires -condebug in Steam Launch Options)
dotacore dota auto-accept
dotacore dota accept --restore-focus
dotacore dota accept --dry-run
```

> **Note:** On Windows, auto-accept uses stdlib `ctypes` (no extra dependencies) and verifies Dota 2 is in the foreground before sending `Enter`. On Linux it uses `xdotool` (X11); on macOS it uses `osascript` (requires Accessibility permission).

### Background Replay Archiving (`archive`)

Monitoring commands (`archive -p <id>`, `dota auto-accept`, `failover server`, `failover send`) all share the backend `WatchEngine` loop and run continuously until `Ctrl+C`.

`archive -p <id>` scans a player's recent matches immediately at startup and every 6 hours by default, saving compressed archives under `~/.dotacore/replays/<profile_id>/<match_id>/` and indexing them in `~/.dotacore/replays/downloads.json`. Later, `dotacore match -m <id> --download-replay` reuses the local archive instead of re-downloading from Valve's CDN (pass `--force` to bypass).

```bash
dotacore archive -p 86745124
dotacore archive -p 86745124 --archive-interval 6 --limit 15 --no-parse
dotacore archive -p 86745124 --result win --lobby-type ranked --min-kda 3
```

Optional archive options:
- `--archive-interval <hours>`: hours between scans (default: `6`).
- `--archive-dir <dir>`: root directory for archived replays and `downloads.json` (default: `~/.dotacore/replays`).
- `--limit <n>`: recent matches to scan per cycle (default: `10`).
- `--no-parse`: skip OpenDota parse requests when replay coordinates are missing.
- `-d / --daemon`: run archiving in its own isolated background daemon process (global `archive` lock).

Optional session-only filter flags (combine with AND; repeatable flags use OR within the same field):
- `--result {win,loss}` / `--side {radiant,dire}` / `--party-mode {solo,party}` / `--exclude-abandons`
- `--lobby-type <type>` / `--game-mode <mode>` / `--exclude-game-mode <mode>` / `--hero <hero>` (repeatable; accept names or numeric IDs)
- `--min-duration <min>` / `--max-duration <min>` / `--max-age-days <days>` / `--since <YYYY-MM-DD>` / `--patch <ver>`
- `--min-kills <n>` / `--max-deaths <n>` / `--min-assists <n>` / `--min-kda <ratio>` / `--max-score-diff <n>`
- `--min-gpm <n>` / `--min-xpm <n>` / `--min-net-worth <n>` / `--min-last-hits <n>`

Manage locally archived replays:

```bash
dotacore archive list [--profile <id_or_url>] [--json]  # alias: ls
dotacore archive check [--json]
dotacore archive repair [--no-parse] [--json]
dotacore archive copy --match-id <match_id>              # alias: cp
dotacore archive copy --all [--no-decompress] [--force]
dotacore archive delete --match-id <match_id> [--json]   # alias: del
dotacore archive delete --profile <id_or_url> [--json]
dotacore archive delete --all [--json]
```

### Windowless Background Daemon (`daemon` / `agent`)

Run `auto-accept`, `failover-send`, or `failover-server` silently with **no open terminal window** inside your logged-in user session (avoiding Windows Session 0 isolation so desktop automation and Steam launch keep working):

```bash
# Configure primary daemon tasks in ~/.dotacore/config.yaml
dotacore config set daemon.tasks auto-accept,failover-send

dotacore daemon start
dotacore daemon status [--json]
dotacore daemon logs [--lines 100] [--follow]
dotacore daemon restart
dotacore daemon stop

# Auto-start at user login (always reads daemon.tasks dynamically from config.yaml)
dotacore daemon install    # Task Scheduler (Windows), systemd --user (Linux), launchd (macOS)
dotacore daemon uninstall
```

Send any single continuous command to its own isolated ephemeral daemon with `-d` / `--daemon` (protected by per-task locks, with a global `archive` lock, so duplicate tasks never conflict with the primary daemon):

```bash
dotacore dota auto-accept -d
dotacore archive -p 86745124 -d
dotacore failover send -d
dotacore failover server -d

dotacore daemon logs --task archive
dotacore daemon stop --task archive   # or --all
```

If `config.yaml` changes while the primary daemon is running from config, `daemon status` and `daemon.log` warn you to run `dotacore daemon restart`.

### Outage Failover (`failover`)

Keep a backup machine ready to launch Dota 2 automatically if your primary gaming PC loses power or drops offline:

```bash
# Interactive setup wizard (saves config + encrypted failover_token / discord_webhook)
dotacore failover setup

# On the backup machine
dotacore failover server --bind 100.64.0.2 --port 8765 --timeout 15

# On the primary gaming PC
dotacore failover send --target http://100.64.0.2:8765

# Inspect or control backup state
dotacore failover status --target http://100.64.0.2:8765
dotacore failover stand-down --target http://100.64.0.2:8765
dotacore failover reset --target http://100.64.0.2:8765
```

### Configuration & Credentials (`config` / `credentials`)

```bash
dotacore config list
dotacore config get api.provider
dotacore config set api.provider stratz
dotacore config unset api.provider

dotacore credentials set stratz_api_key
dotacore credentials set stratz_api_key --backend vault
dotacore credentials status [--json]
dotacore credentials delete stratz_api_key
```

## Docker

DotaCore ships as a minimal multi-stage non-root Alpine image (`ghcr.io/ridwan0110/dotacore:latest`) using Python 3.14 (stdlib `compression.zstd`). It stores persistent state in two locations:

- `/config` — `config.yaml`, the encrypted credentials vault (`credentials.enc.json`), and API constants `cache/` (set via `DOTACORE_CONFIG_DIR=/config`)
- `/config/replays` — downloaded/archived replays and `downloads.json`

> **Note:** Docker on Windows cannot access your desktop session, so use Docker for headless `archive` / lookup workloads and the native `dotacore daemon` for `auto-accept` and `failover`.

### Docker Compose (Recommended)

`docker-compose.yml` pulls the prebuilt `ghcr.io` image by default and uses named Docker volumes (`dotacore_replays`, `dotacore_config`):

```bash
# One-shot CLI commands
docker compose run --rm dotacore match -m 9032315904 -e
docker compose run --rm dotacore match -m 9032315904 --download-replay
docker compose run --rm dotacore config set api.provider stratz
docker compose run --rm dotacore archive list
```

For continuous background archiving, edit `docker-compose.yml` to replace `command: ["--help"]` with `command: ["archive", "-p", "YOUR_PROFILE_ID"]` and uncomment `restart: unless-stopped`, then run:

```bash
docker compose up -d
```

- **Switch to local build**: Comment out `image:` (or keep it as a tag) and uncomment the `build:` block in `docker-compose.yml`, then run `docker compose build`.
- **Switch to bind mounts**: In `docker-compose.yml`, comment out the two named volume lines (`dotacore_config`, `dotacore_replays`) and uncomment the `./config:/config` and `./replays:/config/replays` lines. On Linux, uncomment `user: "${UID:-1000}:${GID:-1000}"` if your host UID/GID differs from `1000`.

### Docker Run

Using named Docker volumes (works out of the box as the non-root `dotacore` user, UID `1000`):

```bash
docker run --rm \
  -v dotacore_config:/config \
  -v dotacore_replays:/config/replays \
  ghcr.io/ridwan0110/dotacore:latest match -m 9032315904 --download-replay
```

Using host bind mounts (add `--user "$(id -u):$(id -g)"` on Linux if your UID differs from `1000`):

```bash
docker run --rm \
  --user "$(id -u):$(id -g)" \
  -v "$(pwd)/config:/config" \
  -v "$(pwd)/replays:/config/replays" \
  ghcr.io/ridwan0110/dotacore:latest match -m 9032315904 --download-replay
```

Interactive credential setup or API key env vars (headless Linux containers do not include a desktop OS keyring daemon, so use env vars or the built-in `scrypt+Fernet` vault):

```bash
docker run --rm -it \
  -e DOTACORE_MASTER_PASSWORD="your-master-password" \
  -v dotacore_config:/config \
  ghcr.io/ridwan0110/dotacore:latest credentials set stratz_api_key --backend vault
```

## Running Tests

```bash
pip install -e ".[dev]"
pytest
```

## Building the Wheel

```bash
python -m build
twine check dist/*
```

## Disclaimer

This project is an independent open-source tool and is not affiliated with, authorized, maintained, sponsored, or endorsed by Valve Corporation. Dota and Dota 2 are registered trademarks of Valve Corporation.
