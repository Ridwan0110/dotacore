# CLI Arguments

> **Auto-generated file — do not edit manually.**  
> Source of truth: `dotacore.build_parser()` in `dotacore.py`.  
> Regenerate with: `python scripts/generate_cli_docs.py`

This document tracks all command-line flags, aliases, defaults, usage examples, and exit codes for DotaCore's non-interactive CLI.

Running `python dotacore.py` with no arguments prints `--help` and exits `0`.

## Overview

| Group | Argument Count | Flags |
| --- | --- | --- |
| `options` | 5 | `-h`, `--version`, `--ui`, `--provider`, `--dota-path` |
| `match lookup & replays` | 8 | `--match-id`, `--expanded-scoreboard`, `--download-replay`, `--output-dir`, `--keep-archive`, `--no-decompress`, `--no-parse`, `--force` |
| `player profile history` | 3 | `--profile`, `--limit`, `--offset` |
| `watch mode` | 5 | `--watch`, `--auto-accept-match`, `--restore-focus-on-match-accept`, `--dry-run-auto-accept`, `--dota-log-path` |

## Argument Reference

### options

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--version`, `-V` | flag | — | Show program's version number and exit |
| `--ui` | choice (`cli`) | `cli` | Frontend interface to launch (default: cli) |
| `--provider` | choice (`opendota`, `stratz`) | — | One-shot API provider override (overrides DOTACORE_API_PROVIDER and config.yaml) |
| `--dota-path` | `DIR` | — | Explicit Dota 2 installation directory override at runtime |

### match lookup & replays

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `--match-id`, `--match`, `-m` | `ID_OR_URL` | — | Match ID or URL (OpenDota, Dotabuff, Stratz) to look up (aliases: --match, -m) |
| `--expanded-scoreboard` | flag | `False` | Show the detailed 10-player scoreboard alongside the match card (requires --match-id) |
| `--download-replay` | flag | `False` | Download, decompress, and save replay to Dota 2's replays folder (requires --match-id) |
| `--output-dir`, `-o` | `DIR` | — | Save replay to a custom directory instead of Dota 2's replays folder (requires --download-replay) |
| `--keep-archive` | flag | `False` | Keep the compressed archive file alongside the decompressed .dem (requires --download-replay) |
| `--no-decompress` | flag | `False` | Save the raw compressed archive without decompressing to .dem (requires --download-replay) |
| `--no-parse` | flag | `False` | Do not request/wait for an OpenDota parse job if replay info is missing (requires --download-replay) |
| `--force`, `-f` | flag | `False` | Overwrite an existing replay file instead of skipping download (requires --download-replay) |

### player profile history

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `--profile`, `-p` | `ID_OR_URL` | — | Player Profile ID, Steam64 ID, or URL to list recent matches (alias: -p) |
| `--limit` | `N` | — | Number of recent matches to show for --profile (default: 10) |
| `--offset` | `N` | — | Number of recent matches to skip for --profile pagination (default: 0) |

### watch mode

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `--watch` | flag | `False` | Enable continuous watch loop mode for background tasks (required by --auto-accept-match) |
| `--auto-accept-match` | flag | `False` | Monitor Dota 2 console.log and auto-accept found matches (requires --watch) |
| `--restore-focus-on-match-accept` | flag | `False` | Restore focus to the previous window after match accept is confirmed (requires --auto-accept-match) |
| `--dry-run-auto-accept` | flag | `False` | Log intended auto-accept focus/Enter/restore actions without touching window focus or input |
| `--dota-log-path` | `PATH` | — | Custom path to Dota 2 game/dota/console.log (useful for custom installs or offline testing) |

## Subcommands

### `dotacore.py archive` (aliases: `archives`, `replay`, `replays`)

Start background replay archiving with `-p <id> --watch`, or manage locally archived replays via list/check/repair/copy.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--archive-dir` | `DIR` | — | Root directory for archived replays and downloads.json (default: ./replays) |
| `--provider` | choice (`opendota`, `stratz`) | — | One-shot API provider override for this archive command |

**archiving mode**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `--profile`, `-p` | `ID_OR_URL` | — | Player Profile ID, Steam64 ID, or URL to monitor and archive |
| `--watch` | flag | `False` | Enable continuous watch loop mode to archive replays at startup and on interval (requires --profile) |
| `--archive-interval` | `HOURS` | — | Hours between archive checks (default: 6; requires --watch) |
| `--limit` | `N` | — | Number of recent matches to scan per cycle (default: 10; requires --watch) |
| `--no-parse` | flag | `False` | Do not request/wait for an OpenDota parse job if replay info is missing (requires --watch) |

