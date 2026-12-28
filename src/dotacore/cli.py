#!/usr/bin/env python3
"""
DotaCore - Application Launcher

A non-interactive CLI utility to look up match overview cards, 10-player
scoreboards, player match histories, and download/decompress Dota 2 match
replays directly from Valve CDN servers into the Dota 2 replays folder.
Supports plug-and-play frontends (CLI, future TUI/Web/GUI) and the shared
WatchEngine loop for continuous tasks such as `archive` and `dota auto-accept`.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import List, Optional

from dotacore.backend.config import (
    APP_VERSION,
    ARCHIVE_INTERVAL_HOURS_DEFAULT,
    ARCHIVE_MATCH_LIMIT_DEFAULT,
    DAEMON_LOCKABLE_TASKS,
    DAEMON_VALID_TASKS,
    FAILOVER_LAUNCH_MODES,
    FAILOVER_READY_MODES,
    SUPPORTED_API_PROVIDERS,
)
from dotacore.backend.game_finder import DotaGameFinder, normalize_steam_id
from dotacore.backend.service import DotaCoreService
from dotacore.cli_examples import format_epilog
from dotacore.frontend import TerminalUI, launch_ui, list_uis
from dotacore.frontend.cli.archives import ArchivesCLI
from dotacore.frontend.cli.config_cli import ConfigCLI, known_config_choices
from dotacore.frontend.cli.credentials import CredentialsCLI, known_credential_choices
from dotacore.frontend.cli.daemon import DaemonCLI, strip_daemon_flag
from dotacore.frontend.cli.failover import FailoverCLI
from dotacore.frontend.cli.watcher import MatchWatchRunner


def build_parser(*, include_examples: bool = False) -> argparse.ArgumentParser:
    """Create the top-level CLI argument parser.

    Examples are omitted from `--help` by default and attached only when
    `include_examples=True` (triggered by `--examples` or doc generation).
    """
    examples_parent = argparse.ArgumentParser(add_help=False)
    examples_parent.add_argument(
        "--examples",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Show usage examples alongside help output and exit (implies --help)",
    )

    parser = argparse.ArgumentParser(
        prog="dotacore",
        description="DotaCore",
        epilog=format_epilog("") if include_examples else None,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--examples",
        action="store_true",
        default=False,
        help="Show usage examples alongside help output and exit (implies --help)",
    )
    parser.add_argument(
        "--version",
        "-V",
        action="version",
        version=f"DotaCore {APP_VERSION}",
        help="Show program's version number and exit",
    )
    parser.add_argument(
        "--ui",
        choices=list_uis(),
        default=os.environ.get("DOTACORE_UI", "cli"),
        help="Frontend interface to launch (default: cli)",
    )

    subparsers = parser.add_subparsers(
        dest="command",
        title="subcommands",
        metavar="COMMAND",
    )

    match_parser = subparsers.add_parser(
        "match",
        parents=[examples_parent],
        help="Look up match details, scoreboards, and download replays",
        description=(
            "Fetch match overview cards, 10-player scoreboards, and download/decompress "
            "Dota 2 replay files from Valve CDN servers (reusing local archives when available)."
        ),
        epilog=format_epilog("match") if include_examples else None,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    match_parser.add_argument(
        "--provider",
        choices=SUPPORTED_API_PROVIDERS,
        default=None,
        help="One-shot API provider override (overrides DOTACORE_API_PROVIDER and config.yaml)",
    )
    match_parser.add_argument(
        "--dota-path",
        metavar="DIR",
        type=str,
        default=None,
        help="Explicit Dota 2 installation directory override at runtime",
    )
    match_lookup_group = match_parser.add_argument_group("match lookup & replays")
    match_lookup_group.add_argument(
        "--match-id",
        "--match",
        "-m",
        dest="match_id",
        metavar="ID_OR_URL",
        type=str,
        default=None,
        help="Match ID or URL (OpenDota, Dotabuff, Stratz) to look up (aliases: --match, -m)",
    )
    match_lookup_group.add_argument(
        "--expanded-scoreboard",
        "-e",
        action="store_true",
        help="Show the detailed 10-player scoreboard alongside the match card (requires --match-id)",
    )
    match_lookup_group.add_argument(
        "--download-replay",
        action="store_true",
        help="Download, decompress, and save replay to Dota 2's replays folder (requires --match-id)",
    )
    match_lookup_group.add_argument(
        "--output-dir",
        "-o",
        metavar="DIR",
        type=str,
        default=None,
        help="Save replay to a custom directory instead of Dota 2's replays folder (requires --download-replay)",
    )
    match_lookup_group.add_argument(
        "--keep-archive",
        action="store_true",
        help="Keep the compressed archive file alongside the decompressed .dem (requires --download-replay)",
    )
    match_lookup_group.add_argument(
        "--no-decompress",
        action="store_true",
        help="Save the raw compressed archive without decompressing to .dem (requires --download-replay)",
    )
    match_lookup_group.add_argument(
        "--no-parse",
        action="store_true",
        help="Do not request/wait for an OpenDota parse job if replay info is missing (requires --download-replay)",
    )
    match_lookup_group.add_argument(
        "--force",
        "-f",
        action="store_true",
        help="Overwrite an existing replay file instead of skipping download (requires --download-replay)",
    )

    player_parser = subparsers.add_parser(
        "player",
        aliases=["profile"],
        parents=[examples_parent],
        help="Look up player profile recent match history",
        description=(
            "List recent matches for a player profile (Account ID, Steam64 ID, or URL) "
            "with pagination support."
        ),
        epilog=format_epilog("player") if include_examples else None,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    player_parser.add_argument(
        "--provider",
        choices=SUPPORTED_API_PROVIDERS,
        default=None,
        help="One-shot API provider override (overrides DOTACORE_API_PROVIDER and config.yaml)",
    )
    player_history_group = player_parser.add_argument_group("player profile history")
    player_history_group.add_argument(
        "--profile",
        "-p",
        dest="profile_id",
        metavar="ID_OR_URL",
        type=str,
        default=None,
        help="Player Profile ID, Steam64 ID, or URL to list recent matches (alias: -p)",
    )
    player_history_group.add_argument(
        "--limit",
        metavar="N",
        type=int,
        default=None,
        help="Number of recent matches to show for --profile (default: 10)",
    )
    player_history_group.add_argument(
        "--offset",
        metavar="N",
        type=int,
        default=None,
        help="Number of recent matches to skip for --profile pagination (default: 0)",
    )

    archive_dir_parent = argparse.ArgumentParser(add_help=False)
    archive_dir_parent.add_argument(
        "--archive-dir",
        metavar="DIR",
        type=str,
        default=argparse.SUPPRESS,
        help="Root directory for archived replays and downloads.json (default: ~/.dotacore/replays)",
    )
    archive_dir_parent.add_argument(
        "--provider",
        choices=SUPPORTED_API_PROVIDERS,
        default=argparse.SUPPRESS,
        help="One-shot API provider override for this archive command",
    )

    archive_parser = subparsers.add_parser(
        "archive",
        aliases=["archives", "replay", "replays"],
        parents=[archive_dir_parent, examples_parent],
        help="Archive profile replays or manage locally archived replays",
        description=(
            "Start continuous background replay archiving with `-p <id>`, "
            "or manage locally archived replays via list/check/repair/copy/delete."
        ),
        epilog=format_epilog("archive") if include_examples else None,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    archive_watch_group = archive_parser.add_argument_group("archiving mode")
    archive_watch_group.add_argument(
        "--profile",
        "-p",
        dest="profile_id",
        metavar="ID_OR_URL",
        type=str,
        default=None,
        help="Player Profile ID, Steam64 ID, or URL to monitor and archive",
    )
    archive_watch_group.add_argument(
        "--archive-interval",
        metavar="HOURS",
        type=float,
        default=None,
        help=f"Hours between archive checks (default: {ARCHIVE_INTERVAL_HOURS_DEFAULT:g}; requires --profile)",
    )
    archive_watch_group.add_argument(
        "--limit",
        metavar="N",
        type=int,
        default=None,
        help=f"Number of recent matches to scan per cycle (default: {ARCHIVE_MATCH_LIMIT_DEFAULT}; requires --profile)",
    )
    archive_watch_group.add_argument(
        "--no-parse",
        action="store_true",
        help="Do not request/wait for an OpenDota parse job if replay info is missing (requires --profile)",
    )
    archive_watch_group.add_argument(
        "--daemon",
        "-d",
        action="store_true",
        help="Run archiving in an isolated background daemon process (global archive lock)",
    )

    archive_filter_group = archive_parser.add_argument_group(
        "archiving filters (session only; require --profile)"
    )
    archive_filter_group.add_argument(
        "--result",
        choices=("win", "loss"),
        default=None,
        help="Only archive matches with this result for the monitored profile",
    )
    archive_filter_group.add_argument(
        "--lobby-type",
        dest="lobby_types",
        action="append",
        metavar="TYPE",
        default=None,
        help="Only archive matches in this lobby type (name or ID; repeatable, e.g. ranked, normal, 7)",
    )
    archive_filter_group.add_argument(
        "--game-mode",
        dest="game_modes",
        action="append",
        metavar="MODE",
        default=None,
        help="Only archive matches in this game mode (name or ID; repeatable, e.g. turbo, 'Ranked All Pick', 22)",
    )
    archive_filter_group.add_argument(
        "--exclude-game-mode",
        dest="exclude_game_modes",
        action="append",
        metavar="MODE",
        default=None,
        help="Skip matches in this game mode (name or ID; repeatable, e.g. turbo)",
    )
    archive_filter_group.add_argument(
        "--hero",
        dest="heroes",
        action="append",
        metavar="HERO",
        default=None,
        help="Only archive matches played on this hero (name or ID; repeatable, e.g. 'Anti-Mage', axe, 1)",
    )
    archive_filter_group.add_argument(
        "--min-duration",
        metavar="MIN",
        type=float,
        default=None,
        help="Only archive matches lasting at least this many minutes",
    )
    archive_filter_group.add_argument(
        "--max-duration",
        metavar="MIN",
        type=float,
        default=None,
        help="Only archive matches lasting at most this many minutes",
    )
    archive_filter_group.add_argument(
        "--min-kills",
        metavar="N",
        type=int,
        default=None,
        help="Only archive matches where the player has at least N kills",
    )
    archive_filter_group.add_argument(
        "--max-deaths",
        metavar="N",
        type=int,
        default=None,
        help="Only archive matches where the player has at most N deaths",
    )
    archive_filter_group.add_argument(
        "--min-assists",
        metavar="N",
        type=int,
        default=None,
        help="Only archive matches where the player has at least N assists",
    )
    archive_filter_group.add_argument(
        "--min-kda",
        metavar="RATIO",
        type=float,
        default=None,
        help="Only archive matches with KDA ratio ((kills + assists) / max(1, deaths)) >= RATIO",
    )
    archive_filter_group.add_argument(
        "--side",
        choices=("radiant", "dire"),
        default=None,
        help="Only archive matches played on the specified side",
    )
    archive_filter_group.add_argument(
        "--exclude-abandons",
        action="store_true",
        help="Skip matches where the monitored player has leaver_status > 0 (disconnect/abandon)",
    )
    archive_filter_group.add_argument(
        "--party-mode",
        choices=("solo", "party"),
        default=None,
        help="Only archive solo queue (party_size=1) or party queue (party_size>=2) matches",
    )
    archive_filter_group.add_argument(
        "--max-score-diff",
        metavar="N",
        type=int,
        default=None,
        help="Only archive close matches where |radiant_score - dire_score| <= N",
    )
    archive_filter_group.add_argument(
        "--min-gpm",
        metavar="N",
        type=int,
        default=None,
        help="Only archive matches where the player achieved at least N GPM",
    )
    archive_filter_group.add_argument(
        "--min-xpm",
        metavar="N",
        type=int,
        default=None,
        help="Only archive matches where the player achieved at least N XPM",
    )
    archive_filter_group.add_argument(
        "--min-net-worth",
        metavar="N",
        type=int,
        default=None,
        help="Only archive matches where the player ended with at least N net worth",
    )
    archive_filter_group.add_argument(
        "--min-last-hits",
        metavar="N",
        type=int,
        default=None,
        help="Only archive matches where the player achieved at least N last hits",
    )
    archive_filter_group.add_argument(
        "--patch",
        metavar="VER",
        type=str,
        default=None,
        help="Only archive matches played on this Dota 2 patch (e.g. 7.41)",
    )
    archive_filter_group.add_argument(
        "--max-age-days",
        metavar="DAYS",
        type=float,
        default=None,
        help="Only archive matches played within the last DAYS days",
    )
    archive_filter_group.add_argument(
        "--since",
        metavar="YYYY-MM-DD",
        type=str,
        default=None,
        help="Only archive matches played on or after this UTC date (YYYY-MM-DD)",
    )

    archive_subparsers = archive_parser.add_subparsers(
        dest="archive_command",
        title="archive commands",
        metavar="ACTION",
    )

    list_parser = archive_subparsers.add_parser(
        "list",
        aliases=["ls"],
        parents=[archive_dir_parent],
        help="List all archived replays and their metadata",
        description="List archived replays stored in downloads.json.",
    )
    list_parser.add_argument(
        "--profile",
        "-p",
        dest="profile_id",
        metavar="ID_OR_URL",
        type=str,
        default=argparse.SUPPRESS,
        help="Filter archived replays by player Profile ID, Steam64 ID, or URL",
    )
    list_parser.add_argument(
        "--json",
        action="store_true",
        help="Print output as machine-readable JSON",
    )

    check_parser = archive_subparsers.add_parser(
        "check",
        parents=[archive_dir_parent],
        help="Verify archived replays against files on disk",
        description="Check whether every recorded replay still exists and is intact on disk.",
    )
    check_parser.add_argument(
        "--json",
        action="store_true",
        help="Print output as machine-readable JSON",
    )

    repair_parser = archive_subparsers.add_parser(
        "repair",
        parents=[archive_dir_parent],
        help="Repair missing, empty, mismatched, or untracked archive entries",
        description="Run integrity check internally and attempt to fix detected archive issues.",
    )
    repair_parser.add_argument(
        "--no-parse",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Do not request/wait for an OpenDota parse job when re-downloading missing replays",
    )
    repair_parser.add_argument(
        "--json",
        action="store_true",
        help="Print output as machine-readable JSON",
    )

    copy_parser = archive_subparsers.add_parser(
        "copy",
        aliases=["cp"],
        parents=[archive_dir_parent],
        help="Copy archived replay(s) into Dota 2's replays folder",
        description="Copy or decompress one or all archived replays without modifying the archive store.",
    )
    copy_target_group = copy_parser.add_mutually_exclusive_group(required=True)
    copy_target_group.add_argument(
        "--match-id",
        "--match",
        "-m",
        dest="match_id",
        metavar="ID_OR_URL",
        type=str,
        default=None,
        help="Match ID or URL of the archived replay to copy",
    )
    copy_target_group.add_argument(
        "--all",
        dest="copy_all",
        action="store_true",
        help="Copy all archived replays to the target directory",
    )
    copy_parser.add_argument(
        "--dota-path",
        metavar="DIR",
        type=str,
        default=None,
        help="Explicit Dota 2 installation directory override",
    )
    copy_parser.add_argument(
        "--output-dir",
        "-o",
        metavar="DIR",
        type=str,
        default=None,
        help="Copy replay(s) to a custom directory instead of Dota 2's replays folder",
    )
    copy_parser.add_argument(
        "--no-decompress",
        action="store_true",
        help="Copy compressed archive files as-is without decompressing to .dem",
    )
    copy_parser.add_argument(
        "--force",
        "-f",
        action="store_true",
        help="Overwrite existing replay files in the destination folder",
    )

    delete_parser = archive_subparsers.add_parser(
        "delete",
        aliases=["del"],
        parents=[archive_dir_parent],
        help="Delete archived replay(s) from disk and downloads.json",
        description="Delete one match, one profile's matches, or all archived replays and prune empty folders.",
    )
    delete_target_group = delete_parser.add_mutually_exclusive_group(required=True)
    delete_target_group.add_argument(
        "--match-id",
        "--match",
        "-m",
        dest="match_id",
        metavar="ID_OR_URL",
        type=str,
        default=None,
        help="Match ID or URL of the archived replay to delete",
    )
    delete_target_group.add_argument(
        "--profile",
        "-p",
        dest="profile_id",
        metavar="ID_OR_URL",
        type=str,
        default=argparse.SUPPRESS,
        help="Delete all archived replays for this player Profile ID, Steam64 ID, or URL",
    )
    delete_target_group.add_argument(
        "--all",
        dest="delete_all",
        action="store_true",
        help="Delete all archived replays tracked in downloads.json",
    )
    delete_parser.add_argument(
        "--json",
        action="store_true",
        help="Print output as machine-readable JSON",
    )

    vault_path_parent = argparse.ArgumentParser(add_help=False)
    vault_path_parent.add_argument(
        "--vault-path",
        metavar="PATH",
        type=str,
        default=argparse.SUPPRESS,
        help="Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json)",
    )

    credentials_parser = subparsers.add_parser(
        "credentials",
        aliases=["cred", "creds", "auth"],
        parents=[vault_path_parent, examples_parent],
        help="Manage API keys securely (OS keyring or encrypted local vault)",
        description=(
            "Securely store, inspect, and delete API keys such as stratz_api_key "
            "and opendota_api_key using the OS keyring or an scrypt+Fernet encrypted vault."
        ),
        epilog=format_epilog("credentials") if include_examples else None,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    credentials_subparsers = credentials_parser.add_subparsers(
        dest="credentials_command",
        title="credential commands",
        metavar="ACTION",
    )

    cred_choices = known_credential_choices()

    cred_set_parser = credentials_subparsers.add_parser(
        "set",
        parents=[vault_path_parent],
        help="Securely store a credential value (prompts with hidden input or reads --from-stdin)",
        description="Save a secret credential without exposing it on the command line or shell history.",
    )
    cred_set_parser.add_argument(
        "key",
        choices=cred_choices,
        metavar="KEY",
        help=f"Credential key to store ({', '.join(cred_choices)})",
    )
    cred_set_parser.add_argument(
        "--backend",
        choices=("auto", "keyring", "vault"),
        default="auto",
        help="Storage backend: auto (OS keyring, else encrypted vault), keyring, or vault (default: auto)",
    )
    cred_set_parser.add_argument(
        "--from-stdin",
        action="store_true",
        help="Read the secret value from standard input instead of prompting interactively",
    )

    cred_status_parser = credentials_subparsers.add_parser(
        "status",
        parents=[vault_path_parent],
        help="Show redacted configuration status for known credentials and storage backends",
        description="Display whether each credential is configured, its active source, and safe storage diagnostics.",
    )
    cred_status_parser.add_argument(
        "--json",
        action="store_true",
        help="Print output as machine-readable JSON (never includes raw secrets)",
    )

    cred_delete_parser = credentials_subparsers.add_parser(
        "delete",
        aliases=["del", "rm"],
        parents=[vault_path_parent],
        help="Delete a stored credential from OS keyring and/or encrypted vault",
        description="Remove a stored credential entry without affecting shell environment variables.",
    )
    cred_delete_parser.add_argument(
        "key",
        choices=cred_choices,
        metavar="KEY",
        help=f"Credential key to delete ({', '.join(cred_choices)})",
    )
    cred_delete_parser.add_argument(
        "--backend",
        choices=("all", "keyring", "vault"),
        default="all",
        help="Backend to delete from: all, keyring, or vault (default: all)",
    )

    config_path_parent = argparse.ArgumentParser(add_help=False)
    config_path_parent.add_argument(
        "--config-path",
        metavar="PATH",
        type=str,
        default=argparse.SUPPRESS,
        help="Override path to the user config file (default: ~/.dotacore/config.yaml)",
    )

    config_parser = subparsers.add_parser(
        "config",
        aliases=["cfg"],
        parents=[config_path_parent, examples_parent],
        help="View or update persistent DotaCore settings (e.g. api.provider)",
        description=(
            "Manage persistent non-secret DotaCore configuration stored in "
            "~/.dotacore/config.yaml (powered by redu_config_manager)."
        ),
        epilog=format_epilog("config") if include_examples else None,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    config_subparsers = config_parser.add_subparsers(
        dest="config_command",
        title="config commands",
        metavar="ACTION",
    )
    cfg_choices = known_config_choices()

    cfg_get_parser = config_subparsers.add_parser(
        "get",
        parents=[config_path_parent],
        help="Read the effective value of a configuration key",
        description="Display the effective value and active source (env, config, or default).",
    )
    cfg_get_parser.add_argument(
        "key",
        choices=cfg_choices,
        metavar="KEY",
        help=f"Configuration key ({', '.join(cfg_choices)})",
    )
    cfg_get_parser.add_argument(
        "--json",
        action="store_true",
        help="Print output as machine-readable JSON",
    )

    cfg_set_parser = config_subparsers.add_parser(
        "set",
        parents=[config_path_parent],
        help="Validate and persist a configuration key value",
        description="Save a setting in ~/.dotacore/config.yaml (or --config-path).",
    )
    cfg_set_parser.add_argument(
        "key",
        choices=cfg_choices,
        metavar="KEY",
        help=f"Configuration key ({', '.join(cfg_choices)})",
    )
    cfg_set_parser.add_argument(
        "value",
        metavar="VALUE",
        help="Value to assign to the configuration key",
    )

    cfg_unset_parser = config_subparsers.add_parser(
        "unset",
        aliases=["reset", "delete"],
        parents=[config_path_parent],
        help="Remove a saved setting so it reverts to its built-in default",
        description="Delete a key from ~/.dotacore/config.yaml without changing env vars.",
    )
    cfg_unset_parser.add_argument(
        "key",
        choices=cfg_choices,
        metavar="KEY",
        help=f"Configuration key ({', '.join(cfg_choices)})",
    )

    cfg_list_parser = config_subparsers.add_parser(
        "list",
        aliases=["ls"],
        parents=[config_path_parent],
        help="List all known configuration keys and their effective values",
        description="Show effective values, defaults, active source, and env var overrides.",
    )
    cfg_list_parser.add_argument(
        "--json",
        action="store_true",
        help="Print output as machine-readable JSON",
    )

    failover_common_parent = argparse.ArgumentParser(add_help=False)
    failover_common_parent.add_argument(
        "--config-path",
        metavar="PATH",
        type=str,
        default=argparse.SUPPRESS,
        help="Override path to the user config file (default: ~/.dotacore/config.yaml)",
    )
    failover_common_parent.add_argument(
        "--vault-path",
        metavar="PATH",
        type=str,
        default=argparse.SUPPRESS,
        help="Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json)",
    )

    failover_parser = subparsers.add_parser(
        "failover",
        parents=[failover_common_parent, examples_parent],
        help="Automatic outage failover between primary PC and backup machine",
        description=(
            "Connect a primary gaming PC to an always-on backup Windows machine over "
            "Tailscale/LAN so Dota 2 launches automatically after an unexpected shutdown."
        ),
        epilog=format_epilog("failover") if include_examples else None,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    failover_subparsers = failover_parser.add_subparsers(
        dest="failover_command",
        title="failover commands",
        metavar="ACTION",
    )

    fo_server_parser = failover_subparsers.add_parser(
        "server",
        aliases=["standby", "listen"],
        parents=[failover_common_parent],
        help="Run the backup server that launches Dota 2 on missed heartbeats",
        description="Start the authenticated HTTP dead-man switch listener on the backup machine.",
    )
    fo_server_parser.add_argument(
        "--bind",
        dest="bind_host",
        metavar="IP",
        type=str,
        default=None,
        help="IP address to bind (overrides failover.bind_host; default: 127.0.0.1)",
    )
    fo_server_parser.add_argument(
        "--port",
        metavar="PORT",
        type=int,
        default=None,
        help="TCP port to listen on (overrides failover.port; default: 8765)",
    )
    fo_server_parser.add_argument(
        "--timeout",
        dest="timeout_seconds",
        metavar="SEC",
        type=float,
        default=None,
        help="Seconds without heartbeat while ready before triggering launch (default: 15)",
    )
    fo_server_parser.add_argument(
        "--launch-mode",
        choices=FAILOVER_LAUNCH_MODES,
        default=None,
        help="How to launch Dota 2 on trigger (overrides failover.launch_mode; default: steam_uri)",
    )
    fo_server_parser.add_argument(
        "--steam-id",
        metavar="ID",
        type=str,
        default=None,
        help="Expected Steam ID (32-bit account ID or 64-bit SteamID64; overrides failover.steam_id)",
    )
    fo_server_parser.add_argument(
        "--discord-webhook",
        metavar="URL",
        type=str,
        default=None,
        help="One-shot Discord webhook URL override (persistent value is stored via credentials set discord_webhook)",
    )
    fo_server_parser.add_argument(
        "--dota-path",
        metavar="DIR",
        type=str,
        default=None,
        help="Explicit Dota 2 installation directory override for --launch-mode direct",
    )
    fo_server_parser.add_argument(
        "--dota-launch-options",
        metavar="OPTS",
        type=str,
        default=None,
        help="Raw Dota 2 launch options string passed on failover launch (quote it, e.g. \"-novid -condebug\")",
    )
    fo_server_parser.add_argument(
        "--skip-auto-switch",
        action="store_true",
        help="Do not auto-switch mismatched Steam accounts at server startup (only report readiness)",
    )
    fo_server_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Log and notify on trigger without actually launching Dota 2",
    )
    fo_server_parser.add_argument(
        "--daemon",
        "-d",
        action="store_true",
        help="Run the failover server in an isolated background daemon process",
    )

    fo_send_parser = failover_subparsers.add_parser(
        "send",
        aliases=["heartbeat"],
        parents=[failover_common_parent],
        help="Send HMAC-signed heartbeats from the primary PC while gaming",
        description="Monitor local Dota 2 state and send heartbeats; sends stand-down on clean exit.",
    )
    fo_send_parser.add_argument(
        "--target",
        dest="target_url",
        metavar="URL",
        type=str,
        default=None,
        help="Backup failover server URL (overrides failover.target_url, e.g. http://100.x.y.z:8765)",
    )
    fo_send_parser.add_argument(
        "--interval",
        dest="interval_seconds",
        metavar="SEC",
        type=float,
        default=None,
        help="Seconds between heartbeats (overrides failover.interval_seconds; default: 2)",
    )
    fo_send_parser.add_argument(
        "--ready-mode",
        choices=FAILOVER_READY_MODES,
        default=None,
        help="Condition to mark backup ready (overrides failover.ready_mode; default: match)",
    )
    fo_send_parser.add_argument(
        "--sender-id",
        metavar="NAME",
        type=str,
        default=None,
        help="Identifier reported to the backup server (default: hostname)",
    )
    fo_send_parser.add_argument(
        "--dota-log-path",
        metavar="PATH",
        type=str,
        default=None,
        help="Custom path to Dota 2 game/dota/console.log for --ready-mode match",
    )
    fo_send_parser.add_argument(
        "--daemon",
        "-d",
        action="store_true",
        help="Run the failover sender in an isolated background daemon process",
    )

    fo_status_parser = failover_subparsers.add_parser(
        "status",
        parents=[failover_common_parent],
        help="Query current state of the backup failover server",
        description="Fetch the sanitized failover server status snapshot via HMAC-authenticated GET /api/v1/status.",
    )
    fo_status_parser.add_argument(
        "--target",
        dest="target_url",
        metavar="URL",
        type=str,
        default=None,
        help="Backup failover server URL (overrides failover.target_url)",
    )
    fo_status_parser.add_argument(
        "--json",
        action="store_true",
        help="Print output as machine-readable JSON",
    )

    fo_stand_down_parser = failover_subparsers.add_parser(
        "stand-down",
        parents=[failover_common_parent],
        help="Cancel an active ready countdown on the backup server",
        description="Send an authenticated stand-down request so the backup returns to idle.",
    )
    fo_stand_down_parser.add_argument(
        "--target",
        dest="target_url",
        metavar="URL",
        type=str,
        default=None,
        help="Backup failover server URL (overrides failover.target_url)",
    )
    fo_stand_down_parser.add_argument(
        "--reason",
        metavar="TEXT",
        type=str,
        default="manual_cli",
        help="Stand-down reason recorded by the backup server (default: manual_cli)",
    )
    fo_stand_down_parser.add_argument(
        "--sender-id",
        metavar="NAME",
        type=str,
        default=None,
        help="Identifier reported to the backup server (default: hostname)",
    )

    fo_reset_parser = failover_subparsers.add_parser(
        "reset",
        parents=[failover_common_parent],
        help="Clear a triggered latch on the backup server back to idle",
        description="Send an authenticated reset request so the backup can become ready again.",
    )
    fo_reset_parser.add_argument(
        "--target",
        dest="target_url",
        metavar="URL",
        type=str,
        default=None,
        help="Backup failover server URL (overrides failover.target_url)",
    )
    fo_reset_parser.add_argument(
        "--reason",
        metavar="TEXT",
        type=str,
        default="manual_reset",
        help="Reset reason recorded by the backup server (default: manual_reset)",
    )
    fo_reset_parser.add_argument(
        "--sender-id",
        metavar="NAME",
        type=str,
        default=None,
        help="Identifier reported to the backup server (default: hostname)",
    )

    fo_setup_parser = failover_subparsers.add_parser(
        "setup",
        aliases=["init", "configure"],
        parents=[failover_common_parent],
        help="Interactively configure failover settings and secrets",
        description=(
            "Guided macro that writes persistent failover settings to ~/.dotacore/config.yaml "
            "and stores failover_token / discord_webhook securely via CredentialManager. "
            "Leave any prompt empty to skip it."
        ),
    )
    fo_setup_parser.add_argument(
        "--role",
        choices=("server", "send", "both"),
        default=None,
        help="Which side of failover to configure (prompts if omitted)",
    )
    fo_setup_parser.add_argument(
        "--backend",
        choices=("auto", "keyring", "vault"),
        default="auto",
        help="Secret storage backend for failover_token and discord_webhook (default: auto)",
    )

    dota_parser = subparsers.add_parser(
        "dota",
        aliases=["game"],
        help="Dota 2 client utilities (launch, status, auto-accept)",
        description="Manage and inspect the local Dota 2 client.",
    )
    dota_subparsers = dota_parser.add_subparsers(
        dest="dota_command",
        title="dota commands",
        metavar="ACTION",
    )

    dota_launch_parser = dota_subparsers.add_parser(
        "launch",
        parents=[examples_parent],
        help="Launch the Dota 2 client directly or via Steam URI",
        description=(
            "Launch Dota 2 safely after checking display availability (Linux/Docker), "
            "executable existence, and OS permissions (for --launch-mode direct), "
            "or delegate launching to Steam via a steam:// URI."
        ),
        epilog=format_epilog("dota launch") if include_examples else None,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    dota_launch_parser.add_argument(
        "--launch-mode",
        choices=FAILOVER_LAUNCH_MODES,
        default="steam_uri",
        help="How to launch Dota 2: Steam URI or direct executable (default: steam_uri)",
    )
    dota_launch_parser.add_argument(
        "--dota-path",
        metavar="DIR",
        type=str,
        default=None,
        help="Explicit Dota 2 installation directory override (for --launch-mode direct)",
    )
    dota_launch_parser.add_argument(
        "--dota-launch-options",
        metavar="OPTS",
        type=str,
        default=None,
        help="Raw Dota 2 launch options string passed to the game (quote it, e.g. \"-novid -condebug\"; outer whitespace is trimmed)",
    )
    dota_launch_parser.add_argument(
        "--steam-id",
        metavar="ID",
        type=str,
        default=None,
        help="Expected Steam ID (32-bit account ID or 64-bit SteamID64) to verify or switch to before launching",
    )

    dota_status_parser = dota_subparsers.add_parser(
        "status",
        parents=[examples_parent],
        help="Show local Dota 2 status, size on disk, version, and Steam profile",
        description=(
            "Inspect local Dota 2 running state, install path, actual on-disk size, "
            "version/build metadata, and the currently logged-in (or last logged-in) Steam profile."
        ),
        epilog=format_epilog("dota status") if include_examples else None,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    dota_status_parser.add_argument(
        "--dota-path",
        metavar="DIR",
        type=str,
        default=None,
        help="Explicit Dota 2 installation directory override",
    )
    dota_status_parser.add_argument(
        "--json",
        action="store_true",
        help="Print output as machine-readable JSON",
    )

    dota_auto_accept_parser = dota_subparsers.add_parser(
        "auto-accept",
        aliases=["accept"],
        parents=[examples_parent],
        help="Monitor Dota 2 console.log and auto-accept found matches",
        description=(
            "Tail Dota 2's game/dota/console.log (requires -condebug) and automatically "
            "focus Dota 2 and press Enter when a match is found. Runs continuously."
        ),
        epilog=format_epilog("dota auto-accept") if include_examples else None,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    dota_auto_accept_parser.add_argument(
        "--restore-focus",
        action="store_true",
        help="Restore focus to the previous window after match accept is confirmed",
    )
    dota_auto_accept_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Log intended focus/Enter/restore actions without touching window focus or input",
    )
    dota_auto_accept_parser.add_argument(
        "--dota-log-path",
        metavar="PATH",
        type=str,
        default=None,
        help="Custom path to Dota 2 game/dota/console.log (useful for custom installs or offline testing)",
    )
    dota_auto_accept_parser.add_argument(
        "--dota-path",
        metavar="DIR",
        type=str,
        default=None,
        help="Explicit Dota 2 installation directory override",
    )
    dota_auto_accept_parser.add_argument(
        "--daemon",
        "-d",
        action="store_true",
        help="Run auto-accept in an isolated background daemon process",
    )

    daemon_common_parent = argparse.ArgumentParser(add_help=False)
    daemon_common_parent.add_argument(
        "--config-path",
        metavar="PATH",
        type=str,
        default=argparse.SUPPRESS,
        help="Override path to the user config file (default: ~/.dotacore/config.yaml)",
    )
    daemon_common_parent.add_argument(
        "--vault-path",
        metavar="PATH",
        type=str,
        default=argparse.SUPPRESS,
        help="Override path to the encrypted credentials vault (default: ~/.dotacore/credentials.enc.json)",
    )

    daemon_task_parent = argparse.ArgumentParser(add_help=False)
    daemon_task_parent.add_argument(
        "--tasks",
        metavar="LIST",
        type=str,
        default=None,
        help=f"Comma-separated tasks to run (overrides daemon.tasks; choices: {', '.join(DAEMON_VALID_TASKS)})",
    )
    daemon_task_parent.add_argument(
        "--dota-path",
        metavar="DIR",
        type=str,
        default=None,
        help="Explicit Dota 2 installation directory override",
    )
    daemon_task_parent.add_argument(
        "--dota-log-path",
        metavar="PATH",
        type=str,
        default=None,
        help="Custom path to Dota 2 game/dota/console.log",
    )
    daemon_restore_group = daemon_task_parent.add_mutually_exclusive_group()
    daemon_restore_group.add_argument(
        "--restore-focus",
        dest="restore_focus",
        action="store_true",
        default=None,
        help="Restore previous window focus after auto-accept confirms a match",
    )
    daemon_restore_group.add_argument(
        "--no-restore-focus",
        dest="restore_focus",
        action="store_false",
        default=None,
        help="Disable restoring previous window focus after auto-accept",
    )

    daemon_parser = subparsers.add_parser(
        "daemon",
        aliases=["agent"],
        parents=[daemon_common_parent, examples_parent],
        help="Run background tasks (auto-accept, failover) without keeping a terminal open",
        description=(
            "Manage DotaCore's windowless user-session background daemon. "
            "Runs in the logged-in desktop session (never Session 0) so desktop "
            "features like auto-accept and Steam launch keep working seamlessly."
        ),
        epilog=format_epilog("daemon") if include_examples else None,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    daemon_subparsers = daemon_parser.add_subparsers(
        dest="daemon_command",
        title="daemon commands",
        metavar="ACTION",
    )

    daemon_subparsers.add_parser(
        "start",
        parents=[daemon_common_parent, daemon_task_parent],
        help="Start the windowless background daemon",
        description="Launch the detached daemon worker running configured or specified tasks.",
    )
    daemon_stop_parser = daemon_subparsers.add_parser(
        "stop",
        parents=[daemon_common_parent],
        help="Gracefully stop the running background daemon (or an ephemeral task)",
        description="Request clean shutdown so failover senders emit stand-down before exiting.",
    )
    daemon_stop_target = daemon_stop_parser.add_mutually_exclusive_group()
    daemon_stop_target.add_argument(
        "--task",
        choices=DAEMON_LOCKABLE_TASKS,
        default=None,
        help="Stop a specific ephemeral daemon task instead of the primary daemon",
    )
    daemon_stop_target.add_argument(
        "--all",
        dest="stop_all",
        action="store_true",
        help="Stop the primary daemon and all running ephemeral daemons",
    )
    daemon_subparsers.add_parser(
        "restart",
        parents=[daemon_common_parent, daemon_task_parent],
        help="Restart the background daemon",
        description="Gracefully stop the daemon (if running) and start it again.",
    )
    daemon_status_parser = daemon_subparsers.add_parser(
        "status",
        parents=[daemon_common_parent],
        help="Show daemon running state, PID, active tasks, and autostart status",
        description="Inspect the local user-session daemon status snapshot, ephemeral tasks, and OS login autostart.",
    )
    daemon_status_parser.add_argument(
        "--json",
        action="store_true",
        help="Print output as machine-readable JSON",
    )
    daemon_logs_parser = daemon_subparsers.add_parser(
        "logs",
        parents=[daemon_common_parent],
        help="View or follow daemon logs (~/.dotacore/logs/daemon.log)",
        description="Print the last N lines of the rotating primary or ephemeral daemon log file.",
    )
    daemon_logs_parser.add_argument(
        "--task",
        choices=DAEMON_LOCKABLE_TASKS,
        default=None,
        help="View logs for a specific ephemeral daemon task instead of the primary daemon",
    )
    daemon_logs_parser.add_argument(
        "--lines",
        "-n",
        metavar="N",
        type=int,
        default=50,
        help="Number of trailing log lines to print (default: 50)",
    )
    daemon_logs_parser.add_argument(
        "--follow",
        "-f",
        action="store_true",
        help="Keep streaming new log lines until Ctrl+C",
    )
    daemon_subparsers.add_parser(
        "install",
        parents=[daemon_common_parent],
        help="Register the daemon to start automatically at user login (always reads config.yaml)",
        description=(
            "Install user-session autostart (Windows Task Scheduler InteractiveToken, "
            "Linux systemd --user unit, or macOS launchd LaunchAgent). "
            "Always reads daemon.tasks and settings dynamically from config.yaml at login."
        ),
    )
    daemon_subparsers.add_parser(
        "uninstall",
        parents=[daemon_common_parent],
        help="Remove login autostart registration for the daemon",
        description="Unregister the OS login autostart entry for DotaCore's daemon.",
    )
    daemon_subparsers.add_parser(
        "_run",
        parents=[daemon_common_parent, daemon_task_parent],
        description="Internal foreground worker loop for the detached daemon process.",
    )
    daemon_eph_parser = daemon_subparsers.add_parser(
        "_run_ephemeral",
        description="Internal foreground host for an isolated ephemeral -d daemon command.",
    )
    daemon_eph_parser.add_argument("--task", required=True, choices=DAEMON_LOCKABLE_TASKS)
    daemon_eph_parser.add_argument("forwarded_argv", nargs=argparse.REMAINDER)
    # Hide internal worker entrypoints from `dotacore daemon --help`.
    daemon_subparsers._choices_actions = [
        act
        for act in daemon_subparsers._choices_actions
        if act.dest not in ("_run", "_run_ephemeral")
    ]

    return parser


def _validate_match_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Validate flag combinations for `dotacore match` and fail fast with exit code 2."""
    if args.expanded_scoreboard and args.match_id is None:
        parser.error("--expanded-scoreboard requires --match-id.")
    if args.download_replay and args.match_id is None:
        parser.error("--download-replay requires --match-id.")

    download_only_flags = (
        ("--output-dir", args.output_dir is not None),
        ("--keep-archive", bool(args.keep_archive)),
        ("--no-decompress", bool(args.no_decompress)),
        ("--no-parse", bool(args.no_parse)),
        ("--force", bool(args.force)),
    )
    for flag, is_set in download_only_flags:
        if is_set and not args.download_replay:
            parser.error(f"{flag} requires --download-replay.")

    if args.keep_archive and args.no_decompress:
        parser.error("--keep-archive cannot be used with --no-decompress.")

    if args.match_id is None:
        parser.error("--match-id is required for 'dotacore match'.")


