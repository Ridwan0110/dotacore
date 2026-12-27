# DotaCore
[![CI Tests](https://github.com/Ridwan0110/dotacore/actions/workflows/ci.yml/badge.svg)](https://github.com/Ridwan0110/dotacore/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue?logo=python)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green)](https://opensource.org/license/mit/)
[![Version](https://img.shields.io/github/v/release/Ridwan0110/dotacore?include_prereleases&label=version&color=blue)](https://github.com/Ridwan0110/dotacore/releases) <!-- Included pre-release. TODO: After v1.0.0 release, disclude pre-releases. -->
[![GitHub](https://img.shields.io/badge/source-GitHub-blue?logo=github)](https://github.com/Ridwan0110/dotacore)

An extensible Python toolkit and companion app for Dota 2 that features match scoreboards, player match histories, replay downloading (plus decompression), and real-time watch mode automation (such as auto-accepting matches).

## Features

- **Non-Interactive CLI**: Pass flags to execute one command and exit cleanly with POSIX exit codes (`0` success, `1` runtime error, `2` usage error, `130` interrupted). Run with no arguments to show help.
- **Detailed Terminal Scoreboard**: Pass `--expanded-scoreboard` to render full 10-player detailed scoreboards.
- **Player Match History**: Look up recent matches by account ID, Steam64 ID, or profile URL with `--limit` / `--offset` pagination.
- **Smart URL Detection**: Accepts pure Match IDs or pasted match/profile links from **Dotabuff**, **OpenDota**, **Stratz**, or **Steam Community**.
- **Patch Compatibility Verification**: Checks the replay's engine build against your installed Dota 2 version and warns on version mismatches.
- **Version Identification**: Displays the gameplay patch (**e.g. `Dota 7.41`, `Dota 6.88`**) and extracts Valve engine build metadata directly from `.dem` file headers.
- **Auto Accept Match**: Run `dotacore dota auto-accept` (alias: `accept`) to auto accept matches by inspecting `console.log` in the Dota 2 game folder. Requires `-condebug` launch option.

## Installation

Ensure you have Python 3.11+ installed.

> **Note:** Modern Dota 2 replays use Zstandard (`zstd`) compression (even though Valve keeps the `.dem.bz2` filename). Python 3.14+ includes `compression.zstd` in the standard library; on Python 3.11–3.13, installing the wheel automatically installs the `zstandard` package.

Install from a GitHub Release wheel (recommended — installs the `dotacore` CLI command, e.g. `dotacore.exe` on Windows):

```bash
pip install https://github.com/Ridwan0110/dotacore/releases/download/v0.8.0/dotacore-0.8.0-py3-none-any.whl
```

From a cloned repository:

```bash
pip install -e ".[dev]"
```

## Usage

Run with no arguments to view all flags and aliases:

```bash
dotacore
# or: python -m dotacore
```

### Match Lookup & Replays

```bash
# Show match overview card (--match-id aliases: --match, -m)
dotacore match --match-id 9032315904
dotacore match -m https://www.dotabuff.com/matches/9032315904

# Show match overview card + 10-player scoreboard
dotacore match -m 9032315904 --expanded-scoreboard

# Download, decompress, clean up archive, and save to Dota 2's replays folder
dotacore match -m 9032315904 --download-replay

# Combine flags in one command
dotacore match -m 9032315904 --expanded-scoreboard --download-replay
```

Replay download options (used with `dotacore match --download-replay`):
- `-o / --output-dir <dir>`: save to a custom folder instead of Dota 2's `game/dota/replays/`.
- `--dota-path <dir>`: runtime override for the Dota 2 installation directory (available on `match`, `dota`, `archive copy`, and `failover server`).
- `dota launch` subcommand: launch Dota 2 either via Steam URI (`--launch-mode steam_uri`, default) or directly (`--launch-mode direct`, with executable/OS/display safeguards), reusing the existing failover launchers. Accepts `--dota-path <dir>` (direct mode) and `--dota-launch-options "<opts>"`.
- `dota status` subcommand: show whether Dota 2 is running, installation path, actual on-disk size, version/build metadata (`steam.inf` / `appmanifest_570.acf`), and the active or last-logged-in Steam profile. Accepts `--dota-path <dir>` and `--json`.
- `--keep-archive`: keep the compressed archive alongside the `.dem` file.
- `--no-decompress`: save the raw compressed archive without decompressing.
- `--no-parse`: skip automatically requesting/waiting for an OpenDota parse job when replay coordinates are missing.
- `--force`: overwrite an existing replay file instead of skipping download.

### Player Profile History

```bash
# List 10 most recent matches (accepts account ID, Steam64 ID, or profile URL; alias: profile)
dotacore player -p 86745124

# Paginate through older matches
dotacore player -p 86745124 --limit 10 --offset 10
```

### Continuous Monitoring & Auto-Accept Match

Monitoring commands (`dota auto-accept`, `archive -p <id>`, `failover server`, `failover send`) all share the backend `WatchEngine` loop and run continuously until `Ctrl+C`.

1. In Steam, open **Library → Dota 2 → Properties → General → Launch Options** and add `-condebug` so Dota 2 writes `game/dota/console.log`.
2. Start auto-accept (alias: `accept`):

```bash
dotacore dota auto-accept
```

To run `auto-accept` and/or `failover` silently with **no open terminal window** (in your logged-in user session, avoiding Windows Session 0 isolation), use `dotacore daemon` (alias: `agent`):

```bash
dotacore config set daemon.tasks auto-accept,failover-send
dotacore daemon start
dotacore daemon status
dotacore daemon logs --follow
dotacore daemon stop

# Auto-start at user login (always reads daemon.tasks from config.yaml)
dotacore daemon install
dotacore daemon uninstall

# Or send any single continuous command to its own isolated ephemeral daemon (-d / --daemon)
dotacore dota auto-accept -d
dotacore archive -p 86745124 -d
dotacore failover send -d
dotacore daemon stop --task archive   # or --all
```

Optional `dota auto-accept` flags:
- `--restore-focus`: return focus to the previous window after match accept is confirmed (skips with a warning if that window was closed).
- `--dry-run`: log intended focus/`Enter`/restore actions without changing focus or sending keys.
- `--dota-log-path <path>`: override the `console.log` path (useful for custom installs or offline log-file testing).
- `--dota-path <dir>`: override the Dota 2 installation directory.

#### Archiving Profile Matches (`archive`)

Periodically monitor a player profile's recent matches (runs immediately at startup and every 6 hours by default), download available replays as compressed archives into `~/.dotacore/replays/<profile_id>/<match_id>/` (to save disk space, without copying into Dota 2), and index them in `~/.dotacore/replays/downloads.json`:

```bash
dotacore archive -p 86745124
dotacore archive -p 86745124 --archive-interval 6 --limit 15 --no-parse
```

Running `dotacore archive` with no arguments shows the `archive` help menu.

Later, when running `dotacore match -m <match_id> --download-replay`, DotaCore checks `downloads.json` first and decompresses/copies from your local compressed archive into Dota 2 instead of re-downloading from Valve's CDN (keeping the archive intact; pass `--force` to bypass).

Optional archive watch flags:
- `--archive-interval <hours>`: hours between archive scans (default: `6`).
- `--archive-dir <dir>`: root directory for archived replays and `downloads.json` (default: `~/.dotacore/replays`).
- `--limit <n>`: recent matches to scan per cycle (default: `10`).
- `--no-parse`: skip OpenDota parse requests when replay coordinates are missing.

Optional session-only filter flags (combine with AND; repeatable flags use OR within the same field; affect only matches archived during that watch session):
- `--result {win,loss}` / `--side {radiant,dire}` / `--party-mode {solo,party}` / `--exclude-abandons`
- `--lobby-type <type>` / `--game-mode <mode>` / `--exclude-game-mode <mode>` / `--hero <hero>` (repeatable; accept names or numeric IDs)
- `--min-duration <min>` / `--max-duration <min>` / `--max-age-days <days>` / `--since <YYYY-MM-DD>` / `--patch <ver>`
- `--min-kills <n>` / `--max-deaths <n>` / `--min-assists <n>` / `--min-kda <ratio>` / `--max-score-diff <n>`
- `--min-gpm <n>` / `--min-xpm <n>` / `--min-net-worth <n>` / `--min-last-hits <n>`

Manage locally archived replays with `archive` subcommands (aliases: `archives`, `replay`, `replays`; defaults to `~/.dotacore/replays`, or pass `--archive-dir <dir>`):

```bash
dotacore archive list [--profile <id_or_url>] [--json]  # alias: ls
dotacore archive check [--json]
dotacore archive repair [--no-parse] [--json]
dotacore archive copy --match-id <match_id>
dotacore archive copy --all [--no-decompress] [--force]
dotacore archive delete --match-id <match_id> [--json]  # alias: del
dotacore archive delete --profile <id_or_url> [--json]
dotacore archive delete --all [--json]
```

> **Note:** On Windows, auto-accept uses stdlib `ctypes` (no extra dependencies) and verifies Dota 2 is in the foreground before sending `Enter`. On Linux it uses `xdotool` (X11); on macOS it uses `osascript` (requires Accessibility permission).

## Docker

DotaCore ships as a minimal multi-stage non-root Alpine image (`ghcr.io/ridwan0110/dotacore:latest`) using Python 3.14 (stdlib `compression.zstd`). It stores persistent state in two locations:

- `/config` — `config.yaml`, the encrypted credentials vault (`credentials.enc.json`), and API constants `cache/` (set via `DOTACORE_CONFIG_DIR=/config`)
- `/config/replays` — downloaded/archived replays and `downloads.json`

### Docker Compose (Recommended)

`docker-compose.yml` pulls the prebuilt `ghcr.io` image by default and uses named Docker volumes (`dotacore_replays`, `dotacore_config`):

```bash
# One-shot CLI commands
docker compose run --rm dotacore match -m 9032315904 --expanded-scoreboard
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

To run the full unit and integration test suite:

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
