"""CLI handlers for the `dotacore archive` subcommand group."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys
from typing import Optional, Union

from dotacore.backend.exceptions import DotaCoreError
from dotacore.backend.service import DotaCoreService
from .styles import Style, paint
from .ui import TerminalUI


class ArchivesCLI:
    """Executes `archive list|check|repair|copy|delete` commands cleanly."""

    def __init__(
        self,
        ui: TerminalUI,
        service: Optional[DotaCoreService] = None,
        *,
        api_key: Optional[str] = None,
        archive_dir: Optional[Path] = None,
    ):
        self.ui = ui
        self.service = service or DotaCoreService(api_key=api_key)
        self.archive_dir = Path(archive_dir).expanduser() if archive_dir is not None else None

    def _parse_profile_id(self, raw: Union[int, str]) -> Optional[int]:
        text = str(raw).strip()
        parsed = self.ui.parse_profile_input(text)
        if parsed is not None:
            return parsed
        if re.fullmatch(r"\d{1,12}", text):
            try:
                return int(text)
            except ValueError:
                return None
        return None

    def _parse_match_id(self, raw: Union[int, str]) -> Optional[int]:
        text = str(raw).strip()
        parsed = self.ui.parse_match_input(text)
        if parsed is not None:
            return parsed
        if re.fullmatch(r"\d+", text):
            try:
                return int(text)
            except ValueError:
                return None
        return None

    def list_command(
        self,
        *,
        profile_id: Optional[Union[int, str]] = None,
        as_json: bool = False,
    ) -> int:
        parsed_profile: Optional[int] = None
        if profile_id is not None:
            parsed_profile = self._parse_profile_id(profile_id)
            if parsed_profile is None:
                self.ui.print_error(f"Invalid profile ID or URL: {profile_id}")
                return 1

        try:
            store = self.service.get_downloads_store(archive_dir=self.archive_dir)
            records = store.list_records(profile_id=parsed_profile)
        except DotaCoreError as exc:
            self.ui.print_error(str(exc))
            return 1

        total_bytes = sum(rec.size_bytes for rec in records)

        if as_json:
            payload = {
                "schema_version": 1,
                "archive_dir": str(store.root_dir.resolve()),
                "db_path": str(store.db_path.resolve()),
                "count": len(records),
                "total_size_bytes": total_bytes,
                "downloads": [r.to_dict() for r in records],
            }
            sys.stdout.write(json.dumps(payload, indent=2) + "\n")
            return 0

        self.ui.print_section("Archived Replays")
        self.ui.print_info(f"Archive directory: {store.root_dir.resolve()}")
        self.ui.print_info(f"Database: {store.db_path.resolve()}")

        if not records:
            self.ui.print_info("No archived replays found.")
            return 0

        sep = paint("-" * 92, Style.GRAY)
        print(f"\n{sep}")
        header = (
            f" {'Match ID':<13} {'Profile':<12} {'Format':<8} "
            f"{'Size':<10} {'Downloaded (UTC)':<21} {'File'}"
        )
        print(paint(header, Style.BOLD))
        print(sep)
        for rec in records:
            profile_str = str(rec.profile_id) if rec.profile_id is not None else "—"
            size_str = self.ui.format_bytes(rec.size_bytes)
            fmt_str = rec.format
            print(
                f" {rec.match_id:<13} {profile_str:<12} {fmt_str:<8} "
                f"{size_str:<10} {rec.downloaded_at:<21} {rec.file_path}"
            )
        print(f"{sep}\n")
        self.ui.print_info(
            f"Total archived replays: {len(records)} "
            f"(Total disk usage: {self.ui.format_bytes(total_bytes)})"
        )
        return 0

    def check_command(self, *, as_json: bool = False) -> int:
        try:
            report = self.service.check_archives(archive_dir=self.archive_dir)
        except DotaCoreError as exc:
            self.ui.print_error(str(exc))
            return 1

        if as_json:
            sys.stdout.write(json.dumps(report.to_dict(), indent=2) + "\n")
            return 0 if report.is_healthy else 1

        self.ui.print_section("Archive Integrity Check")
        self.ui.print_info(f"Archive directory: {report.archive_dir}")
        self.ui.print_info(f"Database: {report.db_path}")
        self.ui.print_info(
            f"Checked {report.total_records} recorded replay(s): "
            f"{report.healthy} healthy, {len(report.issues)} issue(s)."
        )

        if report.is_healthy:
            self.ui.print_success("All archived replays are intact.")
            return 0

        for issue in report.issues:
            self.ui.print_error(
                f"[{issue.issue}] Match {issue.match_id}: {issue.detail} ({issue.path})"
            )
        self.ui.print_info("Run `dotacore archive repair` to attempt automatic fixes.")
        return 1

    def repair_command(self, *, auto_parse: bool = True, as_json: bool = False) -> int:
        try:
            report = self.service.repair_archives(
                archive_dir=self.archive_dir,
                auto_parse=auto_parse,
                on_info=None if as_json else self.ui.print_info,
                on_success=None if as_json else self.ui.print_success,
                on_warning=None if as_json else self.ui.print_warning,
            )
        except DotaCoreError as exc:
            self.ui.print_error(str(exc))
            return 1

        if as_json:
            sys.stdout.write(json.dumps(report.to_dict(), indent=2) + "\n")
            return 0 if (report.unfixable == 0 and report.failed == 0) else 1

        self.ui.print_section("Archive Repair Summary")
        if report.total_issues == 0:
            self.ui.print_success("No archive issues found; nothing to repair.")
            return 0

        self.ui.print_info(
            f"Issues: {report.total_issues} | Repaired: {report.repaired} | "
            f"Unfixable: {report.unfixable} | Failed: {report.failed}"
        )
        return 0 if (report.unfixable == 0 and report.failed == 0) else 1

    def _resolve_copy_target_dir(
        self,
        output_dir: Optional[Path],
        dota_path: Optional[Path],
    ) -> Optional[Path]:
        if output_dir is not None:
            return Path(output_dir).expanduser().resolve()

        if dota_path is not None:
            resolved_dota = Path(dota_path).expanduser().resolve()
            if not (resolved_dota / "game" / "dota").is_dir():
                self.ui.print_error(
                    f"Provided --dota-path does not appear to contain 'game/dota': {resolved_dota}"
                )
                return None
            return self.service.get_game_replays_directory(resolved_dota)

        detected = self.service.find_game_installation()
        if detected is None:
            self.ui.print_error(
                "Dota 2 installation not found. Pass --dota-path <DIR> or --output-dir <DIR>."
            )
            return None
        return self.service.get_game_replays_directory(detected)

    def copy_command(
        self,
        *,
        match_id: Optional[Union[int, str]] = None,
        copy_all: bool = False,
        output_dir: Optional[Path] = None,
        dota_path: Optional[Path] = None,
        auto_decompress: bool = True,
        force: bool = False,
    ) -> int:
        parsed_match: Optional[int] = None
        if match_id is not None:
            parsed_match = self._parse_match_id(match_id)
            if parsed_match is None:
                self.ui.print_error(f"Invalid match ID or URL: {match_id}")
                return 1

        target_dir = self._resolve_copy_target_dir(output_dir=output_dir, dota_path=dota_path)
        if target_dir is None:
            return 1

        try:
            report = self.service.copy_archived_replays(
                target_dir=target_dir,
                archive_dir=self.archive_dir,
                match_id=parsed_match,
                copy_all=copy_all,
                auto_decompress=auto_decompress,
                force=force,
                on_info=self.ui.print_info,
                on_success=self.ui.print_success,
                on_warning=self.ui.print_warning,
            )
        except (DotaCoreError, ValueError) as exc:
            self.ui.print_error(str(exc))
            return 1

        self.ui.print_info(
            f"Target: {report.target_dir} | Copied: {report.copied} | "
            f"Skipped: {report.skipped} | Failed: {report.failed}"
        )
        return 0 if report.failed == 0 else 1

    def delete_command(
        self,
        *,
        match_id: Optional[Union[int, str]] = None,
        profile_id: Optional[Union[int, str]] = None,
        delete_all: bool = False,
        as_json: bool = False,
    ) -> int:
        parsed_match: Optional[int] = None
        if match_id is not None:
            parsed_match = self._parse_match_id(match_id)
            if parsed_match is None:
                self.ui.print_error(f"Invalid match ID or URL: {match_id}")
                return 1

        parsed_profile: Optional[int] = None
        if profile_id is not None:
            parsed_profile = self._parse_profile_id(profile_id)
            if parsed_profile is None:
                self.ui.print_error(f"Invalid profile ID or URL: {profile_id}")
                return 1

        try:
            report = self.service.delete_archived_replays(
                archive_dir=self.archive_dir,
                match_id=parsed_match,
                profile_id=parsed_profile,
                delete_all=delete_all,
                on_info=None if as_json else self.ui.print_info,
                on_success=None if as_json else self.ui.print_success,
                on_warning=None if as_json else self.ui.print_warning,
            )
        except (DotaCoreError, ValueError) as exc:
            self.ui.print_error(str(exc))
            return 1

        if as_json:
            sys.stdout.write(json.dumps(report.to_dict(), indent=2) + "\n")
            return 0 if report.failed == 0 else 1

        freed_str = self.ui.format_bytes(report.freed_bytes)
        self.ui.print_info(
            f"Deleted: {report.deleted} | Records removed: {report.records_removed} | "
            f"Failed: {report.failed} | Freed: {freed_str}"
        )
        return 0 if report.failed == 0 else 1
