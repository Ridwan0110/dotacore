# CLI Arguments

> **Auto-generated file — do not edit manually.**  
> Source of truth: `dotacore.cli.build_parser()` in `src/dotacore/cli.py` and `src/dotacore/cli_examples.py`.  
> Regenerate with: `python scripts/generate_cli_docs.py`

This document tracks all command-line flags, aliases, defaults, usage examples, and exit codes for DotaCore's non-interactive CLI.

Running `dotacore` with no arguments prints `--help` and exits `0`.
Pass `--examples` (with or without `--help`) to print usage examples for a command without executing it.

## Overview

| Group | Argument Count | Flags |
| --- | --- | --- |
| `options` | 4 | `-h`, `--examples`, `--version`, `--ui` |

## Argument Reference

### options

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--examples` | flag | `False` | Show usage examples alongside help output and exit (implies --help) |
| `--version`, `-V` | flag | — | Show program's version number and exit |
| `--ui` | choice (`cli`) | `cli` | Frontend interface to launch (default: cli) |

## Subcommands

### `dotacore match`

Fetch match overview cards, 10-player scoreboards, and download/decompress Dota 2 replay files from Valve CDN servers (reusing local archives when available).

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--examples` | flag | — | Show usage examples alongside help output and exit (implies --help) |
| `--provider` | choice (`opendota`, `stratz`) | — | One-shot API provider override (overrides DOTACORE_API_PROVIDER and config.yaml) |
| `--dota-path` | `DIR` | — | Explicit Dota 2 installation directory override at runtime |

**match lookup & replays**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `--match-id`, `--match`, `-m` | `ID_OR_URL` | — | Match ID or URL (OpenDota, Dotabuff, Stratz) to look up (aliases: --match, -m) |
| `--expanded-scoreboard`, `-e` | flag | `False` | Show the detailed 10-player scoreboard alongside the match card (requires --match-id) |
| `--download-replay` | flag | `False` | Download, decompress, and save replay to Dota 2's replays folder (requires --match-id) |
| `--output-dir`, `-o` | `DIR` | — | Save replay to a custom directory instead of Dota 2's replays folder (requires --download-replay) |
| `--keep-archive` | flag | `False` | Keep the compressed archive file alongside the decompressed .dem (requires --download-replay) |
| `--no-decompress` | flag | `False` | Save the raw compressed archive without decompressing to .dem (requires --download-replay) |
| `--no-parse` | flag | `False` | Do not request/wait for an OpenDota parse job if replay info is missing (requires --download-replay) |
| `--force`, `-f` | flag | `False` | Overwrite an existing replay file instead of skipping download (requires --download-replay) |

**Examples**

| Command | Description |
| --- | --- |
| `dotacore match -m 9032315904` | Show match overview card |
| `dotacore match -m 9032315904 --expanded-scoreboard` | Show match overview card with 10-player scoreboard |
| `dotacore match -m 9032315904 --download-replay` | Download and decompress replay into Dota 2's replays folder |
| `dotacore match -m https://www.dotabuff.com/matches/9032315904 --expanded-scoreboard --download-replay` | Look up a match URL, show scoreboard, and download replay |
| `dotacore match -m 9032315904 --download-replay -o ./my_replays --keep-archive` | Save replay to a custom folder and keep the compressed archive |

### `dotacore player` (alias: `profile`)

List recent matches for a player profile (Account ID, Steam64 ID, or URL) with pagination support.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--examples` | flag | — | Show usage examples alongside help output and exit (implies --help) |
| `--provider` | choice (`opendota`, `stratz`) | — | One-shot API provider override (overrides DOTACORE_API_PROVIDER and config.yaml) |

**player profile history**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `--profile`, `-p` | `ID_OR_URL` | — | Player Profile ID, Steam64 ID, or URL to list recent matches (alias: -p) |
| `--limit` | `N` | — | Number of recent matches to show for --profile (default: 10) |
| `--offset` | `N` | — | Number of recent matches to skip for --profile pagination (default: 0) |

**Examples**

| Command | Description |
| --- | --- |
| `dotacore player -p 86745124` | List 10 most recent matches for a player profile |
| `dotacore player -p 86745124 --limit 10 --offset 10` | Paginate through older matches for a player profile |
| `dotacore profile -p https://www.opendota.com/players/86745124` | Look up player match history via URL using the profile alias |

