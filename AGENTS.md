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
- **Auto-regenerate CLI args documentation on CLI changes**: Whenever you add, remove, rename, or modify any CLI flag, alias, default, help text, or usage example in `dotacore.cli.build_parser()`, regenerate `docs/CLI Arguments.md` with `python scripts/generate_cli_docs.py` and verify `pytest tests/test_cli_docs.py` passes (see `docs/Agent Instructions/update_cli_docs.md`).
- Keep `docs/VARIABLES.md` synchronized with any config or environment variable changes by following `docs/Agent Instructions/update_variables.md`.
- Check `docs/Agent Instructions/` before running documentation or release-changelog tasks, as it contains task-specific playbooks.


### 0.3. Mandatory Backend Capability Tracking (CRITICAL RULE)

- **EVERY backend feature MUST be tracked as a capability**:
  - Decorate every new public domain method on `dotacore.backend.service.DotaCoreService` with `@capability(...)` from `dotacore.backend.capabilities` (domain-grouped `<domain>.<action>` IDs; include runtime probes whenever availability depends on the local machine/OS/environment).
  - Declare supported capability IDs for every frontend registered in `dotacore.frontend.registry.register_ui(...)`.
  - After adding, renaming, or removing any capability or frontend declaration, regenerate `docs/Backend Capabilities.md` with `python scripts/generate_capabilities.py` and verify `pytest tests/test_capabilities.py` passes.

## 1. Project Overview & Philosophy

