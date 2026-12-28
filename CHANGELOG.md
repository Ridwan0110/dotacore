## Version: v0.9.1

Release v0.9.1 adds `archive` configuration settings so replay archiving can run inside the background daemon or start directly with `dotacore archive`.

## Added
- `archive` task support in `daemon.tasks` for running replay archiving inside the primary daemon (feature)
- `archive.profile_id`, `archive.interval_hours`, `archive.scan_limit`, `archive.dir`, and `archive.no_parse` settings with environment variable overrides (feature)
- Support for starting `dotacore archive` using saved config defaults without passing flags (feature)
- Tests covering `archive` daemon task support, config defaults, and drift warnings (improvement)

## Changed
- `archive.dir` now displays its real default path (`~/.dotacore/replays`) in `config list` and `config get` (improvement)
- Bumped version to `0.9.1` (misc)
- Updated CLI, variable, and changelog playbook docs (misc)

## Version: v0.9.0

Release v0.9.0 cleans up the CLI by grouping commands under `match`, `player`, and `dota auto-accept`, removes the `--watch` flag, and adds a background `daemon` with login autostart and task locking.

## Added
- `match`, `player`, and `dota auto-accept` subcommands (feature)
- `daemon` subcommand with 6 commands for running background tasks without an open terminal (feature)
- Login autostart via `daemon install` that always reads tasks from `config.yaml`, with warnings when config changes while running (feature)
- `--daemon` flag on continuous commands to run a single command in its own background daemon (feature)
- Per-task locks across primary daemons, ephemeral daemons, and foreground runs to prevent duplicate tasks (improvement)
- `daemon.tasks` and `daemon.auto_accept_restore_focus` settings and corresponding environment variables (feature)
- Tests covering the daemon, task locks, config drift warnings, and CLI changes (improvement)

## Changed
- Moved match lookup and replay download flags under `match`, player history flags under `player`, and auto-accept flags under `dota auto-accept` (improvement)
- Continuous commands (`archive`, `dota auto-accept`, `failover`) now run continuously without requiring `--watch` (improvement)
- Bumped version to `0.9.0` (misc)
- Refreshed `README.md` and updated CLI, capability, variable, and Docker docs (misc)

## Removed
- `--watch` flag from CLI commands (improvement)
- Unused top-level `--provider` and `--dota-path` flags (improvement)

## Version: v0.8.0

Release v0.8.0 turns DotaCore into an installable Python package with a `dotacore` command, moves default caches and replays into `~/.dotacore/`, adds on-demand CLI examples with `--examples`, and introduces automated GitHub Release wheel builds.

## Added
- Installable wheel packaging via `pyproject.toml` providing the `dotacore` command (`dotacore.exe` on Windows) and `python -m dotacore` (feature)
- `--examples` flag displaying command usage examples with `--help` without running the command (feature)
- Automated wheel build and smoke-test job in CI plus a tag-triggered GitHub Release workflow publishing wheel, source archive, and checksum assets (feature)
- Packaging and CLI example validation tests (improvement)

## Changed
- Reorganized source files into the `src/dotacore/` package layout and removed the standalone `dotacore.py` script (improvement)
- Moved API constants caches to `~/.dotacore/cache/` and default replay archives to `~/.dotacore/replays/` so they no longer depend on the working directory or install folder (improvement)
- Moved CLI usage examples out of default `--help` output into a single shared module rendered into `docs/CLI Arguments.md` (improvement)
- Switched version reporting to read directly from installed package metadata with `pyproject.toml` as the single source of truth (improvement)
- Updated Docker image and Compose setup to install the package and store data under `/config` and `/config/replays` (improvement)
- Bumped version to `0.8.0` (misc)
- Updated `README.md`, `AGENTS.md`, `docs/VARIABLES.md`, and regenerated `docs/Backend Capabilities.md` and `docs/CLI Arguments.md` (misc)

## Fixed
- Fixed an intermittent flake in the encrypted credential vault tamper-detection test caused by base64 padding bits (bug)
- Fixed leftover `dotacore.py` headings in generated CLI documentation (bug)

## Version: v0.7.0

Release v0.7.0 reorganizes Dota 2 utilities under the `dota` subcommand, adds `dota status` with Steam profile inspection, introduces account switching for `dota launch` and `failover server`, and hardens failover startup checks, launch verification waits, and 60-second Discord progress notifications.