**archiving filters (session only; require --watch)**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `--result` | choice (`win`, `loss`) | — | Only archive matches with this result for the monitored profile |
| `--lobby-type` | `TYPE` | — | Only archive matches in this lobby type (name or ID; repeatable, e.g. ranked, normal, 7) |
| `--game-mode` | `MODE` | — | Only archive matches in this game mode (name or ID; repeatable, e.g. turbo, 'Ranked All Pick', 22) |
| `--exclude-game-mode` | `MODE` | — | Skip matches in this game mode (name or ID; repeatable, e.g. turbo) |
| `--hero` | `HERO` | — | Only archive matches played on this hero (name or ID; repeatable, e.g. 'Anti-Mage', axe, 1) |
| `--min-duration` | `MIN` | — | Only archive matches lasting at least this many minutes |
| `--max-duration` | `MIN` | — | Only archive matches lasting at most this many minutes |
| `--min-kills` | `N` | — | Only archive matches where the player has at least N kills |
| `--max-deaths` | `N` | — | Only archive matches where the player has at most N deaths |
| `--min-assists` | `N` | — | Only archive matches where the player has at least N assists |
| `--min-kda` | `RATIO` | — | Only archive matches with KDA ratio ((kills + assists) / max(1, deaths)) >= RATIO |
| `--side` | choice (`radiant`, `dire`) | — | Only archive matches played on the specified side |
| `--exclude-abandons` | flag | `False` | Skip matches where the monitored player has leaver_status > 0 (disconnect/abandon) |
| `--party-mode` | choice (`solo`, `party`) | — | Only archive solo queue (party_size=1) or party queue (party_size>=2) matches |
| `--max-score-diff` | `N` | — | Only archive close matches where \|radiant_score - dire_score\| <= N |
| `--min-gpm` | `N` | — | Only archive matches where the player achieved at least N GPM |
| `--min-xpm` | `N` | — | Only archive matches where the player achieved at least N XPM |
| `--min-net-worth` | `N` | — | Only archive matches where the player ended with at least N net worth |
| `--min-last-hits` | `N` | — | Only archive matches where the player achieved at least N last hits |
| `--patch` | `VER` | — | Only archive matches played on this Dota 2 patch (e.g. 7.41) |
| `--max-age-days` | `DAYS` | — | Only archive matches played within the last DAYS days |
| `--since` | `YYYY-MM-DD` | — | Only archive matches played on or after this UTC date (YYYY-MM-DD) |

**Examples**

```bash
python dotacore.py archive -p 86745124 --watch
python dotacore.py archive -p 86745124 --watch --result win --lobby-type ranked --min-kda 3
python dotacore.py archive -p 86745124 --watch --archive-interval 6 --limit 15
python dotacore.py archive list
python dotacore.py archive ls --profile 86745124
python dotacore.py archive check --json
python dotacore.py archive repair
python dotacore.py archive copy --match-id 9032315904
python dotacore.py archive copy --all
python dotacore.py archive delete --match-id 9032315904
python dotacore.py archive del --profile 86745124
python dotacore.py archive delete --all
```

#### `dotacore.py archive list` (alias: `ls`)

List archived replays stored in downloads.json.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--archive-dir` | `DIR` | — | Root directory for archived replays and downloads.json (default: ./replays) |
| `--provider` | choice (`opendota`, `stratz`) | — | One-shot API provider override for this archive command |
| `--profile`, `-p` | `ID_OR_URL` | — | Filter archived replays by player Profile ID, Steam64 ID, or URL |
| `--json` | flag | `False` | Print output as machine-readable JSON |

#### `dotacore.py archive check`

Check whether every recorded replay still exists and is intact on disk.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--archive-dir` | `DIR` | — | Root directory for archived replays and downloads.json (default: ./replays) |
| `--provider` | choice (`opendota`, `stratz`) | — | One-shot API provider override for this archive command |
| `--json` | flag | `False` | Print output as machine-readable JSON |

#### `dotacore.py archive repair`

