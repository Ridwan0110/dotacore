# Backend Capabilities

> **Auto-generated file — do not edit manually.**  
> Source of truth: `@capability` annotations on `dotacore.backend.service.DotaCoreService` and declarations in `dotacore.frontend.registry`.  
> Regenerate with: `python scripts/generate_capabilities.py`

This document tracks all **implemented** backend capabilities, their Python API signatures, runtime prerequisites, and coverage across registered frontends.

## Overview

| Capability ID | Domain | Status | Methods | Runtime Probe |
| --- | --- | --- | --- | --- |
| `matches.fetch` | `matches` | `stable` | `fetch_match` | No |
| `players.history` | `players` | `stable` | `fetch_player_matches` | No |
| `replays.resolve` | `replays` | `stable` | `resolve_replay_source`, `check_valve_replay_status` | No |
| `replays.parse` | `replays` | `stable` | `trigger_parse_job`, `wait_for_parse` | No |
| `replays.download` | `replays` | `stable` | `download_replay` | No |
| `replays.decompress` | `replays` | `stable` | `decompress_replay`, `detect_format` | Yes |
| `replays.inspect` | `replays` | `stable` | `inspect_demo_header` | No |
| `game.find` | `game` | `stable` | `find_game_installation`, `get_game_replays_directory` | No |
| `game.compatibility` | `game` | `stable` | `read_steam_inf`, `check_game_compatibility` | Yes |
| `game.copy_replay` | `game` | `stable` | `copy_replay_to_game` | Yes |
| `game.launch` | `game` | `stable` | `check_dota_launch_support`, `launch_dota`, `launch_dota_via_steam` | Yes |
| `game.status` | `game` | `stable` | `get_dota_status`, `get_steam_profile`, `is_steam_running`, `ensure_steam_account`, `find_loginuser_entry`, `get_dota_update_status`, `wait_for_steam_login`, `wait_for_dota_running`, `start_steam` | No |
| `failover.sender` | `failover` | `stable` | `create_failover_client`, `is_dota_running` | No |
| `failover.standby` | `failover` | `stable` | `run_failover_startup_checks`, `create_failover_state_machine`, `create_failover_server`, `send_discord_notification` | No |
| `watcher.engine` | `watcher` | `stable` | `create_watch_engine` | No |
| `watcher.events` | `watcher` | `stable` | `get_console_log_path`, `create_log_watcher` | Yes |
| `watcher.auto_accept` | `watcher` | `stable` | `accept_found_match`, `restore_previous_window_focus` | Yes |
| `archive.store` | `archive` | `stable` | `get_downloads_store`, `find_archived_replay`, `record_downloaded_replay`, `list_archived_replays` | No |
| `archive.maintenance` | `archive` | `stable` | `check_archives`, `repair_archives` | No |
| `archive.copy` | `archive` | `stable` | `copy_archived_replays` | No |
| `archive.delete` | `archive` | `stable` | `delete_archived_replays` | No |
| `archive.filters` | `archive` | `stable` | `get_heroes_map`, `build_archive_filters` | No |
| `archive.matches` | `archive` | `stable` | `archive_profile_matches` | No |
| `credentials.manage` | `credentials` | `stable` | `get_credential`, `set_credential`, `delete_credential`, `list_credential_statuses` | Yes |
| `config.manage` | `config` | `stable` | `get_config`, `set_config`, `unset_config`, `list_config_entries` | No |
| `daemon.manage` | `daemon` | `stable` | `get_daemon_status`, `start_daemon`, `start_ephemeral_daemon`, `stop_daemon`, `read_daemon_logs`, `install_daemon_autostart`, `uninstall_daemon_autostart` | No |

## Frontend Coverage Matrix

| Capability ID | `cli` |
| --- | --- |
| `matches.fetch` | `supported` |
| `players.history` | `supported` |
| `replays.resolve` | `supported` |
| `replays.parse` | `supported` |
| `replays.download` | `supported` |
| `replays.decompress` | `supported` |
| `replays.inspect` | `supported` |
| `game.find` | `supported` |
| `game.compatibility` | `supported` |
| `game.copy_replay` | `supported` |
| `game.launch` | `supported` |
| `game.status` | `supported` |
| `failover.sender` | `supported` |
| `failover.standby` | `supported` |
| `watcher.engine` | `supported` |
| `watcher.events` | `supported` |
| `watcher.auto_accept` | `supported` |
| `archive.store` | `supported` |
| `archive.maintenance` | `supported` |
| `archive.copy` | `supported` |
| `archive.delete` | `supported` |
| `archive.filters` | `supported` |
| `archive.matches` | `supported` |
| `credentials.manage` | `supported` |
| `config.manage` | `supported` |
| `daemon.manage` | `supported` |