**DotaCore** is an interactive application and backend utility for Dota 2 players and analysts that:
1. Queries match metadata and 10-player scoreboards via pluggable API providers (**OpenDota REST** and **Stratz GraphQL**).
2. Supports player profile ID lookup (`dotacore player -p <id_or_url>`, alias `profile`) to view recent matches (showing Match ID, Date, Score, Winner) with `--limit` / `--offset` pagination.
3. Displays formatted match overview cards and full player statistics across plug-and-play frontends (non-interactive CLI, plus preserved `BaseUI`/`WorkflowEngine` contracts for upcoming TUI/GUI/Web interfaces).
4. Verifies availability on Valve's edge CDN servers, skips already-downloaded replays unless `--force` is passed, and downloads replay archives (`.dem.bz2` / `.dem.zst`).
5. Transparently detects compression algorithms via binary magic bytes (handling Valve's modern Zstandard stream format), decompresses them into Source 2 `.dem` demos, and deletes the compressed archive by default.
6. Locates the local Dota 2 installation across Windows, Linux, and macOS, saves replays directly into `game/dota/replays/` (falling back to `~/.dotacore/replays/` only if Dota 2 is not found or `--output-dir` is given), and checks version compatibility against `steam.inf`.

### Core Design Rules
* **Decoupled Architecture**: The `dotacore.backend` package is completely independent of `dotacore.frontend`/UI. The `dotacore.frontend` package depends on the backend.
* **Plug-and-Play Frontends**: UIs implement the `dotacore.backend.interfaces.BaseUI` contract and can be registered in `dotacore.frontend.registry` (`cli`, future `tui`, `web`, `gui`, etc.).
* **Installable Wheel Layout (`src/dotacore/`)**: Code is packaged via `pyproject.toml` (`hatchling`) with console script `dotacore = "dotacore.cli:main"` (`dotacore.exe` on Windows) and `python -m dotacore`. Persistent config, credentials, API constants cache (`cache/`), and default archived replays (`replays/`) all live under `~/.dotacore/` (or `DOTACORE_CONFIG_DIR`).
* **Non-Interactive CLI Experience**: Passing no args prints `--help` and exits `0`. Commands execute non-interactively based on subcommands (`match`, `player`/`profile`, `archive`, `credentials`, `config`, `daemon`/`agent`, `failover`, `dota`/`game`) and return proper exit codes (`0`, `1`, `2`, `130`). Monitoring commands (`archive -p <id>`, `dota auto-accept`, `failover server/send`, `daemon`) run continuously using the shared `WatchEngine` loop (no `--watch` flag). `BaseUI` and `WorkflowEngine` remain intact for interactive frontends (e.g., upcoming TUI).
* **Non-Blocking / Graceful Degradation**: If an older match replay has expired on Valve's servers, match cards and scoreboards still render cleanly while download requests report Valve's retention window and exit non-zero.
* **Safe Terminal Output**: Windows consoles default to legacy encodings (like `cp1252`). All terminal output is guarded via `sys.stdout.reconfigure(encoding="utf-8", errors="replace")` and ASCII/ANSI fallbacks to avoid `UnicodeEncodeError`.

---

## 2. Directory Layout & Module Responsibilities

```text
dotacore/
├── .github/
│   └── workflows/
│       ├── ci.yml              # Matrix CI (Ubuntu, Windows, macOS; Python 3.11–3.15) + wheel build & smoke test job
│       └── release.yml         # Tag-triggered (`v*`) build, SHA256SUMS.txt, smoke test, and GitHub Release upload
├── pyproject.toml              # PEP 621 metadata, canonical `version`, deps, `hatchling` build, `dotacore` script
├── Dockerfile                  # Multi-stage python:3.14-alpine wheel install, non-root (UID/GID 1000), /config + /config/replays
├── docker-compose.yml          # Default GHCR image compose config with named volumes & commented build/bind-mount toggles
├── .dockerignore               # Excludes VCS, tests, docs, caches, local secrets, and dev artifacts from Docker builds
├── README.md                   # User-facing documentation, wheel/Docker usage, and Dota 2 console instructions
├── CHANGELOG.md                # Release changelog history
├── LICENSE                     # MIT license
├── requirements.txt            # Legacy dependency mirror (primary source is pyproject.toml)
├── requirements-dev.txt        # Legacy dev dependency mirror (primary dev install is `pip install -e ".[dev]"`)
├── pytest.ini                  # Pytest configuration and defaults
├── .gitignore                  # Ignores build/dist, venvs, replays, __pycache__, secrets, and cache files
├── docs/                       # Generated docs, playbooks, and project documentation
│   ├── Agent Instructions/     # Task-specific agent playbooks (CLI docs, variables, features, changelog)
│   ├── Backend Capabilities.md # Auto-generated from @capability decorators & frontend registry
│   ├── CLI Arguments.md        # Auto-generated from dotacore.cli.build_parser()
│   ├── VARIABLES.md            # Config keys and environment variable reference
│   ├── BUGS.md                 # Tracked bug notes
│   ├── TODO.md                 # Legacy roadmap notes (migrating to GitHub Issues)
│   └── commands.md             # Handy personal Docker commands
├── scripts/
│   ├── generate_capabilities.py # Generates docs/Backend Capabilities.md or JSON manifest (--check/--json)
│   └── generate_cli_docs.py     # Generates docs/CLI Arguments.md or JSON manifest (--check/--json)
├── src/
│   └── dotacore/               # Installable wheel package namespace (`dotacore`)
│       ├── __init__.py         # Exposes __version__ (= APP_VERSION)
│       ├── __main__.py         # Enables `python -m dotacore`
│       ├── cli.py              # CLI entry point (`dotacore`); flags (incl. --examples) + subcommands
│       ├── cli_examples.py     # Centralized, test-validated CLI usage examples for --examples & docs
│       ├── backend/            # Independent backend package (zero frontend dependencies)
│       │   ├── __init__.py     # Exports models, services, capabilities, exceptions, downloader, game-finder
│       │   ├── capabilities.py # @capability decorator, CapabilitySpec/Info, runtime probes, UI hook checks
│       │   ├── config.py       # Dynamic APP_VERSION (importlib.metadata), constants, and ~/.dotacore path resolvers
│       │   ├── exceptions.py   # Domain exception hierarchy (DotaCoreError, ProfileNotFoundError, etc.)
│       │   ├── models.py       # Dataclasses: MatchDetails, PlayerMatchSummary, PlayerScore, ReplaySource
│       │   ├── api/            # Pluggable API provider package (ABC, factory, OpenDota REST, Stratz GraphQL)
│       │   │   ├── __init__.py
│       │   │   ├── base.py     # DotaAPIProvider ABC & shared Valve CDN check + error tip helpers
│       │   │   ├── factory.py  # PROVIDER_REGISTRY & create_api_provider()
│       │   │   ├── opendota.py # OpenDotaClient REST provider (caches to ~/.dotacore/cache/constants_opendota.json)
│       │   │   └── stratz.py   # StratzClient GraphQL provider (caches to ~/.dotacore/cache/constants_stratz.json)
│       │   ├── archive_filters.py  # Two-stage session filter engine for archive -p <id>
│       │   ├── archive_manager.py  # Archive integrity checks, JSON-driven repair, copy/decompress, and delete
│       │   ├── credentials.py      # Secure credential storage (env > OS keyring > scrypt+Fernet encrypted vault)
│       │   ├── daemon.py           # User-session background daemon manager, IPC files, rotating log, OS autostart
│       │   ├── downloader.py       # Streaming chunk downloader, decompressor, and .dem header inspector
│       │   ├── downloads_store.py  # Atomic JSON index (~/.dotacore/replays/downloads.json) for archived replays
│       │   ├── failover.py         # Outage failover HMAC auth, state machine, Discord alerts, dispatcher & HTTP server
│       │   ├── game_finder.py      # Cross-platform Steam/Dota 2 discovery, version/update status, VDF profiles, launcher
│       │   ├── interfaces.py       # BaseUI abstract interface for plug-and-play UI frontends
│       │   ├── log_watcher.py      # Real-time console.log tailer (persistent fd) and lifecycle event parser
│       │   ├── service.py          # Headless DotaCoreService API
│       │   ├── settings.py         # Persistent user config (~/.dotacore/config.yaml) via redu_config_manager
│       │   ├── watch_engine.py     # Single-threaded cooperative WatchTask scheduler
│       │   ├── watch_tasks.py      # Reusable WatchTask subclasses (MatchAutoAcceptTask, MatchArchiveTask, failover)
│       │   ├── window_control.py   # Cross-platform Dota 2 focus + Enter + safe window-restore helpers
│       │   └── workflow.py         # Headless WorkflowEngine orchestrating BaseUI and DotaCoreService
│       ├── frontend/           # Frontend package (dependent on dotacore.backend)
│       │   ├── __init__.py     # Exports registry helpers and CLI components
│       │   ├── registry.py     # Plug-and-play UI registry (register_ui, get_ui, launch_ui)
│       │   └── cli/            # CLI frontend implementation
│       │       ├── __init__.py
│       │       ├── app.py      # CLIApp / DotaCoreApp runner
│       │       ├── archives.py # ArchivesCLI handler for `archive list|check|repair|copy|delete`
│       │       ├── config_cli.py   # ConfigCLI handler for `config get|set|unset|list`
│       │       ├── credentials.py  # CredentialsCLI handler for `credentials set|status|delete`
│       │       ├── daemon.py       # DaemonCLI handler & `_run` worker for `daemon start|stop|restart|status|logs|install|uninstall`
│       │       ├── failover.py     # FailoverCLI handler for `failover setup|server|send|status|stand-down|reset`
│       │       ├── styles.py   # ANSI color styles and text painter
│       │       ├── ui.py       # TerminalUI implementing BaseUI
│       │       └── watcher.py  # MatchWatchRunner wiring CLI watch flags into WatchEngine
│       └── redu_config_manager/ # Vendored & hardened config manager (YAML/JSON, UTF-8, atomic writes, POSIX perms)
│           ├── __init__.py
│           ├── LICENSE
│           └── redu_config_manager.py
└── tests/                      # Pytest test suite covering backend, frontend, packaging, models, and registry
    ├── __init__.py
    ├── conftest.py             # Autouse fixture isolating DOTACORE_CONFIG_DIR & DOTACORE_CONFIG_FILE per test
    ├── test_models.py          # PlayerScore, PlayerMatchSummary, MatchDetails, ReplaySource
    ├── test_ui.py              # Parsing, formatting, colors, scoreboard & profile match rendering
    ├── test_downloader.py      # Decompression (zstd, bz2, gz, raw), downloads, headers
    ├── test_api.py             # OpenDota endpoints, player match queries, parse polling, errors
    ├── test_game_finder.py     # Steam library detection & version compatibility
    ├── test_launch_dota.py     # dota launch subcommand, safeguards, steam_uri mode, and standalone --dota-path
    ├── test_dota_status.py     # dota status subcommand, VDF parsing, on-disk size, Steam profile resolution
    ├── test_app.py             # CLI application flow integration tests (matches & profile search)
    ├── test_service.py         # DotaCoreService, WorkflowEngine, and backend independence checks
    ├── test_capabilities.py    # Capability metadata, runtime probes, frontend alignment, doc drift
    ├── test_cli_docs.py        # CLI argument introspection, JSON manifest, and docs drift checks
    ├── test_cli_examples.py    # Centralized CLI example validation and --examples behavior tests
    ├── test_archive_matches.py # DownloadsStore, MatchArchiveTask, run_archive_cycle, local reuse
    ├── test_archive_filters.py # ArchiveFilterConfig, two-stage evaluation, CLI filter validation
    ├── test_archives_subcommand.py # archive (-p, list|check|repair|copy|delete) & archive_manager tests
    ├── test_log_watcher.py     # DotaLogParser, persistent-fd tailing, WatchEngine, MatchAutoAcceptTask
    ├── test_window_control.py  # Foreground safety gate, destroyed-window check, OS support probes
    ├── test_watch_cli.py       # CLI flag validation (match, player, archive, dota auto-accept, --restore-focus, --dry-run)
    ├── test_registry.py        # Plug-and-play UI registration and dispatch tests
    ├── test_credentials.py     # CredentialManager, KeyringBackend, EncryptedFileVault, and CredentialsCLI tests
    ├── test_daemon.py          # DaemonManager, DaemonControlTask, autostart generation, and DaemonCLI tests
    ├── test_config.py          # AppConfigManager (~/.dotacore/config.yaml), ConfigCLI, and --provider tests
    ├── test_packaging.py       # Dynamic APP_VERSION metadata and ~/.dotacore cache/replay path tests
    ├── test_stratz_api.py      # DotaAPIProvider ABC, StratzClient GraphQL, replay fallback, and factory tests
    ├── test_failover.py        # HMAC auth, state machine, swappable HTTP server, heartbeat task, Discord & CLI tests
    └── test_redu_config_manager.py # Vendored redu_config_manager (YAML/JSON, atomic writes, permissions, CRUD) tests
```

### Detailed Module Descriptions

- **`src/dotacore/backend/config.py`**:
  Resolves `APP_VERSION` strictly from installed package metadata (`importlib.metadata.version("dotacore")`; canonical version lives in `pyproject.toml`, no hardcoded fallback). Provides `resolve_default_config_dir()`, `resolve_default_cache_dir()` (`~/.dotacore/cache`), and `resolve_default_replay_dir()` (`~/.dotacore/replays`), all honoring `DOTACORE_CONFIG_DIR`.
- **`src/dotacore/backend/capabilities.py`**:
  Defines domain-grouped capability metadata (`@capability`), `CapabilitySpec`, `CapabilityInfo`, `CapabilityStatus`, built-in local runtime probes (`probe_zstd_support`, `probe_dota_installation`, `probe_dota_launch`, `probe_console_log`, `probe_auto_accept_platform`, `probe_credential_storage`), manifest export, and `BaseUI` hook verification.
- **`src/dotacore/backend/interfaces.py`**:
  Defines `BaseUI`, the contract that all UI implementations must fulfill to plug into `WorkflowEngine`. Includes methods for match card, scoreboard, profile matches display, and match selection prompt.
- **`src/dotacore/backend/service.py`**:
  `DotaCoreService` provides a headless Python API for match inspection, player match history lookup, downloading, decompression, archiving, failover, credentials, config, and Dota 2 integration without requiring any terminal or UI. All public domain methods are annotated with `@capability(...)` and discoverable via `get_capabilities()`, `supports()`, and `export_capabilities_manifest()`.
- **`src/dotacore/backend/workflow.py`**:
  `WorkflowEngine` runs the interactive match workflow using an injected `BaseUI` implementation and `DotaCoreService`. Supports direct match lookup, CLI flag lookup (`--match`, `--profile`), and interactive profile pagination/selection.
- **`src/dotacore/backend/watch_engine.py` & `src/dotacore/backend/watch_tasks.py`**:
  `WatchEngine` provides the shared, single-threaded monotonic-deadline loop used by continuous commands (`archive -p <id>`, `dota auto-accept`, `failover server/send`). Individual features implement non-blocking `WatchTask` subclasses (`MatchAutoAcceptTask`, `MatchArchiveTask`, failover heartbeat tasks) so multiple background tasks can compose without blocking each other.
- **`src/dotacore/backend/downloads_store.py`, `src/dotacore/backend/archive_filters.py` & `src/dotacore/backend/archive_manager.py`**:
  `DownloadsStore` manages the atomic JSON database at `<archive_dir>/downloads.json` (default `~/.dotacore/replays/downloads.json`) tracking archived replays stored under `<archive_dir>/<profile_id>/<match_id>/` with portable relative paths. `archive_filters` provides the two-stage filter engine (`evaluate_summary_filters` before parse/CDN checks, `evaluate_match_filters` before download) for session-scoped `archive -p <id>` runs. `archive_manager` provides `check_archive_store()`, `repair_archive_store()` (consumes `check_archive_store().to_dict()`), `copy_archived_replays()`, and `delete_archived_replays()`. Manual `--download-replay` checks this store before hitting Valve CDN and copies/decompresses locally to save bandwidth.
- **`src/dotacore/backend/log_watcher.py` & `src/dotacore/backend/window_control.py`**:
  `DotaLogWatcher` tails `<dota_install>/game/dota/console.log` (requiring `-condebug`) via a persistent file descriptor (`os.fstat(fd).st_size`) to avoid stale sizes on Windows. `window_control` handles native Win32 `ctypes` focus verification before sending `Enter`, safe previous-window restoration (verifying the window still exists), and Linux (`xdotool`) / macOS (`osascript`) adapters.
- **`src/dotacore/frontend/registry.py`**:
  Central UI plugin registry. Allows registering new frontends (e.g. `register_ui("web", WebApp, capabilities=..., ui_class=...)`), validating declared capabilities against backend specs, building a coverage matrix via `get_capability_matrix()`, and launching them dynamically via `launch_ui()`.
- **`scripts/generate_capabilities.py`**:
  Generates `docs/Backend Capabilities.md` from live backend annotations and frontend registrations. Supports `--check` (drift verification, enforced by `tests/test_capabilities.py`) and `--json` / `--check-runtime` (machine-readable manifest export).
- **`scripts/generate_cli_docs.py`**:
  Generates `docs/CLI Arguments.md` from `dotacore.cli.build_parser()`. Supports `--check` (drift verification, enforced by `tests/test_cli_docs.py`) and `--json` (machine-readable CLI manifest export).
- **`src/dotacore/frontend/cli/ui.py`**:
  `TerminalUI` implements `BaseUI` for rich ANSI terminal rendering, player tables, profile match summaries, progress bars, and input prompts.
- **`src/dotacore/backend/credentials.py` & `src/dotacore/redu_config_manager/`**:
  `CredentialManager` manages API keys (`stratz_api_key`, `opendota_api_key`) and failover secrets (`failover_token`, `discord_webhook`) with read-only runtime resolution priority `env > OS keyring > encrypted vault`. It fails closed (never writes plaintext to disk). The optional encrypted fallback vault (`~/.dotacore/credentials.enc.json` by default) uses salted stdlib `scrypt` + `Fernet` and persists atomically with UTF-8 encoding and POSIX `0o600` permissions via the vendored `redu_config_manager.ConfigManager` (supporting `.yaml`, `.yml`, and `.json`).
- **`src/dotacore/frontend/cli/app.py`**:
  `CLIApp` (aliased as `DotaCoreApp`) executes non-interactive CLI commands directly against `DotaCoreService` and `TerminalUI`, returning POSIX exit codes (`0` success, `1` runtime error, `2` usage error, `130` interrupted). Replays default directly to `<dota_install>/game/dota/replays/` unless `--output-dir` is passed or Dota 2 is not found (falling back to `~/.dotacore/replays/`); existing files are skipped unless `--force` is passed.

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
pip install -e ".[dev]"

# Linux / macOS
source venv/bin/activate
pip install -e ".[dev]"
```

### Building & Checking the Wheel
```bash
python -m build
twine check dist/*
```

### Running the Pytest Test Suite
To run the full suite of unit and integration tests:
```bash
pytest
```

---

## 5. Coding Standards & Conventions

1. **Backend Independence**: Modules under `src/dotacore/backend/` (`dotacore.backend`) must never import from `dotacore.frontend` or UI modules.
2. **Type Hints**: Use standard type annotations (`from __future__ import annotations`, `Optional`, `tuple`, `list`, `Path`, `Union`).
3. **Error Handling**: Raise domain exceptions defined in `dotacore.backend.exceptions` rather than generic `Exception` or `RuntimeError`.
4. **No External Heavy Dependencies**: Keep the project lightweight. Avoid heavy protobuf compilation libraries or pandas; use standard library modules (`struct`, `io`, `re`, `json`, `pathlib`, `bz2`, `gzip`, `concurrent.futures`, `compression.zstd`) wherever possible.
5. **Preserve User Autonomy**: The CLI should inform and advise (e.g. warning on version mismatch), but allow the user to make the final choice when copying or downloading.
6. **Single Version Source of Truth**: Bump `version` only in `pyproject.toml`. Runtime `APP_VERSION` reads `importlib.metadata.version("dotacore")` directly with no hardcoded fallback.
7. **Wheel-Safe User Paths**: Never write caches, config, credentials, or default replays relative to `__file__` (installed `site-packages/` may be read-only). Always use `resolve_default_config_dir()`, `resolve_default_cache_dir()`, or `resolve_default_replay_dir()` from `dotacore.backend.config`.