def _validate_player_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Validate flag combinations for `dotacore player` and fail fast with exit code 2."""
    if args.limit is not None:
        if args.profile_id is None:
            parser.error("--limit requires --profile.")
        if args.limit < 1:
            parser.error("--limit must be at least 1.")

    if args.offset is not None:
        if args.profile_id is None:
            parser.error("--offset requires --profile.")
        if args.offset < 0:
            parser.error("--offset must be 0 or greater.")

    if args.profile_id is None:
        parser.error("--profile is required for 'dotacore player'.")


def _validate_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Validate flag combinations and fail fast with exit code 2 on misuse."""
    if getattr(args, "command", None) is not None:
        return


def _validate_top_level_not_mixed_with_subcommand(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    argv: Optional[List[str]],
) -> None:
    """Reject top-level mode/action flags when a subcommand is invoked."""
    if getattr(args, "command", None) is None:
        return
    if argv is None:
        tokens = list(os.sys.argv[1:]) if hasattr(os, "sys") else []
    else:
        tokens = list(argv)
    if args.command in tokens:
        before_cmd = tokens[: tokens.index(args.command)]
    else:
        before_cmd = []
    disallowed = [t for t in before_cmd if t.startswith("-") and t not in ("--help", "-h")]
    if disallowed:
        parser.error(
            f"Top-level flag(s) {' '.join(disallowed)} cannot be combined with "
            f"the '{args.command}' subcommand."
        )