## Added
- `dota` CLI subcommand with `dota status` reporting installation details, disk usage, active Steam profile, source revision, build ID, and update status (feature)
- Steam VDF parser, `loginusers.vdf` profile resolution, Steam session inspection, and `DotaUpdateStatus` (`StateFlags`) helpers in `backend/game_finder.py` exposed via the `game.status` capability (feature)
- `failover.steam_id` configuration key and `DOTACORE_FAILOVER_STEAM_ID` environment variable, plus `--steam-id` flag on `dota launch` and `failover server` (feature)
- `failover server` startup checks verifying Steam account, Dota 2 install, 5 GiB free disk threshold, and update `StateFlags`, with automatic Steam account switching on start (feature)
- Retry and wait guards verifying Steam login and Dota 2 startup during failover triggers (feature)
- 60-second delayed Discord progress alert when a failover launch remains in progress (feature)
- Unit and CLI tests covering `dota status`, Steam ID verification and account switching, failover startup checks, startup auto-switch, progress alerts, and the `game` alias (improvement)
- Command reference documentation in `docs/commands.md` (misc)

## Changed
- Moved `launch-dota` under the `dota launch` subcommand (improvement)
- Raised `FAILOVER_STEAM_SHUTDOWN_TIMEOUT_SECONDS` to `30.0` seconds (improvement)
- Bumped `APP_VERSION` to `0.7.0` (misc)
- Updated `README.md`, `AGENTS.md`, `docs/VARIABLES.md`, and regenerated `docs/Backend Capabilities.md` and `docs/CLI Arguments.md (misc)

## Removed
- Standalone top-level `launch-dota` subcommand and legacy `--launch-dota` CLI flag (improvement)

## Version: v0.6.0

Release v0.6.0 introduces the HMAC-authenticated outage failover system with an interactive setup wizard and Discord notifications, adds safe Dota 2 launching via the `launch-dota` subcommand with Steam URI and custom launch options support, and adds the `--version` (`-V`) CLI flag.

## Added
- `launch-dota` CLI subcommand supporting `--launch-mode`, `--dota-path`, and `--dota-launch-options` with hyphen-safe argument parsing (feature)
- `game.launch` backend capability with `probe_dota_launch` runtime probe and runtime `dota_path` override support on `DotaCoreService` (feature)
- Outage failover protocol and backend (`backend/failover.py`), failover `WatchTask` implementations, `failover` CLI subcommand (`frontend/cli/failover.py`) and Discord webhook alerts (feature)
- `failover.sender` / `failover.standby` capabilities declared on `DotaCoreService` and `CLIApp` (feature)
- `--version` (`-V`) CLI flag displaying `DotaCore <APP_VERSION>` (feature)
- Unit, loopback server, and CLI tests covering new features (improvement)

## Changed
- Decoupled global `--dota-path` into a standalone runtime installation override and moved launching into the dedicated `launch-dota` subcommand defaulting to `steam_uri` mode (improvement)
- Bumped `APP_VERSION` to `0.6.0` (misc)
- Updated `README.md`, `AGENTS.md`, `docs/VARIABLES.md`, and regenerated `docs/Backend Capabilities.md` and `docs/CLI Arguments.md`(misc)

## Security
- Implemented HMAC-SHA256 request authentication for failover HTTP endpoints using `X-DotaCore-Timestamp`, `X-DotaCore-Nonce`, and `X-DotaCore-Signature` headers with constant-time digest comparison, 60-second clock skew checks, a bounded nonce replay cache, and request body size limits (feature)
- Enforced sanitized status snapshots on `GET /api/v1/status` so secrets are never exposed over the failover API (improvement)

## Version: v0.5.0

Release v0.5.0 consolidates replay archiving under the `archive` subcommand with two-stage session filters and deletion support, adds encrypted credential management and persistent YAML user configuration, introduces a pluggable API provider architecture with Stratz GraphQL support, and ships a hardened Docker image and Compose setup.

## Added
- Two-stage filter engine (`backend/archive_filters.py`) and `archive.filters` capability evaluating summary filters before parse/CDN checks and match filters before download (feature)
- 22 filter flags on `archive -p <id> --watch` covering outcome, lobby type, game mode, hero, duration, K/D/A, side, abandons, party mode, score differential, GPM/XPM, net worth, last hits, patch, age, and start date (feature)
- `archive delete` subcommand with `--match-id`, `--profile`, `--all`, and `--json`, backed by `delete_archived_replays` and the `archive.delete` capability with empty directory pruning (feature)
- Pluggable API provider architecture (`backend/api/`) with `DotaAPIProvider` ABC, `PROVIDER_REGISTRY`, factory helper, refactored `OpenDotaClient`, and new `StratzClient` GraphQL provider with OpenDota `/replays` fallback (feature)
- `config` subcommand with `get`, `set`, `unset`, and `list`, plus global `--provider` flag, `AppConfigManager` (`backend/settings.py`), `config.manage` capability, and `DOTACORE_CONFIG_FILE` / `DOTACORE_API_PROVIDER` environment variable support (feature)
- `credentials` subcommand with `set`, `status`, and `delete`, supporting `--vault-path`, `--backend`, `--from-stdin`, and `--json`, backed by `CredentialManager` and the `credentials.manage` capability with runtime storage probe (feature)
- Docker deployment implementation (feature)
- Grouped subcommand aliases and usage examples in `scripts/generate_cli_docs.py` (improvement)
- Dependencies `pyyaml>=6.0.0,<7.0.0`, `keyring>=25.0.0`, and `cryptography>=42.0.0` in `requirements.txt` (misc)
- Unit and integration tests covering archive filters, aliases, delete commands, `redu_config_manager`, credential storage, `AppConfigManager`, Stratz API provider, and config isolation (`tests/conftest.py`) (improvement)

## Changed
- Moved background archiving from top-level `--archive-matches`, `--archive-interval`, and `--archive-dir` flags under `archive -p <id> --watch` (improvement)
- Bumped `APP_VERSION` to `0.5.0` (misc)
- Updated `README.md`, `AGENTS.md`, `docs/VARIABLES.md`, and regenerated `docs/Backend Capabilities.md` and `docs/CLI Arguments.md` to reflect new subcommands, filters, credentials, config, providers, and Docker usage (misc)

## Removed
- Tracked `backend/.constants_cache.json` from version control in favor of ignored auto-generated cache files (misc)

## Security
- Vendored and hardened `redu_config_manager` with UTF-8 encoding, atomic writes, and optional restrictive POSIX file permissions (e.g. `0o600`) for safe config and vault persistence (improvement)
- Added `CredentialManager` (`backend/credentials.py`) enforcing read-only resolution priority (`env` > OS keyring > salted `scrypt` + `Fernet` encrypted file vault) with fail-closed behavior so secrets are never written in plaintext (feature)

## Version: v0.4.0

Release v0.4.0 revamps the CLI into a strict non-interactive flag-driven interface, adds automated CLI argument documentation generation with subcommand support, introduces background `--archive-matches` replay archiving backed by `downloads.json`, and adds the `archives` subcommand for listing, checking, repairing, and copying archived replays.

## Added
- Persistent JSON replay archive store (`backend/downloads_store.py`) indexing archived matches in `replays/downloads.json` with atomic writes and portable relative paths (feature)
- Archive maintenance backend (`backend/archive_manager.py`) with integrity checks (`missing_file`, `empty_file`, `size_mismatch`, `untracked_file`), JSON-driven repair, and local copy/decompression helpers (feature)
- Backend capabilities `archive.store`, `archive.matches`, `archive.maintenance`, and `archive.copy` registered on `DotaCoreService` and declared in `CLIApp` (feature)
- Background `MatchArchiveTask` and `--archive-matches` watch flag with `--archive-interval` (default 6 hours), `--archive-dir`, and compressed-only storage by default (feature)
- Local archive reuse in manual `--download-replay` checking `downloads.json` before Valve CDN expiry/download checks and skipping existing destination files unless `--force` is passed (feature)
- `archives` subcommand with `list` (including total disk usage and `--profile` / `--json`), `check` (`--json`), `repair` (`--no-parse`, `--json`), and `copy` (`--match-id` / `--all`, `--dota-path`, `--output-dir`, `--no-decompress`, `--force`) (feature)
- Non-interactive match and profile CLI flags (`--match-id`, `--expanded-scoreboard`, `--download-replay`, `--output-dir`, `--dota-path`, `--keep-archive`, `--no-decompress`, `--no-parse`, `--force`, `--limit`, `--offset`) with strict validation and POSIX exit codes (`0`, `1`, `2`, `130`) (feature)
- Automated CLI documentation generator (`scripts/generate_cli_docs.py`) supporting `--check`, `--json`, and nested subcommands (feature)
- `docs/CLI Arguments.md` and `docs/Agent Instructions/update_cli_docs.md` playbook (misc)
- Unit and integration tests covering non-interactive CLI flags, CLI docs generation/drift, archive task and store reuse, and `archives` subcommands (improvement)

## Changed
- Revamped CLI from interactive prompting to strict non-interactive flag-driven execution where running with no arguments prints `--help` and exits `0` (improvement)
- Updated `DEFAULT_USER_AGENT` label to reflect non-interactive CLI mode (misc)
- Updated `APP_VERSION` to `0.4.0` (misc)
- Updated `README.md`, `AGENTS.md`, and regenerated `docs/Backend Capabilities.md` and `docs/CLI Arguments.md` for non-interactive CLI, archiving, and subcommands (misc)

## Version: v0.3.0

Release v0.3.0 introduces automated backend capability tracking with runtime probes, a reusable `--watch` background loop engine with Dota 2 `--auto-accept-match` support, updated Python 3.11–3.15 support, and the `dotacore.py` entry point rename.

## Added
- Declarative backend capability registry with `@capability` annotations, local runtime probes (Zstd, Dota 2 install, console log, OS automation), and JSON manifest export (feature)
- Frontend capability declarations, `BaseUI` hook verification, and coverage matrix in `frontend.registry` (feature)
- Automated documentation and manifest generator in `scripts/generate_capabilities.py` populating `docs/Backend Capabilities.md` with `--check` and `--json` modes (feature)
- Reusable single-threaded `WatchEngine` and `WatchTask` scheduler activated explicitly via `--watch` (feature)
- Real-time Dota 2 `console.log` watcher using a persistent file descriptor (`os.fstat`) and matchmaking lifecycle event parser including custom lobby launch handling (feature)
- Cross-platform window control and `--auto-accept-match` task with foreground verification before pressing Enter, bounded retries, `--restore-focus-on-match-accept` (with destroyed-window check), `--dry-run-auto-accept`, and `--dota-log-path` (feature)
- Automated contract and unit tests covering capabilities, log watching, watch engine scheduling, window control safety, and watch CLI flags (improvement)
- Single source-of-truth `APP_VERSION` (`0.3.0`) exported from `backend` and reused by `DEFAULT_USER_AGENT` (improvement)

## Changed
- Renamed application entry point from `main.py` to `dotacore.py` (improvement)
- Updated CI test matrix and README Python badge to target Python 3.11–3.15 with a note explaining `zstandard` for Python 3.11–3.13 (improvement)
- Replaced hardcoded `DotaCore/2.0` user agent with `APP_VERSION` (improvement)
- Switched README version badge to a dynamic GitHub Releases badge (misc)
- Updated `AGENTS.md`, `README.md`, and `docs/Agent Instructions/update_features.md` with mandatory capability tracking and watch-mode documentation (misc)

## Removed
- Python 3.8 from the GitHub Actions CI test matrix (improvement)

## Version: v0.2.0

Release v0.2.0 introduces player profile match history lookup, dedicated CLI navigation flags, cleanup of legacy compatibility packages, and expanded test coverage.

## Added
- Player profile lookup and recent match history browsing across backend services and CLI (feature)
- Command-line arguments `--profile` and `--match` for direct profile and match queries (feature)
- Interactive match history browsing with pagination and selection prompts in the terminal UI (feature)
- Automated unit and integration test coverage for player profile lookup flows (improvement)
- Known issues tracking documentation in `docs/BUGS.md` (misc)
- AI agent workflow instructions in `docs/Agent Instructions` (misc)

## Removed
- Legacy `dotacore` shim package and backward-compatibility layers (improvement)
- Deprecated `DotaCoreApp` references across frontend modules and tests (improvement)

## Changed
- Project task backlog and roadmap in `docs/TODO.md` (misc)
- Repository file exclusions in `.gitignore` (misc)

## Version: v0.1.0

Initial release of DotaCore, an interactive command-line utility to query Dota 2 match metadata, inspect 10-player scoreboards, and download and decompress Source 2 match replays directly from Valve CDN servers.

## Added
- Interactive terminal interface for match lookup and scoreboard visualization (feature)
- Match ID and URL parser supporting direct IDs, OpenDota, Dotabuff, and Stratz links (feature)
- OpenDota API client for querying match metadata, player statistics, and requesting parse jobs (feature)
- Pre-flight availability check verifying replay hosting on Valve edge CDN servers (feature)
- Streaming replay downloader with real-time transfer progress, speed, and ETA metrics (feature)
- Magic byte format detector and decompression pipeline supporting Zstandard, BZip2, and GZip (feature)
- Source 2 demo binary header parser extracting server build tag, engine build number, and network protocol (feature)
- Cross-platform Steam and Dota 2 installation finder for Windows, macOS, and Linux (feature)
- Client compatibility checker comparing demo build versions against local steam.inf (feature)
- Replay installation workflow copying decompressed demos directly into game/dota/replays (feature)
- Strongly typed data models for match details, player scoreboards, and replay sources (improvement)
- Structured domain exception hierarchy for API, network, and download error handling (improvement)
- Initial project configuration, dependencies, documentation, and MIT licensing (misc)