## Capability Details

### Domain: `matches`

#### `matches.fetch` — Fetch Match Details

Retrieve match overview metadata and 10-player scoreboards from OpenDota.

- **Status:** `stable`
- **Runtime probe attached:** No
- **Methods:**
  - `fetch_match(match_id: int) -> MatchDetails` — Fetch match metadata and scoreboard from OpenDota.

### Domain: `players`

#### `players.history` — Player Match History

Look up paginated recent matches for a player by account ID with score enrichment.

- **Status:** `stable`
- **Required `BaseUI` hooks:** `display_profile_matches`, `prompt_profile_match_selection`
- **Runtime probe attached:** No
- **Methods:**
  - `fetch_player_matches(account_id: int, limit: int = 10, offset: int = 0) -> list[PlayerMatchSummary]` — Fetch recent matches played by a player using their account ID.

### Domain: `replays`

#### `replays.resolve` — Resolve & Check Replay Source

Resolve Valve CDN replay coordinates and verify whether the archive is still hosted.

- **Status:** `stable`
- **Runtime probe attached:** No
- **Methods:**
  - `resolve_replay_source(match: MatchDetails, on_info: Optional[Callable[[str], None]] = None) -> Optional[ReplaySource]` — Determine direct Valve replay download coordinates and URL.
  - `check_valve_replay_status(url: str) -> tuple[bool, Optional[int]]` — Verify whether Valve replay CDN currently hosts the file.

#### `replays.parse` — OpenDota Match Parsing

Enqueue an on-demand OpenDota parse job and poll until completion or timeout.

- **Status:** `stable`
- **Runtime probe attached:** No
- **Methods:**
  - `trigger_parse_job(match_id: int) -> str` — Enqueue an on-demand match parse job with OpenDota.
  - `wait_for_parse(job_id: str, timeout: int = 180, tick_callback: Optional[Callable[[int], None]] = None) -> bool` — Poll parse job until completion or timeout.

#### `replays.download` — Download Replay Archive

Stream replay archives over HTTP with progress, speed, and ETA callbacks.

- **Status:** `stable`
- **Runtime probe attached:** No
- **Methods:**
  - `download_replay(url: str, dest_path: Path, progress_cb: Optional[Callable[[int, Optional[int], float, Optional[float]], None]] = None) -> Path` — Download replay archive over HTTP with progress reporting.

#### `replays.decompress` — Detect & Decompress Replay

Detect archive compression via magic bytes and decompress into a playable Source 2 .dem file.

- **Status:** `stable`
- **Runtime condition:** Zstandard (zstd) decompression requires Python 3.14+ or the 'zstandard' package; bz2, gzip, and uncompressed demos work without it.
- **Runtime probe attached:** Yes
- **Methods:**
  - `decompress_replay(archive_file: Path, output_file: Optional[Path] = None, delete_archive: bool = False, progress_cb: Optional[Callable[[int, int], None]] = None) -> Path` — Decompress replay archive into playable Source 2 .dem file.
  - `detect_format(archive_file: Path) -> str` — Detect archive compression format by inspecting magic bytes.

#### `replays.inspect` — Inspect Demo Header

Parse Source 2 .dem binary headers to extract server build, engine build, and network protocol.

- **Status:** `stable`
- **Runtime probe attached:** No
- **Methods:**
  - `inspect_demo_header(dem_path: Path) -> dict[str, Any]` — Inspect Source 2 demo binary headers for engine and server build tags.

### Domain: `game`

#### `game.find` — Locate Dota 2 Installation

Discover local Dota 2 installations and target replays directory across Windows, Linux, and macOS.

- **Status:** `stable`
- **Runtime condition:** Searches local Steam library folders on Windows, Linux, and macOS.
- **Runtime probe attached:** No
- **Methods:**
  - `find_game_installation() -> Optional[Path]` — Discover local Dota 2 installation path (or return explicit runtime override).
  - `get_game_replays_directory(dota_path: Path) -> Path` — Get target game replays directory.

