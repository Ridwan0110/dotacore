# DotaCore ⚔️
[![CI Tests](https://github.com/Ridwan0110/dotacore/actions/workflows/ci.yml/badge.svg)](https://github.com/Ridwan0110/dotacore/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue?logo=python)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green)](https://opensource.org/license/mit/)
[![Version](https://img.shields.io/github/v/release/Ridwan0110/dotacore?include_prereleases&label=version&color=blue)](https://github.com/Ridwan0110/dotacore/releases) <!-- Included pre-release. TODO: After v1.0.0 release, disclude pre-releases. -->
[![GitHub](https://img.shields.io/badge/source-GitHub-blue?logo=github)](https://github.com/Ridwan0110/dotacore)

A modern, interactive Python CLI utility to look up match scoreboards, download, and decompress Dota 2 match replays (`.dem`) directly from Valve's CDN servers using the OpenDota API.

## Features

- **🎮 Full Interactive Single-Match Mode**: Prompts for a Match ID or URL, pulls all game data and scoreboards, and exits cleanly once finished without looping.
- **📊 Detailed Terminal Scoreboard**: Renders full 10-player detailed scoreboards (Radiant vs Dire) with player names, heroes, levels, K/D/A, net worth, LH/DN, GPM/XPM, 6 slotted items, and neutral items.
- **🔗 Smart URL Detection**: Accepts pure Match IDs (e.g. `9032315904`, `2809696622`) or pasted match links from **Dotabuff**, **OpenDota**, or **Stratz**.
- **🎮 Cross-OS Dota 2 Integration**: Automatically detects Dota 2 installations on Windows, Linux, and macOS, and offers to copy downloaded replays directly to `game/dota/replays/`.
- **🔍 Patch Compatibility Verification**: Checks the replay's engine build against your installed Dota 2 version before copying:
  - If builds match / are compatible: copies silently without warnings.
  - If builds mismatch: displays an explicit warning about potential playback glitches/crashes.
- **📜 Version Identification**: Displays the gameplay patch (**e.g. `Dota 7.41`, `Dota 6.88`**) and extracts Valve engine build metadata directly from `.dem` file headers.
- **⚡ Pre-Flight Expiration Verification**: Checks if the replay archive is still hosted on Valve's cluster servers before downloading.
- **📦 Multi-Format Auto-Decompression**: Transparently detects magic byte headers to decompress both **Zstandard (`zstd`)** and legacy **BZip2 (`bz2`)** archives into ready-to-watch `.dem` files.
- **🛡️ Cross-Platform Terminal Support**: Safe UTF-8 encoding handling and ANSI styling for Windows PowerShell, Command Prompt, and modern terminals.

## Installation

Ensure you have Python 3.11+ installed.

> **Note:** Modern Dota 2 replays use Zstandard (`zstd`) compression (even though Valve keeps the `.dem.bz2` filename). Python 3.14+ includes `compression.zstd` in the standard library; on Python 3.11–3.13, `requirements.txt` automatically installs the `zstandard` package.

```bash
pip install -r requirements.txt
```

## Usage

Simply run:

```bash
python dotacore.py
```

Type `q` or press `Ctrl+C` at any prompt to exit cleanly.

### Watch Mode & Auto-Accept Match

DotaCore stays single-run by default. Pass `--watch` to explicitly opt into the shared background monitoring loop (currently powering `--auto-accept-match`):

1. In Steam, open **Library → Dota 2 → Properties → General → Launch Options** and add `-condebug` so Dota 2 writes `game/dota/console.log`.
2. Start DotaCore in watch mode:

```bash
python dotacore.py --watch --auto-accept-match
```

Optional flags:
- `--restore-focus-on-match-accept`: return focus to the previous window after match accept is confirmed (skips with a warning if that window was closed).
- `--dry-run-auto-accept`: log intended focus/`Enter`/restore actions without changing focus or sending keys.
- `--dota-log-path <path>`: override the `console.log` path (useful for custom installs or offline log-file testing).

> **Note:** On Windows, auto-accept uses stdlib `ctypes` (no extra dependencies) and verifies Dota 2 is in the foreground before sending `Enter`. On Linux it uses `xdotool` (X11); on macOS it uses `osascript` (requires Accessibility permission).

## Running Tests

To run the full unit and integration test suite:

```bash
pip install -r requirements-dev.txt
pytest
```

## Disclaimer

This project is an independent open-source tool and is not affiliated with, authorized, maintained, sponsored, or endorsed by Valve Corporation. Dota and Dota 2 are registered trademarks of Valve Corporation.
