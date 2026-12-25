# AGENTS.md — Developer & AI Agent Guide for DotaCore

Welcome to the **DotaCore** codebase. This guide provides AI agents and human developers with the essential architecture, domain concepts, development workflows, and testing patterns needed to maintain and extend this project.

---

## 0. Guidelines for AI Agents

### 0.1. Git & Version Control Protocol (CRITICAL RULES)

1. **NO Autonomous Commits — Explicit User Request Only**:
   - AI agents must **NEVER** create git commits on their own initiative.
   - Do NOT commit after making a change unless the user explicitly tells you to do so (e.g., *"commit your changes"*, *"use a commit for each logical change"*).
   - If unprompted, leave changes in the working tree or staged and report back to the user for review.
2. **Atomic Commits — One Commit per Logical Change**:
   - When the user instructs you to commit, strictly follow: **one commit for one logical change**.
   - Never combine unrelated features, bug fixes, or test additions into a single monolithic commit.
   - Keep commit messages short, concise, and structured with Conventional Commits syntax:
     - `feat: ...`
     - `fix: ...`
     - `test: ...`
     - `docs: ...`
3. **STRICT PROHIBITION: NEVER Push to Remote / Origin**:
   - Under **NO circumstances** should an AI agent ever execute `git push` or push commits/branches to GitHub or any remote repository.
   - Remote pushes, branch management, pull requests, and merges are strictly the user's prerogative.

### 0.2. Keeping `AGENTS.md` & Docs Up to Date (REMINDER)

- **Update `AGENTS.md` whenever applicable on new changes**: If your work adds, removes, renames, or significantly alters files, CLI flags, configuration keys, environment variables, API endpoints, state schema, Docker behavior, or test/development workflows, update the relevant sections of `AGENTS.md` in the same task (or ask/report if out of scope).
- **Auto-regenerate CLI args documentation on CLI changes**: Whenever you add, remove, rename, or modify any CLI flag, alias, default, help text, or usage example in `dotacore.build_parser()`, regenerate `docs/CLI Arguments.md` with `python scripts/generate_cli_docs.py` and verify `pytest tests/test_cli_docs.py` passes (see `docs/Agent Instructions/update_cli_docs.md`).
- Keep `docs/VARIABLES.md` synchronized with any config or environment variable changes by following `docs/Agent Instructions/update_variables.md`.
- Check `docs/Agent Instructions/` before running documentation or release-changelog tasks, as it contains task-specific playbooks.


### 0.3. Mandatory Backend Capability Tracking (CRITICAL RULE)

- **EVERY backend feature MUST be tracked as a capability**:
  - Decorate every new public domain method on `backend.service.DotaCoreService` with `@capability(...)` from `backend.capabilities` (domain-grouped `<domain>.<action>` IDs; include runtime probes whenever availability depends on the local machine/OS/environment).
  - Declare supported capability IDs for every frontend registered in `frontend.registry.register_ui(...)`.
  - After adding, renaming, or removing any capability or frontend declaration, regenerate `docs/Backend Capabilities.md` with `python scripts/generate_capabilities.py` and verify `pytest tests/test_capabilities.py` passes.

## 1. Project Overview & Philosophy

