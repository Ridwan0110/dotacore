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

from backend.config import ARCHIVE_INTERVAL_HOURS_DEFAULT, ARCHIVE_MATCH_LIMIT_DEFAULT
from backend.service import DotaCoreService
from frontend import TerminalUI, launch_ui, list_uis
from frontend.cli.archives import ArchivesCLI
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
            "  python dotacore.py --watch --auto-accept-match\n"
            "  python dotacore.py --watch --archive-matches -p 86745124\n"
            "  python dotacore.py --watch --auto-accept-match --archive-matches -p 86745124 --archive-interval 6\n"
            "  python dotacore.py archives list\n"
            "  python dotacore.py archives check --json\n"
            "  python dotacore.py archives repair\n"
            "  python dotacore.py archives copy --match-id 9032315904\n"
            "  python dotacore.py archives copy --all"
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
        help="Do not request/wait for an OpenDota parse job if replay info is missing (requires --download-replay or --archive-matches)",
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
        help="Number of recent matches to show or scan for --profile / --archive-matches (default: 10)",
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
        help="Enable continuous watch loop mode for background tasks (required by --auto-accept-match and --archive-matches)",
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
    watch_group.add_argument(
        "--archive-matches",
        action="store_true",
        help="Periodically archive compressed replays for --profile into <archive-dir>/<profile_id>/<match_id>/ (requires --watch and --profile)",
    )
    watch_group.add_argument(
        "--archive-interval",
        metavar="HOURS",
        type=float,
        default=None,
        help=f"Hours between archive checks for --archive-matches (default: {ARCHIVE_INTERVAL_HOURS_DEFAULT:g})",
    )
    watch_group.add_argument(
        "--archive-dir",
        metavar="DIR",
        type=str,
        default=None,
        help="Root directory for archived replays and downloads.json (default: ./replays; used by --archive-matches and --download-replay)",
    )

    subparsers = parser.add_subparsers(
        dest="command",
        title="subcommands",
        metavar="COMMAND",
    )

    archives_dir_parent = argparse.ArgumentParser(add_help=False)
    archives_dir_parent.add_argument(
        "--archive-dir",
        metavar="DIR",
        type=str,
        default=argparse.SUPPRESS,
        help="Root directory for archived replays and downloads.json (default: ./replays)",
    )

    archives_parser = subparsers.add_parser(
        "archives",
        parents=[archives_dir_parent],
        help="Manage locally archived replays indexed in downloads.json",
        description="Inspect, verify, repair, and copy locally archived replays.",
    )
    archives_subparsers = archives_parser.add_subparsers(
        dest="archives_command",
        title="archives commands",
        metavar="ACTION",
    )

    list_parser = archives_subparsers.add_parser(
        "list",
        parents=[archives_dir_parent],
        help="List all archived replays and their metadata",
        description="List archived replays stored in downloads.json.",
    )
    list_parser.add_argument(
        "--profile",
        "-p",
        dest="profile_id",
        metavar="ID_OR_URL",
        type=str,
        default=None,
        help="Filter archived replays by player Profile ID, Steam64 ID, or URL",
    )
    list_parser.add_argument(
        "--json",
        action="store_true",
        help="Print output as machine-readable JSON",
    )

    check_parser = archives_subparsers.add_parser(
        "check",
        parents=[archives_dir_parent],
        help="Verify archived replays against files on disk",
        description="Check whether every recorded replay still exists and is intact on disk.",
    )
    check_parser.add_argument(
        "--json",
        action="store_true",
        help="Print output as machine-readable JSON",
    )

    repair_parser = archives_subparsers.add_parser(
        "repair",
        parents=[archives_dir_parent],
        help="Repair missing, empty, mismatched, or untracked archive entries",
        description="Run integrity check internally and attempt to fix detected archive issues.",
    )
    repair_parser.add_argument(
        "--no-parse",
        action="store_true",
        help="Do not request/wait for an OpenDota parse job when re-downloading missing replays",
    )
    repair_parser.add_argument(
        "--json",
        action="store_true",
        help="Print output as machine-readable JSON",
    )

    copy_parser = archives_subparsers.add_parser(
        "copy",
        parents=[archives_dir_parent],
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

    return parser


def _validate_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Validate flag combinations and fail fast with exit code 2 on misuse."""
    if getattr(args, "command", None) is not None:
        return

    if args.match_id is not None and args.profile_id is not None:
        parser.error("--match-id and --profile cannot be used together.")
    if args.match_id is not None and args.watch:
        parser.error("--match-id and --watch cannot be used together.")
    if args.profile_id is not None and args.watch and not args.archive_matches:
        parser.error(
            "--profile can only be used with --watch when --archive-matches is enabled."
        )

    if args.expanded_scoreboard and args.match_id is None:
        parser.error("--expanded-scoreboard requires --match-id.")
    if args.download_replay and args.match_id is None:
        parser.error("--download-replay requires --match-id.")

    download_only_flags = (
        ("--output-dir", args.output_dir is not None),
        ("--dota-path", args.dota_path is not None),
        ("--keep-archive", bool(args.keep_archive)),
        ("--no-decompress", bool(args.no_decompress)),
        ("--force", bool(args.force)),
    )
    for flag, is_set in download_only_flags:
        if is_set and not args.download_replay:
            parser.error(f"{flag} requires --download-replay.")

    if args.no_parse and not (args.download_replay or args.archive_matches):
        parser.error("--no-parse requires --download-replay or --archive-matches.")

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
        if args.watch:
            parser.error("--offset cannot be used with --watch.")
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

    if args.archive_matches and not args.watch:
        parser.error(
            "--archive-matches requires --watch to run the monitoring loop. "
            "Run: python dotacore.py --watch --archive-matches -p <profile_id>"
        )
    if args.archive_matches and args.profile_id is None:
        parser.error("--archive-matches requires --profile.")
    if args.archive_interval is not None:
        if not args.archive_matches:
            parser.error("--archive-interval requires --archive-matches.")
        if args.archive_interval <= 0:
            parser.error("--archive-interval must be greater than 0.")
    if args.archive_dir is not None and not (args.archive_matches or args.download_replay):
        parser.error("--archive-dir requires --archive-matches or --download-replay.")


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


def _get_archives_parser(parser: argparse.ArgumentParser) -> Optional[argparse.ArgumentParser]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action.choices.get("archives")
    return None


def main(argv: Optional[List[str]] = None) -> int:
    """Launch the DotaCore application in non-interactive CLI mode."""
    parser = build_parser()
    args = parser.parse_args(argv)
    _validate_top_level_not_mixed_with_subcommand(parser, args, argv)

    api_key = os.environ.get("OPENDOTA_API_KEY")

    if getattr(args, "command", None) == "archives":
        archives_action = getattr(args, "archives_command", None)
        if archives_action is None:
            archives_parser = _get_archives_parser(parser)
            if archives_parser is not None:
                archives_parser.print_help()
            else:
                parser.print_help()
            return 0

        ui = TerminalUI()
        service = DotaCoreService(api_key=api_key)
        archive_dir_val = getattr(args, "archive_dir", None)
        archives_cli = ArchivesCLI(
            ui=ui,
            service=service,
            archive_dir=Path(archive_dir_val) if archive_dir_val else None,
        )
        if archives_action == "list":
            return archives_cli.list_command(
                profile_id=args.profile_id,
                as_json=args.json,
            )
        if archives_action == "check":
            return archives_cli.check_command(as_json=args.json)
        if archives_action == "repair":
            return archives_cli.repair_command(
                auto_parse=not args.no_parse,
                as_json=args.json,
            )
        if archives_action == "copy":
            return archives_cli.copy_command(
                match_id=args.match_id,
                copy_all=args.copy_all,
                output_dir=Path(args.output_dir) if args.output_dir else None,
                dota_path=Path(args.dota_path) if args.dota_path else None,
                auto_decompress=not args.no_decompress,
                force=args.force,
            )
        parser.error(f"Unknown archives command: {archives_action}")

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
            archive_matches=args.archive_matches,
            profile_id=args.profile_id,
            archive_dir=Path(args.archive_dir) if args.archive_dir else None,
            archive_interval_hours=(
                args.archive_interval
                if args.archive_interval is not None
                else ARCHIVE_INTERVAL_HOURS_DEFAULT
            ),
            archive_limit=(
                args.limit if args.limit is not None else ARCHIVE_MATCH_LIMIT_DEFAULT
            ),
            auto_decompress=False,
            keep_archive=False,
            auto_parse=not args.no_parse,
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
        archive_dir=Path(args.archive_dir) if args.archive_dir else None,
        auto_decompress=not args.no_decompress,
        keep_archive=args.keep_archive,
        auto_parse=not args.no_parse,
        force=args.force,
    )
    return result if isinstance(result, int) and not isinstance(result, bool) else 0


if __name__ == "__main__":
    raise SystemExit(main())
