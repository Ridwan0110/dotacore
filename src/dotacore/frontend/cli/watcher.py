"""CLI runner for DotaCore's shared WatchEngine background task loop."""

from __future__ import annotations

from pathlib import Path
import re
import threading
from typing import Optional, Union

from dotacore.backend.archive_filters import ArchiveFilterConfig
from dotacore.backend.config import ARCHIVE_INTERVAL_HOURS_DEFAULT, ARCHIVE_MATCH_LIMIT_DEFAULT
from dotacore.backend.daemon import format_lock_conflict, task_lock_guard
from dotacore.backend.exceptions import ConsoleLogNotFoundError
from dotacore.backend.interfaces import BaseUI
from dotacore.backend.log_watcher import DotaMatchEvent, DotaMatchEventType
from dotacore.backend.service import DotaCoreService
from dotacore.backend.watch_engine import WatchTask
from dotacore.backend.watch_tasks import MatchArchiveTask, MatchAutoAcceptTask
from dotacore.backend.window_control import check_auto_accept_support
from .ui import TerminalUI


class MatchWatchRunner:
    """Wires enabled CLI watch tasks into DotaCore's shared WatchEngine."""

    def __init__(
        self,
        ui: BaseUI,
        service: Optional[DotaCoreService] = None,
        *,
        api_key: Optional[str] = None,
        auto_accept_match: bool = False,
        restore_focus_on_match_accept: bool = False,
        dry_run_auto_accept: bool = False,
        dota_log_path: Optional[Path] = None,
        archive_matches: bool = False,
        profile_id: Optional[Union[int, str]] = None,
        archive_dir: Optional[Path] = None,
        archive_interval_hours: float = ARCHIVE_INTERVAL_HOURS_DEFAULT,
        archive_limit: int = ARCHIVE_MATCH_LIMIT_DEFAULT,
        auto_decompress: bool = False,
        keep_archive: bool = False,
        auto_parse: bool = True,
        archive_filters: Optional[ArchiveFilterConfig] = None,
    ):
        self.ui = ui
        self.service = service or DotaCoreService(api_key=api_key)
        self.auto_accept_match = auto_accept_match
        self.restore_focus_on_match_accept = restore_focus_on_match_accept
        self.dry_run_auto_accept = dry_run_auto_accept
        self.dota_log_path = Path(dota_log_path).expanduser() if dota_log_path else None
        self.archive_matches = archive_matches
        self.profile_id = profile_id
        self.archive_dir = Path(archive_dir).expanduser() if archive_dir else None
        self.archive_interval_hours = archive_interval_hours
        self.archive_limit = archive_limit
        self.auto_decompress = auto_decompress
        self.keep_archive = keep_archive
        self.auto_parse = auto_parse
        self.archive_filters = archive_filters

    def _parse_profile_id(self) -> Optional[int]:
        if self.profile_id is None:
            return None
        raw = str(self.profile_id).strip()
        parse_fn = getattr(self.ui, "parse_profile_input", TerminalUI.parse_profile_input)
        parsed = parse_fn(raw)
        if parsed is not None:
            return parsed
        if re.fullmatch(r"\d{1,12}", raw):
            try:
                return int(raw)
            except ValueError:
                return None
        return None

    def _format_event(self, event: DotaMatchEvent) -> Optional[str]:
        ts = f"[{event.timestamp}] " if event.timestamp else ""
        if event.type is DotaMatchEventType.QUEUE_STARTED:
            return f"{ts}Queue started."
        if event.type is DotaMatchEventType.MATCH_FOUND:
            return f"{ts}Lobby subscribed: {event.lobby_id or 'unknown'}"
        if event.type is DotaMatchEventType.LOBBY_LAUNCHED:
            return f"{ts}Custom lobby launched: {event.lobby_id or 'unknown'}"
        if event.type is DotaMatchEventType.READY_UP_PROGRESS:
            return f"{ts}Ready-up status update."
        if event.type is DotaMatchEventType.READY_UP_SENT:
            return f"{ts}Ready-up response sent (accept/decline)."
        if event.type is DotaMatchEventType.LOBBY_LEFT:
            return f"{ts}Lobby closed: {event.lobby_id or 'unknown'}"
        return None

    def _on_task_error(self, task: WatchTask, exc: Exception) -> None:
        self.ui.print_error(f"Watch task '{task.name}' error: {exc}")

    def build_tasks(self, stop_event: Optional[threading.Event] = None) -> list[WatchTask]:
        """Construct enabled WatchTask instances based on CLI flags."""
        tasks: list[WatchTask] = []

        if self.auto_accept_match:
            log_path = (
                self.dota_log_path
                if self.dota_log_path is not None
                else self.service.get_console_log_path()
            )
            task = MatchAutoAcceptTask(
                log_path=log_path,
                accept_action=self.service.accept_found_match,
                restore_action=self.service.restore_previous_window_focus,
                restore_focus_on_match_accept=self.restore_focus_on_match_accept,
                dry_run=self.dry_run_auto_accept,
                on_event=lambda ev: (
                    self.ui.print_info(msg) if (msg := self._format_event(ev)) else None
                ),
                on_info=self.ui.print_info,
                on_success=self.ui.print_success,
                on_warning=self.ui.print_warning,
            )
            tasks.append(task)

        if self.archive_matches:
            account_id = self._parse_profile_id()
            if account_id is None:
                raise ValueError(f"Invalid profile ID or URL: {self.profile_id}")
            archive_task = MatchArchiveTask(
                service=self.service,
                profile_id=account_id,
                archive_dir=self.archive_dir or self.service.default_output_dir,
                interval_hours=self.archive_interval_hours,
                limit=self.archive_limit,
                auto_decompress=self.auto_decompress,
                keep_archive=self.keep_archive,
                auto_parse=self.auto_parse,
                filters=self.archive_filters,
                stop_event=stop_event,
                on_info=self.ui.print_info,
                on_success=self.ui.print_success,
                on_warning=self.ui.print_warning,
            )
            tasks.append(archive_task)

        return tasks

    def run(self, stop_event: Optional[threading.Event] = None) -> int:
        """Start WatchEngine with all enabled tasks; return exit code."""
        if self.auto_accept_match and not self.dry_run_auto_accept:
            supported, reason = check_auto_accept_support()
            if not supported:
                self.ui.print_error(reason or "Auto-accept is not supported on this platform.")
                return 1
            if reason:
                self.ui.print_warning(reason)

        try:
            tasks = self.build_tasks(stop_event=stop_event)
        except (ConsoleLogNotFoundError, ValueError) as exc:
            self.ui.print_error(str(exc))
            return 1

        if not tasks:
            self.ui.print_warning(
                "Watch mode started with no tasks enabled. "
                "Run `dota auto-accept` or `archive -p <profile_id>`."
            )
            return 1

        lock_keys: list[str] = []
        if self.auto_accept_match:
            lock_keys.append("auto-accept")
        if self.archive_matches:
            lock_keys.append("archive")

        with task_lock_guard(lock_keys, owner="foreground") as (acquired, conflict):
            if not acquired and conflict is not None:
                self.ui.print_error(format_lock_conflict(conflict))
                return 1

            self.ui.print_section("Watch Mode")
            for task in tasks:
                if task.name == "auto_accept_match" and self.dry_run_auto_accept:
                    self.ui.print_info(f"Enabled task: {task.name} (dry-run)")
                else:
                    self.ui.print_info(f"Enabled task: {task.name}")
            if self.auto_accept_match:
                target_log = self.dota_log_path or self.service.get_console_log_path()
                self.ui.print_info(f"Monitoring log: {target_log}")
                if self.restore_focus_on_match_accept:
                    self.ui.print_info("Will restore focus to the previous window after match accept.")
            if self.archive_matches:
                resolved_dir = (self.archive_dir or self.service.default_output_dir).resolve()
                account_id = self._parse_profile_id()
                self.ui.print_info(
                    f"Archiving profile #{account_id} every {self.archive_interval_hours:g}h "
                    f"(first run now, limit={self.archive_limit}) -> {resolved_dir / str(account_id)}"
                )
                self.ui.print_info(f"Downloads index: {resolved_dir / 'downloads.json'}")
                if self.archive_filters is not None and not self.archive_filters.is_empty:
                    heroes_map = (
                        self.service.get_heroes_map() if self.archive_filters.hero_ids else None
                    )
                    self.ui.print_info(
                        f"Active filters (this session): {self.archive_filters.describe(heroes_map=heroes_map)}"
                    )
            self.ui.print_info("Running watch loop. Press Ctrl+C to stop.")

            engine = self.service.create_watch_engine(tasks=tasks, on_error=self._on_task_error)
            try:
                engine.run(stop_event=stop_event)
            except ConsoleLogNotFoundError as exc:
                self.ui.print_error(str(exc))
                return 1
            except KeyboardInterrupt:
                pass

            self.ui.print_info("Watch mode stopped.")
            return 0