#### `game.compatibility` — Check Replay Compatibility

Read local client version metadata from steam.inf and evaluate replay playback compatibility.

- **Status:** `stable`
- **Runtime condition:** Requires a local Dota 2 installation containing game/dota/steam.inf.
- **Runtime probe attached:** Yes
- **Methods:**
  - `read_steam_inf(dota_path: Path) -> dict[str, str]` — Read client version information from steam.inf.
  - `check_game_compatibility(replay_version_tag: Optional[str], replay_patch: Optional[str], installed_info: dict[str, str]) -> tuple[bool, Optional[str]]` — Evaluate compatibility between replay file and installed client.

#### `game.copy_replay` — Copy Replay to Dota 2

Copy a replay file into the local Dota 2 game/dota/replays directory.

- **Status:** `stable`
- **Runtime condition:** Requires a local Dota 2 installation (or an explicit target path).
- **Runtime probe attached:** Yes
- **Methods:**
  - `copy_replay_to_game(replay_file: Path, dota_path: Optional[Path] = None) -> Path` — Copy replay file to Dota 2's replays directory.

#### `game.launch` — Launch Dota 2

Safely validate installation, OS executable permissions, and Linux display before launching Dota 2 detached.

- **Status:** `stable`
- **Runtime condition:** Checks executable existence/permissions for the current OS and DISPLAY/WAYLAND_DISPLAY on Linux.
- **Runtime probe attached:** Yes
- **Methods:**
  - `check_dota_launch_support(dota_path: Optional[Path] = None) -> tuple[bool, Optional[str], Optional[Path]]` — Check whether Dota 2 can be safely launched on this machine.
  - `launch_dota(dota_path: Optional[Path] = None, extra_args: Optional[list[str]] = None) -> LaunchDotaResult` — Validate safeguards and launch Dota 2 as a detached process.
  - `launch_dota_via_steam(extra_args: Optional[list[str]] = None) -> LaunchDotaResult` — Launch Dota 2 through Steam using a steam:// URI.

#### `game.status` — Dota 2 Client Status

Report local Dota 2 running state, install path, on-disk size, client version/build metadata, and active or last-logged-in Steam profile.

- **Status:** `stable`
- **Runtime condition:** Reads local process state, game files (steam.inf, appmanifest_570.acf), and Steam profile metadata (registry / loginusers.vdf).
- **Runtime probe attached:** No
- **Methods:**
  - `get_dota_status(dota_path: Optional[Path] = None) -> DotaStatus` — Collect local Dota 2 status including running state, size on disk, version, and Steam profile.
  - `get_steam_profile() -> Optional[SteamProfileInfo]` — Return the currently logged-in or last-logged-in local Steam profile.
  - `is_steam_running() -> bool` — Return True if a local Steam client process is currently running.
  - `ensure_steam_account(target_steam_id: int | str, shutdown_timeout: float = 30.0) -> SteamAccountSwitchResult` — Verify local Steam account matches target ID (32-bit or 64-bit), switching when RememberPassword=1.
  - `find_loginuser_entry(steam_id: int | str) -> Optional[SteamLoginUserEntry]` — Look up a specific 32-bit or 64-bit Steam ID in local loginusers.vdf files.
  - `get_dota_update_status(dota_path: Optional[Path] = None) -> DotaUpdateStatus` — Inspect appmanifest_570.acf StateFlags for pending or active Dota 2 updates.
  - `wait_for_steam_login(target_steam_id: int | str, steam_path: Optional[Path] = None, timeout_seconds: float = 30.0, max_attempts: int = 2) -> tuple[bool, str]` — Wait for Steam to launch and log into `target_steam_id` (ActiveUser match).
  - `wait_for_dota_running(timeout_seconds: float = 30.0) -> bool` — Poll until the local Dota 2 process is detected or `timeout_seconds` elapses.
  - `start_steam(steam_path: Optional[Path] = None) -> tuple[bool, str]` — Start the local Steam client detached.

### Domain: `failover`

#### `failover.sender` — Failover Heartbeat Sender

Monitor local Dota 2 state and send HMAC-SHA256 signed heartbeats and stand-down signals to a backup standby machine.

