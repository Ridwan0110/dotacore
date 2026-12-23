#!/usr/bin/env python3
"""
DotaCore - Application Launcher

A non-interactive CLI utility to look up match overview cards, 10-player
scoreboards, player match histories, and download/decompress Dota 2 match
replays directly from Valve CDN servers into the Dota 2 replays folder.
Supports plug-and-play frontends (CLI, future TUI/Web/GUI) and an explicit
--watch loop for background tasks such as --auto-accept-match.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import List, Optional

from backend.service import DotaCoreService
from frontend import TerminalUI, launch_ui, list_uis
from frontend.cli.watcher import MatchWatchRunner


def build_parser() -> argparse.ArgumentParser:
    """Create the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="DotaCore",
        epilog=(
            "Examples:\n"
            "  python dotacore.py -m 9032315904\n"
            "  python dotacore.py -m 9032315904 --expanded-scoreboard\n"
            "  python dotacore.py -m 9032315904 --download-replay\n"
            "  python dotacore.py -m https://www.dotabuff.com/matches/9032315904 --expanded-scoreboard --download-replay\n"
            "  python dotacore.py -m 9032315904 --download-replay -o ./my_replays --keep-archive\n"
            "  python dotacore.py -p 86745124 --limit 10 --offset 0\n"
            "  python dotacore.py --watch --auto-accept-match"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--ui",
        choices=list_uis(),
        default=os.environ.get("DOTACORE_UI", "cli"),
        help="Frontend interface to launch (default: cli)",
    )

    match_group = parser.add_argument_group("match lookup & replays")
    match_group.add_argument(
        "--match-id",
        "--match",
        "-m",
        dest="match_id",
        metavar="ID_OR_URL",
        type=str,
        default=None,
        help="Match ID or URL (OpenDota, Dotabuff, Stratz) to look up (aliases: --match, -m)",
    )
    match_group.add_argument(
        "--expanded-scoreboard",
        action="store_true",
        help="Show the detailed 10-player scoreboard alongside the match card (requires --match-id)",
    )
    match_group.add_argument(
        "--download-replay",
        action="store_true",
        help="Download, decompress, and save replay to Dota 2's replays folder (requires --match-id)",
    )
    match_group.add_argument(
        "--output-dir",
        "-o",
        metavar="DIR",
        type=str,
        default=None,
        help="Save replay to a custom directory instead of Dota 2's replays folder (requires --download-replay)",
    )
    match_group.add_argument(
        "--dota-path",
        metavar="DIR",
        type=str,
        default=None,
        help="Explicit Dota 2 installation directory override (requires --download-replay)",
    )
    match_group.add_argument(
        "--keep-archive",
        action="store_true",
        help="Keep the compressed archive file alongside the decompressed .dem (requires --download-replay)",
    )
    match_group.add_argument(
        "--no-decompress",
        action="store_true",
        help="Save the raw compressed archive without decompressing to .dem (requires --download-replay)",
    )
    match_group.add_argument(
        "--no-parse",
        action="store_true",
        help="Do not request/wait for an OpenDota parse job if replay info is missing (requires --download-replay)",
    )
    match_group.add_argument(
        "--force",
        "-f",
        action="store_true",
        help="Overwrite an existing replay file instead of skipping download (requires --download-replay)",
    )

    profile_group = parser.add_argument_group("player profile history")
    profile_group.add_argument(
        "--profile",
        "-p",
        dest="profile_id",
        metavar="ID_OR_URL",
        type=str,
        default=None,
        help="Player Profile ID, Steam64 ID, or URL to list recent matches (alias: -p)",
    )
    profile_group.add_argument(
        "--limit",
        metavar="N",
        type=int,
        default=None,
        help="Number of recent matches to show for --profile (default: 10)",
    )
    profile_group.add_argument(
        "--offset",
        metavar="N",
        type=int,
        default=None,
        help="Number of recent matches to skip for --profile pagination (default: 0)",
    )

    watch_group = parser.add_argument_group("watch mode")
    watch_group.add_argument(
        "--watch",
        action="store_true",
        help="Enable continuous watch loop mode for background tasks (required by --auto-accept-match)",
    )
    watch_group.add_argument(
        "--auto-accept-match",
        action="store_true",
        help="Monitor Dota 2 console.log and auto-accept found matches (requires --watch)",
    )
    watch_group.add_argument(
        "--restore-focus-on-match-accept",
        action="store_true",
        help="Restore focus to the previous window after match accept is confirmed (requires --auto-accept-match)",
    )
    watch_group.add_argument(
        "--dry-run-auto-accept",
        action="store_true",
        help="Log intended auto-accept focus/Enter/restore actions without touching window focus or input",
    )
    watch_group.add_argument(
        "--dota-log-path",
        metavar="PATH",
        type=str,
        default=None,
        help="Custom path to Dota 2 game/dota/console.log (useful for custom installs or offline testing)",
    )
    return parser


def _validate_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Validate flag combinations and fail fast with exit code 2 on misuse."""
    modes = [
        name
        for name, enabled in (
            ("--match-id", args.match_id is not None),
            ("--profile", args.profile_id is not None),
            ("--watch", bool(args.watch)),
        )
        if enabled
    ]
    if len(modes) > 1:
        parser.error(f"{' and '.join(modes)} cannot be used together.")

    if args.expanded_scoreboard and args.match_id is None:
        parser.error("--expanded-scoreboard requires --match-id.")
    if args.download_replay and args.match_id is None:
        parser.error("--download-replay requires --match-id.")

    download_only_flags = (
        ("--output-dir", args.output_dir is not None),
        ("--dota-path", args.dota_path is not None),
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

    if args.auto_accept_match and not args.watch:
        parser.error(
            "--auto-accept-match requires --watch to run the monitoring loop. "
            "Run: python dotacore.py --watch --auto-accept-match"
        )
    if args.restore_focus_on_match_accept and not args.auto_accept_match:
        parser.error("--restore-focus-on-match-accept requires --auto-accept-match.")
    if args.dry_run_auto_accept and not args.auto_accept_match:
        parser.error("--dry-run-auto-accept requires --auto-accept-match.")
    if args.dota_log_path is not None and not args.watch:
        parser.error("--dota-log-path requires --watch.")


def main(argv: Optional[List[str]] = None) -> int:
    """Launch the DotaCore application in non-interactive CLI mode."""
    parser = build_parser()
    args = parser.parse_args(argv)
    _validate_args(parser, args)

    has_action = (
        args.match_id is not None
        or args.profile_id is not None
        or args.watch
        or args.ui != "cli"
    )
    if not has_action:
        parser.print_help()
        return 0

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

    if args.ui != "cli":
        result = launch_ui(
            name=args.ui,
            api_key=api_key,
            profile_id=args.profile_id,
            match_id=args.match_id,
        )
        return result if isinstance(result, int) and not isinstance(result, bool) else 0

    result = launch_ui(
        name="cli",
        api_key=api_key,
        profile_id=args.profile_id,
        match_id=args.match_id,
        limit=args.limit if args.limit is not None else 10,
        offset=args.offset if args.offset is not None else 0,
        expanded_scoreboard=args.expanded_scoreboard,
        download_replay=args.download_replay,
        output_dir=Path(args.output_dir) if args.output_dir else None,
        dota_path=Path(args.dota_path) if args.dota_path else None,
        auto_decompress=not args.no_decompress,
        keep_archive=args.keep_archive,
        auto_parse=not args.no_parse,
        force=args.force,
    )
    return result if isinstance(result, int) and not isinstance(result, bool) else 0


if __name__ == "__main__":
    raise SystemExit(main())