Run integrity check internally and attempt to fix detected archive issues.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--archive-dir` | `DIR` | — | Root directory for archived replays and downloads.json (default: ./replays) |
| `--provider` | choice (`opendota`, `stratz`) | — | One-shot API provider override for this archive command |
| `--no-parse` | flag | — | Do not request/wait for an OpenDota parse job when re-downloading missing replays |
| `--json` | flag | `False` | Print output as machine-readable JSON |

#### `dotacore.py archive copy` (alias: `cp`)

Copy or decompress one or all archived replays without modifying the archive store.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--archive-dir` | `DIR` | — | Root directory for archived replays and downloads.json (default: ./replays) |
| `--provider` | choice (`opendota`, `stratz`) | — | One-shot API provider override for this archive command |
| `--match-id`, `--match`, `-m` | `ID_OR_URL` | — | Match ID or URL of the archived replay to copy |
| `--all` | flag | `False` | Copy all archived replays to the target directory |
| `--dota-path` | `DIR` | — | Explicit Dota 2 installation directory override |
| `--output-dir`, `-o` | `DIR` | — | Copy replay(s) to a custom directory instead of Dota 2's replays folder |
| `--no-decompress` | flag | `False` | Copy compressed archive files as-is without decompressing to .dem |
| `--force`, `-f` | flag | `False` | Overwrite existing replay files in the destination folder |

#### `dotacore.py archive delete` (alias: `del`)

Delete one match, one profile's matches, or all archived replays and prune empty folders.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--archive-dir` | `DIR` | — | Root directory for archived replays and downloads.json (default: ./replays) |
| `--provider` | choice (`opendota`, `stratz`) | — | One-shot API provider override for this archive command |
| `--match-id`, `--match`, `-m` | `ID_OR_URL` | — | Match ID or URL of the archived replay to delete |
| `--profile`, `-p` | `ID_OR_URL` | — | Delete all archived replays for this player Profile ID, Steam64 ID, or URL |
| `--all` | flag | `False` | Delete all archived replays tracked in downloads.json |
| `--json` | flag | `False` | Print output as machine-readable JSON |

### `dotacore.py credentials` (aliases: `cred`, `creds`, `auth`)

Securely store, inspect, and delete API keys such as stratz_api_key and opendota_api_key using the OS keyring or an scrypt+Fernet encrypted vault.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |

**Examples**

```bash
python dotacore.py credentials set stratz_api_key
python dotacore.py credentials set stratz_api_key --backend vault
python dotacore.py credentials status
python dotacore.py credentials status --json
python dotacore.py credentials delete stratz_api_key
```

#### `dotacore.py credentials set`

Save a secret credential without exposing it on the command line or shell history.

**positional arguments**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `key` | choice (`discord_webhook`, `failover_token`, `opendota_api_key`, `stratz_api_key`) | — | Credential key to store (discord_webhook, failover_token, opendota_api_key, stratz_api_key) |

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |
| `--backend` | choice (`auto`, `keyring`, `vault`) | `auto` | Storage backend: auto (OS keyring, else encrypted vault), keyring, or vault (default: auto) |
| `--from-stdin` | flag | `False` | Read the secret value from standard input instead of prompting interactively |

#### `dotacore.py credentials status`

Display whether each credential is configured, its active source, and safe storage diagnostics.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |
| `--json` | flag | `False` | Print output as machine-readable JSON (never includes raw secrets) |

#### `dotacore.py credentials delete` (aliases: `del`, `rm`)

Remove a stored credential entry without affecting shell environment variables.

**positional arguments**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `key` | choice (`discord_webhook`, `failover_token`, `opendota_api_key`, `stratz_api_key`) | — | Credential key to delete (discord_webhook, failover_token, opendota_api_key, stratz_api_key) |

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |
| `--backend` | choice (`all`, `keyring`, `vault`) | `all` | Backend to delete from: all, keyring, or vault (default: all) |

### `dotacore.py config` (alias: `cfg`)

Manage persistent non-secret DotaCore configuration stored in ~/.dotacore/config.yaml (powered by redu_config_manager).

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |

**Examples**

```bash
python dotacore.py config list
python dotacore.py config get api.provider
python dotacore.py config set api.provider stratz
python dotacore.py config unset api.provider
```

#### `dotacore.py config get`

Display the effective value and active source (env, config, or default).

