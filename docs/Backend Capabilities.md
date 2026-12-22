# Backend Capabilities

> **Auto-generated file — do not edit manually.**  
> Source of truth: `@capability` annotations on `backend.service.DotaCoreService` and declarations in `frontend.registry`.  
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
| `watcher.engine` | `watcher` | `stable` | `create_watch_engine` | No |
| `watcher.events` | `watcher` | `stable` | `get_console_log_path`, `create_log_watcher` | Yes |
| `watcher.auto_accept` | `watcher` | `stable` | `accept_found_match`, `restore_previous_window_focus` | Yes |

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
| `watcher.engine` | `supported` |
| `watcher.events` | `supported` |
| `watcher.auto_accept` | `supported` |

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
  - `resolve_replay_source(match: MatchDetails) -> Optional[ReplaySource]` — Determine direct Valve replay download coordinates and URL.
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
  - `find_game_installation() -> Optional[Path]` — Discover local Dota 2 installation path.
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