**DotaCore** is an interactive application and backend utility for Dota 2 players and analysts that:
1. Queries match metadata and 10-player scoreboards via the **OpenDota API**.
2. Supports player profile ID lookup (`-p / --profile <id_or_url>`) to view recent matches (showing Match ID, Date, Score, Winner) with `--limit` / `--offset` pagination.
3. Displays formatted match overview cards and full player statistics across plug-and-play frontends (non-interactive CLI, plus preserved `BaseUI`/`WorkflowEngine` contracts for upcoming TUI/GUI/Web interfaces).
4. Verifies availability on Valve's edge CDN servers, skips already-downloaded replays unless `--force` is passed, and downloads replay archives (`.dem.bz2` / `.dem.zst`).
5. Transparently detects compression algorithms via binary magic bytes (handling Valve's modern Zstandard stream format), decompresses them into Source 2 `.dem` demos, and deletes the compressed archive by default.
6. Locates the local Dota 2 installation across Windows, Linux, and macOS, saves replays directly into `game/dota/replays/` (falling back to `./replays/` only if Dota 2 is not found or `--output-dir` is given), and checks version compatibility against `steam.inf`.

### Core Design Rules
* **Decoupled Architecture**: The `backend/` package is completely independent of the frontend/UI. The `frontend/` package depends on the backend.
* **Plug-and-Play Frontends**: UIs implement the `backend.interfaces.BaseUI` contract and can be registered in `frontend.registry` (`cli`, future `tui`, `web`, `gui`, etc.).
* **Non-Interactive CLI Experience**: Passing no args prints `--help` and exits `0`. Commands execute non-interactively based on flags (`-m`/`--match-id`/`--match`, `--expanded-scoreboard`, `--download-replay`, `-p`/`--profile`, `--watch`) and return proper exit codes (`0`, `1`, `2`, `130`). `BaseUI` and `WorkflowEngine` remain intact for interactive frontends (e.g., upcoming TUI).
* **Non-Blocking / Graceful Degradation**: If an older match replay has expired on Valve's servers, match cards and scoreboards still render cleanly while download requests report Valve's retention window and exit non-zero.
* **Safe Terminal Output**: Windows consoles default to legacy encodings (like `cp1252`). All terminal output is guarded via `sys.stdout.reconfigure(encoding="utf-8", errors="replace")` and ASCII/ANSI fallbacks to avoid `UnicodeEncodeError`.

---

## 2. Directory Layout & Module Responsibilities

```text
dotacore/
├── .github/
│   └── workflows/
│       └── ci.yml              # GitHub Actions matrix CI (Ubuntu, Windows, macOS across Python 3.11–3.15)
├── dotacore.py                 # Application entry point; CLI flags (incl. --provider), `archive`, `credentials`, `config`, and `failover` subcommands
├── Dockerfile                  # Multi-stage python:3.14-alpine non-root runtime image (UID/GID 1000, /data/replays + /config)
├── docker-compose.yml          # Default GHCR image compose config with named volumes & commented build/bind-mount toggles
├── .dockerignore               # Excludes VCS, tests, docs, caches, local secrets, and dev artifacts from Docker builds
├── README.md                   # User-facing documentation, Docker usage, and Dota 2 console instructions
├── requirements.txt            # Package dependencies (requests, zstandard for Python < 3.14, pyyaml, keyring, cryptography)
├── requirements-dev.txt        # Development dependencies (pytest)
├── pytest.ini                  # Pytest configuration and defaults
├── .gitignore                  # Ignores pyvenv, replays, __pycache__, and cache files
├── replays/                    # Default download destination for match replay files
├── tests/                      # Pytest test suite covering backend, frontend, models, and registry
│   ├── test_models.py          # PlayerScore, PlayerMatchSummary, MatchDetails, ReplaySource
│   ├── test_ui.py              # Parsing, formatting, colors, scoreboard & profile match rendering
│   ├── test_downloader.py      # Decompression (zstd, bz2, gz, raw), downloads, headers
│   ├── test_api.py             # OpenDota endpoints, player match queries, parse polling, errors
│   ├── test_game_finder.py     # Steam library detection & version compatibility
│   ├── test_launch_dota.py     # dota launch subcommand, safeguards, steam_uri mode, and standalone --dota-path
│   ├── test_dota_status.py     # dota status subcommand, VDF parsing, on-disk size, Steam profile resolution
│   ├── test_app.py             # CLI application flow integration tests (matches & profile search)
│   ├── test_service.py         # DotaCoreService, WorkflowEngine, and backend independence checks
│   ├── test_capabilities.py    # Capability metadata, runtime probes, frontend alignment, doc drift
│   ├── test_cli_docs.py        # CLI argument introspection, JSON manifest, and docs drift checks
│   ├── test_archive_matches.py # DownloadsStore, MatchArchiveTask, run_archive_cycle, local reuse
│   ├── test_archive_filters.py # ArchiveFilterConfig, two-stage evaluation, CLI filter validation
│   ├── test_archives_subcommand.py # archive (-p --watch, list|check|repair|copy|delete) & archive_manager tests
│   ├── test_log_watcher.py     # DotaLogParser, persistent-fd tailing, WatchEngine, MatchAutoAcceptTask
│   ├── test_window_control.py  # Foreground safety gate, destroyed-window check, OS support probes
│   ├── test_watch_cli.py       # CLI flag validation (--watch, --auto-accept-match, --restore-focus-on-match-accept)
│   ├── test_registry.py        # Plug-and-play UI registration and dispatch tests
│   ├── test_credentials.py     # CredentialManager, KeyringBackend, EncryptedFileVault, and CredentialsCLI tests
│   ├── test_config.py          # AppConfigManager (~/.dotacore/config.yaml), ConfigCLI, and --provider tests
│   ├── test_stratz_api.py      # DotaAPIProvider ABC, StratzClient GraphQL, replay fallback, and factory tests
│   ├── test_failover.py        # HMAC auth, state machine, swappable HTTP server, heartbeat task, Discord & CLI tests
│   └── test_redu_config_manager.py # Vendored redu_config_manager (YAML/JSON, atomic writes, permissions, CRUD) tests
├── scripts/
│   ├── generate_capabilities.py # Generates docs/Backend Capabilities.md or JSON manifest (--check/--json)
│   └── generate_cli_docs.py     # Generates docs/CLI Arguments.md or JSON manifest (--check/--json)
├── backend/                    # Independent backend package (zero frontend dependencies)
│   ├── __init__.py             # Exports models, services, capabilities, exceptions, downloader, game-finder
│   ├── capabilities.py         # @capability decorator, CapabilitySpec/Info, runtime probes, UI hook checks
│   ├── config.py               # Constants, timeouts, URLs, and default paths
│   ├── exceptions.py           # Domain exception hierarchy (DotaCoreError, ProfileNotFoundError, etc.)
│   ├── models.py               # Dataclasses: MatchDetails, PlayerMatchSummary, PlayerScore, ReplaySource
│   ├── api/                    # Pluggable API provider package (ABC, factory, OpenDota REST, Stratz GraphQL)
│   │   ├── __init__.py
│   │   ├── base.py             # DotaAPIProvider ABC & shared Valve CDN check + error tip helpers
│   │   ├── factory.py          # PROVIDER_REGISTRY & create_api_provider()
│   │   ├── opendota.py         # OpenDotaClient REST provider
│   │   └── stratz.py           # StratzClient GraphQL provider (with OpenDota /replays coord fallback)
│   ├── archive_filters.py      # Two-stage session filter engine for archive -p --watch
│   ├── archive_manager.py      # Archive integrity checks, JSON-driven repair, and local copy/decompress
│   ├── credentials.py          # Secure credential storage (env > OS keyring > scrypt+Fernet encrypted vault)
│   ├── downloader.py           # Streaming chunk downloader, decompressor, and .dem header inspector
│   ├── downloads_store.py      # Atomic JSON index (replays/downloads.json) for archived replays
│   ├── failover.py             # Outage failover HMAC auth, state machine, Discord alerts, dispatcher & swappable HTTP server
│   ├── game_finder.py          # Cross-platform Steam / Dota 2 discovery, version check, process detection, and safe launcher
│   ├── interfaces.py           # BaseUI abstract interface for plug-and-play UI frontends
│   ├── log_watcher.py          # Real-time console.log tailer (persistent fd) and lifecycle event parser
│   ├── service.py              # Headless DotaCoreService API
│   ├── settings.py             # Persistent user config (~/.dotacore/config.yaml) via redu_config_manager
│   ├── watch_engine.py         # Single-threaded cooperative WatchTask scheduler (--watch loop)
│   ├── watch_tasks.py          # Reusable WatchTask implementations (MatchAutoAcceptTask)
│   ├── window_control.py       # Cross-platform Dota 2 focus + Enter + safe window-restore helpers
│   ├── workflow.py             # Headless WorkflowEngine orchestrating BaseUI and DotaCoreService
│   └── .constants_cache.json   # Auto-generated cache for hero and item ID-to-name definitions
├── frontend/                   # Frontend package (dependent on backend)
│   ├── __init__.py             # Exports registry helpers and CLI components
│   ├── registry.py             # Plug-and-play UI registry (register_ui, get_ui, launch_ui)
│   └── cli/                    # CLI frontend implementation
│       ├── __init__.py
│       ├── app.py              # CLIApp / DotaCoreApp runner
│       ├── archives.py         # ArchivesCLI handler for `archive list|check|repair|copy|delete`
│       ├── config_cli.py       # ConfigCLI handler for `config get|set|unset|list`
│       ├── credentials.py      # CredentialsCLI handler for `credentials set|status|delete`
│       ├── failover.py         # FailoverCLI handler for `failover setup|server|send|status|stand-down|reset`
│       ├── styles.py           # ANSI color styles and text painter
│       ├── ui.py               # TerminalUI implementing BaseUI
│       ├── watcher.py          # MatchWatchRunner wiring CLI watch flags into WatchEngine
│       └── app.py              # CLIApp / DotaCoreApp runner
└── redu_config_manager/        # Vendored & hardened config manager (YAML/JSON, UTF-8, atomic writes, POSIX perms)
    ├── __init__.py
    ├── LICENSE
    └── redu_config_manager.py
```

### Detailed Module Descriptions

- **`backend/capabilities.py`**:
  Defines domain-grouped capability metadata (`@capability`), `CapabilitySpec`, `CapabilityInfo`, `CapabilityStatus`, built-in local runtime probes (`probe_zstd_support`, `probe_dota_installation`), manifest export, and `BaseUI` hook verification.
- **`backend/interfaces.py`**:
  Defines `BaseUI`, the contract that all UI implementations must fulfill to plug into `WorkflowEngine`. Includes methods for match card, scoreboard, profile matches display, and match selection prompt.
- **`backend/service.py`**:
  `DotaCoreService` provides a headless Python API for match inspection, player match history lookup, downloading, decompression, and game folder integration without requiring any terminal or UI. All public domain methods are annotated with `@capability(...)` and discoverable via `get_capabilities()`, `supports()`, and `export_capabilities_manifest()`.
- **`backend/workflow.py`**:
  `WorkflowEngine` runs the interactive match workflow using an injected `BaseUI` implementation and `DotaCoreService`. Supports direct match lookup, CLI flag lookup (`--match`, `--profile`), and interactive profile pagination/selection.
- **`backend/watch_engine.py` & `backend/watch_tasks.py`**:
  `WatchEngine` provides the shared, single-threaded monotonic-deadline loop explicitly enabled by `--watch`. Individual features implement non-blocking `WatchTask` subclasses (`MatchAutoAcceptTask`, `MatchArchiveTask`) so multiple background tasks can compose without blocking each other.
- **`backend/downloads_store.py`, `backend/archive_filters.py` & `backend/archive_manager.py`**:
  `DownloadsStore` manages the atomic JSON database at `<archive_dir>/downloads.json` (default `./replays/downloads.json`) tracking archived replays stored under `<archive_dir>/<profile_id>/<match_id>/` with portable relative paths. `archive_filters` provides the two-stage filter engine (`evaluate_summary_filters` before parse/CDN checks, `evaluate_match_filters` before download) for session-scoped `archive -p <id> --watch` runs. `archive_manager` provides `check_archive_store()`, `repair_archive_store()` (consumes `check_archive_store().to_dict()`), and `copy_archived_replays()`. Manual `--download-replay` checks this store before hitting Valve CDN and copies/decompresses locally to save bandwidth.
- **`backend/log_watcher.py` & `backend/window_control.py`**:
  `DotaLogWatcher` tails `<dota_install>/game/dota/console.log` (requiring `-condebug`) via a persistent file descriptor (`os.fstat(fd).st_size`) to avoid stale sizes on Windows. `window_control` handles native Win32 `ctypes` focus verification before sending `Enter`, safe previous-window restoration (verifying the window still exists), and Linux (`xdotool`) / macOS (`osascript`) adapters.
- **`frontend/registry.py`**:
  Central UI plugin registry. Allows registering new frontends (e.g. `register_ui("web", WebApp, capabilities=..., ui_class=...)`), validating declared capabilities against backend specs, building a coverage matrix via `get_capability_matrix()`, and launching them dynamically via `launch_ui()`.
- **`scripts/generate_capabilities.py`**:
  Generates `docs/Backend Capabilities.md` from live backend annotations and frontend registrations. Supports `--check` (drift verification, enforced by `tests/test_capabilities.py`) and `--json` / `--check-runtime` (machine-readable manifest export).
- **`scripts/generate_cli_docs.py`**:
  Generates `docs/CLI Arguments.md` from `dotacore.build_parser()`. Supports `--check` (drift verification, enforced by `tests/test_cli_docs.py`) and `--json` (machine-readable CLI manifest export).
- **`frontend/cli/ui.py`**:
  `TerminalUI` implements `BaseUI` for rich ANSI terminal rendering, player tables, profile match summaries, progress bars, and input prompts.
- **`backend/credentials.py` & `redu_config_manager/`**:
  `CredentialManager` manages API keys (`stratz_api_key`, `opendota_api_key`) with read-only runtime resolution priority `env > OS keyring > encrypted vault`. It fails closed (never writes plaintext to disk). The optional encrypted fallback vault (`~/.dotacore/credentials.enc.json` by default) uses salted stdlib `scrypt` + `Fernet` and persists atomically with UTF-8 encoding and POSIX `0o600` permissions via the vendored `redu_config_manager.ConfigManager` (supporting `.yaml`, `.yml`, and `.json`).
- **`frontend/cli/app.py`**:
  `CLIApp` (aliased as `DotaCoreApp`) executes non-interactive CLI commands directly against `DotaCoreService` and `TerminalUI`, returning POSIX exit codes (`0` success, `1` runtime error, `2` usage error, `130` interrupted). Replays default directly to `<dota_install>/game/dota/replays/` unless `--output-dir` is passed or Dota 2 is not found; existing files are skipped unless `--force` is passed.

---

## 3. Key Technical Domain Details

### 1. The Valve `.dem.bz2` vs `Zstandard` Compression Anomaly
* **Historical Behavior**: Valve historically compressed Source 1 and early Source 2 replays using BZip2 (magic bytes `BZh` / `0x42 0x5A 0x68`).
* **Modern Behavior**: Valve migrated replay compression to **Zstandard** (magic bytes `0x28 0xB5 0x2F 0xFD`), but **retained the `.dem.bz2` URL extension** on CDN servers for backward compatibility.
* **Implementation Note**: Never trust the file extension for decompression. Always use `Downloader.detect_format()` which checks the first 4–8 magic bytes:
  - `b"\x28\xb5/\xfd"` -> Zstandard (`zstd`)
  - `b"BZh"` -> BZip2 (`bz2`)
  - `b"\x1f\x8b"` -> GZip (`gzip`)
  - `b"PBDEMS2"` -> Raw uncompressed Source 2 demo

### 2. Source 2 Replay Binary Structure (`.dem`)
A decompressed Dota 2 replay starts with an 8-byte file header: `PBDEMS2\x00`.
At offset 16 lies the first command packet (`CDemoFileHeader` protobuf stream):
* Packet framing: `cmd` (varint), `tick` (varint), `size` (varint), followed by protobuf payload.
* Inside this payload:
  - Field 6 (`wire 2`): Server path, e.g. `/opt/srcds/dota/dota_v6944/dota` (reveals the internal server build tag `v6944`).
  - Field 13 (`wire 0`): Source 2 engine build number (e.g. `10836`).
  - Field 2 (`wire 0`): Network protocol number (e.g. `48`).
`Downloader.inspect_demo_header()` extracts these fields without external protobuf dependencies.

### 3. OpenDota Match Parsing Lifecycle
* Recent matches might not have `cluster` and `replay_salt` immediately populated in `/matches/{id}`.
* In such cases, query the fallback endpoint `GET /replays?match_id={id}`.
* If still absent and the match is under `VALVE_EXPIRY_THRESHOLD_DAYS` (14 days), enqueue a parse job via `POST /request/{id}` and poll `GET /request/{job_id}` until the job completes.

### 4. Player Profile Search & OpenDota Schema Caveat
* **Endpoint**: `GET /players/{account_id}/matches` returns an array of player match records.
* **Do NOT use `project`**: Specifying `project` query parameters causes OpenDota's backend SQL projection to drop standard fields like `start_time` and player K/D/A, breaking date formatting and score displays.
* **Score Enrichment**: OpenDota's player matches endpoint includes `radiant_win`, `start_time`, and player K/D/A, but does not provide team totals (`radiant_score` / `dire_score`). `OpenDotaClient._enrich_match_scores()` concurrently fetches `/matches/{id}` for the page using `ThreadPoolExecutor` and caches full `MatchDetails` in `_match_cache` so that selecting a match later is instantaneous. If team scores are unavailable, it falls back to the player's K/D/A.

### 5. Game Compatibility Verification
Dota 2 replays are input recordings, not video files. Matches recorded on major legacy updates (e.g., 6.88 or pre-7.33) cannot be loaded by modern clients.
* `DotaGameFinder.read_steam_inf()` parses `game/dota/steam.inf` from the installed game directory to find `ClientVersion` (e.g. `6951`).
* `DotaGameFinder.check_compatibility()` compares this with the replay's build tag (e.g. `v6944`).
* If the difference is small (within ~20 builds), playback is considered compatible. If large, a descriptive warning is displayed before copying.

---

## 4. Development & Testing Guidelines

### Virtual Environment & Dependencies
```powershell
# Windows
.\pyvenv\Scripts\Activate.ps1
pip install -r requirements-dev.txt

# Linux / macOS
source venv/bin/activate
pip install -r requirements-dev.txt
```

### Running the Pytest Test Suite
To run the full suite of unit and integration tests:
```bash
pytest
```

---

## 5. Coding Standards & Conventions

1. **Backend Independence**: Modules under `backend/` must never import from `frontend/` or UI modules.
2. **Type Hints**: Use standard type annotations (`from __future__ import annotations`, `Optional`, `tuple`, `list`, `Path`, `Union`).
3. **Error Handling**: Raise domain exceptions defined in `backend.exceptions` rather than generic `Exception` or `RuntimeError`.
4. **No External Heavy Dependencies**: Keep the project lightweight. Avoid heavy protobuf compilation libraries or pandas; use standard library modules (`struct`, `io`, `re`, `json`, `pathlib`, `bz2`, `gzip`, `concurrent.futures`, `compression.zstd`) wherever possible.
5. **Preserve User Autonomy**: The CLI should inform and advise (e.g. warning on version mismatch), but allow the user to make the final choice when copying or downloading.