### `dotacore archive` (aliases: `archives`, `replay`, `replays`)

Start continuous background replay archiving with `-p <id>`, or manage locally archived replays via list/check/repair/copy/delete.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--archive-dir` | `DIR` | — | Root directory for archived replays and downloads.json (default: ~/.dotacore/replays) |
| `--provider` | choice (`opendota`, `stratz`) | — | One-shot API provider override for this archive command |
| `--examples` | flag | — | Show usage examples alongside help output and exit (implies --help) |

**archiving mode**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `--profile`, `-p` | `ID_OR_URL` | — | Player Profile ID, Steam64 ID, or URL to monitor and archive |
| `--archive-interval` | `HOURS` | — | Hours between archive checks (default: 6; requires --profile) |
| `--limit` | `N` | — | Number of recent matches to scan per cycle (default: 10; requires --profile) |
| `--no-parse` | flag | `False` | Do not request/wait for an OpenDota parse job if replay info is missing (requires --profile) |
| `--daemon`, `-d` | flag | `False` | Run archiving in an isolated background daemon process (global archive lock) |

**archiving filters (session only; require --profile)**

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

| Command | Description |
| --- | --- |
| `dotacore archive -p 86745124` | Start background replay archiving for a profile |
| `dotacore archive -p 86745124 --result win --lobby-type ranked --min-kda 3` | Archive only ranked wins with KDA >= 3 |
| `dotacore archive -p 86745124 --archive-interval 6 --limit 15` | Scan the 15 most recent matches every 6 hours |
| `dotacore archive list` | List all archived replays |
| `dotacore archive ls --profile 86745124` | List archived replays for one profile |
| `dotacore archive check --json` | Verify archived replays on disk as JSON |
| `dotacore archive repair` | Repair missing, empty, or untracked archive entries |
| `dotacore archive copy --match-id 9032315904` | Copy one archived replay into Dota 2 |
| `dotacore archive copy --all` | Copy all archived replays into Dota 2 |
| `dotacore archive delete --match-id 9032315904` | Delete one archived replay |
| `dotacore archive del --profile 86745124` | Delete all archived replays for one profile |
| `dotacore archive delete --all` | Delete all archived replays |

#### `dotacore archive list` (alias: `ls`)

List archived replays stored in downloads.json.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--archive-dir` | `DIR` | — | Root directory for archived replays and downloads.json (default: ~/.dotacore/replays) |
| `--provider` | choice (`opendota`, `stratz`) | — | One-shot API provider override for this archive command |
| `--profile`, `-p` | `ID_OR_URL` | — | Filter archived replays by player Profile ID, Steam64 ID, or URL |
| `--json` | flag | `False` | Print output as machine-readable JSON |

#### `dotacore archive check`

Check whether every recorded replay still exists and is intact on disk.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--archive-dir` | `DIR` | — | Root directory for archived replays and downloads.json (default: ~/.dotacore/replays) |
| `--provider` | choice (`opendota`, `stratz`) | — | One-shot API provider override for this archive command |
| `--json` | flag | `False` | Print output as machine-readable JSON |

#### `dotacore archive repair`

Run integrity check internally and attempt to fix detected archive issues.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--archive-dir` | `DIR` | — | Root directory for archived replays and downloads.json (default: ~/.dotacore/replays) |
| `--provider` | choice (`opendota`, `stratz`) | — | One-shot API provider override for this archive command |
| `--no-parse` | flag | — | Do not request/wait for an OpenDota parse job when re-downloading missing replays |
| `--json` | flag | `False` | Print output as machine-readable JSON |

#### `dotacore archive copy` (alias: `cp`)