def _get_subparser(parser: argparse.ArgumentParser, name: str) -> Optional[argparse.ArgumentParser]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action.choices.get(name)
    return None


def _get_archive_parser(parser: argparse.ArgumentParser) -> Optional[argparse.ArgumentParser]:
    return _get_subparser(parser, "archive")


def _collect_archive_filter_flags(args: argparse.Namespace) -> List[str]:
    """Return CLI flag names for any archive filter option supplied on `args`."""
    checks = (
        ("--result", getattr(args, "result", None) is not None),
        ("--lobby-type", bool(getattr(args, "lobby_types", None))),
        ("--game-mode", bool(getattr(args, "game_modes", None))),
        ("--exclude-game-mode", bool(getattr(args, "exclude_game_modes", None))),
        ("--hero", bool(getattr(args, "heroes", None))),
        ("--min-duration", getattr(args, "min_duration", None) is not None),
        ("--max-duration", getattr(args, "max_duration", None) is not None),
        ("--min-kills", getattr(args, "min_kills", None) is not None),
        ("--max-deaths", getattr(args, "max_deaths", None) is not None),
        ("--min-assists", getattr(args, "min_assists", None) is not None),
        ("--min-kda", getattr(args, "min_kda", None) is not None),
        ("--side", getattr(args, "side", None) is not None),
        ("--exclude-abandons", bool(getattr(args, "exclude_abandons", False))),
        ("--party-mode", getattr(args, "party_mode", None) is not None),
        ("--max-score-diff", getattr(args, "max_score_diff", None) is not None),
        ("--min-gpm", getattr(args, "min_gpm", None) is not None),
        ("--min-xpm", getattr(args, "min_xpm", None) is not None),
        ("--min-net-worth", getattr(args, "min_net_worth", None) is not None),
        ("--min-last-hits", getattr(args, "min_last_hits", None) is not None),
        ("--patch", getattr(args, "patch", None) is not None),
        ("--max-age-days", getattr(args, "max_age_days", None) is not None),
        ("--since", getattr(args, "since", None) is not None),
    )
    return [flag for flag, is_set in checks if is_set]