- **Status:** `stable`
- **Runtime condition:** Requires a shared failover_token (DOTACORE_FAILOVER_TOKEN or credentials store). 'match' mode requires -condebug.
- **Runtime probe attached:** No
- **Methods:**
  - `create_failover_client(target_url: str, token: str, timeout: float = 4.0) -> FailoverClient` — Create an HMAC-authenticated HTTP client for the backup failover standby server.
  - `is_dota_running() -> bool` — Return True if a Dota 2 client process is currently running locally.

#### `failover.standby` — Failover Standby Server

Run an authenticated HTTP dead-man switch server (swappable backend) that launches Dota 2 and sends optional Discord alerts on primary outage.

- **Status:** `stable`
- **Runtime condition:** Uses hardened stdlib ThreadingHTTPServer by default behind FailoverServerBackend for easy future replacement.
- **Runtime probe attached:** No
- **Methods:**
  - `run_failover_startup_checks(steam_id: Optional[str] = None, launch_mode: str = 'steam_uri', extra_args: Optional[list[str]] = None, dota_path: Optional[Path] = None, auto_switch_steam_account: bool = True) -> FailoverStartupCheckReport` — Run non-blocking startup checks for `failover server`.
  - `create_failover_state_machine(timeout_seconds: float = 15.0, launch_mode: str = 'steam_uri', bind_label: str = '127.0.0.1:8765', dry_run: bool = False, is_running_fn: Optional[Callable[[], bool]] = None, launch_fn: Optional[Callable[[], LaunchDotaResult]] = None, notify_fn: Optional[Callable[[FailoverTriggerEvent], None]] = None, progress_notify_fn: Optional[Callable[[FailoverTriggerEvent], None]] = None, progress_notify_delay_seconds: float = 60.0, discord_webhook_configured: bool = False, on_info: Optional[Callable[[str], None]] = None, on_warning: Optional[Callable[[str], None]] = None, on_triggered: Optional[Callable[[FailoverTriggerEvent], None]] = None, on_recovered: Optional[Callable[[str], None]] = None) -> FailoverStandbyStateMachine` — Create the thread-safe dead-man switch state machine for the backup host.
  - `create_failover_server(token: str, state_machine: FailoverStandbyStateMachine, host: str = '127.0.0.1', port: int = 8765, socket_timeout: float = 5.0) -> FailoverServerBackend` — Create the default swappable FailoverServerBackend bound to `host:port`.
  - `send_discord_notification(webhook_url: str, title: str, description: str, color: int = 15158332, fields: Optional[list[dict[str, Any]]] = None, timeout: float = 4.0) -> FailoverNotifyResult` — Send a best-effort Discord webhook embed notification.

### Domain: `watcher`

#### `watcher.engine` — Shared Watch Loop Engine

Run one or more non-blocking WatchTask instances on a shared monotonic schedule.

- **Status:** `stable`
- **Runtime probe attached:** No
- **Methods:**
  - `create_watch_engine(tasks: Optional[list[WatchTask]] = None, idle_sleep_cap: float = 0.25, on_error: Optional[Callable[[WatchTask, Exception], None]] = None) -> WatchEngine` — Create a reusable WatchEngine for cooperative background tasks.

#### `watcher.events` — Dota 2 Console Log Watcher

Locate and tail game/dota/console.log to emit matchmaking lifecycle events in real time.

- **Status:** `stable`
- **Runtime condition:** Requires Dota 2 launched with '-condebug' so game/dota/console.log is written.
- **Runtime probe attached:** Yes
- **Methods:**
  - `get_console_log_path(dota_path: Optional[Path] = None) -> Path` — Resolve the expected Dota 2 console.log path (auto-discovers install when omitted).
  - `create_log_watcher(log_path: Optional[Path] = None, start_at_end: bool = True) -> DotaLogWatcher` — Create a DotaLogWatcher bound to the specified or auto-discovered console.log.

#### `watcher.auto_accept` — Auto-Accept Found Match

Focus the Dota 2 window, verify foreground activation, press Enter, and optionally restore the previous window.

- **Status:** `stable`
- **Runtime condition:** Uses native Win32 ctypes on Windows, xdotool on Linux X11, and osascript on macOS.
- **Runtime probe attached:** Yes
- **Methods:**
  - `accept_found_match(dry_run: bool = False) -> FocusPressResult` — Bring Dota 2 to the foreground and press Enter once focus is verified.
  - `restore_previous_window_focus(handle: Optional[int], dry_run: bool = False) -> tuple[bool, str]` — Restore focus to a previously active window if it still exists.