Copy or decompress one or all archived replays without modifying the archive store.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--archive-dir` | `DIR` | — | Root directory for archived replays and downloads.json (default: ~/.dotacore/replays) |
| `--provider` | choice (`opendota`, `stratz`) | — | One-shot API provider override for this archive command |
| `--match-id`, `--match`, `-m` | `ID_OR_URL` | — | Match ID or URL of the archived replay to copy |
| `--all` | flag | `False` | Copy all archived replays to the target directory |
| `--dota-path` | `DIR` | — | Explicit Dota 2 installation directory override |
| `--output-dir`, `-o` | `DIR` | — | Copy replay(s) to a custom directory instead of Dota 2's replays folder |
| `--no-decompress` | flag | `False` | Copy compressed archive files as-is without decompressing to .dem |
| `--force`, `-f` | flag | `False` | Overwrite existing replay files in the destination folder |

#### `dotacore archive delete` (alias: `del`)

Delete one match, one profile's matches, or all archived replays and prune empty folders.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--archive-dir` | `DIR` | — | Root directory for archived replays and downloads.json (default: ~/.dotacore/replays) |
| `--provider` | choice (`opendota`, `stratz`) | — | One-shot API provider override for this archive command |
| `--match-id`, `--match`, `-m` | `ID_OR_URL` | — | Match ID or URL of the archived replay to delete |
| `--profile`, `-p` | `ID_OR_URL` | — | Delete all archived replays for this player Profile ID, Steam64 ID, or URL |
| `--all` | flag | `False` | Delete all archived replays tracked in downloads.json |
| `--json` | flag | `False` | Print output as machine-readable JSON |

### `dotacore credentials` (aliases: `cred`, `creds`, `auth`)

Securely store, inspect, and delete API keys such as stratz_api_key and opendota_api_key using the OS keyring or an scrypt+Fernet encrypted vault.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |
| `--examples` | flag | — | Show usage examples alongside help output and exit (implies --help) |

**Examples**

| Command | Description |
| --- | --- |
| `dotacore credentials set stratz_api_key` | Store Stratz API key securely |
| `dotacore credentials set stratz_api_key --backend vault` | Store Stratz API key in the encrypted local vault |
| `dotacore credentials status` | Show redacted credential status |
| `dotacore credentials status --json` | Show redacted credential status as JSON |
| `dotacore credentials delete stratz_api_key` | Delete stored Stratz API key |

#### `dotacore credentials set`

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

#### `dotacore credentials status`

Display whether each credential is configured, its active source, and safe storage diagnostics.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |
| `--json` | flag | `False` | Print output as machine-readable JSON (never includes raw secrets) |

#### `dotacore credentials delete` (aliases: `del`, `rm`)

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

### `dotacore config` (alias: `cfg`)

Manage persistent non-secret DotaCore configuration stored in ~/.dotacore/config.yaml (powered by redu_config_manager).

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--examples` | flag | — | Show usage examples alongside help output and exit (implies --help) |

**Examples**

| Command | Description |
| --- | --- |
| `dotacore config list` | List all configuration keys and effective values |
| `dotacore config get api.provider` | Show the active API provider setting |
| `dotacore config set api.provider stratz` | Switch default API provider to Stratz |
| `dotacore config unset api.provider` | Reset API provider back to its default |

#### `dotacore config get`

Display the effective value and active source (env, config, or default).

**positional arguments**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `key` | choice (`api.provider`, `archive.dir`, `archive.interval_hours`, `archive.no_parse`, `archive.profile_id`, `archive.scan_limit`, `daemon.auto_accept_restore_focus`, `daemon.tasks`, `failover.bind_host`, `failover.interval_seconds`, `failover.launch_mode`, `failover.port`, `failover.ready_mode`, `failover.steam_id`, `failover.target_url`, `failover.timeout_seconds`) | — | Configuration key (api.provider, archive.dir, archive.interval_hours, archive.no_parse, archive.profile_id, archive.scan_limit, daemon.auto_accept_restore_focus, daemon.tasks, failover.bind_host, failover.interval_seconds, failover.launch_mode, failover.port, failover.ready_mode, failover.steam_id, failover.target_url, failover.timeout_seconds) |

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--json` | flag | `False` | Print output as machine-readable JSON |

#### `dotacore config set`

Save a setting in ~/.dotacore/config.yaml (or --config-path).

**positional arguments**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `key` | choice (`api.provider`, `archive.dir`, `archive.interval_hours`, `archive.no_parse`, `archive.profile_id`, `archive.scan_limit`, `daemon.auto_accept_restore_focus`, `daemon.tasks`, `failover.bind_host`, `failover.interval_seconds`, `failover.launch_mode`, `failover.port`, `failover.ready_mode`, `failover.steam_id`, `failover.target_url`, `failover.timeout_seconds`) | — | Configuration key (api.provider, archive.dir, archive.interval_hours, archive.no_parse, archive.profile_id, archive.scan_limit, daemon.auto_accept_restore_focus, daemon.tasks, failover.bind_host, failover.interval_seconds, failover.launch_mode, failover.port, failover.ready_mode, failover.steam_id, failover.target_url, failover.timeout_seconds) |
| `value` | `VALUE` | — | Value to assign to the configuration key |

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |

#### `dotacore config unset` (aliases: `reset`, `delete`)

Delete a key from ~/.dotacore/config.yaml without changing env vars.

**positional arguments**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `key` | choice (`api.provider`, `archive.dir`, `archive.interval_hours`, `archive.no_parse`, `archive.profile_id`, `archive.scan_limit`, `daemon.auto_accept_restore_focus`, `daemon.tasks`, `failover.bind_host`, `failover.interval_seconds`, `failover.launch_mode`, `failover.port`, `failover.ready_mode`, `failover.steam_id`, `failover.target_url`, `failover.timeout_seconds`) | — | Configuration key (api.provider, archive.dir, archive.interval_hours, archive.no_parse, archive.profile_id, archive.scan_limit, daemon.auto_accept_restore_focus, daemon.tasks, failover.bind_host, failover.interval_seconds, failover.launch_mode, failover.port, failover.ready_mode, failover.steam_id, failover.target_url, failover.timeout_seconds) |

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |

#### `dotacore config list` (alias: `ls`)

Show effective values, defaults, active source, and env var overrides.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--json` | flag | `False` | Print output as machine-readable JSON |

### `dotacore failover`

Connect a primary gaming PC to an always-on backup Windows machine over Tailscale/LAN so Dota 2 launches automatically after an unexpected shutdown.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |
| `--examples` | flag | — | Show usage examples alongside help output and exit (implies --help) |

**Examples**

| Command | Description |
| --- | --- |
| `dotacore failover setup` | Run interactive failover setup wizard |
| `dotacore failover setup --role server` | Configure backup server settings interactively |
| `dotacore failover server --bind 100.64.0.2 --port 8765 --timeout 15` | Start backup failover server listening on Tailscale IP |
| `dotacore failover server --bind 100.64.0.2 --dry-run` | Run failover server in dry-run mode without launching Dota 2 |
| `dotacore failover send --target http://100.64.0.2:8765` | Send heartbeats from primary PC to backup server |
| `dotacore failover send --target http://100.64.0.2:8765 --ready-mode dota` | Mark backup ready whenever Dota 2 is running |
| `dotacore failover status --target http://100.64.0.2:8765` | Query current failover server status |
| `dotacore failover stand-down --target http://100.64.0.2:8765` | Cancel an active ready countdown on the backup server |
| `dotacore failover reset --target http://100.64.0.2:8765` | Clear a triggered failover latch back to idle |

#### `dotacore failover server` (aliases: `standby`, `listen`)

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
| `--daemon`, `-d` | flag | `False` | Run the failover server in an isolated background daemon process |

#### `dotacore failover send` (alias: `heartbeat`)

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
| `--daemon`, `-d` | flag | `False` | Run the failover sender in an isolated background daemon process |

#### `dotacore failover status`

Fetch the sanitized failover server status snapshot via HMAC-authenticated GET /api/v1/status.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |
| `--target` | `URL` | — | Backup failover server URL (overrides failover.target_url) |
| `--json` | flag | `False` | Print output as machine-readable JSON |

#### `dotacore failover stand-down`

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

#### `dotacore failover reset`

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

#### `dotacore failover setup` (aliases: `init`, `configure`)

Guided macro that writes persistent failover settings to ~/.dotacore/config.yaml and stores failover_token / discord_webhook securely via CredentialManager. Leave any prompt empty to skip it.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |
| `--role` | choice (`server`, `send`, `both`) | — | Which side of failover to configure (prompts if omitted) |
| `--backend` | choice (`auto`, `keyring`, `vault`) | `auto` | Secret storage backend for failover_token and discord_webhook (default: auto) |

### `dotacore dota` (alias: `game`)

Manage and inspect the local Dota 2 client.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |

#### `dotacore dota launch`