**positional arguments**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `key` | choice (`api.provider`, `failover.bind_host`, `failover.interval_seconds`, `failover.launch_mode`, `failover.port`, `failover.ready_mode`, `failover.steam_id`, `failover.target_url`, `failover.timeout_seconds`) | — | Configuration key (api.provider, failover.bind_host, failover.interval_seconds, failover.launch_mode, failover.port, failover.ready_mode, failover.steam_id, failover.target_url, failover.timeout_seconds) |

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--json` | flag | `False` | Print output as machine-readable JSON |

#### `dotacore.py config set`

Save a setting in ~/.dotacore/config.yaml (or --config-path).

**positional arguments**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `key` | choice (`api.provider`, `failover.bind_host`, `failover.interval_seconds`, `failover.launch_mode`, `failover.port`, `failover.ready_mode`, `failover.steam_id`, `failover.target_url`, `failover.timeout_seconds`) | — | Configuration key (api.provider, failover.bind_host, failover.interval_seconds, failover.launch_mode, failover.port, failover.ready_mode, failover.steam_id, failover.target_url, failover.timeout_seconds) |
| `value` | `VALUE` | — | Value to assign to the configuration key |

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |

#### `dotacore.py config unset` (aliases: `reset`, `delete`)

Delete a key from ~/.dotacore/config.yaml without changing env vars.

**positional arguments**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `key` | choice (`api.provider`, `failover.bind_host`, `failover.interval_seconds`, `failover.launch_mode`, `failover.port`, `failover.ready_mode`, `failover.steam_id`, `failover.target_url`, `failover.timeout_seconds`) | — | Configuration key (api.provider, failover.bind_host, failover.interval_seconds, failover.launch_mode, failover.port, failover.ready_mode, failover.steam_id, failover.target_url, failover.timeout_seconds) |

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |

#### `dotacore.py config list` (alias: `ls`)

Show effective values, defaults, active source, and env var overrides.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--json` | flag | `False` | Print output as machine-readable JSON |

### `dotacore.py failover`

Connect a primary gaming PC to an always-on backup Windows machine over Tailscale/LAN so Dota 2 launches automatically after an unexpected shutdown.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |

**Examples**

```bash
python dotacore.py failover setup
python dotacore.py failover setup --role server
python dotacore.py failover server --bind 100.64.0.2 --port 8765 --timeout 15
python dotacore.py failover server --bind 100.64.0.2 --dry-run
python dotacore.py failover send --target http://100.64.0.2:8765
python dotacore.py failover send --target http://100.64.0.2:8765 --ready-mode dota
python dotacore.py failover status --target http://100.64.0.2:8765
python dotacore.py failover stand-down --target http://100.64.0.2:8765
python dotacore.py failover reset --target http://100.64.0.2:8765
```

#### `dotacore.py failover server` (aliases: `standby`, `listen`)

Start the authenticated HTTP dead-man switch listener on the backup machine.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |
| `--bind` | `IP` | — | IP address to bind (overrides failover.bind_host; default: 127.0.0.1) |
| `--port` | `PORT` | — | TCP port to listen on (overrides failover.port; default: 8765) |
| `--timeout` | `SEC` | — | Seconds without heartbeat while ready before triggering launch (default: 15) |
| `--launch-mode` | choice (`steam_uri`, `direct`) | — | How to launch Dota 2 on trigger (overrides failover.launch_mode; default: steam_uri) |
| `--steam-id` | `ID` | — | Expected Steam ID (32-bit account ID or 64-bit SteamID64; overrides failover.steam_id) |
| `--discord-webhook` | `URL` | — | One-shot Discord webhook URL override (persistent value is stored via credentials set discord_webhook) |
| `--dota-path` | `DIR` | — | Explicit Dota 2 installation directory override for --launch-mode direct |
| `--dota-launch-options` | `OPTS` | — | Raw Dota 2 launch options string passed on failover launch (quote it, e.g. "-novid -condebug") |
| `--skip-auto-switch` | flag | `False` | Do not auto-switch mismatched Steam accounts at server startup (only report readiness) |
| `--dry-run` | flag | `False` | Log and notify on trigger without actually launching Dota 2 |

#### `dotacore.py failover send` (alias: `heartbeat`)