### Domain: `archive`

#### `archive.store` — Local Replay Archive Store

Index, look up, and resolve locally archived replays using replays/downloads.json.

- **Status:** `stable`
- **Runtime probe attached:** No
- **Methods:**
  - `get_downloads_store(archive_dir: Optional[Path] = None) -> DownloadsStore` — Return a DownloadsStore rooted at `archive_dir` (defaults to ./replays).
  - `find_archived_replay(match_id: int, archive_dir: Optional[Path] = None) -> Optional[tuple[DownloadRecord, Path]]` — Look up a previously archived replay that still exists and is non-empty on disk.
  - `record_downloaded_replay(record: DownloadRecord, archive_dir: Optional[Path] = None) -> Path` — Persist a DownloadRecord entry into downloads.json.
  - `list_archived_replays(archive_dir: Optional[Path] = None, profile_id: Optional[int] = None) -> list[DownloadRecord]` — List all archived replay records stored in downloads.json.

#### `archive.maintenance` — Check & Repair Archive Store

Verify archived replays listed in downloads.json against disk and repair missing, empty, mismatched, or untracked entries.

- **Status:** `stable`
- **Runtime probe attached:** No
- **Methods:**
  - `check_archives(archive_dir: Optional[Path] = None) -> ArchiveCheckReport` — Validate archived replay records against files on disk.
  - `repair_archives(archive_dir: Optional[Path] = None, auto_parse: bool = True, on_info: Optional[Callable[[str], None]] = None, on_success: Optional[Callable[[str], None]] = None, on_warning: Optional[Callable[[str], None]] = None) -> ArchiveRepairReport` — Check and repair archive store issues (re-index, update sizes, or re-download compressed replays).

#### `archive.copy` — Copy Archived Replays

Copy or decompress one or all archived replays into the Dota 2 replays folder (or a custom directory) without modifying the archive.

- **Status:** `stable`
- **Runtime probe attached:** No
- **Methods:**
  - `copy_archived_replays(target_dir: Path, archive_dir: Optional[Path] = None, match_id: Optional[int] = None, copy_all: bool = False, auto_decompress: bool = True, force: bool = False, on_info: Optional[Callable[[str], None]] = None, on_success: Optional[Callable[[str], None]] = None, on_warning: Optional[Callable[[str], None]] = None) -> ArchiveCopyReport` — Copy (and optionally decompress) archived replay(s) to `target_dir`.

#### `archive.delete` — Delete Archived Replays

Delete one match, one profile's matches, or all archived replays from disk and downloads.json, pruning empty folders.

- **Status:** `stable`
- **Runtime probe attached:** No
- **Methods:**
  - `delete_archived_replays(archive_dir: Optional[Path] = None, match_id: Optional[int] = None, profile_id: Optional[int] = None, delete_all: bool = False, on_info: Optional[Callable[[str], None]] = None, on_success: Optional[Callable[[str], None]] = None, on_warning: Optional[Callable[[str], None]] = None) -> ArchiveDeleteReport` — Delete archived replay(s) from disk and remove their entries from downloads.json.

#### `archive.filters` — Archive Match Filters

Resolve hero, game mode, lobby type, date, and stat filter criteria for session-scoped replay archiving.

- **Status:** `stable`
- **Runtime probe attached:** No
- **Methods:**
  - `get_heroes_map() -> dict[int, str]` — Return hero ID-to-name mapping from cache or OpenDota constants.
  - `build_archive_filters(**kwargs: Any) -> ArchiveFilterConfig` — Validate and resolve raw filter inputs into an ArchiveFilterConfig.

#### `archive.matches` — Archive Profile Replays

Scan a player profile's recent matches and archive downloadable replays into <archive_dir>/<profile_id>/<match_id>/.

- **Status:** `stable`
- **Runtime probe attached:** No
- **Methods:**
  - `archive_profile_matches(profile_id: int, archive_dir: Optional[Path] = None, limit: int = 10, auto_decompress: bool = False, keep_archive: bool = False, auto_parse: bool = True, filters: Optional[ArchiveFilterConfig] = None, stop_event: Optional[threading.Event] = None, on_info: Optional[Callable[[str], None]] = None, on_success: Optional[Callable[[str], None]] = None, on_warning: Optional[Callable[[str], None]] = None) -> ArchiveCycleReport` — Run one archive check cycle for a player profile without copying into Dota 2.