Launch Dota 2 safely after checking display availability (Linux/Docker), executable existence, and OS permissions (for --launch-mode direct), or delegate launching to Steam via a steam:// URI.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--examples` | flag | — | Show usage examples alongside help output and exit (implies --help) |
| `--launch-mode` | choice (`steam_uri`, `direct`) | `steam_uri` | How to launch Dota 2: Steam URI or direct executable (default: steam_uri) |
| `--dota-path` | `DIR` | — | Explicit Dota 2 installation directory override (for --launch-mode direct) |
| `--dota-launch-options` | `OPTS` | — | Raw Dota 2 launch options string passed to the game (quote it, e.g. "-novid -condebug"; outer whitespace is trimmed) |
| `--steam-id` | `ID` | — | Expected Steam ID (32-bit account ID or 64-bit SteamID64) to verify or switch to before launching |

**Examples**

| Command | Description |
| --- | --- |
| `dotacore dota launch` | Launch Dota 2 via Steam URI |
| `dotacore dota launch --launch-mode direct` | Launch Dota 2 executable directly |
| `dotacore dota launch --launch-mode direct --dota-path "D:/SteamLibrary/steamapps/common/dota 2 beta"` | Launch Dota 2 directly from a custom install directory |
| `dotacore dota launch --dota-launch-options "-novid -condebug"` | Pass custom launch options to Dota 2 |
| `dotacore dota launch --steam-id 86745124` | Verify or switch Steam account before launching |

#### `dotacore dota status`

Inspect local Dota 2 running state, install path, actual on-disk size, version/build metadata, and the currently logged-in (or last logged-in) Steam profile.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--examples` | flag | — | Show usage examples alongside help output and exit (implies --help) |
| `--dota-path` | `DIR` | — | Explicit Dota 2 installation directory override |
| `--json` | flag | `False` | Print output as machine-readable JSON |

**Examples**

| Command | Description |
| --- | --- |
| `dotacore dota status` | Show local Dota 2 and Steam profile status |
| `dotacore dota status --json` | Print Dota 2 status as JSON |
| `dotacore dota status --dota-path "D:/SteamLibrary/steamapps/common/dota 2 beta"` | Inspect a Dota 2 installation at a custom path |

#### `dotacore dota auto-accept` (alias: `accept`)

Tail Dota 2's game/dota/console.log (requires -condebug) and automatically focus Dota 2 and press Enter when a match is found. Runs continuously.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--examples` | flag | — | Show usage examples alongside help output and exit (implies --help) |
| `--restore-focus` | flag | `False` | Restore focus to the previous window after match accept is confirmed |
| `--dry-run` | flag | `False` | Log intended focus/Enter/restore actions without touching window focus or input |
| `--dota-log-path` | `PATH` | — | Custom path to Dota 2 game/dota/console.log (useful for custom installs or offline testing) |
| `--dota-path` | `DIR` | — | Explicit Dota 2 installation directory override |
| `--daemon`, `-d` | flag | `False` | Run auto-accept in an isolated background daemon process |

**Examples**

| Command | Description |
| --- | --- |
| `dotacore dota auto-accept` | Monitor console.log and auto-accept found matches |
| `dotacore dota auto-accept --restore-focus` | Return focus to the previous window after match accept is confirmed |
| `dotacore dota accept --dry-run` | Preview auto-accept actions without changing focus or sending keys (alias: accept) |
| `dotacore dota auto-accept --dota-log-path "./console.log"` | Monitor a custom console.log path for offline testing |

### `dotacore daemon` (alias: `agent`)

Manage DotaCore's windowless user-session background daemon. Runs in the logged-in desktop session (never Session 0) so desktop features like auto-accept and Steam launch keep working seamlessly.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |
| `--examples` | flag | — | Show usage examples alongside help output and exit (implies --help) |

**Examples**

| Command | Description |
| --- | --- |
| `dotacore daemon start --tasks auto-accept,failover-send` | Start background daemon running auto-accept and failover heartbeats |
| `dotacore daemon status` | Show daemon PID, uptime, tasks, and autostart state |
| `dotacore daemon status --json` | Print daemon status as machine-readable JSON |
| `dotacore daemon logs --lines 100` | Show the last 100 lines of daemon.log |
| `dotacore daemon logs --follow` | Stream new daemon log lines until Ctrl+C |
| `dotacore daemon stop` | Gracefully stop the background daemon |
| `dotacore daemon stop --task archive` | Stop an ephemeral archive daemon |
| `dotacore daemon stop --all` | Stop primary and all ephemeral daemons |
| `dotacore daemon restart` | Restart the background daemon |
| `dotacore daemon install` | Register daemon to start automatically at login (reads config.yaml) |
| `dotacore daemon uninstall` | Remove login autostart registration |

