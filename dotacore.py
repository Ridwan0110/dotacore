#!/usr/bin/env python3
"""
DotaCore - Application Launcher

A modern utility to lookup match scoreboards, download, and decompress Dota 2
match replays directly from Valve CDN servers.
Supports plug-and-play frontends (CLI, Web, GUI, etc.) and an explicit --watch
loop for background tasks such as --auto-accept-match.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
from typing import List, Optional

from backend.service import DotaCoreService
from frontend import TerminalUI, launch_ui, list_uis
from frontend.cli.watcher import MatchWatchRunner


def build_parser() -> argparse.ArgumentParser:
    """Create the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(description="DotaCore Replay & Scoreboard Client")
    parser.add_argument(
        "--ui",
        choices=list_uis(),
        default=os.environ.get("DOTACORE_UI", "cli"),
        help="Frontend interface to launch (default: cli)",
    )
    parser.add_argument(
        "--profile",
        "-p",
        type=str,
        default=None,
        help="Player Profile ID to search recent matches for",
    )
    parser.add_argument(
        "--match",
        "-m",
        type=str,
        default=None,
        help="Match ID to lookup directly",
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        help="Enable continuous watch loop mode for background tasks (required by --auto-accept-match)",
    )
    parser.add_argument(
        "--auto-accept-match",
        action="store_true",
        help="Monitor Dota 2 console.log and auto-accept found matches (requires --watch)",
    )
    parser.add_argument(
        "--restore-focus-on-match-accept",
        action="store_true",
        help="Restore focus to the previous window after match accept is confirmed (requires --auto-accept-match)",
    )
    parser.add_argument(
        "--dry-run-auto-accept",
        action="store_true",
        help="Log intended auto-accept focus/Enter/restore actions without touching window focus or input",
    )
    parser.add_argument(
        "--dota-log-path",
        type=str,
        default=None,
        help="Custom path to Dota 2 game/dota/console.log (useful for custom installs or offline testing)",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    """Launch the DotaCore application with plug-and-play frontend selection."""
    parser = build_parser()
    args, _ = parser.parse_known_args(argv)

    if args.auto_accept_match and not args.watch:
        parser.error(
            "--auto-accept-match requires --watch to run the monitoring loop. "
            "Run: python dotacore.py --watch --auto-accept-match"
        )
    if args.restore_focus_on_match_accept and not args.auto_accept_match:
        parser.error("--restore-focus-on-match-accept requires --auto-accept-match.")
    if args.dry_run_auto_accept and not args.auto_accept_match:
        parser.error("--dry-run-auto-accept requires --auto-accept-match.")

    api_key = os.environ.get("OPENDOTA_API_KEY")

    if args.watch:
        ui = TerminalUI()
        service = DotaCoreService(api_key=api_key)
        runner = MatchWatchRunner(
            ui=ui,
            service=service,
            auto_accept_match=args.auto_accept_match,
            restore_focus_on_match_accept=args.restore_focus_on_match_accept,
            dry_run_auto_accept=args.dry_run_auto_accept,
            dota_log_path=Path(args.dota_log_path) if args.dota_log_path else None,
        )
        return runner.run()

    launch_ui(
        name=args.ui,
        api_key=api_key,
        profile_id=args.profile,
        match_id=args.match,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