def _validate_non_negative_filter_values(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
) -> None:
    non_negative = (
        ("--min-duration", getattr(args, "min_duration", None)),
        ("--max-duration", getattr(args, "max_duration", None)),
        ("--min-kills", getattr(args, "min_kills", None)),
        ("--max-deaths", getattr(args, "max_deaths", None)),
        ("--min-assists", getattr(args, "min_assists", None)),
        ("--min-kda", getattr(args, "min_kda", None)),
        ("--max-score-diff", getattr(args, "max_score_diff", None)),
        ("--min-gpm", getattr(args, "min_gpm", None)),
        ("--min-xpm", getattr(args, "min_xpm", None)),
        ("--min-net-worth", getattr(args, "min_net_worth", None)),
        ("--min-last-hits", getattr(args, "min_last_hits", None)),
        ("--max-age-days", getattr(args, "max_age_days", None)),
    )
    for flag, val in non_negative:
        if val is not None and val < 0:
            parser.error(f"{flag} must be 0 or greater.")


def _normalize_dota_launch_options_argv(argv: List[str]) -> List[str]:
    """
    Allow `--dota-launch-options "-novid -condebug"` in addition to
    `--dota-launch-options="-novid -condebug"`.

    Standard argparse treats any separate token starting with '-' as another flag,
    so rewriting the pair to the `=` form preserves hyphenated Dota 2 options.
    """
    out: List[str] = []
    i = 0
    while i < len(argv):
        token = argv[i]
        if token == "--":
            out.extend(argv[i:])
            break
        if token == "--dota-launch-options" and i + 1 < len(argv):
            out.append(f"--dota-launch-options={argv[i + 1]}")
            i += 2
            continue
        out.append(token)
        i += 1
    return out


