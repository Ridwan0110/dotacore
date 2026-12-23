# CLI Arguments

> **Auto-generated file — do not edit manually.**  
> Source of truth: `dotacore.build_parser()` in `dotacore.py`.  
> Regenerate with: `python scripts/generate_cli_docs.py`

This document tracks all command-line flags, aliases, defaults, usage examples, and exit codes for DotaCore's non-interactive CLI.

Running `python dotacore.py` with no arguments prints `--help` and exits `0`.

## Overview

| Group | Argument Count | Flags |
| --- | --- | --- |
| `options` | 2 | `-h`, `--ui` |
| `match lookup & replays` | 9 | `--match-id`, `--expanded-scoreboard`, `--download-replay`, `--output-dir`, `--dota-path`, `--keep-archive`, `--no-decompress`, `--no-parse`, `--force` |
| `player profile history` | 3 | `--profile`, `--limit`, `--offset` |
| `watch mode` | 5 | `--watch`, `--auto-accept-match`, `--restore-focus-on-match-accept`, `--dry-run-auto-accept`, `--dota-log-path` |

## Argument Reference

### options

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--ui` | choice (`cli`) | `cli` | Frontend interface to launch (default: cli) |

### match lookup & replays

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `--match-id`, `--match`, `-m` | `ID_OR_URL` | — | Match ID or URL (OpenDota, Dotabuff, Stratz) to look up (aliases: --match, -m) |
| `--expanded-scoreboard` | flag | `False` | Show the detailed 10-player scoreboard alongside the match card (requires --match-id) |
| `--download-replay` | flag | `False` | Download, decompress, and save replay to Dota 2's replays folder (requires --match-id) |
| `--output-dir`, `-o` | `DIR` | — | Save replay to a custom directory instead of Dota 2's replays folder (requires --download-replay) |
| `--dota-path` | `DIR` | — | Explicit Dota 2 installation directory override (requires --download-replay) |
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

### `dotacore.py archive`

Start background replay archiving with `-p <id> --watch`, or manage locally archived replays via list/check/repair/copy.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--archive-dir` | `DIR` | — | Root directory for archived replays and downloads.json (default: ./replays) |

**archiving mode**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `--profile`, `-p` | `ID_OR_URL` | — | Player Profile ID, Steam64 ID, or URL to monitor and archive |
| `--watch` | flag | `False` | Enable continuous watch loop mode to archive replays at startup and on interval (requires --profile) |
| `--archive-interval` | `HOURS` | — | Hours between archive checks (default: 6; requires --watch) |
| `--limit` | `N` | — | Number of recent matches to scan per cycle (default: 10; requires --watch) |
| `--no-parse` | flag | `False` | Do not request/wait for an OpenDota parse job if replay info is missing (requires --watch) |

**Examples**

```bash
python dotacore.py archive -p 86745124 --watch
python dotacore.py archive -p 86745124 --watch --archive-interval 6 --limit 15
python dotacore.py archive list
python dotacore.py archive ls --profile 86745124
python dotacore.py archive check --json
python dotacore.py archive repair
python dotacore.py archive copy --match-id 9032315904
python dotacore.py archive copy --all
```

#### `dotacore.py archive list` (alias: `ls`)

List archived replays stored in downloads.json.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--archive-dir` | `DIR` | — | Root directory for archived replays and downloads.json (default: ./replays) |
| `--profile`, `-p` | `ID_OR_URL` | — | Filter archived replays by player Profile ID, Steam64 ID, or URL |
| `--json` | flag | `False` | Print output as machine-readable JSON |

#### `dotacore.py archive check`

Check whether every recorded replay still exists and is intact on disk.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--archive-dir` | `DIR` | — | Root directory for archived replays and downloads.json (default: ./replays) |
| `--json` | flag | `False` | Print output as machine-readable JSON |

#### `dotacore.py archive repair`

Run integrity check internally and attempt to fix detected archive issues.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--archive-dir` | `DIR` | — | Root directory for archived replays and downloads.json (default: ./replays) |
| `--no-parse` | flag | — | Do not request/wait for an OpenDota parse job when re-downloading missing replays |
| `--json` | flag | `False` | Print output as machine-readable JSON |

#### `dotacore.py archive copy`

Copy or decompress one or all archived replays without modifying the archive store.

**options**

| Flags | Value | Default | Description |
| --- | --- | --- | --- |
| `-h`, `--help` | flag | — | show this help message and exit |
| `--archive-dir` | `DIR` | — | Root directory for archived replays and downloads.json (default: ./replays) |
| `--match-id`, `--match`, `-m` | `ID_OR_URL` | — | Match ID or URL of the archived replay to copy |
| `--all` | flag | `False` | Copy all archived replays to the target directory |
| `--dota-path` | `DIR` | — | Explicit Dota 2 installation directory override |
| `--output-dir`, `-o` | `DIR` | — | Copy replay(s) to a custom directory instead of Dota 2's replays folder |
| `--no-decompress` | flag | `False` | Copy compressed archive files as-is without decompressing to .dem |
| `--force`, `-f` | flag | `False` | Overwrite existing replay files in the destination folder |

## Examples

```bash
python dotacore.py -m 9032315904
python dotacore.py -m 9032315904 --expanded-scoreboard
python dotacore.py -m 9032315904 --download-replay
python dotacore.py -m https://www.dotabuff.com/matches/9032315904 --expanded-scoreboard --download-replay
python dotacore.py -m 9032315904 --download-replay -o ./my_replays --keep-archive
python dotacore.py -p 86745124 --limit 10 --offset 0
python dotacore.py --watch --auto-accept-match
```

## Exit Codes

| Code | Meaning |
| --- | --- |
| `0` | Success (or help displayed with no arguments). |
| `1` | Runtime error (API failure, missing match/profile, expired replay, I/O error). |
| `2` | CLI usage error (unknown flag, invalid combination, or out-of-range value). |
| `130` | Interrupted by user (Ctrl+C). |
