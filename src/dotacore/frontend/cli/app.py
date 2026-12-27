from __future__ import annotations

from pathlib import Path
import re
import shutil
import sys
from typing import Optional, Union

from dotacore.backend.config import VALVE_EXPIRY_THRESHOLD_DAYS
from dotacore.backend.exceptions import (
    AuthenticationError,
    DotaCoreError,
    MatchNotFoundError,
    NetworkError,
    ParseTimeoutError,
    ProfileNotFoundError,
    RateLimitExceededError,
    ReplayExpiredError,
)
from dotacore.backend.models import MatchDetails, ReplaySource
from dotacore.backend.service import DotaCoreService
from .ui import TerminalUI


def _expected_dem_filename(archive_filename: str) -> str:
    """Derive the decompressed .dem filename matching Downloader.decompress()."""
    stem = archive_filename
    for ext in (".bz2", ".zst", ".gz"):
        if stem.endswith(ext):
            stem = stem[: -len(ext)]
            break
    if not stem.endswith(".dem"):
        stem = f"{stem}.dem"
    return stem


class CLIApp:
    """Non-interactive CLI application controller for DotaCore."""

    capabilities = frozenset(
        {
            "matches.fetch",
            "players.history",
            "replays.resolve",
            "replays.parse",
            "replays.download",
            "replays.decompress",
            "replays.inspect",
            "game.find",
            "game.compatibility",
            "game.copy_replay",
            "game.launch",
            "game.status",
            "watcher.engine",
            "watcher.events",
            "watcher.auto_accept",
            "archive.store",
            "archive.matches",
            "archive.filters",
            "archive.maintenance",
            "archive.copy",
            "archive.delete",
            "credentials.manage",
            "config.manage",
            "daemon.manage",
            "failover.sender",
            "failover.standby",
        }
    )

    def __init__(
        self,
        api_key: Optional[str] = None,
        profile_id: Optional[Union[int, str]] = None,
        match_id: Optional[Union[int, str]] = None,
        *,
        limit: int = 10,
        offset: int = 0,
        expanded_scoreboard: bool = False,
        download_replay: bool = False,
        output_dir: Optional[Path] = None,
        dota_path: Optional[Path] = None,
        archive_dir: Optional[Path] = None,
        auto_decompress: bool = True,
        keep_archive: bool = False,
        auto_parse: bool = True,
        force: bool = False,
        provider_name: Optional[str] = None,
    ):
        self.ui = TerminalUI()
        self.dota_path: Optional[Path] = Path(dota_path) if dota_path is not None else None
        self.service = DotaCoreService(
            api_key=api_key,
            provider_name=provider_name,
            dota_path=self.dota_path,
        )
        self.profile_id = profile_id
        self.match_id = match_id
        self.limit = limit
        self.offset = offset
        self.expanded_scoreboard = expanded_scoreboard
        self.download_replay = download_replay
        self.output_dir: Optional[Path] = Path(output_dir) if output_dir is not None else None
        self.archive_dir: Optional[Path] = Path(archive_dir) if archive_dir is not None else None
        self.auto_decompress = auto_decompress
        self.keep_archive = keep_archive
        self.auto_parse = auto_parse
        self.force = force
        self.output_directory: Path = self.service.default_output_dir

    @property
    def api(self):
        return self.service.api

    @property
    def downloader(self):
        return self.service.downloader

    def start(self) -> int:
        """Execute the requested CLI operation and return a process exit code."""
        try:
            if self.profile_id is not None:
                return self._run_profile_command()
            if self.match_id is not None:
                return self._run_match_command()
            self.ui.print_error("No command specified. Run with --help to see available options.")
            return 2
        except KeyboardInterrupt:
            self.ui.print_warning("Operation canceled by user.")
            return 130

    def _parse_match_id(self) -> Optional[int]:
        raw = str(self.match_id).strip()
        parsed = self.ui.parse_match_input(raw)
        if parsed is not None:
            return parsed
        if re.fullmatch(r"\d+", raw):
            try:
                return int(raw)
            except ValueError:
                return None
        return None

    def _parse_profile_id(self) -> Optional[int]:
        raw = str(self.profile_id).strip()
        parsed = self.ui.parse_profile_input(raw)
        if parsed is not None:
            return parsed
        if re.fullmatch(r"\d{1,12}", raw):
            try:
                return int(raw)
            except ValueError:
                return None
        return None

    def _run_profile_command(self) -> int:
        """Fetch and print recent matches for a player profile."""
        account_id = self._parse_profile_id()
        if account_id is None:
            self.ui.print_error(f"Invalid profile ID or URL: {self.profile_id}")
            return 1

        self.ui.print_info(
            f"Looking up matches for player profile #{account_id} "
            f"(limit={self.limit}, offset={self.offset})..."
        )
        try:
            matches = self.service.fetch_player_matches(
                account_id,
                limit=self.limit,
                offset=self.offset,
            )
        except AuthenticationError as exc:
            self.ui.print_error(str(exc))
            if exc.hint:
                self.ui.print_info(exc.hint)
            return 1
        except ProfileNotFoundError as exc:
            self.ui.print_error(str(exc))
            if exc.hint:
                self.ui.print_info(exc.hint)
            return 1
        except RateLimitExceededError as exc:
            self.ui.print_warning(str(exc))
            if exc.hint:
                self.ui.print_info(exc.hint)
            return 1
        except NetworkError as exc:
            self.ui.print_error(f"Network error: {exc}")
            if exc.hint:
                self.ui.print_info(exc.hint)
            return 1
        except DotaCoreError as exc:
            self.ui.print_error(f"Error fetching player matches: {exc}")
            if exc.hint:
                self.ui.print_info(exc.hint)
            return 1

        if not matches:
            self.ui.print_warning(
                f"No matches found for player profile #{account_id}. "
                "The match history might be private, empty, or past the end of available results."
            )
            return 0

        self.ui.display_profile_matches(matches, start_index=self.offset + 1)
        if len(matches) == self.limit:
            next_offset = self.offset + len(matches)
            self.ui.print_info(
                f"Next page: dotacore player -p {account_id} --limit {self.limit} --offset {next_offset}"
            )
        self.ui.print_info(
            "Inspect a match: dotacore match -m <match_id> [--expanded-scoreboard] [--download-replay]"
        )
        return 0

    def _run_match_command(self) -> int:
        """Fetch match details and optionally render scoreboard and/or download replay."""
        parsed_match_id = self._parse_match_id()
        if parsed_match_id is None:
            self.ui.print_error(f"Invalid match ID or URL: {self.match_id}")
            return 1

        provider_label = self.service.provider_display_name
        self.ui.print_info(f"Looking up match {parsed_match_id} on {provider_label}...")
        try:
            match = self.service.fetch_match(parsed_match_id)
        except AuthenticationError as exc:
            self.ui.print_error(str(exc))
            if exc.hint:
                self.ui.print_info(exc.hint)
            return 1
        except MatchNotFoundError as exc:
            self.ui.print_error(str(exc))
            if exc.hint:
                self.ui.print_info(exc.hint)
            return 1
        except RateLimitExceededError as exc:
            self.ui.print_warning(str(exc))
            if exc.hint:
                self.ui.print_info(exc.hint)
            return 1
        except NetworkError as exc:
            self.ui.print_error(f"Network error: {exc}")
            if exc.hint:
                self.ui.print_info(exc.hint)
            return 1
        except DotaCoreError as exc:
            self.ui.print_error(f"Error fetching match: {exc}")
            if exc.hint:
                self.ui.print_info(exc.hint)
            return 1

        self.ui.display_match_card(match)

        if self.expanded_scoreboard:
            self.ui.display_scoreboard(match)

        if self.download_replay:
            return self._run_download_command(match)

        return 0

    def _resolve_replay_target_dir(self) -> tuple[Path, Optional[Path]]:
        """
        Determine where to save the replay and whether that targets a Dota 2 install.

        Priority:
          1. Explicit --output-dir (never touches Dota 2 folder).
          2. Explicit --dota-path or auto-detected Dota 2 installation -> game/dota/replays/.
          3. Fallback to default output directory (./replays/) with a warning.
        """
        if self.output_dir is not None:
            return self.output_dir.expanduser().resolve(), None

        if self.dota_path is not None:
            resolved_dota = self.dota_path.expanduser().resolve()
            if not (resolved_dota / "game" / "dota").is_dir():
                self.ui.print_warning(
                    f"Provided --dota-path does not appear to contain 'game/dota': {resolved_dota}. "
                    f"Falling back to {self.output_directory}."
                )
                return self.output_directory, None
            return self.service.get_game_replays_directory(resolved_dota), resolved_dota

        detected_dota = self.service.find_game_installation()
        if detected_dota is not None:
            return self.service.get_game_replays_directory(detected_dota), detected_dota

        self.ui.print_warning(
            f"Dota 2 installation not found. Saving replay to fallback directory: {self.output_directory}"
        )
        return self.output_directory, None

    def _expected_target_file(self, target_dir: Path, source: ReplaySource) -> Path:
        if self.auto_decompress:
            return target_dir / _expected_dem_filename(source.archive_filename)
        return target_dir / source.archive_filename

    def _report_demo_metadata_and_game_info(
        self,
        replay_file: Path,
        match: MatchDetails,
        dota_dir: Optional[Path],
    ) -> None:
        """Inspect .dem header metadata, check Dota 2 compatibility, and print playdemo hint."""
        replay_build_tag: Optional[str] = None
        if replay_file.name.endswith(".dem"):
            build_info = self.service.inspect_demo_header(replay_file)
            replay_build_tag = build_info.get("server_version")
            tags = []
            if build_info.get("server_version"):
                tags.append(f"Valve Build: {build_info['server_version']}")
            if build_info.get("engine_build"):
                tags.append(f"Engine Build #{build_info['engine_build']}")
            if build_info.get("network_protocol"):
                tags.append(f"Protocol: {build_info['network_protocol']}")
            if tags:
                self.ui.print_info(f"Replay Binary Info: {' | '.join(tags)}")

        if dota_dir is not None:
            installed_info = self.service.read_steam_inf(dota_dir)
            is_compatible, warning_msg = self.service.check_game_compatibility(
                replay_version_tag=replay_build_tag,
                replay_patch=match.patch_display,
                installed_info=installed_info,
            )
            if not is_compatible and warning_msg:
                self.ui.print_warning(warning_msg)

            demo_name = replay_file.stem if replay_file.name.endswith(".dem") else replay_file.name
            self.ui.print_info(
                f"Watch in-game via Watch -> Downloaded or console command: playdemo replays/{demo_name}"
            )

    def _obtain_replay_source(
        self,
        match: MatchDetails,
        *,
        initial_resolved: bool = False,
    ) -> Optional[ReplaySource]:
        """Resolve Valve replay coordinates, auto-requesting provider parse unless disabled."""
        if not initial_resolved:
            replay_source = self.service.resolve_replay_source(match, on_info=self.ui.print_info)
            if replay_source is not None:
                return replay_source

        self.ui.print_warning("Replay server cluster info is not yet registered for this match.")

        if match.age_days > VALVE_EXPIRY_THRESHOLD_DAYS:
            self.ui.print_error(
                "Because this match is older than Valve's retention window, "
                "requesting a parse cannot recover the purged replay file."
            )
            return None

        provider_label = self.service.provider_display_name
        if not self.auto_parse:
            self.ui.print_error(
                f"Skipping {provider_label} parse request (--no-parse). Replay coordinates are unavailable."
            )
            return None

        try:
            job_id = self.service.trigger_parse_job(match.match_id)
            self.ui.print_info(f"Parse job #{job_id} enqueued on {provider_label}.")
            self.service.wait_for_parse(job_id, tick_callback=self.ui.render_parse_tick)
            sys.stdout.write("\n")
            sys.stdout.flush()
            self.ui.print_success("Match parsing finished! Refreshing match details...")

            refreshed_match = self.service.fetch_match(match.match_id)
            replay_source = self.service.resolve_replay_source(
                refreshed_match,
                on_info=self.ui.print_info,
            )
            if not replay_source:
                self.ui.print_error(
                    f"{provider_label} finished parsing, but Valve replay coordinates remain unavailable."
                )
                return None
            return replay_source
        except ParseTimeoutError as exc:
            sys.stdout.write("\n")
            sys.stdout.flush()
            self.ui.print_warning("Parse request took longer than expected. Please try again later.")
            if exc.hint:
                self.ui.print_info(exc.hint)
            return None
        except DotaCoreError as exc:
            self.ui.print_error(f"Failed to parse match: {exc}")
            if exc.hint:
                self.ui.print_info(exc.hint)
            return None

    def _try_reuse_archived_replay(
        self,
        match: MatchDetails,
        target_dir: Path,
        dota_dir: Optional[Path],
    ) -> Optional[int]:
        """
        Check downloads.json for a locally archived replay and copy/decompress it
        into `target_dir` instead of re-downloading from Valve CDN.

        Returns an exit code if handled, or None to fall through to normal download.
        """
        if self.force:
            return None

        try:
            archived = self.service.find_archived_replay(
                match.match_id,
                archive_dir=self.archive_dir,
            )
        except DotaCoreError as exc:
            self.ui.print_warning(f"Could not inspect local archive store: {exc}")
            return None

        if archived is None:
            return None

        record, archived_path = archived
        archived_is_dem = archived_path.name.endswith(".dem")

        if archived_is_dem and not self.auto_decompress:
            self.ui.print_info(
                f"Archived replay {archived_path} is already decompressed (.dem); "
                "proceeding to download the raw archive (--no-decompress)."
            )
            return None

        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            if not archived_is_dem and self.auto_decompress:
                dest_file = target_dir / _expected_dem_filename(archived_path.name)
                if dest_file.is_file() and dest_file.stat().st_size > 0:
                    size_str = self.ui.format_bytes(dest_file.stat().st_size)
                    self.ui.print_info(
                        f"Replay already exists: {dest_file} ({size_str}). "
                        "Skipping download (pass --force to overwrite)."
                    )
                else:
                    self.ui.print_info(
                        f"Found archived replay: {archived_path}. "
                        f"Decompressing locally to {dest_file} (saving bandwidth)..."
                    )
                    dest_file = self.service.decompress_replay(
                        archive_file=archived_path,
                        output_file=dest_file,
                        delete_archive=False,
                    )
                    size_str = self.ui.format_bytes(dest_file.stat().st_size)
                    self.ui.print_success(f"Ready to watch: {dest_file} ({size_str})")
            else:
                dest_file = target_dir / archived_path.name
                if archived_path.resolve() == dest_file.resolve() or (
                    dest_file.is_file() and dest_file.stat().st_size > 0
                ):
                    size_str = self.ui.format_bytes(dest_file.stat().st_size)
                    self.ui.print_info(
                        f"Replay already exists: {dest_file} ({size_str}). "
                        "Skipping copy (pass --force to overwrite)."
                    )
                else:
                    shutil.copy2(archived_path, dest_file)
                    size_str = self.ui.format_bytes(dest_file.stat().st_size)
                    self.ui.print_success(
                        f"Found archived replay (profile #{record.profile_id or 'unknown'}): "
                        f"{archived_path}. Copied to {dest_file} ({size_str}, saved bandwidth)."
                    )
        except (DotaCoreError, OSError) as exc:
            self.ui.print_warning(
                f"Failed reusing archived replay {archived_path}: {exc}. Falling back to download."
            )
            return None

        self._report_demo_metadata_and_game_info(dest_file, match, dota_dir)
        return 0

    def _run_download_command(self, match: MatchDetails) -> int:
        """Download, decompress, clean up archive, and save replay with Dota folder priority."""
        target_dir, dota_dir = self._resolve_replay_target_dir()

        # If replay coordinates are already available locally and the target file exists,
        # skip without hitting Valve CDN (unless --force is specified).
        cached_source = self.service.resolve_replay_source(match, on_info=self.ui.print_info)
        if cached_source is not None:
            expected_file = self._expected_target_file(target_dir, cached_source)
            if expected_file.is_file() and expected_file.stat().st_size > 0 and not self.force:
                size_str = self.ui.format_bytes(expected_file.stat().st_size)
                self.ui.print_info(
                    f"Replay already exists: {expected_file} ({size_str}). "
                    "Skipping download (pass --force to overwrite)."
                )
                self._report_demo_metadata_and_game_info(expected_file, match, dota_dir)
                return 0

        # Check local archive database (downloads.json) before checking Valve expiry/CDN.
        reused_code = self._try_reuse_archived_replay(match, target_dir, dota_dir)
        if reused_code is not None:
            return reused_code

        if match.age_days > VALVE_EXPIRY_THRESHOLD_DAYS:
            self.ui.print_warning(
                f"Note: This match occurred {match.relative_age_display} "
                f"({match.age_days:.0f} days ago). Valve purges replay files after "
                "approximately 1-2 weeks, so the 3D demo file is no longer downloadable."
            )
            return 1

        replay_source = cached_source or self._obtain_replay_source(match, initial_resolved=True)
        if replay_source is None:
            return 1

        expected_file = self._expected_target_file(target_dir, replay_source)
        if expected_file.is_file() and expected_file.stat().st_size > 0 and not self.force:
            size_str = self.ui.format_bytes(expected_file.stat().st_size)
            self.ui.print_info(
                f"Replay already exists: {expected_file} ({size_str}). "
                "Skipping download (pass --force to overwrite)."
            )
            self._report_demo_metadata_and_game_info(expected_file, match, dota_dir)
            return 0

        is_live, _file_size = self.service.check_valve_replay_status(replay_source.url)
        if not is_live:
            self.ui.print_warning(
                f"Replay is no longer hosted on Valve's cluster ({replay_source.url}). "
                "Valve has purged the file from their servers."
            )
            return 1

        self.ui.print_section("Downloading Replay")
        self.ui.print_info(f"Source: {replay_source.url}")
        if dota_dir is not None:
            self.ui.print_info(f"Target Dota 2 folder: {target_dir}")
        else:
            self.ui.print_info(f"Target folder: {target_dir}")

        try:
            target_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.ui.print_error(f"Could not create target directory '{target_dir}': {exc}")
            return 1

        target_archive = target_dir / replay_source.archive_filename
        final_file: Path = target_archive

        try:
            self.service.download_replay(
                url=replay_source.url,
                dest_path=target_archive,
                progress_cb=self.ui.render_download_progress,
            )
            sys.stdout.write("\n")
            sys.stdout.flush()
            self.ui.print_success(f"Archive saved: {target_archive}")

            if self.auto_decompress:
                fmt = self.service.detect_format(target_archive)
                fmt_label = fmt.upper() if fmt != "unknown" else "archive"
                self.ui.print_info(f"Decompressing {fmt_label} archive into Dota 2 demo (.dem)...")
                decompressed_file = self.service.decompress_replay(
                    archive_file=target_archive,
                    delete_archive=not self.keep_archive,
                )
                final_file = decompressed_file
                file_size_str = self.ui.format_bytes(decompressed_file.stat().st_size)
                self.ui.print_success(f"Ready to watch: {decompressed_file} ({file_size_str})")
                if not self.keep_archive:
                    self.ui.print_info("Compressed archive file was cleaned up.")

            self._report_demo_metadata_and_game_info(final_file, match, dota_dir)
            return 0
        except ReplayExpiredError as exc:
            self.ui.print_error(str(exc))
            return 1
        except DotaCoreError as exc:
            self.ui.print_error(f"Download failed: {exc}")
            return 1


DotaCoreApp = CLIApp


def run_cli(
    api_key: Optional[str] = None,
    profile_id: Optional[Union[int, str]] = None,
    match_id: Optional[Union[int, str]] = None,
    *,
    limit: int = 10,
    offset: int = 0,
    expanded_scoreboard: bool = False,
    download_replay: bool = False,
    output_dir: Optional[Path] = None,
    dota_path: Optional[Path] = None,
    archive_dir: Optional[Path] = None,
    auto_decompress: bool = True,
    keep_archive: bool = False,
    auto_parse: bool = True,
    force: bool = False,
    provider_name: Optional[str] = None,
) -> int:
    """Convenience launcher for the non-interactive CLI application."""
    app = CLIApp(
        api_key=api_key,
        profile_id=profile_id,
        match_id=match_id,
        limit=limit,
        offset=offset,
        expanded_scoreboard=expanded_scoreboard,
        download_replay=download_replay,
        output_dir=output_dir,
        dota_path=dota_path,
        archive_dir=archive_dir,
        auto_decompress=auto_decompress,
        keep_archive=keep_archive,
        auto_parse=auto_parse,
        force=force,
        provider_name=provider_name,
    )
    return app.start()