Monitor local Dota 2 state and send heartbeats; sends stand-down on clean exit.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |
| `--target` | `URL` | — | Backup failover server URL (overrides failover.target_url, e.g. http://100.x.y.z:8765) |
| `--interval` | `SEC` | — | Seconds between heartbeats (overrides failover.interval_seconds; default: 2) |
| `--ready-mode` | choice (`match`, `dota`, `always`) | — | Condition to mark backup ready (overrides failover.ready_mode; default: match) |
| `--sender-id` | `NAME` | — | Identifier reported to the backup server (default: hostname) |
| `--dota-log-path` | `PATH` | — | Custom path to Dota 2 game/dota/console.log for --ready-mode match |

#### `dotacore.py failover status`

Fetch the sanitized failover server status snapshot via HMAC-authenticated GET /api/v1/status.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |
| `--target` | `URL` | — | Backup failover server URL (overrides failover.target_url) |
| `--json` | flag | `False` | Print output as machine-readable JSON |

#### `dotacore.py failover stand-down`

Send an authenticated stand-down request so the backup returns to idle.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |
| `--target` | `URL` | — | Backup failover server URL (overrides failover.target_url) |
| `--reason` | `TEXT` | `manual_cli` | Stand-down reason recorded by the backup server (default: manual_cli) |
| `--sender-id` | `NAME` | — | Identifier reported to the backup server (default: hostname) |

#### `dotacore.py failover reset`

Send an authenticated reset request so the backup can become ready again.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |
| `--target` | `URL` | — | Backup failover server URL (overrides failover.target_url) |
| `--reason` | `TEXT` | `manual_reset` | Reset reason recorded by the backup server (default: manual_reset) |
| `--sender-id` | `NAME` | — | Identifier reported to the backup server (default: hostname) |

#### `dotacore.py failover setup` (aliases: `init`, `configure`)

Guided macro that writes persistent failover settings to ~/.dotacore/config.yaml and stores failover_token / discord_webhook securely via CredentialManager. Leave any prompt empty to skip it.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |
| `--role` | choice (`server`, `send`, `both`) | — | Which side of failover to configure (prompts if omitted) |
| `--backend` | choice (`auto`, `keyring`, `vault`) | `auto` | Secret storage backend for failover_token and discord_webhook (default: auto) |

### `dotacore.py dota` (alias: `game`)

Manage and inspect the local Dota 2 client.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |

#### `dotacore.py dota launch`

Launch Dota 2 safely after checking display availability (Linux/Docker), executable existence, and OS permissions (for --launch-mode direct), or delegate launching to Steam via a steam:// URI.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--launch-mode` | choice (`steam_uri`, `direct`) | `steam_uri` | How to launch Dota 2: Steam URI or direct executable (default: steam_uri) |
| `--dota-path` | `DIR` | — | Explicit Dota 2 installation directory override (for --launch-mode direct) |
| `--dota-launch-options` | `OPTS` | — | Raw Dota 2 launch options string passed to the game (quote it, e.g. "-novid -condebug"; outer whitespace is trimmed) |
| `--steam-id` | `ID` | — | Expected Steam ID (32-bit account ID or 64-bit SteamID64) to verify or switch to before launching |

**Examples**

```bash
python dotacore.py dota launch
python dotacore.py dota launch --launch-mode direct
python dotacore.py dota launch --launch-mode direct --dota-path "D:/SteamLibrary/steamapps/common/dota 2 beta"
python dotacore.py dota launch --dota-launch-options "-novid -condebug"
python dotacore.py dota launch --steam-id 86745124
```

#### `dotacore.py dota status`

Inspect local Dota 2 running state, install path, actual on-disk size, version/build metadata, and the currently logged-in (or last logged-in) Steam profile.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--dota-path` | `DIR` | — | Explicit Dota 2 installation directory override |
| `--json` | flag | `False` | Print output as machine-readable JSON |

**Examples**

```bash
python dotacore.py dota status
python dotacore.py dota status --json
python dotacore.py dota status --dota-path "D:/SteamLibrary/steamapps/common/dota 2 beta"
```

## Examples

```bash
python dotacore.py -m 9032315904
python dotacore.py -m 9032315904 --expanded-scoreboard
python dotacore.py -m 9032315904 --download-replay
python dotacore.py -m https://www.dotabuff.com/matches/9032315904 --expanded-scoreboard --download-replay
python dotacore.py -m 9032315904 --download-replay -o ./my_replays --keep-archive
python dotacore.py -p 86745124 --limit 10 --offset 0
python dotacore.py --watch --auto-accept-match
python dotacore.py dota launch
python dotacore.py dota status
```

## Exit Codes

| Code | Meaning |
| --- | --- |
| `0` | Success (or help displayed with no arguments). |
| `1` | Runtime error (API failure, missing match/profile, expired replay, I/O error). |
| `2` | CLI usage error (unknown flag, invalid combination, or out-of-range value). |
| `130` | Interrupted by user (Ctrl+C). |