#### `dotacore daemon start`

Launch the detached daemon worker running configured or specified tasks.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |
| `--tasks` | `LIST` | — | Comma-separated tasks to run (overrides daemon.tasks; choices: auto-accept, failover-send, failover-server, archive) |
| `--dota-path` | `DIR` | — | Explicit Dota 2 installation directory override |
| `--dota-log-path` | `PATH` | — | Custom path to Dota 2 game/dota/console.log |
| `--restore-focus` | flag | — | Restore previous window focus after auto-accept confirms a match |
| `--no-restore-focus` | flag | — | Disable restoring previous window focus after auto-accept |

#### `dotacore daemon stop`

Request clean shutdown so failover senders emit stand-down before exiting.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |
| `--task` | choice (`auto-accept`, `failover-send`, `failover-server`, `archive`) | — | Stop a specific ephemeral daemon task instead of the primary daemon |
| `--all` | flag | `False` | Stop the primary daemon and all running ephemeral daemons |

#### `dotacore daemon restart`

Gracefully stop the daemon (if running) and start it again.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |
| `--tasks` | `LIST` | — | Comma-separated tasks to run (overrides daemon.tasks; choices: auto-accept, failover-send, failover-server, archive) |
| `--dota-path` | `DIR` | — | Explicit Dota 2 installation directory override |
| `--dota-log-path` | `PATH` | — | Custom path to Dota 2 game/dota/console.log |
| `--restore-focus` | flag | — | Restore previous window focus after auto-accept confirms a match |
| `--no-restore-focus` | flag | — | Disable restoring previous window focus after auto-accept |

#### `dotacore daemon status`

Inspect the local user-session daemon status snapshot, ephemeral tasks, and OS login autostart.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |
| `--json` | flag | `False` | Print output as machine-readable JSON |

#### `dotacore daemon logs`

Print the last N lines of the rotating primary or ephemeral daemon log file.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |
| `--task` | choice (`auto-accept`, `failover-send`, `failover-server`, `archive`) | — | View logs for a specific ephemeral daemon task instead of the primary daemon |
| `--lines`, `-n` | `N` | `50` | Number of trailing log lines to print (default: 50) |
| `--follow`, `-f` | flag | `False` | Keep streaming new log lines until Ctrl+C |

#### `dotacore daemon install`

Install user-session autostart (Windows Task Scheduler InteractiveToken, Linux systemd --user unit, or macOS launchd LaunchAgent). Always reads daemon.tasks and settings dynamically from config.yaml at login.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |

#### `dotacore daemon uninstall`

Unregister the OS login autostart entry for DotaCore's daemon.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--config-path` | `PATH` | — | Override path to the user config file (default: ~/.dotacore/config.yaml) |
| `--vault-path` | `PATH` | — | Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json) |

## Examples

| Command | Description |
| --- | --- |
| `dotacore match -m 9032315904` | Show match overview card |
| `dotacore match -m 9032315904 --expanded-scoreboard` | Show match overview card with 10-player scoreboard |
| `dotacore match -m 9032315904 --download-replay` | Download and decompress replay into Dota 2's replays folder |
| `dotacore player -p 86745124 --limit 10 --offset 0` | List recent matches for a player profile with pagination |
| `dotacore dota auto-accept` | Monitor console.log and auto-accept found matches |
| `dotacore dota launch` | Launch Dota 2 via Steam URI |
| `dotacore dota status` | Show local Dota 2 and Steam profile status |
| `dotacore daemon start --tasks auto-accept` | Start the windowless background daemon |

## Exit Codes

| Code | Meaning |
| --- | --- |
| `0` | Success (or help displayed with no arguments). |
| `1` | Runtime error (API failure, missing match/profile, expired replay, I/O error). |
| `2` | CLI usage error (unknown flag, invalid combination, or out-of-range value). |
| `130` | Interrupted by user (Ctrl+C). |
