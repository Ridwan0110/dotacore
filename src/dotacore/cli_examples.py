"""Centralized, test-validated CLI usage examples for DotaCore.

Both `dotacore --help --examples` / `--examples` and `scripts/generate_cli_docs.py`
read from this module so examples stay in sync with the parser and work inside
installed wheels (where `docs/` is not bundled).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple


@dataclass(frozen=True)
class CLIExample:
    """Single CLI example command (without leading `dotacore `)."""

    args: str
    description: str = ""

    @property
    def full_command(self) -> str:
        return f"dotacore {self.args}" if self.args else "dotacore"


EXAMPLES_BY_COMMAND: Dict[str, Tuple[CLIExample, ...]] = {
    "": (
        CLIExample("match -m 9032315904", "Show match overview card"),
        CLIExample(
            "match -m 9032315904 --expanded-scoreboard",
            "Show match overview card with 10-player scoreboard",
        ),
        CLIExample(
            "match -m 9032315904 --download-replay",
            "Download and decompress replay into Dota 2's replays folder",
        ),
        CLIExample(
            "player -p 86745124 --limit 10 --offset 0",
            "List recent matches for a player profile with pagination",
        ),
        CLIExample(
            "dota auto-accept",
            "Monitor console.log and auto-accept found matches",
        ),
        CLIExample("dota launch", "Launch Dota 2 via Steam URI"),
        CLIExample("dota status", "Show local Dota 2 and Steam profile status"),
        CLIExample("daemon start --tasks auto-accept", "Start the windowless background daemon"),
    ),
    "daemon": (
        CLIExample(
            "daemon start --tasks auto-accept,failover-send",
            "Start background daemon running auto-accept and failover heartbeats",
        ),
        CLIExample("daemon status", "Show daemon PID, uptime, tasks, and autostart state"),
        CLIExample("daemon status --json", "Print daemon status as machine-readable JSON"),
        CLIExample("daemon logs --lines 100", "Show the last 100 lines of daemon.log"),
        CLIExample("daemon logs --follow", "Stream new daemon log lines until Ctrl+C"),
        CLIExample("daemon stop", "Gracefully stop the background daemon"),
        CLIExample("daemon stop --task archive", "Stop an ephemeral archive daemon"),
        CLIExample("daemon stop --all", "Stop primary and all ephemeral daemons"),
        CLIExample("daemon restart", "Restart the background daemon"),
        CLIExample(
            "daemon install",
            "Register daemon to start automatically at login (reads config.yaml)",
        ),
        CLIExample("daemon uninstall", "Remove login autostart registration"),
    ),
    "player": (
        CLIExample("player -p 86745124", "List 10 most recent matches for a player profile"),
        CLIExample(
            "player -p 86745124 --limit 10 --offset 10",
            "Paginate through older matches for a player profile",
        ),
        CLIExample(
            "profile -p https://www.opendota.com/players/86745124",
            "Look up player match history via URL using the profile alias",
        ),
    ),
    "match": (
        CLIExample("match -m 9032315904", "Show match overview card"),
        CLIExample(
            "match -m 9032315904 --expanded-scoreboard",
            "Show match overview card with 10-player scoreboard",
        ),
        CLIExample(
            "match -m 9032315904 --download-replay",
            "Download and decompress replay into Dota 2's replays folder",
        ),
        CLIExample(
            "match -m https://www.dotabuff.com/matches/9032315904 --expanded-scoreboard --download-replay",
            "Look up a match URL, show scoreboard, and download replay",
        ),
        CLIExample(
            "match -m 9032315904 --download-replay -o ./my_replays --keep-archive",
            "Save replay to a custom folder and keep the compressed archive",
        ),
    ),
    "archive": (
        CLIExample("archive -p 86745124", "Start background replay archiving for a profile"),
        CLIExample(
            "archive -p 86745124 --result win --lobby-type ranked --min-kda 3",
            "Archive only ranked wins with KDA >= 3",
        ),
        CLIExample(
            "archive -p 86745124 --archive-interval 6 --limit 15",
            "Scan the 15 most recent matches every 6 hours",
        ),
        CLIExample("archive list", "List all archived replays"),
        CLIExample("archive ls --profile 86745124", "List archived replays for one profile"),
        CLIExample("archive check --json", "Verify archived replays on disk as JSON"),
        CLIExample("archive repair", "Repair missing, empty, or untracked archive entries"),
        CLIExample("archive copy --match-id 9032315904", "Copy one archived replay into Dota 2"),
        CLIExample("archive copy --all", "Copy all archived replays into Dota 2"),
        CLIExample("archive delete --match-id 9032315904", "Delete one archived replay"),
        CLIExample("archive del --profile 86745124", "Delete all archived replays for one profile"),
        CLIExample("archive delete --all", "Delete all archived replays"),
    ),
    "credentials": (
        CLIExample("credentials set stratz_api_key", "Store Stratz API key securely"),
        CLIExample(
            "credentials set stratz_api_key --backend vault",
            "Store Stratz API key in the encrypted local vault",
        ),
        CLIExample("credentials status", "Show redacted credential status"),
        CLIExample("credentials status --json", "Show redacted credential status as JSON"),
        CLIExample("credentials delete stratz_api_key", "Delete stored Stratz API key"),
    ),
    "config": (
        CLIExample("config list", "List all configuration keys and effective values"),
        CLIExample("config get api.provider", "Show the active API provider setting"),
        CLIExample("config set api.provider stratz", "Switch default API provider to Stratz"),
        CLIExample("config unset api.provider", "Reset API provider back to its default"),
    ),
    "failover": (
        CLIExample("failover setup", "Run interactive failover setup wizard"),
        CLIExample("failover setup --role server", "Configure backup server settings interactively"),
        CLIExample(
            "failover server --bind 100.64.0.2 --port 8765 --timeout 15",
            "Start backup failover server listening on Tailscale IP",
        ),
        CLIExample(
            "failover server --bind 100.64.0.2 --dry-run",
            "Run failover server in dry-run mode without launching Dota 2",
        ),
        CLIExample(
            "failover send --target http://100.64.0.2:8765",
            "Send heartbeats from primary PC to backup server",
        ),
        CLIExample(
            "failover send --target http://100.64.0.2:8765 --ready-mode dota",
            "Mark backup ready whenever Dota 2 is running",
        ),
        CLIExample(
            "failover status --target http://100.64.0.2:8765",
            "Query current failover server status",
        ),
        CLIExample(
            "failover stand-down --target http://100.64.0.2:8765",
            "Cancel an active ready countdown on the backup server",
        ),
        CLIExample(
            "failover reset --target http://100.64.0.2:8765",
            "Clear a triggered failover latch back to idle",
        ),
    ),
    "dota launch": (
        CLIExample("dota launch", "Launch Dota 2 via Steam URI"),
        CLIExample("dota launch --launch-mode direct", "Launch Dota 2 executable directly"),
        CLIExample(
            'dota launch --launch-mode direct --dota-path "D:/SteamLibrary/steamapps/common/dota 2 beta"',
            "Launch Dota 2 directly from a custom install directory",
        ),
        CLIExample(
            'dota launch --dota-launch-options "-novid -condebug"',
            "Pass custom launch options to Dota 2",
        ),
        CLIExample("dota launch --steam-id 86745124", "Verify or switch Steam account before launching"),
    ),
    "dota status": (
        CLIExample("dota status", "Show local Dota 2 and Steam profile status"),
        CLIExample("dota status --json", "Print Dota 2 status as JSON"),
        CLIExample(
            'dota status --dota-path "D:/SteamLibrary/steamapps/common/dota 2 beta"',
            "Inspect a Dota 2 installation at a custom path",
        ),
    ),
    "dota auto-accept": (
        CLIExample("dota auto-accept", "Monitor console.log and auto-accept found matches"),
        CLIExample(
            "dota auto-accept --restore-focus",
            "Return focus to the previous window after match accept is confirmed",
        ),
        CLIExample(
            "dota accept --dry-run",
            "Preview auto-accept actions without changing focus or sending keys (alias: accept)",
        ),
        CLIExample(
            'dota auto-accept --dota-log-path "./console.log"',
            "Monitor a custom console.log path for offline testing",
        ),
    ),
}


def get_examples(command_key: str) -> Tuple[CLIExample, ...]:
    """Return curated CLI examples for a command path ('' for top-level)."""
    return EXAMPLES_BY_COMMAND.get(command_key, ())


def format_epilog(command_key: str) -> str | None:
    """Format a command's examples block for argparse epilog output."""
    examples = get_examples(command_key)
    if not examples:
        return None
    lines = ["Examples:"]
    for ex in examples:
        lines.append(f"  {ex.full_command}")
    return "\n".join(lines)


def format_examples_plain(command_key: str) -> list[str]:
    """Return plain command strings for a command path."""
    return [ex.full_command for ex in get_examples(command_key)]
