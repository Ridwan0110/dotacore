# VARIABLES.md

This file documents all the variables (including environment) that is used as config in the application.

# Config Variables:

## Required Config Variables:
> **NOTE:** No required config variables are present

## Optional Config Variables
- `api.provider`: Active Dota 2 match data API provider (`opendota` or `stratz`; default: `opendota`), stored in `~/.dotacore/config.yaml`
- `failover.bind_host`: IP address the failover HTTP server binds to (default: `127.0.0.1`), stored in `~/.dotacore/config.yaml`
- `failover.port`: TCP port the failover HTTP server listens on (`1`–`65535`; default: `8765`), stored in `~/.dotacore/config.yaml`
- `failover.target_url`: Base URL of the backup failover server (e.g. `http://100.x.y.z:8765`; default: empty), stored in `~/.dotacore/config.yaml`
- `failover.ready_mode`: Condition that marks the failover backup ready (`match`, `dota`, or `always`; default: `match`), stored in `~/.dotacore/config.yaml`
- `failover.launch_mode`: How the backup launches Dota 2 on failover (`steam_uri` or `direct`; default: `steam_uri`), stored in `~/.dotacore/config.yaml`
- `failover.timeout_seconds`: Seconds without heartbeat while ready before backup launches Dota 2 (`5`–`120`; default: `15.0`), stored in `~/.dotacore/config.yaml`
- `failover.interval_seconds`: Seconds between primary-to-backup failover heartbeats (`0.5`–`60`; default: `2.0`), stored in `~/.dotacore/config.yaml`
- `failover.steam_id`: Optional Steam ID (32-bit account ID or 64-bit SteamID64; default: empty) verified before `failover server` launches Dota 2, stored in `~/.dotacore/config.yaml`
- `daemon.tasks`: Comma-separated background daemon tasks to run (`auto-accept`, `failover-send`, `failover-server`, `archive`; default: empty), stored in `~/.dotacore/config.yaml`
- `daemon.auto_accept_restore_focus`: Restore previous window focus after daemon auto-accepts a match (`true`/`false`; default: `false`), stored in `~/.dotacore/config.yaml`
- `archive.profile_id`: Default player profile ID, Steam64 ID, or URL used by `dotacore archive` and the daemon `archive` task (default: empty), stored in `~/.dotacore/config.yaml`
- `archive.interval_hours`: Default hours between background replay archive scans (`0.01`–`720`; default: `6.0`), stored in `~/.dotacore/config.yaml`
- `archive.scan_limit`: Default number of recent matches to scan per archive cycle (`1`–`100`; default: `10`), stored in `~/.dotacore/config.yaml`
- `archive.dir`: Root directory for archived replays and `downloads.json` (default: `~/.dotacore/replays`), stored in `~/.dotacore/config.yaml`
- `archive.no_parse`: Skip OpenDota parse requests when replay info is missing during archiving (`true`/`false`; default: `false`), stored in `~/.dotacore/config.yaml`

# Environment Variables:

## Required Environment Variables
> **NOTE:** No required environment variables are present

## Optional Environment Variables
- `DOTACORE_API_PROVIDER`: One-shot runtime override for `api.provider` (`opendota` or `stratz`)
- `DOTACORE_ARCHIVE_DIR`: Runtime override for `archive.dir`
- `DOTACORE_ARCHIVE_INTERVAL_HOURS`: Runtime override for `archive.interval_hours`
- `DOTACORE_ARCHIVE_SCAN_LIMIT`: Runtime override for `archive.scan_limit`
- `DOTACORE_ARCHIVE_NO_PARSE`: Runtime override for `archive.no_parse` (`true`/`false`)
- `DOTACORE_ARCHIVE_PROFILE_ID`: Runtime override for `archive.profile_id`
- `DOTACORE_CONFIG_DIR`: Directory containing DotaCore user config, encrypted credentials vault, API constants cache (`cache/`), and default replay archive (`replays/`) (default: `~/.dotacore`)
- `DOTACORE_CONFIG_FILE`: Explicit path override for the user config file (default: `~/.dotacore/config.yaml`)
- `DOTACORE_CREDENTIALS_FILE`: Explicit path override for the encrypted credentials vault (default: `~/.dotacore/credentials.enc.json`)
- `DOTACORE_DAEMON_AUTO_ACCEPT_RESTORE_FOCUS`: Runtime override for `daemon.auto_accept_restore_focus` (`true`/`false`)
- `DOTACORE_DAEMON_TASKS`: Runtime override for `daemon.tasks` (comma-separated task list)
- `DOTACORE_DISCORD_WEBHOOK`: Optional Discord webhook URL notified when failover launches Dota 2 (runtime override over stored `discord_webhook`)
- `DOTACORE_FAILOVER_BIND`: Runtime override for `failover.bind_host`
- `DOTACORE_FAILOVER_INTERVAL`: Runtime override for `failover.interval_seconds`
- `DOTACORE_FAILOVER_LAUNCH_MODE`: Runtime override for `failover.launch_mode` (`steam_uri` or `direct`)
- `DOTACORE_FAILOVER_PORT`: Runtime override for `failover.port`
- `DOTACORE_FAILOVER_READY_MODE`: Runtime override for `failover.ready_mode` (`match`, `dota`, or `always`)
- `DOTACORE_FAILOVER_STEAM_ID`: Runtime override for `failover.steam_id` (32-bit account ID or 64-bit SteamID64)
- `DOTACORE_FAILOVER_TARGET_URL`: Runtime override for `failover.target_url`
- `DOTACORE_FAILOVER_TIMEOUT`: Runtime override for `failover.timeout_seconds`
- `DOTACORE_FAILOVER_TOKEN`: Shared HMAC-SHA256 secret authenticating primary-to-backup failover requests (runtime override over stored `failover_token`)
- `DOTACORE_MASTER_PASSWORD`: Master password used to encrypt or unlock the local credentials vault when OS keyring is unavailable or `--backend vault` is selected
- `DOTACORE_UI`: Frontend interface to launch (default: `cli`)
- `OPENDOTA_API_KEY`: OpenDota API key for authenticated API requests (runtime override over stored `opendota_api_key`)
- `STRATZ_API_KEY`: Stratz API key for authenticated API requests (runtime override over stored `stratz_api_key`)