### Domain: `credentials`

#### `credentials.manage` — Secure Credential Management

Store, resolve, inspect, and delete API keys securely via environment overrides, OS keyring, or an scrypt+Fernet encrypted vault.

- **Status:** `stable`
- **Runtime condition:** Uses OS keyring by default; falls back to an encrypted local vault when a master password is provided (never plaintext).
- **Runtime probe attached:** Yes
- **Methods:**
  - `get_credential(name: str, include_env: bool = True, password: Optional[str] = None, prompt_password: bool = False) -> Optional[str]` — Retrieve a secret credential from env, OS keyring, or encrypted vault.
  - `set_credential(name: str, value: str, backend: str = 'auto', password: Optional[str] = None, prompt_password: bool = False) -> str` — Securely store a credential and return the backend used ('keyring' or 'vault').
  - `delete_credential(name: str, from_backend: str = 'all') -> dict[str, bool]` — Delete a stored credential from OS keyring, encrypted vault, or both.
  - `list_credential_statuses(password: Optional[str] = None) -> list[CredentialStatus]` — Return safe, redacted status entries for all known credentials.

### Domain: `config`

#### `config.manage` — User Configuration Management

Read, update, reset, and list persistent non-secret settings (such as api.provider) stored in ~/.dotacore/config.yaml.

- **Status:** `stable`
- **Runtime probe attached:** No
- **Methods:**
  - `get_config(key: str, include_env: bool = True) -> Any` — Return the effective value for a known configuration key.
  - `set_config(key: str, value: Any) -> Any` — Validate and persist a configuration key in ~/.dotacore/config.yaml.
  - `unset_config(key: str) -> bool` — Remove a persisted configuration key so it reverts to its default value.
  - `list_config_entries() -> list[ConfigEntry]` — Return resolved snapshots for all known configuration keys.

### Domain: `daemon`

#### `daemon.manage` — Background User-Session Daemon

Start, stop, restart, inspect, tail logs, and configure login autostart for DotaCore's windowless user-session background daemon (plus isolated ephemeral -d daemons with per-task locks).

- **Status:** `stable`
- **Runtime condition:** Runs in the logged-in user session (Task Scheduler InteractiveToken on Windows, systemd --user on Linux, launchd LaunchAgent on macOS) so desktop features like auto-accept keep working.
- **Runtime probe attached:** No
- **Methods:**
  - `get_daemon_status(base_dir: Optional[Path] = None, check_autostart: bool = True, current_config_snapshot: Optional[dict[str, Any]] = None) -> DaemonStatus` — Return the current status snapshot of the primary daemon and running ephemeral daemons.
  - `start_daemon(tasks: list[str] | tuple[str, ...], base_dir: Optional[Path] = None, config_path: Optional[Path] = None, vault_path: Optional[Path] = None, dota_path: Optional[Path] = None, dota_log_path: Optional[Path] = None, restore_focus: Optional[bool] = None, from_config: bool = False) -> DaemonOperationResult` — Spawn the detached windowless background daemon worker.
  - `start_ephemeral_daemon(task_key: str, forwarded_argv: list[str] | tuple[str, ...], base_dir: Optional[Path] = None) -> DaemonOperationResult` — Spawn an isolated ephemeral daemon worker guarded by a per-task lock.
  - `stop_daemon(task: Optional[str] = None, stop_all: bool = False, base_dir: Optional[Path] = None, timeout_seconds: float = 10.0, reason: str = 'daemon_stop') -> DaemonOperationResult` — Request graceful shutdown of the primary daemon, an ephemeral task, or all.
  - `read_daemon_logs(base_dir: Optional[Path] = None, lines: int = 50, task: Optional[str] = None) -> list[str]` — Read the trailing lines of the primary or ephemeral daemon log file.
  - `install_daemon_autostart(base_dir: Optional[Path] = None, config_path: Optional[Path] = None, vault_path: Optional[Path] = None) -> DaemonOperationResult` — Register OS login autostart that always reads daemon tasks from config.yaml.
  - `uninstall_daemon_autostart(base_dir: Optional[Path] = None) -> DaemonOperationResult` — Remove OS login autostart for the background daemon.