def _has_examples_flag(tokens: Optional[List[str]]) -> bool:
    """Return True if `--examples` appears before `--` in raw CLI tokens."""
    if not tokens:
        return False
    for token in tokens:
        if token == "--":
            return False
        if token == "--examples":
            return True
    return False


def _resolve_help_parser(
    parser: argparse.ArgumentParser,
    tokens: List[str],
) -> argparse.ArgumentParser:
    """Walk subparsers along non-flag tokens (resolving aliases) to locate target help parser."""
    current = parser
    for token in tokens:
        if token == "--":
            break
        if token.startswith("-"):
            continue
        sub_action = next(
            (a for a in current._actions if isinstance(a, argparse._SubParsersAction)),
            None,
        )
        if sub_action is None:
            break
        next_parser = sub_action.choices.get(token)
        if next_parser is None:
            break
        current = next_parser
    return current


def main(argv: Optional[List[str]] = None, *, _stop_event=None) -> int:
    """Launch the DotaCore application in non-interactive CLI mode."""
    raw_argv = (
        list(os.sys.argv[1:])
        if (argv is None and hasattr(os, "sys"))
        else (list(argv) if argv is not None else None)
    )
    if _has_examples_flag(raw_argv):
        examples_parser = build_parser(include_examples=True)
        target_parser = _resolve_help_parser(examples_parser, raw_argv or [])
        target_parser.print_help()
        return 0

    parser = build_parser()
    normalized_argv = _normalize_dota_launch_options_argv(raw_argv) if raw_argv is not None else None
    args = parser.parse_args(normalized_argv)
    _validate_top_level_not_mixed_with_subcommand(parser, args, raw_argv)

    if getattr(args, "command", None) in ("credentials", "cred", "creds", "auth"):
        cred_action = getattr(args, "credentials_command", None)
        vault_path_val = getattr(args, "vault_path", None)
        vault_path = Path(vault_path_val) if vault_path_val else None

        if cred_action is None:
            cred_parser = _get_subparser(parser, "credentials")
            if cred_parser is not None:
                cred_parser.print_help()
            else:
                parser.print_help()
            return 0

        ui = TerminalUI()
        creds_cli = CredentialsCLI(ui=ui, vault_path=vault_path)
        if cred_action == "set":
            return creds_cli.set_command(
                args.key,
                backend=args.backend,
                from_stdin=args.from_stdin,
            )
        if cred_action == "status":
            return creds_cli.status_command(as_json=args.json)
        if cred_action in ("delete", "del", "rm"):
            return creds_cli.delete_command(
                args.key,
                from_backend=args.backend,
            )
        parser.error(f"Unknown credentials command: {cred_action}")

    if getattr(args, "command", None) in ("config", "cfg"):
        cfg_action = getattr(args, "config_command", None)
        cfg_path_val = getattr(args, "config_path", None)
        cfg_path = Path(cfg_path_val) if cfg_path_val else None

        if cfg_action is None:
            cfg_parser = _get_subparser(parser, "config")
            if cfg_parser is not None:
                cfg_parser.print_help()
            else:
                parser.print_help()
            return 0

        ui = TerminalUI()
        cfg_cli = ConfigCLI(ui=ui, config_path=cfg_path)
        if cfg_action == "get":
            return cfg_cli.get_command(args.key, as_json=args.json)
        if cfg_action == "set":
            return cfg_cli.set_command(args.key, args.value)
        if cfg_action in ("unset", "reset", "delete"):
            return cfg_cli.unset_command(args.key)
        if cfg_action in ("list", "ls"):
            return cfg_cli.list_command(as_json=args.json)
        parser.error(f"Unknown config command: {cfg_action}")

    if getattr(args, "command", None) == "failover":
        fo_action = getattr(args, "failover_command", None)
        if fo_action is None:
            fo_parser = _get_subparser(parser, "failover")
            if fo_parser is not None:
                fo_parser.print_help()
            else:
                parser.print_help()
            return 0

        cfg_path_val = getattr(args, "config_path", None)
        vault_path_val = getattr(args, "vault_path", None)
        dota_path_val = getattr(args, "dota_path", None)
        ui = TerminalUI()
        fo_cli = FailoverCLI(
            ui=ui,
            config_path=Path(cfg_path_val) if cfg_path_val else None,
            vault_path=Path(vault_path_val) if vault_path_val else None,
            dota_path=Path(dota_path_val) if dota_path_val else None,
        )
        if fo_action in ("server", "standby", "listen"):
            if getattr(args, "daemon", False):
                res = fo_cli.service.start_ephemeral_daemon(
                    task_key="failover-server",
                    forwarded_argv=strip_daemon_flag(raw_argv or []),
                )
                if res.ok:
                    ui.print_success(res.message)
                    return 0
                ui.print_error(res.message)
                return 1
            return fo_cli.server_command(
                bind_host=args.bind_host,
                port=args.port,
                timeout_seconds=args.timeout_seconds,
                launch_mode=args.launch_mode,
                steam_id=args.steam_id,
                discord_webhook=args.discord_webhook,
                dota_launch_options=args.dota_launch_options,
                skip_auto_switch=args.skip_auto_switch,
                dry_run=args.dry_run,
                stop_event=_stop_event,
            )
        if fo_action in ("send", "heartbeat"):
            if getattr(args, "daemon", False):
                res = fo_cli.service.start_ephemeral_daemon(
                    task_key="failover-send",
                    forwarded_argv=strip_daemon_flag(raw_argv or []),
                )
                if res.ok:
                    ui.print_success(res.message)
                    return 0
                ui.print_error(res.message)
                return 1
            return fo_cli.send_command(
                target_url=args.target_url,
                interval_seconds=args.interval_seconds,
                ready_mode=args.ready_mode,
                sender_id=args.sender_id,
                dota_log_path=Path(args.dota_log_path) if args.dota_log_path else None,
                stop_event=_stop_event,
            )
        if fo_action == "status":
            return fo_cli.status_command(target_url=args.target_url, as_json=args.json)
        if fo_action == "stand-down":
            return fo_cli.stand_down_command(
                target_url=args.target_url,
                reason=args.reason,
                sender_id=args.sender_id,
            )
        if fo_action == "reset":
            return fo_cli.reset_command(
                target_url=args.target_url,
                reason=args.reason,
                sender_id=args.sender_id,
            )
        if fo_action in ("setup", "init", "configure"):
            return fo_cli.setup_command(
                role=args.role,
                backend=args.backend,
            )
        parser.error(f"Unknown failover command: {fo_action}")

    selected_provider: Optional[str] = getattr(args, "provider", None)

    if getattr(args, "command", None) == "match":
        has_any_match_arg = any(
            (
                args.match_id is not None,
                args.expanded_scoreboard,
                args.download_replay,
                args.output_dir is not None,
                args.keep_archive,
                args.no_decompress,
                args.no_parse,
                args.force,
                args.dota_path is not None,
                selected_provider is not None,
            )
        )
        if not has_any_match_arg:
            match_parser = _get_subparser(parser, "match")
            if match_parser is not None:
                match_parser.print_help()
            else:
                parser.print_help()
            return 0

        _validate_match_args(parser, args)
        selected_dota_path = Path(args.dota_path) if args.dota_path else None
        result = launch_ui(
            name="cli",
            match_id=args.match_id,
            expanded_scoreboard=args.expanded_scoreboard,
            download_replay=args.download_replay,
            output_dir=Path(args.output_dir) if args.output_dir else None,
            dota_path=selected_dota_path,
            auto_decompress=not args.no_decompress,
            keep_archive=args.keep_archive,
            auto_parse=not args.no_parse,
            force=args.force,
            provider_name=selected_provider,
        )
        return result if isinstance(result, int) and not isinstance(result, bool) else 0

    if getattr(args, "command", None) in ("player", "profile"):
        has_any_player_arg = any(
            (
                args.profile_id is not None,
                args.limit is not None,
                args.offset is not None,
                selected_provider is not None,
            )
        )
        if not has_any_player_arg:
            player_parser = _get_subparser(parser, "player")
            if player_parser is not None:
                player_parser.print_help()
            else:
                parser.print_help()
            return 0

        _validate_player_args(parser, args)
        result = launch_ui(
            name="cli",
            profile_id=args.profile_id,
            limit=args.limit if args.limit is not None else 10,
            offset=args.offset if args.offset is not None else 0,
            provider_name=selected_provider,
        )
        return result if isinstance(result, int) and not isinstance(result, bool) else 0

    if getattr(args, "command", None) in ("archive", "archives", "replay", "replays"):
        archive_action = getattr(args, "archive_command", None)
        archive_dir_val = getattr(args, "archive_dir", None)
        active_filter_flags = _collect_archive_filter_flags(args)
        ui = TerminalUI()
        service = DotaCoreService(provider_name=selected_provider)

        cfg_dir_raw = str(service.get_config("archive.dir") or "").strip()
        archive_dir_path = (
            Path(archive_dir_val)
            if archive_dir_val
            else (Path(cfg_dir_raw).expanduser() if cfg_dir_raw else None)
        )

        if archive_action is None:
            profile_val = getattr(args, "profile_id", None)
            interval_val = getattr(args, "archive_interval", None)
            limit_val = getattr(args, "limit", None)
            no_parse_val = bool(getattr(args, "no_parse", False))

            cfg_profile_raw = str(service.get_config("archive.profile_id") or "").strip()
            effective_profile = profile_val if profile_val is not None else (cfg_profile_raw or None)

            has_any_archive_arg = any(
                (
                    profile_val is not None,
                    interval_val is not None,
                    limit_val is not None,
                    no_parse_val,
                    bool(getattr(args, "daemon", False)),
                    archive_dir_val is not None,
                    bool(active_filter_flags),
                )
            )
            if not has_any_archive_arg and effective_profile is None:
                archive_parser = _get_archive_parser(parser)
                if archive_parser is not None:
                    archive_parser.print_help()
                else:
                    parser.print_help()
                return 0

            if bool(getattr(args, "daemon", False)) and effective_profile is None:
                parser.error("--daemon requires --profile.")
            if active_filter_flags and effective_profile is None:
                parser.error(
                    f"{', '.join(active_filter_flags)} require --profile."
                )
            _validate_non_negative_filter_values(parser, args)
            if interval_val is not None:
                if effective_profile is None:
                    parser.error("--archive-interval requires --profile.")
                if interval_val <= 0:
                    parser.error("--archive-interval must be greater than 0.")
            if limit_val is not None:
                if effective_profile is None:
                    parser.error("--limit requires --profile.")
                if limit_val < 1:
                    parser.error("--limit must be at least 1.")
            if no_parse_val and effective_profile is None:
                parser.error("--no-parse requires --profile.")
            if archive_dir_val is not None and effective_profile is None:
                parser.error("--archive-dir requires an archive action or --profile.")

            effective_interval = (
                interval_val
                if interval_val is not None
                else float(service.get_config("archive.interval_hours"))
            )
            effective_limit = (
                limit_val
                if limit_val is not None
                else int(service.get_config("archive.scan_limit"))
            )
            effective_no_parse = (
                True
                if no_parse_val
                else bool(service.get_config("archive.no_parse"))
            )

            archive_filters = None
            if active_filter_flags:
                try:
                    archive_filters = service.build_archive_filters(
                        result=args.result,
                        lobby_types=args.lobby_types or (),
                        game_modes=args.game_modes or (),
                        exclude_game_modes=args.exclude_game_modes or (),
                        heroes=args.heroes or (),
                        min_duration_minutes=args.min_duration,
                        max_duration_minutes=args.max_duration,
                        min_kills=args.min_kills,
                        max_deaths=args.max_deaths,
                        min_assists=args.min_assists,
                        min_kda=args.min_kda,
                        side=args.side,
                        exclude_abandons=args.exclude_abandons,
                        party_mode=args.party_mode,
                        max_score_diff=args.max_score_diff,
                        min_gpm=args.min_gpm,
                        min_xpm=args.min_xpm,
                        min_net_worth=args.min_net_worth,
                        min_last_hits=args.min_last_hits,
                        patch=args.patch,
                        max_age_days=args.max_age_days,
                        since=args.since,
                    )
                except ValueError as exc:
                    parser.error(str(exc))

            if getattr(args, "daemon", False):
                res = service.start_ephemeral_daemon(
                    task_key="archive",
                    forwarded_argv=strip_daemon_flag(raw_argv or []),
                )
                if res.ok:
                    ui.print_success(res.message)
                    return 0
                ui.print_error(res.message)
                return 1

            runner = MatchWatchRunner(
                ui=ui,
                service=service,
                archive_matches=True,
                profile_id=effective_profile,
                archive_dir=archive_dir_path,
                archive_interval_hours=effective_interval,
                archive_limit=effective_limit,
                auto_decompress=False,
                keep_archive=False,
                auto_parse=not effective_no_parse,
                archive_filters=archive_filters,
            )
            return runner.run(stop_event=_stop_event)

        # Guard archiving-only flags when a leaf action (list/check/repair/copy/delete) is selected.
        if getattr(args, "daemon", False):
            parser.error(f"--daemon cannot be used with 'archive {archive_action}'.")
        if active_filter_flags:
            parser.error(
                f"Filter flag(s) {', '.join(active_filter_flags)} cannot be used with "
                f"'archive {archive_action}'."
            )
        if getattr(args, "archive_interval", None) is not None:
            parser.error(f"--archive-interval cannot be used with 'archive {archive_action}'.")
        if getattr(args, "limit", None) is not None:
            parser.error(f"--limit cannot be used with 'archive {archive_action}'.")
        if archive_action not in ("list", "ls", "delete", "del") and getattr(args, "profile_id", None) is not None:
            parser.error(f"--profile cannot be used with 'archive {archive_action}'.")
        if archive_action != "repair" and getattr(args, "no_parse", False):
            parser.error(f"--no-parse cannot be used with 'archive {archive_action}'.")

        archives_cli = ArchivesCLI(
            ui=ui,
            service=service,
            archive_dir=archive_dir_path,
        )
        if archive_action in ("list", "ls"):
            return archives_cli.list_command(
                profile_id=getattr(args, "profile_id", None),
                as_json=args.json,
            )
        if archive_action == "check":
            return archives_cli.check_command(as_json=args.json)
        if archive_action == "repair":
            return archives_cli.repair_command(
                auto_parse=not getattr(args, "no_parse", False),
                as_json=args.json,
            )
        if archive_action in ("copy", "cp"):
            return archives_cli.copy_command(
                match_id=args.match_id,
                copy_all=args.copy_all,
                output_dir=Path(args.output_dir) if args.output_dir else None,
                dota_path=Path(args.dota_path) if args.dota_path else None,
                auto_decompress=not args.no_decompress,
                force=args.force,
            )
        if archive_action in ("delete", "del"):
            return archives_cli.delete_command(
                match_id=args.match_id,
                profile_id=getattr(args, "profile_id", None),
                delete_all=args.delete_all,
                as_json=args.json,
            )
        parser.error(f"Unknown archive command: {archive_action}")

    if getattr(args, "command", None) in ("dota", "game"):
        dota_action = getattr(args, "dota_command", None)
        if dota_action is None:
            dota_parser = _get_subparser(parser, "dota")
            if dota_parser is not None:
                dota_parser.print_help()
            else:
                parser.print_help()
            return 0

        if dota_action == "launch":
            if args.launch_mode == "steam_uri" and args.dota_path is not None:
                parser.error("--dota-path cannot be used with --launch-mode steam_uri.")

            launch_extra_args: Optional[List[str]] = None
            if args.dota_launch_options is not None:
                try:
                    launch_extra_args = DotaGameFinder.parse_launch_options(args.dota_launch_options)
                except ValueError as exc:
                    parser.error(f"Invalid --dota-launch-options value: {exc}")

            selected_dota_path = Path(args.dota_path) if args.dota_path else None
            ui = TerminalUI()
            service = DotaCoreService(
                provider_name=selected_provider,
                dota_path=selected_dota_path,
            )
            if args.steam_id is not None:
                raw_steam_id = args.steam_id.strip()
                if not raw_steam_id:
                    parser.error("--steam-id cannot be empty.")
                try:
                    normalize_steam_id(raw_steam_id)
                except ValueError as exc:
                    parser.error(str(exc))
                check_res = service.ensure_steam_account(raw_steam_id)
                if not check_res.ok:
                    ui.print_error(check_res.message)
                    return 1
                ui.print_info(check_res.message)
                if check_res.switched and args.launch_mode == "direct" and (
                    check_res.steam_was_restarted or not service.is_steam_running()
                ):
                    target_steam_path = (
                        check_res.matched_profile.steam_path
                        if check_res.matched_profile is not None
                        else None
                    )
                    ok_start, start_msg = service.start_steam(steam_path=target_steam_path)
                    if ok_start:
                        ui.print_info(start_msg)
                    else:
                        ui.print_warning(start_msg)
            if args.launch_mode == "steam_uri":
                launch_res = service.launch_dota_via_steam(extra_args=launch_extra_args)
            else:
                launch_res = service.launch_dota(extra_args=launch_extra_args)
            if launch_res.ok:
                ui.print_success(launch_res.message)
                return 0
            ui.print_error(launch_res.message)
            return 1

        if dota_action == "status":
            selected_dota_path = Path(args.dota_path) if args.dota_path else None
            ui = TerminalUI()
            service = DotaCoreService(
                provider_name=selected_provider,
                dota_path=selected_dota_path,
            )
            status = service.get_dota_status()
            if args.json:
                os.sys.stdout.write(json.dumps(status.to_dict(), indent=2) + "\n")
                return 0

            ui.print_section("Dota 2 Status")
            ui.print_info(f"Running:        {'Yes' if status.is_running else 'No'}")
            if status.installed:
                ui.print_info(f"Path:           {status.dota_path}")
                if status.executable_path:
                    ui.print_info(f"Executable:     {status.executable_path}")
                if status.size_bytes is not None:
                    ui.print_info(f"Size on disk:   {ui.format_bytes(status.size_bytes)}")
                if status.client_version:
                    date_parts = [p for p in (status.version_date, status.version_time) if p]
                    date_suffix = f" ({' '.join(date_parts)})" if date_parts else ""
                    ui.print_info(f"Version:        v{status.client_version}{date_suffix}")
                else:
                    ui.print_info("Version:        Unknown")
                if status.source_revision:
                    ui.print_info(f"Source rev:     {status.source_revision}")
                if status.build_id:
                    ui.print_info(f"Steam build ID: {status.build_id}")
                if status.update_status is not None:
                    if status.update_status.needs_update:
                        ui.print_warning(f"Update status:  {status.update_status.description}")
                    else:
                        ui.print_info(f"Update status:  {status.update_status.description}")
            else:
                missing_detail = (
                    f" ({status.dota_path} not found)"
                    if status.dota_path is not None
                    else " (Dota 2 installation not found)"
                )
                ui.print_info(f"Installed:      No{missing_detail}")

            profile = status.steam_profile
            if profile is None:
                ui.print_info("Steam profile:  Unknown (no active or cached Steam profile found)")
            else:
                if profile.persona_name and profile.account_name:
                    name_label = f"{profile.persona_name} ({profile.account_name})"
                else:
                    name_label = profile.persona_name or profile.account_name or "Unknown"
                id_parts = []
                if profile.account_id is not None:
                    id_parts.append(f"Account ID: {profile.account_id}")
                if profile.steam_id64 is not None:
                    id_parts.append(f"Steam64: {profile.steam_id64}")
                id_text = f" - {', '.join(id_parts)}" if id_parts else ""
                if profile.is_active:
                    state_text = "[currently logged in]"
                elif profile.last_login_timestamp:
                    dt_str = datetime.fromtimestamp(
                        profile.last_login_timestamp, tz=timezone.utc
                    ).strftime("%Y-%m-%d %H:%M UTC")
                    state_text = f"[last logged in: {dt_str}]"
                else:
                    state_text = "[last logged in before shutdown]"
                ui.print_info(f"Steam profile:  {name_label}{id_text} {state_text}")
            return 0

        if dota_action in ("auto-accept", "accept"):
            selected_dota_path = Path(args.dota_path) if args.dota_path else None
            ui = TerminalUI()
            service = DotaCoreService(
                provider_name=selected_provider,
                dota_path=selected_dota_path,
            )
            if getattr(args, "daemon", False):
                res = service.start_ephemeral_daemon(
                    task_key="auto-accept",
                    forwarded_argv=strip_daemon_flag(raw_argv or []),
                )
                if res.ok:
                    ui.print_success(res.message)
                    return 0
                ui.print_error(res.message)
                return 1
            runner = MatchWatchRunner(
                ui=ui,
                service=service,
                auto_accept_match=True,
                restore_focus_on_match_accept=args.restore_focus,
                dry_run_auto_accept=args.dry_run,
                dota_log_path=Path(args.dota_log_path) if args.dota_log_path else None,
            )
            return runner.run(stop_event=_stop_event)

        parser.error(f"Unknown dota command: {dota_action}")

    if getattr(args, "command", None) in ("daemon", "agent"):
        daemon_action = getattr(args, "daemon_command", None)
        if daemon_action is None:
            daemon_parser = _get_subparser(parser, "daemon")
            if daemon_parser is not None:
                daemon_parser.print_help()
            else:
                parser.print_help()
            return 0

        cfg_path_val = getattr(args, "config_path", None)
        vault_path_val = getattr(args, "vault_path", None)
        dota_path_val = getattr(args, "dota_path", None)
        dota_log_path_val = getattr(args, "dota_log_path", None)
        ui = TerminalUI()
        daemon_cli = DaemonCLI(
            ui=ui,
            config_path=Path(cfg_path_val) if cfg_path_val else None,
            vault_path=Path(vault_path_val) if vault_path_val else None,
            dota_path=Path(dota_path_val) if dota_path_val else None,
        )
        if daemon_action == "start":
            return daemon_cli.start_command(
                tasks=args.tasks,
                restore_focus=args.restore_focus,
                dota_log_path=Path(dota_log_path_val) if dota_log_path_val else None,
            )
        if daemon_action == "stop":
            return daemon_cli.stop_command(task=args.task, stop_all=args.stop_all)
        if daemon_action == "restart":
            return daemon_cli.restart_command(
                tasks=args.tasks,
                restore_focus=args.restore_focus,
                dota_log_path=Path(dota_log_path_val) if dota_log_path_val else None,
            )
        if daemon_action == "status":
            return daemon_cli.status_command(as_json=args.json)
        if daemon_action == "logs":
            return daemon_cli.logs_command(lines=args.lines, follow=args.follow, task=args.task)
        if daemon_action == "install":
            return daemon_cli.install_command()
        if daemon_action == "uninstall":
            return daemon_cli.uninstall_command()
        if daemon_action == "_run":
            return daemon_cli.run_worker_command(
                tasks=args.tasks,
                restore_focus=args.restore_focus,
                dota_log_path=Path(dota_log_path_val) if dota_log_path_val else None,
            )
        if daemon_action == "_run_ephemeral":
            forwarded = list(args.forwarded_argv or [])
            if forwarded and forwarded[0] == "--":
                forwarded = forwarded[1:]
            return daemon_cli.run_ephemeral_worker_command(
                task_key=args.task,
                forwarded_argv=forwarded,
                runner=lambda fwd, ev: main(fwd, _stop_event=ev),
            )
        parser.error(f"Unknown daemon command: {daemon_action}")

    _validate_args(parser, args)

    if args.ui == "cli":
        parser.print_help()
        return 0

    result = launch_ui(
        name=args.ui,
        provider_name=selected_provider,
    )
    return result if isinstance(result, int) and not isinstance(result, bool) else 0


if __name__ == "__main__":
    raise SystemExit(main())
